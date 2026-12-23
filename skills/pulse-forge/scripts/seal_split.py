#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cross-disciplinary data-split leakage verifier and SHA-256 sealer for PulseForge.

Zero third-party dependencies (Python 3.10+ stdlib only).
Supports CSV, TSV, and JSON (list of record dicts).

Subcommands:
  - `seal`: validates split disjointness (sample IDs, group keys such as
    subject_id / patient_id / scaffold_id / homology_cluster / device_id, and
    optional chronological ordering), supports both single-split tables and
    multi-fold CV tables (`--fold-col` / `--ordered-folds`), records
    distribution metadata & SHA-256, and optionally marks the split file
    read-only (`--set-readonly`).
  - `verify`: verifies SHA-256 integrity AND re-runs all leakage assertions
    against the manifest JSON. Exit code 0 on PASS, 1 on FAIL.
"""

from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import hashlib
import json
import math
import os
import pathlib
import re
import stat
import sys
from typing import Any

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

_SCRIPTS_DIR = str(pathlib.Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import _anchor  # noqa: E402

SCHEMA_VERSION = "pulse-forge.split-seal.v1"
VALID_GENERALIZATION_TARGETS = (
    "",
    "within_subject_windows",
    "new_subject",
    "new_group",
    "new_device",
    "future_time",
    "iid_sample",
)
POTENTIAL_GROUP_COLS = {
    "subject_id",
    "subject",
    "patient_id",
    "patient",
    "participant_id",
    "user_id",
    "speaker_id",
    "scaffold_id",
    "cluster_id",
    "homology_cluster",
    "device_id",
    "site_id",
    "recording_id",
    "session_id",
}


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def set_file_readonly(path: pathlib.Path) -> None:
    if os.name == "nt":
        os.chmod(path, stat.S_IREAD)
    else:
        current_mode = os.lstat(path).st_mode
        os.chmod(path, stat.S_IMODE(current_mode) & ~0o222)


def _cell_str(raw: Any, col: str, row_idx: int, *, allow_empty: bool = False) -> tuple[str, str | None]:
    """Validate a structural cell value before stringifying (reject None, bool, NaN/Inf)."""
    if raw is None:
        return "", f"Row {row_idx} has null value in column '{col}'."
    if isinstance(raw, bool):
        return "", f"Row {row_idx} has boolean value in column '{col}'."
    if isinstance(raw, float) and not math.isfinite(raw):
        return "", f"Row {row_idx} has non-finite value '{raw}' in column '{col}'."
    if isinstance(raw, (dict, list)):
        return "", f"Row {row_idx} has non-scalar value in column '{col}'."
    s = str(raw).strip()
    if not s and not allow_empty:
        return "", f"Row {row_idx} has empty value in column '{col}'."
    return s, None


def load_records(path: pathlib.Path) -> tuple[list[dict[str, Any]], list[str]]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise ValueError("JSON split file must be a list of record objects.")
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
        reader = csv.reader(f, delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise ValueError(f"Split file has no header row: {path}") from exc
        if not header or any(not str(h).strip() for h in header):
            raise ValueError(f"EMPTY_HEADER: split file contains an empty column name: {path}")
        seen_hdr: set[str] = set()
        for h in header:
            hs = str(h)
            if hs in seen_hdr:
                raise ValueError(f"DUPLICATE_HEADER: duplicate column name '{hs}' in {path}")
            seen_hdr.add(hs)
        rows: list[dict[str, Any]] = []
        expected_len = len(header)
        for line_no, vals in enumerate(reader, start=2):
            if not vals:
                continue
            if len(vals) != expected_len:
                raise ValueError(
                    f"RAGGED_ROW: row {line_no} in {path.name} has {len(vals)} column(s), expected {expected_len}."
                )
            rows.append(dict(zip(header, vals)))
        return rows, list(header)


def parse_time_value(raw: Any) -> tuple[str, float]:
    """Parse numeric timestamp or ISO-8601 date/datetime string into a sortable float."""
    if raw is None or isinstance(raw, bool):
        raise ValueError("Encountered empty/null/boolean time value.")
    if isinstance(raw, float) and not math.isfinite(raw):
        raise ValueError("Encountered non-finite time value.")
    s = str(raw).strip()
    if not s:
        raise ValueError("Encountered empty time value.")
    try:
        fv = float(s)
        if not math.isfinite(fv):
            raise ValueError("Encountered non-finite time value.")
        return "numeric", fv
    except ValueError as exc:
        if "non-finite" in str(exc):
            raise
    iso = s[:-1] + "+00:00" if s.endswith("Z") else s
    parsed = dt.datetime.fromisoformat(iso)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return "iso8601", parsed.timestamp()


def validate_time_intervals(
    rows_by_bucket: dict[str, list[dict[str, Any]]],
    ordered_keys: list[str],
    *,
    time_col: str,
    time_end_col: str = "",
    time_source_col: str = "",
    embargo: float = 0.0,
    enforce_order: bool = True,
    errors: list[str],
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Validate point timestamps or half-open intervals [start, end) with optional source grouping and embargo."""
    check_meta: dict[str, Any] = {
        "order_comparisons": 0,
        "interval_comparisons": 0,
        "embargo_checked": False,
    }
    if not math.isfinite(embargo) or embargo < 0.0:
        errors.append(f"INVALID_EMBARGO: --embargo must be finite and >= 0, got {embargo}.")
        return {}, check_meta

    use_interval = bool(time_end_col)
    use_advanced = use_interval or bool(time_source_col) or embargo > 0.0

    # Parse all timestamps/intervals per bucket and per source
    time_vals: dict[str, list[float]] = collections.defaultdict(list)
    time_raw_bounds: dict[str, dict[str, Any]] = {}
    time_kinds: set[str] = set()
    parsed_by_source: dict[str, dict[str, list[tuple[float, float, str, str, int]]]] = collections.defaultdict(
        lambda: collections.defaultdict(list)
    )
    all_windows_by_source: dict[str, list[tuple[float, float, str, str, str, int]]] = collections.defaultdict(list)

    for key in ordered_keys:
        for idx, row in enumerate(rows_by_bucket.get(key, []), start=1):
            raw_s = row.get(time_col, "")
            try:
                kind_s, t_start = parse_time_value(raw_s)
                if not math.isfinite(t_start):
                    raise ValueError("Time start must be finite.")
                time_kinds.add(kind_s)
            except ValueError as exc:
                errors.append(f"Invalid time value '{raw_s}' in bucket '{key}' row {idx}: {exc}")
                continue

            raw_s_str = str(raw_s).strip()
            t_end = t_start
            raw_e_str = raw_s_str
            if use_interval:
                raw_e = row.get(time_end_col, "")
                try:
                    kind_e, t_end = parse_time_value(raw_e)
                    if not math.isfinite(t_end):
                        raise ValueError("Time end must be finite.")
                    time_kinds.add(kind_e)
                except ValueError as exc:
                    errors.append(f"Invalid time end value '{raw_e}' in bucket '{key}' row {idx}: {exc}")
                    continue
                raw_e_str = str(raw_e).strip()
                if not (t_start < t_end):
                    errors.append(
                        f"INVALID_TIME_WINDOW in bucket '{key}' row {idx}: start={raw_s_str} must be < end={raw_e_str}."
                    )
                    continue

            src = "__global__"
            if time_source_col:
                src, src_err = _cell_str(row.get(time_source_col), time_source_col, idx)
                if src_err:
                    errors.append(f"Invalid time source column '{time_source_col}' in bucket '{key}': {src_err}")
                    continue

            time_vals[key].append(t_start)
            if use_interval:
                time_vals[key].append(t_end)
            cur = time_raw_bounds.get(key)
            if cur is None:
                time_raw_bounds[key] = {
                    "min_raw": raw_s_str,
                    "max_raw": raw_e_str,
                    "_min": t_start,
                    "_max": t_end,
                }
            else:
                if t_start < cur["_min"]:
                    cur["_min"] = t_start
                    cur["min_raw"] = raw_s_str
                if t_end > cur["_max"]:
                    cur["_max"] = t_end
                    cur["max_raw"] = raw_e_str

            parsed_by_source[src][key].append((t_start, t_end, raw_s_str, raw_e_str, idx))
            all_windows_by_source[src].append((t_start, t_end, key, raw_s_str, raw_e_str, idx))

    if len(time_kinds) > 1:
        errors.append(f"Mixed time formats in '{time_col}'" + (f"/'{time_end_col}'" if use_interval else "") + f": {sorted(time_kinds)}")

    time_ranges: dict[str, dict[str, Any]] = {}
    for key in ordered_keys:
        vals = time_vals.get(key, [])
        if vals:
            b = time_raw_bounds[key]
            time_ranges[key] = {
                "min": b["min_raw"],
                "max": b["max_raw"],
                "min_num": min(vals),
                "max_num": max(vals),
            }

    if enforce_order:
        if not use_advanced:
            # Original strict point-time ordering behavior
            for i in range(len(ordered_keys) - 1):
                earlier, later = ordered_keys[i], ordered_keys[i + 1]
                if earlier in time_ranges and later in time_ranges:
                    check_meta["order_comparisons"] += 1
                    max_e = time_ranges[earlier]["max_num"]
                    min_l = time_ranges[later]["min_num"]
                    if not (max_e < min_l):
                        errors.append(
                            f"TIME_LEAKAGE on '{time_col}': max({earlier})={time_ranges[earlier]['max']} "
                            f"is not strictly earlier than min({later})={time_ranges[later]['min']}"
                        )
        else:
            for src in sorted(parsed_by_source.keys()):
                src_buckets = parsed_by_source[src]
                present = [k for k in ordered_keys if k in src_buckets]
                src_tag = f" (source={src})" if time_source_col else ""
                for earlier, later in zip(present, present[1:]):
                    check_meta["order_comparisons"] += 1
                    max_e_item = max(src_buckets[earlier], key=lambda it: it[1])
                    min_l_item = min(src_buckets[later], key=lambda it: it[0])
                    max_e, max_e_raw = max_e_item[1], max_e_item[3]
                    min_l, min_l_raw = min_l_item[0], min_l_item[2]
                    if use_interval or embargo > 0.0:
                        if use_interval:
                            check_meta["interval_comparisons"] += 1
                        if embargo > 0.0:
                            check_meta["embargo_checked"] = True
                        if min_l - max_e < embargo - 1e-12:
                            errors.append(
                                f"TIME_LEAKAGE on [{time_col}, {time_end_col or time_col}){src_tag}: "
                                f"max({earlier}.end)={max_e_raw}, min({later}.start)={min_l_raw}, "
                                f"gap={min_l - max_e:g} < embargo={embargo:g}"
                            )
                    else:
                        if not (max_e < min_l):
                            errors.append(
                                f"TIME_LEAKAGE on '{time_col}'{src_tag}: max({earlier})={max_e_raw} "
                                f"is not strictly earlier than min({later})={min_l_raw}"
                            )
    elif use_interval or embargo > 0.0:
        # Unordered multi-fold CV: check cross-fold window overlaps and/or point-time embargo gaps per source.
        for src in sorted(all_windows_by_source.keys()):
            wins = sorted(all_windows_by_source[src], key=lambda it: (it[0], it[1]))
            src_tag = f" (source={src})" if time_source_col else ""
            active: list[tuple[float, float, str, str, str, int]] = []
            reported = 0
            for item in wins:
                t_s, t_e, key, raw_s_str, raw_e_str, _idx = item
                if use_interval:
                    active = [a for a in active if a[1] + embargo > t_s + 1e-12]
                else:
                    active = [a for a in active if a[0] + embargo > t_s + 1e-12]
                for a in active:
                    if a[2] != key:
                        check_meta["interval_comparisons"] += 1
                        if embargo > 0.0:
                            check_meta["embargo_checked"] = True
                        if use_interval:
                            gap_val = max(a[0], t_s) - min(a[1], t_e)
                            if gap_val < embargo - 1e-12:
                                errors.append(
                                    f"TIME_LEAKAGE: cross-fold window overlap{src_tag} between "
                                    f"fold '{a[2]}' [{a[3]}, {a[4]}) and fold '{key}' [{raw_s_str}, {raw_e_str}) "
                                    f"(gap={gap_val:g} < embargo={embargo:g})"
                                )
                                reported += 1
                        else:
                            gap_val = t_s - a[0]
                            if gap_val < embargo - 1e-12:
                                errors.append(
                                    f"TIME_LEAKAGE: cross-fold point embargo violation{src_tag} between "
                                    f"fold '{a[2]}' (t={a[3]}) and fold '{key}' (t={raw_s_str}) "
                                    f"(gap={gap_val:g} < embargo={embargo:g})"
                                )
                                reported += 1
                        if reported >= 10:
                            break
                if reported >= 10:
                    break
                active.append(item)
            if check_meta["interval_comparisons"] == 0 and len({w[2] for w in wins}) >= 2:
                check_meta["interval_comparisons"] += 1
                if embargo > 0.0:
                    check_meta["embargo_checked"] = True

    return time_ranges, check_meta


