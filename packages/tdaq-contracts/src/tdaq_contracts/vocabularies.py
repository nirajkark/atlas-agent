"""WP2 semantic vocabulary registry and collision declarations (ADR-004).

Every state or severity token is bound to its `VocabularyId` in a frozen Pydantic model
so tokens with colliding names across TDAQ subsystems (e.g. `rc.fsm:RUNNING` vs
`pmg.process:RUNNING`) can never compare equal.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum

from pydantic import BaseModel, Field, field_validator


class VocabularyId(str, Enum):
    """Canonical TDAQ semantic vocabulary identifiers."""

    RC_FSM = "rc.fsm"
    """Run Control FSM states (`RCStateInfo.state`)."""

    RC_SUPERVISION = "rc.supervision"
    """Run Control supervision statuses (`DAQApplicationInfo.status`)."""

    PMG_PROCESS = "pmg.process"
    """Process Management OS process states (`PMGPublishedProcessData.state`)."""

    ERS_ISSUE = "ers.issue"
    """Error Reporting System (ERS) issue severities and lifecycle."""

    IS_GENERIC = "is.generic"
    """Non-RC Information Service objects."""

    OKS_CONFIG = "oks.config"
    """Static OKS configuration resources."""


class StateToken(BaseModel, frozen=True):
    """A single state or severity token bound to its owning vocabulary."""

    vocabulary: VocabularyId
    name: str = Field(min_length=1)
    display: str = Field(min_length=1)
    code: int | None = None
    meaning: str = Field(min_length=1)

    @field_validator("meaning")
    @classmethod
    def _meaning_must_be_non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("meaning must be a non-empty string")
        return value


def _build_vocab(vocabulary: VocabularyId, entries: list[tuple[str, str, int | None, str]]) -> dict[str, StateToken]:
    return {
        name: StateToken(
            vocabulary=vocabulary,
            name=name,
            display=display,
            code=code,
            meaning=meaning,
        )
        for name, display, code, meaning in entries
    }


VOCABULARIES: dict[VocabularyId, dict[str, StateToken]] = {
    VocabularyId.RC_FSM: _build_vocab(
        VocabularyId.RC_FSM,
        [
            (
                "ABSENT",
                "ABSENT",
                0,
                "Default/unknown RC FSM state; never entered by a transition — means no RC state information.",
            ),
            (
                "NONE",
                "NONE",
                1,
                "RootController initial RC FSM state before any children or run resources are initialized.",
            ),
            (
                "INITIAL",
                "INITIAL",
                2,
                "Initial RC FSM state of controllers and leaves; process exists, nothing configured yet.",
            ),
            (
                "CONFIGURED",
                "CONFIGURED",
                3,
                "Hardware and buffers configured in RC; inter-application dataflow connections not yet established.",
            ),
            (
                "CONNECTED",
                "CONNECTED",
                4,
                "Dataflow connections established and ready, run not started; also where a completed STOP returns.",
            ),
            (
                "GTHSTOPPED",
                "GTHSTOPPED",
                5,
                "Intermediate STOP sequence drain state: gathering of remaining in-flight data stopped.",
            ),
            (
                "SFOSTOPPED",
                "SFOSTOPPED",
                6,
                "Intermediate STOP sequence drain state: SFO recording to disk stopped.",
            ),
            (
                "HLTSTOPPED",
                "HLTSTOPPED",
                7,
                "Intermediate STOP sequence drain state: High-Level Trigger processing stopped.",
            ),
            (
                "DCSTOPPED",
                "DCSTOPPED",
                8,
                "Intermediate STOP sequence drain state: Data Collection stopped.",
            ),
            (
                "ROIBSTOPPED",
                "ROIBSTOPPED",
                9,
                "Intermediate STOP sequence drain state: RoI Builder stopped so new triggers no longer enter.",
            ),
            (
                "RUNNING",
                "RUNNING",
                10,
                "Taking physics/run data in the Run Control FSM lifecycle (distinct from OS process liveness).",
            ),
        ],
    ),
    VocabularyId.RC_SUPERVISION: _build_vocab(
        VocabularyId.RC_SUPERVISION,
        [
            (
                "NOTAV",
                "NOTAV",
                None,
                "RC supervision initial status or PMG unreachable (may itself indicate a PMG communication fault).",
            ),
            (
                "ABSENT",
                "ABSENT",
                None,
                "RC supervision reports the application is no longer running with cause undetermined.",
            ),
            (
                "REQUESTED",
                "REQUESTED",
                None,
                "RC has asked PMG to start the application (Run Control side of the start handshake).",
            ),
            (
                "UP",
                "UP",
                None,
                "RC supervision believes the application process is alive and up.",
            ),
            (
                "TERMINATING",
                "TERMINATING",
                None,
                "RC supervision is stopping or waiting for the application process to terminate.",
            ),
            (
                "EXITED",
                "EXITED",
                None,
                "RC supervision observed that the application exited, without distinguishing clean exit from signal/crash.",
            ),
            (
                "FAILED",
                "FAILED",
                None,
                "RC supervision recorded that the application failed to start according to RC's cached supervision status.",
            ),
        ],
    ),
    VocabularyId.PMG_PROCESS: _build_vocab(
        VocabularyId.PMG_PROCESS,
        [
            (
                "NOTAV",
                "not defined",
                0,
                "No OS process information available from PMG (published as 'not defined').",
            ),
            (
                "REQUESTED",
                "requested",
                1,
                "PMG received a start request for the OS process (PMG side of the start handshake).",
            ),
            (
                "LAUNCHING",
                "launching",
                2,
                "PMG launcher started, target binary not yet exec'd.",
            ),
            (
                "CREATED",
                "created",
                3,
                "PMG created the System::Process object and is awaiting startup confirmation.",
            ),
            (
                "RUNNING",
                "running",
                4,
                "OS process is alive according to PMG; says nothing about whether a physics run is taking data.",
            ),
            (
                "EXITED",
                "exited",
                5,
                "OS process exited normally with an exit code recorded by PMG.",
            ),
            (
                "SIGNALED",
                "signaled",
                6,
                "OS process was terminated by a signal (crash case in PMG).",
            ),
            (
                "SYNCERROR",
                "sync error",
                7,
                "PMG startup confirmation timeout elapsed; PMG cannot confirm process state and the process may still be alive.",
            ),
            (
                "FAILED",
                "failure",
                8,
                "PMG reports the OS process failed to start at all (published by PMG as 'failure').",
            ),
        ],
    ),
    VocabularyId.ERS_ISSUE: _build_vocab(
        VocabularyId.ERS_ISSUE,
        [
            (
                "DEBUG",
                "DEBUG",
                0,
                "Local-only ERS debug severity; never transported over MTS or stored in the ERS archive.",
            ),
            (
                "LOG",
                "LOG",
                1,
                "ERS log severity for routine operational trace messages.",
            ),
            (
                "INFO",
                "INFO",
                2,
                "ERS informational severity for normal operational milestones.",
            ),
            (
                "WARNING",
                "WARNING",
                3,
                "ERS contextual warning severity indicating an unexpected or degraded condition.",
            ),
            (
                "ERROR",
                "ERROR",
                4,
                "ERS contextual error severity indicating a component failed an operation.",
            ),
            (
                "FATAL",
                "FATAL",
                5,
                "ERS contextual fatal severity meaning the raising component could not complete its request (not necessarily experiment-wide failure).",
            ),
        ],
    ),
    VocabularyId.IS_GENERIC: {},
    VocabularyId.OKS_CONFIG: {},
}

# Explicit registry of the 6 WP1 colliding token names across TDAQ state vocabularies.
DECLARED_COLLISIONS: dict[str, frozenset[VocabularyId]] = {
    "RUNNING": frozenset({VocabularyId.RC_FSM, VocabularyId.PMG_PROCESS}),
    "ABSENT": frozenset({VocabularyId.RC_FSM, VocabularyId.RC_SUPERVISION}),
    "NOTAV": frozenset({VocabularyId.RC_SUPERVISION, VocabularyId.PMG_PROCESS}),
    "REQUESTED": frozenset({VocabularyId.RC_SUPERVISION, VocabularyId.PMG_PROCESS}),
    "EXITED": frozenset({VocabularyId.RC_SUPERVISION, VocabularyId.PMG_PROCESS}),
    "FAILED": frozenset({VocabularyId.RC_SUPERVISION, VocabularyId.PMG_PROCESS}),
}


def get_token(vocabulary: VocabularyId, name: str) -> StateToken:
    """Return the `StateToken` for `name` within `vocabulary`, or raise `KeyError`."""
    vocab = VOCABULARIES.get(vocabulary)
    if vocab is None:
        raise KeyError(f"Unknown vocabulary {vocabulary!r}")
    token = vocab.get(name)
    if token is None:
        raise KeyError(f"Unknown token {name!r} in vocabulary {vocabulary.value!r}")
    return token


def find_collisions(
    vocabularies: Mapping[VocabularyId, Mapping[str, StateToken]] | None = None,
) -> dict[str, frozenset[VocabularyId]]:
    """Return all token names that appear in two or more vocabularies."""
    registry = VOCABULARIES if vocabularies is None else vocabularies
    seen: dict[str, set[VocabularyId]] = {}
    for vocab_id, tokens in registry.items():
        for name in tokens:
            seen.setdefault(name, set()).add(vocab_id)
    return {
        name: frozenset(vocabs)
        for name, vocabs in seen.items()
        if len(vocabs) > 1
    }
