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
import json
import os
import pathlib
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


def cmd_close(args: argparse.Namespace) -> int:
    """Verify live evidence files, manifests, anchor receipts, and Lean checks for lab closure."""
    lab_root = pathlib.Path(args.lab_root).resolve()
    if not lab_root.is_dir():
        print(
            json.dumps(
                {
                    "status": "FAIL",
                    "closure_decision": "NONE",
                    "release_ready": False,
                    "error": f"Lab directory not found: {lab_root}",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    scripts_dir = pathlib.Path(__file__).resolve().parent
    all_files = _iter_files_safe(lab_root)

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
        if args.tag and vdata.get("tag") != args.tag:
            continue
        if args.round is not None and vdata.get("round") != args.round:
            continue
        errs, meta = validate_verdict_data(vdata)
        verdict_entries.append((fp, vdata, errs, meta))

    if not verdict_entries:
        print(
            json.dumps(
                {
                    "status": "NONE",
                    "closure_decision": "NONE",
                    "release_ready": False,
                    "lab_root": str(lab_root),
                    "reason": "No matching audit_verdict*.json found.",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    invalid_verdicts = [
        {"file": str(fp), "errors": errs}
        for fp, _, errs, meta in verdict_entries
        if not meta.get("schema_valid")
    ]
    if invalid_verdicts:
        print(
            json.dumps(
                {
                    "status": "FAIL",
                    "closure_decision": "INVALID_VERDICT",
                    "release_ready": False,
                    "lab_root": str(lab_root),
                    "invalid_verdicts": invalid_verdicts,
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    verdict_entries.sort(key=lambda item: (item[3].get("round", 0), item[3].get("tag", "")))
    vp, vdata, _, vmeta = verdict_entries[-1]

    if vmeta["light"] == "RED":
        print(
            json.dumps(
                {
                    "status": "VETOED",
                    "closure_decision": "VETOED",
                    "release_ready": False,
                    "verdict_file": str(vp),
                    "light": "RED",
                    "evidence_level": vmeta["evidence_level"],
                    "open_p0_p1": vmeta["open_p0_p1"],
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    if vmeta["light"] == "YELLOW":
        print(
            json.dumps(
                {
                    "status": "REVISION_REQUIRED",
                    "closure_decision": "REVISION_REQUIRED",
                    "release_ready": False,
                    "verdict_file": str(vp),
                    "light": "YELLOW",
                    "evidence_level": vmeta["evidence_level"],
                    "open_p0_p1": vmeta["open_p0_p1"],
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    if vmeta["verified_claim_count"] == 0:
        print(
            json.dumps(
                {
                    "status": "INCOMPLETE",
                    "closure_decision": "INCOMPLETE",
                    "release_ready": False,
                    "verdict_file": str(vp),
                    "light": vmeta["light"],
                    "evidence_level": vmeta["evidence_level"],
                    "reason": "GREEN verdict lacks any non-empty verified_claims.",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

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

    declared_hashes = vdata.get("manifest_root_hashes")
    if isinstance(declared_hashes, dict):
        for key, expected_hash in declared_hashes.items():
            actual_hash = live_root_hashes.get(key) or live_root_hashes.get(pathlib.Path(key).name)
            if actual_hash is None:
                missing_reasons.append(f"Declared manifest '{key}' not found in verified manifests.")
            elif actual_hash != expected_hash:
                stale_reasons.append(f"Manifest root_hash mismatch for '{key}': expected={expected_hash} live={actual_hash}")

    evidence_files = vdata.get("evidence_files")
    if isinstance(evidence_files, list):
        for ef in evidence_files:
            ep = pathlib.Path(ef)
            if not ep.is_absolute():
                ep = lab_root / ep
            if not ep.is_file() or ep.stat().st_size == 0:
                missing_reasons.append(f"Missing or empty evidence file: {ef}")

    if args.strict and vdata.get("track") == "formal" and vdata.get("lean_verified") is True:
        lean_reports: list[dict[str, Any]] = []
        for fp in all_files:
            if fp.name.startswith("lean_verify") and fp.suffix == ".json":
                try:
                    ld = json.loads(fp.read_text(encoding="utf-8"))
                    if isinstance(ld, dict) and ld.get("schema") == "pulse-forge.lean-verify.v1":
                        lean_reports.append(ld)
                except (OSError, json.JSONDecodeError):
                    continue
        passing_lean = [lr for lr in lean_reports if lr.get("status") == "PASS" and lr.get("compiler_checked") is True]
        if not passing_lean:
            missing_reasons.append("No passing compiler-checked lean_verify*.json found for formal GREEN verdict.")
        else:
            for lr in passing_lean:
                t_str = str(lr.get("target", ""))
                if t_str and not pathlib.Path(t_str).exists():
                    stale_reasons.append(f"Lean verification target missing: {t_str}")

    if stale_reasons:
        print(
            json.dumps(
                {
                    "status": "STALE",
                    "closure_decision": "STALE",
                    "release_ready": False,
                    "verdict_file": str(vp),
                    "light": vmeta["light"],
                    "evidence_level": vmeta["evidence_level"],
                    "reasons": stale_reasons + missing_reasons,
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    if missing_reasons:
        print(
            json.dumps(
                {
                    "status": "INCOMPLETE",
                    "closure_decision": "INCOMPLETE",
                    "release_ready": False,
                    "verdict_file": str(vp),
                    "light": vmeta["light"],
                    "evidence_level": vmeta["evidence_level"],
                    "reasons": missing_reasons,
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    print(
        json.dumps(
            {
                "status": "PASS",
                "closure_decision": "READY_TO_CLOSE",
                "release_ready": True,
                "lab_root": str(lab_root),
                "verdict_file": str(vp),
                "light": vmeta["light"],
                "evidence_level": vmeta["evidence_level"],
                "allowed_scope": vdata.get("summary", ""),
                "verified_claim_count": vmeta["verified_claim_count"],
                "verified_manifests": verified_manifests,
            },
            ensure_ascii=False,
        )
    )
    return 0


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
