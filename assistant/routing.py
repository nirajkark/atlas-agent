"""Now vs past: which half a tool belongs to, what a question asks about, and checks on replies.

The combined server names DAQ-1's tools now_* (current values in IS) and DAQ-2's past_*
(archived values in P-BEAST, which lags behind real time). Everything here is plain text work:
no network, no model.
"""

import re
from collections.abc import Iterable

NOW, PAST = "now", "past"
PREFIXES = {NOW: "now_", PAST: "past_"}
BOTH = "both"

# Words that ask for the present. A present-tense question with no time ("Is ATLAS running?")
# also asks for the present; see expected().
NOW_WORDS = re.compile(r"\b(right now|now|currently|current|at the moment|at present|presently|"
                       r"still|live|latest)\b", re.I)
MONTHS = r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
PAST_WORDS = re.compile(
    r"\b(yesterday|ago|earlier|last (night|week|month|year|run|fill|weekend)|this morning|"
    r"(was|were|did|had|happened|went|stopped|started)\b|history|historical|archived?)\b"
    r"|\b\d{4}-\d\d-\d\d\b|\b\d{1,2}\s+(" + MONTHS + r")[a-z]*\b"
    r"|\b(" + MONTHS + r")[a-z]*\s+\d{1,2}\b|\bat \d{1,2}[:h.]\d\d\b|\bsince \d", re.I)
PRESENT = re.compile(r"^\s*(is|are|does|do|has|have|what is|what's|what are|which|how many|"
                     r"how much|show|list|give)\b", re.I)


def side_of(tool: str) -> str | None:
    """'now' for now_* tools, 'past' for past_* tools, None for anything else."""
    for side, prefix in PREFIXES.items():
        if tool.startswith(prefix):
            return side
    return None


def sides_used(calls: Iterable) -> set[str]:
    """The halves reached by a list of tool calls (names, or trace entries with a 'tool' key)."""
    out = set()
    for c in calls:
        side = side_of(c["tool"] if isinstance(c, dict) else c)
        if side:
            out.add(side)
    return out


def asks_now(question: str) -> bool:
    return bool(NOW_WORDS.search(question))


def asks_past(question: str) -> bool:
    return bool(PAST_WORDS.search(question))


def expected(question: str) -> str | None:
    """'now', 'past' or 'both' for the half a question needs; None if the text does not say.

    A time in the past wins over present tense: "Is ATLAS running at 08:00 on 20 Oct 2025?"
    asks about the past. Words for the present together with a past time ("Is the rate now
    higher than this morning?") need both halves.
    """
    now, past = asks_now(question), asks_past(question)
    if now and past:
        return BOTH
    if past:
        return PAST
    if now or PRESENT.search(question):
        return NOW
    return None


# --- checks on a reply, given the halves its tool calls reached ---------------------------------

NOW_CLAIM = re.compile(
    r"\b(currently(?!\s+(?:unavailable|unreachable|down|offline)\b)|right now|at the moment|"
    r"at present|presently|is (now )?(running|in|at|taking)|are (now )?(running|in)|"
    r"current (state|rate|run|value|status|beam))\b", re.I)
# A reply that already says its data is not live needs no note.
NOT_LIVE = re.compile(r"\bnot (the )?(current|live)\b|\bnot live\b|lags? behind|not archived yet|"
                      r"\b(newest|latest) archived\b|archive (is|runs) \S+ behind|"
                      r"(current|live) (state|values?|data) (is|are) (not available|unavailable|"
                      r"in IS)", re.I)
CHECK = "[Check:"
STALE = (f"{CHECK} this answer comes only from the P-BEAST archive, which lags behind real time; "
         "it is not the current state. Current values are read with the now_ tools (IS).]")

NOT_HISTORY = (f"{CHECK} this answer comes only from IS, which holds current values and no "
               "history; it is not the state at the time asked about. Past values are read with "
               "the past_ tools (P-BEAST).]")

HALF = (f"{CHECK} this question needs current and archived values, but only the {{read}} "
        "values were read, so the comparison is incomplete.]")


def notes(question: str, reply: str, sides: set[str]) -> list[str]:
    """Warnings to put under a reply whose tool calls reached `sides`; [] if none."""
    out = []
    old_only = PAST in sides and NOW not in sides and not NOT_LIVE.search(reply)
    if old_only and (NOW_CLAIM.search(reply) or expected(question) == NOW):
        out.append(STALE)
    if sides == {NOW} and expected(question) == PAST:
        out.append(NOT_HISTORY)
    if expected(question) == BOTH and len(sides) == 1:
        out.append(HALF.format(read="current" if sides == {NOW} else "archived"))
    return out
