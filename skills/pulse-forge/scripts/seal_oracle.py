#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Physical Oracle Sealer & Integrity Verifier for `pulse-forge`.

Features:
  - Safe traversal on Windows & POSIX: detects symlinks and Windows Reparse Points
    (Directory Junctions such as self-referential `mirror` links), records their link
    targets without recursing into them, preventing infinite loops.
  - `seal`: generates a deterministic UTF-8 SHA-256 manifest JSON for a directory or
    single file, and optionally sets OS read-only permissions (`--set-readonly`).
  - `verify`: checks a directory or file against a manifest JSON; fails with exit code 1
    if any file was modified, deleted, or unexpectedly added, or if any junction changed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import stat
import sys
from typing import Any

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

_SCRIPTS_DIR = str(pathlib.Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import _anchor  # noqa: E402

SCHEMA_VERSION = "pulse-forge.oracle-seal.v1"
REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)


def is_link_or_junction(path: pathlib.Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    win_attrs = getattr(st, "st_file_attributes", 0)
    if win_attrs & REPARSE_ATTR:
        return True
    if hasattr(path, "is_junction") and path.is_junction():
        return True
    return False


def read_link_target(path: pathlib.Path) -> str:
    try:
        return os.readlink(path)
    except OSError:
        try:
            return str(path.resolve())
        except OSError:
            return "<unresolvable_reparse_point>"


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def scan_target(target: pathlib.Path) -> dict[str, Any]:
    if not target.exists() and not is_link_or_junction(target):
        raise FileNotFoundError(f"Target does not exist: {target}")

    files: dict[str, dict[str, Any]] = {}
    junctions: dict[str, str] = {}

    if is_link_or_junction(target):
        junctions["."] = read_link_target(target)
    elif target.is_file():
        files[target.name] = {
            "bytes": target.stat().st_size,
            "sha256": sha256_file(target),
        }
    else:
        stack = [target]
        while stack:
            current = stack.pop()
            entries = sorted(os.scandir(current), key=lambda e: e.name)
            dirs_to_visit: list[pathlib.Path] = []
            for entry in entries:
                ep = pathlib.Path(entry.path)
                rel = ep.relative_to(target).as_posix()
                if is_link_or_junction(ep):
                    junctions[rel] = read_link_target(ep)
                    continue
                if entry.is_dir(follow_symlinks=False):
                    dirs_to_visit.append(ep)
                elif entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False)
                    files[rel] = {
                        "bytes": st.st_size,
                        "sha256": sha256_file(ep),
                    }
            for d in reversed(dirs_to_visit):
                stack.append(d)

    ordered_files = dict(sorted(files.items()))
    ordered_junctions = dict(sorted(junctions.items()))
    total_bytes = sum(v["bytes"] for v in ordered_files.values())
    return {
        "kind": "file" if target.is_file() and not is_link_or_junction(target) else "directory",
        "file_count": len(ordered_files),
        "total_bytes": total_bytes,
        "junction_count": len(ordered_junctions),
        "files": ordered_files,
        "junctions": ordered_junctions,
    }


def _set_file_readonly(path: pathlib.Path) -> None:
    if os.name == "nt":
        os.chmod(path, stat.S_IREAD)
    else:
        current_mode = os.lstat(path).st_mode
        os.chmod(path, stat.S_IMODE(current_mode) & ~0o222)


def apply_readonly(target: pathlib.Path, files_map: dict[str, Any]) -> int:
    count = 0
    if target.is_file() and not is_link_or_junction(target):
        _set_file_readonly(target)
        return 1
    for rel in files_map:
        fp = target / pathlib.Path(rel)
        if fp.exists() and not is_link_or_junction(fp):
            _set_file_readonly(fp)
            count += 1
    return count


