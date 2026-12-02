"""Named series the tools know how to read: (IS class, attribute, object).

All entries returned data from P-BEAST for partition ATLAS on 2025-10-20 (probe.py,
2026-12-01).
"""

SERIES = {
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
}

# Units and meaning as given by the dashboard panel titles.
RATES = {"l1_rate": "Hz", "eb_rate": "Hz", "hlt_output_rate": "Hz", "storage_rate": "Hz",
         "storage_bandwidth": "B/s", "dead_time": "fraction (0-1)"}
