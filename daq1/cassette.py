"""Recorded Webis replies, served offline in place of Webis (Stage 4, step 3).

    WEBIS_REPLAY=<cassette.json>   every Webis request is answered from the recording;
                                   a request that was not recorded is WebisError('not_recorded'),
                                   never "no data" and never the network.

Built on VCR.py, the standard Python tool for recording HTTP traffic (plan/references.md).
Matched on method, path and query: not on host or port, so a recording replays whatever the
Webis address or tunnel port is. One cassette holds one scene (our partition in one known state).
DAQ-1 never reads the clock, so a replay gives the same answers on any day.
"""

from urllib.parse import urlsplit, urlunsplit

import vcr

MATCH_ON = ("method", "path", "query")
# Per cassette (VCR.py takes these in use_cassette): the agent may ask the same thing twice.
CASSETTE_OPTIONS = {"allow_playback_repeats": True}

PLACEHOLDER_HOST = "webis"          # stands for the real address in every recording


def scrub_request(request):
    """Before a request is written: the Webis address becomes PLACEHOLDER_HOST and the
    headers are dropped, so a cassette holds no hostname, port or client details."""
    parts = urlsplit(request.uri)
    request.uri = urlunsplit(("http", PLACEHOLDER_HOST, parts.path, parts.query, ""))
    request.headers = {}
    return request


KEEP_RESPONSE_HEADERS = ("content-type",)


def scrub_response(response: dict) -> dict:
    """Before a reply is written: only the content type is kept of its headers (no server
    name, cookies or dates)."""
    headers = response.get("headers") or {}
    response["headers"] = {k: v for k, v in headers.items()
                           if k.lower() in KEEP_RESPONSE_HEADERS}
    return response


def recorder(mode: str = "none") -> vcr.VCR:
    """A VCR.py recorder with our settings; `mode` is a VCR.py record mode
    ('none' to replay only, 'once' or 'new_episodes' to record)."""
    return vcr.VCR(
        serializer="json",
        record_mode=mode,
        match_on=MATCH_ON,
        decode_compressed_response=True,
        before_record_request=scrub_request,
        before_record_response=scrub_response,
    )


# --- one session at a time: replay (mode 'none') or record ---------------------------------------

_session = None          # the open VCR.py cassette context, if any
_missing = ""            # set when a replay was asked for but its cassette does not exist
_recorded = None         # when the replayed scene was recorded (from <scene>.meta.json)


def _recorded_time(path):
    """recorded_utc of the summary record.py wrote next to a recording, or None."""
    import json
    from datetime import datetime, timezone
    meta = path.with_name(path.stem + ".meta.json")
    try:
        stamp = json.loads(meta.read_text())["recorded_utc"]
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def start(path, mode: str = "none") -> bool:
    """Open `path` for replay (mode 'none') or recording. A replay of a missing file does not
    fall back to the network: every request then fails as not_recorded (see problem())."""
    import pathlib
    global _session, _missing, _recorded
    stop()
    path = pathlib.Path(path)
    _recorded = _recorded_time(path) if mode == "none" else None
    if mode == "none" and not path.is_file():
        _missing = f"recording not found: {path.name}"
        return False
    _session = recorder(mode).use_cassette(str(path), **CASSETTE_OPTIONS)
    _session.__enter__()
    return True


def stop() -> None:
    """Close the session; a recording is written to its file here."""
    global _session, _missing, _recorded
    if _session is not None:
        _session.__exit__(None, None, None)
    _session, _missing, _recorded = None, "", None


def active() -> bool:
    """True while a replay or recording is open, or a replay was asked for without its file."""
    return _session is not None or bool(_missing)


def problem() -> str:
    """Why replay cannot answer at all ('' if it can)."""
    return _missing


def recorded_at():
    """When the scene being replayed was recorded (UTC), or None (live, or no summary)."""
    return _recorded
