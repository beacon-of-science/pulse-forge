#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cross-disciplinary data-split leakage verifier and SHA-256 sealer for PulseForge.

Zero third-party dependencies (Python 3.10+ stdlib only).
Supports CSV, TSV, and JSON (list of record dicts).

Subcommands:
  - `seal`: validates split disjointness (sample IDs, group keys such as
    subject_id / patient_id / scaffold_id / homology_cluster / device_id, and
    optional chronological ordering), records distribution metadata & SHA-256,
    and optionally marks the split file read-only (`--set-readonly`).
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


def cmd_seal(args: argparse.Namespace) -> int:
    target = pathlib.Path(args.target).resolve()
    if not target.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Split file not found: {target}"}), file=sys.stderr)
        return 1

    out_path = pathlib.Path(args.out).resolve()
    rows, columns = load_records(target)
    errors, stats = validate_splits(
        rows=rows,
        columns=columns,
        split_col=args.split_col,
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

    manifest = {
        "schema": SCHEMA_VERSION,
        "sealed_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "target_file": str(target),
        "bytes": target.stat().st_size,
        "sha256": sha256_file(target),
        "readonly_applied": bool(args.set_readonly),
        "seed": args.seed,
        "config": {
            "split_col": args.split_col,
            "id_col": args.id_col,
            "group_col": args.group_col,
            "time_col": args.time_col,
            "label_col": args.label_col,
            "train_name": args.train_name,
            "val_name": args.val_name,
            "test_name": args.test_name,
        },
        **stats,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    summary = {
        "status": "SEALED",
        "schema": SCHEMA_VERSION,
        "target_file": str(target),
        "manifest": str(out_path),
        "row_count": manifest["row_count"],
        "split_counts": manifest["split_counts"],
        "group_counts": manifest["group_counts"],
        "readonly_applied": manifest["readonly_applied"],
    }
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
    rows, columns = load_records(target)
    leak_errors, _ = validate_splits(
        rows=rows,
        columns=columns,
        split_col=cfg.get("split_col", "split"),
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
        "target_file": str(target),
        "manifest": str(manifest_path),
        "bytes": actual_bytes,
        "sha256": actual_sha,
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
    ps.add_argument("--id-col", default="", help="Optional unique sample ID column to verify disjointness.")
    ps.add_argument("--group-col", default="", help="Optional group column (subject_id, scaffold_id, cluster_id, device_id, ...).")
    ps.add_argument("--time-col", default="", help="Optional timestamp/date column to enforce strict forward ordering.")
    ps.add_argument("--label-col", default="", help="Optional target label column for distribution recording.")
    ps.add_argument("--train-name", default="train")
    ps.add_argument("--val-name", default="val")
    ps.add_argument("--test-name", default="test")
    ps.add_argument("--seed", type=int, default=None, help="Optional split random seed metadata.")
    ps.add_argument("--set-readonly", action="store_true", help="Mark split file read-only at the OS level.")

    pv = sub.add_parser("verify", help="Verify split file SHA-256 and re-check leakage constraints.")
    pv.add_argument("target", nargs="?", default="", help="Optional target split file override.")
    pv.add_argument("--manifest", required=True, help="Path to split manifest JSON.")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "seal":
        return cmd_seal(args)
    return cmd_verify(args)


if __name__ == "__main__":
    sys.exit(main())
