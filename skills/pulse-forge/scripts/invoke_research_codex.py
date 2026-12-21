#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cross-platform multi-role persistent Codex / GPT research orchestrator for `pulse-forge`.

Supports:
  - Clean-room Mode-B sparks (`--role spark`)
  - Sealed-oracle Mode-A solvers (`--role solver`)
  - Isolated third-party hostile referees (`--role auditor`)

Features:
  - Zero third-party dependencies (Python 3.10+ stdlib only)
  - Windows / macOS / Linux path & subprocess compatibility (bypasses `cmd.exe` quoting on Windows)
  - Auto-probing Codex CLI approval flags (`--approve-for-me` vs legacy `--full-auto`)
  - Live JSONL streaming + exact UUID `--resume-session-id` recovery
  - Pre-flight & post-flight SHA-256 verification via `seal_oracle.py`
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

TAG_RE = re.compile(r"^[A-Za-z0-9_\-]+$")
EFFORT_RE = re.compile(r"^[A-Za-z0-9_\-]+$")
THREAD_ID_RE = re.compile(r'"thread_id"\s*:\s*"([^"]+)"')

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


def _augment_path_env() -> str:
    env_path = os.environ.get("PATH", "")
    if os.name == "nt":
        extras = []
        for var, sub in (("ProgramFiles", "nodejs"), ("APPDATA", "npm")):
            base = os.environ.get(var)
            if base:
                cand = os.path.join(base, sub)
                if os.path.isdir(cand) and cand.lower() not in env_path.lower():
                    extras.append(cand)
        if extras:
            return os.pathsep.join(extras + ([env_path] if env_path else []))
    return env_path


def _resolve_runner_for_path(exe_path: pathlib.Path, search_path: str) -> list[str]:
    """Build runner argv prefix; on Windows, invoke node + codex.js directly when given codex.cmd."""
    if exe_path.suffix.lower() == ".py":
        return [sys.executable, "-B", "-X", "utf8", str(exe_path)]

    if os.name == "nt" and exe_path.suffix.lower() == ".cmd":
        codex_dir = exe_path.parent
        codex_js = codex_dir / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        if codex_js.is_file():
            local_node = codex_dir / "node.exe"
            if local_node.is_file():
                return [str(local_node), str(codex_js)]
            node_which = shutil.which("node.exe", path=search_path) or shutil.which("node", path=search_path)
            if node_which:
                return [node_which, str(codex_js)]
    return [str(exe_path)]


def find_codex_runner(codex_bin: str = "") -> list[str]:
    search_path = _augment_path_env()
    if codex_bin:
        cand = pathlib.Path(codex_bin)
        if cand.is_file():
            return _resolve_runner_for_path(cand.resolve(), search_path)
        which_override = shutil.which(codex_bin, path=search_path)
        if which_override:
            return _resolve_runner_for_path(pathlib.Path(which_override), search_path)
        raise FileNotFoundError(f"Specified --codex-bin not found: {codex_bin}")

    candidates = ("codex.cmd", "codex.exe", "codex") if os.name == "nt" else ("codex",)
    for name in candidates:
        found = shutil.which(name, path=search_path)
        if found:
            return _resolve_runner_for_path(pathlib.Path(found), search_path)
    raise FileNotFoundError("Codex CLI ('codex') not found in PATH. Install via: npm install -g @openai/codex")