def validate_splits(
    rows: list[dict[str, Any]],
    columns: list[str],
    split_col: str,
    id_col: str = "",
    group_col: str = "",
    time_col: str = "",
    time_end_col: str = "",
    time_source_col: str = "",
    embargo: float = 0.0,
    label_col: str = "",
    train_name: str = "train",
    val_name: str = "val",
    test_name: str = "test",
) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    if not rows:
        errors.append("Split file contains zero rows.")
        return errors, {}

    if (time_end_col or time_source_col or embargo > 0.0) and not time_col:
        errors.append("--time-end-col, --time-source-col, and --embargo require --time-col.")
        return errors, {}

    required = [split_col]
    for opt in (id_col, group_col, time_col, time_end_col, time_source_col, label_col):
        if opt:
            required.append(opt)
    missing_cols = [c for c in required if c not in columns]
    if missing_cols:
        errors.append(f"Missing required column(s): {missing_cols}")
        return errors, {}

    valid_names = (train_name, val_name, test_name)
    split_counts: dict[str, int] = collections.Counter()
    id_sets: dict[str, set[str]] = collections.defaultdict(set)
    seen_ids_within: dict[str, set[str]] = collections.defaultdict(set)
    dup_ids_within: list[str] = []
    group_sets: dict[str, set[str]] = collections.defaultdict(set)
    label_dist: dict[str, dict[str, int]] = collections.defaultdict(lambda: collections.Counter())
    rows_by_split: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    unknown_splits: set[str] = set()

    for idx, row in enumerate(rows, start=1):
        sp, sp_err = _cell_str(row.get(split_col), split_col, idx)
        if sp_err:
            errors.append(sp_err)
            continue
        split_counts[sp] += 1
        rows_by_split[sp].append(row)
        if sp not in valid_names:
            unknown_splits.add(sp)

        if id_col:
            sid, sid_err = _cell_str(row.get(id_col), id_col, idx)
            if sid_err:
                errors.append(sid_err)
            else:
                if sid in seen_ids_within[sp]:
                    dup_ids_within.append(f"{sp}:{sid}")
                seen_ids_within[sp].add(sid)
                id_sets[sp].add(sid)

        if group_col:
            gid, gid_err = _cell_str(row.get(group_col), group_col, idx)
            if gid_err:
                errors.append(gid_err)
            else:
                group_sets[sp].add(gid)

        if label_col:
            lbl, lbl_err = _cell_str(row.get(label_col), label_col, idx)
            if lbl_err:
                errors.append(lbl_err)
            else:
                label_dist[sp][lbl] += 1

    if unknown_splits:
        errors.append(
            f"Unexpected split label(s) {sorted(unknown_splits)}; expected subset of {list(valid_names)}."
        )
    if split_counts.get(train_name, 0) == 0:
        errors.append(f"Split '{train_name}' is empty or missing.")
    if split_counts.get(test_name, 0) == 0:
        errors.append(f"Split '{test_name}' is empty or missing.")

    if dup_ids_within:
        errors.append(f"Duplicate sample ID(s) within same split (first 10): {dup_ids_within[:10]}")

    ordered_present = [s for s in valid_names if split_counts.get(s, 0) > 0]
    id_overlaps: dict[str, list[str]] = {}
    if id_col:
        for i in range(len(ordered_present)):
            for j in range(i + 1, len(ordered_present)):
                a, b = ordered_present[i], ordered_present[j]
                ov = sorted(id_sets[a] & id_sets[b])
                if ov:
                    id_overlaps[f"{a}&{b}"] = ov[:20]
                    errors.append(f"SAMPLE_ID_LEAKAGE between '{a}' and '{b}': {len(ov)} overlapping ID(s), e.g. {ov[:5]}")

    group_overlaps: dict[str, list[str]] = {}
    if group_col:
        for i in range(len(ordered_present)):
            for j in range(i + 1, len(ordered_present)):
                a, b = ordered_present[i], ordered_present[j]
                ov = sorted(group_sets[a] & group_sets[b])
                if ov:
                    group_overlaps[f"{a}&{b}"] = ov[:20]
                    errors.append(
                        f"GROUP_LEAKAGE on '{group_col}' between '{a}' and '{b}': "
                        f"{len(ov)} overlapping group(s), e.g. {ov[:5]}"
                    )

    time_ranges: dict[str, dict[str, Any]] = {}
    time_check_meta: dict[str, Any] = {"order_comparisons": 0, "interval_comparisons": 0, "embargo_checked": False}
    if time_col:
        time_ranges, time_check_meta = validate_time_intervals(
            rows_by_split,
            ordered_present,
            time_col=time_col,
            time_end_col=time_end_col,
            time_source_col=time_source_col,
            embargo=embargo,
            enforce_order=True,
            errors=errors,
        )

    stats: dict[str, Any] = {
        "row_count": len(rows),
        "columns": columns,
        "split_counts": dict(sorted(split_counts.items())),
        "group_counts": {k: len(group_sets[k]) for k in sorted(group_sets.keys())} if group_col else {},
        "label_distribution": {k: dict(sorted(v.items())) for k, v in sorted(label_dist.items())} if label_col else {},
        "time_ranges": time_ranges,
        "time_check_meta": time_check_meta,
        "id_overlaps": id_overlaps,
        "group_overlaps": group_overlaps,
    }
    return errors, stats


