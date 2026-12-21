#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Monotonic oracle evolution sealer for PulseForge (`oracle_v1 -> oracle_v2`).

Zero third-party dependencies (Python 3.10+ stdlib only).
Never modifies the historical base oracle directory. Verifies the base manifest
before copying, appends confirmed counterexamples/negative controls into a fresh
output directory under `--add-subdir`, seals the new directory via
`seal_oracle.py`, attaches `lineage` metadata, and re-verifies the result.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
from typing import Any

REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)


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


def _copy_tree_regular(src_root: pathlib.Path, dst_root: pathlib.Path) -> list[str]:
    copied: list[str] = []
    if src_root.is_file() and not _is_link_or_junction(src_root):
        dst_root.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_root, dst_root / src_root.name)
        copied.append(src_root.name)
        return copied

    stack = [src_root]
    while stack:
        current = stack.pop()
        entries = sorted(os.scandir(current), key=lambda e: e.name)
        dirs_next: list[pathlib.Path] = []
        for entry in entries:
            ep = pathlib.Path(entry.path)
            if _is_link_or_junction(ep):
                continue
            rel = ep.relative_to(src_root)
            if entry.is_dir(follow_symlinks=False):
                dirs_next.append(ep)
            elif entry.is_file(follow_symlinks=False):
                dest = dst_root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ep, dest)
                copied.append(rel.as_posix())
        for d in reversed(dirs_next):
            stack.append(d)
    return sorted(copied)


