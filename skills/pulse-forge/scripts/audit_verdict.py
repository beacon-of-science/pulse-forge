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
        if not isinstance(cb, list) or not all(isinstance(item, dict) for item in cb):
            errors.append("'claim_bindings' must be a list of objects when provided.")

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

    release_ready = bool(
        schema_valid
        and light == "GREEN"
        and seal_verified is True
        and open_high == 0
        and verified_claim_count > 0
        and lean_verified is not False
        and anchor_verified is not False
    )
    if not schema_valid:
        closure_decision = "INVALID_VERDICT"
    elif release_ready:
        closure_decision = "READY_TO_CLOSE"
    elif light == "GREEN" and verified_claim_count == 0:
        closure_decision = "INCOMPLETE"
    elif light == "YELLOW":
        closure_decision = "REVISION_REQUIRED"
    else:
        closure_decision = "VETOED"

    meta = {
        "schema_valid": schema_valid,
        "release_ready": release_ready,
        "closure_decision": closure_decision,
        "tag": data.get("tag", ""),
        "track": data.get("track", ""),
        "round": data.get("round", 0),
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
            "SHA-256 manifests matched with zero drift."
        ],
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


_NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])([+-]?\d+(?:\.\d+)?)(?![A-Za-z0-9_])")


def _sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _extract_numeric_leaves(obj: Any, out: dict[str, list[float]]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, bool):
                continue
            if isinstance(v, (int, float)) and math.isfinite(float(v)):
                out.setdefault(str(k).strip().lower(), []).append(float(v))
            else:
                _extract_numeric_leaves(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _extract_numeric_leaves(item, out)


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


def _check_claim_numbers_against_json(
    claims: list[str],
    json_leaves: dict[str, list[float]],
    stale_reasons: list[str],
    verdict_name: str,
) -> None:
    if not json_leaves:
        return
    for claim in claims:
        claim_l = claim.lower()
        nums: list[tuple[float, float]] = []
        for m in _NUM_TOKEN_RE.finditer(claim):
            raw = m.group(1)
            decimals = len(raw.split(".", 1)[1]) if "." in raw else 0
            tol = max(0.5 * (10.0 ** (-decimals)), 1e-6)
            try:
                nums.append((float(raw), tol))
            except ValueError:
                continue
        if not nums:
            continue
        for key_l, live_vals in json_leaves.items():
            if len(key_l) < 2 or not re.search(rf"(?<![A-Za-z0-9_]){re.escape(key_l)}(?![A-Za-z0-9_])", claim_l):
                continue
            # Require at least one numeric token in the claim to match a live value of the named key.
            matched = any(
                abs(num_val - live_v) <= tol + 1e-12
                for num_val, tol in nums
                for live_v in live_vals
            )
            if not matched:
                stale_reasons.append(
                    f"Claim metric mismatch in {verdict_name}: '{key_l}' live values={live_vals} do not match claim '{claim[:120]}'."
                )


def _check_lean_reports_freshness(
    all_files: list[pathlib.Path],
    lab_root: pathlib.Path,
    declared_evidence: list[str],
    missing_reasons: list[str],
    stale_reasons: list[str],
) -> None:
    seen_paths: set[pathlib.Path] = set()
    lean_reports: list[tuple[pathlib.Path, dict[str, Any]]] = []
    candidates = [fp for fp in all_files if fp.name.startswith("lean_verify") and fp.suffix == ".json"]
    for ef in declared_evidence:
        ep = pathlib.Path(ef)
        if not ep.is_absolute():
            ep = lab_root / ep
        if ep.suffix == ".json" and ep.is_file():
            candidates.append(ep)

    for fp in candidates:
        rp = fp.resolve()
        if rp in seen_paths:
            continue
        seen_paths.add(rp)
        try:
            ld = json.loads(rp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(ld, dict) and ld.get("schema") == "pulse-forge.lean-verify.v1":
            lean_reports.append((rp, ld))

    if not lean_reports:
        missing_reasons.append("No lean_verify*.json report found for formal GREEN verdict.")
        return

    # Track whether any report matches the current target/contract and fails.
    fresh_pass_count = 0
    current_fail_targets: set[str] = set()
    for rp, lr in lean_reports:
        t_str = str(lr.get("target", ""))
        t_exists = bool(t_str and pathlib.Path(t_str).exists())
        hashes = lr.get("target_file_hashes")
        target_matches = t_exists
        if target_matches and isinstance(hashes, dict) and hashes:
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

        sig_path_str = lr.get("signature_contract")
        sig_sha = lr.get("signature_contract_sha256")
        sig_matches = True
        if sig_path_str and sig_sha:
            sp = pathlib.Path(str(sig_path_str))
            if not sp.is_file():
                sig_matches = False
            else:
                try:
                    if _sha256_file(sp) != sig_sha:
                        sig_matches = False
                except OSError:
                    sig_matches = False

        status = lr.get("status")
        if status != "PASS":
            if target_matches and sig_matches:
                current_fail_targets.add(t_str or rp.name)
                stale_reasons.append(f"Current Lean verification failed: {rp.name} (target={t_str}).")
            continue

        if lr.get("compiler_checked") is not True:
            continue
        if not t_exists:
            stale_reasons.append(f"Lean verification target missing: {t_str}")
            continue
        if not target_matches:
            stale_reasons.append(f"Lean report {rp.name} is stale: target source file hash changed since verification.")
            continue
        if not sig_matches:
            stale_reasons.append(f"Lean report {rp.name} is stale: signature contract hash changed since verification.")
            continue
        fresh_pass_count += 1

    if fresh_pass_count == 0 and not current_fail_targets and not stale_reasons:
        stale_reasons.append("No fresh compiler-checked passing Lean report matches the current source files.")
    elif current_fail_targets:
        fresh_pass_count = 0


def evaluate_lab_closure(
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

    verdict_entries: list[tuple[pathlib.Path, dict[str, Any], list[str], dict[str, Any]]] = []
    for fp in all_files:
        if not (fp.name.startswith("audit_verdict") and fp.suffix == ".json"):
            continue
        try:
            vdata = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            verdict_entries.append((fp, {}, [f"Invalid JSON: {exc}"], {"schema_valid": False, "closure_decision": "INVALID_VERDICT"}))
            continue
        if not isinstance(vdata, dict) or vdata.get("schema") != SCHEMA_VERSION:
            continue
        if tag and vdata.get("tag") != tag:
            continue
        if round_num is not None and vdata.get("round") != round_num:
            continue
        errs, meta = validate_verdict_data(vdata)
        verdict_entries.append((fp, vdata, errs, meta))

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

    primary_vp, primary_vdata, _, primary_vmeta = round_entries[0]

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

        json_leaves: dict[str, list[float]] = {}
        ev_hashes = vdata.get("evidence_sha256") if isinstance(vdata.get("evidence_sha256"), dict) else {}
        for ef in ev_items:
            ep = pathlib.Path(ef)
            if not ep.is_absolute():
                ep = resolved_root / ep
            if not ep.is_file() or ep.stat().st_size == 0:
                missing_reasons.append(f"Missing or empty evidence file: {ef} ({vp.name})")
                continue
            expected_sha = ev_hashes.get(ef) or ev_hashes.get(ep.name)
            if expected_sha:
                try:
                    actual_sha = _sha256_file(ep)
                    if actual_sha != expected_sha:
                        stale_reasons.append(f"Evidence file hash changed: {ef} ({vp.name})")
                except OSError:
                    missing_reasons.append(f"Unable to read evidence file: {ef} ({vp.name})")
            if ep.suffix.lower() == ".json" and not ep.name.startswith("lean_verify"):
                try:
                    jdoc = json.loads(ep.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(jdoc, dict) and str(jdoc.get("schema", "")).startswith("pulse-forge."):
                    continue
                _extract_numeric_leaves(jdoc, json_leaves)

        # Explicit claim bindings
        claim_bindings = vdata.get("claim_bindings")
        if isinstance(claim_bindings, list):
            for bind in claim_bindings:
                bf = str(bind.get("file", "")).strip()
                field = str(bind.get("field", "")).strip()
                if not bf or not field or "expected" not in bind:
                    continue
                bp = pathlib.Path(bf)
                if not bp.is_absolute():
                    bp = resolved_root / bp
                if not bp.is_file():
                    missing_reasons.append(f"Missing claim binding file: {bf} ({vp.name})")
                    continue
                try:
                    bdoc = json.loads(bp.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    stale_reasons.append(f"Invalid JSON in claim binding file: {bf} ({vp.name})")
                    continue
                live_val = _lookup_json_field(bdoc, field)
                expected_val = bind["expected"]
                if isinstance(expected_val, (int, float)) and not isinstance(expected_val, bool):
                    tol = float(bind.get("tol", 1e-6))
                    if not isinstance(live_val, (int, float)) or isinstance(live_val, bool) or abs(float(live_val) - float(expected_val)) > tol:
                        stale_reasons.append(
                            f"Claim binding mismatch in {bf}:{field} (expected={expected_val}, live={live_val})."
                        )
                elif live_val != expected_val:
                    stale_reasons.append(
                        f"Claim binding mismatch in {bf}:{field} (expected={expected_val}, live={live_val})."
                    )

        # Automatic claim-to-JSON numeric drift check
        claims_list = [c for c in vdata.get("verified_claims", []) if isinstance(c, str) and c.strip()]
        _check_claim_numbers_against_json(claims_list, json_leaves, stale_reasons, vp.name)

        if strict and vdata.get("track") == "formal" and vdata.get("lean_verified") is True:
            _check_lean_reports_freshness(all_files, resolved_root, ev_items, missing_reasons, stale_reasons)

    if stale_reasons:
        return {
            "status": "STALE",
            "closure_decision": "STALE",
            "release_ready": False,
            "lab_root": str(resolved_root),
            "verdict_file": str(primary_vp),
            "round": target_round,
            "light": primary_vmeta["light"],
            "evidence_level": primary_vmeta["evidence_level"],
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
            "evidence_level": primary_vmeta["evidence_level"],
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
        "evidence_level": primary_vmeta["evidence_level"],
        "allowed_scope": primary_vdata.get("summary", ""),
        "verified_claim_count": sum(item[3]["verified_claim_count"] for item in round_entries),
        "verified_manifests": verified_manifests,
        "round_verdicts": [item[0].name for item in round_entries],
    }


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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Validate structured PulseForge audit verdicts and generate fix prompts.")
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
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "template":
        return cmd_template(args)
    if args.command == "validate":
        return cmd_validate(args)
    if args.command == "close":
        return cmd_close(args)
    return cmd_build_fix_prompt(args)


if __name__ == "__main__":
    sys.exit(main())
