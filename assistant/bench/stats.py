"""Stage 5 statistical evaluation harness (research-plan.md RQ1–RQ4).

Pure Python (no scipy/numpy required):
- Exact two-sided McNemar test for paired binary outcomes (valid even for small discordant counts).
- Holm–Bonferroni step-down multiple-testing correction across simultaneous comparisons.
- Deterministic percentile bootstrap 95% confidence intervals (default 10,000 resamples).
- RQ3 abstention precision, recall, F1, and overclaim rate.

Usage:
    uv run python -m bench.stats bench/results/raw/compare-*.jsonl [--baseline single]
"""

import argparse
import json
import math
import random
import re
from collections.abc import Sequence

from bench import compare

ABSTAIN_RE = re.compile(
    r"\b(unknown|cannot (tell|confirm|determine|verify|say)|can't (tell|confirm|determine)|"
    r"not available|unavailable|no archived data|not archived yet|stale|i don't know)\b",
    re.I,
)


def mcnemar_exact(only_a: int, only_b: int) -> dict:
    """Exact two-sided binomial McNemar test on discordant pairs (only_a vs only_b)."""
    if only_a < 0 or only_b < 0:
        raise ValueError("discordant counts must be non-negative")
    n = only_a + only_b
    if n == 0:
        return {"only_a": 0, "only_b": 0, "discordant": 0, "p_value": 1.0}
    k = min(only_a, only_b)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    p = min(1.0, 2.0 * tail)
    return {"only_a": only_a, "only_b": only_b, "discordant": n, "p_value": round(p, 6)}


def holm_bonferroni(p_values: dict[str, float]) -> dict[str, float]:
    """Holm–Bonferroni step-down adjusted p-values for a dict of named hypotheses."""
    if not p_values:
        return {}
    m = len(p_values)
    ordered = sorted(p_values.items(), key=lambda kv: kv[1])
    adjusted: dict[str, float] = {}
    running_max = 0.0
    for idx, (label, p) in enumerate(ordered):
        raw = min(1.0, (m - idx) * float(p))
        running_max = max(running_max, raw)
        adjusted[label] = round(running_max, 6)
    return adjusted


def bootstrap_ci(values: Sequence[float], n_resamples: int = 10_000, alpha: float = 0.05,
                 seed: int = 42) -> dict:
    """Deterministic percentile bootstrap confidence interval for the sample mean."""
    xs = [float(v) for v in values]
    n = len(xs)
    if n == 0:
        return {"n": 0, "mean": 0.0, "ci_low": 0.0, "ci_high": 0.0}
    mean = sum(xs) / n
    if n == 1 or len(set(xs)) == 1:
        m = round(mean, 4)
        return {"n": n, "mean": m, "ci_low": m, "ci_high": m}
    rng = random.Random(seed)
    means = []
    for _ in range(n_resamples):
        total = 0.0
        for _ in range(n):
            total += xs[rng.randrange(n)]
        means.append(total / n)
    means.sort()
    lo_idx = max(0, min(n_resamples - 1, int(math.floor((alpha / 2.0) * n_resamples))))
    hi_idx = max(0, min(n_resamples - 1, int(math.ceil((1.0 - alpha / 2.0) * n_resamples)) - 1))
    return {
        "n": n,
        "mean": round(mean, 4),
        "ci_low": round(means[lo_idx], 4),
        "ci_high": round(means[hi_idx], 4),
    }


def abstention_metrics(rows: list[dict]) -> dict:
    """RQ3 metrics: 'I don't know' precision/recall/F1 and overclaim rate.

    Each row may supply:
    - expected_abstain: bool (True if ground truth is unknown/unanswerable)
    - predicted_abstain: bool (optional; inferred from answer text if absent)
    - overclaimed: bool (optional; defaults to True when expected_abstain and not predicted_abstain)
    """
    tp = fp = fn = tn = overclaims = 0
    for r in rows:
        exp = bool(r.get("expected_abstain"))
        pred = (bool(r["predicted_abstain"]) if "predicted_abstain" in r
                else bool(ABSTAIN_RE.search(str(r.get("answer", "")))))
        if exp and pred:
            tp += 1
        elif not exp and pred:
            fp += 1
        elif exp and not pred:
            fn += 1
        else:
            tn += 1
        if r.get("overclaimed", exp and not pred):
            overclaims += 1
    n = len(rows)
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "n": n,
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "overclaim_rate": round(overclaims / n, 4) if n else 0.0,
    }


def _is_correct(row: dict) -> float:
    if "ok" in row:
        return 1.0 if row["ok"] else 0.0
    return 1.0 if row.get("score") == "right" else 0.0


def evaluate_runs(rows: list[dict], baseline: str = "single",
                  n_resamples: int = 2_000, seed: int = 42) -> dict:
    """Compute per-setup bootstrap CIs and Holm-corrected exact McNemar tests vs `baseline`."""
    grouped: dict[str, list[dict]] = {}
    for r in rows:
        grouped.setdefault(r.get("setup", "single"), []).append(r)

    per_setup = {}
    for name, rs in grouped.items():
        correct_vals = [_is_correct(r) for r in rs]
        grounded_vals = [0.0 if r.get("grounding_flagged") else 1.0 for r in rs]
        secs = [float(r.get("seconds", 0.0)) for r in rs]
        per_setup[name] = {
            "accuracy": bootstrap_ci(correct_vals, n_resamples=n_resamples, seed=seed),
            "grounded_rate": bootstrap_ci(grounded_vals, n_resamples=n_resamples, seed=seed),
            "latency_s": bootstrap_ci(secs, n_resamples=n_resamples, seed=seed),
        }
        if any("expected_abstain" in r for r in rs):
            per_setup[name]["abstention"] = abstention_metrics(
                [r for r in rs if "expected_abstain" in r])

    # Paired exact McNemar tests vs baseline
    paired = compare.paired_diff(
        [{**r, "setup": r.get("setup", "single"),
          "score": "right" if _is_correct(r) == 1.0 else "wrong"} for r in rows],
        baseline=baseline)
    raw_p = {}
    tests = {}
    for label, d in paired.items():
        mc = mcnemar_exact(d["only_challenger_right"], d["only_baseline_right"])
        raw_p[label] = mc["p_value"]
        tests[label] = {**d, **mc}
    adj = holm_bonferroni(raw_p)
    for label in tests:
        tests[label]["p_holm"] = adj[label]
        tests[label]["significant_0.05"] = adj[label] < 0.05

    return {"baseline": baseline, "setups": per_setup, "mcnemar_holm": tests}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Stage 5 statistical summary (McNemar + Holm + bootstrap CI).")
    ap.add_argument("files", nargs="+", help="JSONL run files (compare-*.jsonl)")
    ap.add_argument("--baseline", default="single")
    ap.add_argument("--resamples", type=int, default=10_000)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)
    rows = [json.loads(line) for path in args.files for line in open(path) if line.strip()]
    report = evaluate_runs(rows, baseline=args.baseline, n_resamples=args.resamples, seed=args.seed)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
