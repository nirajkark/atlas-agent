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
    assert len(off) == 32 and "past_get_incident_timeline" not in off
    assert "past_get_state_at" in off and "now_get_run_state" in off
