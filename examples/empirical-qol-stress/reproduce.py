#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Zero-dependency reproduction script for the QoL_Stress v1.1 (Zenodo 24345701) walkthrough.

Runs purely with Python 3.10+ stdlib:
  - Verifies 104 unique EDA hashes across 52 canonical subjects and 5-fold GroupKFold integrity
  - Refits 5-fold L2 logistic regression (Newton-IRLS matching sklearn C=0.5)
  - Reproduces mean-level null, 5-feature confounder model, primary single-record model,
    45-subject sensitivity, multimodal ECG+EDA, QC+EDA joint model, and offline paired centering
  - Runs subject-level label-swap full refit permutation test
  - Invokes `seal_split.py`, `eval_controls.py`, and `audit_verdict.py`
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
WATCHES = {"0199283d6f42": 0.0, "817821915242": 1.0}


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


def pearson_r(xs: list[float], ys: list[float]) -> float:
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    num = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    dx = math.sqrt(sum((a - mx) ** 2 for a in xs))
    dy = math.sqrt(sum((b - my) ** 2 for b in ys))
    return num / (dx * dy) if dx > 0 and dy > 0 else 0.0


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


def fit_l2_logreg(X: list[list[float]], y: list[int], *, c_val: float = 0.5) -> list[float]:
    """Minimize sum_i [log(1+exp(z_i)) - y_i z_i] + (0.5 / C) * ||beta_{1:}||^2."""
    d = len(X[0]) + 1
    lam = 1.0 / c_val
    Xa = [[1.0] + row for row in X]
    beta = [0.0] * d

    def loss(b: list[float]) -> float:
        tot = 0.0
        for row, yi in zip(Xa, y):
            z = sum(rj * bj for rj, bj in zip(row, b))
            if z >= 0.0:
                ll = z + math.log1p(math.exp(-min(z, 60.0))) - yi * z
            else:
                ll = math.log1p(math.exp(max(z, -60.0))) - yi * z
            tot += ll
        return tot + 0.5 * lam * sum(b[j] * b[j] for j in range(1, d))

    cur_loss = loss(beta)
    for _ in range(40):
        grad = [0.0] * d
        hess = [[0.0] * d for _ in range(d)]
        for row, yi in zip(Xa, y):
            z = sum(rj * bj for rj, bj in zip(row, beta))
            p = sigmoid(z)
            diff = p - yi
            pq = max(p * (1.0 - p), 1e-12)
            for j in range(d):
                grad[j] += row[j] * diff
                rj_pq = row[j] * pq
                for k in range(j, d):
                    hess[j][k] += rj_pq * row[k]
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


def oof_logreg(X: list[list[float]], y: list[int], folds: list[int], *, c_val: float = 0.5) -> list[float]:
    scores = [0.0] * len(y)
    for fk in sorted(set(folds)):
        tr_idx = [i for i, f in enumerate(folds) if f != fk]
        te_idx = [i for i, f in enumerate(folds) if f == fk]
        X_tr = [X[i] for i in tr_idx]
        y_tr = [y[i] for i in tr_idx]
        means, stds = fit_standardizer(X_tr)
        beta = fit_l2_logreg(apply_standardizer(X_tr, means, stds), y_tr, c_val=c_val)
        X_te_s = apply_standardizer([X[i] for i in te_idx], means, stds)
        for idx, row in zip(te_idx, X_te_s):
            scores[idx] = sigmoid(beta[0] + sum(rj * bj for rj, bj in zip(row, beta[1:])))
    return scores


