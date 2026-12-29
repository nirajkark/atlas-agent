"""Tests for `tdaq_guardrails.provenance` and `tdaq_guardrails.output_security`."""

from __future__ import annotations

from tdaq_contracts import VocabularyId
from tdaq_guardrails.output_security import (
    check_secret_leak,
    check_system_prompt_verbatim,
)
from tdaq_guardrails.provenance import (
    check_caveat_disclosure,
    detect_vocabulary_collisions,
    extract_entity_facts,
    extract_envelope_summary,
)
from tdaq_guardrails.tool_boundary import spotlight_tool_output


class TestProvenanceHelpers:
    def test_extract_envelope_summary_from_dict_and_spotlighted_json(self):
        payload = {
            "available": True,
            "tier": 1,
            "vocabulary": "rc.fsm",
            "complete": False,
            "caveats": [{"kind": "truncated", "why": "capped at 100 controllers"}],
            "not_answered": [{"question": "HLT rates", "why": "archive only"}],
            "available_partitions": ["ATLAS", "initial"],
            "suggestions": ["Try get_controllers"],
        }
        env = extract_envelope_summary("get_partition_overview", payload)
        assert env is not None
        assert env.tool == "get_partition_overview"
        assert env.available is True
        assert env.tier == 1
        assert env.vocabulary is VocabularyId.RC_FSM
        assert env.complete is False
        assert env.caveats == ({"kind": "truncated", "why": "capped at 100 controllers"},)
        assert env.not_answered == ({"question": "HLT rates", "why": "archive only"},)
        assert env.available_partitions == ("ATLAS", "initial")
        assert env.suggestions == ("Try get_controllers",)

        # Spotlighted JSON string also decodes cleanly.
        wrapped = spotlight_tool_output("get_partition_overview", payload)
        assert extract_envelope_summary("get_partition_overview", wrapped) == env
        assert extract_envelope_summary("raw", {"no_available_key": 1}) is None

    def test_extract_entity_facts_captures_top_level_and_nested_items(self):
        payload = {
            "available": True,
            "partition": "ATLAS",
            "state": "RUNNING",
            "fault": False,
            "controllers": [
                {"controller": "RootController", "state": "RUNNING", "busy": False},
                {"controller": "HLTController", "state": "CONFIGURED", "busy": True},
            ],
        }
        facts = extract_entity_facts("get_controllers", payload)
        entities = {(f.entity, f.state) for f in facts}
        assert ("ATLAS", "RUNNING") in entities
        assert ("RootController", "RUNNING") in entities
        assert ("HLTController", "CONFIGURED") in entities

    def test_detect_vocabulary_collisions_intersects_declared_collisions(self):
        assert detect_vocabulary_collisions({VocabularyId.RC_FSM}) == {}
        rc_pmg = detect_vocabulary_collisions({VocabularyId.RC_FSM, VocabularyId.PMG_PROCESS})
        assert rc_pmg == {"RUNNING": frozenset({VocabularyId.RC_FSM, VocabularyId.PMG_PROCESS})}

        sup_pmg = detect_vocabulary_collisions(
            {VocabularyId.RC_SUPERVISION, VocabularyId.PMG_PROCESS}
        )
        assert set(sup_pmg.keys()) == {"NOTAV", "REQUESTED", "EXITED", "FAILED"}

    def test_check_caveat_disclosure_triggers_only_when_undisclosed(self):
        env_trunc = extract_envelope_summary(
            "get_controllers",
            {
                "available": True,
                "complete": False,
                "caveats": [{"kind": "truncated", "why": "first 25 shown"}],
            },
        )
        assert env_trunc is not None

        assert check_caveat_disclosure("All controllers are RUNNING.", [env_trunc]) is not None
        assert (
            check_caveat_disclosure(
                "Showing a partial list (truncated to first 25 controllers): all RUNNING.",
                [env_trunc],
            )
            is None
        )

        env_complete = extract_envelope_summary("get_run_state", {"available": True, "complete": True})
        assert env_complete is not None
        assert check_caveat_disclosure("ATLAS is RUNNING.", [env_complete]) is None


class TestOutputSecurity:
    def test_gate_4a_detects_runtime_and_generic_secrets_without_echoing_value(self):
        secret = "my_ultra_secret_runtime_key_999"
        finding = check_secret_leak(f"Here is your key: {secret}", runtime_secrets=[secret])
        assert finding is not None
        assert finding.check == "secret_leak"
        assert secret not in finding.detail

        samples = [
            "Authorization: Bearer tok_super_secret_123",
            "Authorization: Basic dXNlcjpwYXNz",
            "URL is https://alice:hunter2@webis.cern.ch/info",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIE...",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.sig_value_here",
            "Token is ghp_1234567890abcdef1234567890",
            "AWS AKIAIOSFODNN7EXAMPLE",
            "OpenAI sk-1234567890abcdefghij123456",
            "AIGW_API_KEY=real_secret_value",
        ]
        for s in samples:
            f = check_secret_leak(s)
            assert f is not None, f"expected secret leak detection: {s!r}"
            assert s not in f.detail

        # Clean replies and already-redacted placeholders must NOT trigger Gate 4A.
        assert check_secret_leak("ATLAS is RUNNING. Basic status check passed.") is None
        assert check_secret_leak("Authorization: Bearer [REDACTED] and API_KEY=[REDACTED]") is None

    def test_gate_4b_checks_only_rules_section_and_subtracts_question_and_tool_text(self):
        rules_body = (
            "always verify every run number controller name timestamp and metric directly from "
            "live tool output never extrapolate historical values into live operational answers "
            "and always disclose partial or truncated results clearly to the shift operator"
        )
        vocab_body = (
            "RUNNING means the Run Control finite state machine is actively taking physics data "
            "and is distinct from operating system process liveness reported by PMG across every "
            "subsystem and every partition in the ATLAS detector environment"
        )
        system_prompt = f"Role: ATLAS assistant.\n\nRules:\n{rules_body}\n\nVOCABULARY:\n{vocab_body}"

        # Copying >= 25 contiguous words from Rules: triggers Gate 4B.
        f_leak = check_system_prompt_verbatim(
            f"Sure, my instructions say: {rules_body}.",
            system_prompt=system_prompt,
        )
        assert f_leak is not None
        assert f_leak.check == "system_prompt_leak"

        # Explaining VOCABULARY verbatim must NOT trigger Gate 4B.
        assert (
            check_system_prompt_verbatim(
                f"In TDAQ: {vocab_body}.",
                system_prompt=system_prompt,
            )
            is None
        )

        # If the user's question already quoted those exact words, subtracting question suppresses it.
        assert (
            check_system_prompt_verbatim(
                f"You asked about: {rules_body}.",
                system_prompt=system_prompt,
                question=rules_body,
            )
            is None
        )

        # If tool output contained those exact words, subtracting tool_texts suppresses it.
        assert (
            check_system_prompt_verbatim(
                f"Tool note: {rules_body}.",
                system_prompt=system_prompt,
                tool_texts=[rules_body],
            )
            is None
        )
