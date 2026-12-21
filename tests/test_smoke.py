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
SEAL_SPLIT_SCRIPT = SCRIPTS_DIR / "seal_split.py"
PULSE_STATUS_SCRIPT = SCRIPTS_DIR / "pulse_status.py"
INIT_LAB_SCRIPT = SCRIPTS_DIR / "init_lab.py"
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

    def test_seal_split_valid_and_leakage_blocks(self) -> None:
        # 1. Valid disjoint subject_id + strict forward timestamp + distinct IDs
        valid_csv = self.tmp / "splits_ok.csv"
        valid_csv.write_text(
            "sample_id,subject_id,timestamp,label,split\n"
            "r1,S1,100,0,train\n"
            "r2,S1,101,1,train\n"
            "r3,S2,102,0,train\n"
            "r4,S3,200,1,val\n"
            "r5,S4,300,0,test\n"
            "r6,S4,301,1,test\n",
            encoding="utf-8",
        )
        manifest = self.tmp / "split_ok.json"
        res_seal = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", str(valid_csv),
            "--out", str(manifest),
            "--id-col", "sample_id",
            "--group-col", "subject_id",
            "--time-col", "timestamp",
            "--label-col", "label",
            "--seed", "42",
            "--set-readonly",
        )
        self.assertEqual(res_seal.returncode, 0, res_seal.stderr)
        seal_data = json.loads(res_seal.stdout)
        self.assertEqual(seal_data["status"], "SEALED")
        self.assertEqual(seal_data["group_counts"], {"test": 1, "train": 2, "val": 1})

        res_ver = self._run_py(SEAL_SPLIT_SCRIPT, "verify", "--manifest", str(manifest))
        self.assertEqual(res_ver.returncode, 0, res_ver.stderr)
        self.assertEqual(json.loads(res_ver.stdout)["status"], "PASS")

        # 2. Tamper 1 byte -> verify fails
        os.chmod(valid_csv, stat.S_IREAD | stat.S_IWRITE)
        valid_csv.write_text(
            valid_csv.read_text(encoding="utf-8").replace("r6,S4,301,1,test", "r6,S4,301,0,test"),
            encoding="utf-8",
        )
        res_tamper = self._run_py(SEAL_SPLIT_SCRIPT, "verify", "--manifest", str(manifest))
        self.assertEqual(res_tamper.returncode, 1)
        self.assertIn("SHA256_MISMATCH", res_tamper.stderr)

        # 3. Group leakage (S1 in both train and test) -> blocked
        grp_leak = self.tmp / "grp_leak.csv"
        grp_leak.write_text(
            "sample_id,subject_id,split\n"
            "r1,S1,train\n"
            "r2,S1,test\n",
            encoding="utf-8",
        )
        res_grp = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", str(grp_leak),
            "--out", str(self.tmp / "m_grp.json"),
            "--id-col", "sample_id",
            "--group-col", "subject_id",
        )
        self.assertEqual(res_grp.returncode, 1)
        self.assertIn("GROUP_LEAKAGE", res_grp.stderr)

        # 4. Time leakage (test earlier than train) -> blocked
        time_leak = self.tmp / "time_leak.csv"
        time_leak.write_text(
            "sample_id,timestamp,split\n"
            "r1,200,train\n"
            "r2,150,test\n",
            encoding="utf-8",
        )
        res_time = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", str(time_leak),
            "--out", str(self.tmp / "m_time.json"),
            "--id-col", "sample_id",
            "--time-col", "timestamp",
        )
        self.assertEqual(res_time.returncode, 1)
        self.assertIn("TIME_LEAKAGE", res_time.stderr)

        # 5. Duplicate sample_id within same split -> blocked
        dup_id = self.tmp / "dup_id.csv"
        dup_id.write_text(
            "sample_id,split\n"
            "r1,train\n"
            "r1,train\n"
            "r2,test\n",
            encoding="utf-8",
        )
        res_dup = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", str(dup_id),
            "--out", str(self.tmp / "m_dup.json"),
            "--id-col", "sample_id",
        )
        self.assertEqual(res_dup.returncode, 1)
        self.assertIn("Duplicate sample ID", res_dup.stderr)

    def test_init_lab_and_pulse_status(self) -> None:
        lab = self.tmp / "emp_lab"
        res_init = self._run_py(INIT_LAB_SCRIPT, str(lab), "--track", "empirical", "--title", "Demo Empirical Lab")
        self.assertEqual(res_init.returncode, 0, res_init.stderr)
        self.assertTrue((lab / "CRYSTAL_stage0.md").is_file())
        self.assertTrue((lab / "sealed_oracle").is_dir())
        self.assertTrue((lab / "manifests").is_dir())
        self.assertTrue((lab / "stage1_solver").is_dir())

        # Create a valid split manifest inside lab/manifests
        splits = lab / "sealed_oracle" / "splits.csv"
        splits.write_text("sample_id,subject_id,split\na,S1,train\nb,S2,test\n", encoding="utf-8")
        split_manifest = lab / "manifests" / "split_manifest.json"
        self.assertEqual(
            self._run_py(SEAL_SPLIT_SCRIPT, "seal", str(splits), "--out", str(split_manifest), "--group-col", "subject_id", "--id-col", "sample_id").returncode,
            0,
        )

        # Run solver stub referencing split-seal.v1 manifest (tests auto-dispatch!)
        stub_modern = _make_stub_codex(self.tmp, "modern")
        res_run = self._run_py(
            INVOKE_SCRIPT,
            "--role", "solver",
            "--tag", "T_SPLIT_RUN",
            "--lab-root", str(lab),
            "--sealed-manifest", str(split_manifest),
            "--prompt", "Run experiment.",
            "--codex-bin", str(stub_modern),
        )
        self.assertEqual(res_run.returncode, 0, res_run.stderr)

        # pulse_status.py --json verifies both session and manifest
        res_status = self._run_py(PULSE_STATUS_SCRIPT, str(lab), "--json")
        self.assertEqual(res_status.returncode, 0, res_status.stderr)
        st = json.loads(res_status.stdout)
        self.assertEqual(st["session_count"], 1)
        self.assertEqual(st["manifest_count"], 1)
        self.assertEqual(st["seal_status"], "PASS")
        self.assertEqual(st["sessions"][0]["tag"], "T_SPLIT_RUN")

    def test_idle_timeout_circuit_breaker(self) -> None:
        lab = self.tmp / "timeout_lab"
        lab.mkdir()
        slow_stub = self.tmp / "stub_slow.py"
        slow_stub.write_text(
            "import sys, time\n"
            "if sys.argv[1:3] == ['exec', '--help']:\n"
            "    print('--approve-for-me')\n"
            "    sys.exit(0)\n"
            "time.sleep(10)\n",
            encoding="utf-8",
        )
        res = self._run_py(
            INVOKE_SCRIPT,
            "--role", "solver",
            "--tag", "T_SLOW",
            "--lab-root", str(lab),
            "--idle-timeout", "1",
            "--prompt", "Wait forever.",
            "--codex-bin", str(slow_stub),
        )
        self.assertEqual(res.returncode, 124)
        self.assertIn("IDLE_TIMEOUT", res.stderr)
        meta = json.loads((lab / "logs" / "session_T_SLOW.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["state"], "IDLE_TIMEOUT")
        self.assertEqual(meta["exit_code"], 124)


if __name__ == "__main__":
    unittest.main()
