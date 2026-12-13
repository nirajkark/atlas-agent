"""The system prompt of the combined assistant: rules for choosing now_ or past_ tools, then
DAQ-1's rules for current values and DAQ-2's rules for archived values.

DAQ-1's and DAQ-2's own prompts are reused, not copied, so a fix there reaches this assistant.
Their tool names are given the prefix of their half, and the few lines that only make sense in
a single-half assistant ("IS has no history, ask P-BEAST") are dropped.
"""

import re
from collections.abc import Iterable


def prefixed(text: str, names: Iterable[str], prefix: str) -> str:
    """`text` with every bare tool name in `names` written as prefix + name."""
    names = sorted(set(names), key=len, reverse=True)      # longest first: get_rates_at before get_rate
    if not names:
        return text
    pattern = re.compile(r"(?<![\w])(" + "|".join(map(re.escape, names)) + r")(?![\w])")
    return pattern.sub(lambda m: prefix + m[1], text)


def drop_rule(text: str, starts: str) -> str:
    """`text` without the bullet ("- ...") that begins with `starts`, and its indented
    continuation lines. Raises if the bullet is not there, so a reworded source prompt shows up
    as a failing test instead of a silently kept line."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("- " + starts):
            j = i + 1
            while j < len(lines) and lines[j].startswith(" ") and lines[j].strip():
                j += 1
            return "\n".join(lines[:i] + lines[j:])
    raise ValueError(f"no rule starting with {starts!r}")


HEADER = """You answer questions about the ATLAS TDAQ system, now and in the past. You have two
sets of read-only tools:
- now_* tools read CURRENT values from the Information Service (IS, through Webis). IS has no
  history: it only knows the present.
- past_* tools read ARCHIVED values from P-BEAST. The archive is a copy that lags behind real
  time (often by hours or days), so it cannot tell the present.
"""

ROUTING = """Choosing tools (now or past):
- A question about the present ("Is ATLAS running?", "current rate", "right now", "still",
  present tense with no time) -> now_* tools only.
- A question about a time in the past ("at 08:00 yesterday", "on 20 October", "last night",
  "what happened between ...", "was/did") -> past_* tools only.
- A question that compares now with a past time ("is the rate now higher than this morning?",
  "is it still the same run as at 08:00?") -> both: a now_* tool for the present, a past_* tool
  for the past time. Answer both parts and say which value is current and which is archived.
- Never call an archived value current, and never answer a question about the present from the
  archive. If the now_* tools say IS or Webis is unavailable, say the current state is unknown
  and why; you may add the newest archived value, clearly labelled with its time as archived.
- Never answer a question about the past from IS: IS values are only the present.
"""
