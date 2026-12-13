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
