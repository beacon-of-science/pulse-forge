#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Lean 4 compiler hard gate & static forbidden-construct checker for PulseForge v2.0.

Zero third-party dependencies (Python 3.10+ stdlib only).
Schema: `pulse-forge.lean-verify.v1`

Checks:
  1. Static scan (comment/string/char-literal aware, prime-safe for `h'` / `x''`):
     `sorry`, `admit`, `axiom`, `native_decide`, `unsafe`, `@[implemented_by/extern]`,
     and `set_option debug.skipKernelTC true`.
  2. Kernel build (optional `--cold-build` runs `lake clean` before `lake build`).
  3. `#print axioms` verification for requested `--theorems` against `--allowed-axioms`
     (default: `propext`, `Classical.choice`, `Quot.sound`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Any

SCHEMA_VERSION = "pulse-forge.lean-verify.v1"
DEFAULT_ALLOWED_AXIOMS = ("propext", "Classical.choice", "Quot.sound")
SKIP_DIRS = {".lake", ".git", "build", "__pycache__"}
REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)

STATIC_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("SORRY", re.compile(r"\bsorry\b")),
    ("ADMIT", re.compile(r"\badmit\b")),
    ("CUSTOM_AXIOM", re.compile(r"^\s*(?:(?:private|protected|noncomputable|unsafe)\s+)*axiom\b")),
    ("NATIVE_DECIDE", re.compile(r"\bnative_decide\b")),
    ("UNSAFE_KEYWORD", re.compile(r"\bunsafe\b")),
    ("EXTERN_OR_IMPLEMENTED_BY", re.compile(r"@\[[^\]]*\b(?:implemented_by|extern)\b[^\]]*\]")),
    ("SKIP_KERNEL_TC", re.compile(r"set_option\s+debug\.skipKernelTC\s+true")),
]

AXIOM_DEPS_RE = re.compile(r"^'([^']+)'\s+depends on axioms:\s*\[([^\]]*)\]\s*$")
AXIOM_NONE_RE = re.compile(r"^'([^']+)'\s+does not depend on any axioms\s*$")


def _is_link_or_junction(path: pathlib.Path) -> bool:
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


def collect_lean_files(target: pathlib.Path) -> list[pathlib.Path]:
    if target.is_file():
        return [target] if target.suffix == ".lean" else []
    files: list[pathlib.Path] = []
    stack = [target]
    while stack:
        cur = stack.pop()
        try:
            entries = sorted(os.scandir(cur), key=lambda e: e.name)
        except OSError:
            continue
        next_dirs: list[pathlib.Path] = []
        for entry in entries:
            ep = pathlib.Path(entry.path)
            if _is_link_or_junction(ep):
                continue
            if entry.is_dir(follow_symlinks=False):
                if entry.name in SKIP_DIRS:
                    continue
                next_dirs.append(ep)
            elif entry.is_file(follow_symlinks=False) and ep.suffix == ".lean":
                files.append(ep)
        for d in reversed(next_dirs):
            stack.append(d)
    return sorted(files)


def _is_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch in ("_", "'")


def strip_lean_comments_and_strings(src: str) -> str:
    """Strip nested block comments, line comments, strings, and char literals while preserving newlines."""
    out: list[str] = []
    n = len(src)
    i = 0
    block_depth = 0
    in_line_comment = False
    in_string = False

    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""

        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
                out.append("\n")
            else:
                out.append(" ")
            i += 1
            continue

        if block_depth > 0:
            if ch == "/" and nxt == "-":
                block_depth += 1
                out.append("  ")
                i += 2
                continue
            if ch == "-" and nxt == "/":
                block_depth -= 1
                out.append("  ")
                i += 2
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue

        if in_string:
            if ch == "\\" and i + 1 < n:
                out.append("\n" if nxt == "\n" else "  ")
                i += 2
                continue
            if ch == '"':
                in_string = False
                out.append(" ")
                i += 1
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue

        # Normal code context
        if ch == "-" and nxt == "-":
            in_line_comment = True
            out.append("  ")
            i += 2
            continue
        if ch == "/" and nxt == "-":
            block_depth = 1
            out.append("  ")
            i += 2
            continue
        if ch == '"':
            in_string = True
            out.append(" ")
            i += 1
            continue
        if ch == "'":
            prev = src[i - 1] if i > 0 else ""
            if not _is_ident_char(prev):
                # Escaped char literal like '\n' or '\''
                if i + 3 < n and src[i + 1] == "\\" and src[i + 2] != "\n" and src[i + 3] == "'":
                    out.append("    ")
                    i += 4
                    continue
                # Simple single-char literal like 'a'
                if i + 2 < n and src[i + 1] not in ("'", "\n", "\\") and src[i + 2] == "'":
                    out.append("   ")
                    i += 3
                    continue

        out.append(ch)
        i += 1

    return "".join(out)


