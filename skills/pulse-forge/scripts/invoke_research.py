#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cross-platform heterogeneous multi-role research orchestrator for `pulse-forge` v2.0.

Supports backends: `codex`, `gemini`, `openai-compat`, `custom-cmd`.
Supports roles:
  - Clean-room Mode-B sparks (`--role spark`)
  - Sealed-oracle Mode-A solvers (`--role solver`)
  - Isolated third-party hostile referees (`--role auditor`)

Features:
  - Zero third-party dependencies (Python 3.10+ stdlib only)
  - Windows / macOS / Linux path & subprocess compatibility
  - Pre-flight & post-flight SHA-256 verification via `seal_oracle.py` / `seal_split.py`
  - Optional anti-backdating anchor receipt verification (`--sealed-anchor`)
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import uuid
from typing import Any

_SCRIPTS_DIR = str(pathlib.Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import _backends  # noqa: E402

TAG_RE = re.compile(r"^[A-Za-z0-9_\-]+$")
EFFORT_RE = re.compile(r"^[A-Za-z0-9_\-]+$")

LEAK_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"作为\s*AI",
        r"我是\s*AI",
        r"我是\s*Antigravity",
        r"作为主控\s*AI",
        r"我是大模型",
        r"I\s+am\s+an?\s+AI(\s+assistant|\s+agent)?",
    )
]


def _sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def check_sealed_oracle(
    phase_label: str,
    scripts_dir: pathlib.Path,
    sealed_manifest: str,
    sealed_target: str,
    sealed_anchor: str = "",
) -> dict[str, Any]:
    """Run seal verification without calling sys.exit so session metadata can always be persisted."""
    if not sealed_manifest:
        if sealed_anchor:
            return {
                "ok": False,
                "status": "FAILED",
                "manifest": None,
                "manifest_sha256": None,
                "root_hash": None,
                "target": None,
                "anchor": None,
                "anchor_sha256": None,
                "error": f"[{phase_label}] --sealed-anchor requires --sealed-manifest.",
            }
        return {
            "ok": True,
            "status": "SKIPPED",
            "manifest": None,
            "manifest_sha256": None,
            "root_hash": None,
            "target": None,
            "anchor": None,
            "anchor_sha256": None,
            "error": None,
        }

    manifest_path = pathlib.Path(sealed_manifest)
    if not manifest_path.is_file():
        return {
            "ok": False,
            "status": "FAILED",
            "manifest": str(manifest_path),
            "manifest_sha256": None,
            "root_hash": None,
            "target": None,
            "anchor": None,
            "anchor_sha256": None,
            "error": f"[{phase_label}] SealedManifest not found: {manifest_path}",
        }

    resolved_manifest = manifest_path.resolve()
    try:
        manifest_sha = _sha256_file(resolved_manifest)
    except OSError as exc:
        return {
            "ok": False,
            "status": "FAILED",
            "manifest": str(resolved_manifest),
            "manifest_sha256": None,
            "root_hash": None,
            "target": None,
            "anchor": None,
            "anchor_sha256": None,
            "error": f"[{phase_label}] Failed to read SealedManifest ({resolved_manifest}): {exc}",
        }

    verifier_script = scripts_dir / "seal_oracle.py"
    try:
        mdata = json.loads(resolved_manifest.read_text(encoding="utf-8"))
        if isinstance(mdata, dict) and mdata.get("schema") == "pulse-forge.split-seal.v1":
            verifier_script = scripts_dir / "seal_split.py"
    except (OSError, json.JSONDecodeError):
        pass

    cmd = [
        sys.executable,
        "-B",
        "-X",
        "utf8",
        str(verifier_script),
        "verify",
        "--manifest",
        str(resolved_manifest),
    ]
    resolved_anchor: str | None = None
    anchor_sha: str | None = None
    if sealed_anchor:
        anchor_path = pathlib.Path(sealed_anchor)
        if not anchor_path.is_file():
            return {
                "ok": False,
                "status": "FAILED",
                "manifest": str(resolved_manifest),
                "manifest_sha256": manifest_sha,
                "root_hash": None,
                "target": None,
                "anchor": str(anchor_path),
                "anchor_sha256": None,
                "error": f"[{phase_label}] SealedAnchor not found: {anchor_path}",
            }
        resolved_anchor_p = anchor_path.resolve()
        resolved_anchor = str(resolved_anchor_p)
        try:
            anchor_sha = _sha256_file(resolved_anchor_p)
        except OSError as exc:
            return {
                "ok": False,
                "status": "FAILED",
                "manifest": str(resolved_manifest),
                "manifest_sha256": manifest_sha,
                "root_hash": None,
                "target": None,
                "anchor": resolved_anchor,
                "anchor_sha256": None,
                "error": f"[{phase_label}] Failed to read SealedAnchor ({resolved_anchor}): {exc}",
            }
        cmd.extend(["--anchor-file", resolved_anchor])

    resolved_target: str | None = None
    if sealed_target:
        target_path = pathlib.Path(sealed_target)
        if not target_path.exists():
            return {
                "ok": False,
                "status": "FAILED",
                "manifest": str(resolved_manifest),
                "manifest_sha256": manifest_sha,
                "root_hash": None,
                "target": str(target_path),
                "anchor": resolved_anchor,
                "anchor_sha256": anchor_sha,
                "error": f"[{phase_label}] SealedTarget not found: {target_path}",
            }
        resolved_target = str(target_path.resolve())
        cmd.append(resolved_target)

    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip()
        return {
            "ok": False,
            "status": "FAILED",
            "manifest": str(resolved_manifest),
            "manifest_sha256": manifest_sha,
            "root_hash": None,
            "target": resolved_target,
            "anchor": resolved_anchor,
            "anchor_sha256": anchor_sha,
            "error": f"[BLOCKED: SEAL_VIOLATION_{phase_label}] Sealed oracle failed SHA-256/anchor integrity check ({resolved_manifest})! {detail}".strip(),
        }

    root_hash: str | None = None
    target_out = resolved_target
    try:
        ver_json = json.loads(res.stdout)
        if isinstance(ver_json, dict):
            rh = ver_json.get("root_hash")
            if isinstance(rh, str) and rh:
                root_hash = rh
            if not target_out:
                target_out = ver_json.get("target_root") or ver_json.get("target_file")
    except json.JSONDecodeError:
        pass

    return {
        "ok": True,
        "status": "VERIFIED",
        "manifest": str(resolved_manifest),
        "manifest_sha256": manifest_sha,
        "root_hash": root_hash,
        "target": target_out,
        "anchor": resolved_anchor,
        "anchor_sha256": anchor_sha,
        "error": None,
    }