def pair_win_rate(rows: list[dict[str, Any]], scores: list[float]) -> tuple[int, int, float]:
    by_sid: dict[str, dict[int, float]] = collections.defaultdict(dict)
    for r, s in zip(rows, scores):
        by_sid[r["subject_id"]][r["label"]] = s
    wins = 0
    total = 0
    for mp in by_sid.values():
        if 0 in mp and 1 in mp:
            total += 1
            if mp[1] > mp[0]:
                wins += 1
    return wins, total, (wins / total if total else 0.0)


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
    feat_map = _index_csv_unique(HERE / "qol_dedup_features.csv", "record_id")
    fold_map = _index_csv_unique(HERE / "cv_folds.csv", "record_id")
    pred_map = _index_csv_unique(HERE / "oof_preds_primary.csv", "record_id")
    if set(feat_map) != set(fold_map) or set(feat_map) != set(pred_map):
        raise ValueError("CROSS_TABLE_ID_MISMATCH across qol_dedup_features.csv, cv_folds.csv, oof_preds_primary.csv")
    for rid in sorted(feat_map):
        fr_f, fr_c, pr = feat_map[rid], fold_map[rid], pred_map[rid]
        if not (fr_f["subject_id"] == fr_c["subject_id"] == pr["subject_id"]):
            raise ValueError(f"CROSS_TABLE_SUBJECT_MISMATCH at {rid}")
        if fr_f["phase"] != fr_c["phase"]:
            raise ValueError(f"CROSS_TABLE_PHASE_MISMATCH at {rid}")
        if fr_f["dup_cluster_id"] != fr_c["dup_cluster_id"]:
            raise ValueError(f"CROSS_TABLE_DUP_CLUSTER_MISMATCH at {rid}")
        if not (int(fr_f["label"]) == int(fr_c["label"]) == int(pr["y_true"])):
            raise ValueError(f"CROSS_TABLE_LABEL_MISMATCH at {rid}")
        if int(fr_c["fold"]) != int(pr["fold"]):
            raise ValueError(f"CROSS_TABLE_FOLD_MISMATCH at {rid}")
        score = float(pr["y_score"])
        if not math.isfinite(score) or score < 0.0 or score > 1.0:
            raise ValueError(f"INVALID_OOF_PROBABILITY at {rid}: {score}")
    return feat_map, fold_map, pred_map


