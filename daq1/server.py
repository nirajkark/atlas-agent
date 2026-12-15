"""DAQ-1: read-only MCP server for current ATLAS TDAQ data in IS (via Webis).

Covers the ATLAS Run Status page (ref/ATLAS.html, ref/ATLAS.js) plus discovery tools.

Run (stdio, for MCP clients):   uv run python server.py
Webis address:                  WEBIS_URL env var (default http://127.0.0.1:8080)

Rules: every tool is read-only; values come from IS unchanged; anything missing is
reported as available=false with the reason from Webis, never filled in.
"""

import os
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastmcp import FastMCP
from tdaq_common import glossary, servers, tdaq

import clock
import webis

mcp = FastMCP(
    "atlas-is",
    instructions=(
        "Read-only access to current ATLAS TDAQ operational data from the "
        "Information Service (IS). Answer only from tool results. If a tool "
        "returns available=false, say the data is not available and why; never guess. "
        "Use list_partitions / list_is_servers / list_is_objects / read_is_object "
        "for anything the dedicated tools do not cover. IS holds only CURRENT values: "
        "it cannot say when something was last running or what happened in the past "
        "(that is P-BEAST). Never list partitions or values that no tool returned."
    ),
)

READ_ONLY = servers.READ_ONLY
# Webis API (doc/openapi.yaml): IS timestamps are "local time, format d/m/yy hh:mm:ss[.uuuuuu]",
# i.e. the Webis host's local time. Measured on the dev VM on 2026-11-20: UTC+1 (CET).
TZ_NOTE = "local time of the Webis server (not converted)"
EPOCH_ZERO_PREFIX = "1/1/70"  # IS shows an unset time as the Unix epoch (e.g. "1/1/70 01:00:00")
# To give IS times in both zones (same format as DAQ-2), the Webis host's zone must be known.
# Assumed CERN time unless WEBIS_TZ says otherwise; the offset was checked once (see above).
WEBIS_TZ = os.environ.get("WEBIS_TZ", "Europe/Zurich")
TIME_BASIS = (f"IS reports local time of the Webis server; read as {WEBIS_TZ} (WEBIS_TZ), "
              "checked once on the dev VM (UTC+1 on 2026-11-20)")


# Read-only registration, long text cut, optional call log (tdaq_common.servers). Each tool
# turns Webis errors into available=false itself; anything left is reported the same way.
tool = servers.read_only_tool(mcp, webis.WebisError, lambda e: {
    "available": False, "reason": e.code, "detail": e.description, "source": e.url})


# ---------------------------------------------------------------- helpers

def unavailable(partition: str, err: webis.WebisError) -> dict:
    """Uniform 'no data' answer: explicit reason, never a guessed value.

    For an unknown partition, attach the REAL list of partitions: seen live, the
    model otherwise offers invented alternatives (e.g. "ATLAS-01 (example)").
    """
    r = {
        "partition": partition,
        "available": False,
        "reason": err.code,          # e.g. invalid_object, invalid_partition, unreachable
        "detail": err.description,
        "source": err.url,
    }
    if err.code == "invalid_partition":
        try:
            r["existing_partitions"] = webis.list_partitions()
        except webis.WebisError:
            r["existing_partitions"] = None   # could not list them either: say nothing
    return r


def missing_attribute(partition: str, obj: dict, attr: str) -> dict:
    return {"partition": partition, "available": False, "reason": "missing_attribute",
            "detail": f"{obj['name']} has no '{attr}'", "source": obj["source"]}


def is_time(value):
    """IS time as reported, or None if IS holds the 'unset' epoch-0 placeholder."""
    if not value or str(value).startswith(EPOCH_ZERO_PREFIX):
        return None
    return value


def is_instant(value) -> dict | None:
    """An IS time ("20/11/26 10:42:47.605131") in both zones, or None if unset or unreadable."""
    value = is_time(value)
    if not value:
        return None
    for fmt in ("%d/%m/%y %H:%M:%S.%f", "%d/%m/%y %H:%M:%S"):
        try:
            t = datetime.strptime(str(value), fmt)
        except ValueError:
            continue
        return tdaq.describe(t.replace(tzinfo=ZoneInfo(WEBIS_TZ)))
    return None


# A live root controller republishes its state every few minutes (3-4 min old in our recordings of
# 2026-12-13). Older than this, the controller has probably stopped and the state is stale
# (seen: a dead controller's RUNNING kept in IS for 19 days).
STALE_AFTER_S = 3600


def _age_text(seconds: int) -> str:
    if seconds >= 2 * 86400:
        return f"{seconds // 86400} days"
    if seconds >= 2 * 3600:
        return f"{seconds // 3600} hours"
    return f"{seconds // 60} minutes"


