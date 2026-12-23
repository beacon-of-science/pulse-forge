#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Structured audit verdict schema validator and fix-prompt builder for PulseForge.

Zero third-party dependencies (Python 3.10+ stdlib only).
Schema: `pulse-forge.audit-verdict.v1`

Subcommands:
  - `template`: write a starter verdict JSON file.
  - `validate`: validate schema, enums, and GREEN/RED consistency rules.
  - `close`: verify live manifests, anchor receipts, evidence files, and Lean
    reports inside a lab directory before allowing closure.
  - `build-fix-prompt`: generate a first-person human PI fix brief from OPEN
    issues in a validated verdict JSON (passes IDENTITY_SHIELD).
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import os
import pathlib
import re
import stat
import subprocess
import sys
from typing import Any

SCHEMA_VERSION = "pulse-forge.audit-verdict.v1"
VALID_TRACKS = ("formal", "empirical")
VALID_LIGHTS = ("GREEN", "YELLOW", "RED")
VALID_LEVELS = ("L1", "L2", "L3", "L4", "L5")
VALID_SEVERITIES = ("P0", "P1", "P2", "P3")
VALID_STATUSES = ("OPEN", "RESOLVED")
SEVERITY_RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
_SELF_REF_SCHEMAS = {
    "pulse-forge.audit-verdict.v1",
    "pulse-forge.oracle-seal.v1",
    "pulse-forge.split-seal.v1",
    "pulse-forge.anchor-receipt.v1",
}
_LEVEL_RANK = {lv: i for i, lv in enumerate(VALID_LEVELS)}


