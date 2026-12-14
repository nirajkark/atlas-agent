"""Verified ATLAS TDAQ term & clash glossary (upgrade-plan.md A8, research-plan.md §2.2).

Several operational words carry different meanings across Run Control, Process Management (PMG),
service partitions, and CTP/DAQ counters. Exposing this clash table as a read-only lookup lets
shifters and LLMs disambiguate terms without guessing.
"""

from types import MappingProxyType

SOURCE = "plan/research-plan.md §2.2 (verified against ATLAS TDAQ public code and archived data)"

TERMS = MappingProxyType({
    "running": MappingProxyType({
        "summary": "Ambiguous across Run Control, PMG, and service partitions — always qualify the meaning.",
        "meanings": MappingProxyType({
            "run_control": "A run is in progress (RootController state == 'RUNNING'). Does NOT by itself prove triggers or data recording are active (see 'taking_data').",
            "pmg": "An OS process is alive (lowercase 'running'). A PMG record can be stale if the host died.",
            "service_partition": "In initial, initialL1CT, and OLC, RUNNING means infrastructure services are up (often for days), NOT that ATLAS is taking physics data.",
        }),
        "rule": "Never say bare 'running'; state 'run in progress', 'process alive', or 'service partition up'.",
    }),
    "taking_data": MappingProxyType({
        "summary": "Operational concept combining run state and live trigger rate.",
        "meanings": MappingProxyType({
            "meaning_layer": "RootController state is RUNNING AND L1 trigger rate (DF.HLTSV.Events.Rate) is > 0 Hz.",
            "pitfall": "A partition can be RUNNING with 0 Hz L1 rate (e.g. 2 June 2025 incident E4) — that is NOT taking data.",
        }),
        "rule": "Use get_taking_data_at / get_taking_data_periods in P-BEAST rather than inferring from rc_state alone.",
    }),
    "fault": MappingProxyType({
        "summary": "Run Control fault flag sits alongside the state; Run Control has no ERROR state.",
        "meanings": MappingProxyType({
            "run_control": "Boolean flag (fault == true when errorReasons is non-empty). A partition can be RUNNING with fault=true simultaneously.",
            "ers": "Separate Error Reporting Service message severity (ERROR / FATAL), not identical to RC fault.",
        }),
        "rule": "Always report both state and fault flag; list bad_children and error_reasons when fault is true.",
    }),
    "busy": MappingProxyType({
        "summary": "Different meanings in Run Control vs Central Trigger Processor (CTP).",
        "meanings": MappingProxyType({
            "run_control": "Controller is executing a command/transition (toggles periodically every ~20 s; routine noise).",
            "ctp": "CTP busy fraction = trigger dead time (CtpBusyInfo fraction 0-1).",
        }),
        "rule": "Never confuse Run Control 'busy' with CTP dead-time busy.",
    }),
    "enabled": MappingProxyType({
        "summary": "Used in four distinct TDAQ contexts.",
        "meanings": MappingProxyType({
            "run_control": "Detector/segment membership in the partition.",
            "oks": "Static configuration Disabled flag in OKS (not the same as disabled right now).",
            "recording_enabled": "RunParams.recording_enabled (1 = writing events to storage, 0 = disabled).",
            "ctp_busy_table": "Whether a subsystem is enabled in the CTP busy mask.",
        }),
        "rule": "State which subsystem or flag is enabled/disabled.",
    }),
    "stopped": MappingProxyType({
        "summary": "Run Control STOP traverses five intermediate stop states and ends in CONNECTED.",
        "meanings": MappingProxyType({
            "run_control": "States ROIBSTOPPED -> DCSTOPPED -> HLTSTOPPED -> SFOSTOPPED -> GTHSTOPPED -> CONNECTED. None is called 'STOPPED'; transition names (e.g. STOPARCHIVING) differ from state names.",
        }),
        "rule": "Report exact Run Control state names (e.g. GTHSTOPPED, CONNECTED) and durations.",
    }),
    "absent": MappingProxyType({
        "summary": "Used by both Run Control supervision and PMG with different scopes.",
        "meanings": MappingProxyType({
            "run_control": "Partition or controller is not present / not publishing in IS (NONE / ABSENT).",
            "pmg": "Process supervision state when an application is not registered or disappeared after exit.",
        }),
        "rule": "In live IS, a partition absent from list_partitions is not running; in P-BEAST archive, missing data means unknown (never 'not running').",
    }),
    "live_fraction": MappingProxyType({
        "summary": "Archived CTP live fraction is stored as a percentage (e.g. 99.09), not 0-1.",
        "meanings": MappingProxyType({
            "pbeast_ctp": "Percentage of live time (0-100), despite the word 'fraction' in the attribute name.",
            "dead_time": "CtpBusyInfo dead_time is a fraction in 0-1.",
        }),
        "rule": "Check units explicitly before converting or combining live_fraction and dead_time.",
    }),
    "beam_dump": MappingProxyType({
        "summary": "Different strings in LHC beam mode vs TDAQ stop reason.",
        "meanings": MappingProxyType({
            "lhc_beam_mode": "'BEAM DUMP' in initial/LHC.BeamMode.",
            "stop_while_beam": "'BeamDump' (caused_by: 'LHC') in RunParams.StopWhileBeamInfo.",
        }),
        "rule": "Match both spellings when correlating LHC beam dumps with TDAQ run stops.",
    }),
    "ready4physics": MappingProxyType({
        "summary": "Controls the Run Status header mode ('Physics' vs 'StandBy') while RUNNING.",
        "meanings": MappingProxyType({
            "run_status": "RunParams.Ready4Physics.ready4physics: true -> Physics, false -> StandBy. Only shown while state is RUNNING.",
        }),
        "rule": "Only report Physics/StandBy mode while state is RUNNING and Ready4Physics is published.",
    }),
    "stale": MappingProxyType({
        "summary": "IS or archive entry that stopped updating because its producer died or lagged.",
        "meanings": MappingProxyType({
            "live_is": "RootController republishes every few minutes; if is_updated is > 1 hour old, the controller has likely died and the IS state cannot be trusted as current.",
            "pmg_archive": "A process record can remain 'running' after a host fails (bad host) until supervision clears it.",
        }),
        "rule": "Flag stale data explicitly as unknown for current status; never present a stale RUNNING state as currently running.",
    }),
    "l1id_unset": MappingProxyType({
        "summary": "Sentinel value for inactive Readout Link (ROL) channels in ROS telemetry.",
        "meanings": MappingProxyType({
            "ros": "4294967295 (0xFFFFFFFF, uint32 max) in RobinNPDescriptorReadoutModuleInfo.mostRecentId indicates an inactive/unset ROL channel, NOT a real LVL1 ID.",
        }),
        "rule": "Exclude 4294967295 when computing min/max/spread of recent L1IDs.",
    }),
})