def _fold_sort_key(fold_id: str) -> tuple[int, float, str]:
    try:
        return (0, float(fold_id), fold_id)
    except ValueError:
        return (1, 0.0, fold_id)


def _validate_time_column(
    rows_by_bucket: dict[str, list[dict[str, Any]]],
    ordered_keys: list[str],
    time_col: str,
    enforce_order: bool,
    errors: list[str],
) -> dict[str, dict[str, Any]]:
    time_vals: dict[str, list[float]] = collections.defaultdict(list)
    time_raw_bounds: dict[str, dict[str, Any]] = {}
    time_kinds: set[str] = set()

    for key in ordered_keys:
        for idx, row in enumerate(rows_by_bucket.get(key, []), start=1):
            raw_t = row.get(time_col, "")
            try:
                kind, t_num = parse_time_value(raw_t)
                time_kinds.add(kind)
                time_vals[key].append(t_num)
                raw_s = str(raw_t).strip()
                cur = time_raw_bounds.get(key)
                if cur is None:
                    time_raw_bounds[key] = {"min_raw": raw_s, "max_raw": raw_s, "_min": t_num, "_max": t_num}
                else:
                    if t_num < cur["_min"]:
                        cur["_min"] = t_num
                        cur["min_raw"] = raw_s
                    if t_num > cur["_max"]:
                        cur["_max"] = t_num
                        cur["max_raw"] = raw_s
            except ValueError as exc:
                errors.append(f"Invalid time value '{raw_t}' in bucket '{key}' row {idx}: {exc}")

    if len(time_kinds) > 1:
        errors.append(f"Mixed time formats in '{time_col}': {sorted(time_kinds)}")

    time_ranges: dict[str, dict[str, Any]] = {}
    for key in ordered_keys:
        vals = time_vals.get(key, [])
        if vals:
            b = time_raw_bounds[key]
            time_ranges[key] = {
                "min": b["min_raw"],
                "max": b["max_raw"],
                "min_num": min(vals),
                "max_num": max(vals),
            }

    if enforce_order:
        for i in range(len(ordered_keys) - 1):
            earlier, later = ordered_keys[i], ordered_keys[i + 1]
            if earlier in time_ranges and later in time_ranges:
                max_e = time_ranges[earlier]["max_num"]
                min_l = time_ranges[later]["min_num"]
                if not (max_e < min_l):
                    errors.append(
                        f"TIME_LEAKAGE on '{time_col}': max({earlier})={time_ranges[earlier]['max']} "
                        f"is not strictly earlier than min({later})={time_ranges[later]['min']}"
                    )
    return time_ranges