def _is_finite_json_number(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    try:
        return math.isfinite(float(val))
    except OverflowError:
        return False


def _to_decimal_exact(val: Any) -> Decimal | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    try:
        if not math.isfinite(float(val)):
            return None
        d = Decimal(str(val))
    except (InvalidOperation, ValueError, OverflowError):
        return None
    if not d.is_finite():
        return None
    if abs(d.adjusted()) > 308 and d != 0:
        return None
    return d


def validate_verdict_data(data: Any) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["Verdict JSON root must be an object."], {}

    required_keys = (
        "schema",
        "tag",
        "track",
        "round",
        "created_at_utc",
        "light",
        "evidence_level",
        "summary",
        "seal_verified",
        "blocking_issues",
        "verified_claims",
        "next_actions",
    )
    missing = [k for k in required_keys if k not in data]
    if missing:
        errors.append(f"Missing required key(s): {missing}")

    if data.get("schema") != SCHEMA_VERSION:
        errors.append(f"Invalid schema '{data.get('schema')}'; expected '{SCHEMA_VERSION}'.")
    if not isinstance(data.get("tag"), str) or not data.get("tag", "").strip():
        errors.append("'tag' must be a non-empty string.")
    if data.get("track") not in VALID_TRACKS:
        errors.append(f"Invalid track '{data.get('track')}'; expected one of {VALID_TRACKS}.")
    rnd = data.get("round")
    if type(rnd) is not int or rnd < 1:
        errors.append("'round' must be a positive integer.")
    if not isinstance(data.get("created_at_utc"), str) or not data.get("created_at_utc", "").strip():
        errors.append("'created_at_utc' must be a non-empty string.")
    light = data.get("light")
    if light not in VALID_LIGHTS:
        errors.append(f"Invalid light '{light}'; expected one of {VALID_LIGHTS}.")
    level = data.get("evidence_level")
    if level not in VALID_LEVELS:
        errors.append(f"Invalid evidence_level '{level}'; expected one of {VALID_LEVELS}.")
    if not isinstance(data.get("summary"), str) or not data.get("summary", "").strip():
        errors.append("'summary' must be a non-empty string.")
    seal_verified = data.get("seal_verified")
    if type(seal_verified) is not bool:
        errors.append("'seal_verified' must be a boolean.")

    lean_verified = data.get("lean_verified")
    if "lean_verified" in data and lean_verified is not None and type(lean_verified) is not bool:
        errors.append("'lean_verified' must be a boolean when provided.")
    anchor_verified = data.get("anchor_verified")
    if "anchor_verified" in data and anchor_verified is not None and type(anchor_verified) is not bool:
        errors.append("'anchor_verified' must be a boolean when provided.")

    issues = data.get("blocking_issues")
    open_counts: dict[str, int] = collections.Counter({s: 0 for s in VALID_SEVERITIES})
    open_high = 0
    seen_ids: set[str] = set()
    if not isinstance(issues, list):
        errors.append("'blocking_issues' must be a list.")
    else:
        for idx, item in enumerate(issues, start=1):
            if not isinstance(item, dict):
                errors.append(f"blocking_issues[{idx}] must be an object.")
                continue
            for key in ("id", "severity", "title", "location", "repro_cmd", "evidence", "status"):
                if key not in item or not isinstance(item[key], str):
                    errors.append(f"blocking_issues[{idx}] missing or non-string field '{key}'.")
            iid = str(item.get("id", "")).strip()
            if iid:
                if iid in seen_ids:
                    errors.append(f"Duplicate issue id '{iid}'.")
                seen_ids.add(iid)
            sev = item.get("severity")
            if sev not in VALID_SEVERITIES:
                errors.append(f"blocking_issues[{idx}] invalid severity '{sev}'; expected {VALID_SEVERITIES}.")
            st = item.get("status")
            if st not in VALID_STATUSES:
                errors.append(f"blocking_issues[{idx}] invalid status '{st}'; expected {VALID_STATUSES}.")
            if st == "OPEN" and sev in VALID_SEVERITIES:
                open_counts[sev] += 1
                if sev in ("P0", "P1"):
                    open_high += 1

    verified_claims = data.get("verified_claims")
    verified_claim_count = 0
    if not isinstance(verified_claims, list) or not all(isinstance(x, str) for x in verified_claims):
        errors.append("'verified_claims' must be a list of strings.")
    else:
        verified_claim_count = sum(1 for x in verified_claims if x.strip())

    if not isinstance(data.get("next_actions"), list) or not all(
        isinstance(x, str) for x in data.get("next_actions", [])
    ):
        errors.append("'next_actions' must be a list of strings.")

    if "evidence_files" in data and data["evidence_files"] is not None:
        if not isinstance(data["evidence_files"], list) or not all(isinstance(x, str) for x in data["evidence_files"]):
            errors.append("'evidence_files' must be a list of strings when provided.")

    if "manifest_root_hashes" in data and data["manifest_root_hashes"] is not None:
        mrh = data["manifest_root_hashes"]
        if not isinstance(mrh, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in mrh.items()):
            errors.append("'manifest_root_hashes' must be an object mapping strings to strings when provided.")

    if "evidence_sha256" in data and data["evidence_sha256"] is not None:
        es = data["evidence_sha256"]
        if not isinstance(es, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in es.items()):
            errors.append("'evidence_sha256' must be an object mapping strings to strings when provided.")

    if "claim_bindings" in data and data["claim_bindings"] is not None:
        cb = data["claim_bindings"]
        if not isinstance(cb, list):
            errors.append("'claim_bindings' must be a list of objects when provided.")
        else:
            n_claims = len(verified_claims) if isinstance(verified_claims, list) else 0
            for idx, item in enumerate(cb, start=1):
                if not isinstance(item, dict):
                    errors.append(f"claim_bindings[{idx}] must be an object.")
                    continue
                bf = item.get("file")
                if not isinstance(bf, str) or not bf.strip():
                    errors.append(f"claim_bindings[{idx}] requires non-empty string 'file'.")
                field = item.get("field")
                if not isinstance(field, str) or not field.strip():
                    errors.append(f"claim_bindings[{idx}] requires non-empty string 'field'.")
                if "expected" not in item:
                    errors.append(f"claim_bindings[{idx}] missing required field 'expected'.")
                else:
                    exp = item["expected"]
                    if isinstance(exp, bool) or isinstance(exp, str):
                        pass
                    elif isinstance(exp, (int, float)):
                        if not _is_finite_json_number(exp) or _to_decimal_exact(exp) is None:
                            errors.append(f"claim_bindings[{idx}] 'expected' must be finite.")
                    else:
                        errors.append(
                            f"claim_bindings[{idx}] 'expected' must be a finite number, string, or boolean."
                        )
                if "tol" in item and item["tol"] is not None:
                    tol_val = item["tol"]
                    tol_dec = _to_decimal_exact(tol_val)
                    if (
                        isinstance(tol_val, bool)
                        or not isinstance(tol_val, (int, float))
                        or tol_dec is None
                        or tol_dec < 0
                    ):
                        errors.append(
                            f"claim_bindings[{idx}] 'tol' must be a finite non-negative number."
                        )
                if "claim" in item and item["claim"] is not None:
                    cref = item["claim"]
                    if isinstance(cref, bool):
                        errors.append(f"claim_bindings[{idx}] 'claim' must be a non-negative integer index or non-empty string.")
                    elif isinstance(cref, int):
                        if cref < 0 or (isinstance(verified_claims, list) and cref >= n_claims):
                            errors.append(f"claim_bindings[{idx}] 'claim' index {cref} out of range (0..{max(n_claims - 1, 0)}).")
                    elif isinstance(cref, str):
                        if not cref.strip():
                            errors.append(f"claim_bindings[{idx}] 'claim' string must be non-empty.")
                    else:
                        errors.append(f"claim_bindings[{idx}] 'claim' must be an integer index or non-empty string.")

    if "lean_reports" in data and data["lean_reports"] is not None:
        lr_list = data["lean_reports"]
        if not isinstance(lr_list, list) or not all(isinstance(x, str) for x in lr_list):
            errors.append("'lean_reports' must be a list of strings when provided.")

    valid_split_roles = ("dev_regression", "final_holdout", "nested_cv")
    sel_audit = data.get("selection_audit")
    repeated_holdout_warn = False
    holdout_cap_exceeded = False
    if "selection_audit" in data and sel_audit is not None:
        if not isinstance(sel_audit, dict):
            errors.append("'selection_audit' must be an object when provided.")
        else:
            if "candidate_count" in sel_audit and sel_audit["candidate_count"] is not None:
                cc = sel_audit["candidate_count"]
                if type(cc) is not int or cc < 1:
                    errors.append("'selection_audit.candidate_count' must be a positive integer.")
            if "selection_method" in sel_audit and sel_audit["selection_method"] is not None:
                sm = sel_audit["selection_method"]
                if not isinstance(sm, str) or not sm.strip():
                    errors.append("'selection_audit.selection_method' must be a non-empty string.")
            if "evaluation_split_role" in sel_audit and sel_audit["evaluation_split_role"] is not None:
                esr = sel_audit["evaluation_split_role"]
                if esr not in valid_split_roles:
                    errors.append(f"'selection_audit.evaluation_split_role' must be one of {valid_split_roles}.")
            if "split_id" in sel_audit and sel_audit["split_id"] is not None:
                sid = sel_audit["split_id"]
                if not isinstance(sid, str) or not sid.strip():
                    errors.append("'selection_audit.split_id' must be a non-empty string when provided.")
            if "holdout_access_count" in sel_audit and sel_audit["holdout_access_count"] is not None:
                hac = sel_audit["holdout_access_count"]
                if type(hac) is not int or hac < 0:
                    errors.append("'selection_audit.holdout_access_count' must be a non-negative integer.")
            if sel_audit.get("evaluation_split_role") == "final_holdout":
                hac_fh = sel_audit.get("holdout_access_count")
                if type(hac_fh) is not int or hac_fh < 1:
                    errors.append(
                        "'selection_audit.holdout_access_count' must be a positive integer when "
                        "evaluation_split_role='final_holdout'."
                    )
            if "equal_budget_baseline" in sel_audit and sel_audit["equal_budget_baseline"] is not None:
                if type(sel_audit["equal_budget_baseline"]) is not bool:
                    errors.append("'selection_audit.equal_budget_baseline' must be a boolean.")
            if (
                sel_audit.get("evaluation_split_role") == "final_holdout"
                and type(sel_audit.get("holdout_access_count")) is int
                and sel_audit["holdout_access_count"] > 1
            ):
                repeated_holdout_warn = True
                if level in _LEVEL_RANK and _LEVEL_RANK[level] >= _LEVEL_RANK["L3"]:
                    holdout_cap_exceeded = True

    # Hard consistency invariants
    if light == "GREEN" and seal_verified is False:
        errors.append("INCONSISTENT_GREEN_WITH_UNVERIFIED_SEAL: light='GREEN' requires seal_verified=true.")
    if light == "GREEN" and lean_verified is False:
        errors.append("INCONSISTENT_GREEN_WITH_UNVERIFIED_LEAN: light='GREEN' requires lean_verified=true when provided.")
    if light == "GREEN" and anchor_verified is False:
        errors.append("INCONSISTENT_GREEN_WITH_UNVERIFIED_ANCHOR: light='GREEN' requires anchor_verified=true when provided.")
    if light == "GREEN" and open_high > 0:
        errors.append(
            f"INCONSISTENT_GREEN_WITH_OPEN_BLOCKER: light='GREEN' forbidden while {open_high} OPEN P0/P1 issue(s) remain."
        )
    if open_counts["P0"] > 0 and light != "RED":
        errors.append(
            f"INCONSISTENT_NON_RED_WITH_OPEN_P0: {open_counts['P0']} OPEN P0 issue(s) carry veto power and require light='RED'."
        )
    if light == "RED" and open_high == 0:
        errors.append("MISSING_BLOCKERS_FOR_RED: light='RED' requires at least one OPEN P0 or P1 issue.")

    schema_valid = len(errors) == 0
    warnings: list[str] = []
    if schema_valid and light == "GREEN" and verified_claim_count == 0:
        warnings.append("GREEN_WITHOUT_VERIFIED_CLAIMS")
    if schema_valid and repeated_holdout_warn:
        warnings.append("REPEATED_FINAL_HOLDOUT_ACCESS")

    release_ready = bool(
        schema_valid
        and light == "GREEN"
        and seal_verified is True
        and open_high == 0
        and verified_claim_count > 0
        and lean_verified is not False
        and anchor_verified is not False
        and not holdout_cap_exceeded
    )
    if not schema_valid:
        closure_decision = "INVALID_VERDICT"
    elif light == "GREEN" and holdout_cap_exceeded:
        closure_decision = "STALE"
    elif release_ready:
        closure_decision = "READY_TO_CLOSE"
    elif light == "GREEN" and verified_claim_count == 0:
        closure_decision = "INCOMPLETE"
    elif light == "YELLOW":
        closure_decision = "REVISION_REQUIRED"
    else:
        closure_decision = "VETOED"

    safe_round = rnd if type(rnd) is int else 0
    meta = {
        "schema_valid": schema_valid,
        "release_ready": release_ready,
        "declaration_ready": release_ready,
        "closure_decision": closure_decision,
        "holdout_cap_exceeded": holdout_cap_exceeded,
        "tag": data.get("tag", "") if isinstance(data.get("tag"), str) else "",
        "track": data.get("track", "") if isinstance(data.get("track"), str) else "",
        "round": safe_round,
        "light": light,
        "evidence_level": level,
        "seal_verified": seal_verified,
        "lean_verified": lean_verified,
        "anchor_verified": anchor_verified,
        "verified_claim_count": verified_claim_count,
        "open_counts": {s: open_counts[s] for s in VALID_SEVERITIES},
        "open_total": sum(open_counts.values()),
        "open_p0_p1": open_high,
        "warnings": warnings,
    }
    return errors, meta


def cmd_template(args: argparse.Namespace) -> int:
    out_path = pathlib.Path(args.out).resolve()
    payload = {
        "schema": SCHEMA_VERSION,
        "tag": args.tag,
        "track": args.track,
        "round": args.round,
        "created_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "light": "YELLOW",
        "evidence_level": "L2",
        "summary": "Replace with concise one-sentence audit verdict.",
        "seal_verified": True,
        "blocking_issues": [
            {
                "id": "ISSUE-001",
                "severity": "P1",
                "title": "Example blocking finding (replace or delete)",
                "location": "stage1_solver/pipeline.py:42",
                "repro_cmd": "python -B -X utf8 repro_issue_001.py",
                "evidence": "Observed failure value or counterexample summary.",
                "status": "OPEN",
            }
        ],
        "verified_claims": [
            "Candidate AUROC = 0.80"
        ],
        "evidence_files": [
            "metrics.json"
        ],
        "evidence_sha256": {},
        "claim_bindings": [
            {
                "file": "metrics.json",
                "field": "candidate.auroc",
                "expected": 0.8,
                "tol": 0.005
            }
        ],
        "lean_reports": [],
        "next_actions": [
            "Fix ISSUE-001 and re-run independent audit."
        ],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "CREATED", "schema": SCHEMA_VERSION, "out": str(out_path)}, ensure_ascii=False))
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    vp = pathlib.Path(args.verdict_file).resolve()
    if not vp.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Verdict file not found: {vp}"}), file=sys.stderr)
        return 1
    try:
        data = json.loads(vp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL", "error": f"Invalid JSON: {exc}"}), file=sys.stderr)
        return 1

    errors, meta = validate_verdict_data(data)
    ok = len(errors) == 0
    out = {
        "status": "PASS" if ok else "FAIL",
        "schema": SCHEMA_VERSION,
        "verdict_file": str(vp),
        **meta,
        "errors": errors,
    }
    print(json.dumps(out, ensure_ascii=False), file=(sys.stdout if ok else sys.stderr))
    return 0 if ok else 1


def cmd_build_fix_prompt(args: argparse.Namespace) -> int:
    vp = pathlib.Path(args.verdict).resolve()
    if not vp.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Verdict file not found: {vp}"}), file=sys.stderr)
        return 1
    try:
        data = json.loads(vp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL", "error": f"Invalid JSON: {exc}"}), file=sys.stderr)
        return 1

    errors, meta = validate_verdict_data(data)
    if errors:
        print(json.dumps({"status": "FAIL", "error": "Verdict failed validation", "errors": errors}, ensure_ascii=False), file=sys.stderr)
        return 1

    open_issues = [
        item for item in data["blocking_issues"]
        if item.get("status") == "OPEN"
    ]
    open_issues.sort(key=lambda x: (SEVERITY_RANK.get(x["severity"], 9), x["id"]))

    lines: list[str] = [
        f"# 独立复核纠偏清单（{data['tag']}，第 {data['round']} 轮）",
        "",
        f"我刚收到独立复核结果：当前裁决为 `{data['light']}`（证据等级 `{data['evidence_level']}`）。",
        f"复核结论摘要：{data['summary']}",
        "",
    ]

    if args.oracle_manifest:
        oracle_p = str(pathlib.Path(args.oracle_manifest).resolve())
        lines.extend([
            "## 新增只读考卷",
            "",
            f"我已把确认的新反例/负控检查追加封印到新清单：`{oracle_p}`。请勿修改任何历史只读考卷或清单，直接在新考卷上跑通验证。",
            "",
        ])

    lines.append("## 待逐条销账问题（按严重度排序）")
    lines.append("")
    if not open_issues:
        lines.append("当前没有 `OPEN` 状态的阻断项，请补充复核摘要并准备归档。")
    else:
        for item in open_issues:
            lines.extend([
                f"### [{item['severity']}] {item['id']} — {item['title']}",
                f"- **位置**：`{item['location']}`",
                f"- **证据**：{item['evidence']}",
                f"- **复现命令**：`{item['repro_cmd']}`",
                "",
            ])

    if data.get("next_actions"):
        lines.append("## 额外执行要求")
        lines.append("")
        for act in data["next_actions"]:
            lines.append(f"- {act}")
        lines.append("")

    lines.extend([
        "## 交付要求",
        "",
        "1. 按编号逐条修复上述问题，不要跳过低优先级或边界缺陷；",
        "2. 补齐对应回归测试或负控检查，确保每条 `repro_cmd` 均转绿；",
        "3. 输出一份简洁的销账说明，写明改动位置、新旧实测对比与未决限制。",
        "",
    ])

    out_path = pathlib.Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")

    print(
        json.dumps(
            {
                "status": "CREATED",
                "schema": SCHEMA_VERSION,
                "verdict": str(vp),
                "out": str(out_path),
                "open_issue_count": len(open_issues),
                "light": meta["light"],
                "evidence_level": meta["evidence_level"],
            },
            ensure_ascii=False,
        )
    )
    return 0


_REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)


def _is_link_or_junction(path: pathlib.Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if getattr(st, "st_file_attributes", 0) & _REPARSE_ATTR:
        return True
    if hasattr(path, "is_junction") and path.is_junction():
        return True
    return False


def _iter_files_safe(root: pathlib.Path) -> list[pathlib.Path]:
    found: list[pathlib.Path] = []
    if not root.exists():
        return found
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError:
            continue
        dirs_next: list[pathlib.Path] = []
        for entry in entries:
            ep = pathlib.Path(entry.path)
            if _is_link_or_junction(ep):
                continue
            if entry.is_dir(follow_symlinks=False):
                dirs_next.append(ep)
            elif entry.is_file(follow_symlinks=False):
                found.append(ep)
        for d in reversed(dirs_next):
            stack.append(d)
    return found


_TOKEN_RE = re.compile(
    r"(?P<word>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*)|"
    r"(?P<num>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?%?)"
)


def _sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _extract_leaf_entries(
    obj: Any,
    file_stem_lower: str,
    out: list[tuple[str, tuple[str, ...], Decimal]],
    path: tuple[str, ...] = (),
) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).strip().lower()
            next_path = (*path, kl)
            if isinstance(v, bool):
                continue
            if isinstance(v, (int, float)):
                dv = _to_decimal_exact(v)
                if dv is not None:
                    out.append((file_stem_lower, next_path, dv))
            else:
                _extract_leaf_entries(v, file_stem_lower, out, next_path)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            next_path = (*path, str(idx))
            if isinstance(item, bool):
                continue
            if isinstance(item, (int, float)):
                dv = _to_decimal_exact(item)
                if dv is not None:
                    out.append((file_stem_lower, next_path, dv))
            else:
                _extract_leaf_entries(item, file_stem_lower, out, next_path)


def _lookup_json_field(obj: Any, field_path: str) -> Any:
    cur = obj
    for part in field_path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return cur


def _parse_numeric_token(raw: str) -> tuple[Decimal, Decimal] | None:
    """Parse decimal, percent, or scientific number token exactly with Decimal."""
    is_pct = raw.endswith("%")
    core = raw[:-1] if is_pct else raw
    m = re.match(r"^([+-]?)(\d+(?:\.\d*)?|\.\d+)(?:[eE]([+-]?\d+))?$", core)
    if not m:
        return None
    mantissa = m.group(2)
    exp_str = m.group(3)
    try:
        exp = int(exp_str) if exp_str is not None else 0
    except ValueError:
        return None
    if abs(exp) > 308:
        return None
    decimals = len(mantissa.split(".", 1)[1]) if "." in mantissa else 0
    try:
        val = Decimal(core)
    except (InvalidOperation, ValueError, OverflowError):
        return None
    if not val.is_finite():
        return None
    scale = Decimal("0.01") if is_pct else Decimal("1")
    val = val * scale
    tol = Decimal("0.5") * (Decimal(10) ** (exp - decimals)) * scale
    floor_tol = Decimal("1e-12")
    if tol < floor_tol:
        tol = floor_tol
    return val, tol


def _match_word_candidates(
    word_l: str,
    leaves: list[tuple[str, tuple[str, ...], Decimal]],
) -> list[tuple[str, tuple[str, ...], Decimal]]:
    if "." in word_l:
        exact = [
            e for e in leaves
            if ".".join(e[1]) == word_l or f"{e[0]}.{'.'.join(e[1])}" == word_l
        ]
        if exact:
            return exact
    return [e for e in leaves if e[1] and e[1][-1] == word_l]


_ZH_METRIC_ALIASES = (
    ("平均", "mean"),
    ("均值", "mean"),
    ("中位数", "median"),
    ("标准差", "std"),
    ("准确率", "accuracy"),
    ("嵌套", "nested"),
    ("选模", "nested"),
    ("主模型", "baseline"),
    ("基线", "baseline"),
    ("组合模型", "candidate"),
    ("候选", "candidate"),
)


def _extract_claim_word_set(text: str) -> set[str]:
    wset: set[str] = set()
    for m in _TOKEN_RE.finditer(text):
        if m.lastgroup == "word":
            tl = m.group(0).lower()
            wset.add(tl)
            for seg in tl.split("."):
                if seg:
                    wset.add(seg)
    for m in re.finditer(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+", text):
        wset.add(m.group(0).lower().replace("-", "_"))
    for zh_term, en_alias in _ZH_METRIC_ALIASES:
        if zh_term in text:
            wset.add(en_alias)
    return wset


def _claim_has_conflicting_named_leaf(
    text: str,
    word_set: set[str],
    exp_dec: Decimal,
    tol_dec: Decimal,
    leaves: list[tuple[str, tuple[str, ...], Decimal]],
) -> bool:
    eff_tol = max(tol_dec, Decimal("1e-6")) + Decimal("1e-12")
    has_non_ascii = any(ord(ch) > 127 for ch in text)
    for m in _TOKEN_RE.finditer(text):
        if m.lastgroup != "word":
            continue
        wl = m.group(0).lower()
        cands = _match_word_candidates(wl, leaves)
        if not cands:
            continue
        explicit_cands = [
            e for e in cands
            if ("." in wl)
            or (len(e[1]) == 1)
            or any(seg in word_set for seg in e[1][:-1])
            or (e[0] in word_set)
        ]
        if explicit_cands:
            check_cands = explicit_cands
        elif not has_non_ascii:
            check_cands = cands
        else:
            continue
        if not any(abs(e[2] - exp_dec) <= eff_tol for e in check_cands):
            return True
    return False


def _check_claim_numbers_against_json(
    claims: list[str],
    leaves: list[tuple[str, tuple[str, ...], Decimal]],
    claim_bound_values: dict[int, list[tuple[str, Decimal, Decimal]]],
    claim_nonnum_covered: set[int],
    missing_reasons: list[str],
    stale_reasons: list[str],
    warnings: list[str],
    verdict_name: str,
) -> None:
    eps = Decimal("1e-12")
    for idx, claim in enumerate(claims):
        if not claim.strip():
            continue
        tokens = [(m.lastgroup, m.group(0)) for m in _TOKEN_RE.finditer(claim)]
        num_tokens = [t for kind, t in tokens if kind == "num"]
        if not num_tokens:
            continue

        bound_vals = claim_bound_values.get(idx, [])
        nonnum_cov = idx in claim_nonnum_covered
        word_set: set[str] = set()
        for kind, tok in tokens:
            if kind == "word":
                tl = tok.lower()
                word_set.add(tl)
                for seg in tl.split("."):
                    if seg:
                        word_set.add(seg)

        pending: tuple[str, list[tuple[str, tuple[str, ...], Decimal]]] | None = None
        pairs_checked = 0
        pairs_matched = 0
        bound_matched = 0
        unpaired_nums = 0
        invalid_nums = 0
        claim_mismatches: list[str] = []
        claim_ambiguous: list[str] = []

        for kind, tok in tokens:
            if kind == "word":
                wl = tok.lower()
                cands = _match_word_candidates(wl, leaves)
                if cands:
                    pending = (wl, cands)
                continue

            parsed = _parse_numeric_token(tok)
            if parsed is None:
                invalid_nums += 1
                pending = None
                continue
            num_val, tol = parsed

            # Check if this specific numeric token is covered by a verified explicit claim_binding.
            is_bound_hit = False
            for _lbl, b_exp, b_tol in bound_vals:
                if abs(num_val - b_exp) <= max(b_tol, tol) + eps:
                    is_bound_hit = True
                    break
            if is_bound_hit:
                bound_matched += 1
                pending = None
                continue

            if pending is None:
                unpaired_nums += 1
                continue

            w_label, cands = pending
            pending = None
            pairs_checked += 1

            # Disambiguate using non-leaf path segments first (e.g. 'candidate' over top-level 'auroc'),
            # then fall back to file stem present in claim words.
            if len(cands) > 1:
                non_leaf_hits = [e for e in cands if any(seg in word_set for seg in e[1][:-1])]
                if non_leaf_hits:
                    cands = non_leaf_hits
                else:
                    stem_hits = [e for e in cands if e[0] in word_set]
                    if stem_hits:
                        cands = stem_hits

            if len(cands) == 1:
                _, p_tup, live_v = cands[0]
                if abs(num_val - live_v) <= tol + eps:
                    pairs_matched += 1
                else:
                    claim_mismatches.append(
                        f"Claim metric mismatch in {verdict_name}: '{'.'.join(p_tup)}' live={live_v} vs claim '{tok}' ({claim[:120]})."
                    )
            else:
                if all(abs(num_val - e[2]) <= tol + eps for e in cands):
                    pairs_matched += 1
                else:
                    paths = [f"{e[0]}:{'.'.join(e[1])}={e[2]}" for e in cands[:5]]
                    claim_ambiguous.append(
                        f"AMBIGUOUS_CLAIM_SOURCE: '{w_label}' in {verdict_name} matches multiple values {paths} ({claim[:120]})."
                    )

        if nonnum_cov and not bound_vals:
            if claim_mismatches or claim_ambiguous or invalid_nums > 0:
                warnings.append(f"AUTO_TEXT_MISMATCH_UNDER_BINDING ({verdict_name}): {claim[:120]}")
            continue

        if claim_mismatches:
            stale_reasons.extend(claim_mismatches)
        if claim_ambiguous:
            missing_reasons.extend(claim_ambiguous)
        if invalid_nums > 0:
            missing_reasons.append(
                f"INVALID_NUMERIC_TOKEN: {invalid_nums} malformed or out-of-range numeric token(s) in {verdict_name} ({claim[:120]})."
            )
        if pairs_checked == 0 and bound_matched == 0 and not claim_ambiguous and invalid_nums == 0:
            missing_reasons.append(
                f"UNVERIFIED_NUMERIC_CLAIM: numeric claim in {verdict_name} has no matched evidence metric ({claim[:120]})."
            )
        elif (unpaired_nums > 0 or pairs_matched < pairs_checked) and not claim_mismatches and not claim_ambiguous:
            missing_reasons.append(
                f"UNVERIFIED_NUMERIC_CLAIM: {verdict_name} has unverified numeric token(s) "
                f"(bound={bound_matched}, matched={pairs_matched}/{pairs_checked}, unpaired={unpaired_nums}) ({claim[:120]})."
            )


def _check_lean_reports_freshness(
    all_files: list[pathlib.Path],
    lab_root: pathlib.Path,
    declared_evidence: list[str],
    declared_lean_reports: list[str],
    missing_reasons: list[str],
    stale_reasons: list[str],
    warnings: list[str],
) -> None:
    def _resolve(ref: str) -> pathlib.Path:
        ep = pathlib.Path(ref)
        return ep if ep.is_absolute() else (lab_root / ep)

    declared_refs: list[tuple[str, pathlib.Path]] = []
    seen_decl: set[pathlib.Path] = set()

    for ef in declared_evidence:
        ep = _resolve(ef)
        rp = ep.resolve()
        if rp in seen_decl:
            continue
        if ep.suffix.lower() == ".json" and ep.is_file():
            try:
                jdoc = json.loads(ep.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(jdoc, dict) and jdoc.get("schema") == "pulse-forge.lean-verify.v1":
                seen_decl.add(rp)
                declared_refs.append((ef, rp))

    for lr_ref in declared_lean_reports:
        lr_s = lr_ref.strip()
        if not lr_s:
            continue
        ep = _resolve(lr_s)
        rp = ep.resolve()
        if rp in seen_decl:
            continue
        seen_decl.add(rp)
        declared_refs.append((lr_s, rp))

    if not declared_refs:
        missing_reasons.append(
            "NO_DECLARED_LEAN_REPORT: formal GREEN verdict with lean_verified=true must declare Lean report(s) in evidence_files or lean_reports."
        )
        return

    declared_fingerprints: list[tuple[str, dict[str, str], str | None]] = []
    for ref_label, rp in declared_refs:
        if not rp.is_file():
            missing_reasons.append(f"LEAN_REPORT_MISSING: declared Lean report not found: {ref_label}")
            continue
        try:
            lr = json.loads(rp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            stale_reasons.append(f"LEAN_REPORT_INVALID_JSON: {ref_label} ({exc})")
            continue
        if not isinstance(lr, dict) or lr.get("schema") != "pulse-forge.lean-verify.v1":
            missing_reasons.append(f"LEAN_REPORT_INVALID_SCHEMA: {ref_label}")
            continue

        t_str = str(lr.get("target", ""))
        t_exists = bool(t_str and pathlib.Path(t_str).exists())
        status = lr.get("status")
        if status != "PASS":
            stale_reasons.append(f"Lean verification failed: {rp.name} (target={t_str}).")
            continue
        if lr.get("compiler_checked") is not True:
            missing_reasons.append(f"LEAN_REPORT_NOT_COMPILER_CHECKED: {rp.name}")
            continue
        if not t_exists:
            stale_reasons.append(f"Lean verification target missing: {t_str}")
            continue

        hashes = lr.get("target_file_hashes")
        if not isinstance(hashes, dict) or not hashes:
            stale_reasons.append(
                f"LEAN_REPORT_LEGACY_NO_SOURCE_HASH: {rp.name} lacks target_file_hashes; re-run verify_lean.py."
            )
            continue
        target_matches = True
        for h_path, expected_sha in hashes.items():
            hp = pathlib.Path(h_path)
            if not hp.is_file():
                target_matches = False
                break
            try:
                if _sha256_file(hp) != expected_sha:
                    target_matches = False
                    break
            except OSError:
                target_matches = False
                break
        if not target_matches:
            stale_reasons.append(f"Lean report {rp.name} is stale: target source file hash changed since verification.")
            continue

        sig_path_str = lr.get("signature_contract")
        sig_sha = lr.get("signature_contract_sha256")
        if sig_path_str:
            if not sig_sha:
                stale_reasons.append(f"Lean report {rp.name} is stale: missing signature_contract_sha256.")
                continue
            sp = pathlib.Path(str(sig_path_str))
            if not sp.is_file():
                stale_reasons.append(f"Lean report {rp.name} is stale: signature contract missing ({sig_path_str}).")
                continue
            try:
                if _sha256_file(sp) != sig_sha:
                    stale_reasons.append(f"Lean report {rp.name} is stale: signature contract hash changed since verification.")
                    continue
            except OSError:
                stale_reasons.append(f"Lean report {rp.name} is stale: cannot read signature contract ({sig_path_str}).")
                continue

        if lr.get("signature_checked") is True:
            uncovered = lr.get("uncovered_signatures")
            if isinstance(uncovered, list) and uncovered:
                missing_reasons.append(
                    f"LEAN_SIGNATURES_NOT_FROZEN: {rp.name} has uncovered theorem(s): {uncovered}"
                )
        else:
            warnings.append(f"LEAN_NO_SIGNATURE_CONTRACT: {rp.name} did not run --expected-signatures.")

        declared_fingerprints.append((t_str, hashes, sig_sha))

    # Detect any undeclared failing report matching a declared target's exact current hashes/contract.
    if declared_fingerprints:
        for fp in all_files:
            if fp.suffix.lower() != ".json":
                continue
            rp = fp.resolve()
            if rp in seen_decl:
                continue
            try:
                ld = json.loads(rp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(ld, dict) or ld.get("schema") != "pulse-forge.lean-verify.v1":
                continue
            if ld.get("status") == "PASS":
                continue
            ld_target = str(ld.get("target", ""))
            ld_hashes = ld.get("target_file_hashes")
            ld_sig = ld.get("signature_contract_sha256")
            if not isinstance(ld_hashes, dict) or not ld_hashes:
                continue
            for decl_target, decl_hashes, decl_sig in declared_fingerprints:
                if ld_target == decl_target and ld_hashes == decl_hashes and ld_sig == decl_sig:
                    stale_reasons.append(
                        f"CURRENT_LEAN_FAILURE: undeclared failing report {rp.name} matches current {ld_target}."
                    )
                    break


def _evaluate_closure(
    lab_root: pathlib.Path,
    *,
    tag: str = "",
    round_num: int | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Single source of truth for round aggregation and live evidence freshness checks."""
    resolved_root = lab_root.resolve()
    if not resolved_root.is_dir():
        return {
            "status": "FAIL",
            "closure_decision": "NONE",
            "release_ready": False,
            "lab_root": str(resolved_root),
            "error": f"Lab directory not found: {resolved_root}",
        }

    scripts_dir = pathlib.Path(__file__).resolve().parent
    all_files = _iter_files_safe(resolved_root)

    all_verdict_entries: list[tuple[pathlib.Path, dict[str, Any], list[str], dict[str, Any]]] = []
    verdict_entries: list[tuple[pathlib.Path, dict[str, Any], list[str], dict[str, Any]]] = []
    for fp in all_files:
        if not (fp.name.startswith("audit_verdict") and fp.suffix == ".json"):
            continue
        try:
            vdata = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            bad_entry = (fp, {}, [f"Invalid JSON: {exc}"], {"schema_valid": False, "closure_decision": "INVALID_VERDICT"})
            all_verdict_entries.append(bad_entry)
            verdict_entries.append(bad_entry)
            continue
        if not isinstance(vdata, dict) or vdata.get("schema") != SCHEMA_VERSION:
            bad_schema = vdata.get("schema") if isinstance(vdata, dict) else type(vdata).__name__
            bad_entry = (
                fp,
                vdata if isinstance(vdata, dict) else {},
                [f"Invalid schema '{bad_schema}'; expected '{SCHEMA_VERSION}'."],
                {"schema_valid": False, "closure_decision": "INVALID_VERDICT"},
            )
            all_verdict_entries.append(bad_entry)
            verdict_entries.append(bad_entry)
            continue
        errs, meta = validate_verdict_data(vdata)
        entry = (fp, vdata, errs, meta)
        all_verdict_entries.append(entry)
        if tag and vdata.get("tag") != tag:
            continue
        if round_num is not None and vdata.get("round") != round_num:
            continue
        verdict_entries.append(entry)

    if not verdict_entries:
        return {
            "status": "NONE",
            "closure_decision": "NONE",
            "release_ready": False,
            "lab_root": str(resolved_root),
            "reason": "No matching audit_verdict*.json found.",
        }

    invalid_verdicts = [
        {"file": str(fp), "errors": errs}
        for fp, _, errs, meta in verdict_entries
        if not meta.get("schema_valid")
    ]
    if invalid_verdicts:
        return {
            "status": "FAIL",
            "closure_decision": "INVALID_VERDICT",
            "release_ready": False,
            "lab_root": str(resolved_root),
            "invalid_verdicts": invalid_verdicts,
        }

    # Aggregate ALL verdicts from the target round regardless of tag alphabetical order.
    target_round = round_num if round_num is not None else max(item[3].get("round", 0) for item in verdict_entries)
    round_entries = [item for item in verdict_entries if item[3].get("round", 0) == target_round]
    round_entries.sort(key=lambda item: (item[3].get("tag", ""), str(item[0])))

    red_entries = [
        item for item in round_entries
        if item[3]["light"] == "RED" or item[3]["open_counts"].get("P0", 0) > 0
    ]
    if red_entries:
        vp, _, _, vmeta = red_entries[0]
        return {
            "status": "VETOED",
            "closure_decision": "VETOED",
            "release_ready": False,
            "lab_root": str(resolved_root),
            "verdict_file": str(vp),
            "round": target_round,
            "light": "RED",
            "evidence_level": vmeta["evidence_level"],
            "open_p0_p1": max(item[3]["open_p0_p1"] for item in red_entries),
            "blocking_verdicts": [str(item[0].name) for item in red_entries],
        }

    yellow_entries = [
        item for item in round_entries
        if item[3]["light"] == "YELLOW" or item[3]["open_p0_p1"] > 0
    ]
    if yellow_entries:
        vp, _, _, vmeta = yellow_entries[0]
        return {
            "status": "REVISION_REQUIRED",
            "closure_decision": "REVISION_REQUIRED",
            "release_ready": False,
            "lab_root": str(resolved_root),
            "verdict_file": str(vp),
            "round": target_round,
            "light": "YELLOW",
            "evidence_level": vmeta["evidence_level"],
            "open_p0_p1": max(item[3]["open_p0_p1"] for item in yellow_entries),
            "blocking_verdicts": [str(item[0].name) for item in yellow_entries],
        }

    hollow_entries = [item for item in round_entries if item[3]["verified_claim_count"] == 0]
    if hollow_entries:
        vp, _, _, vmeta = hollow_entries[0]
        return {
            "status": "INCOMPLETE",
            "closure_decision": "INCOMPLETE",
            "release_ready": False,
            "lab_root": str(resolved_root),
            "verdict_file": str(vp),
            "round": target_round,
            "light": vmeta["light"],
            "evidence_level": vmeta["evidence_level"],
            "reason": "GREEN verdict lacks any non-empty verified_claims.",
        }

    # Index anchor receipts and live-verify manifests
    anchor_index: dict[str, pathlib.Path] = {}
    seal_manifests: list[tuple[pathlib.Path, dict[str, Any]]] = []
    for fp in all_files:
        if fp.parent.name != "manifests" or fp.suffix != ".json":
            continue
        try:
            obj = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            seal_manifests.append((fp, {"schema": "invalid"}))
            continue
        if not isinstance(obj, dict):
            continue
        schema = str(obj.get("schema", ""))
        if schema == "pulse-forge.anchor-receipt.v1":
            mp = obj.get("manifest_path")
            if isinstance(mp, str) and mp.strip():
                anchor_index[str(pathlib.Path(mp).resolve())] = fp.resolve()
                anchor_index.setdefault(pathlib.Path(mp).name, fp.resolve())
        elif schema in ("pulse-forge.oracle-seal.v1", "pulse-forge.split-seal.v1"):
            seal_manifests.append((fp, obj))

    missing_reasons: list[str] = []
    stale_reasons: list[str] = []
    closure_warnings: list[str] = []
    verified_manifests: list[str] = []
    live_root_hashes: dict[str, str] = {}

    if not seal_manifests:
        missing_reasons.append("No sealed oracle or split manifest found under manifests/.")
    else:
        for mp, mobj in seal_manifests:
            schema = str(mobj.get("schema", ""))
            if schema == "pulse-forge.oracle-seal.v1":
                verifier = scripts_dir / "seal_oracle.py"
            elif schema == "pulse-forge.split-seal.v1":
                verifier = scripts_dir / "seal_split.py"
            else:
                stale_reasons.append(f"Invalid manifest JSON: {mp}")
                continue
            resolved_m = str(mp.resolve())
            anc = anchor_index.get(resolved_m) or anchor_index.get(mp.name)
            cmd = [sys.executable, "-B", "-X", "utf8", str(verifier), "verify", "--manifest", resolved_m]
            if anc is not None:
                cmd.extend(["--anchor-file", str(anc)])
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if res.returncode != 0:
                stale_reasons.append(f"Manifest verification failed: {mp.name}")
                continue
            verified_manifests.append(mp.name)
            try:
                ver_json = json.loads(res.stdout)
                rh = str(ver_json.get("root_hash", ""))
                if rh:
                    live_root_hashes[mp.name] = rh
                    live_root_hashes[resolved_m] = rh
            except json.JSONDecodeError:
                pass

    # Pick the most conservative (lowest numeric) evidence_level independent of tag ordering.
    sorted_by_level = sorted(
        round_entries,
        key=lambda item: (
            _LEVEL_RANK.get(item[3]["evidence_level"], 99),
            item[3].get("tag", ""),
            str(item[0]),
        ),
    )
    primary_vp, primary_vdata, _, primary_vmeta = sorted_by_level[0]
    min_level = primary_vmeta["evidence_level"]
    distinct_levels = sorted({_LEVEL_RANK.get(item[3]["evidence_level"], 99) for item in round_entries})
    evidence_level_conflict = len(distinct_levels) > 1
    min_level_summaries = sorted(
        {
            str(item[1].get("summary", "")).strip()
            for item in sorted_by_level
            if item[3]["evidence_level"] == min_level and str(item[1].get("summary", "")).strip()
        }
    )
    allowed_scope = " | ".join(min_level_summaries) if min_level_summaries else str(primary_vdata.get("summary", ""))
    reviewer_scopes = [
        {
            "verdict": item[0].name,
            "tag": item[3].get("tag", ""),
            "evidence_level": item[3]["evidence_level"],
            "summary": str(item[1].get("summary", "")),
        }
        for item in sorted_by_level
    ]

    # Aggregate final_holdout accesses across ALL valid rounds up to target_round by split_id.
    holdout_history: dict[str, list[tuple[int, int, str]]] = collections.defaultdict(list)
    for av_fp, av_data, _, av_meta in all_verdict_entries:
        if not av_meta.get("schema_valid"):
            continue
        av_round = av_meta.get("round", 0)
        if av_round > target_round:
            continue
        sa = av_data.get("selection_audit")
        if isinstance(sa, dict) and sa.get("evaluation_split_role") == "final_holdout":
            sid = str(sa.get("split_id") or "__default_final_holdout__").strip() or "__default_final_holdout__"
            hac_val = sa.get("holdout_access_count")
            if type(hac_val) is int and hac_val >= 1:
                holdout_history[sid].append((av_round, hac_val, av_fp.name))

    for vp, vdata, _, vmeta in round_entries:
        declared_hashes = vdata.get("manifest_root_hashes")
        if isinstance(declared_hashes, dict):
            for key, expected_hash in declared_hashes.items():
                actual_hash = live_root_hashes.get(key) or live_root_hashes.get(pathlib.Path(key).name)
                if actual_hash is None:
                    missing_reasons.append(f"Declared manifest '{key}' not found in verified manifests ({vp.name}).")
                elif actual_hash != expected_hash:
                    stale_reasons.append(
                        f"Manifest root_hash mismatch for '{key}' ({vp.name}): expected={expected_hash} live={actual_hash}"
                    )

        ev_list = vdata.get("evidence_files")
        ev_items = [str(x) for x in ev_list if str(x).strip()] if isinstance(ev_list, list) else []
        if strict and not ev_items:
            missing_reasons.append(
                f"Strict closure requires non-empty 'evidence_files' referencing concrete run outputs ({vp.name})."
            )

        json_leaf_entries: list[tuple[str, tuple[str, ...], Decimal]] = []
        ev_hashes = vdata.get("evidence_sha256") if isinstance(vdata.get("evidence_sha256"), dict) else {}
        declared_ev_resolved: set[pathlib.Path] = set()
        substantive_evidence_count = 0
        vp_resolved = vp.resolve()
        for ef in ev_items:
            ep = pathlib.Path(ef)
            if not ep.is_absolute():
                ep = resolved_root / ep
            ep_resolved = ep.resolve()
            if not ep.is_file() or ep.stat().st_size == 0:
                missing_reasons.append(f"Missing or empty evidence file: {ef} ({vp.name})")
                continue
            is_self_ref_name = (
                ep_resolved == vp_resolved
                or (ep.name.startswith("audit_verdict") and ep.suffix.lower() == ".json")
            )
            if is_self_ref_name:
                if strict:
                    missing_reasons.append(f"SELF_REFERENTIAL_EVIDENCE: '{ef}' cannot serve as independent evidence ({vp.name}).")
                continue
            expected_sha = ev_hashes.get(ef) or ev_hashes.get(ep.name)
            if expected_sha:
                try:
                    actual_sha = _sha256_file(ep)
                    if actual_sha != expected_sha:
                        stale_reasons.append(f"Evidence file hash changed: {ef} ({vp.name})")
                except OSError:
                    missing_reasons.append(f"Unable to read evidence file: {ef} ({vp.name})")
            if ep.suffix.lower() == ".json":
                try:
                    jdoc = json.loads(ep.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    missing_reasons.append(f"EVIDENCE_INVALID_JSON: {ef} ({vp.name}): {exc}")
                    continue
                if isinstance(jdoc, dict) and str(jdoc.get("schema", "")) in _SELF_REF_SCHEMAS:
                    if strict:
                        missing_reasons.append(
                            f"SELF_REFERENTIAL_EVIDENCE: '{ef}' (schema={jdoc.get('schema')}) cannot serve as independent evidence ({vp.name})."
                        )
                    continue
                declared_ev_resolved.add(ep_resolved)
                substantive_evidence_count += 1
                if isinstance(jdoc, dict) and str(jdoc.get("schema", "")).startswith("pulse-forge."):
                    continue
                _extract_leaf_entries(jdoc, ep.stem.lower(), json_leaf_entries)
            else:
                declared_ev_resolved.add(ep_resolved)
                substantive_evidence_count += 1

        if strict and ev_items and substantive_evidence_count == 0:
            missing_reasons.append(
                f"NO_SUBSTANTIVE_EVIDENCE: {vp.name} requires at least one independent run output or verified Lean report in evidence_files."
            )

        # Evaluate explicit claim bindings before auto-matching claims (no blanket fallback).
        raw_claims = list(vdata.get("verified_claims", []))
        claim_bound_values: dict[int, list[tuple[str, Decimal, Decimal]]] = collections.defaultdict(list)
        claim_nonnum_covered: set[int] = set()
        eps = Decimal("1e-12")
        claim_bindings = vdata.get("claim_bindings")
        if isinstance(claim_bindings, list):
            for bind in claim_bindings:
                bf = str(bind.get("file", "")).strip()
                field = str(bind.get("field", "")).strip()
                bp = pathlib.Path(bf)
                if not bp.is_absolute():
                    bp = resolved_root / bp
                bp_resolved = bp.resolve()
                if strict and bp_resolved not in declared_ev_resolved:
                    missing_reasons.append(f"CLAIM_BINDING_FILE_UNDECLARED: {bf} is not listed in evidence_files ({vp.name})")
                    continue
                if not bp.is_file():
                    missing_reasons.append(f"CLAIM_BINDING_FILE_MISSING: {bf} ({vp.name})")
                    continue
                try:
                    bdoc = json.loads(bp.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    missing_reasons.append(f"CLAIM_BINDING_INVALID_JSON: {bf} ({vp.name}): {exc}")
                    continue
                live_val = _lookup_json_field(bdoc, field)
                if live_val is None:
                    missing_reasons.append(f"CLAIM_BINDING_FIELD_MISSING: {bf}:{field} ({vp.name})")
                    continue
                expected_val = bind["expected"]
                binding_ok = False
                is_numeric_bind = isinstance(expected_val, (int, float)) and not isinstance(expected_val, bool)
                exp_dec: Decimal | None = None
                tol_dec = Decimal("1e-6")
                if is_numeric_bind:
                    exp_dec = _to_decimal_exact(expected_val)
                    live_dec = _to_decimal_exact(live_val)
                    tol_raw = bind.get("tol")
                    tol_dec = _to_decimal_exact(tol_raw) if tol_raw is not None else Decimal("1e-6")
                    if exp_dec is not None and live_dec is not None and tol_dec is not None and abs(live_dec - exp_dec) <= tol_dec:
                        binding_ok = True
                    else:
                        stale_reasons.append(
                            f"CLAIM_BINDING_MISMATCH: {bf}:{field} (expected={expected_val}, live={live_val}, tol={tol_dec})."
                        )
                elif isinstance(expected_val, bool):
                    if type(live_val) is bool and live_val is expected_val:
                        binding_ok = True
                    else:
                        stale_reasons.append(
                            f"CLAIM_BINDING_MISMATCH: {bf}:{field} (expected={expected_val}, live={live_val})."
                        )
                elif type(live_val) is type(expected_val) and live_val == expected_val:
                    binding_ok = True
                else:
                    stale_reasons.append(
                        f"CLAIM_BINDING_MISMATCH: {bf}:{field} (expected={expected_val}, live={live_val})."
                    )

                if not binding_ok:
                    continue

                def _claim_num_tokens(text: str) -> list[tuple[Decimal, Decimal]]:
                    out_nums: list[tuple[Decimal, Decimal]] = []
                    for m in _TOKEN_RE.finditer(text):
                        if m.lastgroup == "num":
                            p = _parse_numeric_token(m.group(0))
                            if p is not None:
                                out_nums.append(p)
                    return out_nums

                if "claim" in bind and bind["claim"] is not None:
                    cref = bind["claim"]
                    target_indices: list[int] = []
                    if isinstance(cref, int) and 0 <= cref < len(raw_claims):
                        target_indices.append(cref)
                    elif isinstance(cref, str):
                        for ci, ct in enumerate(raw_claims):
                            if isinstance(ct, str) and ct == cref:
                                target_indices.append(ci)
                    for ci in target_indices:
                        ct = raw_claims[ci] if isinstance(raw_claims[ci], str) else ""
                        if is_numeric_bind and exp_dec is not None:
                            ntoks = _claim_num_tokens(ct)
                            if not ntoks:
                                claim_nonnum_covered.add(ci)
                            elif any(abs(nv - exp_dec) <= max(tol_dec, ntol) + eps for nv, ntol in ntoks):
                                claim_bound_values[ci].append((field.lower(), exp_dec, tol_dec))
                            else:
                                stale_reasons.append(
                                    f"CLAIM_TEXT_CONFLICTS_WITH_BINDING: claim[{ci}] in {vp.name} does not match "
                                    f"{bf}:{field}={expected_val} ({ct[:120]})."
                                )
                        else:
                            claim_nonnum_covered.add(ci)
                else:
                    field_l = field.lower()
                    leaf_l = field_l.rsplit(".", 1)[-1]
                    matched_any = False
                    for ci, ct in enumerate(raw_claims):
                        if not isinstance(ct, str) or not ct.strip():
                            continue
                        wset = _extract_claim_word_set(ct)
                        if is_numeric_bind and exp_dec is not None:
                            ntoks = _claim_num_tokens(ct)
                            agrees = any(abs(nv - exp_dec) <= max(tol_dec, ntol) + eps for nv, ntol in ntoks)
                            all_agree = bool(ntoks) and all(
                                abs(nv - exp_dec) <= max(tol_dec, ntol) + eps for nv, ntol in ntoks
                            )
                            word_match = (field_l in wset) or (leaf_l in wset)
                            if (agrees and word_match) or (
                                all_agree
                                and not _claim_has_conflicting_named_leaf(
                                    ct, wset, exp_dec, tol_dec, json_leaf_entries
                                )
                            ):
                                claim_bound_values[ci].append((field_l, exp_dec, tol_dec))
                                matched_any = True
                        else:
                            if field_l in wset or leaf_l in wset:
                                claim_nonnum_covered.add(ci)
                                matched_any = True
                    if not matched_any:
                        closure_warnings.append(
                            f"UNUSED_CLAIM_BINDING ({vp.name}): {bf}:{field}={expected_val} matched no claim text."
                        )

        # Automatic claim-to-JSON numeric verification (respecting explicit bindings)
        if strict:
            _check_claim_numbers_against_json(
                raw_claims,
                json_leaf_entries,
                claim_bound_values,
                claim_nonnum_covered,
                missing_reasons,
                stale_reasons,
                closure_warnings,
                vp.name,
            )

        lr_raw = vdata.get("lean_reports")
        declared_lean_reports = [str(x) for x in lr_raw if str(x).strip()] if isinstance(lr_raw, list) else []
        if strict and (
            (vdata.get("track") == "formal" and vdata.get("lean_verified") is True)
            or bool(declared_lean_reports)
        ):
            _check_lean_reports_freshness(
                all_files,
                resolved_root,
                ev_items,
                declared_lean_reports,
                missing_reasons,
                stale_reasons,
                closure_warnings,
            )

        sel_audit = vdata.get("selection_audit")
        if strict and isinstance(sel_audit, dict) and sel_audit.get("evaluation_split_role") == "final_holdout":
            sid = str(sel_audit.get("split_id") or "__default_final_holdout__").strip() or "__default_final_holdout__"
            recs = holdout_history.get(sid, [])
            rounds_seen = sorted({r for r, _, _ in recs})
            max_declared = max((h for _, h, _ in recs), default=0)
            eff_access = max(max_declared, len(rounds_seen))
            if eff_access > 1 and _LEVEL_RANK.get(min_level, 0) >= _LEVEL_RANK["L3"]:
                stale_reasons.append(
                    f"REPEATED_HOLDOUT_ACCESS_EXCEEDS_DECLARED_LEVEL: split '{sid}' ({vp.name}) has effective "
                    f"final_holdout access count {eff_access} across round(s) {rounds_seen}; "
                    "cap evidence_level at L2 or verify on an untouched holdout."
                )

    if stale_reasons:
        return {
            "status": "STALE",
            "closure_decision": "STALE",
            "release_ready": False,
            "lab_root": str(resolved_root),
            "verdict_file": str(primary_vp),
            "round": target_round,
            "light": primary_vmeta["light"],
            "evidence_level": min_level,
            "evidence_level_conflict": evidence_level_conflict,
            "reviewer_scopes": reviewer_scopes,
            "warnings": closure_warnings,
            "reasons": stale_reasons + missing_reasons,
        }

    if missing_reasons:
        return {
            "status": "INCOMPLETE",
            "closure_decision": "INCOMPLETE",
            "release_ready": False,
            "lab_root": str(resolved_root),
            "verdict_file": str(primary_vp),
            "round": target_round,
            "light": primary_vmeta["light"],
            "evidence_level": min_level,
            "evidence_level_conflict": evidence_level_conflict,
            "reviewer_scopes": reviewer_scopes,
            "warnings": closure_warnings,
            "reasons": missing_reasons,
        }

    return {
        "status": "PASS",
        "closure_decision": "READY_TO_CLOSE",
        "release_ready": True,
        "lab_root": str(resolved_root),
        "verdict_file": str(primary_vp),
        "round": target_round,
        "light": primary_vmeta["light"],
        "evidence_level": min_level,
        "allowed_scope": allowed_scope,
        "evidence_level_conflict": evidence_level_conflict,
        "reviewer_scopes": reviewer_scopes,
        "warnings": closure_warnings,
        "verified_claim_count": sum(item[3]["verified_claim_count"] for item in round_entries),
        "verified_manifests": verified_manifests,
        "round_verdicts": [item[0].name for item in round_entries],
    }


def evaluate_lab_closure(
    lab_root: pathlib.Path,
    *,
    tag: str = "",
    round_num: int | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Evaluate lab closure; when filtered by tag, still enforce global same-round vetoes."""
    if not tag:
        res = _evaluate_closure(lab_root, tag="", round_num=round_num, strict=strict)
        res["closure_scope"] = "global"
        return res

    filtered = _evaluate_closure(lab_root, tag=tag, round_num=round_num, strict=strict)
    eff_round = round_num if round_num is not None else filtered.get("round")
    global_res = _evaluate_closure(lab_root, tag="", round_num=eff_round, strict=strict)
    filt_dec = filtered.get("closure_decision")
    glob_dec = global_res.get("closure_decision")
    both_ready = (filt_dec == "READY_TO_CLOSE") and (glob_dec == "READY_TO_CLOSE")
    out = dict(filtered)
    out["closure_scope"] = "filtered"
    out["filtered_closure_decision"] = filt_dec
    out["global_closure_decision"] = glob_dec
    out["filtered_evidence_level"] = filtered.get("evidence_level")
    out["global_evidence_level"] = global_res.get("evidence_level")
    out["release_ready"] = both_ready
    if not both_ready and glob_dec != "READY_TO_CLOSE":
        out["closure_decision"] = glob_dec
        out["status"] = global_res.get("status", glob_dec)
        if global_res.get("blocking_verdicts"):
            out["blocking_verdicts"] = global_res["blocking_verdicts"]
    elif both_ready:
        f_lv = filtered.get("evidence_level")
        g_lv = global_res.get("evidence_level")
        if (
            isinstance(f_lv, str)
            and isinstance(g_lv, str)
            and _LEVEL_RANK.get(g_lv, 99) < _LEVEL_RANK.get(f_lv, 99)
        ):
            out["evidence_level"] = g_lv
            if "allowed_scope" in global_res:
                out["allowed_scope"] = global_res["allowed_scope"]
            out["evidence_level_conflict"] = True
            if global_res.get("reviewer_scopes"):
                out["reviewer_scopes"] = global_res["reviewer_scopes"]
    return out


def cmd_close(args: argparse.Namespace) -> int:
    """Verify live evidence files, manifests, anchor receipts, and Lean checks for lab closure."""
    result = evaluate_lab_closure(
        pathlib.Path(args.lab_root),
        tag=args.tag,
        round_num=args.round,
        strict=bool(args.strict),
    )
    ok = result.get("closure_decision") == "READY_TO_CLOSE"
    print(json.dumps(result, ensure_ascii=False), file=(sys.stdout if ok else sys.stderr))
    return 0 if ok else 1


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        print(json.dumps({"status": "FAIL", "error": f"INVALID_ARGUMENTS: {message}"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _JsonArgumentParser(description="Validate structured PulseForge audit verdicts and generate fix prompts.")
    sub = p.add_subparsers(dest="command", required=True)

    pt = sub.add_parser("template", help="Write a starter audit_verdict JSON template.")
    pt.add_argument("--track", required=True, choices=VALID_TRACKS)
    pt.add_argument("--tag", required=True)
    pt.add_argument("--round", type=int, default=1)
    pt.add_argument("--out", required=True)

    pv = sub.add_parser("validate", help="Validate verdict JSON schema and GREEN/RED consistency.")
    pv.add_argument("verdict_file")

    pc = sub.add_parser("close", help="Verify live manifests, anchor receipts, and evidence before closing a lab stage.")
    pc.add_argument("lab_root")
    pc.add_argument("--tag", default="")
    pc.add_argument("--round", type=int, default=None)
    pc.add_argument("--strict", action="store_true", help="Require compiler-checked Lean report for formal lean_verified=true verdicts.")

    pb = sub.add_parser("build-fix-prompt", help="Build a human-voiced fix prompt from OPEN issues.")
    pb.add_argument("--verdict", required=True)
    pb.add_argument("--out", required=True)
    pb.add_argument("--oracle-manifest", default="")
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        parser = build_parser()
        args = parser.parse_args(argv)
        if args.command == "template":
            return cmd_template(args)
        if args.command == "validate":
            return cmd_validate(args)
        if args.command == "close":
            return cmd_close(args)
        return cmd_build_fix_prompt(args)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
