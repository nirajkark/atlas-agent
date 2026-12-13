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
    """rows: {'route', 'calls'} (and 'score', else computed); per route and overall: our
    right/extra/wrong counts, mean DeepEval tool correctness and share passing its 0.5
    threshold, and Pydantic Evals' check (strict and with allow_extra)."""
    import routing

    def part(rs):
        if not rs:
            return {}
        tc = [tool_correctness(r["route"], r["calls"]) for r in rs]
        sides = [routing.sides_used(r["calls"]) for r in rs]
        n = len(rs)
        return {"n": n,
                "counts": dict(Counter(r.get("score") or score(r["route"], s)
                                       for r, s in zip(rs, sides))),
                "deepeval_mean": round(sum(tc) / n, 3),
                "deepeval_pass_0.5": round(sum(t >= 0.5 for t in tc) / n, 3),
                "pydantic_strict": round(sum(tool_check(r["route"], s)
                                             for r, s in zip(rs, sides)) / n, 3),
                "pydantic_allow_extra": round(sum(tool_check(r["route"], s, True)
                                                  for r, s in zip(rs, sides)) / n, 3)}
    out = {"all": part(rows)}
    for route in NEEDS:
        out[route] = part([r for r in rows if r["route"] == route])
    return out


def main():
    """Rescore saved runs: python -m bench.score results/raw/routing-*.jsonl"""
    import sys
    for path in sys.argv[1:]:
        rows = [json.loads(line) for line in open(path)]
        print(path)
        print(json.dumps(summary(rows), indent=1))



# --- the standard tool-correctness measures, at the level of halves ------------------------------
# Our labels name the half a question needs (now/past/both), not single tools, so a call counts as
# correct when it reaches a needed half. The formulas are those of the two libraries:
# - DeepEval ToolCorrectnessMetric: correctly used tools / total tools called (0..1); extra calls
#   lower the score through the denominator. Default threshold 0.5. A needed half that was never
#   called is not seen (the denominator is the calls made), so it cannot catch a half comparison.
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


if __name__ == "__main__":
    main()
