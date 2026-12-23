#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Zero-dependency heterogeneous backend adapters for PulseForge v2.0.

Supported backends (no proprietary single-vendor lock-in):
  - `codex`: OpenAI Codex CLI (auto-detects `--approve-for-me` vs `--full-auto`)
  - `gemini`: Gemini CLI (auto-detects `stream-json` / approval flags)
  - `openai-compat`: Direct HTTP POST to `<api_base>/chat/completions` via stdlib `urllib`
    (compatible with DeepSeek, Qwen/DashScope, OpenRouter, local Ollama, vLLM, etc.)
  - `custom-cmd`: Arbitrary local CLI template invoked with `shell=False`
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable

SUPPORTED_BACKENDS = ("codex", "gemini", "openai-compat", "custom-cmd")
THREAD_ID_RE = re.compile(r'"thread_id"\s*:\s*"([^"]+)"')
SESSION_ID_RE = re.compile(r'"session_id"\s*:\s*"([^"]+)"')
BINARY_INLINE_SUFFIXES = {
    ".pdf", ".zip", ".gz", ".tar", ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".npy", ".npz", ".pt", ".pth", ".onnx", ".exe", ".dll", ".so", ".dylib",
}
_ATTACHED_FILE_RE = re.compile(r"^=== ATTACHED CONTEXT FILE:\s*(.+?)\s*\(\d+ bytes\) ===$", re.MULTILINE)


