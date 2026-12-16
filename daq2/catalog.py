"""Named P-BEAST series mappings: `(IS class, attribute, object)`.

Entries match the ATLAS Run Status page (`ATLAS(1).html` / `ATLAS(1).js`) and the Grafana
"Basic Dashboard for ATLAS" referenced in `instructions-NepalGroup-1.pdf`.
See `docs/ASSUMPTIONS_FOR_SUPERVISOR.md` for verification status.
"""

from types import MappingProxyType

from tdaq_common import tdaq

SERIES = MappingProxyType({
    "rc_state": ("RCStateInfo", "state", "RunCtrl.RootController"),
    "rc_fault": ("RCStateInfo", "fault", "RunCtrl.RootController"),
    "run_number": ("LumiBlock", "RunNumber", "RunParams.LumiBlock"),
    "run_type": ("RunParams", "run_type", "RunParams.RunParams"),
    "recording_enabled": ("RunParams", "recording_enabled", "RunParams.RunParams"),
    "ready4physics": ("Ready4PhysicsInfo", "ready4physics", "RunParams.Ready4Physics"),
    "lumiblock": ("LumiBlock", "LumiBlockNumber", "RunParams.LumiBlock"),
    "l1_triggers": ("HLTSV", "LVL1Events", "DF.HLTSV.Events"),
    "accepted_events": ("DCM", "OutputDeliveredEvents", "DF.TopMIG-IS:HLT.info"),
    "recorded_events": ("SFOngCounters", "WritingTotalEvents", "DF.TopMIG-IS:HLT.Counters.Global"),
    "l1_rate": ("HLTSV", "Rate", "DF.HLTSV.Events"),
    "eb_rate": ("DCM", "EbRate", "DF.TopMIG-IS:HLT.info"),
    "hlt_output_rate": ("DCM", "OutRate", "DF.TopMIG-IS:HLT.info"),
    "storage_rate": ("SFOngCounters", "WritingEventRate", "DF.TopMIG-IS:HLT.Counters.Global"),
    "storage_bandwidth": ("SFOngCounters", "WritingDataRate", "DF.TopMIG-IS:HLT.Counters.Global"),
    "dead_time": (
        "CtpBusyInfo",
        "ctpcore_objects/CtpcoreBusyInfoObject/fraction",
        "L1CT.CTP.Instantaneous.BusyFractions/ctpcore_objects[9]",
    ),
})


def run_control(partition: str, attribute: str = "state") -> tuple[str, str, str]:
    """`(class, attribute, object)` of the top run controller of `partition`."""
    return "RCStateInfo", attribute, "RunCtrl." + tdaq.root_controller(partition)


PER_PARTITION = MappingProxyType({"rc_state": "state", "rc_fault": "fault"})


def series(name: str, partition: str) -> tuple[str, str, str]:
    """`(class, attribute, object)` of a named series in `partition`."""
    if name in PER_PARTITION:
        return run_control(partition, PER_PARTITION[name])
    return SERIES[name]


# LHC beam series verified directly in `ATLAS(1).html` (lines 25, 27) & `ATLAS(1).js` (lines 376-384).
CONDITIONS = MappingProxyType({
    "stable_beams": (
        "initial", "DdcIntInfo", "value", "LHC.StableBeamsFlag",
        "LHC stable beams flag (1 = stable beams in ATLAS.js)",
    ),
    "beam_energy": (
        "initial", "DdcFloatInfo", "value", "LHC.BeamEnergy",
        "LHC beam energy (GeV, per ATLAS.js)",
    ),
})

RATES = MappingProxyType({
    "l1_rate": "Hz",
    "eb_rate": "Hz",
    "hlt_output_rate": "Hz",
    "storage_rate": "Hz",
    "storage_bandwidth": "B/s",
    "dead_time": "fraction (0-1)",
})
