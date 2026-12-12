"""Named series the tools know how to read: (IS class, attribute, object).

All entries returned data from P-BEAST for partition ATLAS on 2025-10-20 (probe.py,
2026-12-01).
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
    # Rates, as on the Grafana "Basic Dashboard for ATLAS"
    "l1_rate": ("HLTSV", "Rate", "DF.HLTSV.Events"),
    "eb_rate": ("DCM", "EbRate", "DF.TopMIG-IS:HLT.info"),
    "hlt_output_rate": ("DCM", "OutRate", "DF.TopMIG-IS:HLT.info"),
    "storage_rate": ("SFOngCounters", "WritingEventRate", "DF.TopMIG-IS:HLT.Counters.Global"),
    "storage_bandwidth": ("SFOngCounters", "WritingDataRate", "DF.TopMIG-IS:HLT.Counters.Global"),
    "event_building_bandwidth": ("DCM", "DcDataBW", "DF.TopMIG-IS:HLT.info"),
    "output_bandwidth": ("DCM", "OutputDataBW", "DF.TopMIG-IS:HLT.info"),
    "available_hlt_cores": ("HLTSV", "AvailableCores", "DF.HLTSV.Events"),
    "roib_bandwidth": ("HLTSV", "RoIB_Bandwidth", "DF.HLTSV.Events"),
    "roib_xoff_percent": ("HLTSV", "RNP_XOFF_per", "DF.HLTSV.Events"),
    "roib_free_pages": ("HLTSV", "RNP_Free_pages", "DF.HLTSV.Events"),
    "roib_time_build": ("HLTSV", "RoIB_time_Build", "DF.HLTSV.Events"),
    "roib_time_process": ("HLTSV", "RoIB_time_Process", "DF.HLTSV.Events"),
    "roib_timeouts": ("HLTSV", "RoIB_timeout", "DF.HLTSV.Events"),
    "hlt_unexpected_exits": ("HLTMPPUMotherInfo", "UnexpectedChildExits", "DF.TopMIG-IS:HLT.PU_MotherInfo"),
    "hlt_kills": ("HLTMPPUMotherInfo", "NumKills", "DF.TopMIG-IS:HLT.PU_MotherInfo"),
    "muon_calibration_rate": ("muCalServerOutput", "DataRate", "siom.MuCalServer.MuCalServerOutput"),
    "dead_time": ("CtpBusyInfo", "ctpcore_objects/CtpcoreBusyInfoObject/fraction",
                  "L1CT.CTP.Instantaneous.BusyFractions/ctpcore_objects[9]"),
})

def run_control(partition: str, attribute: str = "state") -> tuple[str, str, str]:
    """(class, attribute, object) of the top run controller of a partition (tdaq_common.tdaq)."""
    return "RCStateInfo", attribute, "RunCtrl." + tdaq.root_controller(partition)


# The top run controller is named per partition (DefaultRootController in "initial"), so these
# entries are resolved through run_control(); the objects listed in SERIES are those of ATLAS.
PER_PARTITION = MappingProxyType({"rc_state": "state", "rc_fault": "fault"})


def series(name: str, partition: str) -> tuple[str, str, str]:
    """(class, attribute, object) of a named series in a partition."""
    if name in PER_PARTITION:
        return run_control(partition, PER_PARTITION[name])
    return SERIES[name]


# LHC and luminosity values are archived in ONE partition only, whatever partition the question
# is about: (partition, class, attribute, object, unit or meaning). All returned data for
# 2025-10-20 (P-BEAST, 2026-12-10). The archive states no units; where one is given it is
# inferred and says so.
CONDITIONS = MappingProxyType({
    "beam_mode": ("initial", "DdcStringInfo", "value", "LHC.BeamMode", "LHC beam mode"),
    "stable_beams": ("initial", "DdcIntInfo", "value", "LHC.StableBeamsFlag",
                     "1 = stable beams declared"),
    "beam_energy": ("initial", "DdcFloatInfo", "value", "LHC.BeamEnergy",
                    "GeV per beam (inferred: 6799 at flat top on 2025-10-20)"),
    "lhc_message": ("initial", "DdcStringInfo", "value", "LHC.LHCPage1Msg",
                    "free text of the LHC operators"),
    "fill_number": ("OLC", "FillSummary", "FillNumber", "OLC2COOL-OUT.FillSummary", "LHC fill"),
    "luminosity": ("OLC", "OCLumi", "CalibLumi", "OLC.OLCApp/ATLAS_PREFERRED_Inst",
                   "ATLAS preferred instantaneous luminosity; unit not stated in the archive"),
    "pileup_mu": ("OLC", "OCLumi", "Mu", "OLC.OLCApp/ATLAS_PREFERRED_Inst",
                  "mean interactions per bunch crossing"),
})

# Units and meaning as given by the dashboard panel titles.
RATES = MappingProxyType({"l1_rate": "Hz", "eb_rate": "Hz", "hlt_output_rate": "Hz",
                          "storage_rate": "Hz", "storage_bandwidth": "B/s",
                          "dead_time": "fraction (0-1)"})

# Multi-object ROS panels from the Grafana "Basic Dashboard for ATLAS" (verified live against
# P-BEAST for ATLAS on 2025-10-20 08:19:30 CEST): (class, attribute, object_regex, is_array,
# unit, meaning). Kept separate from SERIES because each query matches ~96-176 ROS objects.
L1ID_UNSET = 4294967295   # 0xFFFFFFFF (uint32 max): inactive / unset ROL channel sentinel
ROS_PANELS = MappingProxyType({
    "rol_input_bandwidth": (
        "RobinNPDescriptorReadoutModuleInfo", "rolInputBandwidth",
        "DF[.]ROS[.].*[.]ReadoutModule[0-1]", True, "MB/s",
        "per-ROL input bandwidth on each ROS ReadoutModule (12 channels per module)",
    ),
    "ros_request_rate": (
        "NPTriggerInfo", "requestRate",
        "DF[.]ROS[.].*", False, "Hz",
        "HLT request rate received by each ROS TriggerIn",
    ),
    "most_recent_l1id": (
        "RobinNPDescriptorReadoutModuleInfo", "mostRecentId",
        "DF[.]ROS[.].*[.]ReadoutModule[0-1]", True, "L1ID (uint32)",
        "most recent LVL1 ID received per ROL channel (4294967295 / 0xFFFFFFFF = unset/inactive)",
    ),
})
