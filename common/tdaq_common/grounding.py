"""Grounding check: every number and clock time in an answer must come from a tool result
(or from the question).

This replaces guessing from wording: a value the tools never returned is either invented or
computed by the model. Rounding and unit prefixes are allowed (92345 Hz may be written
"92 kHz", 0.018 may be "1.8 %", 942 s may be "15.7 min"); a time written with a zone must
appear with that zone (catches "23:31:42 CEST" copied from a UTC field).
"""

import json
import re

# Model typography: non-breaking hyphens and spaces, thin spaces.
_DASHES = re.compile("[‐-―−]")
_SPACES = re.compile("[    ]")

TIME = re.compile(r"(?<![\d.])(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(?![\d])"
                  r"(?:\s*\(?\s*(CEST|CET|UTC|GMT|Z)\b)?")
# A source time: "08:00:00 CEST", "2025-10-20 06:00:00 UTC", "...T06:00:00+00:00".
SOURCE_TIME = re.compile(r"(?<![\d.])(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?"
                         r"(?:\s*(CEST|CET|UTC|GMT)\b|([+-]\d{2}:\d{2}|Z)\b)?")
OFFSETS = {"+00:00": "UTC", "Z": "UTC", "+01:00": "CET", "+02:00": "CEST"}
NUMBER = re.compile(r"(?<![\w.:\-/])(\d{1,3}(?:[,' ]\d{3})+|\d+)(\.\d+)?(?![\w:]|\.\d)")
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b")
LIST_MARK = re.compile(r"^\s*\d+[.)]\s", re.M)
# Unit factors a model may apply to a tool value (k, M, G, %, s -> min/h, h -> min ...).
SCALES = (1, 1e-3, 1e-6, 1e-9, 1e3, 1e6, 100, 0.01, 1 / 60, 1 / 3600, 60, 3600, 1 / 1024,
          1 / 1024 ** 2, 1 / 1024 ** 3)
SMALL = 2           # 0, 1 and 2 are too common ("2 hours", "1 controller") to check


def _plain(text: str) -> str:
    text = _SPACES.sub(" ", _DASHES.sub("-", text))
    return text.replace("*", "").replace("`", "")


def _zone(z: str | None, off: str | None = None) -> str | None:
    if z:
        return "UTC" if z in ("GMT", "Z") else z
    return OFFSETS.get(off or "")


def _numbers(text: str) -> set[float]:
    out = set()
    for m in re.finditer(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", text):
        try:
            out.add(abs(float(m[0])))
        except ValueError:
            pass
    return out


def sources_of(question: str, results) -> str:
    """One text of everything the answer may rest on."""
    parts = [question]
    for r in results:
        parts.append(r if isinstance(r, str) else json.dumps(r, ensure_ascii=False, default=str))
    return _plain("\n".join(parts))


def _close(x: float, written: str, values: set[float]) -> bool:
    whole, _, frac = written.partition(".")
    if frac:
        tol = 0.5 * 10 ** -len(frac)
    else:
        digits = whole.lstrip("0") or "0"
        tol = 0.5 * 10 ** (len(digits) - len(digits.rstrip("0"))) if x else 0.5
    tol += 1e-9
    return any(abs(x - v * s) <= tol for v in values for s in SCALES)


def _source_times(sources: str) -> dict:
    """(hour, minute, second or None) -> zone labels the sources give that clock time."""
    out: dict = {}
    for m in SOURCE_TIME.finditer(sources):
        out.setdefault((int(m[1]), m[2], m[3]), set()).add(_zone(m[4], m[5]))
    return out


def _zones_of(src_times: dict, h: int, mm: str, ss: str | None) -> set:
    return set().union(*[v for (sh, sm, s), v in src_times.items()
                         if sh == h and sm == mm and (ss is None or s == ss)] or [set()])


def repair_zones(answer: str, sources: str) -> tuple[str, list[str]]:
    """Correct a wrong zone label on a time copied from a tool: if the sources give this exact
    clock time with ONE zone only, and the answer labels it with another, use the sources' zone.
    ("09:49:59 CET" -> "09:49:59 CEST" when the tool said 09:49:59 CEST.) Returns the text and
    the corrections. Times the model converted itself are left alone (they fail the check)."""
    src_times = _source_times(sources)
    out, fixed, last = [], [], 0
    for m in TIME.finditer(answer):
        if not m[4]:
            continue
        z = _zone(m[4])
        zones = _zones_of(src_times, int(m[1]), m[2], m[3]) - {None}
        if len(zones) == 1 and z not in zones:
            right = zones.pop()
            out += [answer[last:m.start(4)], right]
            last = m.end(4)
            fixed.append(f"{m[0].strip()} -> {right}")
    return "".join(out) + answer[last:], fixed


def ungrounded(answer: str, sources: str) -> list[str]:
    """Numbers and times in `answer` that no source supports, in order of appearance."""
    text = _plain(answer)
    src_times = _source_times(sources)
    src_secs = set()
    for m in re.finditer(r"\d+(?:\.\d+)?", sources):
        src_secs.add(float(m[0]))
    values = _numbers(sources)
    bad, used = [], []

    for m in TIME.finditer(text):
        used.append(m.span())
        h, mm, ss, z = int(m[1]), m[2], m[3], _zone(m[4])
        zones = _zones_of(src_times, h, mm, ss)
        hit = bool(zones) or any(k[0] == h and k[1] == mm for k in src_times) and ss is None
        if hit and z and z not in zones:
            bad.append(m[0].strip())          # right clock time, wrong zone label
        elif not hit and not _duration(h, int(mm), int(ss or 0), ss is not None, src_secs):
            bad.append(m[0].strip())
    for m in DATE.finditer(text):
        used.append(m.span())
    for m in LIST_MARK.finditer(text):
        used.append(m.span())

    for m in NUMBER.finditer(text):
        if any(a <= m.start() < b for a, b in used):
            continue
        written = re.sub(r"[,' ]", "", m[1]) + (m[2] or "")
        x = float(written)
        if x <= SMALL and not m[2]:
            continue
        if not _close(x, written, values):
            bad.append(m[0])
    return bad


def _duration(h: int, m: int, s: int, has_s: bool, secs: set[float]) -> bool:
    """'00:15:42' or '15:42' written for a duration the tools gave in seconds."""
    cands = {h * 3600 + m * 60 + s} if has_s else {h * 3600 + m * 60, h * 60 + m}
    return any(abs(c - v) <= 1 for c in cands for v in secs)
