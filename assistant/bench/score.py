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


# --- the standard tool-correctness measures, at the level of halves ------------------------------
# Our labels name the half a question needs (now/past/both), not single tools, so a call counts as
# correct when it reaches a needed half. The formulas are those of the two libraries:
# - DeepEval ToolCorrectnessMetric: correctly used tools / total tools called (0..1); extra calls
#   lower the score through the denominator. Default threshold 0.5.
#   https://deepeval.com/docs/metrics-tool-correctness
# - Pydantic Evals ToolCorrectness: pass/fail, every expected tool called; with allow_extra=False
#   (its default) any unexpected call fails. https://pydantic.dev/docs/ai/evals/evaluators/agentic/


def tool_correctness(route: str, calls: list[str]) -> float:
    """DeepEval's formula: share of the calls that reached a needed half (0 if no calls)."""
    import routing
    if not calls:
        return 0.0
    need = NEEDS[route]
    return sum(routing.side_of(c) in need for c in calls) / len(calls)


def tool_check(route: str, sides: set[str], allow_extra: bool = False) -> bool:
    """Pydantic Evals' check: every needed half reached; no other half unless allow_extra."""
    need = NEEDS[route]
    return need <= sides and (allow_extra or sides <= need)
