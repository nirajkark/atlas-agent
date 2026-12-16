from tdaq_common.vocabulary import VOCABULARY


def test_every_vocabulary_entry_names_its_source():
    entries = [e for e in VOCABULARY.split("\n- ")[1:]]
    assert len(entries) >= 10
    for e in entries:
        assert "[" in e and e.rstrip().endswith("]"), e


def test_vocabulary_covers_the_run_control_states():
    for state in ("NONE", "INITIAL", "CONFIGURED", "CONNECTED", "RUNNING", "ABSENT"):
        assert state in VOCABULARY
