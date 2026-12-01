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
}
