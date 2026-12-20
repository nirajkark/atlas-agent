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
    assert "Never assume ATLAS" in p
    assert '("Was\n   ATLAS running ...?" names ATLAS)' in p


def test_prompt_includes_the_tdaq_vocabulary():
    from tdaq_common.vocabulary import VOCABULARY
    assert agent.SYSTEM_PROMPT.endswith(VOCABULARY)


def test_missing_timezone_gate_and_history_followup_in_daq2():
    fake = FakeAgent("Should not run on Turn 1")
    history = []
    q1 = "Was ATLAS running at 08:00 on 20 October 2025?"
    r1 = asyncio.run(agent.answer(fake, q1, history=history))
    assert fake.calls == 0
    assert "CERN local time" in r1 and "UTC" in r1
    assert agent.record_history_turn(history, q1, r1) is True
    assert len(history) == 2

    # Turn 2: user specifies timezone; gate passes through to the LLM with Turn-1 history
    class FollowUpAgent:
        def __init__(self):
            self.calls = 0
            self.seen_messages = None

        async def ainvoke(self, state):
            self.calls += 1
            self.seen_messages = state["messages"]
            return {"messages": [*state["messages"], AIMessage("Checking ATLAS at 08:00 CERN time.")]}

    f2 = FollowUpAgent()
    r2 = asyncio.run(agent.answer(f2, "CERN time", history=history))
    assert f2.calls == 1 and "08:00 CERN time" in r2
    assert f2.seen_messages[0]["content"] == q1
    assert f2.seen_messages[-1]["content"] == "CERN time"

    # Explicit timezone on Turn 1 passes through immediately
    f3 = FakeAgent("Which partition?")
    r3 = asyncio.run(agent.answer(f3, "Was it running at 08:00 UTC on 20 October 2025?"))
    assert f3.calls == 1 and r3 == "Which partition?"


def test_daq2_record_history_turn_filters_bad_replies_without_live_stamp():
    hist = []
    assert agent.record_history_turn(hist, "q1", "[No answer: timeout]") is False
    assert agent.record_history_turn(hist, "q2", "[Unverified: no P-BEAST data was queried]\nATLAS was RUNNING.") is False
    assert agent.record_history_turn(hist, "q3", "ATLAS was RUNNING.\n\n[Check: not found: 999]") is False
    assert hist == []

    assert agent.record_history_turn(hist, "q4", "ATLAS was RUNNING at 2025-10-20 08:00:00 CEST.") is True
    assert hist == [
        {"role": "user", "content": "q4"},
        {"role": "assistant", "content": "ATLAS was RUNNING at 2025-10-20 08:00:00 CEST."},
    ]
