#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Zero-dependency dataset builder for SMARTED (Zenodo 6900984, CC-BY-4.0).

Rebuilds `smarted_windows.csv`, `cv_folds.csv`, and `dataset_build_summary.json`
directly from the raw Zenodo `SMARTED/Dataset/Smartwatch` directory.

Usage:
    python -B -X utf8 build_dataset.py --raw-dir /path/to/SMARTED/Dataset/Smartwatch --out-dir .
"""

from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import json
import math
import pathlib
import random
import re
from typing import Any

WIN_SEC = 60.0
TS_RE = re.compile(r"(\d{4}-\d{2}-\d{2})[ ,](\d{2}:\d{2}:\d{2})")


def parse_sensor_file(path: pathlib.Path, n_vals: int) -> list[tuple[float, list[float]]]:
    rows: list[tuple[float, list[float]]] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = TS_RE.search(line)
        if not m:
            continue
        ts_str = f"{m.group(1)} {m.group(2)}"
        ts_val = dt.datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc).timestamp()
        prefix = line[: m.start()].strip().rstrip(",").strip()
        tokens = [t.strip() for t in re.split(r"[,\s]+", prefix) if t.strip()]
        if len(tokens) < n_vals:
            continue
        try:
            vals = [float(tokens[i]) for i in range(n_vals)]
        except ValueError:
            continue
        if any(math.isnan(v) or math.isinf(v) for v in vals):
            continue
        rows.append((ts_val, vals))
    return rows


def safe_mean(vals: list[float]) -> float:
    return sum(vals) / len(vals) if vals else float("nan")


def safe_std(vals: list[float]) -> float:
    if not vals:
        return float("nan")
    mu = sum(vals) / len(vals)
    return math.sqrt(sum((v - mu) ** 2 for v in vals) / len(vals))


def slope_1d(ts: list[float], ys: list[float]) -> float:
    n = len(ys)
    if n < 2:
        return 0.0
    mt = sum(ts) / n
    my = sum(ys) / n
    denom = sum((t - mt) ** 2 for t in ts)
    if denom <= 1e-12:
        return 0.0
    return sum((t - mt) * (y - my) for t, y in zip(ts, ys)) / denom


def slice_by_time(
    records: list[tuple[float, list[float]]], t0: float, t1: float
) -> tuple[list[float], list[list[float]]]:
    ts: list[float] = []
    vs: list[list[float]] = []
    for t, v in records:
        if t0 <= t < t1:
            ts.append(t)
            vs.append(v)
    return ts, vs


def compute_rest_stats(trial_dir: pathlib.Path) -> dict[str, float]:
    gsr = parse_sensor_file(trial_dir / "gsr.txt", 1)
    hr = parse_sensor_file(trial_dir / "hr.txt", 1)
    rr = parse_sensor_file(trial_dir / "rr.txt", 1)
    st = parse_sensor_file(trial_dir / "st.txt", 1)
    acc = parse_sensor_file(trial_dir / "acc.txt", 3)
    gyro = parse_sensor_file(trial_dir / "gyro.txt", 3)

    gsr_vals = [v[0] for _, v in gsr]
    hr_vals = [v[0] for _, v in hr]
    rr_vals = [v[0] for _, v in rr if 0.3 <= v[0] <= 2.0]
    st_vals = [v[0] for _, v in st]
    acc_mag = [math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2) for _, v in acc]
    gyro_mag = [math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2) for _, v in gyro]
    return {
        "prev_rest_gsr_mean": safe_mean(gsr_vals),
        "prev_rest_gsr_std": safe_std(gsr_vals),
        "prev_rest_hr_mean": safe_mean(hr_vals),
        "prev_rest_rr_mean": safe_mean(rr_vals),
        "prev_rest_st_mean": safe_mean(st_vals),
        "prev_rest_acc_mag_mean": safe_mean(acc_mag),
        "prev_rest_gyro_mag_mean": safe_mean(gyro_mag),
    }


def extract_windows_for_trial(
    cohort: str,
    subject_id: str,
    trial_name: str,
    label: int,
    trial_dir: pathlib.Path,
    rest_stats: dict[str, float],
) -> list[dict[str, Any]]:
    gsr = parse_sensor_file(trial_dir / "gsr.txt", 1)
    hr = parse_sensor_file(trial_dir / "hr.txt", 1)
    rr = parse_sensor_file(trial_dir / "rr.txt", 1)
    st = parse_sensor_file(trial_dir / "st.txt", 1)
    acc = parse_sensor_file(trial_dir / "acc.txt", 3)
    gyro = parse_sensor_file(trial_dir / "gyro.txt", 3)

    if not gsr:
        return []

    t_start = min(r[0] for r in gsr)
    t_end = max(r[0] for r in gsr)
    n_wins = int((t_end - t_start) // WIN_SEC)
    rows: list[dict[str, Any]] = []

    for widx in range(n_wins):
        w0 = t_start + widx * WIN_SEC
        w1 = w0 + WIN_SEC

        gt, gv = slice_by_time(gsr, w0, w1)
        _, hv = slice_by_time(hr, w0, w1)
        _, rv = slice_by_time(rr, w0, w1)
        stt, stv = slice_by_time(st, w0, w1)
        _, av = slice_by_time(acc, w0, w1)
        _, gyv = slice_by_time(gyro, w0, w1)

        if len(gv) < 5 or len(hv) < 5 or len(av) < 10 or len(gyv) < 10:
            continue

        gsr_1d = [v[0] for v in gv]
        hr_1d = [v[0] for v in hv]
        rr_filt = [v[0] for v in rv if 0.3 <= v[0] <= 2.0]
        st_1d = [v[0] for v in stv]
        acc_mag = [math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2) for v in av]
        gyro_mag = [math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2) for v in gyv]

        if len(rr_filt) < 3 or len(st_1d) < 1:
            continue

        rr_diffs = [rr_filt[i + 1] - rr_filt[i] for i in range(len(rr_filt) - 1)]
        rmssd = math.sqrt(sum(d * d for d in rr_diffs) / len(rr_diffs)) if rr_diffs else 0.0
        gsr_diff_mean = (
            sum(abs(gsr_1d[i + 1] - gsr_1d[i]) for i in range(len(gsr_1d) - 1)) / (len(gsr_1d) - 1)
            if len(gsr_1d) > 1
            else 0.0
        )
        st_slope = slope_1d(stt, st_1d) if len(st_1d) >= 2 else 0.0

        rows.append(
            {
                "window_id": f"{subject_id}_{'POS' if label == 1 else 'NEG'}_w{widx:02d}",
                "subject_id": subject_id,
                "cohort": cohort,
                "trial": trial_name,
                "trial_order": 2 if label == 1 else 4,
                "window_idx": widx,
                "trial_rel_sec": round(w0 - t_start, 1),
                "label": label,
                "gsr_mean": round(safe_mean(gsr_1d), 6),
                "gsr_std": round(safe_std(gsr_1d), 6),
                "gsr_slope": round(slope_1d(gt, gsr_1d), 6),
                "gsr_diff_mean": round(gsr_diff_mean, 6),
                "hr_mean": round(safe_mean(hr_1d), 6),
                "hr_std": round(safe_std(hr_1d), 6),
                "rr_mean": round(safe_mean(rr_filt), 6),
                "rr_sdnn": round(safe_std(rr_filt), 6),
                "rr_rmssd": round(rmssd, 6),
                "st_mean": round(safe_mean(st_1d), 6),
                "st_std": round(safe_std(st_1d), 6),
                "st_slope": round(st_slope, 6),
                "acc_mag_mean": round(safe_mean(acc_mag), 6),
                "acc_mag_std": round(safe_std(acc_mag), 6),
                "gyro_mag_mean": round(safe_mean(gyro_mag), 6),
                "gyro_mag_std": round(safe_std(gyro_mag), 6),
                "prev_rest_gsr_mean": round(rest_stats["prev_rest_gsr_mean"], 6),
                "prev_rest_gsr_std": round(rest_stats["prev_rest_gsr_std"], 6),
                "prev_rest_hr_mean": round(rest_stats["prev_rest_hr_mean"], 6),
                "prev_rest_rr_mean": round(rest_stats["prev_rest_rr_mean"], 6),
                "prev_rest_st_mean": round(rest_stats["prev_rest_st_mean"], 6),
                "prev_rest_acc_mag_mean": round(rest_stats["prev_rest_acc_mag_mean"], 6),
                "prev_rest_gyro_mag_mean": round(rest_stats["prev_rest_gyro_mag_mean"], 6),
                "rest_available": 1,
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rebuild SMARTED derived window features from raw Zenodo files.")
    parser.add_argument("--raw-dir", required=True, help="Path to SMARTED/Dataset/Smartwatch directory.")
    parser.add_argument("--out-dir", default=".", help="Output directory for derived CSVs and summary JSON.")
    args = parser.parse_args(argv)

    raw_sw = pathlib.Path(args.raw_dir).resolve()
    out_dir = pathlib.Path(args.out_dir).resolve()
    if not raw_sw.is_dir():
        raise SystemExit(f"Raw SMARTED Smartwatch directory not found: {raw_sw}")
    out_dir.mkdir(parents=True, exist_ok=True)

    all_rows: list[dict[str, Any]] = []
    included_subjects: list[tuple[str, str]] = []
    excluded: list[dict[str, str]] = []
    required_files = ("gsr.txt", "hr.txt", "rr.txt", "st.txt", "acc.txt", "gyro.txt")
    required_trials = ("Rest_1", "Video_Positivi", "Rest_2", "Video_Negativi")

    for cohort_dir in sorted(p for p in raw_sw.iterdir() if p.is_dir()):
        cohort = cohort_dir.name
        for sub_dir in sorted(p for p in cohort_dir.iterdir() if p.is_dir()):
            sub_id = f"{cohort}_{sub_dir.name}"
            missing_reason = ""
            for tname in required_trials:
                td = sub_dir / tname
                if not td.is_dir():
                    missing_reason = f"missing trial dir {tname}"
                    break
                for fn in required_files:
                    fp = td / fn
                    if not fp.is_file() or fp.stat().st_size == 0:
                        missing_reason = f"missing/empty {tname}/{fn}"
                        break
                if missing_reason:
                    break
            if missing_reason:
                excluded.append({"subject_id": sub_id, "cohort": cohort, "reason": missing_reason})
                continue

            rest1_stats = compute_rest_stats(sub_dir / "Rest_1")
            rest2_stats = compute_rest_stats(sub_dir / "Rest_2")
            pos_rows = extract_windows_for_trial(cohort, sub_id, "Video_Positivi", 1, sub_dir / "Video_Positivi", rest1_stats)
            neg_rows = extract_windows_for_trial(cohort, sub_id, "Video_Negativi", 0, sub_dir / "Video_Negativi", rest2_stats)

            if not pos_rows or not neg_rows:
                excluded.append(
                    {
                        "subject_id": sub_id,
                        "cohort": cohort,
                        "reason": f"insufficient valid {int(WIN_SEC)}s windows (pos={len(pos_rows)}, neg={len(neg_rows)})",
                    }
                )
                continue

            if any(math.isnan(v) for v in (*rest1_stats.values(), *rest2_stats.values())):
                excluded.append({"subject_id": sub_id, "cohort": cohort, "reason": "NaN in preceding rest stats"})
                continue

            included_subjects.append((cohort, sub_id))
            all_rows.extend(pos_rows)
            all_rows.extend(neg_rows)

    if not all_rows:
        raise SystemExit("No eligible SMARTED rows extracted; verify --raw-dir structure.")

    rng = random.Random(42)
    by_cohort: dict[str, list[str]] = collections.defaultdict(list)
    for cohort, sid in included_subjects:
        by_cohort[cohort].append(sid)

    sub_to_fold: dict[str, int] = {}
    fold_cursor = 0
    for cohort in sorted(by_cohort.keys()):
        sids = list(by_cohort[cohort])
        rng.shuffle(sids)
        for sid in sids:
            sub_to_fold[sid] = fold_cursor % 5
            fold_cursor += 1

    win_csv = out_dir / "smarted_windows.csv"
    with win_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
        w.writeheader()
        w.writerows(all_rows)

    folds_csv = out_dir / "cv_folds.csv"
    with folds_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["window_id", "subject_id", "cohort", "trial", "label", "fold"])
        w.writeheader()
        for r in all_rows:
            w.writerow(
                {
                    "window_id": r["window_id"],
                    "subject_id": r["subject_id"],
                    "cohort": r["cohort"],
                    "trial": r["trial"],
                    "label": r["label"],
                    "fold": sub_to_fold[r["subject_id"]],
                }
            )

    summary = {
        "source": "SMARTED (Zenodo 6900984, DOI 10.5281/zenodo.6900984, CC-BY-4.0)",
        "window_sec": WIN_SEC,
        "included_subject_count": len(included_subjects),
        "included_by_cohort": dict(sorted(collections.Counter(c for c, _ in included_subjects).items())),
        "excluded_subjects": excluded,
        "total_windows": len(all_rows),
        "pos_windows": sum(1 for r in all_rows if r["label"] == 1),
        "neg_windows": sum(1 for r in all_rows if r["label"] == 0),
        "fold_subject_counts": dict(sorted(collections.Counter(sub_to_fold.values()).items())),
        "fold_window_counts": dict(sorted(collections.Counter(sub_to_fold[r["subject_id"]] for r in all_rows).items())),
        "subjects_per_fold": {str(k): sorted(s for s, f in sub_to_fold.items() if f == k) for k in range(5)},
    }
    (out_dir / "dataset_build_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