def inspect_openai_compat_history(log_dir: pathlib.Path, session_id: str) -> dict[str, Any]:
    """Inspect persisted metadata, transcript, and session files for an openai-compat session."""
    sid = session_id.strip()
    history_path = log_dir / f"history_{sid}.json"
    meta_path = log_dir / f"history_{sid}.meta.json"
    info: dict[str, Any] = {
        "exists": history_path.is_file() or meta_path.is_file(),
        "origin_api_base": "",
        "last_api_base": "",
        "models": [],
        "inlined_files": [],
        "inlined_file_names": [],
    }
    if not sid:
        return info

    names_seen: list[str] = []
    files_meta: list[dict[str, Any]] = []
    models_seen: list[str] = []

    def _add_name(nm: str) -> None:
        if nm and nm not in names_seen:
            names_seen.append(nm)

    if meta_path.is_file():
        try:
            md = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            md = {}
        if isinstance(md, dict):
            info["origin_api_base"] = str(md.get("origin_api_base") or "").rstrip("/")
            info["last_api_base"] = str(md.get("last_api_base") or info["origin_api_base"]).rstrip("/")
            for m in md.get("models") or []:
                if isinstance(m, str) and m and m not in models_seen:
                    models_seen.append(m)
            for item in md.get("inlined_files") or []:
                if isinstance(item, dict) and item.get("name"):
                    files_meta.append(item)
                    _add_name(str(item["name"]))
                elif isinstance(item, str) and item:
                    _add_name(item)

    if history_path.is_file():
        try:
            msgs = json.loads(history_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            msgs = []
        if isinstance(msgs, list):
            for msg in msgs:
                if isinstance(msg, dict) and msg.get("role") == "user" and isinstance(msg.get("content"), str):
                    for match in _ATTACHED_FILE_RE.finditer(msg["content"]):
                        _add_name(match.group(1).strip())

    if log_dir.is_dir():
        for sp in sorted(log_dir.glob("session_*.json")):
            try:
                sd = json.loads(sp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(sd, dict) or sd.get("session_id") != sid:
                continue
            if sd.get("backend") != "openai-compat":
                continue
            info["exists"] = True
            ab = str(sd.get("api_base") or "").rstrip("/")
            if ab:
                if not info["origin_api_base"]:
                    info["origin_api_base"] = ab
                if not info["last_api_base"]:
                    info["last_api_base"] = ab
            mdl = str(sd.get("model") or "")
            if mdl and mdl != "<config.toml default>" and mdl not in models_seen:
                models_seen.append(mdl)
            for item in sd.get("inlined_files") or []:
                if isinstance(item, dict) and item.get("name"):
                    nm = str(item["name"])
                    if nm not in {f.get("name") for f in files_meta}:
                        files_meta.append(item)
                    _add_name(nm)

    info["models"] = models_seen
    info["inlined_files"] = files_meta
    info["inlined_file_names"] = names_seen
    return info


def prepare_openai_compat_inline_context(
    files: list[pathlib.Path],
    *,
    inline_approved: bool,
    max_inline_bytes: int = 262144,
) -> tuple[str, list[dict[str, Any]]]:
    """Validate and explicitly inline UTF-8 context files for HTTP-only backends."""
    unique_files: list[pathlib.Path] = []
    seen: set[pathlib.Path] = set()
    for raw in files:
        rp = raw.resolve()
        if rp not in seen:
            seen.add(rp)
            unique_files.append(rp)
    if not unique_files:
        return "", []

    entries: list[tuple[pathlib.Path, str, int, str]] = []
    total_bytes = 0
    for fp in unique_files:
        if not fp.is_file():
            raise ValueError(f"[BLOCKED: UNREADABLE_INLINE_FILE] File not found or not a regular file: {fp}")
        if fp.suffix.lower() in BINARY_INLINE_SUFFIXES:
            raise ValueError(
                f"[BLOCKED: UNREADABLE_INLINE_FILE] Binary file cannot be inlined for 'openai-compat': {fp.name}"
            )
        raw_bytes = fp.read_bytes()
        if b"\x00" in raw_bytes:
            raise ValueError(
                f"[BLOCKED: UNREADABLE_INLINE_FILE] File contains NUL bytes and cannot be inlined: {fp.name}"
            )
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(
                f"[BLOCKED: UNREADABLE_INLINE_FILE] File is not valid UTF-8 ({fp.name}): {exc}"
            ) from exc
        sz = len(raw_bytes)
        total_bytes += sz
        if max_inline_bytes > 0 and total_bytes > max_inline_bytes:
            raise ValueError(
                f"[BLOCKED: INLINE_CONTEXT_TOO_LARGE] Total inline bytes ({total_bytes}) exceeds "
                f"--max-inline-bytes ({max_inline_bytes})."
            )
        digest = hashlib.sha256(raw_bytes).hexdigest()
        entries.append((fp, text, sz, digest))

    if not inline_approved:
        summary = ", ".join(f"{fp.name} ({sz} B)" for fp, _, sz, _ in entries)
        raise ValueError(
            "[BLOCKED: HTTP_CONTEXT_CONSENT_REQUIRED] Backend 'openai-compat' has no local filesystem tool. "
            f"Pass --inline-files to confirm sending [{summary}] in the HTTP request."
        )

    blocks: list[str] = []
    meta: list[dict[str, Any]] = []
    for fp, text, sz, digest in entries:
        blocks.append(
            f"=== ATTACHED CONTEXT FILE: {fp.name} ({sz} bytes) ===\n"
            f"{text.rstrip()}\n"
            f"=== END ATTACHED CONTEXT FILE: {fp.name} ==="
        )
        meta.append({"name": fp.name, "path": str(fp), "bytes": sz, "sha256": digest})
    return "\n\n".join(blocks), meta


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


def _resolve_node_for_cmd(exe_path: pathlib.Path, search_path: str) -> str | None:
    local_node = exe_path.parent / "node.exe"
    if local_node.is_file():
        return str(local_node)
    return shutil.which("node.exe", path=search_path) or shutil.which("node", path=search_path)


def _resolve_runner_for_path(exe_path: pathlib.Path, search_path: str, backend: str) -> list[str]:
    """Build runner argv prefix; bypass cmd.exe quoting on Windows for known npm .cmd shims."""
    if exe_path.suffix.lower() == ".py":
        return [sys.executable, "-B", "-X", "utf8", str(exe_path)]

    if os.name == "nt" and exe_path.suffix.lower() == ".cmd":
        base_dir = exe_path.parent
        candidates: list[pathlib.Path] = []
        if backend == "codex":
            candidates.append(base_dir / "node_modules" / "@openai" / "codex" / "bin" / "codex.js")
        elif backend == "gemini":
            candidates.extend(
                [
                    base_dir / "node_modules" / "@google" / "gemini-cli" / "dist" / "index.js",
                    base_dir / "node_modules" / "@google" / "gemini-cli" / "bundle" / "gemini.js",
                ]
            )
        for js_path in candidates:
            if js_path.is_file():
                node_bin = _resolve_node_for_cmd(exe_path, search_path)
                if node_bin:
                    return [node_bin, str(js_path)]
    return [str(exe_path)]


def find_cli_runner(backend: str, bin_override: str = "") -> list[str]:
    search_path = _augment_path_env()
    if bin_override:
        cand = pathlib.Path(bin_override)
        if cand.is_file():
            return _resolve_runner_for_path(cand.resolve(), search_path, backend)
        which_override = shutil.which(bin_override, path=search_path)
        if which_override:
            return _resolve_runner_for_path(pathlib.Path(which_override), search_path, backend)
        raise FileNotFoundError(f"Specified executable for backend '{backend}' not found: {bin_override}")

    if backend == "codex":
        names = ("codex.cmd", "codex.exe", "codex") if os.name == "nt" else ("codex",)
        install_hint = "npm install -g @openai/codex"
    elif backend == "gemini":
        names = ("gemini.cmd", "gemini.exe", "gemini") if os.name == "nt" else ("gemini",)
        install_hint = "npm install -g @google/gemini-cli"
    else:
        raise ValueError(f"CLI lookup not applicable to backend '{backend}'")

    for name in names:
        found = shutil.which(name, path=search_path)
        if found:
            return _resolve_runner_for_path(pathlib.Path(found), search_path, backend)
    raise FileNotFoundError(f"CLI executable for backend '{backend}' not found in PATH. Install via: {install_hint}")


def _probe_help(argv: list[str]) -> str:
    try:
        res = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        return (res.stdout or "") + "\n" + (res.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return ""


def detect_codex_workspace_write_flags(runner_prefix: list[str]) -> list[str]:
    help_text = _probe_help([*runner_prefix, "exec", "--help"])
    if "--approve-for-me" in help_text:
        return ["--approve-for-me"]
    if "--full-auto" in help_text:
        return ["-s", "workspace-write", "--full-auto"]
    return ["-s", "workspace-write"]


def build_codex_command(
    runner_prefix: list[str],
    work_dir: pathlib.Path,
    final_path: pathlib.Path,
    *,
    is_resume: bool,
    resume_session_id: str,
    model: str,
    reasoning_effort: str,
    sandbox: str,
    bypass_sandbox: bool,
) -> tuple[list[str], str]:
    cmd: list[str] = [*runner_prefix, "exec"]
    if is_resume:
        cmd.extend(["resume", resume_session_id])
    else:
        cmd.extend(["-C", str(work_dir)])

    if model:
        cmd.extend(["-m", model])
    if reasoning_effort:
        cmd.extend(["-c", f"model_reasoning_effort={reasoning_effort}"])

    sandbox_label = sandbox
    if bypass_sandbox:
        cmd.extend(["-c", "approval_policy=never", "--dangerously-bypass-approvals-and-sandbox"])
        sandbox_label = "bypassed"
    elif not is_resume:
        if sandbox == "workspace-write":
            ws_flags = detect_codex_workspace_write_flags(runner_prefix)
            cmd.extend(ws_flags)
            if "--approve-for-me" in ws_flags:
                sandbox_label = "workspace-write (approve-for-me)"
            elif "--full-auto" in ws_flags:
                sandbox_label = "workspace-write (full-auto)"
        else:
            cmd.extend(["-s", sandbox])

    cmd.extend(["--skip-git-repo-check", "--json", "-o", str(final_path), "-"])
    return cmd, sandbox_label


def build_gemini_command(
    runner_prefix: list[str],
    *,
    is_resume: bool,
    resume_session_id: str,
    model: str,
    sandbox: str,
    bypass_sandbox: bool,
) -> tuple[list[str], str, bool]:
    help_text = _probe_help([*runner_prefix, "--help"])
    has_stream_json = "--output-format" in help_text and ("stream-json" in help_text or "output-format" in help_text)
    cmd: list[str] = [*runner_prefix]

    if model:
        cmd.extend(["-m", model])
    if is_resume:
        cmd.extend(["--resume", resume_session_id])

    sandbox_label = sandbox
    if bypass_sandbox:
        if "--yolo" in help_text:
            cmd.append("--yolo")
            sandbox_label = "bypassed (yolo)"
        else:
            sandbox_label = "bypassed"
    elif sandbox == "workspace-write":
        if "--approval-mode" in help_text:
            cmd.extend(["--approval-mode", "auto_edit"])
            sandbox_label = "workspace-write (auto_edit)"
    elif sandbox == "read-only":
        if "--approval-mode" in help_text:
            cmd.extend(["--approval-mode", "default"])
            sandbox_label = "read-only"

    if has_stream_json:
        cmd.extend(["--output-format", "stream-json"])

    cmd.extend(["-p", ""])
    return cmd, sandbox_label, has_stream_json


def _strip_outer_quotes(token: str) -> str:
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ('"', "'"):
        return token[1:-1]
    return token


def build_custom_command(
    template: str,
    *,
    prompt_file: pathlib.Path,
    final_file: pathlib.Path,
    work_dir: pathlib.Path,
    model: str,
    role: str,
    tag: str,
    session_id: str,
) -> list[str]:
    if not template.strip():
        raise ValueError("Backend 'custom-cmd' requires --backend-cmd template.")
    rendered = template.format(
        prompt_file=str(prompt_file),
        final_file=str(final_file),
        work_dir=str(work_dir),
        model=model,
        role=role,
        tag=tag,
        session_id=session_id,
    )
    tokens = shlex.split(rendered, posix=(os.name != "nt"))
    if os.name == "nt":
        tokens = [_strip_outer_quotes(t) for t in tokens]
    if not tokens:
        raise ValueError("--backend-cmd produced an empty command.")
    return tokens


def _run_subprocess_with_watchdog(
    cmd: list[str],
    *,
    work_dir: pathlib.Path,
    saved_prompt_path: pathlib.Path,
    stderr_path: pathlib.Path,
    stream_path: pathlib.Path,
    max_minutes: float,
    idle_timeout: int,
    on_start: Callable[[int], None],
    on_line: Callable[[str], None],
) -> tuple[int, str | None, float]:
    timeout_reason: str | None = None
    start_mono = time.monotonic()
    last_activity = [start_mono]
    stop_event = threading.Event()
    max_sec = max_minutes * 60.0 if max_minutes > 0 else 0.0
    idle_sec = float(idle_timeout) if idle_timeout > 0 else 0.0
    exit_code = 1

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
        on_start(proc.pid)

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
                on_line(line)
            exit_code = proc.wait()
        finally:
            stop_event.set()
            if wd_thread is not None:
                wd_thread.join(timeout=2)

    elapsed = round(time.monotonic() - start_mono, 2)
    if timeout_reason:
        exit_code = 124
    return exit_code, timeout_reason, elapsed


def run_codex_backend(
    cmd: list[str],
    *,
    work_dir: pathlib.Path,
    saved_prompt_path: pathlib.Path,
    stderr_path: pathlib.Path,
    stream_path: pathlib.Path,
    max_minutes: float,
    idle_timeout: int,
    on_start: Callable[[int], None],
    on_session_id: Callable[[str], None],
) -> tuple[int, str | None, float]:
    def _on_line(line: str) -> None:
        if '"thread.started"' in line:
            m = THREAD_ID_RE.search(line)
            if m:
                on_session_id(m.group(1))
        if '"turn.started"' in line or '"turn.completed"' in line:
            print(line.rstrip("\r\n"), flush=True)

    return _run_subprocess_with_watchdog(
        cmd,
        work_dir=work_dir,
        saved_prompt_path=saved_prompt_path,
        stderr_path=stderr_path,
        stream_path=stream_path,
        max_minutes=max_minutes,
        idle_timeout=idle_timeout,
        on_start=on_start,
        on_line=_on_line,
    )


def _extract_gemini_text(obj: dict[str, Any]) -> str:
    ev_type = str(obj.get("type", ""))
    if ev_type == "message" and obj.get("role") == "assistant":
        content = obj.get("content", "")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [str(p.get("text", "")) for p in content if isinstance(p, dict) and "text" in p]
            return "".join(parts)
    if ev_type in ("result", "response") and isinstance(obj.get("response"), str):
        return str(obj["response"])
    if isinstance(obj.get("text"), str) and obj.get("role") == "assistant":
        return str(obj["text"])
    return ""


def _extract_usage(obj: dict[str, Any]) -> dict[str, int] | None:
    usage = obj.get("usage")
    if isinstance(usage, dict):
        return {
            "input_tokens": int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0),
            "output_tokens": int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0),
        }
    stats = obj.get("stats")
    if isinstance(stats, dict):
        in_tok = stats.get("input_tokens", stats.get("prompt_tokens"))
        out_tok = stats.get("output_tokens", stats.get("completion_tokens"))
        if in_tok is not None or out_tok is not None:
            return {"input_tokens": int(in_tok or 0), "output_tokens": int(out_tok or 0)}
    return None


def run_gemini_backend(
    cmd: list[str],
    *,
    work_dir: pathlib.Path,
    saved_prompt_path: pathlib.Path,
    stderr_path: pathlib.Path,
    stream_path: pathlib.Path,
    final_path: pathlib.Path,
    max_minutes: float,
    idle_timeout: int,
    on_start: Callable[[int], None],
    on_session_id: Callable[[str], None],
) -> tuple[int, str | None, float]:
    assistant_chunks: list[str] = []
    plain_lines: list[str] = []
    saw_json = False
    last_usage: dict[str, int] | None = None
    sid_emitted = False

    def _on_line(line: str) -> None:
        nonlocal saw_json, last_usage, sid_emitted
        stripped = line.strip()
        if not stripped:
            return
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError:
                plain_lines.append(line)
                return
            if isinstance(obj, dict):
                saw_json = True
                if not sid_emitted:
                    sid = obj.get("session_id") or obj.get("thread_id")
                    if isinstance(sid, str) and sid.strip():
                        sid_emitted = True
                        on_session_id(sid.strip())
                chunk = _extract_gemini_text(obj)
                if chunk:
                    assistant_chunks.append(chunk)
                u = _extract_usage(obj)
                if u is not None:
                    last_usage = u
                return
        plain_lines.append(line)

    exit_code, timeout_reason, elapsed = _run_subprocess_with_watchdog(
        cmd,
        work_dir=work_dir,
        saved_prompt_path=saved_prompt_path,
        stderr_path=stderr_path,
        stream_path=stream_path,
        max_minutes=max_minutes,
        idle_timeout=idle_timeout,
        on_start=on_start,
        on_line=_on_line,
    )

    # Append normalized turn.completed line for pulse_status.py token extraction if available.
    if last_usage is not None:
        with stream_path.open("a", encoding="utf-8") as sf:
            sf.write(json.dumps({"type": "turn.completed", "usage": last_usage}) + "\n")

    if assistant_chunks:
        final_path.write_text("".join(assistant_chunks).strip() + "\n", encoding="utf-8")
    elif not saw_json and plain_lines:
        final_path.write_text("".join(plain_lines).strip() + "\n", encoding="utf-8")

    return exit_code, timeout_reason, elapsed


def resolve_openai_compat_config(
    *,
    api_base: str,
    model: str,
    api_key_env: str,
) -> tuple[str, str, str]:
    resolved_base = (
        api_base.strip()
        or os.environ.get("PULSEFORGE_API_BASE", "").strip()
        or os.environ.get("OPENAI_BASE_URL", "").strip()
    )
    if not resolved_base:
        raise ValueError(
            "Backend 'openai-compat' requires --api-base (or env PULSEFORGE_API_BASE / OPENAI_BASE_URL)."
        )
    resolved_model = model.strip() or os.environ.get("PULSEFORGE_MODEL", "").strip()
    if not resolved_model:
        raise ValueError("Backend 'openai-compat' requires --model (or env PULSEFORGE_MODEL).")
    env_name = api_key_env.strip() or "OPENAI_API_KEY"
    return resolved_base.rstrip("/"), resolved_model, env_name


def run_openai_compat_backend(
    *,
    api_base: str,
    model: str,
    api_key_env: str,
    prompt_text: str,
    is_resume: bool,
    resume_session_id: str,
    log_dir: pathlib.Path,
    stderr_path: pathlib.Path,
    stream_path: pathlib.Path,
    final_path: pathlib.Path,
    max_minutes: float,
    on_start: Callable[[int], None],
    on_session_id: Callable[[str], None],
    inlined_files_meta: list[dict[str, Any]] | None = None,
) -> tuple[int, str | None, float]:
    session_id = resume_session_id.strip() if is_resume and resume_session_id.strip() else str(uuid.uuid4())
    history_path = log_dir / f"history_{session_id}.json"
    history_meta_path = log_dir / f"history_{session_id}.meta.json"
    prev_meta = inspect_openai_compat_history(log_dir, session_id) if is_resume else {
        "origin_api_base": "",
        "last_api_base": "",
        "models": [],
        "inlined_files": [],
    }

    messages: list[dict[str, str]] = []
    if history_path.is_file():
        try:
            loaded = json.loads(history_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                messages = [m for m in loaded if isinstance(m, dict) and "role" in m and "content" in m]
        except (OSError, json.JSONDecodeError):
            messages = []
    messages.append({"role": "user", "content": prompt_text})

    endpoint = f"{api_base.rstrip('/')}/chat/completions"
    payload_bytes = json.dumps({"model": model, "messages": messages}, ensure_ascii=False).encode("utf-8")

    headers = {"Content-Type": "application/json"}
    # Read API key strictly from environment; NEVER write it to disk, logs, or stdout/stderr.
    api_key_val = os.environ.get(api_key_env, "")
    if api_key_val:
        headers["Authorization"] = f"Bearer {api_key_val}"

    on_start(os.getpid())
    on_session_id(session_id)
    start_mono = time.monotonic()
    timeout_sec = max_minutes * 60.0 if max_minutes > 0 else 300.0

    with stream_path.open("w", encoding="utf-8") as stream_fh:
        stream_fh.write(json.dumps({"type": "thread.started", "thread_id": session_id}) + "\n")
        stream_fh.write(json.dumps({"type": "turn.started"}) + "\n")
        stream_fh.flush()

        req = urllib.request.Request(endpoint, data=payload_bytes, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                raw_body = resp.read().decode("utf-8", errors="replace")
        except TimeoutError as exc:
            elapsed = round(time.monotonic() - start_mono, 2)
            stderr_path.write_text(f"HTTP timeout calling {endpoint}: {exc}\n", encoding="utf-8")
            return 124, "TIMEOUT", elapsed
        except urllib.error.HTTPError as exc:
            elapsed = round(time.monotonic() - start_mono, 2)
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except OSError:
                pass
            if api_key_val and api_key_val in err_body:
                err_body = err_body.replace(api_key_val, "[REDACTED]")
            stderr_path.write_text(f"HTTP {exc.code} calling {endpoint}: {err_body}\n", encoding="utf-8")
            return 1, None, elapsed
        except (urllib.error.URLError, OSError) as exc:
            elapsed = round(time.monotonic() - start_mono, 2)
            msg = str(exc)
            if api_key_val and api_key_val in msg:
                msg = msg.replace(api_key_val, "[REDACTED]")
            stderr_path.write_text(f"Request failed calling {endpoint}: {msg}\n", encoding="utf-8")
            if "timed out" in msg.lower():
                return 124, "TIMEOUT", elapsed
            return 1, None, elapsed

    elapsed = round(time.monotonic() - start_mono, 2)
    stderr_path.write_text("", encoding="utf-8")

    try:
        resp_obj = json.loads(raw_body)
        choices = resp_obj.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ValueError("Missing 'choices[0]' in response JSON.")
        msg_obj = choices[0].get("message") or {}
        content = msg_obj.get("content", "")
        if isinstance(content, list):
            assistant_text = "".join(
                str(part.get("text", "")) for part in content if isinstance(part, dict) and "text" in part
            )
        else:
            assistant_text = str(content)
    except (json.JSONDecodeError, ValueError) as exc:
        stderr_path.write_text(f"Invalid response payload from {endpoint}: {exc}\n", encoding="utf-8")
        return 1, None, elapsed

    usage = _extract_usage(resp_obj) or {"input_tokens": 0, "output_tokens": 0}
    messages.append({"role": "assistant", "content": assistant_text})
    history_path.write_text(json.dumps(messages, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Persist endpoint, model, and cumulative inlined-file lineage for future resume checks.
    norm_base = api_base.rstrip("/")
    origin_base = str(prev_meta.get("origin_api_base") or norm_base).rstrip("/")
    merged_models: list[str] = list(prev_meta.get("models") or [])
    if model and model not in merged_models:
        merged_models.append(model)
    merged_files: list[dict[str, Any]] = []
    seen_file_keys: set[tuple[str, str]] = set()
    for item in list(prev_meta.get("inlined_files") or []) + list(inlined_files_meta or []):
        if isinstance(item, dict) and item.get("name"):
            fk = (str(item.get("name")), str(item.get("sha256", "")))
            if fk not in seen_file_keys:
                seen_file_keys.add(fk)
                merged_files.append(dict(item))
    history_meta_obj = {
        "session_id": session_id,
        "origin_api_base": origin_base,
        "last_api_base": norm_base,
        "models": merged_models,
        "inlined_files": merged_files,
        "updated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    history_meta_path.write_text(json.dumps(history_meta_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    final_path.write_text(assistant_text.strip() + "\n", encoding="utf-8")

    with stream_path.open("a", encoding="utf-8") as stream_fh:
        ev_done = {"type": "turn.completed", "usage": usage}
        stream_fh.write(json.dumps(ev_done) + "\n")
    print(json.dumps({"type": "turn.completed", "usage": usage}), flush=True)
    return 0, None, elapsed


def run_custom_cmd_backend(
    cmd: list[str],
    *,
    work_dir: pathlib.Path,
    saved_prompt_path: pathlib.Path,
    stderr_path: pathlib.Path,
    stream_path: pathlib.Path,
    final_path: pathlib.Path,
    session_id: str,
    max_minutes: float,
    idle_timeout: int,
    on_start: Callable[[int], None],
    on_session_id: Callable[[str], None],
) -> tuple[int, str | None, float]:
    stdout_lines: list[str] = []
    sid_emitted = False

    def _on_line(line: str) -> None:
        nonlocal sid_emitted
        stdout_lines.append(line)
        if not sid_emitted:
            m = SESSION_ID_RE.search(line) or THREAD_ID_RE.search(line)
            if m:
                sid_emitted = True
                on_session_id(m.group(1))

    def _wrapped_start(pid: int) -> None:
        on_start(pid)
        if session_id:
            on_session_id(session_id)

    exit_code, timeout_reason, elapsed = _run_subprocess_with_watchdog(
        cmd,
        work_dir=work_dir,
        saved_prompt_path=saved_prompt_path,
        stderr_path=stderr_path,
        stream_path=stream_path,
        max_minutes=max_minutes,
        idle_timeout=idle_timeout,
        on_start=_wrapped_start,
        on_line=_on_line,
    )
    if not final_path.is_file() and stdout_lines:
        final_path.write_text("".join(stdout_lines).strip() + "\n", encoding="utf-8")
    return exit_code, timeout_reason, elapsed
