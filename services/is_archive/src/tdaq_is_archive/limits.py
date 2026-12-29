"""Operational bounds, lookback windows, and constants for `tdaq_is_archive` MCP tools."""

from __future__ import annotations

from datetime import timedelta

TIER = 2

MAX_LIST = 100
MAX_SEGMENTS = 50
MAX_SEGMENTS_HARD = 500
MAX_CONTROLLERS = 100  # no regex query over more run controllers than this
MAX_SHOWN_NAMES = 30  # real controller names offered when asking the user to pick one
MAX_STREAMS = 50
LAST_N_MAX_CHUNKS = 6  # at most 6 readSeries calls of <= 2 h each for last_n
# prevInterval of the newest-point lookup for last_n: ONE call that returns only the last point, so
# a long reach costs one request. 30 days found nothing for ATLAS on the testbed archive, whose
# newest ATLAS data was 5 months old ("last 10 transitions" answered "no data").
LAST_N_LOOKBACK_DAYS = 365
VALUE_LOOKBACK_DAYS = 30  # value in force for run/LHC values (a run or a fill is far shorter)

LOOK_BACK = timedelta(minutes=15)
RATE_LOOK_BACK = timedelta(minutes=2)
# Run and LHC values (run number, stable-beams flag, beam energy) are archived when they change, so
# the value in force can be hours old (a run or a beam fill lasts many hours). Find it with one
# prevInterval call.
RUN_PREV = VALUE_LOOKBACK_DAYS * 86400
NO_RUN_STATES = ("NONE", "INITIAL", "CONFIGURED", "CONNECTED")

__all__ = [
    "LAST_N_LOOKBACK_DAYS",
    "LAST_N_MAX_CHUNKS",
    "LOOK_BACK",
    "MAX_CONTROLLERS",
    "MAX_LIST",
    "MAX_SEGMENTS",
    "MAX_SEGMENTS_HARD",
    "MAX_SHOWN_NAMES",
    "MAX_STREAMS",
    "NO_RUN_STATES",
    "RATE_LOOK_BACK",
    "RUN_PREV",
    "TIER",
    "VALUE_LOOKBACK_DAYS",
]
