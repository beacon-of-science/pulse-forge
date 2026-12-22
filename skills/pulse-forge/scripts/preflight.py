#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Read-only experimental design preflight checker for PulseForge v2.2.

Zero third-party dependencies (Python 3.10+ stdlib only).
Schema: `pulse-forge.preflight.v1`

Modes:
  - `between`: each independent unit carries one binary label (0/1). Computes
    the exact count of whole-unit label configurations and the lower bound on
    the two-sided fixed-score permutation p-value (`|AUROC - 0.5|`).
  - `paired`: each independent unit contains exactly two pure-label blocks
    (identified by `--block-col`, defaulting to `--id-col`), one per class.
  - `windows`: checks forward half-open intervals `[start, end)` within each
    raw recording (`--source-col`) across `train -> val -> test` with an
    optional minimum `--gap` (embargo margin) using exact Decimal arithmetic.

Does not train models, modify input files, prove exchangeability, or estimate
statistical power.
"""

from __future__ import annotations

import argparse
import collections
import csv
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json
import math
import pathlib
import sys
from typing import Any

SCHEMA_VERSION = "pulse-forge.preflight.v1"


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


def read_records(path: pathlib.Path) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        require(isinstance(data, list) and all(isinstance(r, dict) for r in data), "JSON input must be a list of objects.")
        return data

    delimiter = "\t" if suffix == ".tsv" else ","
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        cols = reader.fieldnames or []
        require(bool(cols) and all(s.strip() for s in cols) and len(cols) == len(set(cols)), "CSV/TSV header missing or duplicated.")
        rows = list(reader)
        require(all(None not in r and None not in r.values() for r in rows), "CSV/TSV column count mismatch.")
    return rows


def concise_integer(value: int) -> int | dict[str, Any]:
    if value.bit_length() <= 160:
        return value
    return {"log10": round(math.log10(value), 4), "large_count": True}


def inspect_windows(
    rows: list[dict[str, Any]],
    *,
    id_col: str = "window_id",
    source_col: str = "recording",
    split_col: str = "split",
    start_col: str = "start",
    end_col: str = "end",
    gap: str = "0",
) -> dict[str, Any]:
    """Check max(earlier.end) + gap <= min(later.start) inside each recording."""
    require(bool(rows), "Input contains zero rows.")
    fields = (id_col, source_col, split_col, start_col, end_col)
    require(len(set(fields)) == len(fields), "The five window columns must be distinct.")

    def _decimal(value: Any) -> Decimal:
        try:
            d = Decimal(str(value).strip())
        except InvalidOperation as exc:
            raise ValueError(f"Window boundary and gap must be numeric, got '{value}'.") from exc
        require(d.is_finite(), f"Window boundary or gap must be finite, got '{value}'.")
        return d

    margin = _decimal(gap)
    require(margin >= 0, "Gap must be non-negative.")

    stages = ("train", "val", "test")
    seen: set[str] = set()
    present: set[str] = set()
    ranges: dict[str, dict[str, tuple[tuple[Decimal, int], tuple[Decimal, int]]]] = collections.defaultdict(dict)

    for line, r in enumerate(rows, 2):
        require(all(r.get(k) is not None and str(r[k]).strip() != "" for k in fields), f"Row {line} is missing a required window field.")
        key, source, split, raw_a, raw_b = (str(r[k]).strip() for k in fields)
        require(key not in seen, f"Row {line} has duplicate window ID '{key}'.")
        require(split in stages, f"Row {line} split must be one of {stages}, got '{split}'.")
        seen.add(key)
        present.add(split)
        a, b = _decimal(raw_a), _decimal(raw_b)
        require(a < b, f"Row {line} has empty or inverted interval [{raw_a}, {raw_b}).")
        prev = ranges[source].get(split)
        if prev is None:
            ranges[source][split] = ((a, line), (b, line))
        else:
            ranges[source][split] = (min(prev[0], (a, line)), max(prev[1], (b, line)))

    require(len(present) >= 2, "At least two time splits are required.")

    issues: list[dict[str, Any]] = []
    checked = 0
    for source in sorted(ranges.keys()):
        data = ranges[source]
        order = [s for s in stages if s in data]
        for earlier, later in zip(order, order[1:]):
            checked += 1
            end_val, e_line = data[earlier][1]
            start_val, s_line = data[later][0]
            if start_val - end_val < margin:
                issues.append(
                    {
                        "source": source,
                        "earlier": earlier,
                        "later": later,
                        "earlier_end_line": e_line,
                        "later_start_line": s_line,
                        "boundary_gap": str(start_val - end_val),
                    }
                )

    status = "STOP" if issues else ("NO_SHARED_SOURCE" if checked == 0 else "STRUCTURE_OK")
    return {
        "schema": SCHEMA_VERSION,
        "status": status,
        "mode": "windows",
        "rows": len(rows),
        "sources": len(ranges),
        "boundaries_checked": checked,
        "requested_gap": str(margin),
        "violations": len(issues),
        "first_violations": issues[:8],
        "scope": "Checks forward train -> val -> test half-open intervals [start, end) within each recording. Negative boundary_gap indicates overlap or reversal.",
    }


def _parse_binary_strict(raw: str, line: int) -> str:
    if raw in ("0", "1"):
        return raw
    raise ValueError(f"Row {line} label must be binary '0' or '1', got '{raw}'.")


def inspect(
    rows: list[dict[str, Any]],
    *,
    mode: str,
    id_col: str,
    group_col: str,
    label_col: str = "label",
    block_col: str | None = None,
    fold_col: str | None = None,
    probe: tuple[str, ...] | list[str] = (),
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Inspect structural independence, fold isolation, collinearity, and exact p-value resolution floor."""
    require(bool(rows) and 0.0 < alpha < 1.0, "Input is empty or alpha is outside (0, 1).")
    require(mode in ("between", "paired"), "Mode must be 'between' or 'paired'.")
    require(mode == "paired" or not block_col, "Between mode does not accept --block-col.")
    require(
        len({id_col, group_col, label_col}) == 3
        or (mode == "between" and id_col == group_col and label_col != id_col),
        "Check --id-col, --group-col, and --label-col for unintended column reuse.",
    )
    if block_col:
        require(block_col != label_col, "--block-col must specify the actual trial/block column, not the target label.")

    probe_cols = tuple(probe)
    keys = {id_col, group_col, label_col, *probe_cols}
    if block_col:
        keys.add(block_col)
    if fold_col:
        keys.add(fold_col)

    groups: dict[str, list[dict[str, str]]] = collections.defaultdict(list)
    ids: set[str] = set()
    for line, r in enumerate(rows, 2):
        row: dict[str, str] = {}
        for c in keys:
            v = r.get(c)
            require(v is not None and str(v).strip() != "", f"Row {line} missing column or empty value in '{c}'.")
            row[c] = str(v).strip()
        require(row[id_col] not in ids, f"Row {line} has duplicate ID '{row[id_col]}'.")
        ids.add(row[id_col])
        row[label_col] = _parse_binary_strict(row[label_col], line)
        groups[row[group_col]].append(row)

    require(len(groups) >= 2, "Fewer than two independent units; cross-unit analysis cannot proceed.")
    warnings: list[str] = []

    folds: dict[str, str] = {}
    if fold_col:
        for g, batch in groups.items():
            ks = {r[fold_col] for r in batch}
            require(len(ks) == 1, f"Independent unit '{g}' appears in multiple folds: {sorted(ks)}.")
            folds[g] = next(iter(ks))
        distinct_folds = sorted(set(folds.values()))
        require(len(distinct_folds) >= 2, "Only one fold present; cross-validation is impossible.")
        for fk in distinct_folds:
            for is_test in (False, True):
                labels = {
                    r[label_col]
                    for g, batch in groups.items()
                    if (folds[g] == fk) == is_test
                    for r in batch
                }
                side = "test" if is_test else "train"
                require(len(labels) == 2, f"Fold '{fk}' ({side}) contains only one class; AUROC is undefined.")

    if mode == "between":
        counts: collections.Counter[str] = collections.Counter()
        for g, batch in groups.items():
            labels = {r[label_col] for r in batch}
            require(len(labels) == 1, f"Between-unit design requires each unit to have a single label (mixed in '{g}').")
            counts[next(iter(labels))] += 1
        require(len(counts) == 2, "Only one class of independent units was observed.")
        assignments = math.comb(len(groups), counts["1"])
        complement = counts["0"] == counts["1"]
        note = "Assumes free exchangeability across all units with fixed class counts; stratification, matching, or site blocking changes the count."
    else:
        for g, batch in groups.items():
            blocks: dict[str, set[str]] = collections.defaultdict(set)
            bcol = block_col or id_col
            for row in batch:
                blocks[row[bcol]].add(row[label_col])
            require(
                len(blocks) == 2
                and all(len(v) == 1 for v in blocks.values())
                and set.union(*blocks.values()) == {"0", "1"},
                f"Paired design requires exactly 2 distinct pure-label blocks (one per class) in unit '{g}'. Check --block-col and missing pairs.",
            )
        assignments = 2 ** len(groups)
        complement = True
        note = "Assumes two blocks within each unit are independently exchangeable; fixed order or temporal drift may violate this assumption."

    # Balanced between-unit designs and paired swaps are closed under global label complement.
    floor = Fraction(2 if complement else 1, assignments)
    alpha_frac = Fraction(str(alpha))
    if floor >= alpha_frac:
        warnings.append(
            f"Under this exchange set, even perfect separation cannot reach two-sided exact p < {alpha} "
            f"(lower bound = {floor.numerator}/{floor.denominator})."
        )
    if len(rows) > len(groups):
        warnings.append("Multiple rows share one independent unit; row-level shuffling tests a different hypothesis.")

    probes: dict[str, dict[str, int]] = {}
    for col in probe_cols:
        by_value: dict[str, set[str]] = collections.defaultdict(set)
        support: dict[str, set[str]] = collections.defaultdict(set)
        for g, batch in groups.items():
            for r in batch:
                by_value[r[col]].add(r[label_col])
                support[r[col]].add(g)
        pure = sum(len(s) == 1 for s in by_value.values())
        repeated = sum(len(s) >= 2 for s in support.values())
        probes[col] = {
            "levels": len(by_value),
            "pure_levels": pure,
            "levels_repeated_across_units": repeated,
        }
        if pure == len(by_value) == repeated:
            warnings.append(
                f"Collinear design factor '{col}': every value repeats across units and maps to a single label. "
                "This dataset alone cannot separate its effect from the target."
            )
        elif pure == len(by_value):
            warnings.append(
                f"Factor '{col}' separates labels perfectly but contains sparse levels; check whether it is an identifier or over-binned proxy."
            )

    return {
        "schema": SCHEMA_VERSION,
        "status": "REVIEW" if warnings else "STRUCTURE_OK",
        "mode": mode,
        "rows": len(rows),
        "units": len(groups),
        "folds_checked": len(set(folds.values())) if fold_col else None,
        "label_configurations": concise_integer(assignments),
        "complement_symmetric": complement,
        "exact_two_sided_fixed_score_p_lower_bound": {
            "numerator": floor.numerator,
            "denominator": concise_integer(floor.denominator),
            "decimal": float(floor) if floor.denominator.bit_length() <= 1000 else None,
        },
        "alpha": alpha,
        "p_below_alpha_ruled_out_by_count": floor >= alpha_frac,
        "assumption": note,
        "probes": probes,
        "warnings": warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("input_file", type=pathlib.Path, nargs="?", help="CSV, TSV, or JSON table.")
    p.add_argument("--mode", choices=("paired", "between", "windows"))
    p.add_argument("--id-col")
    p.add_argument("--group-col")
    p.add_argument("--label-col")
    p.add_argument("--block-col")
    p.add_argument("--fold-col")
    p.add_argument("--source-col")
    p.add_argument("--split-col")
    p.add_argument("--start-col")
    p.add_argument("--end-col")
    p.add_argument("--gap")
    p.add_argument("--probe", action="append", default=[], help="Discrete design factor to test for label collinearity (repeatable).")
    p.add_argument("--alpha", type=float)
    p.add_argument("--demo", action="store_true", help="Run synthetic 6-device x 20-window example.")
    p.add_argument("--out", default="", help="Optional JSON output path.")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    window_options = any(v is not None for v in (args.source_col, args.split_col, args.start_col, args.end_col, args.gap))
    design_options = bool(args.probe) or any(v is not None for v in (args.group_col, args.label_col, args.fold_col, args.block_col))
    alpha = 0.05 if args.alpha is None else args.alpha

    try:
        if args.demo:
            if args.input_file or args.mode or args.id_col or window_options or design_options:
                raise ValueError("--demo cannot be combined with input_file or design/window flags.")
            rows = [{"id": f"{i}-{j}", "subject_id": str(i), "label": str(int(i >= 3))} for i in range(6) for j in range(20)]
            report = inspect(rows, mode="between", id_col="id", group_col="subject_id", alpha=alpha)
            report["source"] = "synthetic_six_devices"
        elif args.mode == "windows":
            if not args.input_file or design_options or args.alpha is not None:
                raise ValueError("windows mode requires input_file and accepts only window columns + --id-col.")
            report = inspect_windows(
                read_records(args.input_file),
                id_col=args.id_col or "window_id",
                source_col=args.source_col or "recording",
                split_col=args.split_col or "split",
                start_col=args.start_col or "start",
                end_col=args.end_col or "end",
                gap=args.gap or "0",
            )
        else:
            if not args.input_file or not args.mode:
                raise ValueError("Provide input_file and --mode, or use --demo.")
            if window_options:
                raise ValueError("Window flags are only valid with --mode windows.")
            report = inspect(
                read_records(args.input_file),
                mode=args.mode,
                id_col=args.id_col or "id",
                group_col=args.group_col or "subject_id",
                label_col=args.label_col or "label",
                block_col=args.block_col,
                fold_col=args.fold_col,
                probe=args.probe,
                alpha=alpha,
            )
    except (ValueError, OSError, csv.Error, json.JSONDecodeError) as exc:
        err_doc = {"schema": SCHEMA_VERSION, "status": "STOP", "reason": str(exc)}
        print(json.dumps(err_doc, ensure_ascii=False), file=sys.stderr)
        return 2

    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out:
        out_path = pathlib.Path(args.out).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")

    is_stop = report["status"] == "STOP"
    print(text, file=(sys.stderr if is_stop else sys.stdout))
    return 2 if is_stop else 0


if __name__ == "__main__":
    sys.exit(main())