def validate_explicit_folds(
    rows: list[dict[str, Any]],
    columns: list[str],
    fold_col: str,
    split_col: str,
    id_col: str = "",
    group_col: str = "",
    time_col: str = "",
    time_end_col: str = "",
    time_source_col: str = "",
    embargo: float = 0.0,
    label_col: str = "",
    train_name: str = "train",
    val_name: str = "val",
    test_name: str = "test",
) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    if not rows:
        errors.append("Split file contains zero rows.")
        return errors, {}

    if (time_end_col or time_source_col or embargo > 0.0) and not time_col:
        errors.append("--time-end-col, --time-source-col, and --embargo require --time-col.")
        return errors, {}

    required = [fold_col, split_col]
    for opt in (id_col, group_col, time_col, time_end_col, time_source_col, label_col):
        if opt:
            required.append(opt)
    missing_cols = [c for c in required if c not in columns]
    if missing_cols:
        errors.append(f"Missing required column(s): {missing_cols}")
        return errors, {}

    by_fold: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for idx, row in enumerate(rows, start=1):
        fv, fv_err = _cell_str(row.get(fold_col), fold_col, idx)
        if fv_err:
            errors.append(fv_err)
            continue
        by_fold[fv].append(row)

    ordered_folds = sorted(by_fold.keys(), key=_fold_sort_key)
    if len(ordered_folds) < 2:
        errors.append(f"Multi-fold CV requires at least 2 distinct folds in '{fold_col}', found {len(ordered_folds)}.")

    fold_stats: dict[str, Any] = {}
    fold_counts: dict[str, int] = {}
    agg_time_meta: dict[str, Any] = {"order_comparisons": 0, "interval_comparisons": 0, "embargo_checked": False}
    for fv in ordered_folds:
        f_rows = by_fold[fv]
        fold_counts[fv] = len(f_rows)
        f_errors, f_stats = validate_splits(
            rows=f_rows,
            columns=columns,
            split_col=split_col,
            id_col=id_col,
            group_col=group_col,
            time_col=time_col,
            time_end_col=time_end_col,
            time_source_col=time_source_col,
            embargo=embargo,
            label_col=label_col,
            train_name=train_name,
            val_name=val_name,
            test_name=test_name,
        )
        for fe in f_errors:
            errors.append(f"[fold={fv}] {fe}")
        tm = f_stats.get("time_check_meta", {}) if isinstance(f_stats, dict) else {}
        agg_time_meta["order_comparisons"] += int(tm.get("order_comparisons", 0))
        agg_time_meta["interval_comparisons"] += int(tm.get("interval_comparisons", 0))
        agg_time_meta["embargo_checked"] = bool(agg_time_meta["embargo_checked"] or tm.get("embargo_checked", False))
        fold_stats[fv] = f_stats

    stats: dict[str, Any] = {
        "cv_mode": "explicit_folds",
        "row_count": len(rows),
        "columns": columns,
        "fold_count": len(ordered_folds),
        "fold_counts": fold_counts,
        "fold_stats": fold_stats,
        "split_counts": {},
        "group_counts": {},
        "label_distribution": {},
        "time_ranges": {},
        "time_check_meta": agg_time_meta,
        "id_overlaps": {},
        "group_overlaps": {},
        "warnings": [],
    }
    return errors, stats


