"""Named series the tools know how to read: (IS class, attribute, object).

Class and object names were seen live in IS during DAQ-1 (test partition, tdaq-14-00-00).
They have NOT yet been checked against P-BEAST itself; use the discovery tools to confirm.
"""

SERIES = {
    "rc_state": ("RCStateInfo", "state", "RunCtrl.RootController"),
    "rc_fault": ("RCStateInfo", "fault", "RunCtrl.RootController"),
    "run_number": ("RunParams", "run_number", "RunParams.RunParams"),
    "run_type": ("RunParams", "run_type", "RunParams.RunParams"),
    "recording_enabled": ("RunParams", "recording_enabled", "RunParams.RunParams"),
    "lumiblock": ("LumiBlock", "LumiBlockNumber", "RunParams.LumiBlock"),
    "l1_triggers": ("HLTSV", "LVL1Events", "DF.HLTSV.Events"),
    "accepted_events": ("DCM", "OutputDeliveredEvents", "DF.TopMIG-IS:HLT.info"),
    "recorded_events": ("SFOngCounters", "WritingTotalEvents", "DF.TopMIG-IS:HLT.Counters.Global"),
}
