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


def test_table_paste_is_handled_without_invoking_llm():
    fake = FakeAgent("Should not run")
    table = "| 4 | 2025-07-11 | HLTSTOPPED |\n| 5 | 2025-07-11 | GTHSTOPPED |"
    r2 = asyncio.run(agent.answer(fake, table))
    assert "table" in r2.lower() and fake.calls == 0


def test_greeting_and_tool_help_do_not_force_tool_calls():
    fake = FakeAgent("Hello Luigi! Which partition would you like to inspect?")
    r = asyncio.run(agent.answer(fake, "I am Luigi"))
    assert "Luigi" in r and fake.calls == 1


def test_real_partition_names_are_added_to_the_prompt():
    """Live check: "What run number is my_daq1 on?" was asked back 3/3 (name taken for an app)."""
    p = agent.prompt_with_partitions(["initial", "my_daq1"])
    assert p.startswith(agent.SYSTEM_PROMPT)
    assert "initial, my_daq1." in p and "do not ask which partition" in p
    assert agent.prompt_with_partitions([]) == agent.SYSTEM_PROMPT
    many = agent.prompt_with_partitions([f"p{i}" for i in range(80)])
    assert "(first 50 of 80)" in many and "p49" in many and "p50," not in many


def test_known_partitions_reads_the_list_partitions_tool():
    class Res:
        structured_content = {"partitions": ["initial", "my_daq1"], "total": 2}

    class Client:
        async def call_tool(self, name, args):
            assert name == "list_partitions"
            return Res()

    class Down:
        async def call_tool(self, name, args):
            raise RuntimeError("webis down")

    assert asyncio.run(agent.known_partitions(Client())) == ["initial", "my_daq1"]
    assert asyncio.run(agent.known_partitions(Down())) == []


def test_prompt_includes_the_tdaq_vocabulary():
    from tdaq_common.vocabulary import VOCABULARY
    assert agent.SYSTEM_PROMPT.endswith(VOCABULARY)
