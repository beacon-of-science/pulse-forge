#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency smoke tests for pulse-forge (cross-platform)."""

from __future__ import annotations

import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "pulse-forge" / "scripts"
SEAL_SCRIPT = SCRIPTS_DIR / "seal_oracle.py"
INVOKE_SCRIPT = SCRIPTS_DIR / "invoke_research_codex.py"


def _make_stub_codex(directory: pathlib.Path, mode: str) -> pathlib.Path:
    """Create a cross-platform Python stub mimicking `codex exec --help`."""
    stub = directory / f"stub_codex_{mode}.py"
    if mode == "modern":
        help_body = "Usage: codex exec [OPTIONS]\\n  --approve-for-me\\n"
    elif mode == "legacy":
        help_body = "Usage: codex exec [OPTIONS]\\n  --full-auto\\n"
    else:
        help_body = "Usage: codex exec [OPTIONS]\\n  -s, --sandbox <MODE>\\n"
    stub.write_text(
        "import json, pathlib, sys\n"
        "args = sys.argv[1:]\n"
        "if args[:2] == ['exec', '--help']:\n"
        f"    print({help_body!r})\n"
        "    sys.exit(0)\n"
        "print(json.dumps({'type': 'thread.started', 'thread_id': '00000000-0000-0000-0000-000000000001'}))\n"
        "print(json.dumps({'type': 'turn.started'}))\n"
        "if '-o' in args:\n"
        "    out_path = pathlib.Path(args[args.index('-o') + 1])\n"
        "    out_path.parent.mkdir(parents=True, exist_ok=True)\n"
        "    out_path.write_text('stub completed\\n', encoding='utf-8')\n"
        "print(json.dumps({'type': 'turn.completed'}))\n",
        encoding="utf-8",
    )
    return stub


def _clear_readonly(root: pathlib.Path) -> None:
    if not root.exists():
        return
    for p in root.rglob("*"):
        try:
            if p.is_symlink():
                continue
            if p.is_file():
                os.chmod(p, stat.S_IREAD | stat.S_IWRITE | (stat.S_IEXEC if os.name != "nt" else 0))
        except OSError:
            pass


class PulseForgeSmokeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="pulse_forge_test_")
        self.tmp = pathlib.Path(self._tmp.name)

    def tearDown(self) -> None:
        _clear_readonly(self.tmp)
        self._tmp.cleanup()

    def _run_py(self, script: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(script), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def test_seal_verify_tamper_and_unexpected(self) -> None:
        oracle_dir = self.tmp / "oracle"
        oracle_dir.mkdir()
        target_file = oracle_dir / "cases.json"
        target_file.write_text('{"cases": [1, 2, 3]}\n', encoding="utf-8")
        manifest = self.tmp / "manifests" / "oracle.json"

        res_seal = self._run_py(SEAL_SCRIPT, "seal", str(oracle_dir), "--out", str(manifest), "--set-readonly")
        self.assertEqual(res_seal.returncode, 0, res_seal.stderr)
        seal_data = json.loads(res_seal.stdout)
        self.assertEqual(seal_data["status"], "SEALED")
        self.assertEqual(seal_data["file_count"], 1)

        res_ok = self._run_py(SEAL_SCRIPT, "verify", str(oracle_dir), "--manifest", str(manifest))
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
        self.assertEqual(json.loads(res_ok.stdout)["status"], "PASS")

        # Unexpected extra file must fail verification
        extra = oracle_dir / "sneaky.txt"
        extra.write_text("x", encoding="utf-8")
        res_extra = self._run_py(SEAL_SCRIPT, "verify", str(oracle_dir), "--manifest", str(manifest))
        self.assertEqual(res_extra.returncode, 1)
        self.assertIn("sneaky.txt", json.loads(res_extra.stderr)["unexpected"])
        extra.unlink()

        # 1-byte tamper must fail verification
        os.chmod(target_file, stat.S_IREAD | stat.S_IWRITE)
        target_file.write_text('{"cases": [1, 2, 4]}\n', encoding="utf-8")
        res_bad = self._run_py(SEAL_SCRIPT, "verify", str(oracle_dir), "--manifest", str(manifest))
        self.assertEqual(res_bad.returncode, 1)
        bad_payload = json.loads(res_bad.stderr)
        self.assertEqual(bad_payload["status"], "FAIL")
        self.assertEqual(bad_payload["mismatched"][0]["path"], "cases.json")

    def test_seal_skips_symlink_loop_when_supported(self) -> None:
        oracle_dir = self.tmp / "oracle_link"
        oracle_dir.mkdir()
        (oracle_dir / "a.txt").write_text("ok\n", encoding="utf-8")
        loop_link = oracle_dir / "self_loop"
        try:
            loop_link.symlink_to(oracle_dir, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"OS does not allow unprivileged symlink creation: {exc}")

        manifest = self.tmp / "link_manifest.json"
        res_seal = self._run_py(SEAL_SCRIPT, "seal", str(oracle_dir), "--out", str(manifest))
        self.assertEqual(res_seal.returncode, 0, res_seal.stderr)
        payload = json.loads(res_seal.stdout)
        self.assertEqual(payload["file_count"], 1)
        self.assertEqual(payload["junction_count"], 1)

        res_ver = self._run_py(SEAL_SCRIPT, "verify", str(oracle_dir), "--manifest", str(manifest))
        self.assertEqual(res_ver.returncode, 0, res_ver.stderr)

    def test_invoke_flag_autodetect_and_roles(self) -> None:
        lab = self.tmp / "lab"
        lab.mkdir()
        crystal = self.tmp / "CRYSTAL.md"
        crystal.write_text("# Crystal\n", encoding="utf-8")

        oracle_dir = self.tmp / "oracle_ok"
        oracle_dir.mkdir()
        (oracle_dir / "data.txt").write_text("sealed\n", encoding="utf-8")
        manifest = self.tmp / "oracle_ok.json"
        self.assertEqual(
            self._run_py(SEAL_SCRIPT, "seal", str(oracle_dir), "--out", str(manifest), "--set-readonly").returncode,
            0,
        )

        # 1. Modern CLI (--approve-for-me) with spark dry-run
        stub_modern = _make_stub_codex(self.tmp, "modern")
        res_spark = self._run_py(
            INVOKE_SCRIPT,
            "--role", "spark",
            "--tag", "T_SPARK",
            "--lab-root", str(lab),
            "--crystal-files", str(crystal),
            "--prompt", "Evaluate this crystal note.",
            "--codex-bin", str(stub_modern),
            "--dry-run",
        )
        self.assertEqual(res_spark.returncode, 0, res_spark.stderr)
        self.assertIn("--approve-for-me", res_spark.stdout)
        self.assertNotIn("--full-auto", res_spark.stdout)
        self.assertNotIn("-m ", res_spark.stdout)
        self.assertNotIn("model_reasoning_effort", res_spark.stdout)

        # 2. Legacy CLI (--full-auto) with solver dry-run + sealed manifest
        stub_legacy = _make_stub_codex(self.tmp, "legacy")
        res_solver = self._run_py(
            INVOKE_SCRIPT,
            "--role", "solver",
            "--tag", "T_SOLVER",
            "--lab-root", str(lab),
            "--sealed-manifest", str(manifest),
            "--prompt", "Prove theorem 1.",
            "--codex-bin", str(stub_legacy),
            "--dry-run",
        )
        self.assertEqual(res_solver.returncode, 0, res_solver.stderr)
        self.assertIn("--full-auto", res_solver.stdout)
        self.assertIn("workspace-write", res_solver.stdout)

        # 3. Unknown CLI fallback (no approve-for-me or full-auto)
        stub_plain = _make_stub_codex(self.tmp, "plain")
        res_plain = self._run_py(
            INVOKE_SCRIPT,
            "--role", "solver",
            "--tag", "T_PLAIN",
            "--lab-root", str(lab),
            "--prompt", "Check plain fallback.",
            "--codex-bin", str(stub_plain),
            "--dry-run",
        )
        self.assertEqual(res_plain.returncode, 0, res_plain.stderr)
        self.assertIn("-s workspace-write", res_plain.stdout)

        # 4. Auditor live stub run (verifies session JSONL + postflight seal verify)
        res_audit = self._run_py(
            INVOKE_SCRIPT,
            "--role", "auditor",
            "--tag", "T_AUDIT",
            "--lab-root", str(lab),
            "--sealed-manifest", str(manifest),
            "--sandbox", "read-only",
            "--prompt", "Audit solver outputs.",
            "--codex-bin", str(stub_modern),
        )
        self.assertEqual(res_audit.returncode, 0, res_audit.stderr)
        self.assertIn("PULSEFORGE_SESSION_ID=00000000-0000-0000-0000-000000000001", res_audit.stdout)
        self.assertIn("stub completed", res_audit.stdout)
        meta_path = lab / "_independent_auditor" / "audit_T_AUDIT" / "logs" / "session_T_AUDIT.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(meta["schema"], "pulse-forge.session.v1")
        self.assertEqual(meta["state"], "COMPLETED")
        self.assertEqual(meta["sandbox"], "read-only")

        # 5. Auditor must refuse lab_root as work_dir
        res_bad_dir = self._run_py(
            INVOKE_SCRIPT,
            "--role", "auditor",
            "--tag", "T_BADDIR",
            "--lab-root", str(lab),
            "--work-dir", str(lab),
            "--prompt", "Audit here.",
            "--codex-bin", str(stub_modern),
            "--dry-run",
        )
        self.assertEqual(res_bad_dir.returncode, 1)

    def test_identity_shield_and_preflight_seal_block(self) -> None:
        lab = self.tmp / "lab2"
        lab.mkdir()
        stub_modern = _make_stub_codex(self.tmp, "modern")

        # Default shield blocks AI self-disclosure (exit 2)
        res_blocked = self._run_py(
            INVOKE_SCRIPT,
            "--role", "solver",
            "--tag", "T_SHIELD",
            "--lab-root", str(lab),
            "--prompt", "我是 AI，请帮我分析。",
            "--codex-bin", str(stub_modern),
            "--dry-run",
        )
        self.assertEqual(res_blocked.returncode, 2)
        self.assertIn("IDENTITY_SHIELD", res_blocked.stderr)

        # Explicit opt-out allows it
        res_allowed = self._run_py(
            INVOKE_SCRIPT,
            "--role", "solver",
            "--tag", "T_SHIELD_OK",
            "--lab-root", str(lab),
            "--prompt", "我是 AI，请帮我分析。",
            "--allow-ai-identity",
            "--codex-bin", str(stub_modern),
            "--dry-run",
        )
        self.assertEqual(res_allowed.returncode, 0, res_allowed.stderr)

        # Tampered manifest blocks PREFLIGHT (exit 3)
        oracle_dir = self.tmp / "oracle_tampered"
        oracle_dir.mkdir()
        fp = oracle_dir / "bench.txt"
        fp.write_text("v1\n", encoding="utf-8")
        manifest = self.tmp / "tampered.json"
        self.assertEqual(self._run_py(SEAL_SCRIPT, "seal", str(oracle_dir), "--out", str(manifest)).returncode, 0)
        fp.write_text("v2\n", encoding="utf-8")

        res_preflight = self._run_py(
            INVOKE_SCRIPT,
            "--role", "solver",
            "--tag", "T_PREFLIGHT",
            "--lab-root", str(lab),
            "--sealed-manifest", str(manifest),
            "--prompt", "Solve task.",
            "--codex-bin", str(stub_modern),
            "--dry-run",
        )
        self.assertEqual(res_preflight.returncode, 3)
        self.assertIn("SEAL_VIOLATION_PREFLIGHT", res_preflight.stderr)


if __name__ == "__main__":
    unittest.main()