def staleness(updated) -> dict:
    """How old a root controller's state is, and whether it is stale. Age None when the update
    time or the current time is unknown (then nothing is flagged)."""
    now = clock.now()
    t = None
    for fmt in ("%d/%m/%y %H:%M:%S.%f", "%d/%m/%y %H:%M:%S"):
        try:
            t = datetime.strptime(str(is_time(updated) or "").strip(), fmt).replace(
                tzinfo=ZoneInfo(WEBIS_TZ))
            break
        except ValueError:
            continue
    if t is None or now is None:
        return {"is_updated_age_s": None, "stale": False}
    age = round((now - t).total_seconds())
    if age <= STALE_AFTER_S:
        return {"is_updated_age_s": age, "stale": False}
    return {"is_updated_age_s": age, "stale": True,
            "stale_note": (f"STALE: the root controller last updated its state {_age_text(age)} "
                           f"ago (it republishes every few minutes while alive), so it has "
                           f"probably stopped; this state cannot be trusted as current.")}


def _root_staleness(partition: str) -> dict:
    """Staleness of a partition's root controller, or non-stale if it cannot be read."""
    try:
        rc = webis.get_object(partition, "RunCtrl", tdaq.root_controller(partition))
    except webis.WebisError:
        return {"is_updated_age_s": None, "stale": False}
    return staleness(rc.get("updated"))


def _stale_fields(age: dict) -> dict:
    """Uniform staleness keys attached to tools reading current run data."""
    out = {"stale": bool(age.get("stale")), "root_controller_age_s": age.get("is_updated_age_s")}
    if age.get("stale") and age.get("stale_note"):
        out["stale_note"] = age["stale_note"]
    return out


def hhmmss(seconds: int) -> str:
    """Same formatting as ATLAS.js setDurationValue(), safe for negative durations."""
    sign = "-" if seconds < 0 else ""
    s = abs(seconds)
    return f"{sign}{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def read_value(partition: str, server: str, obj: str, attr: str) -> dict:
    """One attribute with its own availability, for tools combining several objects."""
    try:
        o = webis.get_object(partition, server, obj)
    except webis.WebisError as e:
        return {"available": False, "reason": e.code, "detail": e.description, "source": e.url}
    if attr not in o["attributes"]:
        r = missing_attribute(partition, o, attr)
        r.pop("partition")
        return r
    return {"available": True, "value": o["attributes"][attr],
            "is_updated": o["updated"], "is_updated_time": is_instant(o["updated"]),
            "source": o["source"]}


def combine(partition: str, items: dict, **extra) -> dict:
    """Wrap per-item results; available=true if at least one item is available."""
    return {"partition": partition,
            "available": any(v.get("available") for v in items.values()),
            **items, **extra, "is_updated_tz": TZ_NOTE}


# ---------------------------------------------------------------- run status page: header

