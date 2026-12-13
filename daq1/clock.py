"""The one place DAQ-1 reads the time: the recording time while a scene is replayed (so a
replay answers the same on any day), the real time otherwise."""

from datetime import datetime, timezone

import cassette


def now() -> datetime | None:
    """Now in UTC; in a replay, when the scene was recorded; None if a replay has no
    recording time (then ages cannot be computed)."""
    if cassette.active():
        return cassette.recorded_at()
    return datetime.now(timezone.utc)
