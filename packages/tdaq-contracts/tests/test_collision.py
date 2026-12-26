"""WP2 CI Collision Gate & zero-dependency purity tests for tdaq_contracts (ADR-004)."""

import subprocess
import sys
from itertools import combinations

import pytest
from pydantic import ValidationError

from tdaq_contracts import (
    DECLARED_COLLISIONS,
    VOCABULARIES,
    StateToken,
    VocabularyId,
    find_collisions,
    get_token,
)

EXPECTED_WP1_COLLISIONS = {
    "RUNNING": frozenset({VocabularyId.RC_FSM, VocabularyId.PMG_PROCESS}),
    "ABSENT": frozenset({VocabularyId.RC_FSM, VocabularyId.RC_SUPERVISION}),
    "NOTAV": frozenset({VocabularyId.RC_SUPERVISION, VocabularyId.PMG_PROCESS}),
    "REQUESTED": frozenset({VocabularyId.RC_SUPERVISION, VocabularyId.PMG_PROCESS}),
    "EXITED": frozenset({VocabularyId.RC_SUPERVISION, VocabularyId.PMG_PROCESS}),
    "FAILED": frozenset({VocabularyId.RC_SUPERVISION, VocabularyId.PMG_PROCESS}),
}


def test_all_vocabularies_registered_with_expected_cardinalities():
    assert set(VOCABULARIES.keys()) == set(VocabularyId)
    assert len(VOCABULARIES[VocabularyId.RC_FSM]) == 11
    assert len(VOCABULARIES[VocabularyId.RC_SUPERVISION]) == 7
    assert len(VOCABULARIES[VocabularyId.PMG_PROCESS]) == 9
    assert len(VOCABULARIES[VocabularyId.ERS_ISSUE]) == 6
    assert VOCABULARIES[VocabularyId.IS_GENERIC] == {}
    assert VOCABULARIES[VocabularyId.OKS_CONFIG] == {}


def test_pmg_display_strings_match_wp1_published_values():
    assert get_token(VocabularyId.PMG_PROCESS, "FAILED").display == "failure"
    assert get_token(VocabularyId.PMG_PROCESS, "NOTAV").display == "not defined"
    assert get_token(VocabularyId.PMG_PROCESS, "SYNCERROR").display == "sync error"
    assert get_token(VocabularyId.PMG_PROCESS, "RUNNING").display == "running"


def test_ers_debug_is_documented_as_local_only():
    debug = get_token(VocabularyId.ERS_ISSUE, "DEBUG")
    assert "local" in debug.meaning.lower()
    assert "never transported" in debug.meaning.lower()


def test_all_six_wp1_colliding_tokens_exist_and_never_compare_equal():
    assert DECLARED_COLLISIONS == EXPECTED_WP1_COLLISIONS
    for token_name, vocabs in EXPECTED_WP1_COLLISIONS.items():
        tokens = [get_token(v, token_name) for v in vocabs]
        assert len(tokens) >= 2
        for left, right in combinations(tokens, 2):
            assert left != right, f"Colliding tokens {left!r} and {right!r} must not compare equal"
            assert left.vocabulary != right.vocabulary
            assert left.meaning.strip()
            assert right.meaning.strip()
            assert left.meaning != right.meaning, (
                f"Colliding tokens for {token_name!r} across {left.vocabulary.value} and "
                f"{right.vocabulary.value} must have distinct operational meanings"
            )


def test_wp2_ci_collision_gate_every_pair_of_vocabularies():
    """Every shared token name across any pair of vocabularies MUST be explicitly declared."""
    discovered = find_collisions()
    assert discovered == DECLARED_COLLISIONS

    for v_a, v_b in combinations(VOCABULARIES.keys(), 2):
        shared = set(VOCABULARIES[v_a].keys()) & set(VOCABULARIES[v_b].keys())
        for name in shared:
            assert name in DECLARED_COLLISIONS, (
                f"Undeclared collision on {name!r} between {v_a.value} and {v_b.value}"
            )
            assert {v_a, v_b} <= DECLARED_COLLISIONS[name]
            tok_a = VOCABULARIES[v_a][name]
            tok_b = VOCABULARIES[v_b][name]
            assert tok_a != tok_b
            assert tok_a.meaning != tok_b.meaning


def test_state_token_is_frozen_and_requires_non_empty_meaning():
    tok = get_token(VocabularyId.RC_FSM, "RUNNING")
    with pytest.raises(ValidationError):
        tok.name = "STOPPED"  # type: ignore[misc]

    with pytest.raises(ValidationError):
        StateToken(
            vocabulary=VocabularyId.RC_FSM,
            name="FAKE",
            display="FAKE",
            meaning="   ",
        )


def test_get_token_raises_key_error_for_unknown():
    with pytest.raises(KeyError):
        get_token(VocabularyId.RC_FSM, "SIGNALED")
    with pytest.raises(KeyError):
        get_token(VocabularyId.PMG_PROCESS, "CONNECTED")


def test_importing_tdaq_contracts_loads_zero_forbidden_libraries():
    forbidden = ("fastmcp", "httpx", "langchain", "langgraph", "openai", "readline")
    code = (
        "import sys, tdaq_contracts; "
        f"forbidden = {forbidden!r}; "
        "loaded = [lib for lib in forbidden if any(m == lib or m.startswith(lib + '.') for m in sys.modules)]; "
        "assert not loaded, f'Forbidden libraries loaded: {loaded}'"
    )
    proc = subprocess.run(
        [sys.executable, "-S", "-c", "import site; site.main(); " + code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Subprocess failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
