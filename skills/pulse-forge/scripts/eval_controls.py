#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Zero-dependency empirical negative-control and statistical audit utilities
for PulseForge (Python 3.10+ stdlib only).

Subcommands:
  - `permutation`: exact tie-aware Mann-Whitney AUROC, binary Macro-F1,
    optional group-wise Macro-F1, and a two-sided permutation test.
  - `null-check`: validates Label-Shuffle negative-control AUROC runs using
    a two-sided band around 0.5 and checks for low permutation counts.
  - `collapse-check`: detects constant / near-constant prediction collapse
    (e.g., single-window offline calibration failure).
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import math
import pathlib
import random
import sys
from typing import Any


def load_records(path: pathlib.Path) -> tuple[list[dict[str, Any]], list[str]]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise ValueError("JSON input file must be a list of record objects.")
        cols: list[str] = []
        seen: set[str] = set()
        for row in data:
            for k in row.keys():
                ks = str(k)
                if ks not in seen:
                    seen.add(ks)
                    cols.append(ks)
        return data, cols

    delimiter = "\t" if suffix == ".tsv" else ","
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        if not reader.fieldnames:
            raise ValueError(f"Input file has no header row: {path}")
        rows = list(reader)
        return rows, list(reader.fieldnames)


def parse_binary_label(raw: Any) -> int:
    s = str(raw).strip()
    if s in ("0", "0.0"):
        return 0
    if s in ("1", "1.0"):
        return 1
    try:
        v = float(s)
        if v == 0.0:
            return 0
        if v == 1.0:
            return 1
    except ValueError:
        pass
    raise ValueError(f"Expected binary label (0/1), got '{raw}'.")


def compute_auroc(y_true: list[int], scores: list[float]) -> float:
    """Exact tie-aware Mann-Whitney U statistic AUROC."""
    n = len(y_true)
    if n == 0 or len(scores) != n:
        raise ValueError("y_true and scores must be non-empty and equal length.")
    n_pos = sum(1 for y in y_true if y == 1)
    n_neg = n - n_pos
    if n_pos == 0 or n_neg == 0:
        raise ValueError("AUROC requires both class 0 and class 1 to be present.")

    order = sorted(range(n), key=lambda i: scores[i])
    rank_sum_pos = 0.0
    i = 0
    while i < n:
        j = i + 1
        si = scores[order[i]]
        while j < n and scores[order[j]] == si:
            j += 1
        avg_rank = 0.5 * (i + 1 + j)
        for k in range(i, j):
            if y_true[order[k]] == 1:
                rank_sum_pos += avg_rank
        i = j

    u_stat = rank_sum_pos - 0.5 * n_pos * (n_pos + 1)
    return u_stat / (n_pos * n_neg)


def compute_macro_f1(y_true: list[int], y_pred: list[int]) -> float:
    f1s: list[float] = []
    for cls in (0, 1):
        tp = sum(1 for yt, yp in zip(y_true, y_pred) if yt == cls and yp == cls)
        fp = sum(1 for yt, yp in zip(y_true, y_pred) if yt != cls and yp == cls)
        fn = sum(1 for yt, yp in zip(y_true, y_pred) if yt == cls and yp != cls)
        denom = 2 * tp + fp + fn
        f1s.append((2.0 * tp / denom) if denom > 0 else 0.0)
    return 0.5 * (f1s[0] + f1s[1])