def detect_workspace_write_flags(runner_prefix: list[str]) -> list[str]:
    """Probe `codex exec --help` so both modern (`--approve-for-me`) and legacy (`--full-auto`) CLIs work."""
    try:
        res = subprocess.run(
            [*runner_prefix, "exec", "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        help_text = (res.stdout or "") + "\n" + (res.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return ["-s", "workspace-write"]

    if "--approve-for-me" in help_text:
        return ["--approve-for-me"]
    if "--full-auto" in help_text:
        return ["-s", "workspace-write", "--full-auto"]
    return ["-s", "workspace-write"]


def verify_sealed_oracle(
    phase_label: str,
    scripts_dir: pathlib.Path,
    sealed_manifest: str,
    sealed_target: str,
) -> None:
    if not sealed_manifest:
        return
    manifest_path = pathlib.Path(sealed_manifest)
    if not manifest_path.is_file():
        print(f"[{phase_label}] SealedManifest not found: {manifest_path}", file=sys.stderr)
        sys.exit(3)

    verifier_script = scripts_dir / "seal_oracle.py"
    try:
        mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
        if mdata.get("schema") == "pulse-forge.split-seal.v1":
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
        str(manifest_path.resolve()),
    ]
    if sealed_target:
        target_path = pathlib.Path(sealed_target)
        if not target_path.exists():
            print(f"[{phase_label}] SealedTarget not found: {target_path}", file=sys.stderr)
            sys.exit(3)
        cmd.append(str(target_path.resolve()))

    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        print(
            f"[BLOCKED: SEAL_VIOLATION_{phase_label}] Sealed oracle failed SHA-256 integrity check ({manifest_path})!",
            file=sys.stderr,
        )
        if res.stderr.strip():
            print(res.stderr.strip(), file=sys.stderr)
        sys.exit(3)


def resolve_work_dir(args: argparse.Namespace, lab_root: pathlib.Path, is_resume: bool) -> pathlib.Path:
    if args.role == "spark":
        if not is_resume:
            crystal_files = args.crystal_files or []
            if not crystal_files:
                print(
                    "Fresh '--role spark' requires --crystal-files (1-3 purified .md/.pdf/.tex crystal documents).",
                    file=sys.stderr,
                )
                sys.exit(1)
            resolved_crystals = []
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
            work_dir.mkdir(parents=True, exist_ok=True)
            for src in resolved_crystals:
                shutil.copy2(src, work_dir / src.name)
            return work_dir.resolve()

        if not args.work_dir:
            print(
                "Resuming '--role spark' with --resume-session-id requires --work-dir pointing to that spark's clean-room directory.",
                file=sys.stderr,
            )
            sys.exit(1)
        work_dir = pathlib.Path(args.work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        return work_dir.resolve()

    if args.role == "auditor":
        work_dir = (
            pathlib.Path(args.work_dir)
            if args.work_dir
            else lab_root / "_independent_auditor" / f"audit_{args.tag}"
        )
        work_dir.mkdir(parents=True, exist_ok=True)
        resolved = work_dir.resolve()
        if resolved == lab_root:
            print(
                f"'--role auditor' --work-dir cannot be --lab-root itself ({lab_root}); use an isolated _independent_auditor subdirectory.",
                file=sys.stderr,
            )
            sys.exit(1)
        return resolved

    # role == "solver"
    work_dir = pathlib.Path(args.work_dir) if args.work_dir else lab_root
    work_dir.mkdir(parents=True, exist_ok=True)
    return work_dir.resolve()


def write_session_meta(path: pathlib.Path, meta: dict[str, Any]) -> None:
    meta["updated_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Cross-platform multi-role persistent Codex / GPT research orchestrator."
    )
    p.add_argument("--role", required=True, choices=("spark", "solver", "auditor"))
    p.add_argument("--stance", default="", choices=("", "prover", "refuter", "proposer", "confounder-hunter"), help="Optional dialectic stance metadata.")
    p.add_argument("--tag", required=True, help="Run tag matching ^[A-Za-z0-9_-]+$")
    p.add_argument("--lab-root", default=os.getcwd(), help="Root directory of the research project.")
    p.add_argument("--work-dir", default="", help="Optional explicit working directory for this run.")
    p.add_argument("--crystal-files", nargs="*", default=[], help="Purified crystal files copied into clean-room spark dir.")
    p.add_argument("--sealed-manifest", default="", help="Path to SHA-256 manifest generated by seal_oracle.py.")
    p.add_argument("--sealed-target", default="", help="Optional override target path for seal verification.")
    p.add_argument("--prompt", default="", help="Inline prompt text.")
    p.add_argument("--prompt-file", default="", help="UTF-8 file containing the prompt text.")
    p.add_argument("--resume-session-id", default="", help="Exact UUID session id to resume.")
    p.add_argument("--model", default="", help="Optional Codex model override (defaults to ~/.codex/config.toml).")
    p.add_argument("--reasoning-effort", default="", help="Optional reasoning effort override.")
    p.add_argument(
        "--sandbox",
        default="workspace-write",
        choices=("read-only", "workspace-write", "danger-full-access"),
        help="Codex execution sandbox mode.",
    )
    p.add_argument("--bypass-sandbox", action="store_true", help="Disable Codex approvals and sandbox (use with care).")
    p.add_argument("--allow-ai-identity", action="store_true", help="Disable the IDENTITY_SHIELD prompt check.")
    p.add_argument("--max-minutes", type=float, default=0.0, help="Kill process after this many minutes (0 = unlimited).")
    p.add_argument("--idle-timeout", type=int, default=0, help="Kill process if stdout is silent for this many seconds (0 = unlimited).")
    p.add_argument("--codex-bin", default="", help="Optional explicit path/name for the codex executable.")
    p.add_argument("--dry-run", action="store_true", help="Validate inputs, write session metadata, and print command without running Codex.")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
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

    try:
        runner_prefix = find_codex_runner(args.codex_bin)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    lab_root = pathlib.Path(args.lab_root)
    lab_root.mkdir(parents=True, exist_ok=True)
    lab_root = lab_root.resolve()
    is_resume = bool(args.resume_session_id.strip())

    work_dir = resolve_work_dir(args, lab_root, is_resume)
    log_dir = work_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    saved_prompt_path = log_dir / f"prompt_{args.tag}.md"
    stream_path = log_dir / f"stream_{args.tag}.jsonl"
    final_path = log_dir / f"final_{args.tag}.md"
    stderr_path = log_dir / f"stderr_{args.tag}.log"
    session_meta_path = log_dir / f"session_{args.tag}.json"

    saved_prompt_path.write_text(prompt_text, encoding="utf-8")

    scripts_dir = pathlib.Path(__file__).resolve().parent
    verify_sealed_oracle("PREFLIGHT", scripts_dir, args.sealed_manifest, args.sealed_target)

    cmd: list[str] = [*runner_prefix, "exec"]
    if is_resume:
        cmd.extend(["resume", args.resume_session_id.strip()])
    else:
        cmd.extend(["-C", str(work_dir)])

    if args.model:
        cmd.extend(["-m", args.model])
    if args.reasoning_effort:
        cmd.extend(["-c", f"model_reasoning_effort={args.reasoning_effort}"])

    sandbox_label = args.sandbox
    if args.bypass_sandbox:
        cmd.extend(["-c", "approval_policy=never", "--dangerously-bypass-approvals-and-sandbox"])
        sandbox_label = "bypassed"
    elif not is_resume:
        if args.sandbox == "workspace-write":
            ws_flags = detect_workspace_write_flags(runner_prefix)
            cmd.extend(ws_flags)
            if "--approve-for-me" in ws_flags:
                sandbox_label = "workspace-write (approve-for-me)"
            elif "--full-auto" in ws_flags:
                sandbox_label = "workspace-write (full-auto)"
        else:
            cmd.extend(["-s", args.sandbox])

    cmd.extend(["--skip-git-repo-check", "--json", "-o", str(final_path), "-"])

    meta: dict[str, Any] = {
        "schema": "pulse-forge.session.v1",
        "tag": args.tag,
        "role": args.role,
        "stance": args.stance or None,
        "state": "PENDING",
        "session_id": args.resume_session_id.strip() if is_resume else "",
        "resumed_from": args.resume_session_id.strip() if is_resume else None,
        "model": args.model or "<config.toml default>",
        "reasoning_effort": args.reasoning_effort or "<config.toml default>",
        "bypass_sandbox": bool(args.bypass_sandbox),
        "sandbox": sandbox_label,
        "lab_root": str(lab_root),
        "work_dir": str(work_dir),
        "prompt_file": str(saved_prompt_path),
        "prompt_chars": len(prompt_text),
        "spark_over_prompt_warn": spark_over_prompt,
        "sealed_manifest": str(pathlib.Path(args.sealed_manifest).resolve()) if args.sealed_manifest else None,
        "stream_jsonl": str(stream_path),
        "final_markdown": str(final_path),
        "stderr_log": str(stderr_path),
        "max_minutes": args.max_minutes if args.max_minutes > 0 else None,
        "idle_timeout_sec": args.idle_timeout if args.idle_timeout > 0 else None,
        "elapsed_sec": None,
        "pid": 0,
        "updated_at_utc": "",
        "exit_code": None,
    }

    if args.dry_run:
        meta["state"] = "DRY_RUN"
        if not is_resume:
            meta["session_id"] = "<pending-new-thread>"
        meta["exit_code"] = 0
        write_session_meta(session_meta_path, meta)
        print(f"DRY_RUN_ROLE={args.role}")
        print(f"DRY_RUN_WORKDIR={work_dir}")
        print(f"DRY_RUN_CMD={subprocess.list2cmdline(cmd)}")
        print(f"DRY_RUN_META={session_meta_path}")
        return 0

    exit_code = 1
    timeout_reason: str | None = None
    start_mono = time.monotonic()
    last_activity = [start_mono]
    stop_event = threading.Event()
    max_sec = args.max_minutes * 60.0 if args.max_minutes > 0 else 0.0
    idle_sec = float(args.idle_timeout) if args.idle_timeout > 0 else 0.0

    with (
        saved_prompt_path.open("r", encoding="utf-8") as prompt_fh,
        stderr_path.open("w", encoding="utf-8") as stderr_fh,
        stream_path.open("w", encoding="utf-8") as stream_fh,
    ):
        proc = subprocess.Popen(
            cmd,
            cwd=str(work_dir),
            stdin=prompt_fh,
            stdout=subprocess.PIPE,
            stderr=stderr_fh,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        meta["pid"] = proc.pid
        meta["state"] = "RUNNING"
        write_session_meta(session_meta_path, meta)
        print(f"PULSEFORGE_{args.role.upper()}_{args.tag}_PID={proc.pid}", flush=True)
        print(f"PULSEFORGE_WORKDIR={work_dir}", flush=True)

        def _watchdog() -> None:
            nonlocal timeout_reason
            while not stop_event.wait(0.25):
                if proc.poll() is not None:
                    return
                now = time.monotonic()
                if max_sec > 0 and (now - start_mono) >= max_sec:
                    timeout_reason = "TIMEOUT"
                elif idle_sec > 0 and (now - last_activity[0]) >= idle_sec:
                    timeout_reason = "IDLE_TIMEOUT"
                if timeout_reason:
                    try:
                        proc.terminate()
                        proc.wait(timeout=3)
                    except (OSError, subprocess.SubprocessError):
                        try:
                            proc.kill()
                        except OSError:
                            pass
                    return

        wd_thread: threading.Thread | None = None
        if max_sec > 0 or idle_sec > 0:
            wd_thread = threading.Thread(target=_watchdog, daemon=True)
            wd_thread.start()

        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                last_activity[0] = time.monotonic()
                stream_fh.write(line)
                stream_fh.flush()
                if '"thread.started"' in line:
                    m = THREAD_ID_RE.search(line)
                    if m:
                        meta["session_id"] = m.group(1)
                        write_session_meta(session_meta_path, meta)
                        print(f"PULSEFORGE_SESSION_ID={meta['session_id']}", flush=True)
                if '"turn.started"' in line or '"turn.completed"' in line:
                    print(line.rstrip("\r\n"), flush=True)

            exit_code = proc.wait()
        finally:
            stop_event.set()
            if wd_thread is not None:
                wd_thread.join(timeout=2)

    meta["elapsed_sec"] = round(time.monotonic() - start_mono, 2)
    if timeout_reason:
        meta["state"] = timeout_reason
        exit_code = 124
        print(f"[BLOCKED: {timeout_reason}] Process terminated after {meta['elapsed_sec']}s.", file=sys.stderr)
    else:
        meta["state"] = "COMPLETED" if exit_code == 0 else "FAILED"
    meta["exit_code"] = exit_code
    write_session_meta(session_meta_path, meta)

    verify_sealed_oracle("POSTFLIGHT", scripts_dir, args.sealed_manifest, args.sealed_target)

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
