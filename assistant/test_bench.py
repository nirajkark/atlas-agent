import routing
from bench import score


def test_score_right_extra_wrong():
    assert score.score("now", {"now"}) == "right"
    assert score.score("now", {"now", "past"}) == "extra"
    assert score.score("now", {"past"}) == "wrong"
    assert score.score("both", {"now"}) == "wrong"
    assert score.score("both", {"now", "past"}) == "right"
    assert score.score("past", set()) == "wrong"


def test_question_set_is_balanced_and_unique():
    qs = score.questions()
    assert len(qs) == 30 and len({q["id"] for q in qs}) == 30
    assert {q["route"] for q in qs} == {"now", "past", "both"}


def test_word_rules_agree_with_the_hand_labels():
    """The notes rely on routing.expected; it must read the labelled questions as labelled."""
    wrong = [(q["id"], routing.expected(q["q"])) for q in score.questions()
             if routing.expected(q["q"]) != q["route"]]
    assert not wrong, wrong
