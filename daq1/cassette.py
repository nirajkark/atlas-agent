"""Recorded Webis replies, served offline in place of Webis (Stage 4, step 3).

    WEBIS_REPLAY=<cassette.json>   every Webis request is answered from the recording;
                                   a request that was not recorded is WebisError('not_recorded'),
                                   never "no data" and never the network.

Built on VCR.py, the standard Python tool for recording HTTP traffic (plan/references.md).
Matched on method, path and query: not on host or port, so a recording replays whatever the
Webis address or tunnel port is. One cassette holds one scene (our partition in one known state).
DAQ-1 never reads the clock, so a replay gives the same answers on any day.
"""

import vcr

MATCH_ON = ("method", "path", "query")
# Per cassette (VCR.py takes these in use_cassette): the agent may ask the same thing twice.
CASSETTE_OPTIONS = {"allow_playback_repeats": True}


def recorder(mode: str = "none") -> vcr.VCR:
    """A VCR.py recorder with our settings; `mode` is a VCR.py record mode
    ('none' to replay only, 'once' or 'new_episodes' to record)."""
    return vcr.VCR(
        serializer="json",
        record_mode=mode,
        match_on=MATCH_ON,
        decode_compressed_response=True,
    )
