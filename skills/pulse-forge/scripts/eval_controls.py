#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Zero-dependency empirical negative-control and statistical audit utilities
for PulseForge (Python 3.10+ stdlib only).

Subcommands:
  - `permutation`: exact tie-aware Mann-Whitney AUROC, binary Macro-F1,
    optional group-wise Macro-F1, exchangeability degree-of-freedom checks,
    and a two-sided permutation test.
  - `compare`: paired same-fold model comparison with single-factor vs
    multi-factor attribution checks and metric-direction conflict detection.
  - `null-check`: validates Label-Shuffle negative-control AUROC runs using
    a two-sided band around 0.5 and checks for low permutation counts.
  - `selection-check`: measures post-hoc winner optimism via max-statistic
    label permutation across multiple candidates and optional cross-fold OOF
    selection replay (also exports `replay_nested_selection`).
  - `collapse-check`: detects constant / near-constant prediction collapse
    (e.g., single-window offline calibration failure).
"""

from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
import collections
import csv
from fractions import Fraction
from itertools import combinations, product
import json
import math
import pathlib
import random
import sys
from typing import Any


def _cell_str(row: dict[str, Any], col: str) -> str:
    """Extract cell as trimmed string while keeping JSON null / NaN strictly empty (0 -> '0')."""
    val = row.get(col)
    if val is None:
        return ""
    if isinstance(val, float) and math.isnan(val):
        return ""
    return str(val).strip()


class _JsonArgumentParser(argparse.ArgumentParser):
    """Emit a single JSON error object on stderr instead of plain argparse text."""

    def error(self, message: str) -> None:
        print(json.dumps({"status": "FAIL", "error": f"INVALID_ARGUMENTS: {message}"}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)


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
        reader = csv.reader(f, delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration:
            raise ValueError(f"Input file has no header row: {path}") from None
        if not header:
            raise ValueError(f"Input file has no header row: {path}")
        if any(not h.strip() for h in header):
            raise ValueError(f"DUPLICATE_OR_EMPTY_HEADER: empty column name in {path.name}.")
        if len(set(header)) != len(header):
            seen_h: set[str] = set()
            dups = [h for h in header if (h in seen_h or seen_h.add(h))]
            raise ValueError(f"DUPLICATE_OR_EMPTY_HEADER: duplicate column name(s) {sorted(set(dups))} in {path.name}.")
        rows: list[dict[str, Any]] = []
        expected_len = len(header)
        for line_no, vals in enumerate(reader, start=2):
            if not vals and expected_len > 0:
                continue
            if len(vals) != expected_len:
                raise ValueError(
                    f"MALFORMED_CSV_ROW: {path.name} row {line_no} has {len(vals)} column(s), expected {expected_len}."
                )
            rows.append(dict(zip(header, vals)))
        return rows, header


def parse_binary_label(raw: Any) -> int:
    if raw is None or isinstance(raw, bool):
        raise ValueError(f"Expected binary label (0/1), got '{raw}'.")
    s = str(raw).strip()
    if not s:
        raise ValueError(f"Expected binary label (0/1), got '{raw}'.")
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
    m = math.fsum(vals) / len(vals)
    diffs = [abs(x - m) for x in vals]
    scale = max(diffs, default=0.0)
    if scale == 0.0:
        return m, 0.0
    var_scaled = math.fsum((d / scale) ** 2 for d in diffs) / len(vals)
    return m, scale * math.sqrt(var_scaled)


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


def _concise_int(value: int) -> int | dict[str, Any]:
    if value.bit_length() <= 160:
        return value
    return {"log10": round(math.log10(value), 4), "large_count": True}


def _ranks2(scores: list[float]) -> list[int]:
    """Return doubled mid-ranks as exact integers for tie-safe AUROC counting."""
    order = sorted(range(len(scores)), key=scores.__getitem__)
    ranks = [0] * len(order)
    i = 0
    while i < len(order):
        j = i + 1
        while j < len(order) and scores[order[i]] == scores[order[j]]:
            j += 1
        r2 = i + 1 + j
        for h in range(i, j):
            ranks[order[h]] = r2
        i = j
    return ranks


def _pair_counts_dp(
    choices: list[tuple[list[tuple[int, int]], int]],
    n: int,
    diff: int,
    denom: int,
    fixed_p: int,
    fixed_r: int,
    state_cap: int = 100000,
) -> tuple[int, int]:
    """Meet-in-the-middle exact two-sided tail count for balanced/unbalanced 2-block paired designs."""
    def _hist(parts: list[tuple[list[tuple[int, int]], int]]) -> dict[tuple[int, int], int]:
        cur: dict[tuple[int, int], int] = {(0, 0): 1}
        for tokens, k in parts:
            if k != 1 or len(tokens) != 2:
                raise ValueError("Paired DP requires each movable stratum to have 2 blocks with 1 per class.")
            nxt: dict[tuple[int, int], int] = collections.defaultdict(int)
            for (p, r), mult in cur.items():
                for w, s in tokens:
                    nxt[(p + w, r + s)] += mult
            if len(nxt) > state_cap:
                raise OverflowError("state_cap")
            cur = nxt
        return cur

    mid = len(choices) // 2
    left = _hist(choices[:mid])
    right = _hist(choices[mid:])
    by_n: dict[int, list[tuple[int, int]]] = collections.defaultdict(list)
    for (p, r), cnt in right.items():
        by_n[p].append((r, cnt))
    if len(left) * len(by_n) > 100 * state_cap:
        raise OverflowError("join_cap")
    index: dict[int, tuple[list[int], list[int]]] = {}
    for p, items in by_n.items():
        values: list[int] = []
        prefix = [0]
        for rank_sum, freq in sorted(items):
            values.append(rank_sum)
            prefix.append(prefix[-1] + freq)
        index[p] = (values, prefix)

    extreme = 0
    for (p1, r1), weight in left.items():
        for p2, (values, prefix) in index.items():
            p = fixed_p + p1 + p2
            cutoff = (diff * p * (n - p) + denom - 1) // denom
            if cutoff == 0:
                extreme += weight * prefix[-1]
                continue
            center = p * (n + 1) - fixed_r - r1
            lo = bisect_right(values, center - cutoff)
            hi = bisect_left(values, center + cutoff)
            extreme += weight * (prefix[lo] + prefix[-1] - prefix[hi])
    return extreme, sum(left.values()) * sum(right.values())


def _build_strata(
    y_true: list[int],
    groups: list[str] | None,
    blocks: list[str] | None,
    perm_mode: str,
) -> list[list[list[int]]]:
    if perm_mode == "row" or groups is None:
        return [[[i] for i in range(len(y_true))]]
    by_group: dict[str, list[int]] = collections.defaultdict(list)
    for idx, g in enumerate(groups):
        by_group[g].append(idx)
    if blocks is not None:
        strata: list[list[list[int]]] = []
        for idxs in by_group.values():
            by_block: dict[str, list[int]] = collections.defaultdict(list)
            for idx in idxs:
                by_block[blocks[idx]].append(idx)
            strata.append(list(by_block.values()))
        return strata
    constant_groups = all(len({y_true[i] for i in idxs}) == 1 for idxs in by_group.values())
    if constant_groups:
        return [list(by_group.values())]
    return [[[i] for i in idxs] for idxs in by_group.values()]


def _exact_fixed_score_p(
    y_true: list[int],
    scores: list[float],
    groups: list[str] | None,
    blocks: list[str] | None,
    perm_mode: str,
    *,
    exact_limit: int = 100000,
    state_cap: int = 100000,
) -> dict[str, Any] | None:
    """Compute exact two-sided fixed-score AUROC p-value when feasible (enumeration or paired DP)."""
    strata = _build_strata(y_true, groups, blocks, perm_mode)
    ranks = _ranks2(scores)
    n = len(y_true)
    np = sum(y_true)
    rp = sum(r for r, t in zip(ranks, y_true) if t == 1)
    diff = abs(rp - np * (n + 1))
    denom = np * (n - np)

    choices: list[tuple[list[tuple[int, int]], int]] = []
    configs = 1
    fixed_p = fixed_r = 0
    for stratum in strata:
        tokens = [(len(unit), sum(ranks[i] for i in unit)) for unit in stratum]
        k = sum(y_true[unit[0]] for unit in stratum)
        configs *= math.comb(len(tokens), k)
        if k == 0 or k == len(tokens):
            if k:
                fixed_p += sum(z[0] for z in tokens)
                fixed_r += sum(z[1] for z in tokens)
            continue
        choices.append((tokens, k))

    if configs <= 1:
        return None

    if configs <= exact_limit:
        def _options(tokens: list[tuple[int, int]], k: int) -> Any:
            inv = 2 * k > len(tokens)
            total_p = sum(z[0] for z in tokens)
            total_r = sum(z[1] for z in tokens)
            for subset in combinations(tokens, len(tokens) - k if inv else k):
                p_sub = sum(z[0] for z in subset)
                r_sub = sum(z[1] for z in subset)
                yield (total_p - p_sub, total_r - r_sub) if inv else (p_sub, r_sub)

        extreme = 0
        all_aurocs: list[float] = []
        for combo in product(*(_options(ts, k) for ts, k in choices)):
            p_val = fixed_p + sum(z[0] for z in combo)
            r_sum = fixed_r + sum(z[1] for z in combo)
            if abs(r_sum - p_val * (n + 1)) * denom >= diff * p_val * (n - p_val):
                extreme += 1
            if p_val == 0 or p_val == n:
                all_aurocs.append(0.5)
            else:
                all_aurocs.append((r_sum - p_val * (p_val + 1)) / (2.0 * p_val * (n - p_val)))
        return {
            "method": "exact_enumerated",
            "extreme": extreme,
            "configs": configs,
            "p_two_sided": float(Fraction(extreme, configs)),
            "null_aurocs": all_aurocs,
        }

    if all(k == 1 and len(ts) == 2 for ts, k in choices):
        try:
            extreme, seen = _pair_counts_dp(choices, n, diff, denom, fixed_p, fixed_r, state_cap=state_cap)
        except OverflowError:
            return None
        if seen == configs and 0 < extreme <= seen:
            return {
                "method": "exact_paired_dp",
                "extreme": extreme,
                "configs": configs,
                "p_two_sided": float(Fraction(extreme, configs)),
                "null_aurocs": None,
            }
    return None


def _format_floor_float(floor: Fraction) -> float | None:
    if floor.denominator.bit_length() <= 1020:
        return float(floor)
    return None


def _analyze_exchange_design(
    y_true: list[int],
    groups: list[str] | None,
    blocks: list[str] | None,
    perm_mode: str,
) -> dict[str, Any]:
    """Compute actual permutation granularity, movable exchange units, and exact p-value lower bound."""
    if perm_mode == "row" or groups is None:
        n_pos = sum(y_true)
        n_neg = len(y_true) - n_pos
        assignments = math.comb(len(y_true), n_pos) if n_pos > 0 and n_neg > 0 else 1
        complement = n_pos == n_neg
        movable = len(y_true) if assignments > 1 else 0
        floor = Fraction(2 if complement else 1, assignments)
        return {
            "perm_granularity": "row",
            "movable_units": movable,
            "assignments": assignments,
            "complement_symmetric": complement,
            "floor": floor,
        }

    by_group: dict[str, list[int]] = collections.defaultdict(list)
    for idx, g in enumerate(groups):
        by_group[g].append(idx)

    if blocks is not None:
        assignments = 1
        movable_groups = 0
        all_sym = True
        for idxs in by_group.values():
            by_block: dict[str, list[int]] = collections.defaultdict(list)
            for idx in idxs:
                by_block[blocks[idx]].append(idx)
            b_keys = sorted(by_block.keys())
            b_labels = [y_true[by_block[bk][0]] for bk in b_keys]
            n1 = sum(b_labels)
            n0 = len(b_labels) - n1
            # Global label complement holds only if EVERY group (including fixed strata) is balanced.
            if n0 != n1 or len(b_keys) < 2:
                all_sym = False
            if len(b_keys) < 2 or n1 == 0 or n0 == 0:
                continue
            movable_groups += 1
            assignments *= math.comb(len(b_keys), n1)
        complement = movable_groups > 0 and all_sym
        floor = Fraction(2 if complement else 1, assignments)
        return {
            "perm_granularity": "group_block",
            "movable_units": movable_groups,
            "assignments": assignments,
            "complement_symmetric": complement,
            "floor": floor,
        }

    constant_groups = all(len({y_true[i] for i in idxs}) == 1 for idxs in by_group.values())
    if constant_groups:
        g_labels = [y_true[idxs[0]] for idxs in by_group.values()]
        n_g1 = sum(g_labels)
        n_g0 = len(g_labels) - n_g1
        if len(by_group) >= 2 and n_g1 >= 1 and n_g0 >= 1:
            assignments = math.comb(len(by_group), n_g1)
            complement = n_g0 == n_g1
            movable = len(by_group)
        else:
            assignments = 1
            complement = False
            movable = 0
        floor = Fraction(2 if complement else 1, assignments)
        return {
            "perm_granularity": "whole_group",
            "movable_units": movable,
            "assignments": assignments,
            "complement_symmetric": complement,
            "floor": floor,
        }

    assignments = 1
    movable_groups = 0
    all_sym = True
    for idxs in by_group.values():
        sub_labels = [y_true[i] for i in idxs]
        n1 = sum(sub_labels)
        n0 = len(sub_labels) - n1
        # Any fixed single-class or unbalanced group breaks global label-complement symmetry.
        if n0 != n1 or n1 == 0 or n0 == 0:
            all_sym = False
        if n1 == 0 or n0 == 0:
            continue
        movable_groups += 1
        assignments *= math.comb(len(idxs), n1)
    complement = movable_groups > 0 and all_sym
    floor = Fraction(2 if complement else 1, assignments)
    return {
        "perm_granularity": "group_row",
        "movable_units": movable_groups,
        "assignments": assignments,
        "complement_symmetric": complement,
        "floor": floor,
    }


def verify_cross_table_alignment(
    pred_rows: list[dict[str, Any]],
    pred_cols: list[str],
    *,
    reference_file: str,
    id_col: str,
    pred_y_col: str,
    ref_label_col: str,
    pred_group_col: str,
    ref_group_col: str,
    pred_fold_col: str,
    ref_fold_col: str,
    scores: list[float],
    prob_bounds: bool,
    skip_ref_group_check: bool = False,
    extra_check_cols: list[str] | None = None,
) -> dict[str, Any]:
    """Verify strict 1:1 ID, label, group, fold, and optional extra column alignment against a reference table."""
    if prob_bounds and any(s < 0.0 or s > 1.0 for s in scores):
        raise ValueError("CROSS_TABLE_PROB_OUT_OF_BOUNDS: scores must lie within [0.0, 1.0] when --prob-bounds is set.")

    if not id_col:
        raise ValueError("CROSS_TABLE_MISSING_ID_COL: --reference-file requires --id-col.")
    ref_path = pathlib.Path(reference_file).resolve()
    if not ref_path.is_file():
        raise ValueError(f"CROSS_TABLE_REF_NOT_FOUND: {ref_path}")

    ref_rows, ref_cols = load_records(ref_path)
    if not ref_rows:
        raise ValueError("CROSS_TABLE_EMPTY_REF: reference file contains zero rows.")

    req_pred = [id_col, pred_y_col]
    req_ref = [id_col, ref_label_col]
    checked_columns: list[str] = [id_col, f"{pred_y_col}=={ref_label_col}"]
    skipped_checks: list[str] = []

    if ref_group_col and not pred_group_col:
        raise ValueError("CROSS_TABLE_GROUP_FLAG_MISMATCH: --ref-group-col requires --group-col (or --pred-group-col).")

    checked_group = False
    eff_ref_group = ""
    if pred_group_col:
        if skip_ref_group_check:
            skipped_checks.append("group")
        else:
            eff_ref_group = ref_group_col or pred_group_col
            if eff_ref_group not in ref_cols:
                raise ValueError(
                    f"CROSS_TABLE_MISSING_REF_GROUP_COL: '{eff_ref_group}' not found in reference file; "
                    "pass --ref-group-col to map renamed column (or --skip-ref-group-check to opt out)."
                )
            req_pred.append(pred_group_col)
            req_ref.append(eff_ref_group)
            checked_group = True
            checked_columns.append(f"{pred_group_col}=={eff_ref_group}")
    else:
        skipped_checks.append("group")

    checked_fold = False
    if ref_fold_col and pred_fold_col:
        req_pred.append(pred_fold_col)
        req_ref.append(ref_fold_col)
        checked_fold = True
        checked_columns.append(f"{pred_fold_col}=={ref_fold_col}")
    elif bool(ref_fold_col) != bool(pred_fold_col):
        raise ValueError("CROSS_TABLE_FOLD_FLAG_MISMATCH: specify both --ref-fold-col and --pred-fold-col together.")
    else:
        skipped_checks.append("fold")

    extra_cols = [c for c in (extra_check_cols or []) if c]
    for col in extra_cols:
        req_pred.append(col)
        req_ref.append(col)
        checked_columns.append(f"{col}=={col}")

    miss_p = [c for c in req_pred if c not in pred_cols]
    miss_r = [c for c in req_ref if c not in ref_cols]
    if miss_p:
        raise ValueError(f"CROSS_TABLE_MISSING_PRED_COL: {miss_p}")
    if miss_r:
        raise ValueError(f"CROSS_TABLE_MISSING_REF_COL: {miss_r}")

    def _index(rows: list[dict[str, Any]], label_name: str) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for idx, r in enumerate(rows, start=1):
            key = _cell_str(r, id_col)
            if not key:
                raise ValueError(f"CROSS_TABLE_EMPTY_ID: empty '{id_col}' in {label_name} row {idx}.")
            if key in out:
                raise ValueError(f"CROSS_TABLE_DUPLICATE_ID: duplicate '{id_col}={key}' in {label_name}.")
            out[key] = r
        return out

    p_map = _index(pred_rows, "predictions")
    r_map = _index(ref_rows, "reference")
    if set(p_map.keys()) != set(r_map.keys()):
        missing_in_pred = sorted(set(r_map.keys()) - set(p_map.keys()))[:5]
        extra_in_pred = sorted(set(p_map.keys()) - set(r_map.keys()))[:5]
        raise ValueError(
            f"CROSS_TABLE_ID_MISMATCH: missing_in_pred={missing_in_pred} extra_in_pred={extra_in_pred}"
        )

    for key in sorted(p_map.keys()):
        pr, rr = p_map[key], r_map[key]
        py = parse_binary_label(pr.get(pred_y_col))
        ry = parse_binary_label(rr.get(ref_label_col))
        if py != ry:
            raise ValueError(f"CROSS_TABLE_LABEL_MISMATCH: {id_col}={key} pred={py} ref={ry}")
        if checked_group:
            pg = _cell_str(pr, pred_group_col)
            rg = _cell_str(rr, eff_ref_group)
            if not pg or not rg:
                raise ValueError(f"CROSS_TABLE_EMPTY_GROUP: empty group at {id_col}={key} pred='{pg}' ref='{rg}'")
            if pg != rg:
                raise ValueError(f"CROSS_TABLE_GROUP_MISMATCH: {id_col}={key} pred={pg} ref={rg}")
        if checked_fold:
            pf = _cell_str(pr, pred_fold_col)
            rf = _cell_str(rr, ref_fold_col)
            if not pf or not rf:
                raise ValueError(f"CROSS_TABLE_EMPTY_FOLD: empty fold at {id_col}={key} pred='{pf}' ref='{rf}'")
            if pf != rf:
                raise ValueError(f"CROSS_TABLE_FOLD_MISMATCH: {id_col}={key} pred={pf} ref={rf}")
        for col in extra_cols:
            pv = _cell_str(pr, col)
            rv = _cell_str(rr, col)
            if not pv or not rv:
                raise ValueError(f"CROSS_TABLE_EMPTY_EXTRA_COL: empty '{col}' at {id_col}={key} pred='{pv}' ref='{rv}'")
            if pv != rv:
                raise ValueError(f"CROSS_TABLE_EXTRA_COL_MISMATCH: col='{col}' {id_col}={key} pred={pv} ref={rv}")

    return {
        "verified": True,
        "reference_file": str(ref_path),
        "matched_rows": len(p_map),
        "checked_group": checked_group,
        "checked_fold": checked_fold,
        "checked_columns": checked_columns,
        "skipped_checks": skipped_checks,
    }


def cmd_permutation(args: argparse.Namespace) -> int:
    if not math.isfinite(args.alpha) or not (0.0 < args.alpha < 1.0):
        print(
            json.dumps({"command": "permutation", "status": "FAIL", "error": "INVALID_ALPHA: --alpha must be finite and strictly between 0 and 1."}),
            file=sys.stderr,
        )
        return 1
    if args.exact_limit < 1:
        print(
            json.dumps({"command": "permutation", "status": "FAIL", "error": "INVALID_EXACT_LIMIT: --exact-limit must be >= 1."}),
            file=sys.stderr,
        )
        return 1
    if not math.isfinite(args.threshold):
        print(
            json.dumps({"command": "permutation", "status": "FAIL", "error": "INVALID_THRESHOLD: --threshold must be finite."}),
            file=sys.stderr,
        )
        return 1
    if args.n_perms < 1:
        print(
            json.dumps({"command": "permutation", "status": "FAIL", "error": "INVALID_N_PERMS: --n-perms must be >= 1."}),
            file=sys.stderr,
        )
        return 1

    input_path = pathlib.Path(args.input_file).resolve()
    if not input_path.is_file():
        print(json.dumps({"command": "permutation", "status": "FAIL", "error": f"Input file not found: {input_path}"}), file=sys.stderr)
        return 1

    try:
        rows, cols = load_records(input_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}), file=sys.stderr)
        return 1

    if not rows:
        print(json.dumps({"status": "FAIL", "error": "Input file contains zero rows."}), file=sys.stderr)
        return 1

    eff_group_col = args.group_col or args.pred_group_col
    if args.group_col and args.pred_group_col and args.group_col != args.pred_group_col:
        print(
            json.dumps({"status": "FAIL", "error": "--group-col and --pred-group-col must match when both are provided."}),
            file=sys.stderr,
        )
        return 1

    if args.perm_mode == "auto":
        eff_perm_mode = "group" if eff_group_col else "row"
    else:
        eff_perm_mode = args.perm_mode

    warnings: list[str] = []
    if eff_group_col and args.perm_mode == "row":
        warnings.append("ROW_PERMUTATION_IGNORES_GROUP_COL")

    required = [args.y_col, args.score_col]
    if eff_group_col:
        required.append(eff_group_col)
    if args.block_col:
        required.append(args.block_col)
    missing = [c for c in required if c not in cols]
    if missing:
        print(json.dumps({"status": "FAIL", "error": f"Missing required column(s): {missing}"}), file=sys.stderr)
        return 1

    try:
        y_true = [parse_binary_label(r.get(args.y_col)) for r in rows]
        scores = [float(_cell_str(r, args.score_col)) for r in rows]
    except ValueError as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}), file=sys.stderr)
        return 1

    if any(math.isnan(s) or math.isinf(s) for s in scores):
        print(json.dumps({"status": "FAIL", "error": "Encountered NaN or Inf score value."}), file=sys.stderr)
        return 1

    cross_table_info: dict[str, Any] | None = None
    if args.reference_file:
        try:
            cross_table_info = verify_cross_table_alignment(
                rows,
                cols,
                reference_file=args.reference_file,
                id_col=args.id_col,
                pred_y_col=args.y_col,
                ref_label_col=args.ref_label_col,
                pred_group_col=eff_group_col,
                ref_group_col=args.ref_group_col,
                pred_fold_col=args.pred_fold_col,
                ref_fold_col=args.ref_fold_col,
                scores=scores,
                prob_bounds=bool(args.prob_bounds),
                skip_ref_group_check=bool(args.skip_ref_group_check),
                extra_check_cols=list(args.extra_check_cols or []),
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"status": "FAIL", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 1
    elif args.prob_bounds and any(s < 0.0 or s > 1.0 for s in scores):
        print(json.dumps({"status": "FAIL", "error": "Score outside [0.0, 1.0] with --prob-bounds."}), file=sys.stderr)
        return 1

    groups: list[str] | None = None
    if eff_group_col:
        groups = [_cell_str(r, eff_group_col) for r in rows]
        if any(not g for g in groups):
            print(json.dumps({"status": "FAIL", "error": f"Empty value in group column '{eff_group_col}'."}), file=sys.stderr)
            return 1

    blocks: list[str] | None = None
    if args.block_col:
        if eff_perm_mode != "group" or groups is None:
            print(json.dumps({"status": "FAIL", "error": "--block-col requires group permutation mode and --group-col."}), file=sys.stderr)
            return 1
        blocks = [_cell_str(r, args.block_col) for r in rows]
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

    if eff_perm_mode == "group" and groups is None:
        print(json.dumps({"status": "FAIL", "error": "--perm-mode group requires --group-col."}), file=sys.stderr)
        return 1

    design = _analyze_exchange_design(y_true, groups, blocks, eff_perm_mode)
    perm_granularity = design["perm_granularity"]
    movable_units = design["movable_units"]
    assignments = design["assignments"]
    floor: Fraction = design["floor"]

    if movable_units == 0 or assignments <= 1:
        err_out: dict[str, Any] = {
            "command": "permutation",
            "status": "INVALID_DESIGN",
            "significant": False,
            "perm_mode": eff_perm_mode,
            "perm_granularity": perm_granularity,
            "movable_units": movable_units,
            "theoretical_configurations": _concise_int(assignments),
            "p_two_sided": None,
            "null_mean": round(obs_auroc, 6),
            "null_std": 0.0,
            "obs_auroc": round(obs_auroc, 6),
            "error": "INVALID_PERMUTATION_DESIGN: zero movable exchange units under declared group/block constraints.",
        }
        if cross_table_info is not None:
            err_out["cross_table"] = cross_table_info
        print(json.dumps(err_out, ensure_ascii=False), file=sys.stderr)
        return 1

    exact_floor_float = _format_floor_float(floor)
    exact_floor_log10 = round(math.log10(floor.numerator) - math.log10(floor.denominator), 6)
    exact_floor_fraction = f"{floor.numerator}/{floor.denominator}" if floor.denominator.bit_length() <= 160 else None
    p_below_alpha_possible = floor < Fraction(str(args.alpha))
    if not p_below_alpha_possible:
        warnings.append("EXACT_P_FLOOR_AT_OR_ABOVE_ALPHA")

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

    exact_res: dict[str, Any] | None = None
    if args.p_mode in ("auto", "exact"):
        exact_res = _exact_fixed_score_p(
            y_true,
            scores,
            groups,
            blocks,
            eff_perm_mode,
            exact_limit=args.exact_limit,
        )
        if exact_res is None:
            if args.p_mode == "exact":
                err_exact = {
                    "command": "permutation",
                    "status": "EXACT_UNAVAILABLE",
                    "error": (
                        f"EXACT_LIMIT_EXCEEDED: exact fixed-score p-value could not be computed "
                        f"within --exact-limit={args.exact_limit}."
                    ),
                    "theoretical_configurations": _concise_int(assignments),
                    "exact_limit": args.exact_limit,
                }
                print(json.dumps(err_exact, ensure_ascii=False), file=sys.stderr)
                return 1
            warnings.append("EXACT_LIMIT_EXCEEDED_USED_MONTE_CARLO")

    sampled_p_two_sided: float | None = None
    p_two_sided_fraction: str | None = None
    monte_carlo_resolution = 1.0 / (args.n_perms + 1.0)
    if exact_res is not None and exact_res["method"] == "exact_enumerated":
        p_method = "exact_enumerated"
        null_summary_method = "exact_enumerated"
        p_two_sided = exact_res["p_two_sided"]
        p_frac = Fraction(exact_res["extreme"], exact_res["configs"])
        p_two_sided_fraction = f"{p_frac.numerator}/{p_frac.denominator}" if p_frac.denominator.bit_length() <= 160 else None
        null_aurocs = exact_res["null_aurocs"]
        null_sorted = sorted(null_aurocs)
        null_mean, null_std = mean_std(null_aurocs)
        unique_configs: int | None = exact_res["configs"]
        unchanged_count = 1
        extreme_out = exact_res["extreme"]
    else:
        rng = random.Random(args.seed)
        null_aurocs = []
        obs_dev = abs(obs_auroc - 0.5)
        extreme_count = 0
        seen_configs: set[tuple[int, ...]] = set()
        y_orig_tuple = tuple(y_true)
        unchanged_count = 0
        track_configs = len(y_true) <= 4096

        for _ in range(args.n_perms):
            yp = _permute_labels(y_true, groups, blocks, eff_perm_mode, rng)
            if track_configs:
                t_yp = tuple(yp)
                seen_configs.add(t_yp)
                if t_yp == y_orig_tuple:
                    unchanged_count += 1
            elif yp == y_true:
                unchanged_count += 1
            pa = compute_auroc(yp, scores)
            null_aurocs.append(pa)
            if abs(pa - 0.5) >= obs_dev - 1e-12:
                extreme_count += 1

        sampled_p_two_sided = (1.0 + extreme_count) / (args.n_perms + 1.0)
        null_summary_method = "monte_carlo"
        null_sorted = sorted(null_aurocs)
        null_mean, null_std = mean_std(null_aurocs)
        unique_configs = len(seen_configs) if track_configs else None
        if exact_res is not None and exact_res["method"] == "exact_paired_dp":
            p_method = "exact_paired_dp"
            p_two_sided = exact_res["p_two_sided"]
            p_frac = Fraction(exact_res["extreme"], exact_res["configs"])
            p_two_sided_fraction = f"{p_frac.numerator}/{p_frac.denominator}" if p_frac.denominator.bit_length() <= 160 else None
            extreme_out = exact_res["extreme"]
        else:
            p_method = "monte_carlo"
            p_two_sided = sampled_p_two_sided
            if not p_below_alpha_possible:
                if exact_floor_float is not None and p_two_sided < exact_floor_float:
                    p_two_sided = exact_floor_float
                if sampled_p_two_sided < args.alpha:
                    warnings.append("SAMPLED_P_CONFLICTS_WITH_EXACT_FLOOR")
            if monte_carlo_resolution > args.alpha:
                warnings.append("MONTE_CARLO_RESOLUTION_ABOVE_ALPHA")
            extreme_out = extreme_count

    significant = bool(p_two_sided < args.alpha) and (p_below_alpha_possible if p_method == "monte_carlo" else True)
    direction = "positive" if obs_auroc > 0.5 else ("inverse" if obs_auroc < 0.5 else "neutral")
    if not significant:
        status = "NOT_SIGNIFICANT"
    elif obs_auroc > 0.5:
        status = "PASS"
    elif obs_auroc < 0.5:
        status = "SIGNIFICANT_INVERSE"
    else:
        status = "NOT_SIGNIFICANT"

    out: dict[str, Any] = {
        "command": "permutation",
        "status": status,
        "significant": significant,
        "direction": direction,
        "evaluation_mode": "fixed_predictions",
        "p_method": p_method,
        "n_samples": len(y_true),
        "n_pos": sum(y_true),
        "n_neg": len(y_true) - sum(y_true),
        "perm_mode": eff_perm_mode,
        "perm_granularity": perm_granularity,
        "block_col": args.block_col or None,
        "movable_units": movable_units,
        "theoretical_configurations": _concise_int(assignments),
        "exact_p_lower_bound": exact_floor_float,
        "exact_p_lower_bound_fraction": exact_floor_fraction,
        "exact_p_lower_bound_log10": exact_floor_log10,
        "p_below_alpha_possible": p_below_alpha_possible,
        "unique_sampled_configurations": unique_configs,
        "unchanged_perm_count": unchanged_count,
        "extreme_count": extreme_out if (isinstance(extreme_out, int) and extreme_out.bit_length() <= 160) else None,
        "n_perms": args.n_perms,
        "monte_carlo_resolution": monte_carlo_resolution,
        "seed": args.seed,
        "alpha": args.alpha,
        "threshold": args.threshold,
        "obs_auroc": round(obs_auroc, 6),
        "auroc_delta_from_chance": round(obs_auroc - 0.5, 6),
        "macro_f1": round(macro_f1, 6),
        "group_macro_f1": round(group_macro_f1, 6) if group_macro_f1 is not None else None,
        "p_two_sided": p_two_sided if p_method != "monte_carlo" else round(p_two_sided, 6),
        "p_two_sided_fraction": p_two_sided_fraction,
        "sampled_p_two_sided": round(sampled_p_two_sided, 6) if sampled_p_two_sided is not None else None,
        "null_summary_method": null_summary_method,
        "null_summary_n": len(null_aurocs),
        "null_mean": round(null_mean, 6),
        "null_std": round(null_std, 6),
        "null_q025": round(quantile_linear(null_sorted, 0.025), 6),
        "null_q975": round(quantile_linear(null_sorted, 0.975), 6),
        "warnings": warnings,
        "interpretation_note": (
            "Permutes labels against fixed prediction scores; tests score-label alignment in either "
            "direction, not full-pipeline refit significance (run refit label-shuffle / "
            "permutation_test_score for pipeline claims and check fold sign flips on inverse results)."
        ),
    }
    if cross_table_info is not None:
        out["cross_table"] = cross_table_info
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    """Paired same-fold comparison between candidate and baseline prediction tables."""
    if not math.isfinite(args.threshold):
        print(
            json.dumps({"command": "compare", "status": "FAIL", "error": "INVALID_THRESHOLD: --threshold must be finite."}),
            file=sys.stderr,
        )
        return 1
    cand_path = pathlib.Path(args.candidate_file).resolve()
    base_path = pathlib.Path(args.baseline_file).resolve()
    for label, pth in (("candidate", cand_path), ("baseline", base_path)):
        if not pth.is_file():
            print(json.dumps({"status": "FAIL", "error": f"{label} file not found: {pth}"}), file=sys.stderr)
            return 1

    try:
        cand_rows, cand_cols = load_records(cand_path)
        base_rows, base_cols = load_records(base_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}), file=sys.stderr)
        return 1

    if not cand_rows or not base_rows:
        print(json.dumps({"status": "FAIL", "error": "Candidate and baseline files must be non-empty."}), file=sys.stderr)
        return 1

    req_cand = [args.id_col, args.y_col, args.score_col]
    req_base = [args.id_col, args.y_col, args.baseline_score_col]
    if args.fold_col:
        req_cand.append(args.fold_col)
        req_base.append(args.fold_col)
    if args.group_col:
        req_cand.append(args.group_col)
        req_base.append(args.group_col)

    miss_c = [c for c in req_cand if c not in cand_cols]
    miss_b = [c for c in req_base if c not in base_cols]
    if miss_c:
        print(json.dumps({"status": "FAIL", "error": f"Missing candidate column(s): {miss_c}"}), file=sys.stderr)
        return 1
    if miss_b:
        print(json.dumps({"status": "FAIL", "error": f"Missing baseline column(s): {miss_b}"}), file=sys.stderr)
        return 1

    def _index_unique(rows: list[dict[str, Any]], tag: str) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for idx, r in enumerate(rows, start=1):
            key = _cell_str(r, args.id_col)
            if not key:
                raise ValueError(f"COMPARE_EMPTY_ID: empty '{args.id_col}' in {tag} row {idx}.")
            if key in out:
                raise ValueError(f"COMPARE_DUPLICATE_ID: duplicate '{args.id_col}={key}' in {tag}.")
            out[key] = r
        return out

    try:
        c_map = _index_unique(cand_rows, "candidate")
        b_map = _index_unique(base_rows, "baseline")
        if set(c_map.keys()) != set(b_map.keys()):
            raise ValueError("COMPARE_ID_MISMATCH: candidate and baseline ID sets differ.")

        y_true: list[int] = []
        s_cand: list[float] = []
        s_base: list[float] = []
        folds: list[str] = []
        groups: list[str] = []

        for key in sorted(c_map.keys()):
            cr, br = c_map[key], b_map[key]
            yc = parse_binary_label(cr.get(args.y_col))
            yb = parse_binary_label(br.get(args.y_col))
            if yc != yb:
                raise ValueError(f"COMPARE_LABEL_MISMATCH at {args.id_col}={key}: cand={yc} base={yb}")
            sc = float(_cell_str(cr, args.score_col))
            sb = float(_cell_str(br, args.baseline_score_col))
            if not (math.isfinite(sc) and math.isfinite(sb)):
                raise ValueError(f"COMPARE_NONFINITE_SCORE at {args.id_col}={key}.")
            if args.group_col:
                gc = _cell_str(cr, args.group_col)
                gb = _cell_str(br, args.group_col)
                if not gc or not gb:
                    raise ValueError(f"COMPARE_EMPTY_GROUP at {args.id_col}={key}.")
                if gc != gb:
                    raise ValueError(f"COMPARE_GROUP_MISMATCH at {args.id_col}={key}: cand={gc} base={gb}")
                groups.append(gc)
            if args.fold_col:
                fc = _cell_str(cr, args.fold_col)
                fb = _cell_str(br, args.fold_col)
                if not fc or not fb:
                    raise ValueError(f"COMPARE_EMPTY_FOLD at {args.id_col}={key}.")
                if fc != fb:
                    raise ValueError(f"COMPARE_FOLD_MISMATCH at {args.id_col}={key}: cand={fc} base={fb}")
                folds.append(fc)
            y_true.append(yc)
            s_cand.append(sc)
            s_base.append(sb)

        cand_auc = compute_auroc(y_true, s_cand)
        base_auc = compute_auroc(y_true, s_base)
    except ValueError as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    cand_f1 = compute_macro_f1(y_true, [1 if s >= args.threshold else 0 for s in s_cand])
    base_f1 = compute_macro_f1(y_true, [1 if s >= args.threshold else 0 for s in s_base])
    delta_auc = cand_auc - base_auc
    delta_f1 = cand_f1 - base_f1

    warnings: list[str] = []
    if (delta_auc > 1e-12 and delta_f1 < -1e-12) or (delta_auc < -1e-12 and delta_f1 > 1e-12):
        warnings.append("METRIC_DIRECTION_CONFLICT")

    # Threshold record-level transition counts
    rec_changes: dict[str, dict[str, int]] = {
        "0": {"both_correct": 0, "gained": 0, "lost": 0, "both_wrong": 0},
        "1": {"both_correct": 0, "gained": 0, "lost": 0, "both_wrong": 0},
    }
    for yt, sb, sc in zip(y_true, s_base, s_cand):
        b_ok = int(sb >= args.threshold) == yt
        c_ok = int(sc >= args.threshold) == yt
        slot = ("both_correct" if c_ok else "lost") if b_ok else ("gained" if c_ok else "both_wrong")
        rec_changes[str(yt)][slot] += 1
    net_gained = sum(v["gained"] - v["lost"] for v in rec_changes.values())

    fold_deltas: list[dict[str, Any]] = []
    wins = ties = losses = 0
    valid_auroc_folds = 0
    skipped_folds = 0
    valid_fold_da: list[float] = []
    within_fold_pairs = 0
    within_fold_weighted_sum = 0.0
    n_pos_total = sum(y_true)
    total_pairs = n_pos_total * (len(y_true) - n_pos_total)
    eval_split_type = "pooled_unsplit"

    if args.fold_col:
        by_fold: dict[str, list[int]] = collections.defaultdict(list)
        for idx, fk in enumerate(folds):
            by_fold[fk].append(idx)
        eval_split_type = "single_holdout" if len(by_fold) == 1 else "multi_fold_oof"
        for fk in sorted(by_fold.keys()):
            idxs = by_fold[fk]
            fy = [y_true[i] for i in idxs]
            if len(set(fy)) < 2:
                skipped_folds += 1
                fold_deltas.append({"fold": fk, "n": len(idxs), "skipped": "SINGLE_CLASS_FOLD"})
                continue
            valid_auroc_folds += 1
            fc_auc = compute_auroc(fy, [s_cand[i] for i in idxs])
            fb_auc = compute_auroc(fy, [s_base[i] for i in idxs])
            d_auc = fc_auc - fb_auc
            valid_fold_da.append(d_auc)
            fp_cnt = sum(fy)
            pairs_k = fp_cnt * (len(fy) - fp_cnt)
            within_fold_pairs += pairs_k
            within_fold_weighted_sum += pairs_k * d_auc
            if d_auc > 1e-12:
                wins += 1
            elif d_auc < -1e-12:
                losses += 1
            else:
                ties += 1
            fold_deltas.append(
                {
                    "fold": fk,
                    "n": len(idxs),
                    "candidate_auroc": round(fc_auc, 6),
                    "baseline_auroc": round(fb_auc, 6),
                    "delta_auroc": round(d_auc, 6),
                }
            )
        if valid_auroc_folds == 0:
            warnings.append("NO_VALID_WITHIN_FOLD_AUROC")
        elif skipped_folds > 0:
            warnings.append("PARTIAL_SINGLE_CLASS_FOLDS_SKIPPED")

    delta_fold_mean = (sum(valid_fold_da) / len(valid_fold_da)) if valid_fold_da else None
    delta_within_weighted = (within_fold_weighted_sum / within_fold_pairs) if within_fold_pairs > 0 else None
    if delta_fold_mean is not None and valid_auroc_folds >= 2:
        if (delta_auc > 1e-12 and delta_fold_mean < -1e-12) or (delta_auc < -1e-12 and delta_fold_mean > 1e-12):
            warnings.append("POOLED_VS_FOLD_CONFLICT")

    # Optional within-subject paired ranking summary when each group has exactly one 0 and one 1 in the same fold
    paired_summary: dict[str, Any] | None = None
    if args.group_col:
        by_grp: dict[str, dict[int, tuple[str, float, float]]] = collections.defaultdict(dict)
        pair_ok = True
        for i, g in enumerate(groups):
            yt = y_true[i]
            if yt in by_grp[g]:
                pair_ok = False
                break
            by_grp[g][yt] = (folds[i] if args.fold_col else "", s_base[i], s_cand[i])
        if pair_ok and by_grp and all(set(v.keys()) == {0, 1} and v[0][0] == v[1][0] for v in by_grp.values()):
            def _grade(d: float) -> str:
                return "win" if d > 0 else ("loss" if d < 0 else "tie")
            order = ("win", "tie", "loss")
            grid = {u: {v: 0 for v in order} for u in order}
            for mp in by_grp.values():
                _, b0, c0 = mp[0]
                _, b1, c1 = mp[1]
                grid[_grade(b1 - b0)][_grade(c1 - c0)] += 1
            base_wins = sum(grid["win"].values())
            cand_wins = sum(r["win"] for r in grid.values())
            paired_summary = {
                "people": len(by_grp),
                "strict_wins_baseline": base_wins,
                "strict_wins_candidate": cand_wins,
                "extra_strict_wins": cand_wins - base_wins,
                "changed_pair_order": sum(sum(r.values()) - r[k] for k, r in grid.items()),
                "transition_matrix": grid,
            }

    factors = [f.strip() for f in (args.changed_factors or []) if f.strip()]
    required_ablations: list[str] = []
    if len(factors) == 0:
        attribution_status = "UNDECLARED_FACTORS"
    elif len(factors) == 1:
        attribution_status = "SINGLE_FACTOR"
    else:
        attribution_status = "CONFOUNDED_MULTI_FACTOR"
        warnings.append("MULTI_FACTOR_CHANGE_REQUIRES_ABLATION")
        for f in factors:
            required_ablations.append(f"baseline + {f}")
            required_ablations.append(f"candidate - {f}")

    out: dict[str, Any] = {
        "command": "compare",
        "status": "PASS",
        "matched_rows": len(y_true),
        "evaluation_split_type": eval_split_type,
        "threshold": args.threshold,
        "candidate": {"file": str(cand_path), "auroc": round(cand_auc, 6), "macro_f1": round(cand_f1, 6)},
        "baseline": {"file": str(base_path), "auroc": round(base_auc, 6), "macro_f1": round(base_f1, 6)},
        "delta_auroc": round(delta_auc, 6),
        "delta_macro_f1": round(delta_f1, 6),
        "delta_fold_mean_auroc": round(delta_fold_mean, 6) if delta_fold_mean is not None else None,
        "delta_within_fold_pair_weighted_auroc": round(delta_within_weighted, 6) if delta_within_weighted is not None else None,
        "within_fold_pairs": within_fold_pairs if args.fold_col else None,
        "total_pairs": total_pairs,
        "valid_auroc_folds": valid_auroc_folds if args.fold_col else None,
        "skipped_single_class_folds": skipped_folds if args.fold_col else None,
        "fold_auroc_wins": wins if args.fold_col else None,
        "fold_auroc_ties": ties if args.fold_col else None,
        "fold_auroc_losses": losses if args.fold_col else None,
        "fold_deltas": fold_deltas,
        "threshold_record_changes": {**rec_changes, "net_gained_records": net_gained},
        "paired_subject_ranking": paired_summary,
        "changed_factors": factors,
        "attribution_status": attribution_status,
        "required_ablations": required_ablations,
        "warnings": warnings,
    }
    print(json.dumps(out, ensure_ascii=False))
    return 0


def _within_fold_pair_weighted_auroc(y_true: list[int], folds: list[Any], scores: list[float]) -> float:
    if len(scores) != len(y_true) or not all(math.isfinite(float(v)) for v in scores):
        raise ValueError("INVALID_SCORE: scores must match y_true length and be finite.")
    by_fold: dict[Any, list[int]] = collections.defaultdict(list)
    for i, fk in enumerate(folds):
        by_fold[fk].append(i)
    num = 0.0
    den = 0
    for idxs in by_fold.values():
        fy = [y_true[i] for i in idxs]
        n_pos = sum(fy)
        n_neg = len(fy) - n_pos
        if n_pos == 0 or n_neg == 0:
            continue
        pairs_k = n_pos * n_neg
        num += compute_auroc(fy, [scores[i] for i in idxs]) * pairs_k
        den += pairs_k
    if den == 0:
        raise ValueError("NO_VALID_WITHIN_FOLD_PAIRS: no fold contains both classes 0 and 1.")
    return num / den


def _exact_auroc_fraction(y_true: list[int], scores: list[float]) -> Fraction:
    """Exact tie-aware Mann-Whitney AUROC as Fraction (eliminates floating-point tie bias)."""
    n = len(y_true)
    n_pos = sum(1 for y in y_true if y == 1)
    n_neg = n - n_pos
    if n_pos == 0 or n_neg == 0:
        raise ValueError("AUROC requires both class 0 and class 1 to be present.")
    ranks = _ranks2(scores)
    r_sum2 = sum(r for r, y in zip(ranks, y_true) if y == 1)
    u2 = r_sum2 - n_pos * (n_pos + 1)
    return Fraction(u2, 2 * n_pos * n_neg)


def _select_winner_exact(
    y_true: list[int],
    cand_scores: list[list[float]],
    tail: str,
) -> tuple[int, list[Fraction], list[float]]:
    """Select winning candidate index using exact Fraction objective; ties break by earliest index."""
    half = Fraction(1, 2)
    aucs_frac = [_exact_auroc_fraction(y_true, sc) for sc in cand_scores]
    if tail == "right":
        objs = aucs_frac
    else:
        objs = [abs(af - half) for af in aucs_frac]
    best_obj = max(objs)
    winner_idx = next(idx for idx, obj in enumerate(objs) if obj == best_obj)
    return winner_idx, objs, [float(af) for af in aucs_frac]


def _normalize_id_token(raw: Any, label: str) -> str:
    if raw is None or isinstance(raw, bool):
        raise ValueError(f"EMPTY_OR_INVALID_{label}: {label} cannot be null or boolean.")
    if isinstance(raw, float) and not math.isfinite(raw):
        raise ValueError(f"NONFINITE_{label}: {label} cannot be NaN or Inf.")
    s = str(raw).strip()
    if not s:
        raise ValueError(f"EMPTY_OR_INVALID_{label}: {label} cannot be empty.")
    return s


def _normalize_score_list(raw_scores: Any, expected_len: int, err_prefix: str) -> list[float]:
    if not isinstance(raw_scores, (list, tuple)) or len(raw_scores) != expected_len:
        raise ValueError(f"{err_prefix}: returned invalid length.")
    out: list[float] = []
    for v in raw_scores:
        if v is None or isinstance(v, bool):
            raise ValueError(f"{err_prefix}: score cannot be null or boolean.")
        try:
            fv = float(v)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{err_prefix}: non-numeric score '{v}'.") from exc
        if not math.isfinite(fv):
            raise ValueError(f"{err_prefix}: non-finite score '{v}'.")
        out.append(fv)
    return out


def replay_nested_selection(
    candidates: dict[str, list[Any]],
    y_true: list[int],
    groups: list[Any],
    folds: list[Any],
    oof_fn: Any,
) -> dict[str, dict[str, Any]]:
    """Replay strict inner-fold candidate selection without exposing outer-fold rows or labels."""
    if not isinstance(candidates, dict) or len(candidates) < 2:
        raise ValueError("INVALID_CANDIDATES: provide a mapping of >= 2 candidates aligned with y_true.")
    if not y_true or len(y_true) != len(groups) or len(y_true) != len(folds):
        raise ValueError("INVALID_ALIGNMENT: y_true, groups, and folds must be non-empty and equal length.")
    if any(isinstance(v, bool) or v not in (0, 1) for v in y_true):
        raise ValueError("INVALID_LABELS: y_true must contain only integer 0/1 values (no booleans).")
    norm_y = [int(v) for v in y_true]
    if set(norm_y) != {0, 1}:
        raise ValueError("INVALID_LABELS: y_true must contain both class 0 and class 1.")

    norm_groups = [_normalize_id_token(g, "GROUP") for g in groups]
    norm_folds = [_normalize_id_token(fk, "FOLD") for fk in folds]
    group_to_fold: dict[str, str] = {}
    for g, fk in zip(norm_groups, norm_folds):
        if group_to_fold.setdefault(g, fk) != fk:
            raise ValueError(f"GROUP_LEAKAGE: group '{g}' spans multiple folds.")

    parts = sorted(set(norm_folds))
    if len(parts) < 3:
        raise ValueError("INSUFFICIENT_FOLDS: nested selection replay requires at least 3 distinct folds.")

    names: list[str] = []
    seen_names: set[str] = set()
    for raw_name, seq in candidates.items():
        if not isinstance(raw_name, str) or not raw_name.strip() or "," in raw_name:
            raise ValueError(f"INVALID_CANDIDATE_NAME: '{raw_name}' must be non-empty and must not contain commas.")
        cname = raw_name.strip()
        if cname in seen_names:
            raise ValueError(f"INVALID_CANDIDATE_NAME: duplicate candidate name '{cname}'.")
        seen_names.add(cname)
        if not isinstance(seq, (list, tuple)) or len(seq) != len(norm_y):
            raise ValueError(f"INVALID_CANDIDATES: candidate '{cname}' length does not match y_true.")
        names.append(cname)

    for fk in parts:
        if {norm_y[i] for i, pf in enumerate(norm_folds) if pf == fk} != {0, 1}:
            raise ValueError(f"SINGLE_CLASS_FOLD: fold '{fk}' must contain both classes 0 and 1.")

    modes = ("pooled", "same")
    decisions: dict[str, list[str]] = {m: [] for m in modes}

    def _metrics(ys: list[int], fs: list[str], raw_zs: Any) -> dict[str, float]:
        zf = _normalize_score_list(raw_zs, len(ys), "INVALID_OOF_SCORES")
        return {
            "pooled": compute_auroc(ys, zf),
            "same": _within_fold_pair_weighted_auroc(ys, fs, zf),
        }

    def _choose(metric_map: dict[str, dict[str, float]], key: str) -> str:
        mx = max(v[key] for v in metric_map.values())
        return next(name for name in names if mx - metric_map[name][key] <= 1e-12)

    raw_cand_list = list(candidates.values())
    cand_by_name = dict(zip(names, raw_cand_list))

    # Inner selection never accesses outer-fold rows or labels.
    for part in parts:
        fit = [i for i in range(len(norm_y)) if norm_folds[i] != part]
        fit_y = [norm_y[i] for i in fit]
        fit_f = [norm_folds[i] for i in fit]
        inner: dict[str, dict[str, float]] = {}
        for name in names:
            cand_seq = cand_by_name[name]
            s_in = oof_fn([cand_seq[i] for i in fit], fit_y, fit_f)
            inner[name] = _metrics(fit_y, fit_f, s_in)
        for m in modes:
            decisions[m].append(_choose(inner, m))

    outer_scores: dict[str, list[float]] = {
        name: _normalize_score_list(oof_fn(cand_by_name[name], norm_y, norm_folds), len(norm_y), "INVALID_OOF_SCORES")
        for name in names
    }
    outer_metrics = {name: _metrics(norm_y, norm_folds, outer_scores[name]) for name in names}
    result: dict[str, dict[str, Any]] = {}
    for m in modes:
        choice_by_fold = dict(zip(parts, decisions[m]))
        assigned = [outer_scores[choice_by_fold[norm_folds[i]]][i] for i in range(len(norm_y))]
        nested_val = _metrics(norm_y, norm_folds, assigned)[m]
        naive_name = _choose(outer_metrics, m)
        posthoc_val = outer_metrics[naive_name][m]
        baseline_val = outer_metrics[names[0]][m]
        entry: dict[str, Any] = {
            "baseline": baseline_val,
            "posthoc": posthoc_val,
            "nested": nested_val,
            "posthoc_model": naive_name,
            "apparent_gain": posthoc_val - baseline_val,
            "nested_gain": nested_val - baseline_val,
            "posthoc_minus_nested": posthoc_val - nested_val,
            "choices": ",".join(decisions[m]),
            "choice_list": list(decisions[m]),
            "choices_by_fold": choice_by_fold,
        }
        for name in names:
            entry[f"fixed_{name}"] = outer_metrics[name][m]
        result[m] = entry
    return result


def cmd_selection_check(args: argparse.Namespace) -> int:
    """Test post-hoc winner optimism via max-statistic label permutation and optional OOF replay."""
    if not math.isfinite(args.alpha) or not (0.0 < args.alpha < 1.0):
        print(
            json.dumps({"command": "selection-check", "status": "FAIL", "error": "INVALID_ALPHA: --alpha must be finite and strictly between 0 and 1."}),
            file=sys.stderr,
        )
        return 1
    if args.n_perms < 1:
        print(
            json.dumps({"command": "selection-check", "status": "FAIL", "error": "INVALID_N_PERMS: --n-perms must be >= 1."}),
            file=sys.stderr,
        )
        return 1

    cand_files = list(args.candidate_files or [])
    if bool(args.input_file) == bool(cand_files):
        print(
            json.dumps({"command": "selection-check", "status": "FAIL", "error": "Provide either positional input_file (wide table) or --candidate-files (2+ prediction files), not both."}),
            file=sys.stderr,
        )
        return 1

    cand_names: list[str] = []
    cand_scores: list[list[float]] = []
    y_true: list[int] = []
    groups: list[str] | None = None
    blocks: list[str] | None = None
    folds: list[str] | None = None
    eff_group_col = args.group_col
    reserved_cols = {c for c in (args.id_col, args.y_col, eff_group_col, args.block_col, args.fold_col) if c}

    try:
        if cand_files:
            if len(cand_files) < 2:
                raise ValueError("SELECTION_INSUFFICIENT_CANDIDATES: --candidate-files requires at least 2 files.")
            if not args.id_col:
                raise ValueError("SELECTION_MISSING_ID_COL: --candidate-files requires --id-col.")
            if args.score_col in reserved_cols:
                raise ValueError(
                    f"SELECTION_TARGET_COLUMN_AS_SCORE: --score-col '{args.score_col}' overlaps label/structural column."
                )
            ref_map: dict[str, dict[str, Any]] | None = None
            ref_keys: list[str] = []
            seen_cnames: set[str] = set()
            seen_paths: set[pathlib.Path] = set()
            for cf_str in cand_files:
                cp = pathlib.Path(cf_str).resolve()
                if cp in seen_paths:
                    raise ValueError(f"SELECTION_DUPLICATE_CANDIDATE_FILE: duplicate file '{cp.name}'.")
                seen_paths.add(cp)
                if not cp.is_file():
                    raise ValueError(f"Candidate file not found: {cp}")
                rows, cols = load_records(cp)
                if not rows:
                    raise ValueError(f"Candidate file contains zero rows: {cp}")
                req = [args.id_col, args.y_col, args.score_col]
                if eff_group_col:
                    req.append(eff_group_col)
                if args.block_col:
                    req.append(args.block_col)
                if args.fold_col:
                    req.append(args.fold_col)
                miss = [c for c in req if c not in cols]
                if miss:
                    raise ValueError(f"Missing column(s) {miss} in {cp.name}.")
                cur_map: dict[str, dict[str, Any]] = {}
                for idx, r in enumerate(rows, start=1):
                    key = _cell_str(r, args.id_col)
                    if not key:
                        raise ValueError(f"SELECTION_EMPTY_ID: empty '{args.id_col}' in {cp.name} row {idx}.")
                    if key in cur_map:
                        raise ValueError(f"SELECTION_DUPLICATE_ID: duplicate '{args.id_col}={key}' in {cp.name}.")
                    cur_map[key] = r
                if ref_map is None:
                    ref_map = cur_map
                    ref_keys = sorted(cur_map.keys())
                    y_true = [parse_binary_label(cur_map[k].get(args.y_col)) for k in ref_keys]
                    if eff_group_col:
                        groups = [_cell_str(cur_map[k], eff_group_col) for k in ref_keys]
                        if any(not g for g in groups):
                            raise ValueError(f"SELECTION_EMPTY_GROUP: empty '{eff_group_col}' in {cp.name}.")
                    if args.block_col:
                        blocks = [_cell_str(cur_map[k], args.block_col) for k in ref_keys]
                        if any(not b for b in blocks):
                            raise ValueError(f"SELECTION_EMPTY_BLOCK: empty '{args.block_col}' in {cp.name}.")
                    if args.fold_col:
                        folds = [_cell_str(cur_map[k], args.fold_col) for k in ref_keys]
                        if any(not f for f in folds):
                            raise ValueError(f"SELECTION_EMPTY_FOLD: empty '{args.fold_col}' in {cp.name}.")
                else:
                    if set(cur_map.keys()) != set(ref_keys):
                        raise ValueError(f"SELECTION_ID_MISMATCH: ID sets differ in {cp.name}.")
                    for i, k in enumerate(ref_keys):
                        if parse_binary_label(cur_map[k].get(args.y_col)) != y_true[i]:
                            raise ValueError(f"SELECTION_LABEL_MISMATCH at {args.id_col}={k} in {cp.name}.")
                        if groups is not None and _cell_str(cur_map[k], eff_group_col) != groups[i]:
                            raise ValueError(f"SELECTION_GROUP_MISMATCH at {args.id_col}={k} in {cp.name}.")
                        if blocks is not None and _cell_str(cur_map[k], args.block_col) != blocks[i]:
                            raise ValueError(f"SELECTION_BLOCK_MISMATCH at {args.id_col}={k} in {cp.name}.")
                        if folds is not None and _cell_str(cur_map[k], args.fold_col) != folds[i]:
                            raise ValueError(f"SELECTION_FOLD_MISMATCH at {args.id_col}={k} in {cp.name}.")
                sc = [float(_cell_str(cur_map[k], args.score_col)) for k in ref_keys]
                if not all(math.isfinite(v) for v in sc):
                    raise ValueError(f"SELECTION_NONFINITE_SCORE in {cp.name}.")
                cname = cp.stem
                if cname in seen_cnames:
                    cname = f"{cname}_{len(seen_cnames)}"
                seen_cnames.add(cname)
                cand_names.append(cname)
                cand_scores.append(sc)
        else:
            ip = pathlib.Path(args.input_file).resolve()
            if not ip.is_file():
                raise ValueError(f"Input file not found: {ip}")
            rows, cols = load_records(ip)
            if not rows:
                raise ValueError("Input file contains zero rows.")
            if args.score_cols:
                cand_names = [c for c in args.score_cols if c]
                if len(set(cand_names)) != len(cand_names):
                    raise ValueError("SELECTION_DUPLICATE_SCORE_COL: duplicate column name(s) in --score-cols.")
                bad_overlap = sorted(set(cand_names) & reserved_cols)
                if bad_overlap:
                    raise ValueError(
                        f"SELECTION_TARGET_COLUMN_AS_SCORE: score column(s) {bad_overlap} overlap label/structural columns."
                    )
            elif args.score_prefix:
                raw_matched = [c for c in cols if c.startswith(args.score_prefix)]
                bad_overlap = sorted(set(raw_matched) & reserved_cols)
                if bad_overlap:
                    raise ValueError(
                        f"SELECTION_TARGET_COLUMN_AS_SCORE: --score-prefix '{args.score_prefix}' matched "
                        f"label/structural column(s) {bad_overlap}; rename candidate prefix or pass explicit --score-cols."
                    )
                cand_names = raw_matched
            else:
                raise ValueError("Wide table mode requires --score-cols or --score-prefix.")
            if len(cand_names) < 2:
                raise ValueError(f"SELECTION_INSUFFICIENT_CANDIDATES: expected >= 2 candidate columns, got {len(cand_names)}.")
            req = [args.y_col, *cand_names]
            if eff_group_col:
                req.append(eff_group_col)
            if args.block_col:
                req.append(args.block_col)
            if args.fold_col:
                req.append(args.fold_col)
            miss = [c for c in req if c not in cols]
            if miss:
                raise ValueError(f"Missing required column(s): {miss}")
            y_true = [parse_binary_label(r.get(args.y_col)) for r in rows]
            if eff_group_col:
                groups = [_cell_str(r, eff_group_col) for r in rows]
                if any(not g for g in groups):
                    raise ValueError(f"SELECTION_EMPTY_GROUP: empty '{eff_group_col}'.")
            if args.block_col:
                blocks = [_cell_str(r, args.block_col) for r in rows]
                if any(not b for b in blocks):
                    raise ValueError(f"SELECTION_EMPTY_BLOCK: empty '{args.block_col}'.")
            if args.fold_col:
                folds = [_cell_str(r, args.fold_col) for r in rows]
                if any(not f for f in folds):
                    raise ValueError(f"SELECTION_EMPTY_FOLD: empty '{args.fold_col}'.")
            for cname in cand_names:
                sc = [float(_cell_str(r, cname)) for r in rows]
                if not all(math.isfinite(v) for v in sc):
                    raise ValueError(f"SELECTION_NONFINITE_SCORE in column '{cname}'.")
                cand_scores.append(sc)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"command": "selection-check", "status": "FAIL", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    if set(y_true) != {0, 1}:
        print(json.dumps({"command": "selection-check", "status": "FAIL", "error": "y_true must contain both class 0 and class 1."}), file=sys.stderr)
        return 1

    warnings: list[str] = []
    if folds is not None and groups is not None:
        g2f: dict[str, set[str]] = collections.defaultdict(set)
        for g, fk in zip(groups, folds):
            g2f[g].add(fk)
        leaked_groups = sorted(g for g, fs in g2f.items() if len(fs) > 1)
        if leaked_groups:
            if not args.allow_cross_fold_groups:
                print(
                    json.dumps(
                        {
                            "command": "selection-check",
                            "status": "FAIL",
                            "error": (
                                f"SELECTION_GROUP_FOLD_LEAKAGE: {len(leaked_groups)} group(s) span multiple folds "
                                f"(e.g. {leaked_groups[:5]}); pass --allow-cross-fold-groups only if intentional."
                            ),
                        },
                        ensure_ascii=False,
                    ),
                    file=sys.stderr,
                )
                return 1
            warnings.append("CROSS_FOLD_GROUPS_ALLOWED_BY_FLAG")

    eff_perm_mode = ("group" if eff_group_col else "row") if args.perm_mode == "auto" else args.perm_mode
    if eff_perm_mode == "group" and groups is None:
        print(json.dumps({"command": "selection-check", "status": "FAIL", "error": "--perm-mode group requires --group-col."}), file=sys.stderr)
        return 1
    if args.block_col:
        if eff_perm_mode != "group" or groups is None or blocks is None:
            print(json.dumps({"command": "selection-check", "status": "FAIL", "error": "--block-col requires group permutation mode and --group-col."}), file=sys.stderr)
            return 1
        gb_labels: dict[tuple[str, str], set[int]] = collections.defaultdict(set)
        for g, b, yv in zip(groups, blocks, y_true):
            gb_labels[(g, b)].add(yv)
        mixed = [f"{g}:{b}" for (g, b), ls in sorted(gb_labels.items()) if len(ls) > 1]
        if mixed:
            print(json.dumps({"command": "selection-check", "status": "FAIL", "error": f"Mixed labels within (group, block) unit(s): {mixed[:10]}"}), file=sys.stderr)
            return 1

    design = _analyze_exchange_design(y_true, groups, blocks, eff_perm_mode)
    movable_units = design["movable_units"]
    assignments = design["assignments"]
    if movable_units == 0 or assignments <= 1:
        print(
            json.dumps(
                {
                    "command": "selection-check",
                    "status": "INVALID_DESIGN",
                    "significant": False,
                    "perm_mode": eff_perm_mode,
                    "perm_granularity": design["perm_granularity"],
                    "movable_units": movable_units,
                    "theoretical_configurations": _concise_int(assignments),
                    "error": "INVALID_PERMUTATION_DESIGN: zero movable exchange units under declared group/block constraints.",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    # Tail-aware exact p-value lower bound (right tail does not double via global label complement)
    floor_num = 2 if (args.tail == "two-sided" and design["complement_symmetric"]) else 1
    floor = Fraction(floor_num, assignments)
    exact_floor_float = _format_floor_float(floor)
    exact_floor_fraction = f"{floor.numerator}/{floor.denominator}" if floor.denominator.bit_length() <= 160 else None
    exact_floor_log10 = round(math.log10(floor.numerator) - math.log10(floor.denominator), 6)
    p_below_alpha_possible = floor < Fraction(str(args.alpha))
    monte_carlo_resolution = 1.0 / (args.n_perms + 1.0)

    if eff_group_col and args.perm_mode == "row":
        warnings.append("ROW_PERMUTATION_IGNORES_GROUP_COL")
    if not p_below_alpha_possible:
        warnings.append("EXACT_P_FLOOR_AT_OR_ABOVE_ALPHA")
    if monte_carlo_resolution > args.alpha:
        warnings.append("MONTE_CARLO_RESOLUTION_ABOVE_ALPHA")

    n = len(y_true)
    k_count = len(cand_names)
    ranks_by_cand = [_ranks2(sc) for sc in cand_scores]
    winner_idx, obs_objs_frac, candidate_aurocs = _select_winner_exact(y_true, cand_scores, args.tail)
    baseline_name = cand_names[0]
    baseline_auroc = candidate_aurocs[0]
    baseline_obj = float(obs_objs_frac[0])
    winner_name = cand_names[winner_idx]
    winner_auroc = candidate_aurocs[winner_idx]
    obs_stat = float(obs_objs_frac[winner_idx])
    winner_ranks = ranks_by_cand[winner_idx]

    rng = random.Random(args.seed)
    fixed_extreme = 0
    reselect_extreme = 0
    for _ in range(args.n_perms):
        yp = _permute_labels(y_true, groups, blocks, eff_perm_mode, rng)
        pos_idx = [i for i, v in enumerate(yp) if v == 1]
        p_cnt = len(pos_idx)
        if p_cnt == 0 or p_cnt == n:
            if args.tail == "right":
                if 0.5 >= obs_stat - 1e-12:
                    fixed_extreme += 1
                    reselect_extreme += 1
            elif 0.0 >= obs_stat - 1e-12:
                fixed_extreme += 1
                reselect_extreme += 1
            continue
        denom_2 = 2.0 * p_cnt * (n - p_cnt)
        offset = p_cnt * (p_cnt + 1)
        win_r = sum(winner_ranks[i] for i in pos_idx)
        win_auc = (win_r - offset) / denom_2
        win_val = win_auc if args.tail == "right" else abs(win_auc - 0.5)
        if win_val >= obs_stat - 1e-12:
            fixed_extreme += 1

        max_val = win_val
        if max_val < obs_stat - 1e-12:
            for k in range(k_count):
                if k == winner_idx:
                    continue
                rk = ranks_by_cand[k]
                rs = sum(rk[i] for i in pos_idx)
                ka = (rs - offset) / denom_2
                kv = ka if args.tail == "right" else abs(ka - 0.5)
                if kv > max_val:
                    max_val = kv
                    if max_val >= obs_stat - 1e-12:
                        break
        if max_val >= obs_stat - 1e-12:
            reselect_extreme += 1

    sampled_naive_p = (1.0 + fixed_extreme) / (args.n_perms + 1.0)
    sampled_reselect_p = (1.0 + reselect_extreme) / (args.n_perms + 1.0)

    # Effective p-values are independent of user-selected alpha.
    eff_naive_p = max(sampled_naive_p, exact_floor_float) if exact_floor_float is not None else sampled_naive_p
    eff_reselect_p = max(sampled_reselect_p, exact_floor_float) if exact_floor_float is not None else sampled_reselect_p
    if exact_floor_float is not None and sampled_reselect_p < exact_floor_float - 1e-15:
        warnings.append("SAMPLED_P_BELOW_EXACT_FLOOR_CLAMPED")

    if not p_below_alpha_possible:
        significant = False
        status = "NOT_SIGNIFICANT"
    elif eff_naive_p < args.alpha <= eff_reselect_p:
        warnings.append("SELECTION_BIAS_SIGNIFICANCE_LOST")
        significant = False
        status = "NOT_SIGNIFICANT_AFTER_SELECTION"
    elif eff_reselect_p < args.alpha:
        significant = True
        status = "PASS" if winner_auroc >= 0.5 else "SIGNIFICANT_INVERSE"
    else:
        significant = False
        status = "NOT_SIGNIFICANT"

    # Optional cross-fold OOF table selection replay using the SAME exact objective as full-table selection
    cross_fold_replay: dict[str, Any] | None = None
    selection_replay_scope = "fixed_candidate_matrix"
    if folds is not None:
        unique_folds = sorted(set(folds))
        if len(unique_folds) >= 2 and all(
            {y_true[i] for i in range(n) if folds[i] != fk} == {0, 1} for fk in unique_folds
        ):
            selection_replay_scope = "oof_table_selection_only"
            warnings.append("OOF_TABLE_REPLAY_CANNOT_ISOLATE_UPSTREAM_REFIT")
            fold_choices: dict[str, str] = {}
            fold_choice_idx: dict[str, int] = {}
            for fk in unique_folds:
                tr_idx = [i for i in range(n) if folds[i] != fk]
                tr_y = [y_true[i] for i in tr_idx]
                tr_cands = [[cand_scores[k][i] for i in tr_idx] for k in range(k_count)]
                pick_k, _, _ = _select_winner_exact(tr_y, tr_cands, args.tail)
                fold_choices[fk] = cand_names[pick_k]
                fold_choice_idx[fk] = pick_k
            assigned = [cand_scores[fold_choice_idx[folds[i]]][i] for i in range(n)]
            cf_auc_frac = _exact_auroc_fraction(y_true, assigned)
            cf_auc = float(cf_auc_frac)
            cf_obj = float(cf_auc_frac if args.tail == "right" else abs(cf_auc_frac - Fraction(1, 2)))
            app_gain = winner_auroc - baseline_auroc
            cf_gain = cf_auc - baseline_auroc
            app_obj_gain = obs_stat - baseline_obj
            cf_obj_gain = cf_obj - baseline_obj
            if app_obj_gain > 1e-12 and cf_obj_gain < -1e-12:
                warnings.append("POSTHOC_GAIN_REVERSES_OUT_OF_FOLD")
            cross_fold_replay = {
                "scope": selection_replay_scope,
                "objective": "auroc" if args.tail == "right" else "abs_auroc_dev",
                "upstream_refit_isolated": False,
                "fold_count": len(unique_folds),
                "fold_choices": fold_choices,
                "baseline_candidate": baseline_name,
                "baseline_auroc": round(baseline_auroc, 6),
                "posthoc_winner_auroc": round(winner_auroc, 6),
                "cross_fold_selected_auroc": round(cf_auc, 6),
                "apparent_posthoc_gain": round(app_gain, 6),
                "cross_fold_selected_gain": round(cf_gain, 6),
                "optimism_gap": round(winner_auroc - cf_auc, 6),
                "baseline_objective": round(baseline_obj, 6),
                "posthoc_winner_objective": round(obs_stat, 6),
                "cross_fold_selected_objective": round(cf_obj, 6),
                "apparent_posthoc_objective_gain": round(app_obj_gain, 6),
                "cross_fold_selected_objective_gain": round(cf_obj_gain, 6),
                "objective_optimism_gap": round(obs_stat - cf_obj, 6),
            }
        else:
            warnings.append("CROSS_FOLD_REPLAY_SKIPPED_INSUFFICIENT_FOLDS")

    out: dict[str, Any] = {
        "command": "selection-check",
        "status": status,
        "significant": significant,
        "tail": args.tail,
        "selection_replay_scope": selection_replay_scope,
        "n_samples": n,
        "n_candidates": k_count,
        "perm_mode": eff_perm_mode,
        "perm_granularity": design["perm_granularity"],
        "movable_units": movable_units,
        "theoretical_configurations": _concise_int(assignments),
        "exact_p_lower_bound": exact_floor_float,
        "exact_p_lower_bound_fraction": exact_floor_fraction,
        "exact_p_lower_bound_log10": exact_floor_log10,
        "p_below_alpha_possible": p_below_alpha_possible,
        "monte_carlo_resolution": monte_carlo_resolution,
        "n_perms": args.n_perms,
        "seed": args.seed,
        "alpha": args.alpha,
        "baseline_candidate": baseline_name,
        "baseline_auroc": round(baseline_auroc, 6),
        "winner_candidate": winner_name,
        "winner_auroc": round(winner_auroc, 6),
        "fixed_extreme_count": fixed_extreme,
        "reselect_extreme_count": reselect_extreme,
        "sampled_naive_winner_p": round(sampled_naive_p, 12),
        "sampled_reselect_max_p": round(sampled_reselect_p, 12),
        "naive_winner_p": round(eff_naive_p, 12),
        "reselect_max_p": round(eff_reselect_p, 12),
        "candidate_aurocs": {name: round(val, 6) for name, val in zip(cand_names, candidate_aurocs)},
        "cross_fold_replay": cross_fold_replay,
        "warnings": warnings,
        "interpretation_note": (
            "Compares fixed-winner permutation against max-statistic permutation across all supplied "
            "candidates on identical label shuffles. Table-level replay cannot isolate upstream refit "
            "leakage in precomputed OOF scores or unsubmitted candidate searches; use "
            "replay_nested_selection() with a leak-free oof_fn for full refit replay."
        ),
    }
    print(json.dumps(out, ensure_ascii=False, allow_nan=False))
    return 0


def cmd_null_check(args: argparse.Namespace) -> int:
    if args.min_runs < 1:
        print(json.dumps({"command": "null-check", "status": "FAIL", "error": "INVALID_MIN_RUNS: --min-runs must be >= 1."}), file=sys.stderr)
        return 1
    if not math.isfinite(args.max_abs_dev) or args.max_abs_dev <= 0.0:
        print(json.dumps({"command": "null-check", "status": "FAIL", "error": "INVALID_MAX_ABS_DEV: --max-abs-dev must be finite and > 0."}), file=sys.stderr)
        return 1
    if not math.isfinite(args.max_single_dev) or args.max_single_dev < 0.0:
        print(json.dumps({"command": "null-check", "status": "FAIL", "error": "INVALID_MAX_SINGLE_DEV: --max-single-dev must be finite and >= 0."}), file=sys.stderr)
        return 1
    if not math.isfinite(args.max_std) or args.max_std < 0.0:
        print(json.dumps({"command": "null-check", "status": "FAIL", "error": "INVALID_MAX_STD: --max-std must be finite and >= 0."}), file=sys.stderr)
        return 1

    scores: list[float] = []
    if args.json_file:
        jp = pathlib.Path(args.json_file).resolve()
        if not jp.is_file():
            print(json.dumps({"command": "null-check", "status": "FAIL", "error": f"JSON file not found: {jp}"}), file=sys.stderr)
            return 1
        try:
            data = json.loads(jp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"command": "null-check", "status": "FAIL", "error": f"INVALID_JSON_FILE: {exc}"}, ensure_ascii=False), file=sys.stderr)
            return 1
        if isinstance(data, dict) and isinstance(data.get("scores"), list):
            raw_list = data["scores"]
        elif isinstance(data, list):
            raw_list = data
        else:
            print(json.dumps({"command": "null-check", "status": "FAIL", "error": "JSON file must be a list of numbers or {'scores': [...]}."}), file=sys.stderr)
            return 1
        try:
            for x in raw_list:
                if x is None or isinstance(x, bool):
                    raise ValueError(f"Boolean or null AUROC score is invalid: {x!r}")
                scores.append(float(x))
        except (TypeError, ValueError) as exc:
            print(json.dumps({"command": "null-check", "status": "FAIL", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 1
    elif args.scores:
        scores = list(args.scores)
    else:
        print(json.dumps({"command": "null-check", "status": "FAIL", "error": "Provide --scores or --json-file."}), file=sys.stderr)
        return 1

    if not scores:
        print(json.dumps({"command": "null-check", "status": "FAIL", "error": "No AUROC scores provided."}), file=sys.stderr)
        return 1
    if any(not math.isfinite(s) for s in scores):
        print(json.dumps({"command": "null-check", "status": "FAIL", "error": "Encountered NaN or Inf score value."}), file=sys.stderr)
        return 1
    if any(s < 0.0 or s > 1.0 for s in scores):
        print(
            json.dumps(
                {
                    "command": "null-check",
                    "status": "FAIL",
                    "error": "INVALID_AUROC_RANGE: null-check AUROC scores must lie within [0.0, 1.0].",
                }
            ),
            file=sys.stderr,
        )
        return 1

    eps = 1e-12
    m, sd = mean_std(scores)
    mean_dev = abs(m - 0.5)
    max_abs_dev_obs = max(abs(s - 0.5) for s in scores)
    inverse_shortcut_flag = m < (0.5 - args.max_abs_dev - eps)
    positive_shortcut_flag = m > (0.5 + args.max_abs_dev + eps)

    sufficient_runs = len(scores) >= args.min_runs
    all_equal = len(set(scores)) == 1
    warnings: list[str] = []
    if not sufficient_runs:
        warnings.append("LOW_PERM_COUNT")
    if len(scores) >= 2 and all_equal:
        warnings.append("ZERO_NULL_VARIANCE")
    elif len(scores) >= 2 and sd < 1e-12:
        warnings.append("NEAR_ZERO_NULL_VARIANCE")

    errors: list[str] = []
    if mean_dev > args.max_abs_dev + eps:
        errors.append(
            f"MEAN_DEVIATION_EXCEEDED: |mean({m:.4f}) - 0.5| = {mean_dev:.4f} > {args.max_abs_dev:.4f}"
        )
    if args.max_single_dev > 0 and max_abs_dev_obs > args.max_single_dev + eps:
        errors.append(
            f"EXTREME_SINGLE_RUN_DEVIATION: max|score - 0.5| = {max_abs_dev_obs:.4f} > {args.max_single_dev:.4f}"
        )
    if args.max_std > 0 and sd > args.max_std + eps:
        errors.append(
            f"EXCESSIVE_NULL_STD: std={sd:.4f} > max_std={args.max_std:.4f}"
        )
    if inverse_shortcut_flag:
        errors.append(f"INVERSE_SHORTCUT_FLAG: mean AUROC {m:.4f} < {0.5 - args.max_abs_dev:.4f}")
    if positive_shortcut_flag:
        errors.append(f"POSITIVE_SHORTCUT_FLAG: mean AUROC {m:.4f} > {0.5 + args.max_abs_dev:.4f}")

    if args.strict and not sufficient_runs:
        status = "INSUFFICIENT_RUNS"
        errors.insert(0, f"INSUFFICIENT_NULL_RUNS: n_runs={len(scores)} < min_runs={args.min_runs}")
        ok = False
    elif args.strict and len(scores) >= 2 and all_equal:
        status = "FAIL"
        errors.append("DEGENERATE_CONSTANT_NULL_RUNS: all null-check runs produced identical AUROC (std=0).")
        ok = False
    else:
        ok = len(errors) == 0
        status = "PASS" if ok else "FAIL"

    out = {
        "command": "null-check",
        "status": status,
        "strict": bool(args.strict),
        "sufficient_runs": sufficient_runs,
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
    print(json.dumps(out, ensure_ascii=False, allow_nan=False), file=(sys.stdout if ok else sys.stderr))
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
    p = _JsonArgumentParser(description="Zero-dependency empirical negative-control utilities for PulseForge.")
    sub = p.add_subparsers(dest="command", required=True, parser_class=_JsonArgumentParser)

    pp = sub.add_parser("permutation", help="Compute tie-aware AUROC, Macro-F1, and two-sided permutation test.")
    pp.add_argument("input_file", help="CSV, TSV, or JSON prediction table.")
    pp.add_argument("--y-col", default="y_true")
    pp.add_argument("--score-col", default="y_score")
    pp.add_argument("--group-col", default="")
    pp.add_argument("--block-col", default="", help="Optional block/trial column for within-group block-label swapping (requires --perm-mode group).")
    pp.add_argument("--threshold", type=float, default=0.5)
    pp.add_argument("--n-perms", type=int, default=200)
    pp.add_argument("--seed", type=int, default=42)
    pp.add_argument("--p-mode", choices=("auto", "exact", "monte-carlo"), default="auto", help="Exact enumeration/paired-DP when feasible in 'auto' mode.")
    pp.add_argument("--exact-limit", type=int, default=100000, help="Maximum configuration count for direct exact enumeration.")
    pp.add_argument("--perm-mode", choices=("auto", "row", "group"), default="auto", help="Defaults to 'group' when --group-col is given, else 'row'.")
    pp.add_argument("--alpha", type=float, default=0.05)
    pp.add_argument("--reference-file", default="", help="Optional reference split/feature table to enforce strict 1:1 ID/label/group/fold alignment.")
    pp.add_argument("--id-col", default="", help="Primary key column used with --reference-file.")
    pp.add_argument("--ref-label-col", default="label", help="Label column name in --reference-file.")
    pp.add_argument("--pred-group-col", default="", help="Alias for --group-col used in cross-table alignment.")
    pp.add_argument("--ref-group-col", default="", help="Group column name in --reference-file (defaults to --group-col).")
    pp.add_argument("--skip-ref-group-check", action="store_true", help="Explicitly skip checking group column in --reference-file.")
    pp.add_argument("--extra-check-cols", nargs="*", default=[], help="Additional shared column names to match non-empty and exact across tables.")
    pp.add_argument("--pred-fold-col", default="", help="Fold column name in predictions table for cross-table check.")
    pp.add_argument("--ref-fold-col", default="", help="Fold column name in --reference-file for cross-table check.")
    pp.add_argument("--prob-bounds", action="store_true", help="Enforce 0.0 <= score <= 1.0 bounds.")

    pm = sub.add_parser("compare", help="Compare candidate vs baseline predictions on identical rows/folds with attribution checks.")
    pm.add_argument("candidate_file", help="Candidate prediction CSV/TSV/JSON.")
    pm.add_argument("--baseline-file", required=True, help="Baseline prediction CSV/TSV/JSON.")
    pm.add_argument("--id-col", required=True, help="Unique sample primary key column.")
    pm.add_argument("--y-col", default="y_true")
    pm.add_argument("--score-col", default="y_score")
    pm.add_argument("--baseline-score-col", default="y_score")
    pm.add_argument("--fold-col", default="")
    pm.add_argument("--group-col", default="")
    pm.add_argument("--threshold", type=float, default=0.5)
    pm.add_argument("--changed-factors", nargs="*", default=[], help="List of factors changed between baseline and candidate.")

    pn = sub.add_parser("null-check", help="Validate Label-Shuffle AUROC runs with a two-sided band around 0.5.")
    pn.add_argument("--scores", type=float, nargs="+", default=[])
    pn.add_argument("--json-file", default="")
    pn.add_argument("--max-abs-dev", type=float, default=0.15)
    pn.add_argument("--max-single-dev", type=float, default=0.25, help="Reject any single run deviating more than this from 0.5 (0 disables).")
    pn.add_argument("--max-std", type=float, default=0.15, help="Reject null runs whose population std exceeds this threshold (0 disables).")
    pn.add_argument("--min-runs", type=int, default=5)
    pn.add_argument("--strict", action="store_true", help="Fail with INSUFFICIENT_RUNS when n_runs < min_runs and reject zero-variance constant runs.")

    ps = sub.add_parser("selection-check", help="Test post-hoc winner optimism via max-statistic permutation across candidates and optional cross-fold OOF replay.")
    ps.add_argument("input_file", nargs="?", default="", help="Optional wide CSV/TSV/JSON table with multiple candidate score columns.")
    ps.add_argument("--candidate-files", nargs="*", default=[], help="Alternative input: 2+ CSV/TSV/JSON prediction files aligned by --id-col.")
    ps.add_argument("--score-cols", nargs="*", default=[], help="Explicit candidate score columns in wide input_file.")
    ps.add_argument("--score-prefix", default="", help="Prefix to select candidate score columns in wide input_file.")
    ps.add_argument("--score-col", default="y_score", help="Score column name used with --candidate-files.")
    ps.add_argument("--id-col", default="", help="Primary key column (required for --candidate-files).")
    ps.add_argument("--y-col", default="y_true")
    ps.add_argument("--group-col", default="")
    ps.add_argument("--block-col", default="")
    ps.add_argument("--fold-col", default="", help="Optional fold column to also run out-of-fold table selection replay.")
    ps.add_argument("--allow-cross-fold-groups", action="store_true", help="Allow groups spanning multiple folds in table-level selection-check.")
    ps.add_argument("--perm-mode", choices=("auto", "row", "group"), default="auto")
    ps.add_argument("--tail", choices=("two-sided", "right"), default="two-sided")
    ps.add_argument("--n-perms", type=int, default=999)
    ps.add_argument("--seed", type=int, default=42)
    ps.add_argument("--alpha", type=float, default=0.05)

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
    try:
        if args.command == "permutation":
            return cmd_permutation(args)
        if args.command == "compare":
            return cmd_compare(args)
        if args.command == "null-check":
            return cmd_null_check(args)
        if args.command == "selection-check":
            return cmd_selection_check(args)
        return cmd_collapse_check(args)
    except (OSError, ValueError, OverflowError, json.JSONDecodeError) as exc:
        print(
            json.dumps({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
