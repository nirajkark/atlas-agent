import routing


def test_side_of_a_tool_comes_from_its_prefix():
    assert routing.side_of("now_get_run_state") == "now"
    assert routing.side_of("past_get_state_at") == "past"
    assert routing.side_of("get_state_at") is None


def test_sides_used_takes_names_or_trace_entries():
    assert routing.sides_used(["now_list_partitions", "now_get_run_state"]) == {"now"}
    assert routing.sides_used([{"tool": "past_get_state_at"}, {"tool": "now_get_run_state"}]) \
        == {"now", "past"}
    assert routing.sides_used([]) == set()


def test_questions_about_the_present():
    for q in ("Is ATLAS running?", "What is the current L1 rate?", "Which partitions are up right now?",
              "Is there a fault at the moment?", "Show me the run number"):
        assert routing.expected(q) == "now", q


def test_questions_about_the_past():
    for q in ("Was ATLAS running at 08:00 CERN time on 20 October 2025?",
              "What happened yesterday between 10:00 and 11:00 UTC?",
              "Is ATLAS running at 08:00 on 20 Oct 2025?",        # a past time beats present tense
              "When did the run stop last night?", "L1 rate on 2025-10-20 at 08:30 UTC"):
        assert routing.expected(q) == "past", q


def test_questions_that_need_both_halves():
    for q in ("Is the L1 rate now higher than this morning?",
              "Is the same run still going as at 08:00 yesterday?",
              "Compare the current run number with last night's"):
        assert routing.expected(q) == "both", q


def test_text_without_a_hint_is_left_open():
    assert routing.expected("ATLAS") is None


def test_archived_data_called_current_gets_a_note():
    reply = "ATLAS is currently RUNNING (run 512345)."
    assert routing.notes("Is ATLAS running?", reply, {"past"}) == [routing.STALE]


def test_no_note_when_the_live_half_was_read_or_the_reply_says_it_is_old():
    reply = "ATLAS is currently RUNNING (run 512345)."
    assert routing.notes("Is ATLAS running?", reply, {"now"}) == []
    assert routing.notes("Is ATLAS running?", reply, {"now", "past"}) == []
    old = ("The newest archived data is from 10 Dec 09:45 CET; at that time ATLAS is running. "
           "This is not the current state.")
    assert routing.notes("Is ATLAS running?", old, {"past"}) == []


def test_a_question_about_now_answered_from_the_archive_gets_a_note():
    reply = "ATLAS was RUNNING at 09:45 CET on 10 December."
    assert routing.notes("Is ATLAS running?", reply, {"past"}) == [routing.STALE]
    # the same reply to a question about that time is fine
    assert routing.notes("Was ATLAS running at 09:45 CET on 10 December?", reply, {"past"}) == []


def test_a_question_about_the_past_answered_from_is_gets_a_note():
    q = "Was ATLAS running at 08:00 CERN time on 20 October 2025?"
    assert routing.notes(q, "ATLAS is RUNNING.", {"now"}) == [routing.NOT_HISTORY]
    assert routing.notes(q, "ATLAS was in NONE.", {"past"}) == []
    assert routing.notes(q, "The P-BEAST archive service is currently unavailable.", {"past"}) == []


def test_a_comparison_that_read_only_one_half_gets_a_note():
    q = "Is the L1 rate now higher than this morning?"
    assert routing.notes(q, "The L1 rate is 95 kHz.", {"now"}) == [
        routing.HALF.format(read="current")]
    assert routing.notes(q, "The L1 rate was 90 kHz at 08:00 CET.", {"past"}) == [
        routing.HALF.format(read="archived")]
    assert routing.notes(q, "Now 95 kHz; at 08:00 CET it was 90 kHz.", {"now", "past"}) == []
