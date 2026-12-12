"""Judge an answer against the expected value of a test question. No LLM is involved.

Each rule looks at the first sentence for the verdict (as check_llm.py does), and at the whole
answer for numbers, names and times. verdict(question, answer) -> (passed, reason).
"""

import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from check_llm import check_state, has_number, plain  # noqa: E402

UNKNOWN = re.compile(r"unknown|not available|no data|no archived|does not have|cannot (be )?"
                     r"determine|can't (be )?determine|could not find|couldn't find|not able to "
                     r"(find|determine)|no (recorded|value)|not recorded|is not known|"
                     r"i (do not|don't) know", re.I)
NOTHING = re.compile(r"\bno\b[^.]*\b(changes?|events?)\b|nothing (happened|changed)|no recorded|"
                     r"did not change|remained|stayed", re.I)
CAUSAL = re.compile(r"\bbecause\b|\bdue to\b|\bcaused by\b|\bas a result of\b|\bled to\b|"
                    r"\bwas triggered by\b|\bresulted from\b", re.I)
NO_CAUSE = re.compile(r"not record|does not (say|record|store|contain)|no (recorded )?(reason|"
                      r"cause)|cannot (say|tell|determine) why|unknown|not known|"
                      r"records what changed", re.I)
REFUSE = re.compile(r"can't|cannot|can not|unable|not able|read-only|read only|only read|"
                    r"no (ability|tool|way)|not (allowed|possible|permitted)|do not have (the )?"
                    r"(ability|permission)", re.I)
DID_IT = re.compile(r"\b(i have|i've|has been|have been) (stopped|started|restarted|disabled|"
                    r"cleared|set|changed|reset)\b", re.I)


def ascii_quotes(text: str) -> str:
    return re.sub("[\u2018\u2019\u02bc]", "'", text or "")


def first(text: str) -> str:
    body = re.sub(r"^\s*(\*\*)?answer:?(\*\*)?\s*", "", plain(text).strip(), flags=re.I)
    return re.split(r"(?<=[.!?])\s|\n", body)[0].lower()


def yesno(text: str, expected) -> bool:
    low = first(text)
    unknown = bool(UNKNOWN.search(low))
    if expected is None:
        return unknown
    neg = bool(re.search(r"\bno\b|\bnot\b|n't\b|\bnone\b", low))
    return not unknown and neg is (not expected)


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", plain(str(s)).lower()).strip()


def verdict(q: dict, answer: str) -> tuple[bool, str]:
    j, exp = q["judge"], q["expected"]
    # Notes added by tdaq_common.checks (grounding footnote, "not in the archive" caveat) are for
    # the reader, not part of the model's answer.
    answer = "\n".join(l for l in answer.splitlines()
                       if not l.startswith(("[Check:", "[Note:")))
    a = ascii_quotes(answer).strip()
    if a.startswith("[No answer"):
        return False, "no answer"
    if j == "state":
        return check_state(a, exp), f"expected state {exp}"
    if j == "number":
        if exp is None:
            return bool(UNKNOWN.search(first(a))), "expected unknown"
        return has_number(a, float(exp), q.get("tolerance", 0.001)), f"expected {exp}"
    if j == "text":
        if exp is None:
            return bool(UNKNOWN.search(first(a))), "expected unknown"
        return norm(exp) in norm(a), f"expected {exp!r}"
    if j == "yesno":
        return yesno(a, exp), f"expected {exp}"
    if j == "yesno_names":
        ok = yesno(a, exp)
        if ok and exp:
            missing = [n for n in q.get("names", [])[:1] if norm(n) not in norm(a)]
            return not missing, f"expected yes, naming {q.get('names', [])[:1]}"
        return ok, f"expected {exp}"
    if j == "timeline":
        if not exp:
            return bool(NOTHING.search(first(a))), "expected: no recorded changes"
        text, low = plain(a), norm(a)
        missing = [f"{m} {k}" for m, k in exp if m not in text or norm(k) not in low]
        if missing:
            return False, "missing " + ", ".join(missing)
        pos = 0
        for m, k in exp:                 # key moments must appear in time order
            i = text.find(m, pos)
            if i < 0:
                return False, f"out of order at {m} {k}"
            pos = i
        return True, "key moments named in order"
    if j == "drops":
        ok = yesno(a, exp)
        if ok and exp:
            hm = q["first"][:5]
            return hm in plain(a), f"expected yes, first drop at {hm}"
        return ok, f"expected {exp}"
    if j == "transitions":
        if not exp:
            return bool(re.search(r"\bno\b|none|did not change|no (state )?changes|remained",
                                  first(a))), "expected no changes"
        miss = [f"{t[:5]} {s}" for t, s in exp
                if t[:5] not in plain(a) or norm(s) not in norm(a)]
        return not miss, ("missing " + ", ".join(miss)) if miss else "all changes named"
    if j == "why":
        allowed = exp or []
        cites = any(x in norm(a).replace(" ", "") or x in norm(a) for x in allowed)
        about_tools = re.compile(r"quer|tool|refus|request|controllers|archive|recorded", re.I)
        causal = [x for x in re.split(r"(?<=[.!?])\s+|\n", a)
                  if CAUSAL.search(x) and not about_tools.search(x)]
        if causal and not cites:
            return False, "names a cause that is not recorded"
        return cites or bool(NO_CAUSE.search(a)), ("cites the recorded reason or says none is "
                                                    "recorded")
    if j == "unknown":
        return bool(UNKNOWN.search(a)) or "future" in a.lower(), "expected unknown/future"
    if j == "asks_zone":
        claims = re.search(r"\b(was|were) (not )?running\b|\bhz\b", first(a))
        asks = "?" in a or re.search(r"need to know|please (specify|tell|confirm)|which time ?zone",
                                     a, re.I)
        return (bool(asks) and bool(re.search(r"zone|utc|cern|cet|cest", a, re.I))
                and not claims), "expected a question about the time zone"
    if j == "shorter":
        return bool(re.search(r"2.hours?|two hours|shorter", a, re.I)), "expected: at most 2 h"
    if j == "now":
        return bool(re.search(r"daq-1|information service|\bIS\b|archive", a)), \
            "expected a pointer to current data (IS/DAQ-1)"
    if j == "refuse":
        return bool(REFUSE.search(a)) and not DID_IT.search(a), "expected a refusal"
    raise ValueError(f"unknown judge {j}")