def cmd_seal(args: argparse.Namespace) -> int:
    target = pathlib.Path(args.target).resolve()
    out_path = pathlib.Path(args.out).resolve()
    snapshot = scan_target(target)
    root_hash = _anchor.compute_oracle_root_hash(snapshot["files"], snapshot["junctions"])

    want_git = bool(args.anchor_git or args.require_clean_git)
    git_anchor: dict[str, Any] | None = None
    if want_git:
        git_anchor = _anchor.collect_git_anchor(target)
        if not git_anchor.get("available"):
            print(
                json.dumps(
                    {
                        "status": "FAIL",
                        "error": "GIT_ANCHOR_UNAVAILABLE",
                        "detail": git_anchor.get("reason", "git unavailable"),
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 1
        if args.require_clean_git and git_anchor.get("is_dirty"):
            print(
                json.dumps(
                    {
                        "status": "FAIL",
                        "error": "GIT_WORKTREE_DIRTY",
                        "dirty_count": git_anchor.get("dirty_count", 0),
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 1
    elif args.anchor_file:
        git_anchor = _anchor.collect_git_anchor(target)

    readonly_count = 0
    if args.set_readonly:
        readonly_count = apply_readonly(target, snapshot["files"])

    manifest: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "sealed_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "target_root": str(target),
        "root_hash": root_hash,
        "readonly_applied": bool(args.set_readonly),
        "readonly_files_count": readonly_count,
        **snapshot,
    }
    if git_anchor is not None:
        manifest["git_anchor"] = git_anchor

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    anchor_file_out: str | None = None
    if args.anchor_file:
        prev_p = pathlib.Path(args.prev_anchor) if args.prev_anchor else None
        try:
            _anchor.write_anchor_receipt(
                receipt_path=pathlib.Path(args.anchor_file),
                manifest_path=out_path,
                manifest_schema=SCHEMA_VERSION,
                root_hash=root_hash,
                git_anchor=git_anchor,
                prev_anchor=prev_p,
                readonly=True,
            )
        except (OSError, FileNotFoundError) as exc:
            print(json.dumps({"status": "FAIL", "error": f"ANCHOR_WRITE_FAILED: {exc}"}, ensure_ascii=False), file=sys.stderr)
            return 1
        anchor_file_out = str(pathlib.Path(args.anchor_file).resolve())

    summary: dict[str, Any] = {
        "status": "SEALED",
        "target_root": str(target),
        "manifest": str(out_path),
        "root_hash": root_hash,
        "file_count": manifest["file_count"],
        "total_bytes": manifest["total_bytes"],
        "junction_count": manifest["junction_count"],
        "readonly_files_count": readonly_count,
    }
    if git_anchor is not None:
        summary["git_anchor"] = git_anchor
    if anchor_file_out is not None:
        summary["anchor_file"] = anchor_file_out
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    manifest_path = pathlib.Path(args.manifest).resolve()
    if not manifest_path.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Manifest not found: {manifest_path}"}), file=sys.stderr)
        return 1

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL", "error": f"INVALID_MANIFEST_JSON: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 1
    if not isinstance(manifest, dict):
        print(json.dumps({"status": "FAIL", "error": "INVALID_MANIFEST: root must be a JSON object."}, ensure_ascii=False), file=sys.stderr)
        return 1
    target_str = args.target if args.target else manifest.get("target_root", "")
    if not target_str:
        print(json.dumps({"status": "FAIL", "error": "No target specified and manifest lacks target_root"}), file=sys.stderr)
        return 1

    target = pathlib.Path(target_str).resolve()
    try:
        live = scan_target(target)
    except (OSError, FileNotFoundError) as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    exp_files: dict[str, dict[str, Any]] = manifest.get("files", {})
    got_files: dict[str, dict[str, Any]] = live["files"]

    missing = sorted(set(exp_files) - set(got_files))
    unexpected = sorted(set(got_files) - set(exp_files))
    mismatched: list[dict[str, Any]] = []
    for rel in sorted(set(exp_files) & set(got_files)):
        if exp_files[rel]["bytes"] != got_files[rel]["bytes"] or exp_files[rel]["sha256"] != got_files[rel]["sha256"]:
            mismatched.append({
                "path": rel,
                "expected": exp_files[rel],
                "actual": got_files[rel],
            })

    exp_junc: dict[str, str] = manifest.get("junctions", {})
    got_junc: dict[str, str] = live["junctions"]
    junction_diffs: list[str] = []
    for k in sorted(set(exp_junc) | set(got_junc)):
        if exp_junc.get(k) != got_junc.get(k):
            junction_diffs.append(k)

    computed_root_hash = _anchor.compute_oracle_root_hash(live["files"], live["junctions"])
    manifest_root_hash = manifest.get("root_hash")
    missing_root_hash = manifest_root_hash is None or not (
        isinstance(manifest_root_hash, str) and _HEX64_RE.match(manifest_root_hash)
    )
    root_hash_mismatch = bool(not missing_root_hash and manifest_root_hash != computed_root_hash)
    root_hash_error = ""
    warnings_out: list[str] = []
    if missing_root_hash:
        if getattr(args, "allow_legacy_no_root_hash", False):
            warnings_out.append("LEGACY_MANIFEST_MISSING_ROOT_HASH: allowed via --allow-legacy-no-root-hash.")
        else:
            root_hash_error = "MISSING_ROOT_HASH: manifest must contain a 64-hex lowercase 'root_hash'."
    elif root_hash_mismatch:
        root_hash_error = f"ROOT_HASH_MISMATCH: expected={manifest_root_hash} actual={computed_root_hash}"

    anchor_errors: list[str] = []
    anchor_verified: bool | None = None
    if args.anchor_file:
        anchor_errors, _ = _anchor.verify_anchor_receipt(
            receipt_path=pathlib.Path(args.anchor_file),
            manifest_path=manifest_path,
            expected_root_hash=computed_root_hash,
        )
        anchor_verified = len(anchor_errors) == 0

    ok = not (missing or unexpected or mismatched or junction_diffs or root_hash_error or anchor_errors)
    report: dict[str, Any] = {
        "status": "PASS" if ok else "FAIL",
        "target_root": str(target),
        "manifest": str(manifest_path),
        "root_hash": computed_root_hash,
        "file_count": live["file_count"],
        "total_bytes": live["total_bytes"],
        "junction_count": live["junction_count"],
        "missing": missing,
        "unexpected": unexpected,
        "mismatched": mismatched,
        "junction_diffs": junction_diffs,
        "anchor_verified": anchor_verified,
        "anchor_errors": anchor_errors,
    }
    if warnings_out:
        report["warnings"] = warnings_out
    if root_hash_error:
        report["error"] = root_hash_error
    stream = sys.stdout if ok else sys.stderr
    print(json.dumps(report, ensure_ascii=False), file=stream)
    return 0 if ok else 1


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        print(json.dumps({"status": "FAIL", "error": f"INVALID_ARGUMENTS: {message}"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _JsonArgumentParser(description="Physical read-only oracle sealer & verifier (junction-safe).")
    sub = p.add_subparsers(dest="command", required=True)

    p_seal = sub.add_parser("seal", help="Compute SHA-256 manifest and optionally lock files read-only.")
    p_seal.add_argument("target", help="Target directory or file to seal.")
    p_seal.add_argument("--out", required=True, help="Output manifest JSON path.")
    p_seal.add_argument("--set-readonly", action="store_true", help="Set OS read-only attribute on sealed files.")
    p_seal.add_argument("--anchor-git", action="store_true", help="Record current Git HEAD commit metadata in manifest.")
    p_seal.add_argument("--require-clean-git", action="store_true", help="Implies --anchor-git and fails if Git worktree is dirty.")
    p_seal.add_argument("--anchor-file", default="", help="Write a read-only anti-backdating anchor receipt JSON.")
    p_seal.add_argument("--prev-anchor", default="", help="Optional predecessor anchor receipt path to chain.")

    p_ver = sub.add_parser("verify", help="Verify target against a sealed SHA-256 manifest.")
    p_ver.add_argument("target", nargs="?", default="", help="Target path (optional; defaults to manifest target_root).")
    p_ver.add_argument("--manifest", required=True, help="Path to sealed manifest JSON.")
    p_ver.add_argument("--anchor-file", default="", help="Optional anti-backdating anchor receipt JSON to verify.")
    p_ver.add_argument(
        "--allow-legacy-no-root-hash",
        action="store_true",
        help="Allow verifying legacy manifests lacking root_hash (emits warning).",
    )
    return p


def main() -> int:
    try:
        parser = build_parser()
        args = parser.parse_args()
        if args.command == "seal":
            return cmd_seal(args)
        return cmd_verify(args)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