@tool
def get_run_state(partition: str) -> dict:
    """Current run-control state of a TDAQ partition (is it running?).

    CURRENT state only: IS keeps no history, so this cannot tell when the
    partition was last running (historical data is in P-BEAST). If the partition
    does not exist, `existing_partitions` lists the real ones, and `running` is
    false with `running_basis` explaining why: a partition that is not up in IS
    cannot be running (the Run Status page then shows "not running (RC state=NONE)").
    If Webis is unreachable or the object is missing, `running` is absent: unknown.

    Reads the top run controller from IS: RunCtrl.RootController, or
    RunCtrl.DefaultRootController in partition initial (`controller` names it).
    In service partitions (initial, initialL1CT, OLC) RUNNING means their services
    run, not that ATLAS takes data. `is_updated_time` is is_updated in both zones. `running` is true only when the
    root controller state is exactly "RUNNING" (same rule as the ATLAS Run
    Status page). If `fault` is true, `bad_children` and `error_reasons` say why.

    If the root controller has not republished its state for over an hour, the state is
    stale (`stale`=true, `stale_note`): the controller has probably stopped, so `running` is
    null (unknown) and the state must not be reported as current.

    `mode` is the Run Status page header's "Physics" / "StandBy", from
    RunParams.Ready4Physics.ready4physics (true -> Physics, false -> StandBy).
    The page shows it only while RUNNING, so `mode` is null otherwise, and also
    null when Ready4Physics is not published (`mode_note` then says why).

    `is_updated` is when IS last (re)published this object (DD/MM/YY, local
    time of the Webis server). The controller republishes periodically, so it
    is NOT the time of the last transition or of the run start; for the run
    start time use get_run_info.start_of_run.
    """
    try:
        obj = webis.get_object(partition, "RunCtrl", tdaq.root_controller(partition))
    except webis.WebisError as e:
        r = unavailable(partition, e)
        if e.code == "invalid_partition":
            # A partition that is not up in IS cannot be running: a logical consequence,
            # not a guess. Same outcome as ATLAS.js printHeader(): no state -> 'NONE' ->
            # "ATLAS is not running (RC state=NONE)". Only for this reason: if Webis is
            # unreachable or the object is missing, the state is genuinely unknown.
            r = {"conclusion": f"The {partition} partition is not running: it is not present in IS.",
                 **r}
            r["running"] = False
            r["running_basis"] = ("the partition is not up in IS (no such partition), so it "
                                  "is not running; on the Run Status page this shows as "
                                  "'not running (RC state=NONE)'")
        else:
            r["running"] = None       # unknown: missing data never means "not running"
        return r

    a = obj["attributes"]
    if not a.get("state"):
        # Object exists but has no state: report it, don't infer "not running".
        return {**missing_attribute(partition, obj, "state"), "running": None}

    running = a["state"] == "RUNNING"

    # Header mode (ATLAS.js printHeader): only meaningful while RUNNING.
    r4p = read_value(partition, "RunParams", "Ready4Physics", "ready4physics")
    ready = r4p.get("value") if r4p["available"] else None
    flag = {True: True, "True": True, "true": True, 1: True,
            False: False, "False": False, "false": False, 0: False}.get(ready)
    if not r4p["available"]:
        mode, mode_note = None, f"Ready4Physics not available: {r4p['detail']}"
    elif flag is None:
        mode, mode_note = None, f"unrecognised ready4physics value {ready!r}"
    elif not running:
        mode, mode_note = None, "mode is only shown while RUNNING"
    else:
        mode, mode_note = ("Physics" if flag else "StandBy"), None

    age = staleness(obj["updated"])
    return {
        **({"conclusion": f"Unknown whether {partition} is running: {age['stale_note']} "
                          f"IS still shows {a['state']}."} if age["stale"] else {}),
        "partition": partition,
        "available": True,
        "state": a["state"],
        "running": None if age["stale"] else running,     # a stale state is not evidence
        **age,
        "mode": mode,
        "mode_note": mode_note,
        "ready4physics": ready,
        "busy": a.get("busy"),
        "fault": a.get("fault"),
        "transitioning": a.get("transitioning"),
        "error_reasons": a.get("errorReasons"),
        "bad_children": a.get("badChildren"),
        "last_transition": a.get("lastTransitionName"),
        # RootController does not publish WHEN the last transition happened; say so
        # explicitly so the publish time below is not mistaken for it.
        "last_transition_time": None,
        "last_transition_time_note": "not published by IS; is_updated is NOT this time",
        "is_updated": obj["updated"],
        "is_updated_tz": TZ_NOTE,
        "is_updated_time": is_instant(obj["updated"]),
        "time_basis": TIME_BASIS,
        "controller": tdaq.root_controller(partition),
        **({"service_partition": "RUNNING here means its services run, not that ATLAS takes "
                                 "data"} if partition in tdaq.SERVICE_PARTITIONS else {}),
        "source": obj["source"],
    }


def _run_info(partition: str, rc_stale: dict | None = None) -> dict:
    try:
        obj = webis.get_object(partition, "RunParams", "RunParams")
    except webis.WebisError as e:
        return unavailable(partition, e)

    a = obj["attributes"]
    if "run_number" not in a:
        return missing_attribute(partition, obj, "run_number")

    age = rc_stale if rc_stale is not None else _root_staleness(partition)
    rec = a.get("recording_enabled")
    return {
        **({"conclusion": f"Unknown current run for {partition}: {age['stale_note']} "
                          f"IS still shows run {a['run_number']}."} if age.get("stale") else {}),
        "partition": partition,
        "available": True,
        "run_number": a["run_number"],
        **_stale_fields(age),
        "run_type": a.get("run_type"),
        "recording_enabled": None if rec is None else rec == 1,  # ATLAS.js: 1 -> Enabled
        "start_of_run": is_time(a.get("timeSOR")),
        "end_of_run": is_time(a.get("timeEOR")),
        "start_of_run_time": is_instant(a.get("timeSOR")),
        "end_of_run_time": is_instant(a.get("timeEOR")),
        "time_basis": TIME_BASIS,
        "max_events": a.get("max_events"),
        "project_tag": a.get("T0_project_tag") or None,
        "filename_tag": a.get("filename_tag") or None,
        "trigger_type": a.get("trigger_type"),
        "beam_type": a.get("beam_type"),
        "beam_energy": a.get("beam_energy"),
        "detector_mask": a.get("det_mask"),
        "is_updated": obj["updated"],
        "is_updated_tz": TZ_NOTE,
        "is_updated_time": is_instant(obj["updated"]),
        "source": obj["source"],
    }


