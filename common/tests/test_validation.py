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


def test_meta_questions_and_greetings():
    for q in (
        "What are the available tools?",
        "what are the list of tools you have",
        "what tools do you have?",
        "show me your tools",
        "what these tools are needed for? - `get_series`",
        "What does get_state_at do?",
    ):
        assert validation.is_tool_meta_question(q) is True, q
    assert validation.is_tool_meta_question("Was ATLAS running at 08:00 UTC?") is False

    assert validation.is_greeting_or_chitchat("I am Luigi") is True
    assert validation.is_greeting_or_chitchat("hello!") is True
    assert validation.is_greeting_or_chitchat("Is ATLAS running?") is False