def validate_fold_assignment(
    rows: list[dict[str, Any]],
    columns: list[str],
    fold_col: str,
    id_col: str = "",
    group_col: str = "",
    time_col: str = "",
    time_end_col: str = "",
    time_source_col: str = "",
    embargo: float = 0.0,
    label_col: str = "",
    ordered_folds: bool = False,
) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not rows:
        errors.append("Split file contains zero rows.")
        return errors, {}

    if (time_end_col or time_source_col or embargo > 0.0) and not time_col:
        errors.append("--time-end-col, --time-source-col, and --embargo require --time-col.")
        return errors, {}

    required = [fold_col]
    for opt in (id_col, group_col, time_col, time_end_col, time_source_col, label_col):
        if opt:
            required.append(opt)
    missing_cols = [c for c in required if c not in columns]
    if missing_cols:
        errors.append(f"Missing required column(s): {missing_cols}")
        return errors, {}

    by_fold: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    fold_counts: dict[str, int] = collections.Counter()
    id_to_folds: dict[str, set[str]] = collections.defaultdict(set)
    seen_ids_global: dict[str, str] = {}
    dup_ids: list[str] = []
    group_to_folds: dict[str, set[str]] = collections.defaultdict(set)
    fold_groups: dict[str, set[str]] = collections.defaultdict(set)
    fold_label_dist: dict[str, dict[str, int]] = collections.defaultdict(lambda: collections.Counter())

    for idx, row in enumerate(rows, start=1):
        fv, fv_err = _cell_str(row.get(fold_col), fold_col, idx)
        if fv_err:
            errors.append(fv_err)
            continue
        by_fold[fv].append(row)
        fold_counts[fv] += 1

        if id_col:
            sid, sid_err = _cell_str(row.get(id_col), id_col, idx)
            if sid_err:
                errors.append(sid_err)
            else:
                if sid in seen_ids_global:
                    dup_ids.append(f"{sid}({seen_ids_global[sid]},{fv})")
                else:
                    seen_ids_global[sid] = fv
                id_to_folds[sid].add(fv)

        if group_col:
            gid, gid_err = _cell_str(row.get(group_col), group_col, idx)
            if gid_err:
                errors.append(gid_err)
            else:
                group_to_folds[gid].add(fv)
                fold_groups[fv].add(gid)

        if label_col:
            lbl, lbl_err = _cell_str(row.get(label_col), label_col, idx)
            if lbl_err:
                errors.append(lbl_err)
            else:
                fold_label_dist[fv][lbl] += 1

    fold_order = sorted(by_fold.keys(), key=_fold_sort_key)
    if len(fold_order) < 2:
        errors.append(f"Multi-fold CV requires at least 2 distinct folds in '{fold_col}', found {len(fold_order)}.")

    id_overlaps: dict[str, list[str]] = {}
    if id_col and dup_ids:
        errors.append(f"SAMPLE_ID_LEAKAGE: duplicate sample ID(s) across/within folds (first 10): {dup_ids[:10]}")
        for sid, fset in sorted(id_to_folds.items()):
            if len(fset) > 1:
                key = "&".join(sorted(fset, key=_fold_sort_key))
                id_overlaps.setdefault(key, []).append(sid)

    group_overlaps: dict[str, list[str]] = {}
    if group_col:
        leaked_groups = {gid: sorted(fset, key=_fold_sort_key) for gid, fset in group_to_folds.items() if len(fset) > 1}
        if leaked_groups:
            sample_items = [f"{g}:{fs}" for g, fs in sorted(leaked_groups.items())[:10]]
            errors.append(
                f"GROUP_LEAKAGE on '{group_col}': {len(leaked_groups)} group(s) span multiple folds, e.g. {sample_items}"
            )
            for gid, fs in sorted(leaked_groups.items()):
                key = "&".join(fs)
                group_overlaps.setdefault(key, []).append(gid)

    time_ranges: dict[str, dict[str, Any]] = {}
    time_check_meta: dict[str, Any] = {"order_comparisons": 0, "interval_comparisons": 0, "embargo_checked": False}
    if time_col:
        time_ranges, time_check_meta = validate_time_intervals(
            rows_by_bucket=by_fold,
            ordered_keys=fold_order,
            time_col=time_col,
            time_end_col=time_end_col,
            time_source_col=time_source_col,
            embargo=embargo,
            enforce_order=ordered_folds,
            errors=errors,
        )

    if label_col:
        for fv in fold_order:
            if len(fold_label_dist[fv]) < 2:
                warnings.append(
                    f"SINGLE_CLASS_FOLD: fold '{fv}' contains only {len(fold_label_dist[fv])} label class(es): "
                    f"{dict(sorted(fold_label_dist[fv].items()))}"
                )

    fold_group_counts = {fv: len(fold_groups[fv]) for fv in fold_order} if group_col else {}
    fold_label_out = {fv: dict(sorted(fold_label_dist[fv].items())) for fv in fold_order} if label_col else {}
    fold_stats = {
        fv: {
            "row_count": fold_counts[fv],
            "group_count": fold_group_counts.get(fv, 0) if group_col else None,
            "label_distribution": fold_label_out.get(fv, {}) if label_col else {},
            "time_range": time_ranges.get(fv) if time_col else None,
        }
        for fv in fold_order
    }

    stats: dict[str, Any] = {
        "cv_mode": "fold_assignment",
        "row_count": len(rows),
        "columns": columns,
        "fold_count": len(fold_order),
        "fold_counts": {fv: fold_counts[fv] for fv in fold_order},
        "fold_group_counts": fold_group_counts,
        "fold_label_distribution": fold_label_out,
        "fold_stats": fold_stats,
        "split_counts": {},
        "group_counts": fold_group_counts,
        "label_distribution": fold_label_out,
        "time_ranges": time_ranges,
        "time_check_meta": time_check_meta,
        "id_overlaps": id_overlaps,
        "group_overlaps": group_overlaps,
        "warnings": warnings,
    }
    return errors, stats


