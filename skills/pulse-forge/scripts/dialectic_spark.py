#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Parallel adversarial clean-room spark launcher for PulseForge v1.2.

Zero third-party dependencies (Python 3.10+ stdlib only).
Spawns two physically isolated clean-room `spark` sessions concurrently via
`invoke_research.py` (supports heterogeneous `--pro-backend` / `--anti-backend`):
  - `--track formal`: `prover` (`<TAG>_PRO`) vs `refuter` (`<TAG>_REF`)
  - `--track empirical`: `proposer` (`<TAG>_PRO`) vs `confounder-hunter` (`<TAG>_CON`)

Writes `<lab_root>/_sparks/dialectic_<TAG>_summary.json` summarizing both sides.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
from typing import Any

SCHEMA_VERSION = "pulse-forge.dialectic-spark.v1"
TAG_RE = re.compile(r"^[A-Za-z0-9_\-]+$")

DEFAULT_PROMPTS: dict[str, dict[str, tuple[str, str, str]]] = {
    "formal": {
        "pro": (
            "prover",
            "PRO",
            "请独立复算核心算例，提出最紧致可证的定理路线或高效算法，并写出零依赖最小验证脚本。",
        ),
        "anti": (
            "refuter",
            "REF",
            "请专攻拆台证伪：寻找退化边界反例、隐藏前提漏洞、复杂度偷步与公开文献已有先例，并用脚本实证。",
        ),
    },
    "empirical": {
        "pro": (
            "proposer",
            "PRO",
            "请从数据生成机理和领域先验出发，提出无泄漏建模假设、最小强基线与单变量消融计划。",
        ),
        "anti": (
            "confounder-hunter",
            "CON",
            "请专攻排查泄漏与伪影：挖掘分组/时间穿越、批次捷径、评估指标盲区与脆弱负控，并给出反证方案。",
        ),
    },
}


def _build_side_cmd(
    invoke_script: pathlib.Path,
    args: argparse.Namespace,
    lab_root: pathlib.Path,
    stance: str,
    side_tag: str,
    prompt_text: str,
    side_backend: str,
    side_model: str,
    side_bin: str,
) -> list[str]:
    cmd: list[str] = [
        sys.executable,
        "-B",
        "-X",
        "utf8",
        str(invoke_script),
        "--backend",
        side_backend,
        "--role",
        "spark",
        "--stance",
        stance,
        "--tag",
        side_tag,
        "--lab-root",
        str(lab_root),
        "--crystal-files",
        *[str(pathlib.Path(cf).resolve()) for cf in args.crystal_files],
        "--prompt",
        prompt_text,
        "--sandbox",
        args.sandbox,
    ]
    if side_model:
        cmd.extend(["--model", side_model])
    if args.reasoning_effort:
        cmd.extend(["--reasoning-effort", args.reasoning_effort])
    if args.bypass_sandbox:
        cmd.append("--bypass-sandbox")
    if args.allow_ai_identity:
        cmd.append("--allow-ai-identity")
    if args.max_minutes > 0:
        cmd.extend(["--max-minutes", str(args.max_minutes)])
    if args.idle_timeout > 0:
        cmd.extend(["--idle-timeout", str(args.idle_timeout)])
    if side_bin:
        cmd.extend(["--backend-bin", side_bin])
    if args.api_base:
        cmd.extend(["--api-base", args.api_base])
    if args.api_key_env:
        cmd.extend(["--api-key-env", args.api_key_env])
    if args.backend_cmd:
        cmd.extend(["--backend-cmd", args.backend_cmd])
    if args.inline_files:
        cmd.append("--inline-files")
    if args.max_inline_bytes != 262144:
        cmd.extend(["--max-inline-bytes", str(args.max_inline_bytes)])
    if args.dry_run:
        cmd.append("--dry-run")
    return cmd