def _run_seal_oracle(scripts_dir: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(scripts_dir / "seal_oracle.py"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evolve a sealed oracle directory monotonically with lineage metadata.")
    parser.add_argument("--base-manifest", required=True, help="Existing pulse-forge.oracle-seal.v1 manifest JSON.")
    parser.add_argument("--add", nargs="+", required=True, help="New counterexample files or directories to append.")
    parser.add_argument("--out-dir", required=True, help="New directory path for the evolved oracle.")
    parser.add_argument("--manifest-out", required=True, help="Output path for the evolved manifest JSON.")
    parser.add_argument("--add-subdir", default="added_cases", help="Subdirectory inside --out-dir for appended files.")
    parser.add_argument("--note", default="", help="Reason or verdict tag recorded in lineage.")
    parser.add_argument("--set-readonly", action="store_true", help="Mark evolved oracle files read-only.")
    args = parser.parse_args(argv)

    scripts_dir = pathlib.Path(__file__).resolve().parent
    base_manifest = pathlib.Path(args.base_manifest).resolve()
    if not base_manifest.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Base manifest not found: {base_manifest}"}), file=sys.stderr)
        return 1

    try:
        base_data = json.loads(base_manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL", "error": f"Invalid base manifest JSON: {exc}"}), file=sys.stderr)
        return 1

    if base_data.get("schema") != "pulse-forge.oracle-seal.v1":
        print(
            json.dumps(
                {
                    "status": "FAIL",
                    "error": f"Unsupported base manifest schema '{base_data.get('schema')}'; expected 'pulse-forge.oracle-seal.v1'.",
                }
            ),
            file=sys.stderr,
        )
        return 1

    # Step 1: Verify base oracle integrity BEFORE copying anything.
    ver_base = _run_seal_oracle(scripts_dir, "verify", "--manifest", str(base_manifest))
    if ver_base.returncode != 0:
        print(
            json.dumps(
                {
                    "status": "FAIL",
                    "error": "BASE_ORACLE_TAMPERED",
                    "detail": ver_base.stderr.strip(),
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 3

    base_root = pathlib.Path(base_data["target_root"]).resolve()
    out_dir = pathlib.Path(args.out_dir).resolve()
    manifest_out = pathlib.Path(args.manifest_out).resolve()

    if out_dir == base_root:
        print(json.dumps({"status": "FAIL", "error": "--out-dir cannot equal base oracle target_root."}), file=sys.stderr)
        return 1
    if out_dir.exists() and any(out_dir.iterdir()):
        print(json.dumps({"status": "FAIL", "error": f"--out-dir already exists and is non-empty: {out_dir}"}), file=sys.stderr)
        return 1

    # Validate --add paths exist before creating output.
    add_paths: list[pathlib.Path] = []
    for raw in args.add:
        ap = pathlib.Path(raw).resolve()
        if not ap.exists():
            print(json.dumps({"status": "FAIL", "error": f"Added path does not exist: {ap}"}), file=sys.stderr)
            return 1
        add_paths.append(ap)

    add_subdir = args.add_subdir.strip().strip("/\\")
    if not add_subdir or ".." in pathlib.PurePosixPath(add_subdir.replace("\\", "/")).parts:
        print(json.dumps({"status": "FAIL", "error": f"Invalid --add-subdir: '{args.add_subdir}'"}), file=sys.stderr)
        return 1

    # Step 2: Copy base oracle regular files into out_dir.
    out_dir.mkdir(parents=True, exist_ok=True)
    _copy_tree_regular(base_root, out_dir)

    # Step 3: Copy newly added files/dirs into out_dir/<add_subdir>/ without collisions.
    add_root = out_dir / add_subdir
    add_root.mkdir(parents=True, exist_ok=True)
    added_rel_files: list[str] = []
    for ap in add_paths:
        if ap.is_file():
            dest = add_root / ap.name
            if dest.exists():
                print(json.dumps({"status": "FAIL", "error": f"Collision appending file: {dest}"}), file=sys.stderr)
                return 1
            shutil.copy2(ap, dest)
            added_rel_files.append(dest.relative_to(out_dir).as_posix())
        elif ap.is_dir():
            dest_dir = add_root / ap.name
            if dest_dir.exists():
                print(json.dumps({"status": "FAIL", "error": f"Collision appending directory: {dest_dir}"}), file=sys.stderr)
                return 1
            dest_dir.mkdir(parents=True, exist_ok=True)
            copied_sub = _copy_tree_regular(ap, dest_dir)
            for rel in copied_sub:
                added_rel_files.append((pathlib.PurePosixPath(add_subdir) / ap.name / rel).as_posix())

    # Step 4: Seal evolved directory with seal_oracle.py.
    seal_args = ["seal", str(out_dir), "--out", str(manifest_out)]
    if args.set_readonly:
        seal_args.append("--set-readonly")
    res_seal = _run_seal_oracle(scripts_dir, *seal_args)
    if res_seal.returncode != 0:
        print(json.dumps({"status": "FAIL", "error": "SEAL_FAILED", "detail": res_seal.stderr.strip()}), file=sys.stderr)
        return 1

    # Step 5: Attach lineage metadata and immediately re-verify.
    new_manifest: dict[str, Any] = json.loads(manifest_out.read_text(encoding="utf-8"))
    new_manifest["lineage"] = {
        "parent_manifest": str(base_manifest),
        "parent_target_root": str(base_root),
        "parent_file_count": int(base_data.get("file_count", 0)),
        "added_subdir": add_subdir,
        "added_files": sorted(added_rel_files),
        "note": args.note,
    }
    manifest_out.write_text(json.dumps(new_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    ver_new = _run_seal_oracle(scripts_dir, "verify", "--manifest", str(manifest_out))
    if ver_new.returncode != 0:
        print(json.dumps({"status": "FAIL", "error": "EVOLVED_VERIFY_FAILED", "detail": ver_new.stderr.strip()}), file=sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "status": "EVOLVED",
                "out_dir": str(out_dir),
                "manifest": str(manifest_out),
                "parent_file_count": int(base_data.get("file_count", 0)),
                "file_count": int(new_manifest["file_count"]),
                "added_count": len(added_rel_files),
                "added_files": sorted(added_rel_files),
                "readonly_applied": bool(args.set_readonly),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
