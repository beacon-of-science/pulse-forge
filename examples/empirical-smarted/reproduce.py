#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Zero-dependency reproduction script for the SMARTED (Zenodo 6900984) walkthrough.

Runs purely with Python 3.10+ stdlib:
  - Verifies derived tables (`smarted_windows.csv`, `cv_folds.csv`, `oof_preds_primary.csv`)
  - Refits 5-fold GroupKFold L2 logistic regression (Newton-IRLS matching sklearn C=1.0, balanced)
  - Compares primary clean model, `st_delta`, `Rest_1` common-anchor control, resting motion control
  - Runs within-subject trial-block label-swap refit permutation test
  - Invokes `seal_split.py`, `eval_controls.py`, and `audit_verdict.py` from this repository
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import math
import pathlib
import random
import subprocess
import sys
import tempfile
from typing import Any

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "pulse-forge" / "scripts"


def sigmoid(z: float) -> float:
    if z >= 0.0:
        e = math.exp(-min(z, 60.0))
        return 1.0 / (1.0 + e)
    e = math.exp(max(z, -60.0))
    return e / (1.0 + e)


def compute_auroc(y_true: list[int], scores: list[float]) -> float:
    paired = sorted(zip(scores, y_true), key=lambda x: x[0])
    n_pos = sum(y_true)
    n_neg = len(y_true) - n_pos
    rank_sum_pos = 0.0
    i = 0
    while i < len(paired):
        j = i + 1
        while j < len(paired) and paired[j][0] == paired[i][0]:
            j += 1
        avg_rank = 0.5 * (i + 1 + j)
        pos_in_tie = sum(y for _, y in paired[i:j])
        rank_sum_pos += pos_in_tie * avg_rank
        i = j
    return (rank_sum_pos - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def compute_macro_f1(y_true: list[int], scores: list[float], threshold: float = 0.5) -> float:
    preds = [1 if s >= threshold else 0 for s in scores]
    f1s = []
    for cls in (0, 1):
        tp = sum(1 for yt, yp in zip(y_true, preds) if yt == cls and yp == cls)
        fp = sum(1 for yt, yp in zip(y_true, preds) if yt != cls and yp == cls)
        fn = sum(1 for yt, yp in zip(y_true, preds) if yt == cls and yp != cls)
        denom = 2 * tp + fp + fn
        f1s.append((2.0 * tp / denom) if denom > 0 else 0.0)
    return 0.5 * (f1s[0] + f1s[1])


def solve_linear_system(mat: list[list[float]], rhs: list[float]) -> list[float]:
    n = len(rhs)
    aug = [row[:] + [rhs[i]] for i, row in enumerate(mat)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-15:
            raise ValueError("Singular Hessian encountered during IRLS solve.")
        aug[col], aug[piv] = aug[piv], aug[col]
        pivot_val = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= pivot_val
        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            if factor != 0.0:
                for j in range(col, n + 1):
                    aug[r][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]


def fit_standardizer(X: list[list[float]]) -> tuple[list[float], list[float]]:
    n = len(X)
    d = len(X[0])
    means = [sum(row[j] for row in X) / n for j in range(d)]
    stds = []
    for j in range(d):
        var = sum((row[j] - means[j]) ** 2 for row in X) / n
        sd = math.sqrt(var)
        stds.append(sd if sd > 1e-12 else 1.0)
    return means, stds


def apply_standardizer(X: list[list[float]], means: list[float], stds: list[float]) -> list[list[float]]:
    return [[(row[j] - means[j]) / stds[j] for j in range(len(means))] for row in X]


def fit_l2_logreg(
    X: list[list[float]],
    y: list[int],
    *,
    c_val: float = 1.0,
    balanced: bool = True,
) -> list[float]:
    """Minimize sum_i w_i [log(1+exp(z_i)) - y_i z_i] + (0.5 / C) * ||beta_{1:}||^2."""
    n = len(X)
    d = len(X[0]) + 1
    lam = 1.0 / c_val
    if balanced:
        n_pos = sum(y)
        n_neg = n - n_pos
        w_pos = n / (2.0 * max(n_pos, 1))
        w_neg = n / (2.0 * max(n_neg, 1))
        weights = [w_pos if yi == 1 else w_neg for yi in y]
    else:
        weights = [1.0] * n

    Xa = [[1.0] + row for row in X]
    beta = [0.0] * d

    def loss(b: list[float]) -> float:
        tot = 0.0
        for row, yi, wi in zip(Xa, y, weights):
            z = sum(rj * bj for rj, bj in zip(row, b))
            if z >= 0.0:
                ll = z + math.log1p(math.exp(-min(z, 60.0))) - yi * z
            else:
                ll = math.log1p(math.exp(max(z, -60.0))) - yi * z
            tot += wi * ll
        return tot + 0.5 * lam * sum(b[j] * b[j] for j in range(1, d))

    cur_loss = loss(beta)
    for _ in range(40):
        grad = [0.0] * d
        hess = [[0.0] * d for _ in range(d)]
        for row, yi, wi in zip(Xa, y, weights):
            z = sum(rj * bj for rj, bj in zip(row, beta))
            p = sigmoid(z)
            diff = wi * (p - yi)
            wpq = wi * max(p * (1.0 - p), 1e-12)
            for j in range(d):
                grad[j] += row[j] * diff
                rj_wpq = row[j] * wpq
                for k in range(j, d):
                    hess[j][k] += rj_wpq * row[k]
        for j in range(d):
            if j >= 1:
                grad[j] += lam * beta[j]
                hess[j][j] += lam
            else:
                hess[j][j] += 1e-12
            for k in range(j):
                hess[j][k] = hess[k][j]

        if max(abs(g) for g in grad) < 1e-10:
            break
        step = solve_linear_system(hess, [-g for g in grad])
        alpha = 1.0
        accepted = False
        while alpha >= 1e-6:
            cand = [beta[j] + alpha * step[j] for j in range(d)]
            cand_loss = loss(cand)
            if cand_loss <= cur_loss + 1e-12:
                beta = cand
                cur_loss = cand_loss
                accepted = True
                break
            alpha *= 0.5
        if not accepted or max(abs(alpha * s) for s in step) < 1e-11:
            break
    return beta


def oof_logreg(
    X: list[list[float]],
    y: list[int],
    folds: list[int],
    *,
    c_val: float = 1.0,
    balanced: bool = True,
) -> list[float]:
    scores = [0.0] * len(y)
    for fk in sorted(set(folds)):
        tr_idx = [i for i, f in enumerate(folds) if f != fk]
        te_idx = [i for i, f in enumerate(folds) if f == fk]
        X_tr = [X[i] for i in tr_idx]
        y_tr = [y[i] for i in tr_idx]
        means, stds = fit_standardizer(X_tr)
        beta = fit_l2_logreg(apply_standardizer(X_tr, means, stds), y_tr, c_val=c_val, balanced=balanced)
        X_te_s = apply_standardizer([X[i] for i in te_idx], means, stds)
        for idx, row in zip(te_idx, X_te_s):
            scores[idx] = sigmoid(beta[0] + sum(rj * bj for rj, bj in zip(row, beta[1:])))
    return scores


def _index_csv_unique(path: pathlib.Path, key_col: str) -> dict[str, dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f"Empty CSV table: {path.name}")
    out: dict[str, dict[str, str]] = {}
    for idx, r in enumerate(rows, start=1):
        k = str(r.get(key_col, "")).strip()
        if not k:
            raise ValueError(f"Empty '{key_col}' in {path.name} row {idx}")
        if k in out:
            raise ValueError(f"Duplicate '{key_col}={k}' in {path.name}")
        out[k] = r
    return out


def verify_three_tables() -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    win_map = _index_csv_unique(HERE / "smarted_windows.csv", "window_id")
    fold_map = _index_csv_unique(HERE / "cv_folds.csv", "window_id")
    pred_map = _index_csv_unique(HERE / "oof_preds_primary.csv", "window_id")
    if set(win_map) != set(fold_map) or set(win_map) != set(pred_map):
        raise ValueError("CROSS_TABLE_ID_MISMATCH across smarted_windows.csv, cv_folds.csv, oof_preds_primary.csv")
    for wid in sorted(win_map):
        wr, fr, pr = win_map[wid], fold_map[wid], pred_map[wid]
        if not (wr["subject_id"] == fr["subject_id"] == pr["subject_id"]):
            raise ValueError(f"CROSS_TABLE_SUBJECT_MISMATCH at {wid}")
        if not (wr["cohort"] == fr["cohort"] == pr["cohort"]):
            raise ValueError(f"CROSS_TABLE_COHORT_MISMATCH at {wid}")
        if wr["trial"] != fr["trial"]:
            raise ValueError(f"CROSS_TABLE_TRIAL_MISMATCH at {wid}")
        if not (int(wr["label"]) == int(fr["label"]) == int(pr["y_true"])):
            raise ValueError(f"CROSS_TABLE_LABEL_MISMATCH at {wid}")
        if int(fr["fold"]) != int(pr["fold"]):
            raise ValueError(f"CROSS_TABLE_FOLD_MISMATCH at {wid}")
        score = float(pr["y_score"])
        if not math.isfinite(score) or score < 0.0 or score > 1.0:
            raise ValueError(f"INVALID_OOF_PROBABILITY at {wid}: {score}")
    return win_map, fold_map, pred_map


def compute_adjacent_rr_rmssd(raw_dir: pathlib.Path, rows: list[dict[str, Any]]) -> tuple[list[float], int, int]:
    """Recompute window RMSSD using strictly contiguous valid RR samples (no cross-gap diffs)."""
    import datetime as dt
    import re

    ts_re = re.compile(r"(\d{4}-\d{2}-\d{2})[ ,](\d{2}:\d{2}:\d{2})")

    def _parse(fp: pathlib.Path) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for raw in fp.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = raw.strip()
            m = ts_re.search(line)
            if not m:
                continue
            ts = dt.datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=dt.timezone.utc
            ).timestamp()
            prefix = line[: m.start()].strip().rstrip(",").strip()
            toks = [t for t in re.split(r"[,\s]+", prefix) if t]
            if not toks:
                continue
            try:
                val = float(toks[0])
            except ValueError:
                continue
            if math.isfinite(val):
                out.append((ts, val))
        return out

    cache: dict[pathlib.Path, dict[int, list[float]]] = {}
    affected = 0
    cross_gaps = 0
    corrected: list[float] = []
    for r in rows:
        cohort, sub = r["subject_id"].split("_", 1)
        trial_dir = (raw_dir / cohort / sub / r["trial"]).resolve()
        if not trial_dir.is_relative_to(raw_dir.resolve()):
            raise ValueError(f"Trial path escapes raw_dir: {trial_dir}")
        if trial_dir not in cache:
            gsr_pts = _parse(trial_dir / "gsr.txt")
            t0 = min(t for t, _ in gsr_pts)
            blocks: dict[int, list[float]] = collections.defaultdict(list)
            for t, v in _parse(trial_dir / "rr.txt"):
                blocks[int((t - t0) // 60.0)].append(v)
            cache[trial_dir] = blocks
        rr_seq = cache[trial_dir][int(r["window_idx"])]
        valid_idx = [j for j, v in enumerate(rr_seq) if 0.3 <= v <= 2.0]
        all_pairs = list(zip(valid_idx, valid_idx[1:]))
        adj_pairs = [(a, b) for a, b in all_pairs if b == a + 1]
        if not adj_pairs:
            raise ValueError(f"No adjacent valid RR pair in {r['window_id']}")
        rmssd_adj = math.sqrt(sum((rr_seq[a] - rr_seq[b]) ** 2 for a, b in adj_pairs) / len(adj_pairs))
        if len(adj_pairs) != len(all_pairs):
            affected += 1
            cross_gaps += len(all_pairs) - len(adj_pairs)
        corrected.append(round(rmssd_adj, 6))
    return corrected, affected, cross_gaps


def load_data() -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
    win_map, fold_map, pred_map = verify_three_tables()
    rows: list[dict[str, Any]] = []
    for wid in sorted(win_map):
        r = win_map[wid]
        row: dict[str, Any] = {
            "window_id": wid,
            "subject_id": r["subject_id"],
            "cohort": r["cohort"],
            "trial": r["trial"],
            "window_idx": int(r["window_idx"]),
            "label": int(r["label"]),
            "fold": int(fold_map[wid]["fold"]),
        }
        for col in (
            "gsr_mean", "prev_rest_gsr_mean", "hr_mean", "prev_rest_hr_mean", "hr_std",
            "rr_mean", "prev_rest_rr_mean", "rr_sdnn", "rr_rmssd",
            "st_mean", "prev_rest_st_mean",
            "prev_rest_acc_mag_mean", "prev_rest_gyro_mag_mean",
        ):
            row[col] = float(r[col])
        rows.append(row)
    return rows, pred_map


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reproduce SMARTED key results using Python stdlib only.")
    parser.add_argument("--n-refits", type=int, default=200, help="Number of trial-block label-swap refits (default 200; use 1999 for full run).")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--raw-dir", default="", help="Optional path to SMARTED/Dataset/Smartwatch for contiguous valid RR sensitivity check.")
    args = parser.parse_args(argv)
    if args.n_refits < 1:
        print("Error: --n-refits must be >= 1.", file=sys.stderr)
        return 2

    rows, pred_map = load_data()
    if len(rows) != 501:
        raise AssertionError(f"Expected 501 windows, got {len(rows)}")
    y = [r["label"] for r in rows]
    folds = [r["fold"] for r in rows]

    # Map each subject to its Rest_1 skin temperature mean (label == 1 trial baseline)
    rest1_st = {r["subject_id"]: r["prev_rest_st_mean"] for r in rows if r["label"] == 1}

    X_primary = [
        [
            math.log(r["gsr_mean"] / r["prev_rest_gsr_mean"]),
            r["hr_mean"] - r["prev_rest_hr_mean"],
            r["hr_std"],
            r["rr_mean"] - r["prev_rest_rr_mean"],
            r["rr_sdnn"],
            r["rr_rmssd"],
        ]
        for r in rows
    ]
    X_st_delta = [[r["st_mean"] - r["prev_rest_st_mean"]] for r in rows]
    X_st_common_rest1 = [[r["st_mean"] - rest1_st[r["subject_id"]]] for r in rows]

    scores_primary = oof_logreg(X_primary, y, folds, c_val=1.0, balanced=True)
    scores_st_delta = oof_logreg(X_st_delta, y, folds, c_val=1.0, balanced=True)
    scores_st_common = oof_logreg(X_st_common_rest1, y, folds, c_val=1.0, balanced=True)

    # Rest-only motion control (48 rest segments: Rest_1=1 vs Rest_2=0)
    seen_rest: set[tuple[str, int]] = set()
    rest_rows: list[dict[str, Any]] = []
    for r in rows:
        key = (r["subject_id"], r["label"])
        if key not in seen_rest:
            seen_rest.add(key)
            rest_rows.append(r)
    X_rest_motion = [[r["prev_rest_acc_mag_mean"], r["prev_rest_gyro_mag_mean"]] for r in rest_rows]
    y_rest = [r["label"] for r in rest_rows]
    f_rest = [r["fold"] for r in rest_rows]
    scores_rest_motion = oof_logreg(X_rest_motion, y_rest, f_rest, c_val=1.0, balanced=True)

    # Compare reproduced primary OOF probabilities against verified archived CSV
    max_oof_diff = max(abs(s - float(pred_map[r["window_id"]]["y_score"])) for r, s in zip(rows, scores_primary))
    if max_oof_diff > 1e-4:
        raise AssertionError(f"Reproduced primary OOF deviates from archive: max_abs_diff={max_oof_diff}")

    obs_auc = compute_auroc(y, scores_primary)
    obs_f1 = compute_macro_f1(y, scores_primary)

    # Within-subject trial-block label-swap full refit permutation test
    sub_pos = collections.defaultdict(list)
    sub_neg = collections.defaultdict(list)
    for i, r in enumerate(rows):
        if r["label"] == 1:
            sub_pos[r["subject_id"]].append(i)
        else:
            sub_neg[r["subject_id"]].append(i)
    subjects = sorted(sub_pos.keys())
    rng = random.Random(args.seed)
    obs_dev = abs(obs_auc - 0.5)
    extreme = 0
    for _ in range(args.n_refits):
        yp = list(y)
        for s in subjects:
            if rng.random() < 0.5:
                for i in sub_pos[s]:
                    yp[i] = 0
                for i in sub_neg[s]:
                    yp[i] = 1
        pa = compute_auroc(yp, oof_logreg(X_primary, yp, folds, c_val=1.0, balanced=True))
        if abs(pa - 0.5) >= obs_dev - 1e-12:
            extreme += 1
    p_refit = (1 + extreme) / (args.n_refits + 1)

    # Run built-in PulseForge checks (split seal, eval_controls, verdicts)
    with tempfile.TemporaryDirectory(prefix="pf_smarted_") as td:
        tmp_manifest = pathlib.Path(td) / "cv_manifest.json"
        r_seal = subprocess.run(
            [
                sys.executable, "-B", "-X", "utf8", str(SCRIPTS_DIR / "seal_split.py"),
                "seal", str(HERE / "cv_folds.csv"),
                "--out", str(tmp_manifest),
                "--fold-col", "fold",
                "--id-col", "window_id",
                "--group-col", "subject_id",
                "--label-col", "label",
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        if r_seal.returncode != 0:
            raise RuntimeError(f"seal_split failed: {r_seal.stderr}")

    r_perm = subprocess.run(
        [
            sys.executable, "-B", "-X", "utf8", str(SCRIPTS_DIR / "eval_controls.py"),
            "permutation", str(HERE / "oof_preds_primary.csv"),
            "--reference-file", str(HERE / "cv_folds.csv"),
            "--id-col", "window_id",
            "--ref-label-col", "label",
            "--ref-fold-col", "fold",
            "--pred-fold-col", "fold",
            "--group-col", "subject_id",
            "--block-col", "y_true",
            "--perm-mode", "group",
            "--prob-bounds",
            "--n-perms", "200",
            "--seed", str(args.seed),
        ],
        capture_output=True, text=True, encoding="utf-8",
    )
    if r_perm.returncode != 0:
        raise RuntimeError(f"eval_controls failed: {r_perm.stderr}")
    perm_json = json.loads(r_perm.stdout)
    if perm_json.get("status") != "NOT_SIGNIFICANT":
        raise AssertionError(f"Expected SMARTED fixed-pred status NOT_SIGNIFICANT, got {perm_json.get('status')}")

    adj_rr_summary: dict[str, Any] | None = None
    if args.raw_dir:
        raw_p = pathlib.Path(args.raw_dir).resolve()
        if not raw_p.is_dir():
            raise ValueError(f"SMARTED --raw-dir not found: {raw_p}")
        adj_rmssd, affected_w, cross_gaps = compute_adjacent_rr_rmssd(raw_p, rows)
        X_adj = [row[:5] + [rm] for row, rm in zip(X_primary, adj_rmssd)]
        s_adj = oof_logreg(X_adj, y, folds, c_val=1.0, balanced=True)
        adj_rr_summary = {
            "affected_windows": affected_w,
            "cross_gap_pairs": cross_gaps,
            "oof_auroc": round(compute_auroc(y, s_adj), 6),
            "macro_f1": round(compute_macro_f1(y, s_adj), 6),
        }

    for vname in ("audit_verdict_r1.json", "audit_verdict_r2.json"):
        rv = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(SCRIPTS_DIR / "audit_verdict.py"), "validate", str(HERE / vname)],
            capture_output=True, text=True, encoding="utf-8",
        )
        if rv.returncode != 0:
            raise RuntimeError(f"Verdict validation failed for {vname}: {rv.stderr}")

    summary: dict[str, Any] = {
        "example": "empirical-smarted",
        "source": "SMARTED (Zenodo 6900984, CC-BY-4.0)",
        "n_windows": len(rows),
        "n_subjects": len(subjects),
        "primary_gsr_log_plus_hrv_delta": {
            "oof_auroc": round(obs_auc, 6),
            "macro_f1": round(obs_f1, 6),
            "max_abs_diff_vs_archived_oof": round(max_oof_diff, 12),
            "refit_swap_n": args.n_refits,
            "refit_swap_p_two_sided": round(p_refit, 6),
        },
        "controls": {
            "st_delta_oof_auroc": round(compute_auroc(y, scores_st_delta), 6),
            "st_delta_common_rest1_oof_auroc": round(compute_auroc(y, scores_st_common), 6),
            "rest_motion_only_oof_auroc": round(compute_auroc(y_rest, scores_rest_motion), 6),
            "fixed_pred_block_perm_status": perm_json["status"],
            "fixed_pred_block_perm_p": perm_json["p_two_sided"],
        },
        "verdicts_valid": True,
        "split_seal_valid": True,
        "three_table_aligned": True,
    }
    if adj_rr_summary is not None:
        summary["adjacent_rr_sensitivity"] = adj_rr_summary
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
