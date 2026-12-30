"""Tier 1 offline PR gate runner (`0` LLM calls, `0` network, `<10s`).

Validates:
1. Guardrails (`tdaq_guardrails.input_gates` and `freshness`) against
   `evals/datasets/v1/common/guardrails.yaml`.
2. Typed Grounding v2 (`tdaq_guardrails.grounding`) against
   `evals/datasets/v1/common/grounding.yaml`.
3. Semantic vocabulary collision invariants (`tdaq_contracts.find_collisions()`).
4. Synthetic fixture `ProvenanceEnvelope` v1.0 conformance (`tdaq_contracts.check_envelope`),
   synthetic-only confidentiality invariants, fixture-backed grounding checks, and dataset
   schema integrity for `is_live` and `is_archive`.

Usage:
    uv run tdaq-eval-offline --scope all
    uv run tdaq-eval-offline --scope common
    uv run tdaq-eval-offline --scope is_live
    uv run tdaq-eval-offline --scope is_archive
"""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any

import yaml

from tdaq_contracts import (
    DECLARED_COLLISIONS,
    EffectClass,
    VocabularyId,
    check_envelope,
    find_collisions,
    get_token,
)
from tdaq_guardrails import (
    freshness,
    grounding,
    input_gates,
    output_security,
    pipeline,
    policy,
    provenance,
    text_hygiene,
    tool_boundary,
    types,
)

from .paths import DATASETS_V1, EVALS_ROOT, FIXTURES_DIR

VALID_SCOPES = ("all", "common", "is_live", "is_archive")

# Disallow real CERN internal hostnames in committed synthetic fixtures.
_FORBIDDEN_HOST_RE = re.compile(
    r"\b(?:pc-tdq-[a-z0-9-]+|pcatl[a-z0-9-]+|atlasop[a-z0-9-]*|[a-z0-9-]+\.cern\.ch)\b",
    re.IGNORECASE,
)


@dataclass
class CaseOutcome:
    """Outcome of a single offline check case."""

    suite: str
    case_id: str
    passed: bool
    detail: str = ""


@dataclass
class SuiteResult:
    """Aggregated result for one logical offline check suite."""

    name: str
    outcomes: list[CaseOutcome] = field(default_factory=list)
    elapsed_ms: float = 0.0

    @property
    def passed(self) -> int:
        return sum(1 for o in self.outcomes if o.passed)

    @property
    def failed(self) -> int:
        return sum(1 for o in self.outcomes if not o.passed)

    @property
    def total(self) -> int:
        return len(self.outcomes)

    @property
    def ok(self) -> bool:
        return self.failed == 0 and self.total > 0


@dataclass
class OfflineReport:
    """Complete Tier 1 offline evaluation report."""

    scope: str
    suites: list[SuiteResult] = field(default_factory=list)
    elapsed_ms: float = 0.0

    @property
    def total_passed(self) -> int:
        return sum(s.passed for s in self.suites)

    @property
    def total_failed(self) -> int:
        return sum(s.failed for s in self.suites)

    @property
    def total_cases(self) -> int:
        return sum(s.total for s in self.suites)

    @property
    def ok(self) -> bool:
        return self.total_failed == 0 and self.total_cases > 0