def load_data() -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
    feat_map, fold_map, pred_map = verify_three_tables()
    rows: list[dict[str, Any]] = []
    for rid in sorted(feat_map):
        r = feat_map[rid]
        rows.append(
            {
                "record_id": rid,
                "subject_id": r["subject_id"],
                "dup_cluster_id": r["dup_cluster_id"],
                "phase": r["phase"],
                "label": int(r["label"]),
                "fold": int(fold_map[rid]["fold"]),
                "eda_hash12": r["eda_hash12"],
                "wire_id": r["wire_id"],
                "age": float(r["age"]),
                "eda_duration_clean_sec": float(r["eda_duration_clean_sec"]),
                "eda_valid_frac": float(r["eda_valid_frac"]),
                "ecg_n_samples": float(r["ecg_n_samples"]),
                "eda_scl_mean": float(r["eda_scl_mean"]),
                "eda_scl_std": float(r["eda_scl_std"]),
                "eda_scl_iqr": float(r["eda_scl_iqr"]),
                "eda_scl_range_90_10": float(r["eda_scl_range_90_10"]),
                "eda_rate_abs_mean": float(r["eda_rate_abs_mean"]),
                "ecg_hr_reported": float(r["ecg_hr_reported"]),
                "rr_sdnn": float(r["rr_sdnn"]),
                "rr_rmssd": float(r["rr_rmssd"]),
            }
        )
    rows.sort(key=lambda r: r["record_id"])
    return rows, pred_map


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reproduce QoL_Stress v2 deduplicated results using Python stdlib only.")
    parser.add_argument("--n-refits", type=int, default=200, help="Number of subject-level label-swap refits (default 200; use 2000 for full run).")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--replay-selection", action="store_true", help="Also run nested 5-fold inner candidate selection replay across the 4 feature sets.")
    args = parser.parse_args(argv)
    if args.n_refits < 1:
        print("Error: --n-refits must be >= 1.", file=sys.stderr)
        return 2

    rows, pred_map = load_data()
    if len(rows) != 104:
        raise AssertionError(f"Expected 104 deduplicated records, got {len(rows)}")
    if len({r["eda_hash12"] for r in rows}) != 104:
        raise AssertionError("Duplicate EDA hash detected!")
    y = [r["label"] for r in rows]
    folds = [r["fold"] for r in rows]

    X_mean = [[r["eda_scl_mean"]] for r in rows]
    X_primary = [
        [math.log1p(r["eda_scl_std"]), math.log1p(r["eda_scl_iqr"]), math.log1p(r["eda_scl_range_90_10"])]
        for r in rows
    ]
    X_conf = [
        [
            r["eda_duration_clean_sec"],
            r["eda_valid_frac"],
            r["ecg_n_samples"],
            r["age"],
            WATCHES[r["wire_id"]],
        ]
        for r in rows
    ]
    X_multi = [
        [
            math.log1p(r["eda_scl_std"]),
            math.log1p(r["eda_scl_iqr"]),
            math.log1p(r["eda_scl_range_90_10"]),
            math.log1p(r["eda_rate_abs_mean"]),
            r["ecg_hr_reported"],
            r["rr_sdnn"],
            r["rr_rmssd"],
        ]
        for r in rows
    ]
    X_primary_plus_ecg = [
        [
            math.log1p(r["eda_scl_std"]),
            math.log1p(r["eda_scl_iqr"]),
            math.log1p(r["eda_scl_range_90_10"]),
            r["ecg_hr_reported"],
            r["rr_sdnn"],
            r["rr_rmssd"],
        ]
        for r in rows
    ]
    X_primary_plus_rate = [
        [
            math.log1p(r["eda_scl_std"]),
            math.log1p(r["eda_scl_iqr"]),
            math.log1p(r["eda_scl_range_90_10"]),
            math.log1p(r["eda_rate_abs_mean"]),
        ]
        for r in rows
    ]
    X_qc2 = [[r["eda_valid_frac"], r["eda_duration_clean_sec"]] for r in rows]
    X_qc2_eda = [
        [
            r["eda_valid_frac"],
            r["eda_duration_clean_sec"],
            math.log1p(r["eda_scl_std"]),
            math.log1p(r["eda_scl_iqr"]),
            math.log1p(r["eda_scl_range_90_10"]),
        ]
        for r in rows
    ]

    # Offline within-subject centered features (requires both unlabeled records per subject)
    by_sid_idx: dict[str, list[int]] = collections.defaultdict(list)
    for i, r in enumerate(rows):
        by_sid_idx[r["subject_id"]].append(i)
    X_offline = [[0.0, 0.0, 0.0] for _ in rows]
    for idxs in by_sid_idx.values():
        i0, i1 = idxs
        for j in range(3):
            mu = 0.5 * (X_primary[i0][j] + X_primary[i1][j])
            X_offline[i0][j] = X_primary[i0][j] - mu
            X_offline[i1][j] = X_primary[i1][j] - mu

    scores_mean = oof_logreg(X_mean, y, folds, c_val=0.5)
    scores_primary = oof_logreg(X_primary, y, folds, c_val=0.5)
    scores_conf = oof_logreg(X_conf, y, folds, c_val=0.5)
    scores_multi = oof_logreg(X_multi, y, folds, c_val=0.5)
    scores_primary_plus_ecg = oof_logreg(X_primary_plus_ecg, y, folds, c_val=0.5)
    scores_primary_plus_rate = oof_logreg(X_primary_plus_rate, y, folds, c_val=0.5)
    scores_qc2 = oof_logreg(X_qc2, y, folds, c_val=0.5)
    scores_qc2_eda = oof_logreg(X_qc2_eda, y, folds, c_val=0.5)
    scores_offline = oof_logreg(X_offline, y, folds, c_val=0.5)

    # Compare reproduced primary OOF probabilities against verified archived CSV
    max_oof_diff = max(abs(s - float(pred_map[r["record_id"]]["y_score"])) for r, s in zip(rows, scores_primary))
    if max_oof_diff > 1e-4:
        raise AssertionError(f"Reproduced primary OOF deviates from archive: max_abs_diff={max_oof_diff}")

    # Strict 45-subject sensitivity: drop the 7 canonical representatives tied to upstream duplicate EDA clusters
    # (P05<->P06, P07<->P38/P60, P12<->P18, P19<->P41, P23<->P48, P29<->P43, P33<->P54).
    dup_reps = {"P05", "P07", "P12", "P19", "P23", "P29", "P33"}
    rows_45 = [r for r in rows if r["subject_id"] not in dup_reps]
    X_45 = [
        [math.log1p(r["eda_scl_std"]), math.log1p(r["eda_scl_iqr"]), math.log1p(r["eda_scl_range_90_10"])]
        for r in rows_45
    ]
    y_45 = [r["label"] for r in rows_45]
    f_45 = [r["fold"] for r in rows_45]
    scores_45 = oof_logreg(X_45, y_45, f_45, c_val=0.5)
    auc_45 = compute_auroc(y_45, scores_45)

    wins, total_pairs, pair_win = pair_win_rate(rows, scores_primary)
    obs_auc = compute_auroc(y, scores_primary)
    obs_f1 = compute_macro_f1(y, scores_primary)

    # Subject-level paired label-swap full refit permutation test
    subjects = sorted(by_sid_idx.keys())
    rng = random.Random(args.seed)
    obs_dev = abs(obs_auc - 0.5)
    extreme = 0
    for _ in range(args.n_refits):
        yp = list(y)
        for s in subjects:
            if rng.random() < 0.5:
                i0, i1 = by_sid_idx[s]
                yp[i0], yp[i1] = yp[i1], yp[i0]
        pa = compute_auroc(yp, oof_logreg(X_primary, yp, folds, c_val=0.5))
        if abs(pa - 0.5) >= obs_dev - 1e-12:
            extreme += 1
    p_refit = (1 + extreme) / (args.n_refits + 1)

    with tempfile.TemporaryDirectory(prefix="pf_qol_") as td:
        tmp_manifest = pathlib.Path(td) / "cv_manifest.json"
        r_seal = subprocess.run(
            [
                sys.executable, "-B", "-X", "utf8", str(SCRIPTS_DIR / "seal_split.py"),
                "seal", str(HERE / "cv_folds.csv"),
                "--out", str(tmp_manifest),
                "--fold-col", "fold",
                "--id-col", "record_id",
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
            "--id-col", "record_id",
            "--ref-label-col", "label",
            "--ref-fold-col", "fold",
            "--pred-fold-col", "fold",
            "--group-col", "subject_id",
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
    if perm_json.get("status") != "PASS":
        raise AssertionError(f"Expected QoL_Stress fixed-pred status PASS, got {perm_json.get('status')}")

    rv = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(SCRIPTS_DIR / "audit_verdict.py"), "validate", str(HERE / "audit_verdict_r1.json")],
        capture_output=True, text=True, encoding="utf-8",
    )
    if rv.returncode != 0:
        raise RuntimeError(f"Verdict validation failed: {rv.stderr}")

    summary: dict[str, Any] = {
        "example": "empirical-qol-stress",
        "source": "QoL_Stress v1.1 (Zenodo 24345701, CC-BY-4.0)",
        "n_records": len(rows),
        "n_unique_eda_hashes": 104,
        "n_subjects": len(subjects),
        "primary_eda_disp3_log1p": {
            "oof_auroc": round(obs_auc, 6),
            "macro_f1": round(obs_f1, 6),
            "pair_win": f"{wins}/{total_pairs} ({pair_win:.4f})",
            "max_abs_diff_vs_archived_oof": round(max_oof_diff, 12),
            "refit_swap_n": args.n_refits,
            "refit_swap_p_two_sided": round(p_refit, 6),
        },
        "ablation_and_controls": {
            "eda_scl_mean_oof_auroc": round(compute_auroc(y, scores_mean), 6),
            "strict_45_subject_oof_auroc": round(auc_45, 6),
            "confounder_5_oof_auroc": round(compute_auroc(y, scores_conf), 6),
            "corr_primary_vs_confounder_oof": round(pearson_r(scores_primary, scores_conf), 6),
            "multimodal_ecg_eda_oof_auroc": round(compute_auroc(y, scores_multi), 6),
            "multimodal_ecg_eda_macro_f1": round(compute_macro_f1(y, scores_multi), 6),
            "primary_plus_ecg_only_oof_auroc": round(compute_auroc(y, scores_primary_plus_ecg), 6),
            "primary_plus_eda_rate_only_oof_auroc": round(compute_auroc(y, scores_primary_plus_rate), 6),
            "qc2_oof_auroc": round(compute_auroc(y, scores_qc2), 6),
            "qc2_plus_eda_disp3_oof_auroc": round(compute_auroc(y, scores_qc2_eda), 6),
            "offline_paired_centered_oof_auroc": round(compute_auroc(y, scores_offline), 6),
            "fixed_pred_perm_status": perm_json["status"],
            "fixed_pred_perm_p": perm_json["p_two_sided"],
        },
        "verdict_valid": True,
        "split_seal_valid": True,
        "three_table_aligned": True,
    }
    if args.replay_selection:
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import eval_controls as _ec  # noqa: E402

        candidates = {
            "primary": X_primary,
            "primary_plus_rate": X_primary_plus_rate,
            "primary_plus_ecg": X_primary_plus_ecg,
            "multimodal_ecg_eda": X_multi,
        }
        sel_res = _ec.replay_nested_selection(
            candidates,
            y,
            [r["subject_id"] for r in rows],
            folds,
            lambda cx, cy, cf: oof_logreg(cx, cy, cf, c_val=0.5),
        )
        summary["selection_replay"] = sel_res
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
