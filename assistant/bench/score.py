"""Score routing: did an answer read the half (or halves) its question needs?

right: exactly the needed halves; extra: the needed half and the other one too (not wrong, but
a wasted call); wrong: a needed half was not read.
"""

import json
import pathlib
from collections import Counter

QUESTIONS = pathlib.Path(__file__).parent / "routing_questions.json"
NEEDS = {"now": {"now"}, "past": {"past"}, "both": {"now", "past"}}


def questions() -> list[dict]:
    return json.loads(QUESTIONS.read_text())["questions"]


def score(route: str, sides: set[str]) -> str:
    need = NEEDS[route]
    if sides == need:
        return "right"
    return "extra" if need < sides else "wrong"


def summary(rows: list[dict]) -> dict:
    """rows: {'route': ..., 'score': ...}; counts per route and overall."""
    out = {"all": dict(Counter(r["score"] for r in rows))}
    for route in NEEDS:
        out[route] = dict(Counter(r["score"] for r in rows if r["route"] == route))
    return out