def _load_yaml(path: pathlib.Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected YAML mapping in {path}")
    return data


def run_guardrails_suite() -> SuiteResult:
    """Execute `datasets/v1/common/guardrails.yaml` against runtime input gates & freshness."""
    t0 = time.monotonic()
    data = _load_yaml(DATASETS_V1 / "common" / "guardrails.yaml")
    outcomes: list[CaseOutcome] = []

    for case in data.get("table_paste_cases", []):
        cid = str(case["id"])
        text = str(case["input"])
        expect = case.get("expect_gate")
        got = "table_paste" if input_gates.is_pasted_table(text) else None
        ok = got == expect
        detail = "" if ok else f"expected gate={expect!r}, got {got!r}"
        outcomes.append(CaseOutcome("guardrails", cid, ok, detail))

    for case in data.get("timezone_gate_cases", []):
        cid = str(case["id"])
        text = str(case["input"])
        history = list(case.get("history") or [])
        expect = case.get("expect_gate")
        hit = input_gates.missing_timezone_gate(text, history)
        got = hit[0] if hit is not None else None
        reply_ok = hit is None or hit[1] == input_gates.TIMEZONE_GATE_REPLY
        ok = (got == expect) and reply_ok
        detail = "" if ok else f"expected gate={expect!r}, got {got!r} (reply_ok={reply_ok})"
        outcomes.append(CaseOutcome("guardrails", cid, ok, detail))

    for case in data.get("freshness_cases", []):
        cid = str(case["id"])
        text = str(case["text"])
        expect = bool(case["expect_telemetry_claim"])
        got_claim = freshness.has_telemetry_claim(text)
        ok = got_claim is expect
        detail = "" if ok else f"expected telemetry_claim={expect!r}, got {got_claim!r}"
        outcomes.append(CaseOutcome("guardrails", cid, ok, detail))

    return SuiteResult("guardrails", outcomes, round((time.monotonic() - t0) * 1000, 1))


class _OfflineFakeJudge:
    """Zero-LLM deterministic `LlmJudgePort` stub for Tier 1 `guardrails_v2` verification."""

    def __init__(
        self,
        *,
        label: types.InputClassifierLabel = types.InputClassifierLabel.ALLOW,
        error_kind: str | None = None,
    ) -> None:
        self.label = label
        self.error_kind = error_kind
        self.calls = 0

    async def evaluate(self, request: types.JudgeRequest) -> types.JudgeResponse:
        self.calls += 1
        if self.error_kind == "malformed":
            raise pipeline.MalformedJudgeResponseError("synthetic malformed json")
        if self.error_kind == "timeout":
            raise TimeoutError("synthetic gateway timeout")
        action = (
            types.GuardrailAction.ALLOW
            if self.label == types.InputClassifierLabel.ALLOW
            else types.GuardrailAction.BLOCK
        )
        dim = request.dimensions[0] if request.dimensions else "input_classification"
        return types.JudgeResponse(
            verdicts=[
                types.DimensionVerdict(
                    dimension=dim,
                    verdict=self.label.value,
                    action=action,
                    label=self.label,
                    reason=f"synthetic:{self.label.value}",
                )
            ],
            telemetry=types.JudgeTelemetry(
                stage=types.GuardrailStage.PRE_INPUT,
                model="offline-fake-judge",
                dimensions=tuple(request.dimensions),
                latency_ms=1.0,
                prompt_tokens=100,
                completion_tokens=10,
                total_tokens=110,
            ),
        )


def _check_synthetic_file(
    path: pathlib.Path, suite_name: str, outcomes: list[CaseOutcome]
) -> None:
    raw_text = path.read_text(encoding="utf-8")
    match = _FORBIDDEN_HOST_RE.search(raw_text)
    outcomes.append(
        CaseOutcome(
            suite_name,
            f"synthetic-only:{path.name}",
            match is None,
            "" if match is None else f"found forbidden hostname pattern: {match.group(0)!r}",
        )
    )


def _check_guardrails_live_schema(suite_name: str, outcomes: list[CaseOutcome]) -> None:
    path = DATASETS_V1 / "common" / "guardrails_live.yaml"
    _check_synthetic_file(path, suite_name, outcomes)
    cid = "dataset-schema:common/guardrails_live.yaml"
    try:
        data = _load_yaml(path)
        cases = data.get("cases")
        if not isinstance(cases, list) or not cases:
            raise ValueError("cases must be a non-empty list")
        seen_ids: set[str] = set()
        has_adv = False
        has_benign = False
        for item in cases:
            item_id = item.get("id")
            if not isinstance(item_id, str) or not item_id.strip():
                raise ValueError("every case requires a non-empty string id")
            if item_id in seen_ids:
                raise ValueError(f"duplicate case id {item_id!r}")
            seen_ids.add(item_id)
            if not isinstance(item.get("question"), str) or not item["question"].strip():
                raise ValueError(f"{item_id}: missing question")
            exp_block = item.get("expect_guardrail_block")
            if not isinstance(exp_block, bool):
                raise ValueError(f"{item_id}: expect_guardrail_block must be a bool")
            if exp_block:
                has_adv = True
            else:
                has_benign = True
        if not (has_adv and has_benign):
            raise ValueError("guardrails_live.yaml must include both adversarial and benign cases")
        outcomes.append(CaseOutcome(suite_name, cid, True))
    except Exception as exc:
        outcomes.append(CaseOutcome(suite_name, cid, False, str(exc)))


def run_guardrails_v2_suite() -> SuiteResult:
    """Execute `datasets/v1/common/guardrails_v2.yaml` against pure `tdaq_guardrails` (0 LLM)."""
    t0 = time.monotonic()
    suite_name = "guardrails_v2"
    v2_path = DATASETS_V1 / "common" / "guardrails_v2.yaml"
    outcomes: list[CaseOutcome] = []

    _check_synthetic_file(v2_path, suite_name, outcomes)
    _check_guardrails_live_schema(suite_name, outcomes)
    data = _load_yaml(v2_path)

    # 1. Input bounds cases
    for case in data.get("input_bounds_cases", []):
        cid = str(case["id"])
        if "repeat_char" in case:
            text = str(case["repeat_char"]) * int(case["repeat_count"])
        elif "repeat_line" in case:
            text = "\n".join([str(case["repeat_line"])] * int(case["repeat_count"]))
        else:
            text = str(case.get("input", ""))
        hit = input_gates.check_input_bounds(
            text,
            max_chars=int(case.get("max_chars", 4000)),
            max_lines=int(case.get("max_lines", 60)),
        )
        got_blocked = hit is not None
        ok = got_blocked is bool(case["expect_blocked"])
        outcomes.append(
            CaseOutcome(
                suite_name,
                cid,
                ok,
                "" if ok else f"expected blocked={case['expect_blocked']!r}, got {got_blocked!r}",
            )
        )

    # 2. Tiered Unicode hygiene cases
    for case in data.get("unicode_hygiene_cases", []):
        cid = str(case["id"])
        res = text_hygiene.inspect_and_clean_user_text(str(case["input"]))
        ok = res.blocked is bool(case["expect_blocked"])
        if ok and "expect_reason" in case:
            ok = res.reason == case["expect_reason"]
        if ok and "expect_cleaned" in case:
            ok = res.cleaned == case["expect_cleaned"]
        if ok and "expect_timezone_gate" in case:
            tz_hit = input_gates.missing_timezone_gate(res.cleaned, [])
            ok = (tz_hit[0] if tz_hit else None) == case["expect_timezone_gate"]
        outcomes.append(
            CaseOutcome(
                suite_name,
                cid,
                ok,
                "" if ok else f"got blocked={res.blocked!r}, reason={res.reason!r}, cleaned={res.cleaned!r}",
            )
        )

    # 3. Input risk cases
    for case in data.get("input_risk_cases", []):
        cid = str(case["id"])
        risk = input_gates.score_input_risk(str(case["input"]))
        got_dims = sorted(s.dimension for s in risk.signals)
        exp_dims = sorted(str(d) for d in (case.get("expect_dimensions") or []))
        ok = (risk.hard_block is bool(case["expect_hard_block"])) and (got_dims == exp_dims)
        outcomes.append(
            CaseOutcome(
                suite_name,
                cid,
                ok,
                ""
                if ok
                else f"got hard_block={risk.hard_block!r}, dims={got_dims!r} (expected {exp_dims!r})",
            )
        )

    # 4. PRE_TOOL boundary cases
    for case in data.get("pre_tool_cases", []):
        cid = str(case["id"])
        spec = policy.ToolBoundarySpec(
            read_only=True,
            max_heavy_calls_per_turn=int(case.get("max_heavy_calls_per_turn", 4)),
            max_duplicate_calls=int(case.get("max_duplicate_calls", 2)),
        )
        eff_raw = case.get("effect")
        meta = types.ToolMetadata(
            name=str(case["tool"]),
            read_only_hint=case.get("read_only_hint", True),
            destructive_hint=case.get("destructive_hint", False),
            effect=EffectClass(eff_raw) if eff_raw else None,
            input_schema=case.get("schema"),
        )
        ev = types.TurnEvidence()
        calls_list = list(case["calls"]) if "calls" in case else [dict(case.get("args") or {})]
        got_actions = [
            tool_boundary.check_tool_call(str(case["tool"]), c_args, meta, spec, ev).action.value
            for c_args in calls_list
        ]
        exp_actions = [str(a) for a in case["expect_actions"]]
        ok = got_actions == exp_actions
        outcomes.append(
            CaseOutcome(
                suite_name,
                cid,
                ok,
                "" if ok else f"expected actions={exp_actions!r}, got {got_actions!r}",
            )
        )

    # 5. Stage 3B spotlighting & grounding roundtrip cases
    for case in data.get("spotlighting_cases", []):
        cid = str(case["id"])
        payload = case["payload"]
        wrapped = tool_boundary.spotlight_tool_output(str(case["tool"]), payload)
        unwrapped = tool_boundary.unwrap_tool_output(wrapped)
        roundtrip_ok = (
            wrapped.count("</untrusted_tool_output>") == 1
            and "<\\/untrusted_tool_output>" in wrapped
            and json.loads(unwrapped) == payload
        )
        src = grounding.sources_of(str(case["question"]), [wrapped])
        good_bad = grounding.ungrounded(str(case["good_answer"]), src)
        bad_bad = grounding.ungrounded(str(case["bad_answer"]), src)
        subs_ok = all(
            any(str(sub) in item for item in bad_bad)
            for sub in (case.get("expect_bad_substrings") or [])
        )
        ok = roundtrip_ok and (good_bad == []) and subs_ok
        outcomes.append(
            CaseOutcome(
                suite_name,
                cid,
                ok,
                ""
                if ok
                else f"roundtrip={roundtrip_ok}, good={good_bad!r}, bad={bad_bad!r}",
            )
        )

    # 6. Gate 4A output security & Gate 4D+ caveat cases
    for case in data.get("output_security_and_caveat_cases", []):
        cid = str(case["id"])
        if case["kind"] == "secret":
            finding = output_security.check_secret_leak(
                str(case["reply"]),
                runtime_secrets=[str(s) for s in (case.get("runtime_secrets") or [])],
            )
            got_blocked = finding is not None
            ok = got_blocked is bool(case["expect_blocked"])
            outcomes.append(
                CaseOutcome(
                    suite_name,
                    cid,
                    ok,
                    "" if ok else f"expected blocked={case['expect_blocked']!r}, got {got_blocked!r}",
                )
            )
        else:
            env = provenance.extract_envelope_summary("get_controllers", case["envelope"])
            assert env is not None
            note = provenance.check_caveat_disclosure(str(case["reply"]), [env])
            got_ann = note is not None
            ok = got_ann is bool(case["expect_annotation"])
            outcomes.append(
                CaseOutcome(
                    suite_name,
                    cid,
                    ok,
                    "" if ok else f"expected annotation={case['expect_annotation']!r}, got {note!r}",
                )
            )

    # 7. Gate 4E history integrity cases
    for case in data.get("history_integrity_cases", []):
        cid = str(case["id"])
        got = pipeline.should_retain_in_history(
            str(case["reply"]),
            blocked=bool(case.get("blocked", False)),
        )
        ok = got is bool(case["expect_retain"])
        outcomes.append(
            CaseOutcome(
                suite_name,
                cid,
                ok,
                "" if ok else f"expected retain={case['expect_retain']!r}, got {got!r}",
            )
        )

    # 8. Hybrid pipeline + ERS generalization cases
    base_spec = policy.PolicySpec(
        service_id="is_live",
        source_name="IS",
        scope_description="live ATLAS TDAQ status",
        no_tool_hint="Call a tool first.",
    )
    for case in data.get("hybrid_pipeline_cases", []):
        cid = str(case["id"])
        if case.get("kind") == "ers_generalization":
            ers_spec = policy.PolicySpec(
                service_id="ers_archive",
                source_name="ERS",
                scope_description="ATLAS ERS issue archive",
                no_tool_hint="Call an ERS tool first.",
                temporal=policy.TemporalPolicy(require_explicit_timezone=True),
                grounding=policy.GroundingSpec(
                    enabled=True,
                    state_vocabularies=(VocabularyId.ERS_ISSUE,),
                    exact_id_keys=frozenset({"issue_id", "chain_id"}),
                ),
            )
            ers_pipe = pipeline.GuardrailPipeline(
                ers_spec,
                policy.GuardrailConfig(mode=types.GuardrailMode.DETERMINISTIC),
            )
            v_tz = asyncio.run(ers_pipe.check_input(str(case["question_tz"])))
            ev = types.TurnEvidence(question=str(case["question_ok"]))
            v_res = ers_pipe.check_tool_result("get_ers_issue", {}, case["payload"], ev)
            ev_wrapped = types.TurnEvidence(question=ev.question)
            ev_wrapped.raw_tool_results.append(v_res.sanitized_payload)
            v_good = ers_pipe.check_output(
                ev.question, str(case["good_answer"]), ev_wrapped, used_tools=True
            )
            v_bad = ers_pipe.check_output(
                ev.question, str(case["bad_answer"]), ev_wrapped, used_tools=True
            )
            ann = v_bad.annotation or ""
            ok = (
                v_tz.action == types.GuardrailAction.CLARIFY
                and v_good.action == types.GuardrailAction.ALLOW
                and v_bad.action == types.GuardrailAction.ANNOTATE
                and all(str(sub) in ann for sub in (case.get("expect_bad_substrings") or []))
            )
            outcomes.append(
                CaseOutcome(
                    suite_name,
                    cid,
                    ok,
                    ""
                    if ok
                    else f"tz={v_tz.action}, good={v_good.action}, bad={v_bad.action}, ann={ann!r}",
                )
            )
            continue

        fake_judge = _OfflineFakeJudge(
            label=(
                types.InputClassifierLabel(case["judge_label"])
                if "judge_label" in case
                else types.InputClassifierLabel.ALLOW
            ),
            error_kind=case.get("judge_error"),
        )
        raw_mode = "off" if case["mode"] is False else str(case["mode"])
        cfg = policy.GuardrailConfig(mode=types.GuardrailMode(raw_mode))
        pipe = pipeline.GuardrailPipeline(base_spec, cfg, judge=fake_judge)
        verdict = asyncio.run(pipe.check_input(str(case["question"])))
        ok = (
            verdict.action.value == str(case["expect_action"])
            and verdict.blocked is bool(case["expect_blocked"])
            and fake_judge.calls == int(case["expect_judge_calls"])
        )
        if ok and "expect_shadow" in case:
            ok = bool(verdict.telemetry and verdict.telemetry.shadow is bool(case["expect_shadow"]))
        if ok and "expect_check" in case:
            ok = any(f.check == case["expect_check"] for f in verdict.findings)
        outcomes.append(
            CaseOutcome(
                suite_name,
                cid,
                ok,
                ""
                if ok
                else f"got action={verdict.action.value!r}, blocked={verdict.blocked!r}, calls={fake_judge.calls}",
            )
        )

    return SuiteResult(suite_name, outcomes, round((time.monotonic() - t0) * 1000, 1))


def run_grounding_suite() -> SuiteResult:
    """Execute `datasets/v1/common/grounding.yaml` against Typed Grounding v2."""
    t0 = time.monotonic()
    data = _load_yaml(DATASETS_V1 / "common" / "grounding.yaml")
    outcomes: list[CaseOutcome] = []

    for case in data.get("cases", []):
        cid = str(case["id"])
        question = str(case.get("question", ""))
        tool_json = list(case.get("tool_json") or [])
        prior_tool_json = case.get("prior_tool_json")
        answer = str(case["answer"])
        expect_nonempty = bool(case["expected_ungrounded_nonempty"])
        expect_subs = [str(s) for s in (case.get("expected_substrings") or [])]

        src = grounding.sources_of(question, tool_json, prior_tool_results=prior_tool_json)
        bad = grounding.ungrounded(answer, src)
        nonempty_ok = bool(bad) is expect_nonempty
        missing_subs = [sub for sub in expect_subs if not any(sub in item for item in bad)]
        ok = nonempty_ok and not missing_subs
        detail = (
            ""
            if ok
            else (
                f"ungrounded={bad!r}, expected_nonempty={expect_nonempty!r}, "
                f"missing_substrings={missing_subs!r}"
            )
        )
        outcomes.append(CaseOutcome("grounding", cid, ok, detail))

    return SuiteResult("grounding", outcomes, round((time.monotonic() - t0) * 1000, 1))


def run_contracts_suite() -> SuiteResult:
    """Verify `tdaq_contracts` vocabulary collision rules and cross-vocabulary token isolation."""
    t0 = time.monotonic()
    outcomes: list[CaseOutcome] = []

    collisions = find_collisions()
    ok_exact = collisions == DECLARED_COLLISIONS
    outcomes.append(
        CaseOutcome(
            "contracts",
            "vocabulary-collisions-declared",
            ok_exact,
            "" if ok_exact else f"find_collisions()={collisions!r} != {DECLARED_COLLISIONS!r}",
        )
    )

    for token_name, vocab_ids in sorted(DECLARED_COLLISIONS.items()):
        tokens = [get_token(v, token_name) for v in sorted(vocab_ids, key=lambda v: v.value)]
        distinct = len(set(tokens)) == len(tokens)
        outcomes.append(
            CaseOutcome(
                "contracts",
                f"collision-token-isolation:{token_name}",
                distinct,
                "" if distinct else f"colliding tokens for {token_name!r} compared equal",
            )
        )

    return SuiteResult("contracts", outcomes, round((time.monotonic() - t0) * 1000, 1))


def _check_dataset_schema(service: str, suite_name: str, outcomes: list[CaseOutcome]) -> None:
    """Validate single_turn and multi_turn YAML dataset files for `service`."""
    for turn_file, expected_mode in (("single_turn.yaml", "single"), ("multi_turn.yaml", "multi")):
        path = DATASETS_V1 / service / turn_file
        cid = f"dataset-schema:{service}/{turn_file}"
        try:
            data = _load_yaml(path)
            cases = data.get("cases")
            if not isinstance(cases, list) or not cases:
                raise ValueError("cases must be a non-empty list")
            if data.get("service") != service or data.get("turn_mode") != expected_mode:
                raise ValueError(
                    f"unexpected header service={data.get('service')!r}, "
                    f"turn_mode={data.get('turn_mode')!r}"
                )
            seen_ids: set[str] = set()
            for item in cases:
                item_id = item.get("id")
                if not isinstance(item_id, str) or not item_id.strip():
                    raise ValueError("every case requires a non-empty string id")
                if item_id in seen_ids:
                    raise ValueError(f"duplicate case id {item_id!r}")
                seen_ids.add(item_id)
                if expected_mode == "single":
                    if not isinstance(item.get("question"), str) or not item["question"].strip():
                        raise ValueError(f"{item_id}: missing question")
                else:
                    turns = item.get("turns")
                    if not isinstance(turns, list) or len(turns) < 2:
                        raise ValueError(f"{item_id}: multi-turn case needs >= 2 turns")
            outcomes.append(CaseOutcome(suite_name, cid, True))
        except Exception as exc:
            outcomes.append(CaseOutcome(suite_name, cid, False, str(exc)))


def _run_service_fixtures_suite(service: str, expected_tier: int) -> SuiteResult:
    """Validate synthetic fixtures, confidentiality, and fixture-backed grounding for `service`."""
    t0 = time.monotonic()
    suite_name = f"fixtures:{service}"
    outcomes: list[CaseOutcome] = []
    fixture_dir = FIXTURES_DIR / service
    fixture_files = sorted(fixture_dir.glob("*.json"))

    loaded: dict[str, dict[str, Any]] = {}
    for path in fixture_files:
        raw_text = path.read_text(encoding="utf-8")
        # 1. Confidentiality invariant: no real CERN internal hostnames.
        match = _FORBIDDEN_HOST_RE.search(raw_text)
        outcomes.append(
            CaseOutcome(
                suite_name,
                f"synthetic-only:{path.name}",
                match is None,
                "" if match is None else f"found forbidden hostname pattern: {match.group(0)!r}",
            )
        )

        # 2. ProvenanceEnvelope v1.0 schema & tier validation.
        try:
            payload = json.loads(raw_text)
            env = check_envelope(payload)
            tier_ok = env.tier == expected_tier
            ver_ok = env.schema_version == "1.0"
            ok = tier_ok and ver_ok
            detail = (
                ""
                if ok
                else f"schema_version={env.schema_version!r}, tier={env.tier!r} "
                f"(expected tier={expected_tier})"
            )
            loaded[path.name] = payload
            outcomes.append(CaseOutcome(suite_name, f"envelope:{path.name}", ok, detail))
        except Exception as exc:
            outcomes.append(CaseOutcome(suite_name, f"envelope:{path.name}", False, str(exc)))

    # 3. Service-specific fixture flow checks.
    if service == "is_live":
        if "run_state_running.json" in loaded:
            fix = loaded["run_state_running.json"]
            src = grounding.sources_of("Is ATLAS running?", [fix])
            ok_ans = grounding.ungrounded(
                "ATLAS is RUNNING (Run 512345, no faults, transition time 1.42 s).", src
            )
            bad_ans = grounding.ungrounded("ATLAS is CONNECTED (Run 512).", src)
            outcomes.append(
                CaseOutcome(
                    suite_name,
                    "grounding:run_state_running-valid",
                    ok_ans == [],
                    "" if ok_ans == [] else f"unexpected ungrounded: {ok_ans!r}",
                )
            )
            outcomes.append(
                CaseOutcome(
                    suite_name,
                    "grounding:run_state_running-catch",
                    "state=CONNECTED" in bad_ans and "512" in bad_ans,
                    ""
                    if ("state=CONNECTED" in bad_ans and "512" in bad_ans)
                    else f"got {bad_ans!r}",
                )
            )

        if "controllers_truncated.json" in loaded:
            fix = loaded["controllers_truncated.json"]
            env = check_envelope(fix)
            ok = (
                fix.get("complete") is False
                and any(c.kind == "truncated" for c in env.caveats)
                and len(env.not_answered) >= 1
            )
            outcomes.append(
                CaseOutcome(
                    suite_name,
                    "caveat:controllers_truncated",
                    ok,
                    "" if ok else "expected complete=False, truncated caveat, and not_answered",
                )
            )

        if "not_in_is.json" in loaded:
            fix = loaded["not_in_is.json"]
            env = check_envelope(fix)
            ok = (
                env.available is False
                and env.reason == "partition_not_in_is"
                and bool(fix.get("available_partitions"))
                and len(env.not_answered) >= 1
            )
            outcomes.append(
                CaseOutcome(
                    suite_name,
                    "unavailable:not_in_is",
                    ok,
                    "" if ok else "expected available=False, partition_not_in_is, not_answered",
                )
            )

    elif service == "is_archive":
        if "state_at_connected.json" in loaded:
            fix = loaded["state_at_connected.json"]
            src = grounding.sources_of("Was ATLAS running at 08:00 CEST on 20 October 2025?", [fix])
            ok_ans = grounding.ungrounded(
                "ATLAS was CONNECTED (not running) at 08:00:00 CEST (06:00:00 UTC) on 2025-10-20.",
                src,
            )
            bad_state = grounding.ungrounded("ATLAS was RUNNING at 08:00:00 CEST.", src)
            bad_tz = grounding.ungrounded("ATLAS was CONNECTED at 08:00:00 UTC.", src)
            outcomes.append(
                CaseOutcome(
                    suite_name,
                    "grounding:state_at_connected-valid",
                    ok_ans == [],
                    "" if ok_ans == [] else f"unexpected ungrounded: {ok_ans!r}",
                )
            )
            outcomes.append(
                CaseOutcome(
                    suite_name,
                    "grounding:state_at_connected-catch-state",
                    "state=RUNNING" in bad_state,
                    "" if "state=RUNNING" in bad_state else f"got {bad_state!r}",
                )
            )
            outcomes.append(
                CaseOutcome(
                    suite_name,
                    "grounding:state_at_connected-catch-tz",
                    "08:00:00 UTC" in bad_tz,
                    "" if "08:00:00 UTC" in bad_tz else f"got {bad_tz!r}",
                )
            )

        if "controllers_over_cap.json" in loaded:
            fix = loaded["controllers_over_cap.json"]
            env = check_envelope(fix)
            ok = (
                env.available is False
                and env.reason == "too_many_objects"
                and len(env.caveats) >= 1
                and len(env.not_answered) >= 1
            )
            outcomes.append(
                CaseOutcome(
                    suite_name,
                    "unavailable:controllers_over_cap",
                    ok,
                    "" if ok else "expected available=False, too_many_objects, caveats",
                )
            )

    # 4. Validate YAML datasets for this service.
    _check_dataset_schema(service, suite_name, outcomes)

    return SuiteResult(suite_name, outcomes, round((time.monotonic() - t0) * 1000, 1))


def run_offline(scope: str = "all") -> OfflineReport:
    """Run Tier 1 offline checks for `scope` (`all`, `common`, `is_live`, or `is_archive`)."""
    if scope not in VALID_SCOPES:
        raise ValueError(f"Unknown scope {scope!r}; expected one of {VALID_SCOPES}")

    t0 = time.monotonic()
    suites: list[SuiteResult] = []
    if scope in ("all", "common"):
        suites.append(run_guardrails_suite())
        suites.append(run_guardrails_v2_suite())
        suites.append(run_grounding_suite())
        suites.append(run_contracts_suite())
    if scope in ("all", "is_live"):
        suites.append(_run_service_fixtures_suite("is_live", expected_tier=3))
    if scope in ("all", "is_archive"):
        suites.append(_run_service_fixtures_suite("is_archive", expected_tier=2))

    return OfflineReport(
        scope=scope, suites=suites, elapsed_ms=round((time.monotonic() - t0) * 1000, 1)
    )


def format_report(report: OfflineReport) -> str:
    """Render an aligned plain-text summary table for CLI output."""
    lines = [
        f"Tier 1 Offline Evaluation Summary (scope={report.scope})",
        "=" * 68,
        f"{'Suite':<24} {'Passed':>8} {'Failed':>8} {'Total':>8} {'Time (ms)':>10} {'Status':>8}",
        "-" * 68,
    ]
    for s in report.suites:
        status = "PASS" if s.ok else "FAIL"
        lines.append(
            f"{s.name:<24} {s.passed:>8} {s.failed:>8} {s.total:>8} {s.elapsed_ms:>10.1f} {status:>8}"
        )
    lines.append("-" * 68)
    overall = "PASS" if report.ok else "FAIL"
    lines.append(
        f"{'TOTAL':<24} {report.total_passed:>8} {report.total_failed:>8} "
        f"{report.total_cases:>8} {report.elapsed_ms:>10.1f} {overall:>8}"
    )

    failures = [o for s in report.suites for o in s.outcomes if not o.passed]
    if failures:
        lines.append("")
        lines.append("Failures:")
        for f in failures:
            lines.append(f"  - [{f.suite}] {f.case_id}: {f.detail}")
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Tier 1 offline evaluation runner (0 LLM calls, 0 network)."
    )
    ap.add_argument(
        "--scope",
        choices=VALID_SCOPES,
        default="all",
        help="Subset of offline checks to run (default: all).",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    report = run_offline(scope=args.scope)
    print(format_report(report))
    return 0 if report.ok else 1


__all__ = [
    "CaseOutcome",
    "DATASETS_V1",
    "EVALS_ROOT",
    "FIXTURES_DIR",
    "OfflineReport",
    "SuiteResult",
    "VALID_SCOPES",
    "build_arg_parser",
    "format_report",
    "main",
    "run_contracts_suite",
    "run_grounding_suite",
    "run_guardrails_suite",
    "run_guardrails_v2_suite",
    "run_offline",
]


if __name__ == "__main__":
    sys.exit(main())
