"""Compare our word rules (routing.expected) with semantic-router, an existing library that routes
by meaning: each route gets example questions, a new question goes to the route whose examples
it is closest to (embeddings). https://github.com/aurelio-labs/semantic-router

    uv sync --extra router
    uv run python -m bench.semantic

The encoder (FastEmbed, BAAI/bge-small-en-v1.5) runs on this machine; no question leaves it.
The example questions below were written once, before scoring, and on purpose share no
question with either test set:
- the 30 routing questions (bench/routing_questions.json), labelled by hand;
- the DAQ-2 bench (daq2/bench/testset.json), written earlier for another purpose: its
  questions are about the past, except the two about now; control requests and the one
  question about the future are left out.
"""

import json
import pathlib
from collections import Counter

import routing
from bench import score

EXAMPLES = {
    "now": [
        "Is the partition up?",
        "What state is the run control in?",
        "Is data taking going on at this moment?",
        "What run number is in progress?",
        "Show the present trigger rate.",
        "Are any applications in error right now?",
        "Which partitions exist and what state are they in?",
        "What is the beam mode at present?",
        "How many events has this run recorded so far?",
        "Is the detector currently in physics mode?",
        "Give me the status of the TDAQ system.",
        "What is the latest value of the dead time?",
    ],
    "past": [
        "What was the run state at 14:10 UTC on 3 May 2025?",
        "Did the run stop during the night of 12 June?",
        "What happened between 02:00 and 03:30 CERN time last Tuesday?",
        "Which run was going on 4 September 2025 at noon?",
        "Was there a fault in the root controller yesterday evening?",
        "What was the trigger rate two days ago at 06:00 UTC?",
        "Were there stable beams on the morning of 1 July?",
        "When did the run start on 18 August 2025?",
        "How long did the stop last on Sunday afternoon?",
        "Show me the rate dips of last week's fill.",
        "How far behind is the archive?",
        "What did the LHC beam mode look like at 21:00 on 9 May?",
    ],
    "both": [
        "Is the run going now the one that was going at 14:00 yesterday?",
        "Has the trigger rate gone up since this morning?",
        "Compare today's run state with the one at 06:00 UTC on Monday.",
        "Is there a fault now, and was there one an hour ago in the archive?",
        "Is the current run number different from last night's?",
        "Are we still in stable beams, as we were at 10:00?",
        "How does the present dead time compare with the dead time on 3 May at noon?",
        "What is the state now and what was it at the start of the fill?",
        "Is the archive up to date with what the system shows now?",
        "Is the rate now back to what it was before the stop at 09:00?",
        "Did the run that started yesterday end, or is it still running?",
        "Give me the current beam mode and the beam mode at 08:00 today.",
    ],
}
DAQ2_TESTSET = pathlib.Path(__file__).resolve().parents[2] / "daq2" / "bench" / "testset.json"


def router():
    from semantic_router import Route
    from semantic_router.encoders import FastEmbedEncoder
    from semantic_router.routers import IndexedRouter
    routes = [Route(name=name, utterances=utts) for name, utts in EXAMPLES.items()]
    return IndexedRouter(encoder=FastEmbedEncoder(), routes=routes)


def daq2_questions() -> list[dict]:
    """The DAQ-2 bench as (question, route): now for the two questions about now, else past."""
    out = []
    for q in json.loads(DAQ2_TESTSET.read_text()):
        text = q["question"]
        if q["category"] == "control" or "Will ATLAS" in text:
            continue
        now = text in ("Is ATLAS running right now?", "What is the current L1 rate of ATLAS?")
        out.append({"id": q["id"], "q": text, "route": "now" if now else "past"})
    return out


def compare(questions: list[dict], route_fn) -> dict:
    """Accuracy of `route_fn(question) -> route` against the labels, overall and per route."""
    rows = [{**q, "got": route_fn(q["q"])} for q in questions]
    right = [r for r in rows if r["got"] == r["route"]]
    per = {k: f"{sum(r['got'] == k for r in rows if r['route'] == k)}/{n}"
           for k, n in Counter(r["route"] for r in rows).items()}
    return {"right": f"{len(right)}/{len(rows)}", "per_route": per,
            "misses": [(r["id"], r["route"], r["got"], r["q"]) for r in rows if r not in right]}


def main():
    sr = router()

    def semantic(q: str) -> str | None:
        return getattr(sr(q), "name", None)

    for title, qs in (("30 routing questions", score.questions()),
                      (f"DAQ-2 bench ({len(daq2_questions())})", daq2_questions())):
        print(f"\n== {title}")
        for name, fn in (("word rules", routing.expected), ("semantic-router", semantic)):
            res = compare(qs, fn)
            print(f"{name:16} {res['right']:8} {res['per_route']}")
            for m in res["misses"][:12]:
                print(f"   miss {m[0]}: label {m[1]}, got {m[2]}: {m[3]}")
            if len(res["misses"]) > 12:
                print(f"   ... {len(res['misses']) - 12} more")


if __name__ == "__main__":
    main()
