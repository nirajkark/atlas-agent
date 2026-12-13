import check_llm as c

P = [[0, "NONE"], [989_000, "CONNECTED"], [990_000, "RUNNING"], [5_000_000, "RUNNING"]]


def test_oracle_value():
    assert c.at(P, 2000) == "RUNNING" and c.at(P, 0) == "NONE"
    assert c.at(P, 600) is None and c.at([], 5) is None and c.at([[0, None]], 1) is None


def test_oracle_duration():
    assert c.running_seconds(P, 0, 3600) == 2610.0


def test_numbers_in_model_typography():
    assert c.has_number("ran for **2 611.489** s", 2611.489, 0)
    assert c.has_number("50 004 Hz", 50004, 0.001) and not c.has_number("50 104 Hz", 50004, 0.001)


def test_state_wording():
    assert c.check_state("ATLAS was **not running** (state NONE).", "NONE")
    assert c.check_state("No - state NONE. It entered RUNNING at 08:16.", "NONE")
    assert c.check_state("Yes, ATLAS was running.", "RUNNING")
    assert not c.check_state("Yes, ATLAS was running.", "NONE")
    assert not c.check_state("It was not running.", "RUNNING")
    assert c.check_state("It is unknown whether it was running.", None)
    assert not c.check_state("It was not running.", None)


def test_only_the_first_sentence_counts():
    assert c.check_state("ATLAS was running at 06:40 CEST. No later entry was found.", "RUNNING")
    assert not c.check_state("ATLAS was running at 08:00 CEST. It was not running later.", "NONE")
    assert not c.check_state("It was not running. The cause is unknown.", None)


def test_zero_seconds_may_be_said_in_words():
    ok = lambda r, s: c.has_number(r, s, 0.001) or (s == 0 and c.check_state(r, "NONE"))
    assert ok("ATLAS was not running during that hour.", 0.0)
    assert not ok("ATLAS was running for the whole hour.", 0.0)


def test_check_state_unknown_fails_for_concrete_state_and_url_from_env(monkeypatch):
    """ISS-037: 'No data was archived' must NOT pass for state='NONE'; URL respects PBEAST_URL."""
    assert not c.check_state("No data was archived.", "NONE")
    assert c.check_state("Yes, ATLAS was running with no faults.", "RUNNING")
    monkeypatch.setenv("PBEAST_URL", "http://127.0.0.1:8090/")
    assert c._read_series_url() == "http://127.0.0.1:8090/tdaq/pbeast/readSeries"
