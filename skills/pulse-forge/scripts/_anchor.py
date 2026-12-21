#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Anti-backdating root-hash and receipt-chain helpers for PulseForge seals.

Zero third-party dependencies (Python 3.10+ stdlib only).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import pathlib
import shutil
import stat
import subprocess
from typing import Any

ANCHOR_SCHEMA = "pulse-forge.anchor-receipt.v1"


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def set_file_readonly(path: pathlib.Path) -> None:
    if os.name == "nt":
        os.chmod(path, stat.S_IREAD)
    else:
        current_mode = os.lstat(path).st_mode
        os.chmod(path, stat.S_IMODE(current_mode) & ~0o222)


def _canonical_sha256(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_oracle_root_hash(
    files: dict[str, dict[str, Any]],
    junctions: dict[str, str],
) -> str:
    """Deterministic Merkle-like root hash independent of absolute path or timestamp."""
    payload = {
        "schema": "pulse-forge.oracle-seal.v1",
        "files": {
            k: {"bytes": int(v["bytes"]), "sha256": str(v["sha256"])}
            for k, v in sorted(files.items())
        },
        "junctions": {k: str(v) for k, v in sorted(junctions.items())},
    }
    return _canonical_sha256(payload)


def compute_split_root_hash(
    file_sha256: str,
    file_bytes: int,
    config: dict[str, Any],
) -> str:
    """Deterministic root hash binding split content and validation config."""
    payload = {
        "schema": "pulse-forge.split-seal.v1",
        "bytes": int(file_bytes),
        "sha256": str(file_sha256),
        "config": config,
    }
    return _canonical_sha256(payload)


def _run_git(cwd: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )


def collect_git_anchor(path: pathlib.Path) -> dict[str, Any]:
    """Capture Git repository HEAD commit and cleanliness status near `path`."""
    if shutil.which("git") is None:
        return {"available": False, "reason": "git executable not found in PATH"}

    cwd = path.resolve()
    if not cwd.exists():
        cwd = cwd.parent
    elif not cwd.is_dir():
        cwd = cwd.parent

    try:
        top = _run_git(cwd, "rev-parse", "--show-toplevel")
        if top.returncode != 0:
            return {"available": False, "reason": "not inside a git repository"}
        repo_root = pathlib.Path(top.stdout.strip()).resolve()

        head = _run_git(repo_root, "rev-parse", "HEAD")
        if head.returncode != 0:
            return {"available": False, "reason": "git repository has no commits yet"}
        head_commit = head.stdout.strip()

        branch_res = _run_git(repo_root, "rev-parse", "--abbrev-ref", "HEAD")
        branch = branch_res.stdout.strip() if branch_res.returncode == 0 else "HEAD"

        status_res = _run_git(repo_root, "status", "--porcelain")
        dirty_lines = [ln for ln in status_res.stdout.splitlines() if ln.strip()] if status_res.returncode == 0 else []
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "reason": f"git invocation failed: {exc}"}

    return {
        "available": True,
        "repo_root": str(repo_root),
        "head_commit": head_commit,
        "branch": branch,
        "is_dirty": bool(dirty_lines),
        "dirty_count": len(dirty_lines),
    }


def write_anchor_receipt(
    receipt_path: pathlib.Path,
    manifest_path: pathlib.Path,
    manifest_schema: str,
    root_hash: str,
    git_anchor: dict[str, Any] | None = None,
    prev_anchor: pathlib.Path | None = None,
    readonly: bool = True,
) -> dict[str, Any]:
    """Write a read-only anchor receipt binding the final manifest file and optional predecessor."""
    resolved_receipt = receipt_path.resolve()
    resolved_manifest = manifest_path.resolve()
    if not resolved_manifest.is_file():
        raise FileNotFoundError(f"Manifest not found when writing anchor receipt: {resolved_manifest}")

    prev_path_str: str | None = None
    prev_sha: str | None = None
    if prev_anchor is not None:
        resolved_prev = prev_anchor.resolve()
        if not resolved_prev.is_file():
            raise FileNotFoundError(f"Previous anchor receipt not found: {resolved_prev}")
        prev_path_str = str(resolved_prev)
        prev_sha = sha256_file(resolved_prev)

    receipt: dict[str, Any] = {
        "schema": ANCHOR_SCHEMA,
        "anchored_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "manifest_schema": manifest_schema,
        "manifest_path": str(resolved_manifest),
        "manifest_sha256": sha256_file(resolved_manifest),
        "root_hash": root_hash,
        "git_anchor": git_anchor,
        "prev_receipt_path": prev_path_str,
        "prev_receipt_sha256": prev_sha,
    }
    resolved_receipt.parent.mkdir(parents=True, exist_ok=True)
    if resolved_receipt.exists():
        # Allow explicit overwrite only when writable; if caller points at a read-only file, fail loudly.
        resolved_receipt.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        resolved_receipt.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if readonly:
        set_file_readonly(resolved_receipt)
    return receipt


