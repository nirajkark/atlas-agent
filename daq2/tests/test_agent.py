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

    a2 = parser.parse_args(["--no-history", "-v", "-m", "qwen3-32b", "--seed", "7"])
    assert a2.no_history is True and a2.verbose is True and a2.model == "qwen3-32b" and a2.seed == 7


def test_pasted_table_greeting_and_tool_meta_skip_dummy_calls():
    fake = FakeAgent("Should not run")
    table = (
        "| 4 | 2025-07-11 22:39:23 CEST | HLTSTOPPED | SFOSTOPPED |\n"
        "| 5 | 2025-07-11 22:39:28 CEST | SFOSTOPPED | GTHSTOPPED |"
    )
    r_tbl = asyncio.run(agent.answer(fake, table))
    assert "table" in r_tbl.lower() and fake.calls == 0

    fake_greet = FakeAgent("Hello Luigi! How can I help you query P-BEAST?")
    r_g = asyncio.run(agent.answer(fake_greet, "I am Luigi"))
    assert "Luigi" in r_g and fake_greet.calls == 1

    fake_meta = FakeAgent("`get_series` fetches raw archived points for one IS attribute.")
    r_m = asyncio.run(agent.answer(fake_meta, "what these tools are needed for? - `get_series`"))
    assert "get_series" in r_m and fake_meta.calls == 1


def test_prompt_counts_a_bare_partition_name_as_naming_it():
    """"Was ATLAS running ...?" names the partition; the agent must not ask which one."""
    p = agent.SYSTEM_PROMPT
    assert "NEVER default to ATLAS" in p
    assert "A partition name used on its own counts as naming it" in p


def test_prompt_includes_the_tdaq_vocabulary():
    from tdaq_common.vocabulary import VOCABULARY
    assert agent.SYSTEM_PROMPT.endswith(VOCABULARY)