def scan_static_violations(files: list[pathlib.Path], base_dir: pathlib.Path) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    for fp in files:
        raw_text = fp.read_text(encoding="utf-8", errors="replace")
        cleaned = strip_lean_comments_and_strings(raw_text)
        raw_lines = raw_text.splitlines()
        clean_lines = cleaned.splitlines()
        try:
            rel = fp.resolve().relative_to(base_dir.resolve()).as_posix()
        except ValueError:
            rel = fp.name

        for idx, clean_line in enumerate(clean_lines, start=1):
            for rule_name, pat in STATIC_RULES:
                if pat.search(clean_line):
                    snippet = raw_lines[idx - 1].strip() if idx - 1 < len(raw_lines) else clean_line.strip()
                    violations.append(
                        {
                            "rule": rule_name,
                            "file": rel,
                            "line": idx,
                            "snippet": snippet[:200],
                        }
                    )
    return violations


def _resolve_tool_runner(tool_name: str, override: str) -> list[str] | None:
    if override:
        cand = pathlib.Path(override)
        if cand.is_file():
            resolved = cand.resolve()
            if resolved.suffix.lower() == ".py":
                return [sys.executable, "-B", "-X", "utf8", str(resolved)]
            return [str(resolved)]
        found = shutil.which(override)
        if found:
            p = pathlib.Path(found)
            if p.suffix.lower() == ".py":
                return [sys.executable, "-B", "-X", "utf8", str(p)]
            return [str(p)]
        return None

    found = shutil.which(tool_name)
    return [found] if found else None


def _infer_import_module(target: pathlib.Path, lean_files: list[pathlib.Path]) -> str:
    lakefile_toml = target / "lakefile.toml"
    if lakefile_toml.is_file():
        txt = lakefile_toml.read_text(encoding="utf-8", errors="replace")
        m_lib = re.search(r'\[\[lean_lib\]\][^\[]*?name\s*=\s*"([^"]+)"', txt, re.DOTALL)
        if m_lib:
            return m_lib.group(1).strip()
        m_pkg = re.search(r'^name\s*=\s*"([^"]+)"', txt, re.MULTILINE)
        if m_pkg:
            return m_pkg.group(1).strip()

    lakefile_lean = target / "lakefile.lean"
    if lakefile_lean.is_file():
        txt = lakefile_lean.read_text(encoding="utf-8", errors="replace")
        m_lib = re.search(r"lean_lib\s+(?:«([^»]+)»|([A-Za-z0-9_]+))", txt)
        if m_lib:
            return (m_lib.group(1) or m_lib.group(2) or "").strip()

    for fp in lean_files:
        if fp.parent.resolve() == target.resolve() and fp.stem not in ("lakefile", "Main"):
            return fp.stem
    if lean_files:
        rel = lean_files[0].resolve().relative_to(target.resolve()).with_suffix("")
        return ".".join(rel.parts)
    return ""


