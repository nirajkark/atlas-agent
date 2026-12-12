import transport


def test_settings_of_both_halves_are_forwarded_and_the_key_is_not(monkeypatch):
    monkeypatch.setenv("WEBIS_URL", "http://127.0.0.1:8081")
    monkeypatch.setenv("PBEAST_REPLAY", "/tmp/fixtures")
    monkeypatch.setenv("AIGW_API_KEY", "secret")
    env = transport.server_transport().env
    assert env["WEBIS_URL"] == "http://127.0.0.1:8081" and env["PBEAST_REPLAY"] == "/tmp/fixtures"
    assert "AIGW_API_KEY" not in env
