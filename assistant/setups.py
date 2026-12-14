"""Stage 4 assistant setups: A (single agent), B (tool-subset router), C (multi-agent).

All three setups use the exact same MCP server, read-only tools, LLM model, grounding/safety
checks (tdaq_common.checks + routing.notes), and total MCP tool-call budget (MAX_STEPS = 12),
so they can be compared fairly on the same questions and replay fixtures (research-plan.md RQ2).

Setups:
- single (A): one agent seeing all 40 tools (12 now_* + 28 past_*).
- router (B): deterministic pre-router (routing.expected) binds only the relevant half's tools
  (12 now_* for present, 28 past_* for past, 40 for comparisons/ambiguous) with a scoped prompt.
- multi  (C): a coordinator agent with two delegation tools (ask_live_is, ask_archived_pbeast),
  each backed by an isolated single-half specialist agent sharing the same global step budget.
"""

import contextvars
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from langchain.agents import create_agent
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
from langgraph.errors import GraphRecursionError
from pydantic import BaseModel, Field
from tdaq_common import checks
from tdaq_common.trace import Trace

import agent
import prompt
import routing

SETUPS = ("single", "router", "multi")
ALIASES = {"a": "single", "b": "router", "c": "multi",
           "single": "single", "router": "router", "multi": "multi"}


def normalize_setup(name: str) -> str:
    """Resolve 'A'/'B'/'C' or 'single'/'router'/'multi' to canonical setup name."""
    key = (name or "").strip().lower()
    if key not in ALIASES:
        raise ValueError(f"unknown setup {name!r}; expected one of {SETUPS} (or A/B/C)")
    return ALIASES[key]


def select_tools(question: str, tools: Sequence) -> tuple[list, str]:
    """Choose the tool subset for Setup B (router) from `routing.expected(question)`.

    Returns (selected_tools, route_label) where route_label is 'now', 'past', or 'both'.
    Falls back to all tools if the selected subset would be empty.
    """
    exp = routing.expected(question)
    if exp == routing.NOW:
        picked = [t for t in tools if routing.side_of(t.name) == routing.NOW]
        return (picked, routing.NOW) if picked else (list(tools), routing.BOTH)
    if exp == routing.PAST:
        picked = [t for t in tools if routing.side_of(t.name) == routing.PAST]
        return (picked, routing.PAST) if picked else (list(tools), routing.BOTH)
    return list(tools), routing.BOTH


# --- shared global MCP step budget (used by Setup C so coordinator + specialists <= MAX_STEPS) ----

class _StepBudget:
    def __init__(self, limit: int = checks.MAX_STEPS):
        self.limit = limit
        self.used = 0

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    def consume(self) -> None:
        if self.used >= self.limit:
            raise GraphRecursionError(
                f"Global MCP tool step limit ({self.limit}) reached across specialists.")
        self.used += 1


_ACTIVE_BUDGET: contextvars.ContextVar[_StepBudget | None] = contextvars.ContextVar(
    "assistant_step_budget", default=None)


def _budgeted_tool(tool):
    """Wrap an async/sync StructuredTool so every call decrements the active _StepBudget."""
    async def _acall(**kwargs):
        b = _ACTIVE_BUDGET.get()
        if b is not None:
            b.consume()
        if getattr(tool, "coroutine", None) is not None:
            return await tool.coroutine(**kwargs)
        return await tool.ainvoke(kwargs)

    return StructuredTool(
        name=tool.name,
        description=tool.description,
        args_schema=tool.args_schema,
        coroutine=_acall,
    )


def _default_graph_factory(model: str, api_key: str | None = None):
    llm = ChatOpenAI(model=model, base_url=agent.AIGW_URL,
                     api_key=api_key or agent.load_key(),
                     temperature=0, timeout=120, max_retries=1)

    def make_graph(bound_tools, system_text: str, max_steps: int = checks.MAX_STEPS):
        return create_agent(llm, list(bound_tools), system_prompt=system_text).with_config(
            recursion_limit=checks.recursion_limit(max_steps))

    return make_graph


