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
import os
import pathlib
import stat
import sys
from typing import Any

_SCRIPTS_DIR = str(pathlib.Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import _anchor  # noqa: E402

SCHEMA_VERSION = "pulse-forge.split-seal.v1"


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
        reader = csv.DictReader(f, delimiter=delimiter)
        if not reader.fieldnames:
            raise ValueError(f"Split file has no header row: {path}")
        rows = list(reader)
        return rows, list(reader.fieldnames)


def parse_time_value(raw: Any) -> tuple[str, float]:
    """Parse numeric timestamp or ISO-8601 date/datetime string into a sortable float."""
    if raw is None:
        raise ValueError("Encountered empty/null time value.")
    s = str(raw).strip()
    if not s:
        raise ValueError("Encountered empty time value.")
    try:
        return "numeric", float(s)
    except ValueError:
        pass
    iso = s[:-1] + "+00:00" if s.endswith("Z") else s
    parsed = dt.datetime.fromisoformat(iso)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return "iso8601", parsed.timestamp()


def validate_splits(
    rows: list[dict[str, Any]],
    columns: list[str],
    split_col: str,
    id_col: str = "",
    group_col: str = "",
    time_col: str = "",
    label_col: str = "",
    train_name: str = "train",
    val_name: str = "val",
    test_name: str = "test",
) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    if not rows:
        errors.append("Split file contains zero rows.")
        return errors, {}

    required = [split_col]
    for opt in (id_col, group_col, time_col, label_col):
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
    time_vals: dict[str, list[float]] = collections.defaultdict(list)
    time_raw_bounds: dict[str, dict[str, str]] = {}
    time_kinds: set[str] = set()
    unknown_splits: set[str] = set()

    for idx, row in enumerate(rows, start=1):
        sp = str(row.get(split_col, "")).strip()
        if not sp:
            errors.append(f"Row {idx} has empty split value in column '{split_col}'.")
            continue
        split_counts[sp] += 1
        if sp not in valid_names:
            unknown_splits.add(sp)

        if id_col:
            sid = str(row.get(id_col, "")).strip()
            if not sid:
                errors.append(f"Row {idx} has empty id value in column '{id_col}'.")
            else:
                if sid in seen_ids_within[sp]:
                    dup_ids_within.append(f"{sp}:{sid}")
                seen_ids_within[sp].add(sid)
                id_sets[sp].add(sid)

        if group_col:
            gid = str(row.get(group_col, "")).strip()
            if not gid:
                errors.append(f"Row {idx} has empty group value in column '{group_col}'.")
            else:
                group_sets[sp].add(gid)

        if label_col:
            lbl = str(row.get(label_col, "")).strip()
            label_dist[sp][lbl] += 1

        if time_col:
            raw_t = row.get(time_col, "")
            try:
                kind, t_num = parse_time_value(raw_t)
                time_kinds.add(kind)
                time_vals[sp].append(t_num)
                raw_s = str(raw_t).strip()
                cur = time_raw_bounds.get(sp)
                if cur is None:
                    time_raw_bounds[sp] = {"min_raw": raw_s, "max_raw": raw_s, "_min": t_num, "_max": t_num}  # type: ignore[assignment]
                else:
                    if t_num < cur["_min"]:  # type: ignore[operator]
                        cur["_min"] = t_num  # type: ignore[assignment]
                        cur["min_raw"] = raw_s
                    if t_num > cur["_max"]:  # type: ignore[operator]
                        cur["_max"] = t_num  # type: ignore[assignment]
                        cur["max_raw"] = raw_s
            except ValueError as exc:
                errors.append(f"Row {idx} invalid time value '{raw_t}': {exc}")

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
    if time_col:
        if len(time_kinds) > 1:
            errors.append(f"Mixed time formats in '{time_col}': {sorted(time_kinds)}")
        for sp in ordered_present:
            vals = time_vals.get(sp, [])
            if vals:
                b = time_raw_bounds[sp]
                time_ranges[sp] = {
                    "min": b["min_raw"],
                    "max": b["max_raw"],
                    "min_num": min(vals),
                    "max_num": max(vals),
                }
        for i in range(len(ordered_present) - 1):
            earlier, later = ordered_present[i], ordered_present[i + 1]
            if earlier in time_ranges and later in time_ranges:
                max_e = time_ranges[earlier]["max_num"]
                min_l = time_ranges[later]["min_num"]
                if not (max_e < min_l):
                    errors.append(
                        f"TIME_LEAKAGE on '{time_col}': max({earlier})={time_ranges[earlier]['max']} "
                        f"is not strictly earlier than min({later})={time_ranges[later]['min']}"
                    )

    stats: dict[str, Any] = {
        "row_count": len(rows),
        "columns": columns,
        "split_counts": dict(sorted(split_counts.items())),
        "group_counts": {k: len(group_sets[k]) for k in sorted(group_sets.keys())} if group_col else {},
        "label_distribution": {k: dict(sorted(v.items())) for k, v in sorted(label_dist.items())} if label_col else {},
        "time_ranges": time_ranges,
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
    label_col: str = "",
    train_name: str = "train",
    val_name: str = "val",
    test_name: str = "test",
) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    if not rows:
        errors.append("Split file contains zero rows.")
        return errors, {}

    required = [fold_col, split_col]
    for opt in (id_col, group_col, time_col, label_col):
        if opt:
            required.append(opt)
    missing_cols = [c for c in required if c not in columns]
    if missing_cols:
        errors.append(f"Missing required column(s): {missing_cols}")
        return errors, {}

    by_fold: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for idx, row in enumerate(rows, start=1):
        fv = str(row.get(fold_col, "")).strip()
        if not fv:
            errors.append(f"Row {idx} has empty fold value in column '{fold_col}'.")
            continue
        by_fold[fv].append(row)

    ordered_folds = sorted(by_fold.keys(), key=_fold_sort_key)
    if len(ordered_folds) < 2:
        errors.append(f"Multi-fold CV requires at least 2 distinct folds in '{fold_col}', found {len(ordered_folds)}.")

    fold_stats: dict[str, Any] = {}
    fold_counts: dict[str, int] = {}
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
            label_col=label_col,
            train_name=train_name,
            val_name=val_name,
            test_name=test_name,
        )
        for fe in f_errors:
            errors.append(f"[fold={fv}] {fe}")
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
    label_col: str = "",
    ordered_folds: bool = False,
) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not rows:
        errors.append("Split file contains zero rows.")
        return errors, {}

    required = [fold_col]
    for opt in (id_col, group_col, time_col, label_col):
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
        fv = str(row.get(fold_col, "")).strip()
        if not fv:
            errors.append(f"Row {idx} has empty fold value in column '{fold_col}'.")
            continue
        by_fold[fv].append(row)
        fold_counts[fv] += 1

        if id_col:
            sid = str(row.get(id_col, "")).strip()
            if not sid:
                errors.append(f"Row {idx} has empty id value in column '{id_col}'.")
            else:
                if sid in seen_ids_global:
                    dup_ids.append(f"{sid}({seen_ids_global[sid]},{fv})")
                else:
                    seen_ids_global[sid] = fv
                id_to_folds[sid].add(fv)

        if group_col:
            gid = str(row.get(group_col, "")).strip()
            if not gid:
                errors.append(f"Row {idx} has empty group value in column '{group_col}'.")
            else:
                group_to_folds[gid].add(fv)
                fold_groups[fv].add(gid)

        if label_col:
            lbl = str(row.get(label_col, "")).strip()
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
    if time_col:
        time_ranges = _validate_time_column(
            rows_by_bucket=by_fold,
            ordered_keys=fold_order,
            time_col=time_col,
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
    label_col: str = "",
    train_name: str = "train",
    val_name: str = "val",
    test_name: str = "test",
) -> tuple[list[str], dict[str, Any]]:
    if not fold_col:
        errors, stats = validate_splits(
            rows=rows,
            columns=columns,
            split_col=split_col,
            id_col=id_col,
            group_col=group_col,
            time_col=time_col,
            label_col=label_col,
            train_name=train_name,
            val_name=val_name,
            test_name=test_name,
        )
        if stats:
            stats.setdefault("cv_mode", "single_split")
            stats.setdefault("fold_stats", {})
        return errors, stats

    valid_names = {train_name, val_name, test_name}
    is_explicit = split_col in columns and any(
        str(r.get(split_col, "")).strip() in valid_names for r in rows
    )
    if is_explicit:
        return validate_explicit_folds(
            rows=rows,
            columns=columns,
            fold_col=fold_col,
            split_col=split_col,
            id_col=id_col,
            group_col=group_col,
            time_col=time_col,
            label_col=label_col,
            train_name=train_name,
            val_name=val_name,
            test_name=test_name,
        )
    return validate_fold_assignment(
        rows=rows,
        columns=columns,
        fold_col=fold_col,
        id_col=id_col,
        group_col=group_col,
        time_col=time_col,
        label_col=label_col,
        ordered_folds=ordered_folds,
    )