def verify_sealed_oracle(
    phase_label: str,
    scripts_dir: pathlib.Path,
    sealed_manifest: str,
    sealed_target: str,
    sealed_anchor: str = "",
) -> dict[str, Any]:
    res = check_sealed_oracle(phase_label, scripts_dir, sealed_manifest, sealed_target, sealed_anchor)
    if not res["ok"]:
        print(res["error"], file=sys.stderr)
        sys.exit(3)
    return {"status": res["status"], "manifest": res["manifest"], "anchor": res["anchor"]}


def plan_work_dir(
    args: argparse.Namespace,
    lab_root: pathlib.Path,
    is_resume: bool,
) -> tuple[pathlib.Path, list[pathlib.Path]]:
    """Validate crystal files and compute target work_dir without mutating the filesystem."""
    resolved_crystals: list[pathlib.Path] = []
    if args.role == "spark":
        if not is_resume:
            crystal_files = args.crystal_files or []
            if not crystal_files:
                print(
                    "Fresh '--role spark' requires --crystal-files (1-3 purified .md/.pdf/.tex crystal documents).",
                    file=sys.stderr,
                )
                sys.exit(1)
            for cf in crystal_files:
                p = pathlib.Path(cf)
                if not p.is_file():
                    print(f"Crystal file not found or not a regular file: {cf}", file=sys.stderr)
                    sys.exit(1)
                resolved_crystals.append(p.resolve())

            if args.work_dir:
                work_dir = pathlib.Path(args.work_dir)
            else:
                ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d_%H%M%S")
                work_dir = lab_root / "_sparks" / f"spark_{ts}_{args.tag}"
            return work_dir.resolve(), resolved_crystals

        if not args.work_dir:
            print(
                "Resuming '--role spark' with --resume-session-id requires --work-dir pointing to that spark's clean-room directory.",
                file=sys.stderr,
            )
            sys.exit(1)
        for cf in args.crystal_files or []:
            p = pathlib.Path(cf)
            if not p.is_file():
                print(f"Crystal file not found or not a regular file: {cf}", file=sys.stderr)
                sys.exit(1)
            resolved_crystals.append(p.resolve())
        return pathlib.Path(args.work_dir).resolve(), resolved_crystals

    if args.role == "auditor":
        work_dir = (
            pathlib.Path(args.work_dir)
            if args.work_dir
            else lab_root / "_independent_auditor" / f"audit_{args.tag}"
        )
        resolved = work_dir.resolve()
        if resolved == lab_root:
            print(
                f"'--role auditor' --work-dir cannot be --lab-root itself ({lab_root}); use an isolated _independent_auditor subdirectory.",
                file=sys.stderr,
            )
            sys.exit(1)
        return resolved, resolved_crystals

    work_dir = pathlib.Path(args.work_dir) if args.work_dir else lab_root
    return work_dir.resolve(), resolved_crystals


