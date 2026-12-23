#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Read-only status dashboard for a PulseForge lab directory.

Zero third-party dependencies (Python 3.10+ stdlib only).
Safely skips symlinks and Windows directory junctions (reparse points).
Reports:
  - All `logs/session_*.json` runs (backend, role, stance, tag, model, state, elapsed, tokens, exit code)
  - All `manifests/*.json` seals (auto-dispatches `seal_oracle.py` vs `seal_split.py`, checks root_hash, lineage & anchor receipts)
  - All `audit_verdict*.json` files (`pulse-forge.audit-verdict.v1` schema validation & light/level summary)
  - Optional `lean_verify*.json` files (`pulse-forge.lean-verify.v1` compiler gate summaries)
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import stat
import subprocess
import sys
from typing import Any

_SCRIPTS_DIR = str(pathlib.Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import audit_verdict  # noqa: E402

REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)


def is_link_or_junction(path: pathlib.Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if getattr(st, "st_file_attributes", 0) & REPARSE_ATTR:
        return True
    if hasattr(path, "is_junction") and path.is_junction():
        return True
    return False


def iter_files_safe(root: pathlib.Path) -> list[pathlib.Path]:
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
            if is_link_or_junction(ep):
                continue
            if entry.is_dir(follow_symlinks=False):
                dirs_next.append(ep)
            elif entry.is_file(follow_symlinks=False):
                found.append(ep)
        for d in reversed(dirs_next):
            stack.append(d)
    return found


def extract_token_usage(stream_path: pathlib.Path) -> dict[str, int] | None:
    if not stream_path.is_file():
        return None
    try:
        text = stream_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    last_usage: dict[str, int] | None = None
    for line in text.splitlines():
        if '"turn.completed"' not in line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        usage = obj.get("usage")
        if isinstance(usage, dict):
            last_usage = {
                "input_tokens": int(usage.get("input_tokens", 0)),
                "output_tokens": int(usage.get("output_tokens", 0)),
            }
    return last_usage


def _index_anchor_receipts(all_files: list[pathlib.Path]) -> dict[str, pathlib.Path]:
    by_manifest_path: dict[str, pathlib.Path] = {}
    for fp in all_files:
        if fp.parent.name != "manifests" or fp.suffix != ".json":
            continue
        try:
            obj = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(obj, dict) and obj.get("schema") == "pulse-forge.anchor-receipt.v1":
            mp = obj.get("manifest_path")
            if isinstance(mp, str) and mp.strip():
                by_manifest_path[str(pathlib.Path(mp).resolve())] = fp.resolve()
                by_manifest_path.setdefault(pathlib.Path(mp).name, fp.resolve())
    return by_manifest_path


def verify_manifest_live(
    manifest_path: pathlib.Path,
    scripts_dir: pathlib.Path,
    anchor_index: dict[str, pathlib.Path],
) -> dict[str, Any]:
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"manifest": str(manifest_path), "schema": "unknown", "status": "FAIL", "error": str(exc)}

    schema = str(data.get("schema", ""))
    if schema == "pulse-forge.anchor-receipt.v1":
        return {"manifest": str(manifest_path), "schema": schema, "status": "SKIP"}
    if schema == "pulse-forge.split-seal.v1":
        verifier = scripts_dir / "seal_split.py"
    elif schema == "pulse-forge.oracle-seal.v1":
        verifier = scripts_dir / "seal_oracle.py"
    else:
        return {"manifest": str(manifest_path), "schema": schema or "unknown", "status": "SKIP"}

    resolved_m = str(manifest_path.resolve())
    anchor_path = anchor_index.get(resolved_m) or anchor_index.get(manifest_path.name)
    cmd = [sys.executable, "-B", "-X", "utf8", str(verifier), "verify", "--manifest", resolved_m]
    if anchor_path is not None:
        cmd.extend(["--anchor-file", str(anchor_path)])

    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    raw = (res.stdout if res.returncode == 0 else res.stderr).strip()
    anchor_verified: bool | None = None
    try:
        parsed_ver = json.loads(raw)
        if isinstance(parsed_ver, dict):
            anchor_verified = parsed_ver.get("anchor_verified")
    except json.JSONDecodeError:
        pass
    return {
        "manifest": str(manifest_path),
        "schema": schema,
        "status": "PASS" if res.returncode == 0 else "FAIL",
        "root_hash": data.get("root_hash"),
        "anchor_file": str(anchor_path) if anchor_path else None,
        "anchor_verified": anchor_verified,
        "has_lineage": bool(data.get("lineage")),
        "parent_manifest": data.get("lineage", {}).get("parent_manifest") if isinstance(data.get("lineage"), dict) else None,
        "detail": raw,
    }