def dispatch_validate(
    rows: list[dict[str, Any]],
    columns: list[str],
    split_col: str,
    fold_col: str = "",
    ordered_folds: bool = False,
    id_col: str = "",
    group_col: str = "",
    time_col: str = "",
    time_end_col: str = "",
    time_source_col: str = "",
    embargo: float = 0.0,
    label_col: str = "",
    train_name: str = "train",
    val_name: str = "val",
    test_name: str = "test",
    generalization_target: str = "",
) -> tuple[list[str], dict[str, Any]]:
    if group_col:
        structural_cols = {c for c in (split_col, fold_col, id_col, label_col) if c}
        if group_col in structural_cols:
            return [
                f"INVALID_GROUP_COL: --group-col '{group_col}' cannot overlap split/fold/id/label structural columns {sorted(structural_cols)}."
            ], {}

    if not fold_col:
        errors, stats = validate_splits(
            rows=rows,
            columns=columns,
            split_col=split_col,
            id_col=id_col,
            group_col=group_col,
            time_col=time_col,
            time_end_col=time_end_col,
            time_source_col=time_source_col,
            embargo=embargo,
            label_col=label_col,
            train_name=train_name,
            val_name=val_name,
            test_name=test_name,
        )
        if stats:
            stats.setdefault("cv_mode", "single_split")
            stats.setdefault("fold_stats", {})
    else:
        valid_names = {train_name, val_name, test_name}
        is_explicit = split_col in columns and any(
            str(r.get(split_col, "")).strip() in valid_names for r in rows
        )
        if is_explicit:
            errors, stats = validate_explicit_folds(
                rows=rows,
                columns=columns,
                fold_col=fold_col,
                split_col=split_col,
                id_col=id_col,
                group_col=group_col,
                time_col=time_col,
                time_end_col=time_end_col,
                time_source_col=time_source_col,
                embargo=embargo,
                label_col=label_col,
                train_name=train_name,
                val_name=val_name,
                test_name=test_name,
            )
        else:
            errors, stats = validate_fold_assignment(
                rows=rows,
                columns=columns,
                fold_col=fold_col,
                id_col=id_col,
                group_col=group_col,
                time_col=time_col,
                time_end_col=time_end_col,
                time_source_col=time_source_col,
                embargo=embargo,
                label_col=label_col,
                ordered_folds=ordered_folds,
            )

    if generalization_target in ("new_subject", "new_group", "new_device") and not group_col:
        errors.append(
            f"MISSING_GROUP_COL_FOR_TARGET: --generalization-target={generalization_target} requires --group-col."
        )
    if generalization_target == "future_time" and not time_col:
        errors.append(
            "MISSING_TIME_COL_FOR_TARGET: --generalization-target=future_time requires --time-col."
        )
    cv_mode = stats.get("cv_mode", "single_split") if stats else ("fold_assignment" if fold_col else "single_split")
    if generalization_target == "future_time" and fold_col and not ordered_folds and cv_mode == "fold_assignment":
        errors.append(
            "MISSING_ORDERED_FOLDS_FOR_TARGET: --generalization-target=future_time with fold_assignment requires --ordered-folds."
        )

    tm = stats.get("time_check_meta", {}) if isinstance(stats, dict) else {}
    order_cmp = int(tm.get("order_comparisons", 0))
    interval_cmp = int(tm.get("interval_comparisons", 0))
    embargo_chk = bool(tm.get("embargo_checked", False))

    checked_dimensions: list[str] = ["split_partition"]
    skipped_checks: list[str] = []
    if id_col:
        checked_dimensions.append("sample_id_disjointness")
    else:
        skipped_checks.append("sample_id_disjointness")
    if group_col:
        checked_dimensions.append("group_disjointness")
    else:
        skipped_checks.append("group_disjointness")
    if time_col:
        if (not fold_col or cv_mode == "explicit_folds" or ordered_folds) and order_cmp > 0:
            checked_dimensions.append("time_order")
        else:
            skipped_checks.append("time_order")
        if time_end_col and interval_cmp > 0:
            checked_dimensions.append("time_interval_overlap")
        else:
            skipped_checks.append("time_interval_overlap")
        if embargo > 0.0:
            if embargo_chk:
                checked_dimensions.append("embargo_gap")
            else:
                skipped_checks.append("embargo_gap")
    else:
        skipped_checks.append("time_order")
        skipped_checks.append("time_interval_overlap")
    if label_col:
        checked_dimensions.append("label_distribution")
    else:
        skipped_checks.append("label_distribution")

    if time_col and order_cmp == 0 and interval_cmp == 0:
        if generalization_target == "future_time":
            errors.append(
                "NO_TIME_ORDER_COMPARISON_FOR_TARGET: --generalization-target=future_time had zero cross-split/cross-fold time comparisons."
            )

    if stats:
        warnings = list(stats.get("warnings", []))
        if time_col and order_cmp == 0 and interval_cmp == 0:
            warnings.append(
                "NO_SHARED_TIME_SOURCE_ACROSS_SPLITS: zero cross-split/cross-fold time comparisons were actually executed."
            )
        if not group_col and generalization_target not in ("within_subject_windows", "iid_sample"):
            suspect = [c for c in columns if c.strip().lower() in POTENTIAL_GROUP_COLS]
            if suspect:
                warnings.append(
                    f"UNCHECKED_POTENTIAL_GROUP_COLS: column(s) {suspect} present in table while --group-col was omitted."
                )
        stats["warnings"] = warnings
        stats["generalization_target"] = generalization_target or None
        stats["checked_dimensions"] = checked_dimensions
        stats["skipped_checks"] = skipped_checks

    return errors, stats