@tool
def get_run_info(partition: str) -> dict:
    """Run parameters of the current or most recent run of a partition:
    run number, run type, recording, start/end time, max events, beam, detector mask.

    Reads RunParams.RunParams from IS. These values persist after a run stops,
    so they may describe the LAST run: use get_run_state to know whether a run
    is active. Also checks whether the partition's root controller is stale
    (`stale`=true, `stale_note`, `conclusion`): if stale, the run number cannot
    be trusted as current. `end_of_run` is null while the run has not ended. Times are as
    reported by IS (local time of the Webis server). `is_updated` is when IS last
    published this object, not an event time. `max_events`, `beam_type`,
    `trigger_type` and `detector_mask` are raw IS values, not interpreted.
    """
    return _run_info(partition)


@tool
def get_partition_overview(partition: str) -> dict:
    """One-call status overview of a partition: run state (incl. faults), run
    parameters and run timing. CURRENT values only (IS has no history; past
    states are in P-BEAST). Use this for general "what is the status of X?"
    questions; it returns exactly what get_run_state, get_run_info and
    get_run_timing return, under the keys `state`, `run_info` and `timing`.
    Top-level `running` (and `running_basis`) repeat the run-state conclusion;
    if the partition is not up in IS, only that conclusion is returned.
    """
    state = get_run_state(partition)
    if state.get("reason") == "invalid_partition":
        # Nothing else to look up; put the conclusion first so it is not missed.
        return {"conclusion": state.get("conclusion"),
                "partition": partition, "available": False,
                "running": state.get("running"), "running_basis": state.get("running_basis"),
                "reason": state["reason"], "detail": state["detail"],
                "existing_partitions": state.get("existing_partitions")}
    rc_stale = {k: state[k] for k in ("is_updated_age_s", "stale", "stale_note") if k in state}
    run_info = _run_info(partition, rc_stale=rc_stale)
    timing = _run_timing(partition, run_info=run_info, rc_stale=rc_stale)
    return {**({"conclusion": state["conclusion"]} if state.get("stale") else {}),
            "partition": partition,
            "available": any(x.get("available", False) for x in (state, run_info, timing)),
            "running": state.get("running"),     # None = unknown
            "state": state,
            "run_info": run_info,
            "timing": timing}


# ---------------------------------------------------------------- run status page: panels

def _run_timing(partition: str, run_info: dict | None = None,
                rc_stale: dict | None = None) -> dict:
    try:
        o = webis.get_object(partition, "RunParams", "LumiBlock")
        if "LumiBlockNumber" not in o["attributes"]:
            lb = missing_attribute(partition, o, "LumiBlockNumber")
            lb.pop("partition")
        else:
            ns = o["attributes"].get("Time")  # absolute time, ns since Unix epoch
            started_dt = None
            if isinstance(ns, (int, float)) and not isinstance(ns, bool) and ns > 0:
                try:
                    started_dt = datetime.fromtimestamp(ns / 1e9, timezone.utc)
                except (OSError, OverflowError, ValueError):
                    started_dt = None
            lb = {"available": True,
                  "run_number": o["attributes"].get("RunNumber"),
                  "lumiblock": o["attributes"]["LumiBlockNumber"],
                  "started_utc": (started_dt.isoformat(timespec="seconds") if started_dt else None),
                  "started": (tdaq.describe(started_dt) if started_dt else None),
                  "is_updated": o["updated"], "is_updated_time": is_instant(o["updated"]),
                  "source": o["source"]}
    except webis.WebisError as e:
        lb = {"available": False, "reason": e.code, "detail": e.description, "source": e.url}

    act = read_value(partition, "RunParams", "RunInfo", "activeTime")
    if act["available"]:
        try:
            sec_int = int(act["value"])
        except (TypeError, ValueError):
            act = {"available": False, "reason": "bad_response",
                   "detail": f"non-numeric activeTime: {act['value']!r}", "source": act["source"]}
        else:
            act = {"available": True, "seconds": act["value"], "hhmmss": hhmmss(sec_int),
                   "is_updated": act["is_updated"], "is_updated_time": act.get("is_updated_time"),
                   "source": act["source"]}

    if run_info is not None and run_info.get("available"):
        sor = {"available": True, "time": run_info.get("start_of_run"),
               "instant": run_info.get("start_of_run_time"),
               "is_updated": run_info.get("is_updated"),
               "is_updated_time": run_info.get("is_updated_time"),
               "source": run_info.get("source")}
    else:
        sor = read_value(partition, "RunParams", "RunParams", "timeSOR")
        if sor["available"]:
            sor = {"available": True, "time": is_time(sor["value"]),
                   "instant": is_instant(sor["value"]),
                   "is_updated": sor["is_updated"],
                   "is_updated_time": sor.get("is_updated_time"),
                   "source": sor["source"]}

    out = combine(partition, {"lumiblock": lb, "active_time": act, "start_of_run": sor})
    age = rc_stale if rc_stale is not None else (_root_staleness(partition) if out["available"] else {"is_updated_age_s": None, "stale": False})
    if age.get("stale"):
        return {"conclusion": f"Unknown current timing for {partition}: {age['stale_note']}",
                **out, **_stale_fields(age)}
    return {**out, **_stale_fields(age)}


