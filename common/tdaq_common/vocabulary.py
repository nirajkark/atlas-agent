"""Short vocabulary of TDAQ terms, given to both agents in their system prompt.

Every entry comes from a document or source file, named in brackets, so it can be re-checked:
- ATLAS.js / ATLAS.html: the Run Status page CERN gave us for DAQ-1;
- RunControl sources (gitlab.cern.ch/atlas-tdaq-software/RunControl), as summarised in
  docs/wp1/WP1-RunControl-ProcessManagement.md (section numbers below);
- docs/wp1/WP1-InformationService.md for IS and Webis;
- the P-BEAST server (atlas-tdaq-software/pbeast, bin/server_web.cpp) for archived series.
No entry is a rule of ours; terms whose meaning CERN has not confirmed are left out.
"""

VOCABULARY = """\
TDAQ vocabulary (from the TDAQ documentation and sources; do not extend it with guesses):
- Partition: one running TDAQ configuration with its own Run Control tree and IS servers. ATLAS is
  the main partition; `initial` hosts shared services and the LHC values. [WP1 IS study; ATLAS.html]
- IS object: named `<server>.<object>` (e.g. `RunCtrl.RootController`) inside one IS server
  (RunCtrl, RunParams, DF, ...) of one partition; its type is an IS class (e.g. RCStateInfo).
  [WP1 IS study]
- RootController: top of the Run Control tree (`DefaultRootController` in `initial`). Its `state` is
  the partition's run state shown in the Run Status header. [ATLAS.js printHeader]
- Run Control states: NONE (root only, nothing started), INITIAL, CONFIGURED, CONNECTED (ready, run
  not started; also where a stopped run returns), RUNNING (taking data). Stopping a run passes through
  ROIBSTOPPED, DCSTOPPED, HLTSTOPPED, SFOSTOPPED, GTHSTOPPED and ends in CONNECTED. ABSENT means no
  information. [RunControl FSM/FSMStates.h; WP1 RC study 3.2]
- Transitions (commands that change the state): INITIALIZE, CONFIGURE, CONNECT, START, STOP (the
  STOPROIB ... STOPARCHIVING chain), DISCONNECT, UNCONFIGURE, SHUTDOWN. [RunControl FSM/FSMCommands.h]
- busy, transitioning, fault, errorReasons, badChildren: RCStateInfo attributes, not states. A
  controller can be RUNNING and still have errorReasons; `fault` is its own error, badChildren lists
  children it considers unhealthy. [RunControl Common/RunControlCommands.h; WP1 RC study 3.3]
- transitionTime: time taken by the last transition; IS describes the unit. [RCStateInfo description]
- Membership: whether an application takes part in the run; the ENABLE/DISABLE commands change it.
  [WP1 RC study 3.4-3.5]
- Physics / StandBy mode: while RUNNING, RunParams.Ready4Physics.ready4physics true = Physics mode,
  otherwise StandBy. [ATLAS.js printHeader]
- Stable beams: LHC.StableBeamsFlag in partition `initial`, 1 = stable beams; LHC.BeamEnergy is the
  beam energy in GeV. [ATLAS.js printBeamStatus]
- Run number and lumi block: attributes RunNumber and LumiBlockNumber of RunParams.LumiBlock.
  [ATLAS.html]
- Recording: RunParams.RunParams.recording_enabled, shown as "Recording" on the Run Status page;
  events are written to disk by the SFO until STOPRECORDING. [ATLAS.html; WP1 RC study 3.2]
- Dead time: the CTP busy fraction (0-1), shown in the dead-time section of the Run Status page.
  [ATLAS.html; daq2/catalog.py dead_time]
- P-BEAST: the archive of IS values. A series is `partition.class.attribute.object`; a null point
  marks end of validity (the object was not published from then on). [P-BEAST server_web.cpp]
"""
