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