@tool
def get_run_timing(partition: str) -> dict:
    """Run Timing panel: current luminosity block, active time of the run, start time.

    - lumiblock: RunParams.LumiBlock (run number + lumi block number). Its
      `started_utc` is converted from IS's absolute nanosecond timestamp, so it
      IS a real UTC time.
    - active_time: RunParams.RunInfo.activeTime in seconds, plus HH:MM:SS
      (formatted like the Run Status page).
    - start_of_run: RunParams.RunParams.timeSOR as reported by IS (time zone
      local time of the Webis server).
    Each part has its own `available` flag; these objects exist only once a run
    has been started in the partition. Checks root-controller staleness (`stale`,
    `stale_note`, `conclusion`) when any timing item is available.
    """
    return _run_timing(partition)


@tool
def get_event_counters(partition: str) -> dict:
    """Counters panel of the Run Status page (cumulative event counts of the run):

    - l1_triggers:     DF.HLTSV.Events.LVL1Events
    - accepted_events: DF.TopMIG-IS:HLT.info.OutputDeliveredEvents
    - recorded_events: DF.TopMIG-IS:HLT.Counters.Global.WritingTotalEvents
    Raw integers from IS; each has its own `available` flag. Checks
    root-controller staleness (`stale`, `stale_note`, `conclusion`) when any
    counter is available.
    """
    out = combine(partition, {
        "l1_triggers": read_value(partition, "DF", "HLTSV.Events", "LVL1Events"),
        "accepted_events": read_value(partition, "DF", "TopMIG-IS:HLT.info", "OutputDeliveredEvents"),
        "recorded_events": read_value(partition, "DF", "TopMIG-IS:HLT.Counters.Global",
                                      "WritingTotalEvents"),
    })
    age = _root_staleness(partition) if out["available"] else {"is_updated_age_s": None, "stale": False}
    if age.get("stale"):
        return {"conclusion": f"Unknown current counters for {partition}: {age['stale_note']}",
                **out, **_stale_fields(age)}
    return {**out, **_stale_fields(age)}


@tool
def get_trigger_config(partition: str = "ATLAS") -> dict:
    """Trigger Configuration panel: trigger database keys and HLT release.

    - super_master_key:  RunParams.TrigConfSmKey.SuperMasterKey
    - l1_prescale_key:   RunParams.TrigConfL1PsKey.L1PrescaleKey
    - hlt_prescale_key:  RunParams.TrigConfHltPsKey.HltPrescaleKey
    - bunch_group_key:   RunParams.TrigConfL1BgKey.L1BunchGroupKey
    - hlt_release:       RunParams.TrigConfRelease.HLTReleaseVersion
    `triggertool_url` is the link the Run Status page builds from the three
    keys; it is only given when all three are available.
    """
    items = {
        "super_master_key": read_value(partition, "RunParams", "TrigConfSmKey", "SuperMasterKey"),
        "l1_prescale_key": read_value(partition, "RunParams", "TrigConfL1PsKey", "L1PrescaleKey"),
        "hlt_prescale_key": read_value(partition, "RunParams", "TrigConfHltPsKey", "HltPrescaleKey"),
        "bunch_group_key": read_value(partition, "RunParams", "TrigConfL1BgKey", "L1BunchGroupKey"),
        "hlt_release": read_value(partition, "RunParams", "TrigConfRelease", "HLTReleaseVersion"),
    }
    keys = [items[k] for k in ("super_master_key", "l1_prescale_key", "hlt_prescale_key")]
    url = None
    if all(k["available"] for k in keys):
        smk, l1, hlt = (k["value"] for k in keys)
        url = f"https://atlas-triggertool.web.cern.ch/db/run3/comb/smk/{smk}/l1psk/{l1}/hltpsk/{hlt}"
    return combine(partition, items, triggertool_url=url)


DQ_SYSTEMS = ("ATLAS", "IDBCM", "LCD")           # the three buttons on the Run Status page
DQ_COLOURS = {0: "grey", 1: "red", 2: "yellow", 3: "green"}   # ATLAS.js getDataQualityColor()