def cmd_seal(args: argparse.Namespace) -> int:
    target = pathlib.Path(args.target).resolve()
    if not target.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Split file not found: {target}"}), file=sys.stderr)
        return 1

    out_path = pathlib.Path(args.out).resolve()
    try:
        rows, columns = load_records(target)
    except (OSError, ValueError, json.JSONDecodeError, csv.Error) as exc:
        print(json.dumps({"status": "FAIL", "target_file": str(target), "errors": [str(exc)]}, ensure_ascii=False), file=sys.stderr)
        return 1
    errors, stats = dispatch_validate(
        rows=rows,
        columns=columns,
        split_col=args.split_col,
        fold_col=args.fold_col,
        ordered_folds=bool(args.ordered_folds),
        id_col=args.id_col,
        group_col=args.group_col,
        time_col=args.time_col,
        time_end_col=args.time_end_col,
        time_source_col=args.time_source_col,
        embargo=float(args.embargo),
        label_col=args.label_col,
        train_name=args.train_name,
        val_name=args.val_name,
        test_name=args.test_name,
        generalization_target=args.generalization_target,
    )
    if errors:
        print(json.dumps({"status": "FAIL", "target_file": str(target), "errors": errors}, ensure_ascii=False), file=sys.stderr)
        return 1

    if args.set_readonly:
        set_file_readonly(target)

    config: dict[str, Any] = {
        "split_col": args.split_col,
        "fold_col": args.fold_col,
        "ordered_folds": bool(args.ordered_folds),
        "id_col": args.id_col,
        "group_col": args.group_col,
        "time_col": args.time_col,
        "label_col": args.label_col,
        "train_name": args.train_name,
        "val_name": args.val_name,
        "test_name": args.test_name,
    }
    if args.time_end_col:
        config["time_end_col"] = args.time_end_col
    if args.time_source_col:
        config["time_source_col"] = args.time_source_col
    if float(args.embargo) > 0.0:
        config["embargo"] = float(args.embargo)
    if args.generalization_target:
        config["generalization_target"] = args.generalization_target
    file_bytes = target.stat().st_size
    file_sha = sha256_file(target)
    root_hash = _anchor.compute_split_root_hash(file_sha, file_bytes, config)

    want_git = bool(args.anchor_git or args.require_clean_git)
    git_anchor: dict[str, Any] | None = None
    if want_git:
        git_anchor = _anchor.collect_git_anchor(target)
        if not git_anchor.get("available"):
            print(
                json.dumps(
                    {
                        "status": "FAIL",
                        "error": "GIT_ANCHOR_UNAVAILABLE",
                        "detail": git_anchor.get("reason", "git unavailable"),
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 1
        if args.require_clean_git and git_anchor.get("is_dirty"):
            print(
                json.dumps(
                    {
                        "status": "FAIL",
                        "error": "GIT_WORKTREE_DIRTY",
                        "dirty_count": git_anchor.get("dirty_count", 0),
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 1
    elif args.anchor_file:
        git_anchor = _anchor.collect_git_anchor(target)

    manifest: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "sealed_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "target_file": str(target),
        "root_hash": root_hash,
        "bytes": file_bytes,
        "sha256": file_sha,
        "readonly_applied": bool(args.set_readonly),
        "seed": args.seed,
        "config": config,
        **stats,
    }
    if git_anchor is not None:
        manifest["git_anchor"] = git_anchor

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    anchor_file_out: str | None = None
    if args.anchor_file:
        prev_p = pathlib.Path(args.prev_anchor) if args.prev_anchor else None
        try:
            _anchor.write_anchor_receipt(
                receipt_path=pathlib.Path(args.anchor_file),
                manifest_path=out_path,
                manifest_schema=SCHEMA_VERSION,
                root_hash=root_hash,
                git_anchor=git_anchor,
                prev_anchor=prev_p,
                readonly=True,
            )
        except (OSError, FileNotFoundError) as exc:
            print(json.dumps({"status": "FAIL", "error": f"ANCHOR_WRITE_FAILED: {exc}"}, ensure_ascii=False), file=sys.stderr)
            return 1
        anchor_file_out = str(pathlib.Path(args.anchor_file).resolve())

    summary: dict[str, Any] = {
        "status": "SEALED",
        "schema": SCHEMA_VERSION,
        "cv_mode": manifest.get("cv_mode", "single_split"),
        "target_file": str(target),
        "manifest": str(out_path),
        "root_hash": root_hash,
        "row_count": manifest["row_count"],
        "split_counts": manifest.get("split_counts", {}),
        "group_counts": manifest.get("group_counts", {}),
        "generalization_target": manifest.get("generalization_target"),
        "checked_dimensions": manifest.get("checked_dimensions", []),
        "skipped_checks": manifest.get("skipped_checks", []),
        "readonly_applied": manifest["readonly_applied"],
    }
    if manifest.get("warnings"):
        summary["warnings"] = manifest["warnings"]
    if git_anchor is not None:
        summary["git_anchor"] = git_anchor
    if anchor_file_out is not None:
        summary["anchor_file"] = anchor_file_out
    if manifest.get("cv_mode") != "single_split":
        summary["fold_count"] = manifest.get("fold_count", 0)
        summary["fold_counts"] = manifest.get("fold_counts", {})
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    manifest_path = pathlib.Path(args.manifest).resolve()
    if not manifest_path.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Manifest not found: {manifest_path}"}), file=sys.stderr)
        return 1

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL", "error": f"INVALID_MANIFEST_JSON: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 1
    if not isinstance(manifest, dict):
        print(json.dumps({"status": "FAIL", "error": "INVALID_MANIFEST: root must be a JSON object."}, ensure_ascii=False), file=sys.stderr)
        return 1
    target_str = args.target if args.target else manifest.get("target_file", "")
    if not target_str:
        print(json.dumps({"status": "FAIL", "error": "No target specified and manifest lacks target_file"}), file=sys.stderr)
        return 1

    target = pathlib.Path(target_str).resolve()
    if not target.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Target split file missing: {target}"}), file=sys.stderr)
        return 1

    actual_bytes = target.stat().st_size
    actual_sha = sha256_file(target)
    errors: list[str] = []
    warnings_out: list[str] = []
    if actual_bytes != manifest.get("bytes") or actual_sha != manifest.get("sha256"):
        errors.append(
            f"SHA256_MISMATCH: expected bytes={manifest.get('bytes')} sha256={manifest.get('sha256')}, "
            f"got bytes={actual_bytes} sha256={actual_sha}"
        )

    cfg = manifest.get("config", {})
    if not isinstance(cfg, dict):
        errors.append("INVALID_MANIFEST_CONFIG: 'config' must be an object.")
        cfg = {}
    computed_root_hash = _anchor.compute_split_root_hash(actual_sha, actual_bytes, cfg)
    manifest_root_hash = manifest.get("root_hash")
    if manifest_root_hash is None or not (isinstance(manifest_root_hash, str) and _HEX64_RE.match(manifest_root_hash)):
        if getattr(args, "allow_legacy_no_root_hash", False):
            warnings_out.append("LEGACY_MANIFEST_MISSING_ROOT_HASH: allowed via --allow-legacy-no-root-hash.")
        else:
            errors.append("MISSING_ROOT_HASH: manifest must contain a 64-hex lowercase 'root_hash'.")
    elif manifest_root_hash != computed_root_hash:
        errors.append(f"ROOT_HASH_MISMATCH: expected={manifest_root_hash} actual={computed_root_hash}")

    anchor_errors: list[str] = []
    anchor_verified: bool | None = None
    if args.anchor_file:
        anchor_errors, _ = _anchor.verify_anchor_receipt(
            receipt_path=pathlib.Path(args.anchor_file),
            manifest_path=manifest_path,
            expected_root_hash=computed_root_hash,
        )
        anchor_verified = len(anchor_errors) == 0
        errors.extend(anchor_errors)

    try:
        rows, columns = load_records(target)
    except (OSError, ValueError, json.JSONDecodeError, csv.Error) as exc:
        errors.append(str(exc))
        rows, columns = [], []

    leak_errors, leak_stats = dispatch_validate(
        rows=rows,
        columns=columns,
        split_col=cfg.get("split_col", "split"),
        fold_col=cfg.get("fold_col", ""),
        ordered_folds=bool(cfg.get("ordered_folds", False)),
        id_col=cfg.get("id_col", ""),
        group_col=cfg.get("group_col", ""),
        time_col=cfg.get("time_col", ""),
        time_end_col=cfg.get("time_end_col", ""),
        time_source_col=cfg.get("time_source_col", ""),
        embargo=float(cfg.get("embargo", 0.0)),
        label_col=cfg.get("label_col", ""),
        train_name=cfg.get("train_name", "train"),
        val_name=cfg.get("val_name", "val"),
        test_name=cfg.get("test_name", "test"),
        generalization_target=cfg.get("generalization_target", ""),
    )
    errors.extend(leak_errors)

    recomputed_cv_mode = leak_stats.get("cv_mode", "single_split") if leak_stats else ("fold_assignment" if cfg.get("fold_col") else "single_split")
    manifest_cv_mode = manifest.get("cv_mode")
    if isinstance(manifest_cv_mode, str) and manifest_cv_mode and manifest_cv_mode != recomputed_cv_mode:
        errors.append(f"CV_MODE_MISMATCH: manifest='{manifest_cv_mode}' recomputed='{recomputed_cv_mode}'.")

    if leak_stats and leak_stats.get("warnings"):
        warnings_out.extend(leak_stats["warnings"])

    ok = len(errors) == 0
    report: dict[str, Any] = {
        "status": "PASS" if ok else "FAIL",
        "schema": SCHEMA_VERSION,
        "cv_mode": recomputed_cv_mode,
        "target_file": str(target),
        "manifest": str(manifest_path),
        "root_hash": computed_root_hash,
        "bytes": actual_bytes,
        "sha256": actual_sha,
        "generalization_target": leak_stats.get("generalization_target") if leak_stats else (cfg.get("generalization_target") or None),
        "checked_dimensions": leak_stats.get("checked_dimensions", []) if leak_stats else [],
        "skipped_checks": leak_stats.get("skipped_checks", []) if leak_stats else [],
        "anchor_verified": anchor_verified,
        "anchor_errors": anchor_errors,
        "errors": errors,
    }
    if warnings_out:
        report["warnings"] = warnings_out
    print(json.dumps(report, ensure_ascii=False), file=(sys.stdout if ok else sys.stderr))
    return 0 if ok else 1


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        print(json.dumps({"status": "FAIL", "error": f"INVALID_ARGUMENTS: {message}"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _JsonArgumentParser(description="Cross-disciplinary data-split leakage verifier & SHA-256 sealer.")
    sub = p.add_subparsers(dest="command", required=True)

    ps = sub.add_parser("seal", help="Validate disjointness/time-order and seal a split file.")
    ps.add_argument("target", help="CSV, TSV, or JSON split file.")
    ps.add_argument("--out", required=True, help="Output manifest JSON path.")
    ps.add_argument("--split-col", default="split")
    ps.add_argument("--fold-col", default="", help="Optional multi-fold column (enables explicit_folds or fold_assignment CV validation).")
    ps.add_argument("--ordered-folds", action="store_true", help="In fold_assignment mode with --time-col, enforce strict chronological order across folds.")
    ps.add_argument("--id-col", default="", help="Optional unique sample ID column to verify disjointness.")
    ps.add_argument("--group-col", default="", help="Optional group column (subject_id, scaffold_id, cluster_id, device_id, ...).")
    ps.add_argument("--time-col", default="", help="Optional timestamp/date column (or window start column when paired with --time-end-col).")
    ps.add_argument("--time-end-col", default="", help="Optional window end column for half-open [start, end) overlap verification.")
    ps.add_argument("--time-source-col", default="", help="Optional recording/session column; checks time order and overlap independently per source.")
    ps.add_argument("--embargo", type=float, default=0.0, help="Optional minimum non-negative gap required between adjacent splits or overlapping folds.")
    ps.add_argument("--label-col", default="", help="Optional target label column for distribution recording.")
    ps.add_argument(
        "--generalization-target",
        choices=VALID_GENERALIZATION_TARGETS,
        default="",
        help="Optional declared generalization target; enforces required group/time checks for new_subject/new_group/new_device/future_time.",
    )
    ps.add_argument("--train-name", default="train")
    ps.add_argument("--val-name", default="val")
    ps.add_argument("--test-name", default="test")
    ps.add_argument("--seed", type=int, default=None, help="Optional split random seed metadata.")
    ps.add_argument("--set-readonly", action="store_true", help="Mark split file read-only at the OS level.")
    ps.add_argument("--anchor-git", action="store_true", help="Record current Git HEAD commit metadata in manifest.")
    ps.add_argument("--require-clean-git", action="store_true", help="Implies --anchor-git and fails if Git worktree is dirty.")
    ps.add_argument("--anchor-file", default="", help="Write a read-only anti-backdating anchor receipt JSON.")
    ps.add_argument("--prev-anchor", default="", help="Optional predecessor anchor receipt path to chain.")

    pv = sub.add_parser("verify", help="Verify split file SHA-256 and re-check leakage constraints.")
    pv.add_argument("target", nargs="?", default="", help="Optional target split file override.")
    pv.add_argument("--manifest", required=True, help="Path to split manifest JSON.")
    pv.add_argument("--anchor-file", default="", help="Optional anti-backdating anchor receipt JSON to verify.")
    pv.add_argument(
        "--allow-legacy-no-root-hash",
        action="store_true",
        help="Allow verifying legacy manifests lacking root_hash (emits warning).",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        parser = build_parser()
        args = parser.parse_args(argv)
        if args.command == "seal":
            return cmd_seal(args)
        return cmd_verify(args)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
