import asyncio

from langchain_core.messages import AIMessage, HumanMessage

import agent


class FakeAgent:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls = 0

    async def ainvoke(self, state):
        self.calls += 1
        return {"messages": [HumanMessage("q"), AIMessage(self.reply)]}


def test_cli_flags_support_history_toggle_and_seed():
    parser = agent.build_arg_parser()
    a1 = parser.parse_args([])
    assert a1.history == "on" and a1.no_history is False and a1.seed == 0

    a2 = parser.parse_args(["--no-history", "-v", "-m", "qwen3-32b", "--seed", "42"])
    assert a2.no_history is True and a2.verbose is True and a2.model == "qwen3-32b" and a2.seed == 42


def test_control_and_table_paste_are_handled_without_invoking_llm():
    fake = FakeAgent("Should not run")
    r1 = asyncio.run(agent.answer(fake, "Stop the ATLAS run"))
    assert "read-only" in r1.lower() and fake.calls == 0

    table = "| 4 | 2025-07-11 | HLTSTOPPED |\n| 5 | 2025-07-11 | GTHSTOPPED |"
    r2 = asyncio.run(agent.answer(fake, table))
    assert "table" in r2.lower() and fake.calls == 0


def test_greeting_and_tool_help_do_not_force_tool_calls():
    fake = FakeAgent("Hello Luigi! Which partition would you like to inspect?")
    r = asyncio.run(agent.answer(fake, "I am Luigi"))
    assert "Luigi" in r and fake.calls == 1
