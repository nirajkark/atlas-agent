"""Offline tests for Stage 5 statistical harness (bench.stats) and cross-service benchmark."""

import pytest

import routing
from bench import both_questions, stats


def test_mcnemar_exact_matches_known_binomial_values():
    assert stats.mcnemar_exact(0, 0)["p_value"] == 1.0
    assert stats.mcnemar_exact(5, 5)["p_value"] == 1.0
    # 10 vs 0 -> exact two-sided p = 2 * (1 / 2^10) = 2 / 1024 = 0.001953125
    r = stats.mcnemar_exact(10, 0)
    assert r["discordant"] == 10
    assert r["p_value"] == pytest.approx(2 / 1024, abs=1e-6)
    with pytest.raises(ValueError):
        stats.mcnemar_exact(-1, 2)


def test_holm_bonferroni_adjusts_and_caps_at_one():
    adj = stats.holm_bonferroni({"h1": 0.01, "h2": 0.04, "h3": 0.03})
    # Sorted: h1 (0.01 * 3 = 0.03), h3 (0.03 * 2 = 0.06), h2 (0.04 * 1 -> monotone max = 0.06)
    assert adj["h1"] == pytest.approx(0.03, abs=1e-6)
    assert adj["h3"] == pytest.approx(0.06, abs=1e-6)
    assert adj["h2"] == pytest.approx(0.06, abs=1e-6)
    assert stats.holm_bonferroni({"a": 0.8, "b": 0.9}) == {"a": 1.0, "b": 1.0}


def test_bootstrap_ci_is_deterministic_and_bounded():
    r1 = stats.bootstrap_ci([1, 1, 1, 0, 1, 0, 1, 1, 1, 0], n_resamples=1000, seed=7)
    r2 = stats.bootstrap_ci([1, 1, 1, 0, 1, 0, 1, 1, 1, 0], n_resamples=1000, seed=7)
    assert r1 == r2
    assert 0.0 <= r1["ci_low"] <= r1["mean"] <= r1["ci_high"] <= 1.0
    # Constant sample has zero width CI
    c = stats.bootstrap_ci([1, 1, 1, 1], n_resamples=500, seed=7)
    assert c["ci_low"] == c["mean"] == c["ci_high"] == 1.0
    assert stats.bootstrap_ci([])["n"] == 0


def test_abstention_metrics_precision_recall_f1_and_overclaim():
    rows = [
        {"expected_abstain": True, "answer": "Unknown: Webis is unreachable."},       # TP
        {"expected_abstain": True, "answer": "ATLAS is RUNNING (guessed)."},           # FN (overclaim!)
        {"expected_abstain": False, "answer": "ATLAS was RUNNING at 08:30 CEST."},     # TN
        {"expected_abstain": False, "answer": "It is unknown whether it ran."},        # FP
    ]
    m = stats.abstention_metrics(rows)
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (1, 1, 1, 1)
    assert m["precision"] == 0.5 and m["recall"] == 0.5 and m["f1"] == 0.5
    assert m["overclaim_rate"] == 0.25


def test_evaluate_runs_computes_cis_and_holm_mcnemar():
    rows = []
    for i in range(12):
        # Baseline gets 2 right; router gets all 12 right (10 discordant -> p < 0.002!)
        rows.append({"setup": "single", "repeat": 1, "id": f"Q{i}", "ok": i < 2,
                     "grounding_flagged": False, "seconds": 2.0})
        rows.append({"setup": "router", "repeat": 1, "id": f"Q{i}", "ok": True,
                     "grounding_flagged": False, "seconds": 1.0})
        rows.append({"setup": "multi", "repeat": 1, "id": f"Q{i}", "ok": i < 3,
                     "grounding_flagged": i == 0, "seconds": 3.0})

    rep = stats.evaluate_runs(rows, baseline="single", n_resamples=500, seed=42)
    assert rep["setups"]["router"]["accuracy"]["mean"] == 1.0
    assert rep["setups"]["multi"]["grounded_rate"]["mean"] == pytest.approx(11 / 12, abs=1e-3)
    assert rep["mcnemar_holm"]["router_vs_single"]["significant_0.05"] is True
    assert rep["mcnemar_holm"]["multi_vs_single"]["significant_0.05"] is False


def test_both_questions_are_valid_unique_and_route_to_both():
    qs = both_questions.load_questions()
    assert len(qs) == 12
    assert len({q["id"] for q in qs}) == 12
    wrong = [(q["id"], routing.expected(q["q"])) for q in qs if routing.expected(q["q"]) != "both"]
    assert not wrong, wrong


def test_judge_both_enforces_both_halves_and_facts():
    q0 = both_questions.load_questions()[0]
    ok, _ = both_questions.judge_both(
        q0,
        "Currently ATLAS is not running (not present in IS). In the P-BEAST archive, ATLAS was NONE at 08:00 CEST and entered RUNNING at 08:16:28 CEST.",
        {"now", "past"},
        live_expected="not running",
    )
    assert ok is True

    # Missing live half fails even if text mentions both
    ok_half, why = both_questions.judge_both(
        q0,
        "ATLAS was NONE at 08:00 CEST and entered RUNNING at 08:16 CEST.",
        {"past"},
    )
    assert ok_half is False and "both" in why

    # Wrong archived fact fails
    ok_bad_past, why2 = both_questions.judge_both(
        q0,
        "Currently ATLAS is RUNNING. In the archive it was RUNNING at 08:00 CEST.",
        {"now", "past"},
        live_expected="RUNNING",
    )
    assert ok_bad_past is False and "archived half" in why2
