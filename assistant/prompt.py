"""The system prompt of the combined assistant: rules for choosing now_ or past_ tools, then
DAQ-1's rules for current values and DAQ-2's rules for archived values.

DAQ-1's and DAQ-2's own prompts are reused, not copied, so a fix there reaches this assistant.
Their tool names are given the prefix of their half, and the few lines that only make sense in
a single-half assistant ("IS has no history, ask P-BEAST") are dropped.
"""

import re
from collections.abc import Iterable

import backends
import routing


def prefixed(text: str, names: Iterable[str], prefix: str) -> str:
    """`text` with every bare tool name in `names` written as prefix + name."""
    names = sorted(set(names), key=len, reverse=True)      # longest first: get_rates_at before get_rate
    if not names:
        return text
    pattern = re.compile(r"(?<![\w])(" + "|".join(map(re.escape, names)) + r")(?![\w])")
    return pattern.sub(lambda m: prefix + m[1], text)


def drop_rule(text: str, starts: str) -> str:
    """`text` without the bullet ("- ...") that begins with `starts`, and its indented
    continuation lines. Raises if the bullet is not there, so a reworded source prompt shows up
    as a failing test instead of a silently kept line."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("- " + starts):
            j = i + 1
            while j < len(lines) and lines[j].startswith(" ") and lines[j].strip():
                j += 1
            return "\n".join(lines[:i] + lines[j:])
    raise ValueError(f"no rule starting with {starts!r}")


HEADER = """You answer questions about the ATLAS TDAQ system, now and in the past. You have two
sets of read-only tools:
- now_* tools read CURRENT values from the Information Service (IS, through Webis). IS has no
  history: it only knows the present.
- past_* tools read ARCHIVED values from P-BEAST. The archive is a copy that lags behind real
  time (often by hours or days), so it cannot tell the present.
"""

ROUTING = """Choosing tools (now or past):
- A question about the present ("Is ATLAS running?", "current rate", "right now", "still",
  present tense with no time) -> now_* tools only.
- A question about a time in the past ("at 08:00 yesterday", "on 20 October", "last night",
  "what happened between ...", "was/did") -> past_* tools only.
- A question that compares now with a past time ("is the rate now higher than this morning?",
  "is it still the same run as at 08:00?") -> both: a now_* tool for the present, a past_* tool
  for the past time. Answer both parts and say which value is current and which is archived.
- Never call an archived value current, and never answer a question about the present from the
  archive. If the now_* tools say IS or Webis is unavailable, say the current state is unknown
  and why; you may add the newest archived value, clearly labelled with its time as archived.
- Never answer a question about the past from IS: IS values are only the present.
- Missing timezone: if a past question gives a clock time without a time zone (no UTC, Z, CERN,
  CET, CEST, or offset), do NOT call any tool, do NOT guess a zone, and do NOT state DST or
  clock-change dates; simply ask whether the user means CERN local time or UTC.
"""


# Lines of the single-half prompts that send the user to the other assistant: here the other
# half is one tool call away, so ROUTING replaces them.
DAQ1_DROP = ("IS holds only CURRENT values",)
DAQ2_DROP = ("Exceptions where you must NOT call a tool",)


def _rules(text: str) -> str:
    """The rules of a single-half prompt, without its opening sentence."""
    start = text.find("\n- ")
    return text[start + 1:] if start >= 0 else text


def _half(text: str, drop: tuple[str, ...], names: set[str], prefix: str) -> str:
    text = _rules(text)
    for starts in drop:
        text = drop_rule(text, starts)
    return prefixed(text, names, prefix)


NOW_HEADER = """You answer questions about the CURRENT state of the ATLAS TDAQ system using
read-only now_* tools (Information Service, IS, through Webis). IS has no history: it only knows
the present.
"""

PAST_HEADER = """You answer questions about ARCHIVED ATLAS TDAQ data using read-only past_* tools
(P-BEAST archive). The archive lags behind real time (often by hours or days), so it cannot tell
the present.
"""

COORDINATOR_HEADER = """You coordinate answers about the ATLAS TDAQ system, now and in the past.
You do not call raw telemetry tools directly; instead you delegate to two read-only specialists:
- ask_live_is(question): reads CURRENT values from the Information Service (IS, through Webis).
  IS has no history: it only knows the present.
- ask_archived_pbeast(question): reads ARCHIVED values from P-BEAST. The archive lags behind real
  time (often by hours or days), so it cannot tell the present.
"""

COORDINATOR_RULES = """Delegation and answer rules:
- Present-tense question with no past time ("Is ATLAS running?", "current rate", "right now",
  "still") -> call ask_live_is only.
- Question about a time in the past ("at 08:00 yesterday", "on 20 October", "last night",
  "what happened between ...", "was/did") -> call ask_archived_pbeast only.
- Question comparing now with a past time ("is the rate now higher than this morning?",
  "is it still the same run as at 08:00?") -> call BOTH ask_live_is and ask_archived_pbeast.
  Answer both parts and label which value is current and which is archived.
- Never call an archived value current, and never answer a question about the present from the
  archive. If ask_live_is says IS or Webis is unavailable, say the current state is unknown and
  why; you may optionally ask ask_archived_pbeast for the newest archived value, clearly labelled
  with its time as archived.
- Never answer a question about the past from IS: IS values are only the present.
- Copy exact numbers, run numbers, states, and timestamps (with zone labels) from the specialist
  replies; never invent values, convert time zones yourself, or state causes not recorded in the
  specialist output.
- Write for a shifter: lead with a one-sentence answer, then only the relevant details.
"""


def coordinator_prompt() -> str:
    """System prompt for Setup C (coordinator delegating to live IS and archived P-BEAST agents)."""
    return f"{COORDINATOR_HEADER}\n{COORDINATOR_RULES}"


def system_prompt(tool_names: Iterable[str], meaning: bool | None = None) -> str:
    """The prompt for an agent that sees `tool_names` (now_*, past_*, or both); `meaning` as in
    DAQ-2 (None: from TDAQ_MEANING).

    When only one half is bound (Setup B router or a Setup C specialist), only that half's header
    and rules are emitted so no unbound tool names appear in the prompt.
    """
    tool_names = list(tool_names)
    bare = {side: {n[len(pre):] for n in tool_names if routing.side_of(n) == side}
            for side, pre in routing.PREFIXES.items()}
    has_now, has_past = bool(bare[routing.NOW]), bool(bare[routing.PAST])
    if has_now and not has_past:
        now = _half(backends.daq1_agent().SYSTEM_PROMPT, DAQ1_DROP, bare[routing.NOW], "now_")
        return f"{NOW_HEADER}\nCurrent values (now_* tools, IS):\n{now.rstrip()}\n"
    if has_past and not has_now:
        past = _half(backends.daq2_agent().system_prompt(meaning), DAQ2_DROP, bare[routing.PAST],
                     "past_")
        return f"{PAST_HEADER}\nArchived values (past_* tools, P-BEAST):\n{past.rstrip()}\n"
    now = _half(backends.daq1_agent().SYSTEM_PROMPT, DAQ1_DROP, bare[routing.NOW], "now_")
    past = _half(backends.daq2_agent().system_prompt(meaning), DAQ2_DROP, bare[routing.PAST],
                 "past_")
    return (f"{HEADER}\n{ROUTING}\nCurrent values (now_* tools, IS):\n{now.rstrip()}\n\n"
            f"Archived values (past_* tools, P-BEAST):\n{past.rstrip()}\n")
