import transport


def test_settings_of_both_halves_are_forwarded_and_the_key_is_not(monkeypatch):
    monkeypatch.setenv("WEBIS_URL", "http://127.0.0.1:8081")
    monkeypatch.setenv("PBEAST_REPLAY", "/tmp/fixtures")
    monkeypatch.setenv("AIGW_API_KEY", "secret")
    env = transport.server_transport().env
    assert env["WEBIS_URL"] == "http://127.0.0.1:8081" and env["PBEAST_REPLAY"] == "/tmp/fixtures"
    assert "AIGW_API_KEY" not in env


def test_meaning_switch_reaches_the_archive_half(monkeypatch):
    """TDAQ_MEANING=off removes DAQ-2's 8 rule tools; DAQ-1 has none."""
    import asyncio
    from fastmcp import Client
    monkeypatch.setenv("TDAQ_MEANING", "off")

    async def names():
        async with Client(transport.server_transport()) as c:
            return {t.name for t in await c.list_tools()}
    off = asyncio.run(names())
    assert len(off) == 35 and "past_get_incident_timeline" not in off
    assert "past_get_state_at" in off and "now_get_run_state" in off


def test_reference_question_end_to_end_on_the_replay(monkeypatch):
    """The project's reference example through the combined server, as a child process."""
    import asyncio
    import pytest
    from fastmcp import Client
    fixtures = transport.HERE.parent / "daq2" / "bench" / "fixtures"
    if not (fixtures / "REF.json").exists():
        pytest.skip("fixtures are not in git; record them with daq2/bench/record.py")
    monkeypatch.setenv("PBEAST_REPLAY", str(fixtures))

    async def ask():
        async with Client(transport.server_transport()) as c:
            r = await c.call_tool("past_get_state_at", {"partition": "ATLAS",
                                  "time": "2025-10-20T08:00", "timezone": "CERN"})
            return r.structured_content
    r = asyncio.run(ask())
    assert r["state"] == "NONE" and r["running"] is False
    assert r["next_running"]["cern_local"] == "2025-10-20 08:16:28 CEST"


def test_both_replays_are_forwarded(monkeypatch):
    monkeypatch.setenv("WEBIS_REPLAY", "/recordings/running.json")
    monkeypatch.setenv("PBEAST_REPLAY", "/fixtures")
    monkeypatch.setenv("TDAQ_SERVER_LOG", "/tmp/server.jsonl")
    env = transport.server_transport().env
    assert env["WEBIS_REPLAY"] == "/recordings/running.json" and env["PBEAST_REPLAY"] == "/fixtures"
    assert env["TDAQ_SERVER_LOG"] == "/tmp/server.jsonl"


def test_server_transport_explicit_meaning_override(monkeypatch):
    monkeypatch.setenv("TDAQ_MEANING", "on")
    assert transport.server_transport(meaning="off").env["TDAQ_MEANING"] == "off"
    assert transport.server_transport(meaning="on").env["TDAQ_MEANING"] == "on"
    assert transport.server_transport().env["TDAQ_MEANING"] == "on"
