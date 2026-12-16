"""Named P-BEAST series mappings: `(IS class, attribute, object)`.

All entries below were observed against the CERN P-BEAST archive and are listed explicitly in
`docs/ASSUMPTIONS_FOR_SUPERVISOR.md` for supervisor verification.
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


# LHC and luminosity series archived in fixed partitions (`initial` / `OLC`).
CONDITIONS = MappingProxyType({
    "beam_mode": ("initial", "DdcStringInfo", "value", "LHC.BeamMode", "LHC beam mode"),
    "stable_beams": ("initial", "DdcIntInfo", "value", "LHC.StableBeamsFlag", "LHC stable beams flag"),
    "beam_energy": ("initial", "DdcFloatInfo", "value", "LHC.BeamEnergy", "LHC beam energy (GeV)"),
    "lhc_message": ("initial", "DdcStringInfo", "value", "LHC.LHCPage1Msg", "LHC operator message"),
    "fill_number": ("OLC", "FillSummary", "FillNumber", "OLC2COOL-OUT.FillSummary", "LHC fill number"),
    "luminosity": ("OLC", "OCLumi", "CalibLumi", "OLC.OLCApp/ATLAS_PREFERRED_Inst",
                   "ATLAS preferred instantaneous luminosity"),
    "pileup_mu": ("OLC", "OCLumi", "Mu", "OLC.OLCApp/ATLAS_PREFERRED_Inst",
                  "mean interactions per bunch crossing"),
})

RATES = MappingProxyType({
    "l1_rate": "Hz",
    "eb_rate": "Hz",
    "hlt_output_rate": "Hz",
    "storage_rate": "Hz",
    "storage_bandwidth": "B/s",
    "dead_time": "fraction (0-1)",
})