ALIASES = MappingProxyType({
    "run": "running",
    "error": "fault",
    "errorreasons": "fault",
    "disabled": "enabled",
    "stop": "stopped",
    "stoparchiving": "stopped",
    "gthstopped": "stopped",
    "notav": "absent",
    "beamdump": "beam_dump",
    "standby": "ready4physics",
    "physics": "ready4physics",
    "dead_time": "live_fraction",
    "deadtime": "live_fraction",
    "service_partition": "running",
    "0xffffffff": "l1id_unset",
    "4294967295": "l1id_unset",
})


def _normalize(text: str) -> str:
    return text.strip().lower().replace("-", "_").replace(" ", "_")


def lookup(term: str = "") -> dict:
    """Look up a TDAQ operational term, or list all known terms when `term` is empty."""
    key = _normalize(term)
    if not key:
        return {
            "available": True,
            "terms": {k: v["summary"] for k, v in TERMS.items()},
            "source": SOURCE,
        }
    canonical = key if key in TERMS else ALIASES.get(key)
    if canonical is None:
        # Substring fallback across canonical keys
        hits = [k for k in TERMS if key in k or k in key]
        canonical = hits[0] if len(hits) == 1 else None
    if canonical is None:
        return {
            "available": False,
            "reason": "unknown_term",
            "detail": f"No glossary entry for {term!r}.",
            "known_terms": sorted(TERMS),
            "source": SOURCE,
        }
    entry = TERMS[canonical]
    return {
        "available": True,
        "term": canonical,
        "summary": entry["summary"],
        "meanings": dict(entry["meanings"]),
        "rule": entry["rule"],
        "source": SOURCE,
    }
