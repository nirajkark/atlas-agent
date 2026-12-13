import prompt


def test_prefixed_renames_whole_tool_names_only():
    text = "Use get_state_at, not get_state_at_x; list_partitions(include_states=True)."
    out = prompt.prefixed(text, ["get_state_at", "list_partitions"], "past_")
    assert out == "Use past_get_state_at, not get_state_at_x; past_list_partitions(include_states=True)."


def test_prefixed_prefers_the_longer_name():
    assert prompt.prefixed("get_rate_statistics", ["get_rate", "get_rate_statistics"], "p_") \
        == "p_get_rate_statistics"


def test_drop_rule_removes_the_bullet_and_its_continuation():
    text = "- keep this\n- drop this\n  and this\n- keep that\n"
    assert prompt.drop_rule(text, "drop this") == "- keep this\n- keep that\n"


def test_drop_rule_fails_loudly_when_the_rule_is_gone():
    import pytest
    with pytest.raises(ValueError):
        prompt.drop_rule("- something else\n", "drop this")


def test_routing_rules_name_both_halves_and_the_lag():
    text = prompt.HEADER + prompt.ROUTING
    for words in ("now_*", "past_*", "lags behind", "Never call an archived value current",
                  "both", "unavailable"):
        assert words in text, words
