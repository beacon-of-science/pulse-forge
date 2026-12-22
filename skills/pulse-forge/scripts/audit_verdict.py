#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Structured audit verdict schema validator and fix-prompt builder for PulseForge.

Zero third-party dependencies (Python 3.10+ stdlib only).
Schema: `pulse-forge.audit-verdict.v1`

Subcommands:
  - `template`: write a starter verdict JSON file.
  - `validate`: validate schema, enums, and GREEN/RED consistency rules.
  - `build-fix-prompt`: generate a first-person human PI fix brief from OPEN
    issues in a validated verdict JSON (passes IDENTITY_SHIELD).
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import pathlib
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

    if not isinstance(data.get("verified_claims"), list) or not all(
        isinstance(x, str) for x in data.get("verified_claims", [])
    ):
        errors.append("'verified_claims' must be a list of strings.")
    if not isinstance(data.get("next_actions"), list) or not all(
        isinstance(x, str) for x in data.get("next_actions", [])
    ):
        errors.append("'next_actions' must be a list of strings.")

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
    release_ready = bool(
        schema_valid
        and light == "GREEN"
        and seal_verified is True
        and open_high == 0
        and lean_verified is not False
        and anchor_verified is not False
    )
    if not schema_valid:
        closure_decision = "INVALID_VERDICT"
    elif release_ready:
        closure_decision = "READY_TO_CLOSE"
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
        "open_counts": {s: open_counts[s] for s in VALID_SEVERITIES},
        "open_total": sum(open_counts.values()),
        "open_p0_p1": open_high,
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
    return cmd_build_fix_prompt(args)


if __name__ == "__main__":
    sys.exit(main())