@tool
def get_data_quality(partition: str = "ATLAS") -> dict:
    """Data Quality panel: DQM status of ATLAS, IDBCM and LCD (DQM.<system>.status).

    `status` is the raw IS integer; `colour` is how the Run Status page shows
    it (0 grey, 1 red, 2 yellow, 3 green). Any other code gets colour=null.
    """
    items = {}
    for system in DQ_SYSTEMS:
        r = read_value(partition, "DQM", system, "status")
        if r["available"]:
            r = {"available": True, "status": r["value"], "colour": DQ_COLOURS.get(r["value"]),
                 "is_updated": r["is_updated"], "source": r["source"]}
        items[system] = r
    return combine(partition, items)


@tool
def get_beam_status(partition: str = "initial") -> dict:
    """Beam Status panel: LHC stable-beams flag and beam energy.

    The Run Status page reads these from the `initial` partition:
    LHC.StableBeamsFlag.value (1 = stable beams) and LHC.BeamEnergy.value (GeV).
    """
    flag = read_value(partition, "LHC", "StableBeamsFlag", "value")
    if flag["available"]:
        flag = {**flag, "stable_beams": flag["value"] == 1}
    energy = read_value(partition, "LHC", "BeamEnergy", "value")
    if energy["available"]:
        energy = {**energy, "unit": "GeV"}
    return combine(partition, {"stable_beams_flag": flag, "beam_energy": energy})


# ---------------------------------------------------------------- discovery

MAX_PARTITIONS_CHECKED = 50


def _partition_state_summary(partition: str) -> dict:
    """Lightweight single-GET state summary for one partition (for list_partitions(include_states=True))."""
    ctl = tdaq.root_controller(partition)
    try:
        obj = webis.get_object(partition, "RunCtrl", ctl)
    except webis.WebisError as e:
        return {"partition": partition, "available": False, "running": None,
                "state": None, "reason": e.code, "detail": e.description}
    a = obj["attributes"]
    state = a.get("state")
    if not state:
        return {"partition": partition, "available": False, "running": None,
                "state": None, "reason": "missing_attribute", "detail": f"{obj['name']} has no 'state'"}
    age = staleness(obj["updated"])
    return {
        "partition": partition,
        "available": True,
        "state": state,
        "running": None if age["stale"] else state == "RUNNING",
        **age,
        "fault": a.get("fault"),
        "service_partition": partition in tdaq.SERVICE_PARTITIONS,
    }


@tool
def list_partitions(name_contains: str = "", include_states: bool = False) -> dict:
    """Names of all TDAQ partitions currently known to IS/IPC, optionally filtered by a
    case-insensitive substring (empty = all).

    Set include_states=true when asked which partition(s) are currently running: checks every
    matching partition's Run Control state in parallel in one tool call (up to 50 partitions).
    """
    try:
        names = webis.list_partitions()
    except webis.WebisError as e:
        return {"available": False, "reason": e.code, "detail": e.description, "source": e.url}
    matched = [n for n in names if name_contains.lower() in n.lower()]
    base_note = ("A partition that is not in this list is not up in IS, so it is not "
                 "running (the Run Status page shows 'not running (RC state=NONE)').")
    if not include_states:
        return {"available": True, "partitions": matched, "note": base_note}

    checked = matched[:MAX_PARTITIONS_CHECKED]
    if len(checked) <= 1:
        summaries = [_partition_state_summary(p) for p in checked]
    else:
        with ThreadPoolExecutor(max_workers=min(6, len(checked))) as pool:
            summaries = list(pool.map(_partition_state_summary, checked))

    running = [s for s in summaries if s["running"] is True and not s.get("service_partition")]
    service_running = [s for s in summaries if s["running"] is True and s.get("service_partition")]
    not_running = [s for s in summaries if s["running"] is False]
    unknown = [s for s in summaries if s["running"] is None]
    stale = [s for s in unknown if s.get("stale")]

    parts = []
    if running:
        parts.append("Currently running partitions: " + ", ".join(s["partition"] for s in running))
    else:
        parts.append("No non-service partition is currently RUNNING")
    if service_running:
        parts.append("running service partition(s): "
                     + ", ".join(s["partition"] for s in service_running))
    if not_running:
        parts.append(f"{len(not_running)} not running")
    if stale:
        parts.append("STALE state, so unknown whether running (root controller not updating): "
                     + ", ".join(f"{s['partition']} (IS still shows {s['state']})" for s in stale))
    if len(unknown) > len(stale):
        parts.append(f"{len(unknown) - len(stale)} with unknown state (no RunCtrl state published)")
    conclusion = "; ".join(parts) + f" (checked {len(checked)} of {len(matched)} partitions)."
    return {
        "conclusion": conclusion,
        "available": True,
        "partitions": matched,
        "checked": len(checked),
        "truncated": len(matched) > MAX_PARTITIONS_CHECKED,
        "running": running,
        "service_running": service_running,
        "not_running": not_running,
        "unknown": unknown,
        "note": base_note,
    }