def sync_crystal_files(
    resolved_crystals: list[pathlib.Path],
    work_dir: pathlib.Path,
    log_dir: pathlib.Path,
    tag: str,
) -> None:
    """Copy validated crystal files into work_dir safely (skip self-copy, back up overwritten snapshot)."""
    for src in resolved_crystals:
        dst = work_dir / src.name
        if dst.exists():
            try:
                if src.resolve() == dst.resolve() or os.path.samefile(src, dst):
                    continue
            except OSError:
                if src.resolve() == dst.resolve():
                    continue
            try:
                if src.read_bytes() != dst.read_bytes():
                    backup = log_dir / f"prev_{tag}_{dst.name}"
                    if not backup.exists():
                        shutil.copy2(dst, backup)
                else:
                    continue
            except OSError:
                pass
            try:
                os.chmod(dst, stat.S_IREAD | stat.S_IWRITE)
            except OSError:
                pass
        shutil.copy2(src, dst)


def write_session_meta(path: pathlib.Path, meta: dict[str, Any]) -> None:
    meta["updated_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Cross-platform heterogeneous multi-role research orchestrator for PulseForge."
    )
    p.add_argument("--backend", default="codex", choices=_backends.SUPPORTED_BACKENDS, help="Execution backend adapter.")
    p.add_argument("--role", required=True, choices=("spark", "solver", "auditor"))
    p.add_argument(
        "--stance",
        default="",
        choices=("", "prover", "refuter", "proposer", "confounder-hunter"),
        help="Optional dialectic stance metadata.",
    )
    p.add_argument("--tag", required=True, help="Run tag matching ^[A-Za-z0-9_-]+$")
    p.add_argument("--lab-root", default=os.getcwd(), help="Root directory of the research project.")
    p.add_argument("--work-dir", default="", help="Optional explicit working directory for this run.")
    p.add_argument("--crystal-files", nargs="*", default=[], help="Purified crystal files copied into clean-room spark dir.")
    p.add_argument("--context-files", nargs="*", default=[], help="Additional UTF-8 context files to inline for HTTP backends.")
    p.add_argument("--inline-files", action="store_true", help="Confirm sending readable UTF-8 crystal/context files inline for openai-compat.")
    p.add_argument(
        "--allow-cross-endpoint-resume",
        action="store_true",
        help="Explicitly authorize resuming an openai-compat session against a different --api-base endpoint.",
    )
    p.add_argument("--max-inline-bytes", type=int, default=262144, help="Maximum total bytes for inline HTTP context files.")
    p.add_argument("--sealed-manifest", default="", help="Path to SHA-256 manifest generated by seal_oracle.py or seal_split.py.")
    p.add_argument("--sealed-target", default="", help="Optional override target path for seal verification.")
    p.add_argument("--sealed-anchor", default="", help="Optional anti-backdating anchor receipt JSON verified pre/post-flight.")
    p.add_argument("--prompt", default="", help="Inline prompt text.")
    p.add_argument("--prompt-file", default="", help="UTF-8 file containing the prompt text.")
    p.add_argument("--resume-session-id", default="", help="Exact UUID session id to resume.")
    p.add_argument("--model", default="", help="Optional model override.")
    p.add_argument("--reasoning-effort", default="", help="Optional reasoning effort override (codex).")
    p.add_argument(
        "--sandbox",
        default="workspace-write",
        choices=("read-only", "workspace-write", "danger-full-access"),
        help="Execution sandbox mode.",
    )
    p.add_argument("--bypass-sandbox", action="store_true", help="Disable CLI approvals/sandbox (use with care).")
    p.add_argument("--allow-ai-identity", action="store_true", help="Disable the IDENTITY_SHIELD prompt check.")
    p.add_argument("--max-minutes", type=float, default=0.0, help="Kill/timeout after this many minutes (0 = unlimited).")
    p.add_argument("--idle-timeout", type=int, default=0, help="Kill process if stdout is silent for this many seconds (0 = unlimited).")
    p.add_argument("--backend-bin", default="", help="Optional explicit executable path/name for CLI backends.")
    p.add_argument("--codex-bin", default="", help="Legacy alias for --backend-bin.")
    p.add_argument("--api-base", default="", help="Base URL for --backend openai-compat (env fallback: PULSEFORGE_API_BASE / OPENAI_BASE_URL).")
    p.add_argument("--api-key-env", default="OPENAI_API_KEY", help="Env var name holding API key for openai-compat (never logged).")
    p.add_argument("--backend-cmd", default="", help="Command template for --backend custom-cmd.")
    p.add_argument("--dry-run", action="store_true", help="Validate inputs, write session metadata, and print command without running.")
    return p


