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
import hashlib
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

AXIOM_DEPS_RE = re.compile(r"^'(.+)'\s+depends on axioms:\s*\[([^\]]*)\]\s*$")
AXIOM_NONE_RE = re.compile(r"^'(.+)'\s+does not depend on any axioms\s*$")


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


SIGNATURE_SCHEMA = "pulse-forge.lean-signatures.v1"
LEAN_THM_NAME_RE = re.compile(r"^[A-Za-z0-9_'.«»]+$")
LEAN_CONTRACT_DECL_RE = re.compile(r"\b(?:example|theorem|lemma|def|abbrev|opaque)\b|#check\b")
LEAN_IDENT_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_'.]*")


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _merge_top_level_imports(source_body: str, extra_imports: list[str]) -> str:
    """Insert extra `import ...` statements at the top of a Lean file before declarations."""
    clean_extras = [m.strip() for m in extra_imports if m and m.strip()]
    if not clean_extras:
        return source_body

    lines = source_body.splitlines()
    existing_imports: set[str] = set()
    insert_at = 0
    for idx, raw_line in enumerate(lines):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        if stripped.startswith("import "):
            mod_name = stripped[len("import ") :].strip().split()[0]
            existing_imports.add(mod_name)
            insert_at = idx + 1
            continue
        break

    to_add = [f"import {m}" for m in clean_extras if m not in existing_imports]
    if not to_add:
        return source_body

    if insert_at == 0:
        return "\n".join(to_add) + "\n\n" + source_body
    head = lines[:insert_at]
    tail = lines[insert_at:]
    return "\n".join(head + to_add + tail) + "\n"


def scan_text_violations(raw_text: str, label: str) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    cleaned = strip_lean_comments_and_strings(raw_text)
    raw_lines = raw_text.splitlines()
    clean_lines = cleaned.splitlines()
    for idx, clean_line in enumerate(clean_lines, start=1):
        for rule_name, pat in STATIC_RULES:
            if pat.search(clean_line):
                snippet = raw_lines[idx - 1].strip() if idx - 1 < len(raw_lines) else clean_line.strip()
                violations.append(
                    {
                        "rule": rule_name,
                        "file": label,
                        "line": idx,
                        "snippet": snippet[:200],
                    }
                )
    return violations


def load_signature_contract(path: pathlib.Path) -> tuple[str, dict[str, Any]]:
    """Load and statically sanitize a frozen theorem signature contract (.json or .lean)."""
    if not path.is_file():
        raise ValueError(f"SIGNATURE_FILE_NOT_FOUND: {path}")

    raw_text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix == ".lean":
        contract_violations = scan_text_violations(raw_text, path.name)
        if contract_violations:
            rules = sorted({v["rule"] for v in contract_violations})
            raise ValueError(f"SIGNATURE_CONTRACT_VIOLATION: forbidden construct(s) {rules} in {path.name}")
        cleaned = strip_lean_comments_and_strings(raw_text)
        if not cleaned.strip() or not LEAN_CONTRACT_DECL_RE.search(cleaned):
            raise ValueError(
                f"SIGNATURE_EMPTY_CONTRACT: .lean contract '{path.name}' contains no executable type assertions after stripping comments."
            )
        ident_tokens = set(LEAN_IDENT_TOKEN_RE.findall(cleaned))
        return "lean", {
            "raw_lean": raw_text,
            "theorems": {},
            "imports": [],
            "preamble": "",
            "ident_tokens": ident_tokens,
        }

    if suffix != ".json":
        raise ValueError(f"SIGNATURE_UNSUPPORTED_FORMAT: expected .json or .lean, got '{path.suffix}'.")

    data = json.loads(raw_text)
    if not isinstance(data, dict):
        raise ValueError("SIGNATURE_INVALID_JSON: root must be an object.")

    if "theorems" in data:
        if "schema" in data and data.get("schema") != SIGNATURE_SCHEMA:
            raise ValueError(f"SIGNATURE_SCHEMA_MISMATCH: expected '{SIGNATURE_SCHEMA}', got '{data.get('schema')}'.")
        raw_thms = data.get("theorems")
        imports = data.get("imports", [])
        preamble = data.get("preamble", "")
        if not isinstance(imports, list) or not all(isinstance(x, str) for x in imports):
            raise ValueError("SIGNATURE_INVALID_IMPORTS: 'imports' must be a list of strings.")
        if not isinstance(preamble, str):
            raise ValueError("SIGNATURE_INVALID_PREAMBLE: 'preamble' must be a string.")
    else:
        raw_thms = data
        imports = []
        preamble = ""

    if not isinstance(raw_thms, dict) or not raw_thms:
        raise ValueError("SIGNATURE_EMPTY_THEOREMS: contract must specify at least one theorem signature.")

    parsed_thms: dict[str, dict[str, str]] = {}
    for thm_name, spec in raw_thms.items():
        if not isinstance(thm_name, str) or not LEAN_THM_NAME_RE.match(thm_name.strip()):
            raise ValueError(f"SIGNATURE_INVALID_THEOREM_NAME: '{thm_name}'.")
        name = thm_name.strip()
        if isinstance(spec, str):
            expected_type = spec.strip()
            term = name
        elif isinstance(spec, dict) and isinstance(spec.get("type"), str):
            expected_type = spec["type"].strip()
            term = str(spec.get("term", name)).strip()
        else:
            raise ValueError(f"SIGNATURE_INVALID_ENTRY: theorem '{name}' must map to a type string or {{'type': ...}}.")
        if not expected_type or not term:
            raise ValueError(f"SIGNATURE_EMPTY_ENTRY: theorem '{name}' has empty type or term.")
        for field_label, snippet in ((f"{path.name}:{name}.type", expected_type), (f"{path.name}:{name}.term", term)):
            bad = scan_text_violations(snippet, field_label)
            if bad:
                rules = sorted({v["rule"] for v in bad})
                raise ValueError(f"SIGNATURE_CONTRACT_VIOLATION: forbidden construct(s) {rules} in {field_label}")
        parsed_thms[name] = {"type": expected_type, "term": term}

    if preamble:
        bad_pre = scan_text_violations(preamble, f"{path.name}:preamble")
        if bad_pre:
            rules = sorted({v["rule"] for v in bad_pre})
            raise ValueError(f"SIGNATURE_CONTRACT_VIOLATION: forbidden construct(s) {rules} in preamble")

    return "json", {"raw_lean": "", "theorems": parsed_thms, "imports": imports, "preamble": preamble}


