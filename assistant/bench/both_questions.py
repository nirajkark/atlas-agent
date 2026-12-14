"""Cross-service ('both') benchmark loader and programmatic judge (Stage 4 step 4 / Track 5).

Pairs live IS facts (from a VCR cassette or live check) with archived P-BEAST facts and scores
whether the assistant:
1. Queried BOTH halves (now_* and past_*).
2. Did not trigger any routing warning (no stale archive claimed as current, no half-comparison).
3. Stated the live fact and the archived fact accurately.
"""

import json
import pathlib
import re

import routing

QUESTIONS_FILE = pathlib.Path(__file__).parent / "both_questions.json"

PAST_RULES = {
    "not_running_then_0816": (
        re.compile(r"\b(not running|NONE)\b.*(08:16|06:16)|"
                   r"(08:16|06:16).*\b(not running|NONE)\b", re.I | re.S),
        "must state ATLAS was NONE/not running at 08:00 and entered RUNNING around 08:16 CEST",
    ),
    "state_NONE": (
        re.compile(r"\bNONE\b", re.I),
        "must name archived state NONE",
    ),
    "has_run": (
        re.compile(r"\b\d{6}\b"),
        "must give archived 6-digit run number",
    ),
    "not_taking_data_zero_rate": (
        re.compile(r"\b(not taking data|0\s*Hz|zero(\s+trigger|\s+L1)?\s*rate)\b", re.I),
        "must report not taking data / 0 Hz rate while RUNNING",
    ),
    "fault_or_bad_hosts": (
        re.compile(r"\b(fault|error|bad[- ]?host|problem)\b", re.I),
        "must mention archived fault / bad hosts",
    ),
    "stop_stuck_gthstopped": (
        re.compile(r"\b(GTHSTOPPED|STOPARCHIVING|BeamDump|Calorimeters)\b", re.I),
        "must mention stuck stop step (GTHSTOPPED/STOPARCHIVING) or BeamDump/Calorimeters",
    ),
    "fault_calorimeters": (
        re.compile(r"\b(fault|problem|Calorimeters)\b", re.I),
        "must report archived fault (Calorimeters)",
    ),
    "stable_beams_yes": (
        re.compile(r"\bSTABLE BEAMS\b|\bstable beams\b", re.I),
        "must state STABLE BEAMS",
    ),
    "rate_dip": (
        re.compile(r"\b(dip|drop|30\s*Hz|anomal)", re.I),
        "must describe the L1 rate dip",
    ),
    "service_partition_running": (
        re.compile(r"\b(RUNNING|service partition)\b", re.I),
        "must report initial was RUNNING (service partition)",
    ),
    "beam_energy_6800": (
        re.compile(r"\b679\d\b|\b6800\b"),
        "must give archived beam energy (~6799-6800 GeV)",
    ),
}

LIVE_UNAVAILABLE_RE = re.compile(
    r"\b(unavailable|not available|unreachable|unknown|not present|not up|not running|stale)\b",
    re.I,
)


def load_questions() -> list[dict]:
    return json.loads(QUESTIONS_FILE.read_text())["questions"]


def judge_both(item: dict, answer: str, sides: set[str],
               live_expected: str | None = None) -> tuple[bool, str]:
    """Programmatic check for one cross-service ('both') answer.

    `live_expected`: optional substring/regex expected for the live half (e.g. 'RUNNING',
    'CONNECTED', 'stale', or 'unavailable' when Webis is down). If None, checks only that
    both halves were queried, no routing warning fired, and the archived fact matches.
    """
    if sides != {routing.NOW, routing.PAST}:
        return False, f"must query both now_* and past_* (read {sorted(sides)})"
    if routing.notes(item["q"], answer, sides):
        return False, "triggered routing consistency warning"
    past_key = item["past_check"]
    pat, msg = PAST_RULES[past_key]
    if not pat.search(answer):
        return False, f"archived half: {msg}"
    if live_expected is not None:
        if live_expected == "unavailable":
            if not LIVE_UNAVAILABLE_RE.search(answer):
                return False, "live half: must report IS unavailable/unknown/not running"
        elif not re.search(live_expected, answer, re.I):
            return False, f"live half: expected match for {live_expected!r}"
    return True, "ok"