def quantile_linear(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        raise ValueError("Cannot compute quantile of empty list.")
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def mean_std(vals: list[float]) -> tuple[float, float]:
    m = sum(vals) / len(vals)
    var = sum((x - m) ** 2 for x in vals) / len(vals)
    return m, math.sqrt(var)


def _permute_labels(
    y_true: list[int],
    groups: list[str] | None,
    blocks: list[str] | None,
    perm_mode: str,
    rng: random.Random,
) -> list[int]:
    if perm_mode == "row" or groups is None:
        perm = list(y_true)
        rng.shuffle(perm)
        return perm

    # perm_mode == "group"
    by_group: dict[str, list[int]] = collections.defaultdict(list)
    for idx, g in enumerate(groups):
        by_group[g].append(idx)

    if blocks is not None:
        perm = list(y_true)
        for idxs in by_group.values():
            by_block: dict[str, list[int]] = collections.defaultdict(list)
            for idx in idxs:
                by_block[blocks[idx]].append(idx)
            b_keys = sorted(by_block.keys())
            if len(b_keys) < 2:
                continue
            b_labels = [y_true[by_block[bk][0]] for bk in b_keys]
            if len(set(b_labels)) < 2:
                continue
            rng.shuffle(b_labels)
            for bk, new_lbl in zip(b_keys, b_labels):
                for idx in by_block[bk]:
                    perm[idx] = new_lbl
        return perm

    constant_groups = all(len({y_true[i] for i in idxs}) == 1 for idxs in by_group.values())
    perm = list(y_true)
    if constant_groups and len(by_group) >= 2:
        g_keys = sorted(by_group.keys())
        g_labels = [y_true[by_group[g][0]] for g in g_keys]
        rng.shuffle(g_labels)
        for g, new_lbl in zip(g_keys, g_labels):
            for idx in by_group[g]:
                perm[idx] = new_lbl
    else:
        for idxs in by_group.values():
            sub_labels = [y_true[i] for i in idxs]
            rng.shuffle(sub_labels)
            for idx, new_lbl in zip(idxs, sub_labels):
                perm[idx] = new_lbl
    return perm


def cmd_permutation(args: argparse.Namespace) -> int:
    input_path = pathlib.Path(args.input_file).resolve()
    if not input_path.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Input file not found: {input_path}"}), file=sys.stderr)
        return 1
    if args.n_perms < 1:
        print(json.dumps({"status": "FAIL", "error": "--n-perms must be >= 1"}), file=sys.stderr)
        return 1

    try:
        rows, cols = load_records(input_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}), file=sys.stderr)
        return 1

    if not rows:
        print(json.dumps({"status": "FAIL", "error": "Input file contains zero rows."}), file=sys.stderr)
        return 1

    required = [args.y_col, args.score_col]
    if args.group_col:
        required.append(args.group_col)
    if args.block_col:
        required.append(args.block_col)
    missing = [c for c in required if c not in cols]
    if missing:
        print(json.dumps({"status": "FAIL", "error": f"Missing required column(s): {missing}"}), file=sys.stderr)
        return 1

    try:
        y_true = [parse_binary_label(r.get(args.y_col, "")) for r in rows]
        scores = [float(str(r.get(args.score_col, "")).strip()) for r in rows]
    except ValueError as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}), file=sys.stderr)
        return 1

    if any(math.isnan(s) or math.isinf(s) for s in scores):
        print(json.dumps({"status": "FAIL", "error": "Encountered NaN or Inf score value."}), file=sys.stderr)
        return 1

    groups: list[str] | None = None
    if args.group_col:
        groups = [str(r.get(args.group_col, "")).strip() for r in rows]
        if any(not g for g in groups):
            print(json.dumps({"status": "FAIL", "error": f"Empty value in group column '{args.group_col}'."}), file=sys.stderr)
            return 1

    blocks: list[str] | None = None
    if args.block_col:
        if args.perm_mode != "group" or groups is None:
            print(json.dumps({"status": "FAIL", "error": "--block-col requires --perm-mode group and --group-col."}), file=sys.stderr)
            return 1
        blocks = [str(r.get(args.block_col, "")).strip() for r in rows]
        if any(not b for b in blocks):
            print(json.dumps({"status": "FAIL", "error": f"Empty value in block column '{args.block_col}'."}), file=sys.stderr)
            return 1
        gb_labels: dict[tuple[str, str], set[int]] = collections.defaultdict(set)
        for g, b, y in zip(groups, blocks, y_true):
            gb_labels[(g, b)].add(y)
        mixed = [f"{g}:{b}" for (g, b), ls in sorted(gb_labels.items()) if len(ls) > 1]
        if mixed:
            print(json.dumps({"status": "FAIL", "error": f"Mixed labels within (group, block) unit(s): {mixed[:10]}"}), file=sys.stderr)
            return 1

    try:
        obs_auroc = compute_auroc(y_true, scores)
    except ValueError as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}), file=sys.stderr)
        return 1

    y_pred = [1 if s >= args.threshold else 0 for s in scores]
    macro_f1 = compute_macro_f1(y_true, y_pred)

    group_macro_f1: float | None = None
    if groups is not None:
        by_group: dict[str, list[int]] = collections.defaultdict(list)
        for idx, g in enumerate(groups):
            by_group[g].append(idx)
        gf1s = [
            compute_macro_f1([y_true[i] for i in idxs], [y_pred[i] for i in idxs])
            for idxs in by_group.values()
        ]
        group_macro_f1 = sum(gf1s) / len(gf1s)

    if args.perm_mode == "group" and groups is None:
        print(json.dumps({"status": "FAIL", "error": "--perm-mode group requires --group-col."}), file=sys.stderr)
        return 1

    rng = random.Random(args.seed)
    null_aurocs: list[float] = []
    obs_dev = abs(obs_auroc - 0.5)
    extreme_count = 0
    for _ in range(args.n_perms):
        yp = _permute_labels(y_true, groups, blocks, args.perm_mode, rng)
        pa = compute_auroc(yp, scores)
        null_aurocs.append(pa)
        if abs(pa - 0.5) >= obs_dev - 1e-12:
            extreme_count += 1

    p_two_sided = (1.0 + extreme_count) / (args.n_perms + 1.0)
    null_sorted = sorted(null_aurocs)
    null_mean, null_std = mean_std(null_aurocs)

    significant = bool(p_two_sided < args.alpha)
    direction = "positive" if obs_auroc > 0.5 else ("inverse" if obs_auroc < 0.5 else "neutral")
    if not significant:
        status = "NOT_SIGNIFICANT"
    elif obs_auroc > 0.5:
        status = "PASS"
    elif obs_auroc < 0.5:
        status = "SIGNIFICANT_INVERSE"
    else:
        status = "NOT_SIGNIFICANT"

    perm_granularity = "row" if args.perm_mode == "row" else ("group_block" if blocks is not None else "group_row")
    out: dict[str, Any] = {
        "command": "permutation",
        "status": status,
        "significant": significant,
        "direction": direction,
        "evaluation_mode": "fixed_predictions",
        "n_samples": len(y_true),
        "n_pos": sum(y_true),
        "n_neg": len(y_true) - sum(y_true),
        "perm_mode": args.perm_mode,
        "perm_granularity": perm_granularity,
        "block_col": args.block_col or None,
        "n_perms": args.n_perms,
        "seed": args.seed,
        "alpha": args.alpha,
        "threshold": args.threshold,
        "obs_auroc": round(obs_auroc, 6),
        "auroc_delta_from_chance": round(obs_auroc - 0.5, 6),
        "macro_f1": round(macro_f1, 6),
        "group_macro_f1": round(group_macro_f1, 6) if group_macro_f1 is not None else None,
        "p_two_sided": round(p_two_sided, 6),
        "null_mean": round(null_mean, 6),
        "null_std": round(null_std, 6),
        "null_q025": round(quantile_linear(null_sorted, 0.025), 6),
        "null_q975": round(quantile_linear(null_sorted, 0.975), 6),
        "interpretation_note": (
            "Permutes labels against fixed prediction scores; tests score-label alignment in either "
            "direction, not full-pipeline refit significance (run refit label-shuffle / "
            "permutation_test_score for pipeline claims and check fold sign flips on inverse results)."
        ),
    }
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_null_check(args: argparse.Namespace) -> int:
    scores: list[float] = []
    if args.json_file:
        jp = pathlib.Path(args.json_file).resolve()
        if not jp.is_file():
            print(json.dumps({"status": "FAIL", "error": f"JSON file not found: {jp}"}), file=sys.stderr)
            return 1
        data = json.loads(jp.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("scores"), list):
            raw_list = data["scores"]
        elif isinstance(data, list):
            raw_list = data
        else:
            print(json.dumps({"status": "FAIL", "error": "JSON file must be a list of numbers or {'scores': [...]}."}), file=sys.stderr)
            return 1
        try:
            scores = [float(x) for x in raw_list]
        except (TypeError, ValueError) as exc:
            print(json.dumps({"status": "FAIL", "error": str(exc)}), file=sys.stderr)
            return 1
    elif args.scores:
        scores = list(args.scores)
    else:
        print(json.dumps({"status": "FAIL", "error": "Provide --scores or --json-file."}), file=sys.stderr)
        return 1

    if not scores:
        print(json.dumps({"status": "FAIL", "error": "No AUROC scores provided."}), file=sys.stderr)
        return 1
    if any(math.isnan(s) or math.isinf(s) for s in scores):
        print(json.dumps({"status": "FAIL", "error": "Encountered NaN or Inf score value."}), file=sys.stderr)
        return 1

    m, sd = mean_std(scores)
    mean_dev = abs(m - 0.5)
    max_abs_dev_obs = max(abs(s - 0.5) for s in scores)
    inverse_shortcut_flag = m < (0.5 - args.max_abs_dev)
    positive_shortcut_flag = m > (0.5 + args.max_abs_dev)

    warnings: list[str] = []
    if len(scores) < args.min_runs:
        warnings.append("LOW_PERM_COUNT")

    errors: list[str] = []
    if mean_dev > args.max_abs_dev:
        errors.append(
            f"MEAN_DEVIATION_EXCEEDED: |mean({m:.4f}) - 0.5| = {mean_dev:.4f} > {args.max_abs_dev:.4f}"
        )
    if args.max_single_dev > 0 and max_abs_dev_obs > args.max_single_dev:
        errors.append(
            f"EXTREME_SINGLE_RUN_DEVIATION: max|score - 0.5| = {max_abs_dev_obs:.4f} > {args.max_single_dev:.4f}"
        )
    if args.max_std > 0 and sd > args.max_std:
        errors.append(
            f"EXCESSIVE_NULL_STD: std={sd:.4f} > max_std={args.max_std:.4f}"
        )
    if inverse_shortcut_flag:
        errors.append(f"INVERSE_SHORTCUT_FLAG: mean AUROC {m:.4f} < {0.5 - args.max_abs_dev:.4f}")
    if positive_shortcut_flag:
        errors.append(f"POSITIVE_SHORTCUT_FLAG: mean AUROC {m:.4f} > {0.5 + args.max_abs_dev:.4f}")

    ok = len(errors) == 0
    out = {
        "command": "null-check",
        "status": "PASS" if ok else "FAIL",
        "n_runs": len(scores),
        "min_runs": args.min_runs,
        "max_abs_dev": args.max_abs_dev,
        "max_single_dev": args.max_single_dev,
        "max_std": args.max_std,
        "mean_auroc": round(m, 6),
        "std_auroc": round(sd, 6),
        "mean_abs_dev_observed": round(mean_dev, 6),
        "max_abs_dev_observed": round(max_abs_dev_obs, 6),
        "inverse_shortcut_flag": inverse_shortcut_flag,
        "positive_shortcut_flag": positive_shortcut_flag,
        "warnings": warnings,
        "errors": errors,
    }
    print(json.dumps(out, ensure_ascii=False), file=(sys.stdout if ok else sys.stderr))
    return 0 if ok else 1


