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


def combined_names():
    import asyncio
    from fastmcp import Client
    import server
    async def go():
        async with Client(server.mcp) as c:
            return [t.name for t in await c.list_tools()]
    return asyncio.run(go())


def test_system_prompt_has_routing_then_both_halves():
    text = prompt.system_prompt(combined_names(), meaning=True)
    assert text.index("Choosing tools") < text.index("Current values (now_") \
        < text.index("Archived values (past_")
    assert "now_list_partitions(include_states=True)" in text
    assert "past_get_state_at" in text and "past_get_incident_timeline" in text


def test_single_half_redirects_are_gone():
    text = prompt.system_prompt(combined_names(), meaning=True)
    assert "IS holds only CURRENT values" not in text
    assert "Exceptions where you must NOT call a tool" not in text
    assert "Missing timezone:" in text and "do NOT call any tool" in text


def test_every_tool_the_prompt_names_exists_and_none_is_left_bare():
    import re
    names = combined_names()
    text = prompt.system_prompt(names, meaning=True)
    named = set(re.findall(r"\b(?:now|past)_[a-z_]+[a-z]\b", text))
    assert named, "the prompt names no tools"
    assert named <= set(names), named - set(names)
    bare = {n.split("_", 1)[1] for n in names}
    left = {b for b in bare if re.search(r"(?<![\w])" + re.escape(b) + r"(?![\w])", text)}
    assert not left, f"tool names without now_/past_: {left}"


def test_meaning_off_names_none_of_the_rule_tools():
    import backends
    rule_tools = {f"past_{n}" for n in backends.daq2().MEANING_TOOLS}
    on = prompt.system_prompt(combined_names(), meaning=True)
    off = prompt.system_prompt(combined_names(), meaning=False)
    assert any(t in on for t in rule_tools)
    assert not [t for t in rule_tools if t in off]
    assert "Choosing tools" in off           # the routing rules do not depend on the switch


def test_single_half_scoped_prompts_omit_the_other_half():
    names = combined_names()
    now_only = [n for n in names if n.startswith("now_")]
    past_only = [n for n in names if n.startswith("past_")]

    now_text = prompt.system_prompt(now_only, meaning=True)
    assert "now_get_run_state" in now_text
    assert "past_" not in now_text
    assert "Archived values" not in now_text

    past_text = prompt.system_prompt(past_only, meaning=True)
    assert "past_get_state_at" in past_text
    assert "now_" not in past_text
    assert "Current values" not in past_text


def test_coordinator_prompt_names_both_specialists():
    text = prompt.coordinator_prompt()
    assert "ask_live_is" in text and "ask_archived_pbeast" in text
    assert "Never call an archived value current" in text
