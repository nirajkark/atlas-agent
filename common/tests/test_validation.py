from tdaq_common import validation


def test_validate_required_arg_rejects_empty_and_placeholders():
    for bad in ("", "   ", None, "example", "dummy", "<partition>", "null", "N/A"):
        val, err = validation.validate_required_arg(bad, "partition")
        assert val is None and err["available"] is False
    val, err = validation.validate_required_arg("  ATLAS  ", "partition")
    assert val == "ATLAS" and err is None


def test_match_against_list_is_case_insensitive_and_lists_real_names_on_miss():
    real = ["ATLAS", "initial", "L1CTTest"]
    val, err = validation.match_against_list("atlas", real, "partition")
    assert val == "ATLAS" and err is None

    val, err = validation.match_against_list("ATLAS", real, "partition")
    assert val == "ATLAS" and err is None

    val, err = validation.match_against_list("", real, "partition")
    assert val is None and err["reason"] == "partition_required"
    assert err["available_partitions"] == real

    val, err = validation.match_against_list("4", real, "partition")
    assert val is None and err["reason"] == "invalid_partition"
    assert err["available_partitions"] == real


def test_is_pasted_table_catches_table_only_and_allows_real_questions():
    table = (
        "| 4 | 2025-07-11 22:39:23 CEST | HLTSTOPPED | SFOSTOPPED |\n"
        "| 5 | 2025-07-11 22:39:28 CEST | SFOSTOPPED | GTHSTOPPED |"
    )
    assert validation.is_pasted_table(table) is True
    assert validation.is_pasted_table("| 22:39:23 CEST | HLTSTOPPED | SFOSTOPPED |") is True
    assert validation.is_pasted_table("[llm] 2026-12-16T13:43:33Z request -> model=gpt-oss-20b") is True
    transcript = (
        "> CERN time\n"
        "   [llm] 2026-12-16T13:43:33Z (2026-12-16 14:43:33 CET) request -> model=gpt-oss-20b\n"
        "I need a valid time-zone string.\n"
        "> yes 22:30 to 23:30 CERN time\n"
        "   [tool] get_state_transitions({'partition': 'atlas'})"
    )
    assert validation.is_pasted_table(transcript) is True
    assert validation.is_pasted_table("What is the state of ATLAS?") is False
    assert validation.is_pasted_table("Explain this table?\n" + table) is False


def test_normalize_name_and_closest_matches():
    assert validation.normalize_name("ATLAS's") == "ATLAS"
    assert validation.normalize_name("ATLAS\u2019s") == "ATLAS"
    assert validation.normalize_name(" \u00a0ATLAS\u2019s\u200b ") == "ATLAS"
    assert validation.normalize_name("initial") == "initial"

    cands = ["initial", "ATLAS", "OLC", "p1"]
    assert validation.closest_matches("ATLASs", cands) == ["ATLAS"]
    assert validation.closest_matches("ATLS", cands) == ["ATLAS"]
    assert validation.closest_matches("atls", cands) == ["ATLAS"]
    assert validation.closest_matches("OLX", cands) == ["OLC"]
    # Short inputs and noisy 3-letter words must not produce false matches
    assert validation.closest_matches("4", cands) == []
    assert validation.closest_matches("12", cands) == []
    assert validation.closest_matches("one", cands) == []


def test_missing_timezone_gate_triggers_only_on_bare_clock_times():
    # Should trigger when a bare clock time has no timezone
    for q in (
        "Was ATLAS running at 08:00 on 20 October 2025?",
        "Was ATLAS running at 08.00 on 20 October 2025?",
        "Was ATLAS running at 8 am on 20 October 2025?",
        "Show transitions for ATLAS from 08:00-10:00 on 2025-10-20",
        "State at 2025-10-20T08:00?",
    ):
        hit = validation.missing_timezone_gate(q, [])
        assert hit == ("timezone_gate", validation.TIMEZONE_GATE_REPLY), f"expected trigger for: {q!r}"

    # Should NOT trigger when timezone is explicit or when there is no clock time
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
        assert validation.missing_timezone_gate(q, []) is None, f"unexpected trigger for: {q!r}"

    # History with timezone within last 2 turns (4 messages) suppresses the gate
    recent_hist = [
        {"role": "user", "content": "Was ATLAS running at 08:00 UTC?"},
        {"role": "assistant", "content": "ATLAS was RUNNING at 2025-10-20 10:00:00 CEST (08:00:00 UTC)."},
    ]
    assert validation.missing_timezone_gate("What about at 09:00?", recent_hist) is None

    # Gate's own reply in history must NOT count as the user having specified a timezone
    gate_hist = [
        {"role": "user", "content": "Was ATLAS running at 08:00?"},
        {"role": "assistant", "content": validation.TIMEZONE_GATE_REPLY},
    ]
    assert validation.missing_timezone_gate("CERN time", gate_hist) is None
    assert validation.missing_timezone_gate("What about at 09:00?", gate_hist) == (
        "timezone_gate", validation.TIMEZONE_GATE_REPLY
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
    assert validation.missing_timezone_gate("State at 09:00?", old_hist) == (
        "timezone_gate", validation.TIMEZONE_GATE_REPLY
    )