def _run_lean_snippet(
    runner: list[str],
    cwd: pathlib.Path,
    body: str,
) -> subprocess.CompletedProcess[str]:
    tmp_path: pathlib.Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            suffix=".lean", mode="w", encoding="utf-8", delete=False, dir=str(cwd)
        ) as tf:
            tf.write(body)
            tmp_path = pathlib.Path(tf.name)
        return _run_cmd([*runner, str(tmp_path)], cwd)
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def verify_signatures(
    runner: list[str],
    cwd: pathlib.Path,
    prefix_body: str,
    sig_kind: str,
    sig_data: dict[str, Any],
    requested_theorems: list[str] | None = None,
) -> tuple[bool, list[dict[str, str]], list[str]]:
    """Run kernel type checks against frozen theorem signatures."""
    mismatches: list[dict[str, str]] = []
    errors: list[str] = []

    if sig_kind == "lean":
        if requested_theorems:
            tokens: set[str] = sig_data.get("ident_tokens", set())
            uncovered = [
                t for t in requested_theorems
                if t not in tokens and t.rsplit(".", 1)[-1] not in tokens
            ]
            if len(uncovered) == len(requested_theorems):
                msg = f"SIGNATURE_UNCOVERED_THEOREMS: .lean contract does not reference any requested theorem(s): {requested_theorems}"
                mismatches.append({"theorem": ",".join(requested_theorems), "expected_type": "<lean contract>", "error": msg})
                errors.append(msg)
                return False, mismatches, errors
        check_body = prefix_body + "\n" + sig_data["raw_lean"] + "\n"
        res = _run_lean_snippet(runner, cwd, check_body)
        if res.returncode != 0:
            err_txt = ((res.stderr or "") + "\n" + (res.stdout or "")).strip()[:600]
            mismatches.append({"theorem": "<contract.lean>", "expected_type": "<lean contract>", "error": err_txt})
            errors.append(f"SIGNATURE_MISMATCH (<contract.lean>): {err_txt}")
            return False, mismatches, errors
        return True, mismatches, errors

    extra_imports = list(sig_data.get("imports", []))
    preamble = sig_data.get("preamble", "")
    ordered_prefix = _merge_top_level_imports(prefix_body, extra_imports)
    header_parts = [p for p in (ordered_prefix, preamble) if p.strip()]
    base_prefix = "\n\n".join(header_parts)
    theorems: dict[str, dict[str, str]] = sig_data["theorems"]

    for thm_name, spec in theorems.items():
        guard = (
            f"{base_prefix}\n\n"
            "section _PulseForgeSigGuard\n"
            f"example : {spec['type']} := {spec['term']}\n"
            "end _PulseForgeSigGuard\n"
        )
        res = _run_lean_snippet(runner, cwd, guard)
        if res.returncode != 0:
            err_txt = ((res.stderr or "") + "\n" + (res.stdout or "")).strip()[:600]
            mismatches.append(
                {
                    "theorem": thm_name,
                    "expected_type": spec["type"],
                    "error": err_txt,
                }
            )
            errors.append(f"SIGNATURE_MISMATCH ({thm_name}): {err_txt}")

    return len(mismatches) == 0, mismatches, errors


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Lean 4 compiler hard gate & static axiom/sorry verifier.")
    p.add_argument("target", help="Lean 4 project directory or single .lean file.")
    p.add_argument("--theorems", nargs="*", default=[], help="Theorem names to check via `#print axioms`.")
    p.add_argument(
        "--expected-signatures",
        default="",
        help="Optional frozen signature contract (.json or .lean) checked by the Lean kernel.",
    )
    p.add_argument(
        "--require-full-signature-coverage",
        action="store_true",
        help="Fail if any theorem requested via --theorems is not covered by --expected-signatures.",
    )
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
    signature_checked = False
    signature_verified: bool | None = None
    signature_mismatches: list[dict[str, str]] = []
    sig_kind = ""
    sig_data: dict[str, Any] = {}
    check_theorems: list[str] = list(args.theorems)

    signature_contract_path: str | None = None
    signature_contract_sha256: str | None = None
    target_file_hashes: dict[str, str] = {}
    for fp in lean_files:
        try:
            target_file_hashes[str(fp.resolve())] = sha256_file(fp)
        except OSError:
            pass

    if args.expected_signatures:
        sig_p = pathlib.Path(args.expected_signatures).resolve()
        signature_contract_path = str(sig_p)
        if sig_p.is_file():
            try:
                signature_contract_sha256 = sha256_file(sig_p)
            except OSError:
                pass
        if args.static_only:
            errors.append("SIGNATURE_CHECK_REQUIRES_COMPILER: --expected-signatures cannot be used with --static-only.")
        else:
            try:
                sig_kind, sig_data = load_signature_contract(sig_p)
                if sig_kind == "json":
                    seen_t = set(check_theorems)
                    for tn in sig_data["theorems"].keys():
                        if tn not in seen_t:
                            check_theorems.append(tn)
                            seen_t.add(tn)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                signature_checked = True
                signature_verified = False
                errors.append(str(exc))

    if not args.static_only and not any(e.startswith(("SIGNATURE_FILE_", "SIGNATURE_CONTRACT_", "SIGNATURE_INVALID_", "SIGNATURE_SCHEMA_", "SIGNATURE_EMPTY_", "SIGNATURE_UNSUPPORTED_")) for e in errors):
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

                import_mod = args.import_module.strip() or _infer_import_module(target, lean_files)
                prefix_body = f"import {import_mod}" if import_mod else ""
                if build_ok and check_theorems:
                    ax_lines = ([prefix_body] if prefix_body else []) + [f"#print axioms {thm}" for thm in check_theorems]
                    ax_res = _run_lean_snippet([*lake_runner, "env", "lean"], target, "\n".join(ax_lines) + "\n")
                    combined = (ax_res.stdout or "") + "\n" + (ax_res.stderr or "")
                    if ax_res.returncode != 0:
                        errors.append(f"AXIOM_CHECK_FAILED: {combined.strip()[:600]}")
                    theorem_axioms = parse_print_axioms_output(combined)
                if build_ok and sig_kind:
                    signature_checked = True
                    sig_ok, signature_mismatches, sig_errs = verify_signatures(
                        [*lake_runner, "env", "lean"], target, prefix_body, sig_kind, sig_data, requested_theorems=check_theorems
                    )
                    signature_verified = sig_ok
                    errors.extend(sig_errs)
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
                    orig = target.read_text(encoding="utf-8", errors="replace")
                    if build_ok and check_theorems:
                        check_body = orig + "\n" + "\n".join(f"#print axioms {t}" for t in check_theorems) + "\n"
                        ax_res = _run_lean_snippet(lean_runner, base_dir, check_body)
                        combined = (ax_res.stdout or "") + "\n" + (ax_res.stderr or "")
                        if ax_res.returncode != 0:
                            errors.append(f"AXIOM_CHECK_FAILED: {combined.strip()[:600]}")
                        theorem_axioms = parse_print_axioms_output(combined)
                    if build_ok and sig_kind:
                        signature_checked = True
                        sig_ok, signature_mismatches, sig_errs = verify_signatures(
                            lean_runner, base_dir, orig, sig_kind, sig_data, requested_theorems=check_theorems
                        )
                        signature_verified = sig_ok
                        errors.extend(sig_errs)
                else:
                    build_ok = True
                    for fp in lean_files:
                        check_res = _run_cmd([*lean_runner, str(fp)], base_dir)
                        if check_res.returncode != 0:
                            build_ok = False
                            errors.append(
                                f"LEAN_CHECK_FAILED ({fp.name}): {(check_res.stderr or check_res.stdout).strip()[:400]}"
                            )
                    joined = "\n\n".join(fp.read_text(encoding="utf-8", errors="replace") for fp in lean_files)
                    if build_ok and check_theorems:
                        check_body = joined + "\n" + "\n".join(f"#print axioms {t}" for t in check_theorems) + "\n"
                        ax_res = _run_lean_snippet(lean_runner, base_dir, check_body)
                        combined = (ax_res.stdout or "") + "\n" + (ax_res.stderr or "")
                        if ax_res.returncode != 0:
                            errors.append(f"AXIOM_CHECK_FAILED: {combined.strip()[:600]}")
                        theorem_axioms = parse_print_axioms_output(combined)
                    if build_ok and sig_kind:
                        signature_checked = True
                        sig_ok, signature_mismatches, sig_errs = verify_signatures(
                            lean_runner, base_dir, joined, sig_kind, sig_data, requested_theorems=check_theorems
                        )
                        signature_verified = sig_ok
                        errors.extend(sig_errs)

        for thm in check_theorems:
            if thm not in theorem_axioms:
                unchecked_theorems.append(thm)
                errors.append(f"THEOREM_NOT_CHECKED: '{thm}' missing from `#print axioms` output.")
                continue
            bad = sorted(ax for ax in theorem_axioms[thm] if ax not in allowed_set)
            if bad:
                forbidden_axioms.append({"theorem": thm, "disallowed": bad, "all_axioms": theorem_axioms[thm]})
                errors.append(f"FORBIDDEN_AXIOM: '{thm}' uses disallowed axiom(s): {bad}")

    signature_covered_theorems: list[str] = []
    uncovered_signatures: list[str] = list(args.theorems)
    lean_warnings: list[str] = []
    if sig_kind == "json":
        contract_names = set(sig_data.get("theorems", {}).keys())
        if args.theorems:
            signature_covered_theorems = [t for t in args.theorems if t in contract_names]
            uncovered_signatures = [t for t in args.theorems if t not in contract_names]
        else:
            signature_covered_theorems = list(sig_data.get("theorems", {}).keys())
            uncovered_signatures = []
    elif sig_kind == "lean":
        tokens = sig_data.get("ident_tokens", set())
        if args.theorems:
            signature_covered_theorems = [
                t for t in args.theorems if t in tokens or t.rsplit(".", 1)[-1] in tokens
            ]
            uncovered_signatures = [t for t in args.theorems if t not in signature_covered_theorems]
        else:
            signature_covered_theorems = []
            uncovered_signatures = []

    if args.expected_signatures and uncovered_signatures:
        lean_warnings.append(f"SIGNATURES_PARTIALLY_COVERED: {uncovered_signatures}")
        if args.require_full_signature_coverage:
            errors.append(
                f"SIGNATURE_COVERAGE_INCOMPLETE: uncovered theorem(s): {uncovered_signatures}"
            )

    axioms_checked_theorems = [t for t in check_theorems if t in theorem_axioms]

    ok = (
        (len(violations) == 0)
        and (len(errors) == 0)
        and (build_ok is not False)
        and (signature_verified is not False)
    )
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
        "signature_checked": signature_checked,
        "signature_verified": signature_verified,
        "signature_mismatches": signature_mismatches,
        "signature_contract": signature_contract_path,
        "signature_contract_sha256": signature_contract_sha256,
        "axioms_checked_theorems": axioms_checked_theorems,
        "signature_covered_theorems": signature_covered_theorems,
        "uncovered_signatures": uncovered_signatures,
        "target_file_hashes": target_file_hashes,
        "allowed_axioms": sorted(allowed_set),
        "static_violations": violations,
        "theorem_axioms": theorem_axioms,
        "forbidden_axioms": forbidden_axioms,
        "unchecked_theorems": unchecked_theorems,
        "warnings": lean_warnings,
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