def verify_anchor_receipt(
    receipt_path: pathlib.Path,
    manifest_path: pathlib.Path,
    expected_root_hash: str,
) -> tuple[list[str], dict[str, Any]]:
    """Verify an anchor receipt against the live manifest file, root hash, chain, and Git commit."""
    errors: list[str] = []
    resolved_receipt = receipt_path.resolve()
    resolved_manifest = manifest_path.resolve()

    if not resolved_receipt.is_file():
        return [f"ANCHOR_RECEIPT_MISSING: {resolved_receipt}"], {}

    try:
        receipt = json.loads(resolved_receipt.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"ANCHOR_RECEIPT_INVALID_JSON: {exc}"], {}

    if not isinstance(receipt, dict) or receipt.get("schema") != ANCHOR_SCHEMA:
        return [f"ANCHOR_SCHEMA_MISMATCH: expected '{ANCHOR_SCHEMA}', got '{receipt.get('schema') if isinstance(receipt, dict) else type(receipt).__name__}'"], {}

    if receipt.get("root_hash") != expected_root_hash:
        errors.append(
            f"ANCHOR_ROOT_HASH_MISMATCH: receipt={receipt.get('root_hash')} expected={expected_root_hash}"
        )

    if not resolved_manifest.is_file():
        errors.append(f"ANCHOR_MANIFEST_MISSING: {resolved_manifest}")
    else:
        actual_manifest_sha = sha256_file(resolved_manifest)
        if receipt.get("manifest_sha256") != actual_manifest_sha:
            errors.append(
                f"ANCHOR_MANIFEST_TAMPERED: receipt={receipt.get('manifest_sha256')} actual={actual_manifest_sha}"
            )

    prev_path_str = receipt.get("prev_receipt_path")
    prev_sha = receipt.get("prev_receipt_sha256")
    if prev_path_str or prev_sha:
        if not prev_path_str or not prev_sha:
            errors.append("PREV_RECEIPT_INCOMPLETE: receipt must record both prev_receipt_path and prev_receipt_sha256")
        else:
            prev_p = pathlib.Path(prev_path_str)
            if not prev_p.is_file():
                errors.append(f"PREV_RECEIPT_MISSING: {prev_p}")
            else:
                actual_prev_sha = sha256_file(prev_p)
                if actual_prev_sha != prev_sha:
                    errors.append(
                        f"PREV_RECEIPT_TAMPERED: expected={prev_sha} actual={actual_prev_sha}"
                    )

    git_anchor = receipt.get("git_anchor")
    if isinstance(git_anchor, dict) and git_anchor.get("available") is True:
        repo_root_str = git_anchor.get("repo_root")
        head_commit = git_anchor.get("head_commit")
        if repo_root_str and head_commit and shutil.which("git") is not None:
            repo_root = pathlib.Path(repo_root_str)
            if repo_root.is_dir():
                try:
                    check = _run_git(repo_root, "cat-file", "-e", f"{head_commit}^{{commit}}")
                    if check.returncode != 0:
                        errors.append(f"ANCHOR_GIT_COMMIT_NOT_FOUND: {head_commit} in {repo_root}")
                except (OSError, subprocess.SubprocessError) as exc:
                    errors.append(f"ANCHOR_GIT_CHECK_FAILED: {exc}")

    return errors, receipt