@tool
def list_is_servers(partition: str) -> dict:
    """IS servers in a partition (e.g. RunCtrl, RunParams, DF, DQM) and their hosts.

    IS servers are data containers, NOT applications. Application names appear
    inside object names: RunCtrl.<application> holds the run-control state of
    each controlled application, and e.g. DF.ROS.<ROS name> holds ROS data.
    To find applications, use list_is_objects on the relevant server.
    """
    try:
        servers = webis.list_servers(partition)
    except webis.WebisError as e:
        return unavailable(partition, e)
    return {"partition": partition, "available": True,
            "servers": [{"name": s.get("name"), "host": s.get("host")} for s in servers]}


@tool
def list_is_objects(partition: str, server: str, name_contains: str = "", limit: int = 100) -> dict:
    """Objects published in one IS server, optionally filtered by a substring of the name.

    Returns at most `limit` objects (name, IS type, last update); `total` is the
    number of matches. An empty list means the server currently publishes nothing.
    """
    try:
        objs = webis.list_objects(partition, server)
    except webis.WebisError as e:
        return unavailable(partition, e)
    match = [o for o in objs if name_contains.lower() in o.get("name", "").lower()]
    return {"partition": partition, "server": server, "available": True,
            "total": len(match), "truncated": len(match) > limit,
            "objects": match[:limit], "is_updated_tz": TZ_NOTE}


MAX_STR, MAX_LIST = 300, 20


def _trim(v):
    if isinstance(v, str):
        v = tdaq.sanitize_text(v, max_len=MAX_STR, sep=" ")
        return v
    if isinstance(v, list):
        items = [_trim(x) for x in v[:MAX_LIST]]
        return items + [f"... [truncated, {len(v)} items]"] if len(v) > MAX_LIST else items
    return v


@tool
def read_is_object(partition: str, server: str, object_name: str) -> dict:
    """Read any IS object: all attributes with their IS descriptions.

    `object_name` may be given with or without the server prefix
    (e.g. "RootController" or "RunCtrl.RootController"). Long strings and lists
    are truncated. Values are raw IS values, not interpreted.
    """
    name = object_name.removeprefix(server + ".")
    try:
        o = webis.get_object(partition, server, name)
    except webis.WebisError as e:
        return unavailable(partition, e)
    return {"partition": partition, "available": True, "name": o["name"], "type": o["type"],
            "attributes": {k: {"value": _trim(v), "description": o["descriptions"].get(k, "")}
                           for k, v in o["attributes"].items()},
            "is_updated": o["updated"], "is_updated_tz": TZ_NOTE,
            "is_updated_time": is_instant(o["updated"]), "source": o["source"]}


MAX_TRACE_DEPTH = 10
MAX_TRACE_NODES = 50


def _reason_children(reasons) -> list[str]:
    """Extract child controller/app names from '<child>: <message>' errorReasons strings."""
    if not isinstance(reasons, list):
        return []
    out = []
    for item in reasons:
        if isinstance(item, str) and ":" in item:
            head = item.split(":", 1)[0].strip()
            if head and " " not in head and "/" not in head and head not in out:
                out.append(head)
    return out


def _read_pmg_hint(partition: str, app_name: str) -> dict | None:
    """Best-effort read of PMG.<app_name> for a failing leaf application (None if absent)."""
    try:
        o = webis.get_object(partition, "PMG", app_name)
    except webis.WebisError:
        return None
    a = o.get("attributes") or {}
    age = staleness(o.get("updated"))
    return {
        "name": o.get("name"),
        "state": a.get("state") or a.get("status"),
        "host": a.get("host") or a.get("hostName"),
        "exit_code": a.get("exitCode") if "exitCode" in a else a.get("exit_code"),
        "is_updated": o.get("updated"),
        **_stale_fields(age),
        "source": o.get("source"),
    }