def cmd_seal(args: argparse.Namespace) -> int:
    target = pathlib.Path(args.target).resolve()
    if not target.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Split file not found: {target}"}), file=sys.stderr)
        return 1

    out_path = pathlib.Path(args.out).resolve()
    rows, columns = load_records(target)
    errors, stats = dispatch_validate(
        rows=rows,
        columns=columns,
        split_col=args.split_col,
        fold_col=args.fold_col,
        ordered_folds=bool(args.ordered_folds),
        id_col=args.id_col,
        group_col=args.group_col,
        time_col=args.time_col,
        label_col=args.label_col,
        train_name=args.train_name,
        val_name=args.val_name,
        test_name=args.test_name,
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
        "readonly_applied": manifest["readonly_applied"],
    }
    if git_anchor is not None:
        summary["git_anchor"] = git_anchor
    if anchor_file_out is not None:
        summary["anchor_file"] = anchor_file_out
    if manifest.get("cv_mode") != "single_split":
        summary["fold_count"] = manifest.get("fold_count", 0)
        summary["fold_counts"] = manifest.get("fold_counts", {})
        if manifest.get("warnings"):
            summary["warnings"] = manifest["warnings"]
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    manifest_path = pathlib.Path(args.manifest).resolve()
    if not manifest_path.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Manifest not found: {manifest_path}"}), file=sys.stderr)
        return 1

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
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
    if actual_bytes != manifest.get("bytes") or actual_sha != manifest.get("sha256"):
        errors.append(
            f"SHA256_MISMATCH: expected bytes={manifest.get('bytes')} sha256={manifest.get('sha256')}, "
            f"got bytes={actual_bytes} sha256={actual_sha}"
        )

    cfg = manifest.get("config", {})
    computed_root_hash = _anchor.compute_split_root_hash(actual_sha, actual_bytes, cfg)
    manifest_root_hash = manifest.get("root_hash")
    if manifest_root_hash is not None and manifest_root_hash != computed_root_hash:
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

    rows, columns = load_records(target)
    leak_errors, _ = dispatch_validate(
        rows=rows,
        columns=columns,
        split_col=cfg.get("split_col", "split"),
        fold_col=cfg.get("fold_col", ""),
        ordered_folds=bool(cfg.get("ordered_folds", False)),
        id_col=cfg.get("id_col", ""),
        group_col=cfg.get("group_col", ""),
        time_col=cfg.get("time_col", ""),
        label_col=cfg.get("label_col", ""),
        train_name=cfg.get("train_name", "train"),
        val_name=cfg.get("val_name", "val"),
        test_name=cfg.get("test_name", "test"),
    )
    errors.extend(leak_errors)

    ok = len(errors) == 0
    report = {
        "status": "PASS" if ok else "FAIL",
        "schema": SCHEMA_VERSION,
        "cv_mode": manifest.get("cv_mode", "single_split"),
        "target_file": str(target),
        "manifest": str(manifest_path),
        "root_hash": computed_root_hash,
        "bytes": actual_bytes,
        "sha256": actual_sha,
        "anchor_verified": anchor_verified,
        "anchor_errors": anchor_errors,
        "errors": errors,
    }
    print(json.dumps(report, ensure_ascii=False), file=(sys.stdout if ok else sys.stderr))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Cross-disciplinary data-split leakage verifier & SHA-256 sealer.")
    sub = p.add_subparsers(dest="command", required=True)

    ps = sub.add_parser("seal", help="Validate disjointness/time-order and seal a split file.")
    ps.add_argument("target", help="CSV, TSV, or JSON split file.")
    ps.add_argument("--out", required=True, help="Output manifest JSON path.")
    ps.add_argument("--split-col", default="split")
    ps.add_argument("--fold-col", default="", help="Optional multi-fold column (enables explicit_folds or fold_assignment CV validation).")
    ps.add_argument("--ordered-folds", action="store_true", help="In fold_assignment mode with --time-col, enforce strict chronological order across folds.")
    ps.add_argument("--id-col", default="", help="Optional unique sample ID column to verify disjointness.")
    ps.add_argument("--group-col", default="", help="Optional group column (subject_id, scaffold_id, cluster_id, device_id, ...).")
    ps.add_argument("--time-col", default="", help="Optional timestamp/date column to enforce strict forward ordering.")
    ps.add_argument("--label-col", default="", help="Optional target label column for distribution recording.")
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
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "seal":
        return cmd_seal(args)
    return cmd_verify(args)


if __name__ == "__main__":
    sys.exit(main())