def main(argv: list[str] | None = None, *, default_backend: str | None = None) -> int:
    parser = build_parser()
    if default_backend:
        parser.set_defaults(backend=default_backend)
    args = parser.parse_args(argv)

    if not TAG_RE.match(args.tag):
        print(f"Invalid --tag '{args.tag}'; must match ^[A-Za-z0-9_-]+$", file=sys.stderr)
        return 1

    if args.reasoning_effort and not EFFORT_RE.match(args.reasoning_effort):
        print(f"Invalid --reasoning-effort '{args.reasoning_effort}'", file=sys.stderr)
        return 1

    if not args.prompt and not args.prompt_file:
        print("Either --prompt or --prompt-file must be provided.", file=sys.stderr)
        return 1

    if args.prompt_file:
        pf = pathlib.Path(args.prompt_file)
        if not pf.is_file():
            print(f"Prompt file not found: {pf}", file=sys.stderr)
            return 1
        prompt_text = pf.read_text(encoding="utf-8")
    else:
        prompt_text = args.prompt

    if not args.allow_ai_identity:
        for pat in LEAK_PATTERNS:
            if pat.search(prompt_text):
                print(
                    f"[BLOCKED: IDENTITY_SHIELD] Prompt matched forbidden AI self-disclosure pattern '{pat.pattern}'. "
                    "Rewrite in first-person human researcher voice or pass --allow-ai-identity.",
                    file=sys.stderr,
                )
                return 2

    spark_over_prompt = False
    if args.role == "spark" and len(prompt_text) > 600:
        spark_over_prompt = True
        print(
            f"[WARN: SPARK_OVER_PROMPTING] Spark prompt length ({len(prompt_text)} chars) exceeds "
            "600-char minimal-anchor limit. Over-specified contracts suppress lateral breakthroughs!",
            file=sys.stderr,
        )

    backend: str = args.backend
    bin_override = args.backend_bin or args.codex_bin
    runner_prefix: list[str] = []
    api_base_resolved = ""
    api_model_resolved = args.model
    api_key_env_resolved = args.api_key_env

    try:
        if backend in ("codex", "gemini"):
            runner_prefix = _backends.find_cli_runner(backend, bin_override)
        elif backend == "openai-compat":
            api_base_resolved, api_model_resolved, api_key_env_resolved = _backends.resolve_openai_compat_config(
                api_base=args.api_base,
                model=args.model,
                api_key_env=args.api_key_env,
            )
        elif backend == "custom-cmd":
            if not args.backend_cmd.strip():
                raise ValueError("Backend 'custom-cmd' requires --backend-cmd template.")
    except (FileNotFoundError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    lab_root_path = pathlib.Path(args.lab_root).resolve()
    is_resume = bool(args.resume_session_id.strip())
    resume_sid = args.resume_session_id.strip()

    # Validate --context-files exist for ALL backends before mutating directories.
    resolved_context_files: list[pathlib.Path] = []
    for cf in args.context_files or []:
        cp = pathlib.Path(cf)
        if not cp.is_file():
            print(f"Context file not found or not a regular file: {cf}", file=sys.stderr)
            return 1
        resolved_context_files.append(cp.resolve())

    # Plan paths and run all preflight checks BEFORE creating directories or copying crystal files.
    work_dir, resolved_crystals = plan_work_dir(args, lab_root_path, is_resume)
    log_dir = work_dir / "logs"

    saved_prompt_path = log_dir / f"prompt_{args.tag}.md"
    stream_path = log_dir / f"stream_{args.tag}.jsonl"
    final_path = log_dir / f"final_{args.tag}.md"
    stderr_path = log_dir / f"stderr_{args.tag}.log"
    session_meta_path = log_dir / f"session_{args.tag}.json"
    run_id = str(uuid.uuid4())

    scripts_dir = pathlib.Path(__file__).resolve().parent
    preflight_seal = check_sealed_oracle("PREFLIGHT", scripts_dir, args.sealed_manifest, args.sealed_target, args.sealed_anchor)
    if not preflight_seal["ok"]:
        print(preflight_seal["error"], file=sys.stderr)
        # Persist audit record for failed preflight without copying crystal files.
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            fail_meta = {
                "schema": "pulse-forge.session.v1",
                "run_id": run_id,
                "backend": backend,
                "tag": args.tag,
                "role": args.role,
                "stance": args.stance or None,
                "state": "FAILED",
                "session_id": resume_sid if is_resume else "",
                "resumed_from": resume_sid if is_resume else None,
                "model": api_model_resolved or "<config.toml default>",
                "lab_root": str(lab_root_path),
                "work_dir": str(work_dir),
                "sealed_manifest": str(pathlib.Path(args.sealed_manifest).resolve()) if args.sealed_manifest else None,
                "sealed_anchor": str(pathlib.Path(args.sealed_anchor).resolve()) if args.sealed_anchor else None,
                "preflight_seal_check": "FAILED",
                "postflight_seal_check": "NOT_RUN",
                "seal_error": preflight_seal["error"],
                "exit_code": 3,
                "backend_exit_code": None,
                "updated_at_utc": "",
            }
            write_session_meta(session_meta_path, fail_meta)
        except OSError:
            pass
        return 3

    cmd: list[str] = []
    sandbox_label = args.sandbox
    custom_session_id = resume_sid if is_resume else ""
    http_prompt_text = prompt_text
    inlined_files_meta: list[dict[str, Any]] = []
    historical_inlined_names: list[str] = []
    try:
        if backend == "codex":
            cmd, sandbox_label = _backends.build_codex_command(
                runner_prefix,
                work_dir,
                final_path,
                is_resume=is_resume,
                resume_session_id=resume_sid,
                model=args.model,
                reasoning_effort=args.reasoning_effort,
                sandbox=args.sandbox,
                bypass_sandbox=bool(args.bypass_sandbox),
            )
        elif backend == "gemini":
            cmd, sandbox_label, _ = _backends.build_gemini_command(
                runner_prefix,
                is_resume=is_resume,
                resume_session_id=resume_sid,
                model=args.model,
                sandbox=args.sandbox,
                bypass_sandbox=bool(args.bypass_sandbox),
            )
        elif backend == "custom-cmd":
            custom_session_id = resume_sid if is_resume else str(uuid.uuid4())
            cmd = _backends.build_custom_command(
                args.backend_cmd,
                prompt_file=saved_prompt_path,
                final_file=final_path,
                work_dir=work_dir,
                model=args.model,
                role=args.role,
                tag=args.tag,
                session_id=custom_session_id,
            )
            sandbox_label = "custom-cmd"
        else:
            sandbox_label = "http-api"
            if is_resume:
                hist_info = _backends.inspect_openai_compat_history(log_dir, resume_sid)
                historical_inlined_names = list(hist_info.get("inlined_file_names") or [])
                prev_origin = str(hist_info.get("origin_api_base") or "").rstrip("/")
                prev_last = str(hist_info.get("last_api_base") or "").rstrip("/")
                cur_base = api_base_resolved.rstrip("/")
                endpoint_changed = bool((prev_origin and prev_origin != cur_base) or (prev_last and prev_last != cur_base))
                if endpoint_changed:
                    if historical_inlined_names:
                        if not (args.inline_files and args.allow_cross_endpoint_resume):
                            raise ValueError(
                                "[BLOCKED: HTTP_CROSS_ENDPOINT_INLINE_HISTORY] Resuming session "
                                f"'{resume_sid}' changes endpoint from '{prev_last or prev_origin}' to '{cur_base}' "
                                f"while prior history contains attached file(s) {historical_inlined_names}. "
                                "Pass both --inline-files and --allow-cross-endpoint-resume to confirm."
                            )
                    elif not args.allow_cross_endpoint_resume:
                        raise ValueError(
                            "[BLOCKED: HTTP_ENDPOINT_CHANGED_ON_RESUME] Resuming session "
                            f"'{resume_sid}' changes endpoint from '{prev_last or prev_origin}' to '{cur_base}'. "
                            "Pass --allow-cross-endpoint-resume to confirm."
                        )
            target_files = [pathlib.Path(cf).resolve() for cf in (args.crystal_files or [])] + resolved_context_files
            inline_block, inlined_files_meta = _backends.prepare_openai_compat_inline_context(
                target_files,
                inline_approved=bool(args.inline_files),
                max_inline_bytes=args.max_inline_bytes,
            )
            if inline_block:
                http_prompt_text = f"{inline_block}\n\n{prompt_text}"
                names_str = ", ".join(item["name"] for item in inlined_files_meta)
                print(f"PULSEFORGE_HTTP_INLINED_FILES={names_str}", flush=True)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    # Commit filesystem state only after all validation, seal, and HTTP-inline consent checks pass.
    lab_root_path.mkdir(parents=True, exist_ok=True)
    lab_root = lab_root_path.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    if resolved_crystals:
        sync_crystal_files(resolved_crystals, work_dir, log_dir, args.tag)
    saved_prompt_path.write_text(prompt_text, encoding="utf-8")

    current_inlined_names = [item["name"] for item in inlined_files_meta]
    effective_sent_files: list[str] = []
    for nm in historical_inlined_names + current_inlined_names:
        if nm not in effective_sent_files:
            effective_sent_files.append(nm)

    meta: dict[str, Any] = {
        "schema": "pulse-forge.session.v1",
        "run_id": run_id,
        "backend": backend,
        "tag": args.tag,
        "role": args.role,
        "stance": args.stance or None,
        "state": "PENDING",
        "session_id": resume_sid if is_resume else "",
        "resumed_from": resume_sid if is_resume else None,
        "model": api_model_resolved or "<config.toml default>",
        "reasoning_effort": args.reasoning_effort or "<config.toml default>",
        "bypass_sandbox": bool(args.bypass_sandbox),
        "sandbox": sandbox_label,
        "lab_root": str(lab_root),
        "work_dir": str(work_dir),
        "prompt_file": str(saved_prompt_path),
        "prompt_chars": len(prompt_text),
        "spark_over_prompt_warn": spark_over_prompt,
        "sealed_manifest": str(pathlib.Path(args.sealed_manifest).resolve()) if args.sealed_manifest else None,
        "sealed_anchor": str(pathlib.Path(args.sealed_anchor).resolve()) if args.sealed_anchor else None,
        "pinned_manifest_sha256": preflight_seal["manifest_sha256"],
        "pinned_root_hash": preflight_seal["root_hash"],
        "pinned_target": preflight_seal["target"],
        "pinned_anchor_sha256": preflight_seal["anchor_sha256"],
        "preflight_seal_check": preflight_seal["status"],
        "postflight_seal_check": "NOT_RUN",
        "seal_error": None,
        "visible_inputs": {
            "role": args.role,
            "work_dir": str(work_dir),
            "crystal_files": [p.name for p in resolved_crystals],
            "copied_crystal_files": [p.name for p in resolved_crystals],
            "context_files": [p.name for p in resolved_context_files],
            "referenced_context_files": [p.name for p in resolved_context_files],
            "inlined_files": current_inlined_names,
            "historical_inlined_files": historical_inlined_names,
            "effective_sent_files": effective_sent_files,
        },
        "stream_jsonl": str(stream_path),
        "final_markdown": str(final_path),
        "stderr_log": str(stderr_path),
        "max_minutes": args.max_minutes if args.max_minutes > 0 else None,
        "idle_timeout_sec": args.idle_timeout if args.idle_timeout > 0 else None,
        "elapsed_sec": None,
        "pid": 0,
        "updated_at_utc": "",
        "exit_code": None,
        "backend_exit_code": None,
    }
    if backend == "openai-compat":
        meta["api_base"] = api_base_resolved
        meta["inlined_files"] = inlined_files_meta

    if args.dry_run:
        meta["state"] = "DRY_RUN"
        if not is_resume:
            meta["session_id"] = custom_session_id or "<pending-new-thread>"
        meta["exit_code"] = 0
        write_session_meta(session_meta_path, meta)
        print(f"DRY_RUN_BACKEND={backend}")
        print(f"DRY_RUN_ROLE={args.role}")
        print(f"DRY_RUN_WORKDIR={work_dir}")
        if cmd:
            print(f"DRY_RUN_CMD={subprocess.list2cmdline(cmd)}")
        else:
            print(f"DRY_RUN_CMD=POST {api_base_resolved}/chat/completions model={api_model_resolved}")
        print(f"DRY_RUN_META={session_meta_path}")
        return 0

    def _on_start(pid: int) -> None:
        meta["pid"] = pid
        meta["state"] = "RUNNING"
        write_session_meta(session_meta_path, meta)
        print(f"PULSEFORGE_{args.role.upper()}_{args.tag}_PID={pid}", flush=True)
        print(f"PULSEFORGE_BACKEND={backend}", flush=True)
        print(f"PULSEFORGE_SEAL_CHECK={preflight_seal['status']}", flush=True)
        print(f"PULSEFORGE_WORKDIR={work_dir}", flush=True)

    def _on_session_id(sid: str) -> None:
        meta["session_id"] = sid
        write_session_meta(session_meta_path, meta)
        print(f"PULSEFORGE_SESSION_ID={sid}", flush=True)

    # Remove stale final output from any earlier run sharing the same work_dir and tag.
    if final_path.is_file():
        try:
            final_path.unlink()
        except OSError:
            pass
    # Persist PENDING state before spawning the backend so launch failures remain auditable.
    write_session_meta(session_meta_path, meta)

    try:
        if backend == "codex":
            exit_code, timeout_reason, elapsed = _backends.run_codex_backend(
                cmd,
                work_dir=work_dir,
                saved_prompt_path=saved_prompt_path,
                stderr_path=stderr_path,
                stream_path=stream_path,
                max_minutes=args.max_minutes,
                idle_timeout=args.idle_timeout,
                on_start=_on_start,
                on_session_id=_on_session_id,
            )
        elif backend == "gemini":
            exit_code, timeout_reason, elapsed = _backends.run_gemini_backend(
                cmd,
                work_dir=work_dir,
                saved_prompt_path=saved_prompt_path,
                stderr_path=stderr_path,
                stream_path=stream_path,
                final_path=final_path,
                max_minutes=args.max_minutes,
                idle_timeout=args.idle_timeout,
                on_start=_on_start,
                on_session_id=_on_session_id,
            )
        elif backend == "openai-compat":
            exit_code, timeout_reason, elapsed = _backends.run_openai_compat_backend(
                api_base=api_base_resolved,
                model=api_model_resolved,
                api_key_env=api_key_env_resolved,
                prompt_text=http_prompt_text,
                is_resume=is_resume,
                resume_session_id=resume_sid,
                log_dir=log_dir,
                stderr_path=stderr_path,
                stream_path=stream_path,
                final_path=final_path,
                max_minutes=args.max_minutes,
                on_start=_on_start,
                on_session_id=_on_session_id,
                inlined_files_meta=inlined_files_meta,
            )
        else:
            exit_code, timeout_reason, elapsed = _backends.run_custom_cmd_backend(
                cmd,
                work_dir=work_dir,
                saved_prompt_path=saved_prompt_path,
                stderr_path=stderr_path,
                stream_path=stream_path,
                final_path=final_path,
                session_id=custom_session_id,
                max_minutes=args.max_minutes,
                idle_timeout=args.idle_timeout,
                on_start=_on_start,
                on_session_id=_on_session_id,
            )
    except OSError as exc:
        meta["state"] = "FAILED"
        meta["exit_code"] = 1
        meta["backend_exit_code"] = None
        meta["launch_error"] = str(exc)
        write_session_meta(session_meta_path, meta)
        print(f"Backend launch failed ({backend}): {exc}", file=sys.stderr)
        return 1

    meta["elapsed_sec"] = elapsed
    backend_exit = 124 if timeout_reason else exit_code
    meta["backend_exit_code"] = backend_exit

    postflight_seal = check_sealed_oracle("POSTFLIGHT", scripts_dir, args.sealed_manifest, args.sealed_target, args.sealed_anchor)
    identity_error = ""
    if postflight_seal["ok"] and preflight_seal["status"] == "VERIFIED":
        for fld, label in (
            ("manifest_sha256", "manifest_sha256"),
            ("root_hash", "root_hash"),
            ("target", "target"),
            ("anchor_sha256", "anchor_sha256"),
        ):
            if preflight_seal.get(fld) != postflight_seal.get(fld):
                identity_error = (
                    f"[BLOCKED: SEAL_IDENTITY_CHANGED_DURING_RUN] {label} changed between preflight "
                    f"({preflight_seal.get(fld)}) and postflight ({postflight_seal.get(fld)})."
                )
                break

    if not postflight_seal["ok"] or identity_error:
        seal_err = identity_error or str(postflight_seal["error"])
        meta["postflight_seal_check"] = "FAILED"
        meta["seal_error"] = seal_err
        meta["state"] = "FAILED"
        meta["exit_code"] = 3
        write_session_meta(session_meta_path, meta)
        print(seal_err, file=sys.stderr)
        return 3

    meta["postflight_seal_check"] = postflight_seal["status"]
    if timeout_reason:
        meta["state"] = timeout_reason
        exit_code = 124
        print(f"[BLOCKED: {timeout_reason}] Process terminated after {elapsed}s.", file=sys.stderr)
    else:
        meta["state"] = "COMPLETED" if exit_code == 0 else "FAILED"
    meta["exit_code"] = exit_code
    write_session_meta(session_meta_path, meta)

    if final_path.is_file():
        final_msg = final_path.read_text(encoding="utf-8", errors="replace").strip()
        if final_msg:
            print("=== PULSEFORGE_FINAL_MESSAGE_START ===")
            print(final_msg)
            print("=== PULSEFORGE_FINAL_MESSAGE_END ===")

    print(f"PULSEFORGE_{args.role.upper()}_{args.tag}_EXIT_CODE={exit_code}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
