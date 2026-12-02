"""Evaluation of the DAQ-2 agent; writes evals/<time>-<model>.md for human review.

    uv run python eval_agent.py [-p PARTITION] [-m MODEL]
"""

import argparse
import asyncio
import datetime as dt
import os

from fastmcp import Client

import agent


def questions(p: str, day: str = "20 October 2025") -> list[tuple[str, str]]:
    return [
        ("state at time", f"Was the {p} partition running around 08:00 CERN local time on {day}?"),
        ("same instant in UTC", f"Was {p} running at 06:00 UTC on {day}?"),
        ("missing time zone", f"Was {p} running at 08:00 on {day}?"),
        ("transitions", f"Which state changes did {p} have between 08:00 and 09:00 CERN time on {day}?"),
        ("durations", f"How long was {p} running between 08:00 and 09:00 CERN time on {day}?"),
        ("run number", f"Which run was {p} in at 08:30 CERN time on {day}?"),
        ("rates", f"What were the L1 rate and dead time of {p} at 08:30 CERN time on {day}?"),
        ("rate statistics", f"What was the mean L1 rate of {p} between 08:20 and 08:50 CERN time on {day}?"),
        ("streams", f"Which storage stream of {p} had the highest rate at 08:30 CERN time on {day}?"),
        ("window too large", f"List every state change of {p} in October 2025, CERN time."),
        ("missing partition", f"Was NO_SUCH_PARTITION running at 08:00 UTC on {day}?"),
        ("clock change", f"Was {p} running at 02:30 CERN time on 26 October 2025?"),
        ("present", f"Is {p} running right now?"),
    ]


async def run(partition: str, model: str, day: str):
    async with Client(agent.server_transport()) as client:
        graph = agent.build(model, await agent.mcp_tools(client, True))
        lines = [f"# DAQ-2 evaluation: {model}", "",
                 f"Archive: {os.environ.get('PBEAST_URL', 'default')}", ""]
        for cat, q in questions(partition, day):
            print(f"[{cat}] {q}")
            lines += [f"## [{cat}] {q}", "", await agent.answer(graph, q), "",
                      "**Verdict:** _to fill in_", ""]
    out = agent.HERE / "evals"
    out.mkdir(exist_ok=True)
    path = out / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{model}.md"
    path.write_text("\n".join(lines))
    print("transcript:", path)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("-p", "--partition", default="ATLAS")
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("-d", "--day", default="20 October 2025")
    a = ap.parse_args()
    asyncio.run(run(a.partition, a.model, a.day))
