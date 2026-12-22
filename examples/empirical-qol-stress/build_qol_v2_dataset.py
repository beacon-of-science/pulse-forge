#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dataset builder for QoL_Stress v1.1 (Zenodo 24345701, CC-BY-4.0) deduplicated v2 features.

Rebuilding from the raw 250 Hz ECG waveforms requires `numpy`, `pandas`, and `scipy`.
To reproduce all reported modeling and audit numbers from the committed derived tables
without third-party packages, run `python -B -X utf8 reproduce.py` instead.

Usage:
    python -B -X utf8 build_qol_v2_dataset.py --raw-dir /path/to/QoL_Stress/data --out-dir .
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import pathlib
import random
from typing import Any

import numpy as np
import pandas as pd
from scipy.signal import butter, filtfilt, find_peaks
from scipy.stats import kurtosis, skew

FS_ECG = 250.0


def eda_content_hash(g: pd.DataFrame) -> str:
    payload = g[["time_sec", "valid_data", "activation", "scl_avg"]].to_csv(index=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def extract_ecg_features(row: pd.Series, b_bp: np.ndarray, a_bp: np.ndarray) -> dict[str, Any]:
    wf = np.fromstring(str(row["waveform_samples"]), sep=" ", dtype=float)
    wf_c = wf - np.mean(wf)
    wf_f = filtfilt(b_bp, a_bp, wf_c)
    best_hr_err = 1e9
    best_peaks = np.array([], dtype=int)
    best_sig = wf_f
    dev_hr = float(row["heart_rate"])
    for sign in (1.0, -1.0):
        sig = sign * wf_f
        prom = max(float(np.std(sig)) * 1.15, 1e-6)
        pk, _ = find_peaks(sig, distance=int(0.32 * FS_ECG), prominence=prom)
        if len(pk) >= 3:
            rr_tmp = np.diff(pk) / FS_ECG
            rr_ok = rr_tmp[(rr_tmp >= 0.32) & (rr_tmp <= 1.8)]
            if len(rr_ok) >= 2:
                est_hr = 60.0 / float(np.median(rr_ok))
                err = abs(est_hr - dev_hr)
                if err < best_hr_err:
                    best_hr_err = err
                    best_peaks = pk
                    best_sig = sig

    peaks = best_peaks
    rr_all = np.diff(peaks) / FS_ECG if len(peaks) >= 3 else np.array([], dtype=float)
    valid_rr_mask = (rr_all >= 0.32) & (rr_all <= 1.8)
    adj_rr_diffs = [
        rr_all[i + 1] - rr_all[i]
        for i in range(len(rr_all) - 1)
        if valid_rr_mask[i] and valid_rr_mask[i + 1]
    ]
    rr = rr_all[valid_rr_mask]
    hr_from_rr = 60.0 / float(np.mean(rr)) if len(rr) >= 2 else float("nan")
    rr_mean = float(np.mean(rr)) if len(rr) >= 2 else float("nan")
    rr_sdnn = float(np.std(rr, ddof=0)) if len(rr) >= 2 else float("nan")
    rr_cv = rr_sdnn / (rr_mean + 1e-9) if len(rr) >= 2 else float("nan")
    rr_rmssd = float(np.sqrt(np.mean(np.asarray(adj_rr_diffs) ** 2))) if len(adj_rr_diffs) >= 1 else float("nan")
    rr_pnn50 = float(np.mean(np.abs(np.asarray(adj_rr_diffs)) > 0.05)) if len(adj_rr_diffs) >= 1 else float("nan")
    hr_err_bpm = abs(hr_from_rr - dev_hr) if not math.isnan(hr_from_rr) else float("nan")
    q75, q25 = np.percentile(wf_c, [75, 25])
    r_amps = best_sig[peaks] if len(peaks) > 0 else np.array([0.0], dtype=float)

    return {
        "ecg_hr_reported": dev_hr,
        "ecg_n_samples": int(len(wf)),
        "ecg_n_peaks": int(len(peaks)),
        "hr_from_rr": round(hr_from_rr, 6) if not math.isnan(hr_from_rr) else "",
        "ecg_hr_err_bpm": round(hr_err_bpm, 4) if not math.isnan(hr_err_bpm) else "",
        "rr_mean": round(rr_mean, 6) if not math.isnan(rr_mean) else "",
        "rr_sdnn": round(rr_sdnn, 6) if not math.isnan(rr_sdnn) else "",
        "rr_rmssd": round(rr_rmssd, 6) if not math.isnan(rr_rmssd) else "",
        "rr_pnn50": round(rr_pnn50, 6) if not math.isnan(rr_pnn50) else "",
        "rr_cv": round(rr_cv, 6) if not math.isnan(rr_cv) else "",
        "wf_std": round(float(np.std(wf_c)), 6),
        "wf_iqr": round(float(q75 - q25), 6),
        "wf_skew": round(float(skew(wf_c)), 6),
        "wf_kurt": round(float(kurtosis(wf_c)), 6),
        "r_amp_cv": round(float(np.std(r_amps) / (np.mean(np.abs(r_amps)) + 1e-9)), 6),
        "wire_id": str(row["wire_id"]),
    }


def _linear_slope(t: np.ndarray, y: np.ndarray) -> float:
    if len(y) < 2:
        return 0.0
    tc = t - t.mean()
    denom = float(np.dot(tc, tc))
    return float(np.dot(tc, y - y.mean()) / denom) if denom > 1e-12 else 0.0


def extract_eda_features(g_raw: pd.DataFrame) -> dict[str, Any]:
    raw_t = g_raw["time_sec"].to_numpy(dtype=float)
    has_backward_jump = int((np.diff(raw_t) < 0).any()) if len(raw_t) >= 2 else 0

    valid_mask = g_raw["valid_data"].astype(bool).to_numpy()
    gv = g_raw.loc[valid_mask].reset_index(drop=True)
    t_v = gv["time_sec"].to_numpy(dtype=float)
    scl_v = gv["scl_avg"].to_numpy(dtype=float)
    act_v = gv["activation"].to_numpy(dtype=float)

    grp_t: list[float] = []
    grp_scl: list[float] = []
    grp_act: list[float] = []
    i = 0
    while i < len(gv):
        j = i + 1
        while j < len(gv) and t_v[j] == t_v[i]:
            j += 1
        grp_t.append(float(t_v[i]))
        grp_scl.append(float(np.mean(scl_v[i:j])))
        grp_act.append(float(np.mean(act_v[i:j])))
        i = j

    gt_arr = np.asarray(grp_t, dtype=float)
    gs_arr = np.asarray(grp_scl, dtype=float)
    ga_arr = np.asarray(grp_act, dtype=float)

    rates = []
    for k in range(len(gt_arr) - 1):
        dt_bin = gt_arr[k + 1] - gt_arr[k]
        if 4.0 <= dt_bin <= 7.0:
            rates.append((gs_arr[k + 1] - gs_arr[k]) / dt_bin)
    rates_arr = np.asarray(rates, dtype=float)

    t_idx = np.arange(len(gs_arr), dtype=float) * 5.0
    slope_val = _linear_slope(t_idx, gs_arr)
    intercept = float(np.mean(gs_arr) - slope_val * np.mean(t_idx))
    resid = gs_arr - (intercept + slope_val * t_idx)
    rq75, rq25 = np.percentile(resid, [75, 25])
    q90, q75, q50, q25, q10 = np.percentile(scl_v, [90, 75, 50, 25, 10])
    mid = max(len(gs_arr) // 2, 1)
    first_half_std = float(np.std(gs_arr[:mid], ddof=0))
    second_half_std = float(np.std(gs_arr[mid:], ddof=0)) if len(gs_arr) > mid else 0.0

    dt_clean = np.diff(gt_arr)
    dt_clean = dt_clean[(dt_clean > 0) & (dt_clean <= 60)]
    dur_clean = float(np.sum(dt_clean))

    return {
        "eda_hash12": eda_content_hash(g_raw)[:12],
        "eda_has_backward_jump": has_backward_jump,
        "eda_n_rows": int(len(g_raw)),
        "eda_n_valid": int(len(gv)),
        "eda_n_time_bins": int(len(gs_arr)),
        "eda_n_diff_pairs": int(len(rates_arr)),
        "eda_duration_clean_sec": round(dur_clean, 2),
        "eda_valid_frac": round(float(np.mean(valid_mask)), 6),
        "eda_scl_mean": round(float(np.mean(scl_v)), 6),
        "eda_scl_median": round(float(q50), 6),
        "eda_scl_std": round(float(np.std(scl_v, ddof=0)), 6),
        "eda_scl_iqr": round(float(q75 - q25), 6),
        "eda_scl_range_90_10": round(float(q90 - q10), 6),
        "eda_scl_cv": round(float(np.std(scl_v, ddof=0) / (abs(float(np.mean(scl_v))) + 1e-6)), 6),
        "eda_scl_detrend_std": round(float(np.std(resid, ddof=0)), 6),
        "eda_scl_detrend_iqr": round(float(rq75 - rq25), 6),
        "eda_scl_slope": round(slope_val, 6),
        "eda_rate_abs_mean": round(float(np.mean(np.abs(rates_arr))), 6) if len(rates_arr) else 0.0,
        "eda_rate_pos_mean": round(float(np.mean(np.maximum(rates_arr, 0.0))), 6) if len(rates_arr) else 0.0,
        "eda_rate_std": round(float(np.std(rates_arr, ddof=0)), 6) if len(rates_arr) else 0.0,
        "eda_rate_pos_burst_frac": round(float(np.mean(rates_arr > 0.01)), 6) if len(rates_arr) else 0.0,
        "eda_activation_mean": round(float(np.mean(ga_arr)), 6),
        "eda_activation_nonzero_frac": round(float(np.mean(ga_arr > 0)), 6),
        "eda_first_half_std": round(first_half_std, 6),
        "eda_second_half_std": round(second_half_std, 6),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rebuild deduplicated QoL_Stress v2 feature CSVs from raw Zenodo files.")
    parser.add_argument("--raw-dir", required=True, help="Path to QoL_Stress/data directory containing ecg.csv/eda.csv/participants.csv/stai.csv.")
    parser.add_argument("--out-dir", default=".", help="Output directory for derived CSVs and summary JSON.")
    args = parser.parse_args(argv)

    data_dir = pathlib.Path(args.raw_dir).resolve()
    out_dir = pathlib.Path(args.out_dir).resolve()
    if not data_dir.is_dir():
        raise SystemExit(f"Raw QoL_Stress data directory not found: {data_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)

    ecg_df = pd.read_csv(data_dir / "ecg.csv")
    eda_df = pd.read_csv(data_dir / "eda.csv")
    part_df = pd.read_csv(data_dir / "participants.csv")
    stai_df = pd.read_csv(data_dir / "stai.csv")

    part_map = part_df.set_index("username").to_dict("index")
    stai_map = stai_df.set_index(["username", "phase"]).to_dict("index")
    eda_groups = {k: g for k, g in eda_df.groupby(["username", "phase"], sort=False)}
    all_users = sorted(ecg_df["username"].unique())
    user_to_sid = {u: f"P{idx + 1:02d}" for idx, u in enumerate(all_users)}

    b_bp, a_bp = butter(3, [5.0 / (FS_ECG / 2), 18.0 / (FS_ECG / 2)], btype="band")

    by_sid: dict[str, dict[str, dict[str, Any]]] = collections.defaultdict(dict)
    for _, row in ecg_df.iterrows():
        u = str(row["username"])
        phase = str(row["phase"]).strip().lower()
        sid = user_to_sid[u]
        if (u, phase) not in eda_groups:
            continue
        g_eda = eda_groups[(u, phase)]
        if int(g_eda["valid_data"].astype(bool).sum()) < 10:
            continue
        ecg_f = extract_ecg_features(row, b_bp, a_bp)
        eda_f = extract_eda_features(g_eda)
        pm = part_map.get(u, {})
        sm = stai_map.get((u, phase), {})
        stai_score = int(sm["score"]) if (sm and int(sm.get("incomplete_form", 1)) == 0) else ""
        by_sid[sid][phase] = {
            "record_id": f"{sid}_{phase.upper()}",
            "subject_id": sid,
            "phase": phase,
            "label": 1 if phase == "stress" else 0,
            "sex": str(pm.get("sex", "")),
            "age": pm.get("age", ""),
            "stai_score_complete": stai_score,
            **ecg_f,
            **eda_f,
        }

    paired_sids = sorted(s for s, m in by_sid.items() if "relax" in m and "stress" in m)

    parent = {s: s for s in paired_sids}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    hash_to_sids: dict[str, list[str]] = collections.defaultdict(list)
    for s in paired_sids:
        for ph in ("relax", "stress"):
            hash_to_sids[by_sid[s][ph]["eda_hash12"]].append(s)
    dup_clusters_info = []
    for h, sids in sorted(hash_to_sids.items()):
        uniq = sorted(set(sids))
        if len(uniq) > 1:
            dup_clusters_info.append({"eda_hash12": h, "subjects": uniq})
            for other in uniq[1:]:
                union(uniq[0], other)

    comp_map: dict[str, list[str]] = collections.defaultdict(list)
    for s in paired_sids:
        comp_map[find(s)].append(s)
    canonical_sids = sorted(min(v) for v in comp_map.values())
    dropped_dup_sids = sorted(set(paired_sids) - set(canonical_sids))

    dedup_rows: list[dict[str, Any]] = []
    for s in canonical_sids:
        for ph in ("relax", "stress"):
            rec = dict(by_sid[s][ph])
            rec["dup_cluster_id"] = find(s)
            dedup_rows.append(rec)

    rng = random.Random(42)
    shuf = list(canonical_sids)
    rng.shuffle(shuf)
    sid_to_fold = {s: i % 5 for i, s in enumerate(shuf)}

    feat_csv = out_dir / "qol_dedup_features.csv"
    with feat_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(dedup_rows[0].keys()))
        w.writeheader()
        w.writerows(dedup_rows)

    folds_csv = out_dir / "cv_folds.csv"
    with folds_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["record_id", "subject_id", "dup_cluster_id", "phase", "label", "fold"])
        w.writeheader()
        for r in dedup_rows:
            w.writerow(
                {
                    "record_id": r["record_id"],
                    "subject_id": r["subject_id"],
                    "dup_cluster_id": r["dup_cluster_id"],
                    "phase": r["phase"],
                    "label": r["label"],
                    "fold": sid_to_fold[r["subject_id"]],
                }
            )

    canon_hashes = [r["eda_hash12"] for r in dedup_rows]
    if len(canon_hashes) != len(set(canon_hashes)):
        raise AssertionError("Duplicate EDA hash leaked into canonical cohort!")

    summary = {
        "source": "QoL_Stress v1.1 (Zenodo 24345701, CC-BY-4.0)",
        "paired_before_dedup_subjects": len(paired_sids),
        "duplicate_groups_found": len(dup_clusters_info),
        "duplicate_record_pairs_found": sum(
            len(c["subjects"]) * (len(c["subjects"]) - 1) // 2 for c in dup_clusters_info
        ),
        "duplicate_subjects_involved": len({s for c in dup_clusters_info for s in c["subjects"]}),
        "duplicate_connected_components": sum(1 for v in comp_map.values() if len(v) > 1),
        "duplicate_clusters": dup_clusters_info,
        "dropped_duplicate_subjects_count": len(dropped_dup_sids),
        "dropped_duplicate_subjects": dropped_dup_sids,
        "canonical_unique_subjects": len(canonical_sids),
        "canonical_records": len(dedup_rows),
        "unique_eda_hashes_verified": len(set(canon_hashes)),
        "backward_jump_records": sum(1 for r in dedup_rows if r["eda_has_backward_jump"] == 1),
        "ecg_hr_err_gt10bpm_records": sum(
            1 for r in dedup_rows if r["ecg_hr_err_bpm"] != "" and float(r["ecg_hr_err_bpm"]) > 10.0
        ),
        "fold_subject_counts": dict(sorted(collections.Counter(sid_to_fold.values()).items())),
        "fold_record_counts": dict(sorted(collections.Counter(sid_to_fold[r["subject_id"]] for r in dedup_rows).items())),
        "wire_id_counts": dict(sorted(collections.Counter(r["wire_id"] for r in dedup_rows).items())),
    }
    (out_dir / "dataset_v2_build_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
