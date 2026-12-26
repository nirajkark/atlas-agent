"""Tests for `tdaq_runtime.guardrails.input_gates`: table-paste and timezone gates."""

from __future__ import annotations

from tdaq_runtime.guardrails import input_gates


def test_is_pasted_table_catches_table_only_and_allows_real_questions():
    table = (
        "| 4 | 2025-07-11 22:39:23 CEST | HLTSTOPPED | SFOSTOPPED |\n"
        "| 5 | 2025-07-11 22:39:28 CEST | SFOSTOPPED | GTHSTOPPED |"
    )
    assert input_gates.is_pasted_table(table) is True
    assert input_gates.is_pasted_table("| 22:39:23 CEST | HLTSTOPPED | SFOSTOPPED |") is True
    assert (
        input_gates.is_pasted_table("[llm] 2026-12-16T13:43:33Z request -> model=gpt-oss-20b")
        is True
    )
    transcript = (
        "> CERN time\n"
        "   [llm] 2026-12-16T13:43:33Z (2026-12-16 14:43:33 CET) request -> model=gpt-oss-20b\n"
        "I need a valid time-zone string.\n"
        "> yes 22:30 to 23:30 CERN time\n"
        "   [tool] get_state_transitions({'partition': 'atlas'})"
    )
    assert input_gates.is_pasted_table(transcript) is True
    assert input_gates.is_pasted_table("") is False
    assert input_gates.is_pasted_table("What is the state of ATLAS?") is False
    assert input_gates.is_pasted_table("Explain this table?\n" + table) is False


def test_missing_timezone_gate_triggers_only_on_bare_clock_times():
    for q in (
        "Was ATLAS running at 08:00 on 20 October 2025?",
        "Was ATLAS running at 08.00 on 20 October 2025?",
        "Was ATLAS running at 8 am on 20 October 2025?",
        "Show transitions for ATLAS from 08:00-10:00 on 2025-10-20",
        "State at 2025-10-20T08:00?",
    ):
        hit = input_gates.missing_timezone_gate(q, [])
        assert hit == ("timezone_gate", input_gates.TIMEZONE_GATE_REPLY), f"expected trigger: {q!r}"

    for q in (
        "Was ATLAS running at 08:00 UTC on 20 October 2025?",
        "Was ATLAS running at 08:00 CERN time on 20 October 2025?",
        "Was ATLAS running at 08:00 CEST on 20 October 2025?",
        "Was ATLAS running at 08:00 CET on 20 October 2025?",
        "Was ATLAS running at 08:00 GMT on 20 October 2025?",
        "Was ATLAS running at 08:00 Geneva time?",
        "Was ATLAS running at 08:00 Europe/Zurich?",
        "State at 2025-10-20T08:00Z?",
        "State at 2025-10-20T08:00+02:00?",
        "State at 2025-10-20T08:00-05:00?",
        "Was rate above 1.8 Hz or 2.50 GB/s?",
        "Check v1.20 with deadtime 1.8%",
        "Show transitions over the last 2h or 30 min",
        "What were the last 5 transitions for ATLAS?",
        "CERN time",
    ):
        assert input_gates.missing_timezone_gate(q, []) is None, f"unexpected trigger: {q!r}"

    # History with timezone within last 2 turns (4 messages) suppresses the gate
    recent_hist = [
        {"role": "user", "content": "Was ATLAS running at 08:00 UTC?"},
        {
            "role": "assistant",
            "content": "ATLAS was RUNNING at 2025-10-20 10:00:00 CEST (08:00:00 UTC).",
        },
    ]
    assert input_gates.missing_timezone_gate("What about at 09:00?", recent_hist) is None

    # Gate's own reply in history must NOT count as the user having specified a timezone
    gate_hist = [
        {"role": "user", "content": "Was ATLAS running at 08:00?"},
        {"role": "assistant", "content": input_gates.TIMEZONE_GATE_REPLY},
    ]
    assert input_gates.missing_timezone_gate("CERN time", gate_hist) is None
    assert input_gates.missing_timezone_gate("What about at 09:00?", gate_hist) == (
        "timezone_gate",
        input_gates.TIMEZONE_GATE_REPLY,
    )

    # Timezone older than last 2 turns (more than 4 messages ago) does not suppress the gate
    old_hist = [
        {"role": "user", "content": "Use UTC please"},
        {"role": "assistant", "content": "Okay."},
        {"role": "user", "content": "List partitions"},
        {"role": "assistant", "content": "ATLAS, initial"},
        {"role": "user", "content": "List classes for ATLAS"},
        {"role": "assistant", "content": "RCStateInfo"},
    ]
    assert input_gates.missing_timezone_gate("State at 09:00?", old_hist) == (
        "timezone_gate",
        input_gates.TIMEZONE_GATE_REPLY,
    )

    # Assistant replies always contain CEST/CET/UTC; they must NOT suppress the gate
    assistant_only_tz_hist = [
        {"role": "user", "content": "What were the last 5 transitions for ATLAS?"},
        {
            "role": "assistant",
            "content": "The last transition was at 2025-10-20 08:00:00 CEST (06:00:00 UTC).",
        },
    ]
    assert input_gates.missing_timezone_gate("and at 10:00?", assistant_only_tz_hist) == (
        "timezone_gate",
        input_gates.TIMEZONE_GATE_REPLY,
    )