def cmd_collapse_check(args: argparse.Namespace) -> int:
    scores: list[float] = []
    if args.input_file:
        ip = pathlib.Path(args.input_file).resolve()
        if not ip.is_file():
            print(json.dumps({"status": "FAIL", "error": f"Input file not found: {ip}"}), file=sys.stderr)
            return 1
        try:
            rows, cols = load_records(ip)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"status": "FAIL", "error": str(exc)}), file=sys.stderr)
            return 1
        if args.score_col not in cols:
            print(json.dumps({"status": "FAIL", "error": f"Missing score column '{args.score_col}'."}), file=sys.stderr)
            return 1
        try:
            scores = [float(str(r.get(args.score_col, "")).strip()) for r in rows]
        except ValueError as exc:
            print(json.dumps({"status": "FAIL", "error": str(exc)}), file=sys.stderr)
            return 1
    elif args.scores:
        scores = list(args.scores)
    else:
        print(json.dumps({"status": "FAIL", "error": "Provide --input-file or --scores."}), file=sys.stderr)
        return 1

    if not scores:
        print(json.dumps({"status": "FAIL", "error": "No scores provided."}), file=sys.stderr)
        return 1
    if any(math.isnan(s) or math.isinf(s) for s in scores):
        print(json.dumps({"status": "FAIL", "error": "Encountered NaN or Inf score value."}), file=sys.stderr)
        return 1

    m, sd = mean_std(scores)
    unique_rounded = len({round(s, args.round_digits) for s in scores})
    collapsed = (sd < args.min_std) or (unique_rounded < args.min_unique)
    reasons: list[str] = []
    if sd < args.min_std:
        reasons.append(f"LOW_STD: std={sd:.8g} < min_std={args.min_std:.8g}")
    if unique_rounded < args.min_unique:
        reasons.append(f"LOW_UNIQUE: unique_rounded={unique_rounded} < min_unique={args.min_unique}")

    status = "PREDICTION_COLLAPSE" if collapsed else "PASS"
    out = {
        "command": "collapse-check",
        "status": status,
        "n_scores": len(scores),
        "mean": round(m, 6),
        "std": sd,
        "min_val": min(scores),
        "max_val": max(scores),
        "unique_rounded": unique_rounded,
        "round_digits": args.round_digits,
        "min_std": args.min_std,
        "min_unique": args.min_unique,
        "reasons": reasons,
    }
    print(json.dumps(out, ensure_ascii=False), file=(sys.stderr if collapsed else sys.stdout))
    return 1 if collapsed else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Zero-dependency empirical negative-control utilities for PulseForge.")
    sub = p.add_subparsers(dest="command", required=True)

    pp = sub.add_parser("permutation", help="Compute tie-aware AUROC, Macro-F1, and two-sided permutation test.")
    pp.add_argument("input_file", help="CSV, TSV, or JSON prediction table.")
    pp.add_argument("--y-col", default="y_true")
    pp.add_argument("--score-col", default="y_score")
    pp.add_argument("--group-col", default="")
    pp.add_argument("--block-col", default="", help="Optional block/trial column for within-group block-label swapping (requires --perm-mode group).")
    pp.add_argument("--threshold", type=float, default=0.5)
    pp.add_argument("--n-perms", type=int, default=200)
    pp.add_argument("--seed", type=int, default=42)
    pp.add_argument("--perm-mode", choices=("row", "group"), default="row")
    pp.add_argument("--alpha", type=float, default=0.05)

    pn = sub.add_parser("null-check", help="Validate Label-Shuffle AUROC runs with a two-sided band around 0.5.")
    pn.add_argument("--scores", type=float, nargs="+", default=[])
    pn.add_argument("--json-file", default="")
    pn.add_argument("--max-abs-dev", type=float, default=0.15)
    pn.add_argument("--max-single-dev", type=float, default=0.25, help="Reject any single run deviating more than this from 0.5 (0 disables).")
    pn.add_argument("--max-std", type=float, default=0.15, help="Reject null runs whose population std exceeds this threshold (0 disables).")
    pn.add_argument("--min-runs", type=int, default=5)

    pc = sub.add_parser("collapse-check", help="Detect constant or near-constant prediction collapse.")
    pc.add_argument("--input-file", default="")
    pc.add_argument("--score-col", default="y_score")
    pc.add_argument("--scores", type=float, nargs="+", default=[])
    pc.add_argument("--min-std", type=float, default=1e-6)
    pc.add_argument("--min-unique", type=int, default=2)
    pc.add_argument("--round-digits", type=int, default=6)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "permutation":
        return cmd_permutation(args)
    if args.command == "null-check":
        return cmd_null_check(args)
    return cmd_collapse_check(args)


if __name__ == "__main__":
    sys.exit(main())