@tool
def trace_error_chain(partition: str, max_depth: int = 5, max_nodes: int = 25) -> dict:
    """Follow Run Control faults from the root controller down bad_children to failing leaf
    applications in live IS (upgrade-plan.md A2).

    Bounded by `max_depth` (1-10) and `max_nodes` (1-50) so wide faults (e.g. 200+ errors)
    cannot fan out unboundedly. Checks root-controller staleness and, for each failing leaf,
    inspects PMG.<app> if published (flagging stale process records).
    """
    if not 1 <= max_depth <= MAX_TRACE_DEPTH:
        return {"partition": partition, "available": False, "reason": "bad_limit",
                "detail": f"max_depth must be between 1 and {MAX_TRACE_DEPTH}"}
    if not 1 <= max_nodes <= MAX_TRACE_NODES:
        return {"partition": partition, "available": False, "reason": "bad_limit",
                "detail": f"max_nodes must be between 1 and {MAX_TRACE_NODES}"}

    root = tdaq.root_controller(partition)
    try:
        root_obj = webis.get_object(partition, "RunCtrl", root)
    except webis.WebisError as e:
        return unavailable(partition, e)

    root_age = staleness(root_obj.get("updated"))
    queue: deque[tuple[str, str | None, int, dict | None]] = deque([(root, None, 0, root_obj)])
    visited: set[str] = {root}
    chain: list[dict] = []
    leaves: list[dict] = []
    truncated = False

    while queue:
        name, parent, depth, preloaded = queue.popleft()
        if preloaded is not None:
            obj = preloaded
        else:
            try:
                obj = webis.get_object(partition, "RunCtrl", name)
            except webis.WebisError as e:
                leaf = {
                    "controller": name, "parent": parent, "depth": depth,
                    "available": False, "reason": e.code, "detail": e.description,
                    "pmg": _read_pmg_hint(partition, name),
                }
                leaves.append(leaf)
                continue

        a = obj.get("attributes") or {}
        reasons = _trim(a.get("errorReasons") or [])
        bad_raw = a.get("badChildren") or []
        bad_children = [str(c) for c in bad_raw if isinstance(c, str) and c]
        next_children = list(bad_children)
        for rc_name in _reason_children(a.get("errorReasons")):
            if rc_name not in next_children:
                next_children.append(rc_name)

        age = root_age if depth == 0 else staleness(obj.get("updated"))
        node = {
            "controller": name,
            "parent": parent,
            "depth": depth,
            "state": a.get("state"),
            "fault": bool(a.get("fault")),
            "error_reasons": reasons,
            "bad_children": bad_children[:MAX_LIST],
            "is_updated": obj.get("updated"),
            **_stale_fields(age),
            "source": obj.get("source"),
        }
        chain.append(node)

        enqueued = 0
        if depth < max_depth:
            for child in next_children:
                if child in visited:
                    continue
                if len(visited) >= max_nodes:
                    truncated = True
                    break
                visited.add(child)
                queue.append((child, name, depth + 1, None))
                enqueued += 1
        elif next_children:
            truncated = True

        if depth > 0 and enqueued == 0 and (node["fault"] or reasons):
            leaves.append({
                "controller": name,
                "parent": parent,
                "depth": depth,
                "state": node["state"],
                "error_reasons": reasons,
                "stale": node["stale"],
                "pmg": _read_pmg_hint(partition, name),
                "source": node["source"],
            })

    root_fault = bool(chain and chain[0]["fault"])
    if root_age.get("stale"):
        conclusion = (f"Unknown current fault chain for {partition}: {root_age['stale_note']} "
                      f"IS still shows fault={root_fault} on {root}.")
    elif not root_fault and not leaves:
        conclusion = f"No fault is currently reported by {root} in {partition} (state={chain[0]['state']})."
    elif leaves:
        leaf_names = ", ".join(l["controller"] for l in leaves[:5])
        more = f" (+{len(leaves) - 5} more)" if len(leaves) > 5 else ""
        conclusion = (f"Fault in {partition} traced from {root} to {len(leaves)} leaf "
                      f"error(s): {leaf_names}{more}.")
    else:
        conclusion = (f"{root} in {partition} reports a fault with no child controllers "
                      f"expandable in RunCtrl.")

    return {
        "conclusion": conclusion,
        "partition": partition,
        "available": True,
        "root": root,
        "fault": root_fault,
        **_stale_fields(root_age),
        "nodes_visited": len(chain),
        "truncated": truncated,
        "chain": chain,
        "leaves": leaves,
        "is_updated_tz": TZ_NOTE,
        "source": root_obj["source"],
    }


@tool
def explain_tdaq_term(term: str = "") -> dict:
    """Disambiguate overloaded ATLAS TDAQ operational terms (running, fault, busy, enabled,
    stopped, absent, live_fraction, beam_dump, ready4physics, stale, l1id_unset).

    Leave `term` empty to list all glossary terms.
    """
    return glossary.lookup(term)


if __name__ == "__main__":
    import logging
    logging.getLogger("fastmcp").setLevel(logging.WARNING)  # keep stdio clients' terminals quiet
    mcp.run(show_banner=False)