@dataclass
class RunInfo:
    """Metadata of the last answer produced by a SetupRunner (useful for benchmarks)."""
    setup: str
    route: str
    bound_tools: int
    calls: list[dict]
    checks: list[str]
    ungrounded: list[str]
    zone_fixes: list[str]


class SingleRunner:
    """Setup A: one agent seeing all 40 tools."""
    setup = "single"

    def __init__(self, tools: Sequence, graph_factory: Callable, meaning: bool | None = None):
        self.tools = list(tools)
        self.graph = graph_factory(
            self.tools, prompt.system_prompt([t.name for t in self.tools], meaning=meaning),
            checks.MAX_STEPS)
        self.last_info: RunInfo | None = None

    async def answer(self, question: str, trace: Trace | None = None,
                     history: list[dict] | None = None) -> str:
        trace = trace or agent.TRACE
        trace.start()
        res = agent.with_notes(
            question, await checks.run(self.graph, question, agent.POLICY, history=history),
            trace.calls)
        trace.write(question, res)
        self.last_info = RunInfo(
            setup=self.setup, route=routing.BOTH, bound_tools=len(self.tools),
            calls=list(trace.calls), checks=list(res.checks),
            ungrounded=list(res.ungrounded), zone_fixes=list(res.zone_fixes))
        return res.text


class RouterRunner:
    """Setup B: deterministic pre-router binds only the relevant half's tools and scoped prompt."""
    setup = "router"

    def __init__(self, tools: Sequence, graph_factory: Callable, meaning: bool | None = None):
        self.tools = list(tools)
        self._graph_factory = graph_factory
        self._meaning = meaning
        self._cache: dict[tuple[str, ...], object] = {}
        self.last_info: RunInfo | None = None

    def _graph_for(self, picked: Sequence):
        key = tuple(t.name for t in picked)
        if key not in self._cache:
            text = prompt.system_prompt(key, meaning=self._meaning)
            self._cache[key] = self._graph_factory(list(picked), text, checks.MAX_STEPS)
        return self._cache[key]

    async def answer(self, question: str, trace: Trace | None = None,
                     history: list[dict] | None = None) -> str:
        trace = trace or agent.TRACE
        trace.start()
        picked, route = select_tools(question, self.tools)
        graph = self._graph_for(picked)
        res = agent.with_notes(
            question, await checks.run(graph, question, agent.POLICY, history=history),
            trace.calls)
        trace.write(question, res)
        self.last_info = RunInfo(
            setup=self.setup, route=route, bound_tools=len(picked),
            calls=list(trace.calls), checks=list(res.checks),
            ungrounded=list(res.ungrounded), zone_fixes=list(res.zone_fixes))
        return res.text


class _DelegateInput(BaseModel):
    question: str = Field(..., description="Sub-question for this specialist, preserving exact "
                                          "partition names, dates, times and time zones.")


def _extract_specialist_output(out: dict) -> dict:
    """Pull final text and raw ToolMessage payloads from a specialist's LangGraph output."""
    msgs = out.get("messages") or []
    last = msgs[-1] if msgs else None
    text = ""
    if last is not None:
        text = last.content if isinstance(last.content, str) else str(last.content or "")
    tool_results = []
    tools_called = []
    for m in msgs:
        if getattr(m, "type", None) == "tool":
            name = getattr(m, "name", None)
            if name:
                tools_called.append(name)
            raw = str(getattr(m, "content", ""))
            try:
                tool_results.append(json.loads(raw))
            except (ValueError, TypeError):
                tool_results.append(raw)
    return {"answer": text, "tools_called": tools_called, "tool_results": tool_results}


