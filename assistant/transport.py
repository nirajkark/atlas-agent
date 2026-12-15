"""Start the combined server as a child process (MCP stdio).

MCP's stdio launcher does not forward the parent's environment (a DAQ-1 lesson), so the
settings both halves need are passed explicitly, and nothing else (never the LLM key).
"""

import os
import pathlib

from fastmcp.client.transports import PythonStdioTransport

HERE = pathlib.Path(__file__).resolve().parent
FORWARD = ("WEBIS_URL", "WEBIS_TZ", "WEBIS_REPLAY", "WEBIS_TIMEOUT",  # DAQ-1
           "PBEAST_URL", "PBEAST_CA_BUNDLE", "PBEAST_REPLAY", "TDAQ_MEANING", "GRAFANA_URL",  # DAQ-2
           "TDAQ_SERVER_LOG")                                          # shared server call log


def server_transport(meaning: str | None = None) -> PythonStdioTransport:
    env = {k: os.environ[k] for k in FORWARD if k in os.environ}
    if meaning is not None:
        env["TDAQ_MEANING"] = meaning
    return PythonStdioTransport(HERE / "server.py", env=env)
