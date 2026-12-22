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
EVAL_CONTROLS_SCRIPT = SCRIPTS_DIR / "eval_controls.py"
AUDIT_VERDICT_SCRIPT = SCRIPTS_DIR / "audit_verdict.py"
EVOLVE_ORACLE_SCRIPT = SCRIPTS_DIR / "evolve_oracle.py"
DIALECTIC_SPARK_SCRIPT = SCRIPTS_DIR / "dialectic_spark.py"
PULSE_STATUS_SCRIPT = SCRIPTS_DIR / "pulse_status.py"
INIT_LAB_SCRIPT = SCRIPTS_DIR / "init_lab.py"
INVOKE_SCRIPT = SCRIPTS_DIR / "invoke_research_codex.py"
INVOKE_MULTI_SCRIPT = SCRIPTS_DIR / "invoke_research.py"
VERIFY_LEAN_SCRIPT = SCRIPTS_DIR / "verify_lean.py"
INVOKE_PS1 = SCRIPTS_DIR / "invoke_research_codex.ps1"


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


def _is_reparse(path: pathlib.Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    if getattr(st, "st_file_attributes", 0) & reparse_attr:
        return True
    if hasattr(path, "is_junction") and path.is_junction():
        return True
    return False


def _clear_readonly(root: pathlib.Path) -> None:
    if not root.exists():
        return
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            entries = list(os.scandir(cur))
        except OSError:
            continue
        for entry in entries:
            ep = pathlib.Path(entry.path)
            if _is_reparse(ep):
                try:
                    if os.name == "nt" and ep.is_dir():
                        os.rmdir(ep)
                    else:
                        ep.unlink()
                except OSError:
                    pass
                continue
            if entry.is_dir(follow_symlinks=False):
                stack.append(ep)
            elif entry.is_file(follow_symlinks=False):
                try:
                    os.chmod(ep, stat.S_IREAD | stat.S_IWRITE | (stat.S_IEXEC if os.name != "nt" else 0))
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

    def test_seal_skips_symlink_or_junction_loop(self) -> None:
        oracle_dir = self.tmp / "oracle_link"
        oracle_dir.mkdir()
        (oracle_dir / "a.txt").write_text("ok\n", encoding="utf-8")
        loop_link = oracle_dir / "self_loop"
        if os.name == "nt":
            mk = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(loop_link), str(oracle_dir)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(mk.returncode, 0, mk.stderr or mk.stdout)
        else:
            loop_link.symlink_to(oracle_dir, target_is_directory=True)

        manifest = self.tmp / "link_manifest.json"
        try:
            res_seal = self._run_py(SEAL_SCRIPT, "seal", str(oracle_dir), "--out", str(manifest))
            self.assertEqual(res_seal.returncode, 0, res_seal.stderr)
            payload = json.loads(res_seal.stdout)
            self.assertEqual(payload["file_count"], 1)
            self.assertEqual(payload["junction_count"], 1)

            res_ver = self._run_py(SEAL_SCRIPT, "verify", str(oracle_dir), "--manifest", str(manifest))
            self.assertEqual(res_ver.returncode, 0, res_ver.stderr)
        finally:
            if _is_reparse(loop_link):
                if os.name == "nt":
                    os.rmdir(loop_link)
                else:
                    loop_link.unlink()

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

    def test_seal_split_multifold_modes(self) -> None:
        # 1. Valid fold_assignment (GroupKFold/LOSO)
        fa_ok = self.tmp / "fa_ok.csv"
        fa_ok.write_text(
            "sample_id,subject_id,timestamp,label,fold\n"
            "r1,S1,10,0,0\n"
            "r2,S1,11,1,0\n"
            "r3,S2,20,0,1\n"
            "r4,S2,21,1,1\n"
            "r5,S3,30,0,2\n"
            "r6,S3,31,1,2\n",
            encoding="utf-8",
        )
        m_fa = self.tmp / "fa_ok.json"
        res = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", str(fa_ok),
            "--out", str(m_fa),
            "--fold-col", "fold",
            "--id-col", "sample_id",
            "--group-col", "subject_id",
            "--time-col", "timestamp",
            "--label-col", "label",
            "--ordered-folds",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["cv_mode"], "fold_assignment")
        self.assertEqual(payload["fold_count"], 3)
        self.assertEqual(self._run_py(SEAL_SPLIT_SCRIPT, "verify", "--manifest", str(m_fa)).returncode, 0)

        # 2. Cross-fold group leakage -> blocked
        fa_grp = self.tmp / "fa_grp_leak.csv"
        fa_grp.write_text(
            "sample_id,subject_id,fold\n"
            "r1,S1,0\n"
            "r2,S1,1\n",
            encoding="utf-8",
        )
        res_grp = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", str(fa_grp),
            "--out", str(self.tmp / "m_fa_grp.json"),
            "--fold-col", "fold",
            "--id-col", "sample_id",
            "--group-col", "subject_id",
        )
        self.assertEqual(res_grp.returncode, 1)
        self.assertIn("GROUP_LEAKAGE", res_grp.stderr)

        # 3. Ordered fold time leakage -> blocked
        fa_time = self.tmp / "fa_time_leak.csv"
        fa_time.write_text(
            "sample_id,timestamp,fold\n"
            "r1,50,0\n"
            "r2,40,1\n",
            encoding="utf-8",
        )
        res_time = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", str(fa_time),
            "--out", str(self.tmp / "m_fa_time.json"),
            "--fold-col", "fold",
            "--time-col", "timestamp",
            "--ordered-folds",
        )
        self.assertEqual(res_time.returncode, 1)
        self.assertIn("TIME_LEAKAGE", res_time.stderr)

        # 4. Explicit folds valid & leakage blocked
        ef_ok = self.tmp / "ef_ok.csv"
        ef_ok.write_text(
            "fold,sample_id,subject_id,split\n"
            "0,a1,S1,train\n"
            "0,a2,S2,test\n"
            "1,b1,S2,train\n"
            "1,b2,S1,test\n",
            encoding="utf-8",
        )
        m_ef = self.tmp / "ef_ok.json"
        res_ef = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", str(ef_ok),
            "--out", str(m_ef),
            "--fold-col", "fold",
            "--id-col", "sample_id",
            "--group-col", "subject_id",
        )
        self.assertEqual(res_ef.returncode, 0, res_ef.stderr)
        self.assertEqual(json.loads(res_ef.stdout)["cv_mode"], "explicit_folds")
        self.assertEqual(self._run_py(SEAL_SPLIT_SCRIPT, "verify", "--manifest", str(m_ef)).returncode, 0)

        ef_bad = self.tmp / "ef_bad.csv"
        ef_bad.write_text(
            "fold,sample_id,subject_id,split\n"
            "0,a1,S1,train\n"
            "0,a2,S1,test\n"
            "1,b1,S2,train\n"
            "1,b2,S3,test\n",
            encoding="utf-8",
        )
        res_ef_bad = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", str(ef_bad),
            "--out", str(self.tmp / "ef_bad.json"),
            "--fold-col", "fold",
            "--id-col", "sample_id",
            "--group-col", "subject_id",
        )
        self.assertEqual(res_ef_bad.returncode, 1)
        self.assertIn("[fold=0]", res_ef_bad.stderr)
        self.assertIn("GROUP_LEAKAGE", res_ef_bad.stderr)

    def test_eval_controls_subcommands(self) -> None:
        # 1. Permutation test: strong positive signal -> PASS
        pos_csv = self.tmp / "preds_pos.csv"
        rows = ["subject_id,y_true,y_score"]
        for i in range(10):
            rows.append(f"S{i},0,{0.05 + 0.02 * i:.3f}")
            rows.append(f"S{i},1,{0.75 + 0.02 * i:.3f}")
        pos_csv.write_text("\n".join(rows) + "\n", encoding="utf-8")
        res_pos = self._run_py(
            EVAL_CONTROLS_SCRIPT, "permutation", str(pos_csv),
            "--group-col", "subject_id", "--perm-mode", "group", "--n-perms", "100", "--seed", "7",
        )
        self.assertEqual(res_pos.returncode, 0, res_pos.stderr)
        p_pos = json.loads(res_pos.stdout)
        self.assertEqual(p_pos["status"], "PASS")
        self.assertAlmostEqual(p_pos["obs_auroc"], 1.0, places=6)

        # 2. Permutation test: inverse significant signal -> SIGNIFICANT_INVERSE (fixed_predictions)
        inv_csv = self.tmp / "preds_inv.csv"
        rows_inv = ["y_true,y_score"]
        for i in range(10):
            rows_inv.append(f"0,{0.8 + 0.01 * i:.3f}")
            rows_inv.append(f"1,{0.1 + 0.01 * i:.3f}")
        inv_csv.write_text("\n".join(rows_inv) + "\n", encoding="utf-8")
        res_inv = self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", str(inv_csv), "--n-perms", "100", "--seed", "7")
        self.assertEqual(res_inv.returncode, 0, res_inv.stderr)
        inv_json = json.loads(res_inv.stdout)
        self.assertEqual(inv_json["status"], "SIGNIFICANT_INVERSE")
        self.assertTrue(inv_json["significant"])
        self.assertEqual(inv_json["direction"], "inverse")
        self.assertEqual(inv_json["evaluation_mode"], "fixed_predictions")

        # 2b. Symmetric moderate signal (0.60 vs 0.40) must both be statistically significant
        sym_pos = self.tmp / "sym_pos.csv"
        sym_neg = self.tmp / "sym_neg.csv"
        sym_pos.write_text("y_true,y_score\n" + "1,0.8\n"*120 + "1,0.2\n"*80 + "0,0.2\n"*120 + "0,0.8\n"*80, encoding="utf-8")
        sym_neg.write_text("y_true,y_score\n" + "1,0.8\n"*80 + "1,0.2\n"*120 + "0,0.2\n"*80 + "0,0.8\n"*120, encoding="utf-8")
        rp = json.loads(self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", str(sym_pos), "--n-perms", "299", "--seed", "42").stdout)
        rn = json.loads(self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", str(sym_neg), "--n-perms", "299", "--seed", "42").stdout)
        self.assertEqual(rp["status"], "PASS")
        self.assertEqual(rn["status"], "SIGNIFICANT_INVERSE")
        self.assertAlmostEqual(rp["p_two_sided"], rn["p_two_sided"], places=6)

        # 3. null-check: PASS, two-sided FAIL, LOW_PERM_COUNT warning
        res_null_ok = self._run_py(EVAL_CONTROLS_SCRIPT, "null-check", "--scores", "0.48", "0.52", "0.49", "0.51", "0.50")
        self.assertEqual(res_null_ok.returncode, 0, res_null_ok.stderr)
        self.assertEqual(json.loads(res_null_ok.stdout)["warnings"], [])

        res_null_low = self._run_py(EVAL_CONTROLS_SCRIPT, "null-check", "--scores", "0.48", "0.52", "0.50")
        self.assertEqual(res_null_low.returncode, 0, res_null_low.stderr)
        self.assertIn("LOW_PERM_COUNT", json.loads(res_null_low.stdout)["warnings"])

        res_null_fail = self._run_py(EVAL_CONTROLS_SCRIPT, "null-check", "--scores", "0.24", "0.26", "0.28")
        self.assertEqual(res_null_fail.returncode, 1)
        fail_payload = json.loads(res_null_fail.stderr)
        self.assertTrue(fail_payload["inverse_shortcut_flag"])
        self.assertIn("LOW_PERM_COUNT", fail_payload["warnings"])

        # 4. collapse-check: constant -> PREDICTION_COLLAPSE, varied -> PASS
        res_col_bad = self._run_py(EVAL_CONTROLS_SCRIPT, "collapse-check", "--scores", "0.5117", "0.5117", "0.5117")
        self.assertEqual(res_col_bad.returncode, 1)
        self.assertEqual(json.loads(res_col_bad.stderr)["status"], "PREDICTION_COLLAPSE")

        res_col_ok = self._run_py(EVAL_CONTROLS_SCRIPT, "collapse-check", "--scores", "0.12", "0.51", "0.89")
        self.assertEqual(res_col_ok.returncode, 0, res_col_ok.stderr)
        self.assertEqual(json.loads(res_col_ok.stdout)["status"], "PASS")

        # 5. v1.2.1: oscillating null-check scores centered at 0.5 must FAIL
        res_osc = self._run_py(EVAL_CONTROLS_SCRIPT, "null-check", "--scores", "0.0", "1.0", "0.0", "1.0", "0.5")
        self.assertEqual(res_osc.returncode, 1)
        osc_errs = " ".join(json.loads(res_osc.stderr)["errors"])
        self.assertIn("EXTREME_SINGLE_RUN_DEVIATION", osc_errs)
        self.assertIn("EXCESSIVE_NULL_STD", osc_errs)

        # 6. v1.2.1: within-group block-label permutation preserves block correlation (wider null_std)
        blk_csv = self.tmp / "preds_block.csv"
        blk_rows = ["subject_id,trial,y_true,y_score"]
        for s in range(12):
            for w in range(10):
                blk_rows.append(f"S{s},neg,0,{0.15 + 0.01 * (s % 4) + 0.002 * w:.4f}")
                blk_rows.append(f"S{s},pos,1,{0.70 + 0.01 * (s % 4) + 0.002 * w:.4f}")
        blk_csv.write_text("\n".join(blk_rows) + "\n", encoding="utf-8")

        res_gr = self._run_py(
            EVAL_CONTROLS_SCRIPT, "permutation", str(blk_csv),
            "--group-col", "subject_id", "--perm-mode", "group", "--n-perms", "200", "--seed", "7",
        )
        res_gb = self._run_py(
            EVAL_CONTROLS_SCRIPT, "permutation", str(blk_csv),
            "--group-col", "subject_id", "--block-col", "trial", "--perm-mode", "group", "--n-perms", "200", "--seed", "7",
        )
        self.assertEqual(res_gr.returncode, 0, res_gr.stderr)
        self.assertEqual(res_gb.returncode, 0, res_gb.stderr)
        gr = json.loads(res_gr.stdout)
        gb = json.loads(res_gb.stdout)
        self.assertEqual(gr["perm_granularity"], "group_row")
        self.assertEqual(gb["perm_granularity"], "group_block")
        self.assertGreater(gb["null_std"], gr["null_std"])

        # Mixed labels inside a (group, block) unit must be rejected
        blk_bad = self.tmp / "preds_block_bad.csv"
        blk_bad.write_text(
            "subject_id,trial,y_true,y_score\n"
            "S0,t1,0,0.2\n"
            "S0,t1,1,0.8\n"
            "S0,t2,0,0.3\n",
            encoding="utf-8",
        )
        res_gb_bad = self._run_py(
            EVAL_CONTROLS_SCRIPT, "permutation", str(blk_bad),
            "--group-col", "subject_id", "--block-col", "trial", "--perm-mode", "group",
        )
        self.assertEqual(res_gb_bad.returncode, 1)
        self.assertIn("Mixed labels", res_gb_bad.stderr)

    def test_audit_verdict_and_fix_prompt_shield(self) -> None:
        v_path = self.tmp / "audit_verdict_R1.json"
        res_tmpl = self._run_py(
            AUDIT_VERDICT_SCRIPT, "template",
            "--track", "empirical", "--tag", "AUDIT_R1", "--round", "1", "--out", str(v_path),
        )
        self.assertEqual(res_tmpl.returncode, 0, res_tmpl.stderr)
        res_val = self._run_py(AUDIT_VERDICT_SCRIPT, "validate", str(v_path))
        self.assertEqual(res_val.returncode, 0, res_val.stderr)

        # Inconsistent GREEN with OPEN P1 must fail
        data = json.loads(v_path.read_text(encoding="utf-8"))
        data["light"] = "GREEN"
        v_bad = self.tmp / "audit_verdict_BAD.json"
        v_bad.write_text(json.dumps(data), encoding="utf-8")
        res_bad = self._run_py(AUDIT_VERDICT_SCRIPT, "validate", str(v_bad))
        self.assertEqual(res_bad.returncode, 1)
        self.assertIn("INCONSISTENT_GREEN_WITH_OPEN_BLOCKER", res_bad.stderr)

        # v2.1: OPEN P0 + YELLOW must FAIL; OPEN P0 + RED passes schema with release_ready=False
        p0_yellow = json.loads(v_path.read_text(encoding="utf-8"))
        p0_yellow["blocking_issues"][0]["severity"] = "P0"
        p0_yellow["light"] = "YELLOW"
        v_p0y = self.tmp / "audit_verdict_P0Y.json"
        v_p0y.write_text(json.dumps(p0_yellow), encoding="utf-8")
        res_p0y = self._run_py(AUDIT_VERDICT_SCRIPT, "validate", str(v_p0y))
        self.assertEqual(res_p0y.returncode, 1)
        self.assertIn("INCONSISTENT_NON_RED_WITH_OPEN_P0", res_p0y.stderr)

        p0_yellow["light"] = "RED"
        v_p0r = self.tmp / "audit_verdict_P0R.json"
        v_p0r.write_text(json.dumps(p0_yellow), encoding="utf-8")
        res_p0r = self._run_py(AUDIT_VERDICT_SCRIPT, "validate", str(v_p0r))
        self.assertEqual(res_p0r.returncode, 0, res_p0r.stderr)
        p0r_out = json.loads(res_p0r.stdout)
        self.assertTrue(p0r_out["schema_valid"])
        self.assertFalse(p0r_out["release_ready"])
        self.assertEqual(p0r_out["closure_decision"], "VETOED")

        # build-fix-prompt must pass invoke_research_codex.py IDENTITY_SHIELD
        fix_md = self.tmp / "fix_prompt_r1.md"
        res_fix = self._run_py(
            AUDIT_VERDICT_SCRIPT, "build-fix-prompt",
            "--verdict", str(v_path),
            "--out", str(fix_md),
        )
        self.assertEqual(res_fix.returncode, 0, res_fix.stderr)
        stub = _make_stub_codex(self.tmp, "modern")
        lab = self.tmp / "fix_lab"
        lab.mkdir()
        res_dry = self._run_py(
            INVOKE_SCRIPT,
            "--role", "solver",
            "--tag", "T_FIX_DRY",
            "--lab-root", str(lab),
            "--prompt-file", str(fix_md),
            "--codex-bin", str(stub),
            "--dry-run",
        )
        self.assertEqual(res_dry.returncode, 0, res_dry.stderr)

    def test_evolve_oracle_and_tamper_rejection(self) -> None:
        v1_dir = self.tmp / "oracle_v1"
        v1_dir.mkdir()
        base_file = v1_dir / "base.json"
        base_file.write_text('{"v": 1}\n', encoding="utf-8")
        m1 = self.tmp / "manifests" / "oracle_v1.json"
        self.assertEqual(self._run_py(SEAL_SCRIPT, "seal", str(v1_dir), "--out", str(m1), "--set-readonly").returncode, 0)

        new_case = self.tmp / "counterexample_01.py"
        new_case.write_text("assert 1 + 1 == 2\n", encoding="utf-8")
        v2_dir = self.tmp / "oracle_v2"
        m2 = self.tmp / "manifests" / "oracle_v2.json"
        res_ev = self._run_py(
            EVOLVE_ORACLE_SCRIPT,
            "--base-manifest", str(m1),
            "--add", str(new_case),
            "--out-dir", str(v2_dir),
            "--manifest-out", str(m2),
            "--note", "AUDIT_R1",
            "--set-readonly",
        )
        self.assertEqual(res_ev.returncode, 0, res_ev.stderr)
        ev = json.loads(res_ev.stdout)
        self.assertEqual(ev["status"], "EVOLVED")
        self.assertEqual(ev["file_count"], 2)
        self.assertEqual(self._run_py(SEAL_SCRIPT, "verify", "--manifest", str(m1)).returncode, 0)
        self.assertEqual(self._run_py(SEAL_SCRIPT, "verify", "--manifest", str(m2)).returncode, 0)
        m2_data = json.loads(m2.read_text(encoding="utf-8"))
        self.assertEqual(m2_data["lineage"]["parent_manifest"], str(m1.resolve()))

        # Tamper v1 -> evolve must fail with exit 3
        os.chmod(base_file, stat.S_IREAD | stat.S_IWRITE)
        base_file.write_text('{"v": 999}\n', encoding="utf-8")
        res_ev_bad = self._run_py(
            EVOLVE_ORACLE_SCRIPT,
            "--base-manifest", str(m1),
            "--add", str(new_case),
            "--out-dir", str(self.tmp / "oracle_v3"),
            "--manifest-out", str(self.tmp / "manifests" / "oracle_v3.json"),
        )
        self.assertEqual(res_ev_bad.returncode, 3)
        self.assertIn("BASE_ORACLE_TAMPERED", res_ev_bad.stderr)

    def test_dialectic_spark_parallel_and_status_dashboard(self) -> None:
        lab = self.tmp / "dialectic_lab"
        lab.mkdir()
        (lab / "manifests").mkdir()
        crystal = self.tmp / "CRYSTAL.md"
        crystal.write_text("# Problem\n", encoding="utf-8")
        stub = _make_stub_codex(self.tmp, "modern")

        for track, expected_stances in (
            ("formal", {"prover", "refuter"}),
            ("empirical", {"proposer", "confounder-hunter"}),
        ):
            tag = f"DIA_{track.upper()}"
            res = self._run_py(
                DIALECTIC_SPARK_SCRIPT,
                "--track", track,
                "--tag", tag,
                "--lab-root", str(lab),
                "--crystal-files", str(crystal),
                "--codex-bin", str(stub),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            summary_path = lab / "_sparks" / f"dialectic_{tag}_summary.json"
            self.assertTrue(summary_path.is_file())
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertTrue(summary["all_succeeded"])
            stances = {s["stance"] for s in summary["sides"]}
            self.assertEqual(stances, expected_stances)
            dirs = {s["work_dir"] for s in summary["sides"]}
            self.assertEqual(len(dirs), 2)

        # Add a valid evolved manifest and a valid verdict, then check pulse_status.py
        o1 = lab / "oracle_v1"
        o1.mkdir()
        (o1 / "t.txt").write_text("1\n", encoding="utf-8")
        m1 = lab / "manifests" / "oracle_v1.json"
        self.assertEqual(self._run_py(SEAL_SCRIPT, "seal", str(o1), "--out", str(m1)).returncode, 0)
        extra = self.tmp / "extra.txt"
        extra.write_text("2\n", encoding="utf-8")
        m2 = lab / "manifests" / "oracle_v2.json"
        self.assertEqual(
            self._run_py(
                EVOLVE_ORACLE_SCRIPT,
                "--base-manifest", str(m1), "--add", str(extra),
                "--out-dir", str(lab / "oracle_v2"), "--manifest-out", str(m2),
            ).returncode,
            0,
        )

        audit_dir = lab / "_independent_auditor" / "audit_R1"
        audit_dir.mkdir(parents=True)
        verdict = audit_dir / "audit_verdict_R1.json"
        self.assertEqual(
            self._run_py(
                AUDIT_VERDICT_SCRIPT, "template",
                "--track", "empirical", "--tag", "R1", "--round", "1", "--out", str(verdict),
            ).returncode,
            0,
        )
        res_st = self._run_py(PULSE_STATUS_SCRIPT, str(lab), "--json")
        self.assertEqual(res_st.returncode, 0, res_st.stderr)
        st = json.loads(res_st.stdout)
        self.assertEqual(st["session_count"], 4)
        self.assertEqual(st["manifest_count"], 2)
        self.assertEqual(st["verdict_count"], 1)
        self.assertEqual(st["seal_status"], "PASS")
        self.assertEqual(st["verdict_schema_status"], "PASS")
        self.assertEqual(st["verdict_status"], "REVISION_REQUIRED")
        self.assertTrue(any(m["has_lineage"] for m in st["manifests"]))
        self.assertTrue(all(s["stance"] is not None for s in st["sessions"]))

        # Corrupt verdict -> pulse_status exits 1
        bad_v = json.loads(verdict.read_text(encoding="utf-8"))
        bad_v["light"] = "GREEN"
        verdict.write_text(json.dumps(bad_v), encoding="utf-8")
        res_st_bad = self._run_py(PULSE_STATUS_SCRIPT, str(lab), "--json")
        self.assertEqual(res_st_bad.returncode, 1)
        self.assertEqual(json.loads(res_st_bad.stdout)["verdict_status"], "FAIL")

    @unittest.skipUnless(os.name == "nt", "PowerShell AST check runs on Windows")
    def test_powershell_orchestrator_ast_syntax(self) -> None:
        ps_cmd = (
            "$tokens = $null; $errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{INVOKE_PS1}', [ref]$tokens, [ref]$errors); "
            "if ($errors -and $errors.Count -gt 0) { $errors | ForEach-Object { [Console]::Error.WriteLine($_.ToString()) }; exit 1 }"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)

    def test_anchor_root_hash_receipt_and_git_chain(self) -> None:
        import shutil
        self.assertIsNotNone(shutil.which("git"), "git is required for anchor tests")

        repo = self.tmp / "git_lab"
        repo.mkdir()
        oracle_dir = repo / "oracle_v1"
        oracle_dir.mkdir()
        case_file = oracle_dir / "cases.json"
        case_file.write_text('{"ok": true}\n', encoding="utf-8")
        splits_file = repo / "splits.csv"
        splits_file.write_text("sample_id,subject_id,split\na,S1,train\nb,S2,test\n", encoding="utf-8")

        def _git(*args: str) -> None:
            r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)

        _git("init")
        _git("config", "user.name", "PulseForge Test")
        _git("config", "user.email", "test@example.invalid")
        _git("add", ".")
        _git("commit", "-m", "init sealed inputs")

        manifests_dir = self.tmp / "manifests_out"
        m1 = manifests_dir / "oracle_v1.json"
        r1 = manifests_dir / "oracle_v1.anchor.json"
        res_seal1 = self._run_py(
            SEAL_SCRIPT, "seal", str(oracle_dir),
            "--out", str(m1),
            "--require-clean-git",
            "--anchor-file", str(r1),
        )
        self.assertEqual(res_seal1.returncode, 0, res_seal1.stderr)
        s1 = json.loads(res_seal1.stdout)
        self.assertTrue(len(s1["root_hash"]) == 64)
        self.assertTrue(s1["git_anchor"]["available"])
        self.assertTrue(r1.is_file())

        # Clean verify passes with anchor receipt
        res_v1 = self._run_py(SEAL_SCRIPT, "verify", "--manifest", str(m1), "--anchor-file", str(r1))
        self.assertEqual(res_v1.returncode, 0, res_v1.stderr)
        self.assertTrue(json.loads(res_v1.stdout)["anchor_verified"])

        # seal_split root_hash + anchor receipt
        ms = manifests_dir / "split_v1.json"
        rs = manifests_dir / "split_v1.anchor.json"
        res_ss = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", str(splits_file),
            "--out", str(ms),
            "--id-col", "sample_id",
            "--group-col", "subject_id",
            "--require-clean-git",
            "--anchor-file", str(rs),
        )
        self.assertEqual(res_ss.returncode, 0, res_ss.stderr)
        self.assertEqual(len(json.loads(res_ss.stdout)["root_hash"]), 64)
        res_ss_v = self._run_py(SEAL_SPLIT_SCRIPT, "verify", "--manifest", str(ms), "--anchor-file", str(rs))
        self.assertEqual(res_ss_v.returncode, 0, res_ss_v.stderr)
        self.assertTrue(json.loads(res_ss_v.stdout)["anchor_verified"])

        # Dirty worktree must be rejected by --require-clean-git
        dirty = repo / "dirty.txt"
        dirty.write_text("untracked\n", encoding="utf-8")
        res_dirty = self._run_py(
            SEAL_SCRIPT, "seal", str(oracle_dir),
            "--out", str(manifests_dir / "oracle_dirty.json"),
            "--require-clean-git",
        )
        self.assertEqual(res_dirty.returncode, 1)
        self.assertIn("GIT_WORKTREE_DIRTY", res_dirty.stderr)
        dirty.unlink()

        # Tampering manifest metadata (without touching oracle files) must fail anchor check
        m1_orig = m1.read_text(encoding="utf-8")
        m1_mod = json.loads(m1_orig)
        m1_mod["sealed_at_utc"] = "1999-01-01T00:00:00+00:00"
        m1.write_text(json.dumps(m1_mod, indent=2) + "\n", encoding="utf-8")
        res_mt = self._run_py(SEAL_SCRIPT, "verify", "--manifest", str(m1), "--anchor-file", str(r1))
        self.assertEqual(res_mt.returncode, 1)
        self.assertIn("ANCHOR_MANIFEST_TAMPERED", res_mt.stderr)

        # invoke_research.py --sealed-anchor blocks tampered manifest at PREFLIGHT (exit 3)
        stub = _make_stub_codex(self.tmp, "modern")
        res_pf = self._run_py(
            INVOKE_MULTI_SCRIPT,
            "--backend", "codex",
            "--role", "solver",
            "--tag", "T_ANC_BLOCK",
            "--lab-root", str(repo),
            "--sealed-manifest", str(m1),
            "--sealed-anchor", str(r1),
            "--prompt", "Run solver.",
            "--backend-bin", str(stub),
            "--dry-run",
        )
        self.assertEqual(res_pf.returncode, 3)
        self.assertIn("SEAL_VIOLATION_PREFLIGHT", res_pf.stderr)

        # Restore m1 and test evolve_oracle receipt chain (v1 -> v2)
        m1.write_text(m1_orig, encoding="utf-8")
        extra_case = self.tmp / "extra_case.py"
        extra_case.write_text("assert True\n", encoding="utf-8")
        m2 = manifests_dir / "oracle_v2.json"
        r2 = manifests_dir / "oracle_v2.anchor.json"
        res_ev = self._run_py(
            EVOLVE_ORACLE_SCRIPT,
            "--base-manifest", str(m1),
            "--add", str(extra_case),
            "--out-dir", str(repo / "oracle_v2"),
            "--manifest-out", str(m2),
            "--note", "V2_CHAIN",
            "--anchor-file", str(r2),
            "--prev-anchor", str(r1),
        )
        self.assertEqual(res_ev.returncode, 0, res_ev.stderr)
        m2_obj = json.loads(m2.read_text(encoding="utf-8"))
        self.assertEqual(m2_obj["lineage"]["parent_root_hash"], s1["root_hash"])
        res_v2_ok = self._run_py(SEAL_SCRIPT, "verify", "--manifest", str(m2), "--anchor-file", str(r2))
        self.assertEqual(res_v2_ok.returncode, 0, res_v2_ok.stderr)

        # Tampering predecessor receipt r1 breaks v2 anchor chain
        r1_orig = r1.read_text(encoding="utf-8")
        os.chmod(r1, stat.S_IREAD | stat.S_IWRITE)
        r1.write_text(r1_orig + "\n", encoding="utf-8")
        res_chain_bad = self._run_py(SEAL_SCRIPT, "verify", "--manifest", str(m2), "--anchor-file", str(r2))
        self.assertEqual(res_chain_bad.returncode, 1)
        self.assertIn("PREV_RECEIPT_TAMPERED", res_chain_bad.stderr)
        r1.write_text(r1_orig, encoding="utf-8")

        # Audit verdict rejects GREEN when anchor_verified=false or lean_verified=false
        v_bad = self.tmp / "v_bad_v2.json"
        v_bad.write_text(json.dumps({
            "schema": "pulse-forge.audit-verdict.v1",
            "tag": "V2_CHK",
            "track": "formal",
            "round": 1,
            "created_at_utc": "2026-12-21T00:00:00Z",
            "light": "GREEN",
            "evidence_level": "L4",
            "summary": "Check new invariants.",
            "seal_verified": True,
            "lean_verified": False,
            "anchor_verified": False,
            "blocking_issues": [],
            "verified_claims": [],
            "next_actions": [],
        }), encoding="utf-8")
        res_vb = self._run_py(AUDIT_VERDICT_SCRIPT, "validate", str(v_bad))
        self.assertEqual(res_vb.returncode, 1)
        self.assertIn("INCONSISTENT_GREEN_WITH_UNVERIFIED_LEAN", res_vb.stderr)
        self.assertIn("INCONSISTENT_GREEN_WITH_UNVERIFIED_ANCHOR", res_vb.stderr)

    def test_multi_backend_gemini_openai_compat_and_custom_cmd(self) -> None:
        import http.server
        import threading

        lab = self.tmp / "hetero_lab"
        lab.mkdir()
        crystal = self.tmp / "CRYSTAL.md"
        crystal.write_text("# Heterogeneous Test\n", encoding="utf-8")

        # 1. Gemini CLI stub (help + stream-json + resume)
        gem_stub = self.tmp / "stub_gemini.py"
        gem_stub.write_text(
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            "if '--help' in args:\n"
            "    print('--output-format stream-json --approval-mode --yolo')\n"
            "    sys.exit(0)\n"
            "sid = args[args.index('--resume') + 1] if '--resume' in args else 'gem-sess-12345'\n"
            "prompt = sys.stdin.read().strip()\n"
            "print(json.dumps({'type': 'init', 'session_id': sid}))\n"
            "print(json.dumps({'type': 'message', 'role': 'assistant', 'content': f'gemini reply: {prompt}'}))\n"
            "print(json.dumps({'type': 'result', 'stats': {'input_tokens': 11, 'output_tokens': 7}}))\n",
            encoding="utf-8",
        )
        res_g1 = self._run_py(
            INVOKE_MULTI_SCRIPT,
            "--backend", "gemini",
            "--role", "spark",
            "--tag", "G_T1",
            "--lab-root", str(lab),
            "--crystal-files", str(crystal),
            "--prompt", "Hello Gemini",
            "--backend-bin", str(gem_stub),
        )
        self.assertEqual(res_g1.returncode, 0, res_g1.stderr)
        self.assertIn("PULSEFORGE_SESSION_ID=gem-sess-12345", res_g1.stdout)
        self.assertIn("gemini reply: Hello Gemini", res_g1.stdout)

        # 2. Local OpenAI-compatible HTTP server (verifies history resume & zero key leakage)
        seen_bodies: list[dict[str, object]] = []
        secret_key = "sk-test-secret-do-not-leak"

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                seen_bodies.append(body)
                assert self.headers.get("Authorization") == f"Bearer {secret_key}"
                reply = f"http-ok turns={len(body['messages'])}"
                resp = json.dumps({
                    "choices": [{"message": {"role": "assistant", "content": reply}}],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 5},
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

            def log_message(self, format: str, *args: object) -> None:
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            env = os.environ.copy()
            env["TEST_PF_API_KEY"] = secret_key
            r_h1 = subprocess.run(
                [
                    sys.executable, "-B", "-X", "utf8", str(INVOKE_MULTI_SCRIPT),
                    "--backend", "openai-compat",
                    "--api-base", f"http://127.0.0.1:{port}/v1",
                    "--api-key-env", "TEST_PF_API_KEY",
                    "--model", "local-test-model",
                    "--role", "solver",
                    "--tag", "HTTP_T1",
                    "--lab-root", str(lab),
                    "--prompt", "Turn one",
                ],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(r_h1.returncode, 0, r_h1.stderr)
            self.assertIn("http-ok turns=1", r_h1.stdout)
            meta_h1 = json.loads((lab / "logs" / "session_HTTP_T1.json").read_text(encoding="utf-8"))
            sid_h = meta_h1["session_id"]

            r_h2 = subprocess.run(
                [
                    sys.executable, "-B", "-X", "utf8", str(INVOKE_MULTI_SCRIPT),
                    "--backend", "openai-compat",
                    "--api-base", f"http://127.0.0.1:{port}/v1",
                    "--api-key-env", "TEST_PF_API_KEY",
                    "--model", "local-test-model",
                    "--role", "solver",
                    "--tag", "HTTP_T2",
                    "--lab-root", str(lab),
                    "--resume-session-id", sid_h,
                    "--prompt", "Turn two",
                ],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(r_h2.returncode, 0, r_h2.stderr)
            self.assertIn("http-ok turns=3", r_h2.stdout)
            self.assertEqual(len(seen_bodies), 2)
            # Secret API key must NEVER appear in logs, session JSON, or stdout/stderr
            self.assertNotIn(secret_key, r_h1.stdout + r_h1.stderr + r_h2.stdout + r_h2.stderr)
            for fn in ("session_HTTP_T1.json", "stream_HTTP_T1.jsonl", "stderr_HTTP_T1.log", "final_HTTP_T1.md",
                       "session_HTTP_T2.json", "stream_HTTP_T2.jsonl", "stderr_HTTP_T2.log", "final_HTTP_T2.md"):
                content = (lab / "logs" / fn).read_text(encoding="utf-8")
                self.assertNotIn(secret_key, content, f"API key leaked into {fn}")
        finally:
            srv.shutdown()
            srv.server_close()

        # 3. custom-cmd backend with placeholders
        cust_stub = self.tmp / "stub_custom.py"
        cust_stub.write_text(
            "import pathlib, sys\n"
            "pf, ff, tag = sys.argv[1], sys.argv[2], sys.argv[3]\n"
            "txt = pathlib.Path(pf).read_text(encoding='utf-8').strip()\n"
            "pathlib.Path(ff).write_text(f'custom[{tag}]: {txt}\\n', encoding='utf-8')\n"
            "print('custom-done')\n",
            encoding="utf-8",
        )
        cmd_tmpl = f'"{sys.executable}" -B -X utf8 "{cust_stub}" "{{prompt_file}}" "{{final_file}}" "{{tag}}"'
        res_c = self._run_py(
            INVOKE_MULTI_SCRIPT,
            "--backend", "custom-cmd",
            "--backend-cmd", cmd_tmpl,
            "--role", "solver",
            "--tag", "CUST_T1",
            "--lab-root", str(lab),
            "--prompt", "Ping custom",
        )
        self.assertEqual(res_c.returncode, 0, res_c.stderr)
        self.assertIn("custom[CUST_T1]: Ping custom", res_c.stdout)

        # 4. Heterogeneous dialectic_spark (codex vs gemini) + pulse_status dashboard
        codex_stub = _make_stub_codex(self.tmp, "modern")
        res_dia = self._run_py(
            DIALECTIC_SPARK_SCRIPT,
            "--track", "formal",
            "--tag", "HET_DIA",
            "--lab-root", str(lab),
            "--crystal-files", str(crystal),
            "--pro-backend", "codex",
            "--pro-bin", str(codex_stub),
            "--anti-backend", "gemini",
            "--anti-bin", str(gem_stub),
        )
        self.assertEqual(res_dia.returncode, 0, res_dia.stderr)
        dia_sum = json.loads((lab / "_sparks" / "dialectic_HET_DIA_summary.json").read_text(encoding="utf-8"))
        self.assertEqual({s["backend"] for s in dia_sum["sides"]}, {"codex", "gemini"})

        res_st = self._run_py(PULSE_STATUS_SCRIPT, str(lab), "--json")
        self.assertEqual(res_st.returncode, 0, res_st.stderr)
        st = json.loads(res_st.stdout)
        seen_backends = {s["backend"] for s in st["sessions"]}
        self.assertTrue({"codex", "gemini", "openai-compat", "custom-cmd"}.issubset(seen_backends))

    def test_verify_lean_static_and_compiler_gate(self) -> None:
        # 1. Clean file with nested block comments, line comments, strings, and prime identifiers
        clean_lean = self.tmp / "Clean.lean"
        clean_lean.write_text(
            "/- outer /- sorry admit unsafe native_decide -/ still comment -/\n"
            "-- axiom evil : False\n"
            'def msg : String := "sorry admit native_decide unsafe"\n'
            "def add_prime (h' : Nat) (x'' : Nat) : Nat := h' + x''\n"
            "theorem ok_thm (h' : Nat) : add_prime h' 0 = h' := by rfl\n",
            encoding="utf-8",
        )
        res_clean = self._run_py(VERIFY_LEAN_SCRIPT, str(clean_lean), "--static-only")
        self.assertEqual(res_clean.returncode, 0, res_clean.stderr)
        rep_clean = json.loads(res_clean.stdout)
        self.assertEqual(rep_clean["status"], "PASS")
        self.assertFalse(rep_clean["compiler_checked"])
        self.assertEqual(rep_clean["static_violations"], [])

        # 2. All 7 forbidden static rules detected accurately with line numbers
        dirty_lean = self.tmp / "Dirty.lean"
        dirty_lean.write_text(
            "axiom bad_ax : False\n"
            "theorem t1 : True := by sorry\n"
            "theorem t2 : True := by admit\n"
            "theorem t3 : True := by native_decide\n"
            "unsafe def u : Nat := 0\n"
            '@[implemented_by u] def f : Nat := 0\n'
            "set_option debug.skipKernelTC true\n",
            encoding="utf-8",
        )
        res_dirty = self._run_py(VERIFY_LEAN_SCRIPT, str(dirty_lean), "--static-only")
        self.assertEqual(res_dirty.returncode, 1)
        rules_hit = {v["rule"] for v in json.loads(res_dirty.stderr)["static_violations"]}
        self.assertEqual(
            rules_hit,
            {"CUSTOM_AXIOM", "SORRY", "ADMIT", "NATIVE_DECIDE", "UNSAFE_KEYWORD", "EXTERN_OR_IMPLEMENTED_BY", "SKIP_KERNEL_TC"},
        )

        # 3. Compiler + `#print axioms` stub for lean (single_file) and lake (lake_project)
        lean_stub = self.tmp / "stub_lean.py"
        lean_stub.write_text(
            "import pathlib, sys\n"
            "txt = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
            "if 'FAIL_COMPILE' in txt:\n"
            "    print('type mismatch', file=sys.stderr)\n"
            "    sys.exit(1)\n"
            "if '#print axioms thm_std' in txt:\n"
            "    print(\"'thm_std' depends on axioms: [propext, Classical.choice, Quot.sound]\")\n"
            "if '#print axioms thm_zero' in txt:\n"
            "    print(\"'thm_zero' does not depend on any axioms\")\n"
            "if '#print axioms thm_sorry' in txt:\n"
            "    print(\"'thm_sorry' depends on axioms: [propext, sorryAx]\")\n"
            "if '#print axioms thm_reduce' in txt:\n"
            "    print(\"'thm_reduce' depends on axioms: [Lean.ofReduceBool]\")\n"
            "if '#print axioms thm_custom' in txt:\n"
            "    print(\"'thm_custom' depends on axioms: [MyCustomAxiom]\")\n",
            encoding="utf-8",
        )

        # Allowed + zero-axiom theorems PASS
        res_ok = self._run_py(
            VERIFY_LEAN_SCRIPT, str(clean_lean),
            "--lean-bin", str(lean_stub),
            "--theorems", "thm_std", "thm_zero",
        )
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
        self.assertTrue(json.loads(res_ok.stdout)["compiler_checked"])

        # Disallowed axioms & unchecked theorem FAIL
        for bad_thm, expected_key in (
            ("thm_sorry", "sorryAx"),
            ("thm_reduce", "Lean.ofReduceBool"),
            ("thm_custom", "MyCustomAxiom"),
            ("thm_missing", "THEOREM_NOT_CHECKED"),
        ):
            r_bad = self._run_py(
                VERIFY_LEAN_SCRIPT, str(clean_lean),
                "--lean-bin", str(lean_stub),
                "--theorems", bad_thm,
            )
            self.assertEqual(r_bad.returncode, 1)
            self.assertIn(expected_key, r_bad.stderr)

        # Missing lean binary fails loudly (never silently passes)
        res_miss = self._run_py(
            VERIFY_LEAN_SCRIPT, str(clean_lean),
            "--lean-bin", str(self.tmp / "nonexistent_lean_exe"),
        )
        self.assertEqual(res_miss.returncode, 1)
        self.assertIn("LEAN_TOOLCHAIN_NOT_FOUND", res_miss.stderr)

        # Lake project mode with --cold-build
        lake_proj = self.tmp / "lake_demo"
        lake_proj.mkdir()
        (lake_proj / "lakefile.toml").write_text('name = "Demo"\n[[lean_lib]]\nname = "Demo"\n', encoding="utf-8")
        (lake_proj / "Demo.lean").write_text("theorem ok : True := trivial\n", encoding="utf-8")
        lake_stub = self.tmp / "stub_lake.py"
        lake_stub.write_text(
            "import sys\n"
            "args = sys.argv[1:]\n"
            "if args == ['clean'] or args == ['build']:\n"
            "    sys.exit(0)\n"
            "if args[:2] == ['env', 'lean']:\n"
            "    print(\"'ok' depends on axioms: [propext]\")\n"
            "    sys.exit(0)\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )
        report_out = lake_proj / "lean_verify_demo.json"
        res_lake = self._run_py(
            VERIFY_LEAN_SCRIPT, str(lake_proj),
            "--lake-bin", str(lake_stub),
            "--cold-build",
            "--theorems", "ok",
            "--out", str(report_out),
        )
        self.assertEqual(res_lake.returncode, 0, res_lake.stderr)
        self.assertTrue(report_out.is_file())
        self.assertEqual(json.loads(report_out.read_text(encoding="utf-8"))["mode"], "lake_project")
        # pulse_status.py detects lean_verify_*.json
        res_lps = self._run_py(PULSE_STATUS_SCRIPT, str(lake_proj), "--json")
        self.assertEqual(res_lps.returncode, 0, res_lps.stderr)
        self.assertEqual(json.loads(res_lps.stdout)["lean_status"], "PASS")

    def test_v21_regressions_and_public_examples(self) -> None:
        import http.server
        import shutil
        import threading

        # 1. Primed theorem name `add_zero_demo'` in stub (and real `lean` if available)
        lean_prime_stub = self.tmp / "stub_lean_prime.py"
        lean_prime_stub.write_text(
            "import pathlib, sys\n"
            "txt = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
            "if \"#print axioms add_zero_demo'\" in txt:\n"
            "    print(\"'add_zero_demo'' does not depend on any axioms\")\n",
            encoding="utf-8",
        )
        prime_lean = self.tmp / "Prime.lean"
        prime_lean.write_text("theorem add_zero_demo' (n : Nat) : n + 0 = n := by rfl\n", encoding="utf-8")
        res_prime = self._run_py(
            VERIFY_LEAN_SCRIPT, str(prime_lean),
            "--lean-bin", str(lean_prime_stub),
            "--theorems", "add_zero_demo'",
        )
        self.assertEqual(res_prime.returncode, 0, res_prime.stderr)
        self.assertEqual(json.loads(res_prime.stdout)["theorem_axioms"]["add_zero_demo'"], [])

        real_lean = shutil.which("lean") or ""
        if not real_lean:
            for cand in (pathlib.Path.home() / ".elan" / "bin" / "lean.exe", pathlib.Path.home() / ".elan" / "bin" / "lean"):
                if cand.is_file():
                    real_lean = str(cand)
                    break
        if real_lean:
            r_real = self._run_py(
                VERIFY_LEAN_SCRIPT, str(prime_lean),
                "--lean-bin", real_lean,
                "--theorems", "add_zero_demo'",
            )
            self.assertEqual(r_real.returncode, 0, r_real.stderr)
            self.assertEqual(json.loads(r_real.stdout)["theorem_axioms"]["add_zero_demo'"], [])

        # 2. HTTP inline crystal-file consent + binary rejection
        seen_http: list[str] = []

        class _InlineHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                n = int(self.headers.get("Content-Length", "0"))
                seen_http.append(self.rfile.read(n).decode("utf-8"))
                body = json.dumps({"choices": [{"message": {"role": "assistant", "content": "ok"}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        marker = "PF_INLINE_MARKER_9917"
        cfile = self.tmp / "CRYSTAL_INLINE.md"
        cfile.write_text(f"# Crystal\nmarker={marker}\n", encoding="utf-8")
        bfile = self.tmp / "bad.pdf"
        bfile.write_bytes(b"%PDF-1.4\x00binary")
        hlab = self.tmp / "inline_lab"
        hlab.mkdir()
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _InlineHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            r_no_consent = self._run_py(
                DIALECTIC_SPARK_SCRIPT,
                "--backend", "openai-compat",
                "--api-base", f"http://127.0.0.1:{port}/v1",
                "--model", "m",
                "--track", "empirical",
                "--tag", "NOCONSENT",
                "--lab-root", str(hlab),
                "--crystal-files", str(cfile),
            )
            self.assertEqual(r_no_consent.returncode, 1)
            self.assertEqual(len(seen_http), 0)

            r_with_consent = self._run_py(
                DIALECTIC_SPARK_SCRIPT,
                "--backend", "openai-compat",
                "--api-base", f"http://127.0.0.1:{port}/v1",
                "--model", "m",
                "--track", "empirical",
                "--tag", "WITHCONSENT",
                "--lab-root", str(hlab),
                "--crystal-files", str(cfile),
                "--inline-files",
            )
            self.assertEqual(r_with_consent.returncode, 0, r_with_consent.stderr)
            self.assertEqual(len(seen_http), 2)
            self.assertTrue(all(marker in body for body in seen_http))

            r_bin = self._run_py(
                INVOKE_MULTI_SCRIPT,
                "--backend", "openai-compat",
                "--api-base", f"http://127.0.0.1:{port}/v1",
                "--model", "m",
                "--role", "spark",
                "--tag", "BINBLOCK",
                "--lab-root", str(hlab),
                "--crystal-files", str(bfile),
                "--inline-files",
                "--prompt", "Check pdf.",
            )
            self.assertEqual(r_bin.returncode, 1)
            self.assertIn("UNREADABLE_INLINE_FILE", r_bin.stderr)
        finally:
            srv.shutdown()
            srv.server_close()

        # 3. Public walkthroughs reproduce end-to-end with stdlib only
        res_fc = self._run_py(REPO_ROOT / "examples" / "formal-circulant" / "alpha_formula.py")
        self.assertEqual(res_fc.returncode, 0, res_fc.stderr)

        res_sm = self._run_py(REPO_ROOT / "examples" / "empirical-smarted" / "reproduce.py", "--n-refits", "10")
        self.assertEqual(res_sm.returncode, 0, res_sm.stderr)
        sm_j = json.loads(res_sm.stdout)
        self.assertAlmostEqual(sm_j["primary_gsr_log_plus_hrv_delta"]["oof_auroc"], 0.525768, places=4)

        res_qol = self._run_py(REPO_ROOT / "examples" / "empirical-qol-stress" / "reproduce.py", "--n-refits", "10")
        self.assertEqual(res_qol.returncode, 0, res_qol.stderr)
        qol_j = json.loads(res_qol.stdout)
        self.assertAlmostEqual(qol_j["primary_eda_disp3_log1p"]["oof_auroc"], 0.656805, places=4)
        self.assertAlmostEqual(qol_j["ablation_and_controls"]["strict_45_subject_oof_auroc"], 0.6519, places=3)

    def test_v211_cross_table_resume_and_cli_quotes(self) -> None:
        import csv
        import http.server
        import re
        import shlex
        import shutil
        import threading

        # 1. eval_controls.py permutation --reference-file
        ref_csv = self.tmp / "ref.csv"
        pred_ok = self.tmp / "pred_ok.csv"
        pred_bad_lbl = self.tmp / "pred_bad_lbl.csv"
        pred_bad_fold = self.tmp / "pred_bad_fold.csv"
        pred_bad_id = self.tmp / "pred_bad_id.csv"
        ref_csv.write_text("id,subject_id,fold,label\nr1,S1,0,0\nr2,S1,0,1\nr3,S2,1,0\nr4,S2,1,1\n", encoding="utf-8")
        pred_ok.write_text("id,subject_id,fold,y_true,y_score\nr1,S1,0,0,0.1\nr2,S1,0,1,0.9\nr3,S2,1,0,0.2\nr4,S2,1,1,0.8\n", encoding="utf-8")
        pred_bad_lbl.write_text("id,subject_id,fold,y_true,y_score\nr1,S1,0,1,0.1\nr2,S1,0,1,0.9\nr3,S2,1,0,0.2\nr4,S2,1,1,0.8\n", encoding="utf-8")
        pred_bad_fold.write_text("id,subject_id,fold,y_true,y_score\nr1,S1,1,0,0.1\nr2,S1,0,1,0.9\nr3,S2,1,0,0.2\nr4,S2,1,1,0.8\n", encoding="utf-8")
        pred_bad_id.write_text("id,subject_id,fold,y_true,y_score\nr1,S1,0,0,0.1\nr2,S1,0,1,0.9\nr3,S2,1,0,0.2\nr999,S2,1,1,0.8\n", encoding="utf-8")

        base_args = [
            "--reference-file", str(ref_csv), "--id-col", "id",
            "--ref-label-col", "label", "--ref-fold-col", "fold", "--pred-fold-col", "fold",
            "--group-col", "subject_id", "--prob-bounds", "--n-perms", "20", "--seed", "1",
        ]
        r_ok = self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", str(pred_ok), *base_args)
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertTrue(json.loads(r_ok.stdout)["cross_table"]["verified"])
        for bad_path, key in (
            (pred_bad_lbl, "CROSS_TABLE_LABEL_MISMATCH"),
            (pred_bad_fold, "CROSS_TABLE_FOLD_MISMATCH"),
            (pred_bad_id, "CROSS_TABLE_ID_MISMATCH"),
        ):
            r_bad = self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", str(bad_path), *base_args)
            self.assertEqual(r_bad.returncode, 1)
            self.assertIn(key, r_bad.stderr)

        # 2. Both example reproduce.py scripts reject flipped y_true in temp copy
        stage = self.tmp / "repro_tamper"
        st_scripts = stage / "skills" / "pulse-forge" / "scripts"
        st_scripts.mkdir(parents=True)
        for fn in ("seal_split.py", "_anchor.py", "eval_controls.py", "audit_verdict.py"):
            shutil.copyfile(SCRIPTS_DIR / fn, st_scripts / fn)
        for ex in ("empirical-smarted", "empirical-qol-stress"):
            src = REPO_ROOT / "examples" / ex
            dst = stage / "examples" / ex
            dst.mkdir(parents=True)
            for it in src.iterdir():
                if it.is_file() and (it.suffix in {".csv", ".json"} or it.name == "reproduce.py"):
                    shutil.copyfile(it, dst / it.name)
            oof_p = dst / "oof_preds_primary.csv"
            with oof_p.open("r", encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            for row in rows:
                row["y_true"] = str(1 - int(row["y_true"]))
            with oof_p.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
            r_fl = self._run_py(dst / "reproduce.py", "--n-refits", "5")
            self.assertNotEqual(r_fl.returncode, 0, f"{ex} accepted flipped labels")
            self.assertIn("CROSS_TABLE_LABEL_MISMATCH", r_fl.stderr)

        # 3. HTTP resume with explicit --crystal-files B.md sends B.md
        seen: list[str] = []

        class _H(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                n = int(self.headers.get("Content-Length", "0"))
                seen.append(self.rfile.read(n).decode("utf-8"))
                raw = json.dumps({"choices": [{"message": {"role": "assistant", "content": "ok"}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, format: str, *args: object) -> None:
                return

        c1 = self.tmp / "C1.md"
        c2 = self.tmp / "C2.md"
        c1.write_text("OLD_MARKER_111", encoding="utf-8")
        c2.write_text("NEW_MARKER_222", encoding="utf-8")
        wd = self.tmp / "resume_spark"
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            r1 = self._run_py(
                INVOKE_MULTI_SCRIPT, "--backend", "openai-compat",
                "--api-base", f"http://127.0.0.1:{port}/v1", "--model", "m",
                "--role", "spark", "--tag", "R1", "--work-dir", str(wd),
                "--crystal-files", str(c1), "--inline-files", "--prompt", "Turn 1",
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            sid = json.loads((wd / "logs" / "session_R1.json").read_text(encoding="utf-8"))["session_id"]
            r2 = self._run_py(
                INVOKE_MULTI_SCRIPT, "--backend", "openai-compat",
                "--api-base", f"http://127.0.0.1:{port}/v1", "--model", "m",
                "--role", "spark", "--tag", "R2", "--work-dir", str(wd),
                "--resume-session-id", sid, "--crystal-files", str(c2), "--inline-files",
                "--prompt", "Turn 2",
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertIn("NEW_MARKER_222", seen[-1])
        finally:
            srv.shutdown()
            srv.server_close()

        # 4. All bash code blocks in cli_reference.md have balanced shell quotes
        cli_md = (REPO_ROOT / "skills" / "pulse-forge" / "references" / "cli_reference.md").read_text(encoding="utf-8")
        blocks = re.findall(r"```bash\s*(.*?)```", cli_md, re.DOTALL)
        self.assertGreaterEqual(len(blocks), 1)
        for idx, blk in enumerate(blocks, start=1):
            # Collapse backslash line continuations just like bash does
            joined = blk.replace("\\\n", " ").replace("\\\r\n", " ")
            try:
                shlex.split(joined, posix=True, comments=True)
            except ValueError as exc:
                self.fail(f"Unbalanced quotes in cli_reference.md bash block #{idx}: {exc}")


if __name__ == "__main__":
    unittest.main()