class MultiAgentRunner:
    """Setup C: coordinator with two isolated specialists (live IS and archived P-BEAST).

    Both specialists share a single global _StepBudget (default MAX_STEPS = 12 MCP tool calls),
    and return their underlying raw tool outputs alongside their summary so the coordinator's
    grounding and causal-claim checks verify every telemetry number and timestamp.
    """
    setup = "multi"

    def __init__(self, tools: Sequence, graph_factory: Callable, meaning: bool | None = None,
                 max_steps: int = checks.MAX_STEPS):
        self.tools = list(tools)
        self.max_steps = max_steps
        now_tools = [_budgeted_tool(t) for t in self.tools if routing.side_of(t.name) == routing.NOW]
        past_tools = [_budgeted_tool(t) for t in self.tools if routing.side_of(t.name) == routing.PAST]
        self.live_graph = graph_factory(
            now_tools, prompt.system_prompt([t.name for t in now_tools], meaning=meaning),
            max_steps)
        self.archive_graph = graph_factory(
            past_tools, prompt.system_prompt([t.name for t in past_tools], meaning=meaning),
            max_steps)

        async def _run_specialist(specialist_name: str, spec_graph, sub_question: str) -> str:
            budget = _ACTIVE_BUDGET.get()
            if budget is not None and budget.remaining <= 0:
                raise GraphRecursionError(
                    f"Global MCP tool step limit ({budget.limit}) reached.")
            out = await spec_graph.ainvoke(
                {"messages": [{"role": "user", "content": sub_question}]})
            payload = {"specialist": specialist_name, **_extract_specialist_output(out)}
            return json.dumps(payload, ensure_ascii=False, default=str)

        async def ask_live_is(question: str) -> str:
            return await _run_specialist("live_is", self.live_graph, question)

        async def ask_archived_pbeast(question: str) -> str:
            return await _run_specialist("archived_pbeast", self.archive_graph, question)

        self.delegate_tools = [
            StructuredTool(
                name="ask_live_is",
                description=(
                    "Delegate a question about the CURRENT live state of ATLAS TDAQ to the "
                    "live IS specialist (now_* tools via Webis). IS has no history."
                ),
                args_schema=_DelegateInput,
                coroutine=ask_live_is,
            ),
            StructuredTool(
                name="ask_archived_pbeast",
                description=(
                    "Delegate a question about ARCHIVED / historical ATLAS TDAQ data to the "
                    "P-BEAST specialist (past_* tools). The archive lags behind real time."
                ),
                args_schema=_DelegateInput,
                coroutine=ask_archived_pbeast,
            ),
        ]
        # Coordinator only needs enough steps to delegate (at most 2 specialists + retries);
        # real tool calls are capped by _StepBudget(self.max_steps).
        self.coordinator = graph_factory(
            self.delegate_tools, prompt.coordinator_prompt(), max_steps)
        self.last_info: RunInfo | None = None

    async def answer(self, question: str, trace: Trace | None = None,
                     history: list[dict] | None = None) -> str:
        trace = trace or agent.TRACE
        trace.start()
        token = _ACTIVE_BUDGET.set(_StepBudget(self.max_steps))
        try:
            res = agent.with_notes(
                question,
                await checks.run(self.coordinator, question, agent.POLICY, history=history),
                trace.calls)
        finally:
            _ACTIVE_BUDGET.reset(token)
        trace.write(question, res)
        self.last_info = RunInfo(
            setup=self.setup, route=routing.expected(question) or routing.BOTH,
            bound_tools=len(self.delegate_tools),
            calls=list(trace.calls), checks=list(res.checks),
            ungrounded=list(res.ungrounded), zone_fixes=list(res.zone_fixes))
        return res.text


def build_runner(setup: str, model: str, tools: Sequence, meaning: bool | None = None,
                 graph_factory: Callable | None = None, api_key: str | None = None):
    """Build a Stage 4 runner for setup 'single' (A), 'router' (B), or 'multi' (C)."""
    canonical = normalize_setup(setup)
    agent.TRACE.model = model
    factory = graph_factory or _default_graph_factory(model, api_key=api_key)
    if canonical == "single":
        return SingleRunner(tools, factory, meaning=meaning)
    if canonical == "router":
        return RouterRunner(tools, factory, meaning=meaning)
    return MultiAgentRunner(tools, factory, meaning=meaning)
