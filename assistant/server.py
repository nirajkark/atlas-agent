"""One read-only MCP server for current and archived ATLAS TDAQ data (research plan, Stage 4).

DAQ-1's tools (current values in IS, through Webis) are mounted as now_<tool>; DAQ-2's tools
(archived values in P-BEAST) as past_<tool>. The tools themselves are unchanged.

Run (stdio):  uv run python server.py
Environment:  WEBIS_URL, WEBIS_TZ (DAQ-1); PBEAST_URL, PBEAST_CA_BUNDLE, PBEAST_REPLAY,
              TDAQ_MEANING (DAQ-2)
"""

import logging

from fastmcp import FastMCP

import backends

mcp = FastMCP("atlas-tdaq", instructions=(
    "Read-only access to ATLAS TDAQ data. now_* tools read CURRENT values from the Information "
    "Service (IS); past_* tools read ARCHIVED values from P-BEAST, which lags behind real time. "
    "Answer only from tool results; say 'unknown' with the reason when data is missing."))
mcp.mount(backends.daq1().mcp, namespace="now")
mcp.mount(backends.daq2().mcp, namespace="past")


if __name__ == "__main__":
    logging.getLogger("fastmcp").setLevel(logging.WARNING)
    mcp.run(show_banner=False)
