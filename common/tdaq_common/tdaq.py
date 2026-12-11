"""TDAQ facts both assistants need, and the shared time format."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

CERN = ZoneInfo("Europe/Zurich")

# The top run controller is not called RootController everywhere: in partition initial it is
# DefaultRootController, the only RCStateInfo object there (P-BEAST, 2026-12-10).
ROOT_CONTROLLER = {"initial": "DefaultRootController"}

# Partitions where RUNNING means "the services run", not "ATLAS takes data".
SERVICE_PARTITIONS = ("initial", "initialL1CT", "OLC")


def root_controller(partition: str) -> str:
    """Name of the top run controller, without the RunCtrl. prefix."""
    return ROOT_CONTROLLER.get(partition, "RootController")


def describe(t: datetime) -> dict:
    """An instant, always labelled with its zone: the same format in DAQ-1 and DAQ-2."""
    local, utc = t.astimezone(CERN), t.astimezone(timezone.utc)
    return {"cern_local": local.strftime("%Y-%m-%d %H:%M:%S ") + local.tzname(),
            "utc": utc.strftime("%Y-%m-%d %H:%M:%S UTC")}