def parse_print_axioms_output(output_text: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for raw_line in output_text.splitlines():
        line = raw_line.strip()
        m_none = AXIOM_NONE_RE.match(line)
        if m_none:
            found[m_none.group(1).strip()] = []
            continue
        m_deps = AXIOM_DEPS_RE.match(line)
        if m_deps:
            thm = m_deps.group(1).strip()
            body = m_deps.group(2).strip()
            axioms = [a.strip() for a in body.split(",") if a.strip()] if body else []
            found[thm] = axioms
    return found


def _run_cmd(argv: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Lean 4 compiler hard gate & static axiom/sorry verifier.")
    p.add_argument("target", help="Lean 4 project directory or single .lean file.")
    p.add_argument("--theorems", nargs="*", default=[], help="Theorem names to check via `#print axioms`.")
    p.add_argument(
        "--allowed-axioms",
        nargs="*",
        default=list(DEFAULT_ALLOWED_AXIOMS),
        help="Whitelisted standard axioms.",
    )
    p.add_argument("--import-module", default="", help="Optional module name imported for Lake-mode axiom check.")
    p.add_argument("--cold-build", action="store_true", help="Run `lake clean` before `lake build` in Lake projects.")
    p.add_argument("--static-only", action="store_true", help="Run only static forbidden-construct checks (skip compiler).")
    p.add_argument("--lean-bin", default="", help="Optional path/override for `lean` executable.")
    p.add_argument("--lake-bin", default="", help="Optional path/override for `lake` executable.")
    p.add_argument("--out", default="", help="Optional JSON report output path.")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    target = pathlib.Path(args.target).resolve()
    if not target.exists():
        report = {
            "schema": SCHEMA_VERSION,
            "verified_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "target": str(target),
            "mode": "unknown",
            "status": "FAIL",
            "compiler_checked": False,
            "errors": [f"TARGET_NOT_FOUND: {target}"],
        }
        print(json.dumps(report, ensure_ascii=False), file=sys.stderr)
        return 1

    base_dir = target.parent if target.is_file() else target
    lean_files = collect_lean_files(target)
    if not lean_files:
        report = {
            "schema": SCHEMA_VERSION,
            "verified_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "target": str(target),
            "mode": "unknown",
            "status": "FAIL",
            "compiler_checked": False,
            "errors": [f"NO_LEAN_FILES_FOUND: {target}"],
        }
        print(json.dumps(report, ensure_ascii=False), file=sys.stderr)
        return 1

    is_lake_project = target.is_dir() and (
        (target / "lakefile.lean").is_file()
        or (target / "lakefile.toml").is_file()
        or bool(args.lake_bin)
    )
    if target.is_file():
        mode = "single_file"
    elif is_lake_project:
        mode = "lake_project"
    else:
        mode = "directory_files"

    violations = scan_static_violations(lean_files, base_dir)
    errors: list[str] = []
    build_ok: bool | None = None
    compiler_checked = False
    theorem_axioms: dict[str, list[str]] = {}
    forbidden_axioms: list[dict[str, Any]] = []
    unchecked_theorems: list[str] = []
    allowed_set = set(args.allowed_axioms)

    if not args.static_only:
        if mode == "lake_project":
            lake_runner = _resolve_tool_runner("lake", args.lake_bin)
            if lake_runner is None:
                errors.append("LEAN_TOOLCHAIN_NOT_FOUND: 'lake' executable not found.")
            else:
                compiler_checked = True
                if args.cold_build:
                    clean_res = _run_cmd([*lake_runner, "clean"], target)
                    if clean_res.returncode != 0:
                        errors.append(f"LAKE_CLEAN_FAILED: {(clean_res.stderr or clean_res.stdout).strip()[:400]}")
                build_res = _run_cmd([*lake_runner, "build"], target)
                if build_res.returncode != 0:
                    build_ok = False
                    errors.append(f"LAKE_BUILD_FAILED: {(build_res.stderr or build_res.stdout).strip()[:600]}")
                else:
                    build_ok = True

                if build_ok and args.theorems:
                    import_mod = args.import_module.strip() or _infer_import_module(target, lean_files)
                    lines: list[str] = []
                    if import_mod:
                        lines.append(f"import {import_mod}")
                    for thm in args.theorems:
                        lines.append(f"#print axioms {thm}")
                    tmp_path: pathlib.Path | None = None
                    try:
                        with tempfile.NamedTemporaryFile(
                            suffix=".lean", mode="w", encoding="utf-8", delete=False, dir=str(target)
                        ) as tf:
                            tf.write("\n".join(lines) + "\n")
                            tmp_path = pathlib.Path(tf.name)
                        ax_res = _run_cmd([*lake_runner, "env", "lean", str(tmp_path)], target)
                        combined = (ax_res.stdout or "") + "\n" + (ax_res.stderr or "")
                        if ax_res.returncode != 0:
                            errors.append(f"AXIOM_CHECK_FAILED: {combined.strip()[:600]}")
                        theorem_axioms = parse_print_axioms_output(combined)
                    finally:
                        if tmp_path is not None:
                            try:
                                tmp_path.unlink(missing_ok=True)
                            except OSError:
                                pass
        else:
            lean_runner = _resolve_tool_runner("lean", args.lean_bin)
            if lean_runner is None:
                errors.append("LEAN_TOOLCHAIN_NOT_FOUND: 'lean' executable not found.")
            else:
                compiler_checked = True
                if mode == "single_file":
                    check_res = _run_cmd([*lean_runner, str(target)], base_dir)
                    if check_res.returncode != 0:
                        build_ok = False
                        errors.append(f"LEAN_CHECK_FAILED: {(check_res.stderr or check_res.stdout).strip()[:600]}")
                    else:
                        build_ok = True
                    if build_ok and args.theorems:
                        orig = target.read_text(encoding="utf-8", errors="replace")
                        check_body = orig + "\n" + "\n".join(f"#print axioms {t}" for t in args.theorems) + "\n"
                        tmp_path = None
                        try:
                            with tempfile.NamedTemporaryFile(
                                suffix=".lean", mode="w", encoding="utf-8", delete=False, dir=str(base_dir)
                            ) as tf:
                                tf.write(check_body)
                                tmp_path = pathlib.Path(tf.name)
                            ax_res = _run_cmd([*lean_runner, str(tmp_path)], base_dir)
                            combined = (ax_res.stdout or "") + "\n" + (ax_res.stderr or "")
                            if ax_res.returncode != 0:
                                errors.append(f"AXIOM_CHECK_FAILED: {combined.strip()[:600]}")
                            theorem_axioms = parse_print_axioms_output(combined)
                        finally:
                            if tmp_path is not None:
                                try:
                                    tmp_path.unlink(missing_ok=True)
                                except OSError:
                                    pass
                else:
                    build_ok = True
                    for fp in lean_files:
                        check_res = _run_cmd([*lean_runner, str(fp)], base_dir)
                        if check_res.returncode != 0:
                            build_ok = False
                            errors.append(
                                f"LEAN_CHECK_FAILED ({fp.name}): {(check_res.stderr or check_res.stdout).strip()[:400]}"
                            )
                    if build_ok and args.theorems:
                        joined = "\n\n".join(fp.read_text(encoding="utf-8", errors="replace") for fp in lean_files)
                        check_body = joined + "\n" + "\n".join(f"#print axioms {t}" for t in args.theorems) + "\n"
                        tmp_path = None
                        try:
                            with tempfile.NamedTemporaryFile(
                                suffix=".lean", mode="w", encoding="utf-8", delete=False, dir=str(base_dir)
                            ) as tf:
                                tf.write(check_body)
                                tmp_path = pathlib.Path(tf.name)
                            ax_res = _run_cmd([*lean_runner, str(tmp_path)], base_dir)
                            combined = (ax_res.stdout or "") + "\n" + (ax_res.stderr or "")
                            if ax_res.returncode != 0:
                                errors.append(f"AXIOM_CHECK_FAILED: {combined.strip()[:600]}")
                            theorem_axioms = parse_print_axioms_output(combined)
                        finally:
                            if tmp_path is not None:
                                try:
                                    tmp_path.unlink(missing_ok=True)
                                except OSError:
                                    pass

        for thm in args.theorems:
            if thm not in theorem_axioms:
                unchecked_theorems.append(thm)
                errors.append(f"THEOREM_NOT_CHECKED: '{thm}' missing from `#print axioms` output.")
                continue
            bad = sorted(ax for ax in theorem_axioms[thm] if ax not in allowed_set)
            if bad:
                forbidden_axioms.append({"theorem": thm, "disallowed": bad, "all_axioms": theorem_axioms[thm]})
                errors.append(f"FORBIDDEN_AXIOM: '{thm}' uses disallowed axiom(s): {bad}")

    ok = (len(violations) == 0) and (len(errors) == 0) and (build_ok is not False)
    report: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "verified_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "target": str(target),
        "mode": mode,
        "file_count": len(lean_files),
        "status": "PASS" if ok else "FAIL",
        "static_only": bool(args.static_only),
        "compiler_checked": compiler_checked,
        "cold_build": bool(args.cold_build),
        "build_ok": build_ok,
        "allowed_axioms": sorted(allowed_set),
        "static_violations": violations,
        "theorem_axioms": theorem_axioms,
        "forbidden_axioms": forbidden_axioms,
        "unchecked_theorems": unchecked_theorems,
        "errors": errors,
    }

    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        out_path = pathlib.Path(args.out).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")

    print(json.dumps(report, ensure_ascii=False), file=(sys.stdout if ok else sys.stderr))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
