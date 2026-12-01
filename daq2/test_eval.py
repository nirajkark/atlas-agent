import eval_agent


def test_questions_cover_the_failure_modes():
    cats = {c for c, _ in eval_agent.questions("X")}
    assert {"missing time zone", "window too large", "clock change", "missing partition"} <= cats
