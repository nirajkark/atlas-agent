"""Real episodes from the archive, as windows to record and replay.

Times are CERN local time (Europe/Zurich: CEST until 2025-10-26, CET after). Questions about a
case may use times from `start` to `end`; recording adds 2 h 15 min before (values held from
earlier, run parameters) and 1 h after (look-ahead of get_state_at).
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

CERN = ZoneInfo("Europe/Zurich")


def t(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=CERN)


@dataclass(frozen=True)
class Case:
    name: str
    start: datetime
    end: datetime
    about: str
    light: bool = False               # record only state, run number, L1 rate and counter
    service_partitions: bool = False  # also record initial, initialL1CT and OLC controllers
    fresh: bool = False               # unseen test: random time, questions in split "fresh"
    tags: tuple = field(default_factory=tuple)


CASES = [
    Case("REF", t("2025-10-20 07:30"), t("2025-10-20 10:30"),
         "Start-up NONE -> RUNNING 08:16:28; stable beams 09:47", service_partitions=True),
    Case("E1", t("2025-05-15 05:45"), t("2025-05-15 06:45"),
         "Stop after beam dump; STOPARCHIVING hung 15.7 min; dead LAr process"),
    Case("E2", t("2025-05-15 17:45"), t("2025-05-15 19:30"),
         "CONFIGURE took 55 min with a ForwardDetectors error"),
    Case("E3", t("2025-05-15 00:00"), t("2025-05-15 01:45"),
         "Root controller ABSENT twice, partition restarted"),
    Case("E4", t("2025-06-01 23:45"), t("2025-06-02 04:45"),
         "RUNNING without triggers from 00:14-00:16; bad hosts; stop 04:17"),
    Case("E5", t("2025-09-17 18:30"), t("2025-09-17 19:30"),
         "NSW error during stable beams; 27 s rate dip just before"),
    Case("E6", t("2025-08-20 18:45"), t("2025-08-20 20:00"),
         "Stop with slow STOPARCHIVING; restart"),
    Case("E7", t("2025-09-17 05:30"), t("2025-09-17 06:15"),
         "Calorimeters error in GTHSTOPPED during a stop"),
    Case("E9", t("2025-08-20 12:15"), t("2025-08-20 13:30"),
         "25-minute run with no triggers"),
    Case("E10", t("2025-11-12 10:00"), t("2025-11-12 19:00"),
         "Ten runs in a day (CET)", light=True),
]

# Fresh unseen test (2026-12-12): times drawn at random, not chosen by what happened, so the
# score is not tuned to known incidents. Fixed before any of their data was looked at:
#   r = random.Random(20261212); 10 x (2025-04-01 + 15 min * r.randrange(span)) up to
#   2025-11-30, sorted; each window 75 min. Questions from them form split "fresh".
FRESH = [Case(f"F{i}", t(s), t(s) + timedelta(minutes=75), "random time", fresh=True)
         for i, s in enumerate(["2025-05-04 21:45", "2025-05-24 17:15", "2025-07-02 04:45",
                                "2025-07-07 03:30", "2025-07-13 19:45", "2025-09-14 06:30",
                                "2025-10-02 19:15", "2025-11-04 23:45", "2025-11-07 16:00",
                                "2025-11-22 01:30"], start=1)]
CASES += FRESH

BY_NAME = {c.name: c for c in CASES}