def validate_verdict_live(verdict_path: pathlib.Path, scripts_dir: pathlib.Path) -> dict[str, Any]:
    verifier = scripts_dir / "audit_verdict.py"
    res = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(verifier), "validate", str(verdict_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    raw = (res.stdout if res.returncode == 0 else res.stderr).strip()
    parsed: dict[str, Any] = {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = {"errors": [raw or "Failed to parse validator output."]}
    raw_round = parsed.get("round", 0)
    safe_round = raw_round if type(raw_round) is int else 0
    return {
        "verdict_file": str(verdict_path),
        "valid": res.returncode == 0,
        "schema_valid": bool(parsed.get("schema_valid", res.returncode == 0)),
        "release_ready": bool(parsed.get("release_ready", False)),
        "closure_decision": parsed.get("closure_decision", "INVALID_VERDICT" if res.returncode != 0 else "UNKNOWN"),
        "status": "PASS" if res.returncode == 0 else "FAIL",
        "tag": parsed.get("tag", verdict_path.stem) if isinstance(parsed.get("tag"), str) else verdict_path.stem,
        "track": parsed.get("track", "") if isinstance(parsed.get("track"), str) else "",
        "round": safe_round,
        "light": parsed.get("light", "?"),
        "evidence_level": parsed.get("evidence_level", "?"),
        "open_counts": parsed.get("open_counts", {}),
        "open_p0_p1": parsed.get("open_p0_p1", 0),
        "open_total": parsed.get("open_total", 0),
        "warnings": parsed.get("warnings", []),
        "errors": parsed.get("errors", []),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only status overview for a PulseForge lab directory.")
    parser.add_argument("lab_root", help="Path to the PulseForge lab root directory.")
    parser.add_argument("--json", action="store_true", help="Output structured JSON.")
    parser.add_argument("--require-ready", action="store_true", help="Exit 1 unless manifests PASS and verdict_status is READY_TO_CLOSE.")
    args = parser.parse_args(argv)

    lab_root = pathlib.Path(args.lab_root).resolve()
    if not lab_root.is_dir():
        print(f"Lab directory not found: {lab_root}", file=sys.stderr)
        return 1

    scripts_dir = pathlib.Path(__file__).resolve().parent
    all_files = iter_files_safe(lab_root)

    sessions: list[dict[str, Any]] = []
    manifests: list[dict[str, Any]] = []
    verdicts: list[dict[str, Any]] = []
    lean_checks: list[dict[str, Any]] = []
    anchor_index = _index_anchor_receipts(all_files)

    for fp in all_files:
        if fp.parent.name == "logs" and fp.name.startswith("session_") and fp.suffix == ".json":
            try:
                meta = json.loads(fp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if meta.get("schema") != "pulse-forge.session.v1":
                continue
            stream_p = pathlib.Path(meta.get("stream_jsonl", ""))
            usage = extract_token_usage(stream_p) if meta.get("stream_jsonl") else None
            has_manifest = bool(meta.get("sealed_manifest"))
            run_state = meta.get("state", "")
            preflight_chk = meta.get("preflight_seal_check") or ("UNKNOWN" if has_manifest else "SKIPPED")
            postflight_chk = meta.get("postflight_seal_check") or (
                ("NOT_RUN" if run_state == "DRY_RUN" else "UNKNOWN") if has_manifest else "SKIPPED"
            )
            sessions.append({
                "tag": meta.get("tag", ""),
                "backend": meta.get("backend", "codex"),
                "model": meta.get("model", ""),
                "role": meta.get("role", ""),
                "stance": meta.get("stance"),
                "state": run_state,
                "session_id": meta.get("session_id", ""),
                "exit_code": meta.get("exit_code"),
                "backend_exit_code": meta.get("backend_exit_code"),
                "elapsed_sec": meta.get("elapsed_sec"),
                "sandbox": meta.get("sandbox", ""),
                "preflight_seal_check": preflight_chk,
                "postflight_seal_check": postflight_chk,
                "seal_error": meta.get("seal_error"),
                "visible_inputs": meta.get("visible_inputs"),
                "input_tokens": usage["input_tokens"] if usage else None,
                "output_tokens": usage["output_tokens"] if usage else None,
                "updated_at_utc": meta.get("updated_at_utc", ""),
            })
        elif fp.parent.name == "manifests" and fp.suffix == ".json":
            m_res = verify_manifest_live(fp, scripts_dir, anchor_index)
            if m_res.get("schema") != "pulse-forge.anchor-receipt.v1":
                manifests.append(m_res)
        elif fp.name.startswith("audit_verdict") and fp.suffix == ".json":
            verdicts.append(validate_verdict_live(fp, scripts_dir))
        elif fp.name.startswith("lean_verify") and fp.suffix == ".json":
            try:
                ldata = json.loads(fp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                lean_checks.append({"file": str(fp), "status": "FAIL", "error": "invalid json"})
                continue
            if isinstance(ldata, dict) and ldata.get("schema") == "pulse-forge.lean-verify.v1":
                lean_checks.append({
                    "file": str(fp),
                    "target": ldata.get("target", ""),
                    "mode": ldata.get("mode", ""),
                    "status": ldata.get("status", "FAIL"),
                    "compiler_checked": bool(ldata.get("compiler_checked", False)),
                    "violation_count": len(ldata.get("static_violations", []) or []),
                    "forbidden_count": len(ldata.get("forbidden_axioms", []) or []),
                })

    sessions.sort(key=lambda s: s.get("updated_at_utc", ""))
    manifests.sort(key=lambda m: m.get("manifest", ""))
    verdicts.sort(key=lambda v: (v.get("round") if type(v.get("round")) is int else 0, str(v.get("tag", ""))))
    lean_checks.sort(key=lambda lc: lc.get("file", ""))

    has_seal_fail = any(m["status"] == "FAIL" for m in manifests)
    has_verdict_fail = any(not v["valid"] for v in verdicts)
    has_lean_fail = any(lc["status"] != "PASS" for lc in lean_checks)

    seal_status = "FAIL" if has_seal_fail else ("PASS" if manifests else "NONE")
    verdict_schema_status = "FAIL" if has_verdict_fail else ("PASS" if verdicts else "NONE")
    closure_summary: dict[str, Any] | None = None
    if not verdicts:
        verdict_status = "NONE"
    elif has_verdict_fail:
        verdict_status = "FAIL"
    else:
        closure_summary = audit_verdict.evaluate_lab_closure(lab_root, strict=True)
        verdict_status = str(closure_summary.get("closure_decision", "INCOMPLETE"))

    summary = {
        "lab_root": str(lab_root),
        "session_count": len(sessions),
        "manifest_count": len(manifests),
        "verdict_count": len(verdicts),
        "lean_check_count": len(lean_checks),
        "seal_status": seal_status,
        "verdict_schema_status": verdict_schema_status,
        "verdict_status": verdict_status,
        "lean_status": "FAIL" if has_lean_fail else ("PASS" if lean_checks else "NONE"),
        "sessions": sessions,
        "manifests": manifests,
        "verdicts": verdicts,
        "lean_checks": lean_checks,
        "warnings": closure_summary.get("warnings", []) if isinstance(closure_summary, dict) else [],
        "closure_reasons": closure_summary.get("reasons", []) if isinstance(closure_summary, dict) else [],
    }

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"Lab: {lab_root}")
        print(f"Sessions ({len(sessions)}):")
        if not sessions:
            print("  (none)")
        for s in sessions:
            tok = (
                f"in={s['input_tokens']} out={s['output_tokens']}"
                if s["input_tokens"] is not None
                else "tokens=n/a"
            )
            el = f"{s['elapsed_sec']}s" if s.get("elapsed_sec") is not None else "n/a"
            role_label = f"{s['role']}:{s['stance']}" if s.get("stance") else s["role"]
            backend_label = s.get("backend") or "codex"
            print(
                f"  - [{role_label} | {backend_label}] {s['tag']} | {s['state']} | exit={s['exit_code']} | "
                f"elapsed={el} | {tok} | seal={s['preflight_seal_check']}/{s['postflight_seal_check']} | sid={s['session_id'] or '-'}"
            )
        print(f"Manifests ({len(manifests)}):")
        if not manifests:
            print("  (none)")
        for m in manifests:
            name = pathlib.Path(m["manifest"]).name
            lin = " [evolved]" if m.get("has_lineage") else ""
            rh = f" [root={m['root_hash'][:12]}]" if isinstance(m.get("root_hash"), str) and m.get("root_hash") else ""
            anc = ""
            if m.get("anchor_file"):
                anc = " [anchored]" if m.get("anchor_verified") else " [ANCHOR_FAIL]"
            print(f"  - {name} ({m['schema']}){lin}{rh}{anc}: {m['status']}")
        print(f"Verdicts ({len(verdicts)}):")
        if not verdicts:
            print("  (none)")
        for v in verdicts:
            oc = v.get("open_counts", {})
            p0 = oc.get("P0", 0)
            p1 = oc.get("P1", 0)
            tot = v.get("open_total", 0)
            print(
                f"  - r{v['round']} {v['tag']} | {v['light']} ({v['evidence_level']}) | "
                f"open P0={p0} P1={p1} total={tot} | valid={v['valid']}"
            )
        if lean_checks:
            print(f"Lean Checks ({len(lean_checks)}):")
            for lc in lean_checks:
                print(
                    f"  - {pathlib.Path(lc['file']).name} ({lc.get('mode', '')}) | "
                    f"compiler={lc.get('compiler_checked')} | violations={lc.get('violation_count')} | "
                    f"forbidden={lc.get('forbidden_count')} | {lc.get('status')}"
                )

    not_ready = args.require_ready and (seal_status != "PASS" or verdict_status != "READY_TO_CLOSE" or has_lean_fail)
    return 1 if (has_seal_fail or has_verdict_fail or has_lean_fail or not_ready) else 0


if __name__ == "__main__":
    sys.exit(main())