def _find_session_meta(lab_root: pathlib.Path, side_tag: str) -> dict[str, Any] | None:
    sparks_dir = lab_root / "_sparks"
    if not sparks_dir.is_dir():
        return None
    matches = sorted(
        sparks_dir.glob(f"spark_*_{side_tag}/logs/session_{side_tag}.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not matches:
        return None
    try:
        return json.loads(matches[0].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch two parallel adversarial clean-room PulseForge sparks.")
    parser.add_argument("--track", required=True, choices=("formal", "empirical"))
    parser.add_argument("--tag", required=True, help="Base tag matching ^[A-Za-z0-9_-]+$")
    parser.add_argument("--lab-root", default=os.getcwd())
    parser.add_argument("--crystal-files", nargs="+", required=True)
    parser.add_argument("--pro-prompt", default="")
    parser.add_argument("--anti-prompt", default="")
    parser.add_argument("--backend", default="codex", choices=("codex", "gemini", "openai-compat", "custom-cmd"))
    parser.add_argument("--pro-backend", default="", choices=("", "codex", "gemini", "openai-compat", "custom-cmd"))
    parser.add_argument("--anti-backend", default="", choices=("", "codex", "gemini", "openai-compat", "custom-cmd"))
    parser.add_argument("--model", default="")
    parser.add_argument("--pro-model", default="")
    parser.add_argument("--anti-model", default="")
    parser.add_argument("--reasoning-effort", default="")
    parser.add_argument("--sandbox", default="workspace-write", choices=("read-only", "workspace-write", "danger-full-access"))
    parser.add_argument("--bypass-sandbox", action="store_true")
    parser.add_argument("--allow-ai-identity", action="store_true")
    parser.add_argument("--max-minutes", type=float, default=0.0)
    parser.add_argument("--idle-timeout", type=int, default=0)
    parser.add_argument("--backend-bin", default="")
    parser.add_argument("--pro-bin", default="")
    parser.add_argument("--anti-bin", default="")
    parser.add_argument("--codex-bin", default="", help="Legacy alias for --backend-bin.")
    parser.add_argument("--api-base", default="")
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--backend-cmd", default="")
    parser.add_argument("--inline-files", action="store_true", help="Confirm sending crystal files inline for openai-compat.")
    parser.add_argument("--max-inline-bytes", type=int, default=262144, help="Max total inline bytes for HTTP backends.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if not TAG_RE.match(args.tag):
        print(f"Invalid --tag '{args.tag}'; must match ^[A-Za-z0-9_-]+$", file=sys.stderr)
        return 1

    for cf in args.crystal_files:
        if not pathlib.Path(cf).is_file():
            print(f"Crystal file not found: {cf}", file=sys.stderr)
            return 1

    lab_root = pathlib.Path(args.lab_root).resolve()
    sparks_dir = lab_root / "_sparks"
    sparks_dir.mkdir(parents=True, exist_ok=True)
    invoke_script = pathlib.Path(__file__).resolve().parent / "invoke_research.py"

    cfg = DEFAULT_PROMPTS[args.track]
    pro_stance, pro_suf, pro_default = cfg["pro"]
    anti_stance, anti_suf, anti_default = cfg["anti"]

    base_bin = args.backend_bin or args.codex_bin
    pro_backend = args.pro_backend or args.backend
    anti_backend = args.anti_backend or args.backend
    pro_model = args.pro_model or args.model
    anti_model = args.anti_model or args.model
    pro_bin = args.pro_bin or base_bin
    anti_bin = args.anti_bin or base_bin

    sides_spec = [
        (pro_stance, f"{args.tag}_{pro_suf}", args.pro_prompt or pro_default, pro_backend, pro_model, pro_bin),
        (anti_stance, f"{args.tag}_{anti_suf}", args.anti_prompt or anti_default, anti_backend, anti_model, anti_bin),
    ]

    procs: list[tuple[str, str, str, str, subprocess.Popen[str]]] = []
    for stance, side_tag, prompt_text, side_backend, side_model, side_bin in sides_spec:
        cmd = _build_side_cmd(
            invoke_script,
            args,
            lab_root,
            stance,
            side_tag,
            prompt_text,
            side_backend,
            side_model,
            side_bin,
        )
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        procs.append((stance, side_tag, side_backend, side_model, proc))

    sides_out: list[dict[str, Any]] = []
    any_failed = False
    for stance, side_tag, side_backend, side_model, proc in procs:
        stdout_txt, stderr_txt = proc.communicate()
        rc = proc.returncode
        if rc != 0:
            any_failed = True
        meta = _find_session_meta(lab_root, side_tag)
        sides_out.append(
            {
                "stance": stance,
                "tag": side_tag,
                "backend": meta.get("backend", side_backend) if meta else side_backend,
                "model": meta.get("model", side_model or "<config.toml default>") if meta else (side_model or "<config.toml default>"),
                "exit_code": rc,
                "state": meta.get("state") if meta else ("COMPLETED" if rc == 0 else "FAILED"),
                "work_dir": meta.get("work_dir") if meta else None,
                "session_id": meta.get("session_id") if meta else None,
                "final_markdown": meta.get("final_markdown") if meta else None,
                "stderr_tail": stderr_txt.strip()[-500:] if stderr_txt.strip() else "",
            }
        )
        if stderr_txt.strip():
            print(f"[{side_tag}:{stance}:{side_backend}] {stderr_txt.strip()}", file=sys.stderr)

    summary_path = sparks_dir / f"dialectic_{args.tag}_summary.json"
    summary = {
        "schema": SCHEMA_VERSION,
        "tag": args.tag,
        "track": args.track,
        "created_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "dry_run": bool(args.dry_run),
        "all_succeeded": not any_failed,
        "sides": sides_out,
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"summary_file": str(summary_path), **summary}, ensure_ascii=False))
    return 1 if any_failed else 0


if __name__ == "__main__":
    sys.exit(main())
