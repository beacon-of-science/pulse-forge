#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency regression tests for PulseForge v2.3.0 (Issue #8 & selection replay)."""

from __future__ import annotations

import csv
import json
import pathlib
import random
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "pulse-forge" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import _anchor  # noqa: E402
import eval_controls  # noqa: E402
import seal_split  # noqa: E402

EVAL_CONTROLS_SCRIPT = SCRIPTS_DIR / "eval_controls.py"
SEAL_SPLIT_SCRIPT = SCRIPTS_DIR / "seal_split.py"
SEAL_ORACLE_SCRIPT = SCRIPTS_DIR / "seal_oracle.py"
INIT_LAB_SCRIPT = SCRIPTS_DIR / "init_lab.py"
INVOKE_SCRIPT = SCRIPTS_DIR / "invoke_research.py"
PULSE_STATUS_SCRIPT = SCRIPTS_DIR / "pulse_status.py"
AUDIT_VERDICT_SCRIPT = SCRIPTS_DIR / "audit_verdict.py"
QOL_REPRO_SCRIPT = REPO_ROOT / "examples" / "empirical-qol-stress" / "reproduce.py"


def _write_csv(path: pathlib.Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _make_stub_codex(directory: pathlib.Path) -> pathlib.Path:
    stub = directory / "stub_codex_v23.py"
    stub.write_text(
        "import json, pathlib, sys\n"
        "args = sys.argv[1:]\n"
        "if args[:2] == ['exec', '--help']:\n"
        "    print('Usage: codex exec [OPTIONS]\\n  --approve-for-me\\n')\n"
        "    sys.exit(0)\n"
        "print(json.dumps({'type': 'thread.started', 'thread_id': '00000000-0000-0000-0000-000000000023'}))\n"
        "print(json.dumps({'type': 'turn.started'}))\n"
        "if '-o' in args:\n"
        "    out_path = pathlib.Path(args[args.index('-o') + 1])\n"
        "    out_path.parent.mkdir(parents=True, exist_ok=True)\n"
        "    out_path.write_text('stub v23 ok\\n', encoding='utf-8')\n"
        "print(json.dumps({'type': 'turn.completed'}))\n",
        encoding="utf-8",
    )
    return stub


class PulseForgeV23Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="pf_v23_")
        self.tmp = pathlib.Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_py(self, script: pathlib.Path, *args: object) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(script), *map(str, args)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    # --- 1. null-check --strict, zero variance, and parameter validation ---
    def test_null_check_strict_and_zero_variance(self) -> None:
        # Non-strict mode stays backward compatible (warning + exit 0)
        r_low_lax = self._run_py(EVAL_CONTROLS_SCRIPT, "null-check", "--scores", "0.5", "--min-runs", "5")
        self.assertEqual(r_low_lax.returncode, 0, r_low_lax.stderr)
        d_lax = json.loads(r_low_lax.stdout)
        self.assertEqual(d_lax["status"], "PASS")
        self.assertFalse(d_lax["sufficient_runs"])
        self.assertFalse(d_lax["strict"])
        self.assertIn("LOW_PERM_COUNT", d_lax["warnings"])

        # Strict mode rejects 1 and 4 runs with INSUFFICIENT_RUNS (exit 1)
        for vals in (["0.5"], ["0.48", "0.52", "0.49", "0.51"]):
            r_ins = self._run_py(EVAL_CONTROLS_SCRIPT, "null-check", "--scores", *vals, "--min-runs", "5", "--strict")
            self.assertEqual(r_ins.returncode, 1)
            d_ins = json.loads(r_ins.stderr)
            self.assertEqual(d_ins["status"], "INSUFFICIENT_RUNS")
            self.assertFalse(d_ins["sufficient_runs"])
            self.assertIn("INSUFFICIENT_NULL_RUNS", " ".join(d_ins["errors"]))

        # 5 varied valid runs pass strict mode
        r_ok = self._run_py(
            EVAL_CONTROLS_SCRIPT, "null-check",
            "--scores", "0.48", "0.52", "0.49", "0.51", "0.50",
            "--min-runs", "5", "--strict",
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        d_ok = json.loads(r_ok.stdout)
        self.assertEqual(d_ok["status"], "PASS")
        self.assertTrue(d_ok["sufficient_runs"])
        self.assertEqual(d_ok["warnings"], [])

        # 5 identical 0.5 runs warn in lax mode and fail in strict mode
        r_const_lax = self._run_py(
            EVAL_CONTROLS_SCRIPT, "null-check", "--scores", *(["0.5"] * 5), "--min-runs", "5"
        )
        self.assertEqual(r_const_lax.returncode, 0, r_const_lax.stderr)
        self.assertIn("ZERO_NULL_VARIANCE", json.loads(r_const_lax.stdout)["warnings"])

        r_const_strict = self._run_py(
            EVAL_CONTROLS_SCRIPT, "null-check", "--scores", *(["0.5"] * 5), "--min-runs", "5", "--strict"
        )
        self.assertEqual(r_const_strict.returncode, 1)
        d_cs = json.loads(r_const_strict.stderr)
        self.assertEqual(d_cs["status"], "FAIL")
        self.assertIn("DEGENERATE_CONSTANT_NULL_RUNS", " ".join(d_cs["errors"]))

        # Invalid thresholds rejected upfront
        for bad_args in (
            ["--min-runs", "0"],
            ["--max-abs-dev", "0"],
            ["--max-single-dev", "-0.1"],
            ["--max-std", "nan"],
        ):
            r_bad = self._run_py(EVAL_CONTROLS_SCRIPT, "null-check", "--scores", "0.5", *bad_args)
            self.assertEqual(r_bad.returncode, 1)
            self.assertEqual(json.loads(r_bad.stderr)["status"], "FAIL")

    # --- 2. selection-check max-statistic permutation & cross-fold replay ---
    def test_selection_check_noise_inflation_and_cross_fold_replay(self) -> None:
        rng = random.Random(2026)
        n = 100
        y = [0] * 50 + [1] * 50
        rng.shuffle(y)

        # Pure noise wide matrix (150 candidates): winner looks significant naively, fails after max-stat correction
        noise_rows: list[dict[str, object]] = []
        for i in range(n):
            row: dict[str, object] = {"y_true": y[i]}
            for k in range(150):
                row[f"c_{k:03d}"] = round(rng.gauss(0.0, 1.0), 6)
            noise_rows.append(row)
        noise_csv = self.tmp / "noise_150.csv"
        _write_csv(noise_csv, noise_rows)

        r_noise = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check", noise_csv,
            "--y-col", "y_true", "--score-prefix", "c_",
            "--n-perms", "399", "--seed", "7",
        )
        self.assertEqual(r_noise.returncode, 0, r_noise.stderr)
        d_noise = json.loads(r_noise.stdout)
        self.assertEqual(d_noise["n_candidates"], 150)
        self.assertLess(d_noise["naive_winner_p"], 0.05)
        self.assertGreater(d_noise["reselect_max_p"], 0.15)
        self.assertFalse(d_noise["significant"])
        self.assertEqual(d_noise["status"], "NOT_SIGNIFICANT_AFTER_SELECTION")
        self.assertIn("SELECTION_BIAS_SIGNIFICANCE_LOST", d_noise["warnings"])
        self.assertEqual(d_noise["selection_replay_scope"], "fixed_candidate_matrix")

        # Genuine signal candidate survives max-statistic correction
        sig_rows: list[dict[str, object]] = []
        for i in range(n):
            row = {"y_true": y[i], "c_noise": round(rng.gauss(0.0, 1.0), 6)}
            row["c_real"] = round((1.4 if y[i] == 1 else -1.4) + rng.gauss(0.0, 0.5), 6)
            sig_rows.append(row)
        sig_csv = self.tmp / "sig_matrix.csv"
        _write_csv(sig_csv, sig_rows)

        r_sig = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check", sig_csv,
            "--y-col", "y_true", "--score-prefix", "c_",
            "--n-perms", "299", "--seed", "7",
        )
        self.assertEqual(r_sig.returncode, 0, r_sig.stderr)
        d_sig = json.loads(r_sig.stdout)
        self.assertTrue(d_sig["significant"])
        self.assertEqual(d_sig["status"], "PASS")
        self.assertEqual(d_sig["winner_candidate"], "c_real")
        self.assertLess(d_sig["reselect_max_p"], 0.05)

        # Multi-file mode + --fold-col cross-fold replay (outer fold labels do not alter its own choice)
        base_rows: list[dict[str, object]] = []
        chall_rows: list[dict[str, object]] = []
        # Fold 0..3: challenger slightly beats baseline on train-side fold combos,
        # but when evaluated on fold 0..3 symmetrically, design a reversal case:
        # 4 folds of 2 samples each: baseline=0.50 on all folds (0.4, 0.6); challenger wins in 1 fold and loses heavily in another.
        spec = [
            # All fold complements have AUROC >= 0.5, so two-sided and right-tail share the same exact objective:
            # base=0.6875, chall=0.8125, cross-fold selected=0.625 (reverses +0.125 gain to -0.0625).
            ("0", 0, 0.07, 0.28), ("0", 1, 0.74, 0.24),
            ("1", 0, 0.26, 0.29), ("1", 1, 0.16, 0.46),
            ("2", 0, 0.08, 0.16), ("2", 1, 0.84, 0.45),
            ("3", 0, 0.87, 0.26), ("3", 1, 0.67, 0.96),
        ]
        for idx, (fk, yv, bs, cs) in enumerate(spec):
            base_rows.append({"id": f"r{idx}", "fold": fk, "y_true": yv, "y_score": bs})
            chall_rows.append({"id": f"r{idx}", "fold": fk, "y_true": yv, "y_score": cs})
        f_base = self.tmp / "cand_base.csv"
        f_chall = self.tmp / "cand_chall.csv"
        _write_csv(f_base, base_rows)
        _write_csv(f_chall, chall_rows)

        r_mf = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check",
            "--candidate-files", f_base, f_chall,
            "--id-col", "id", "--fold-col", "fold",
            "--n-perms", "99", "--seed", "3",
        )
        self.assertEqual(r_mf.returncode, 0, r_mf.stderr)
        d_mf = json.loads(r_mf.stdout)
        self.assertEqual(d_mf["selection_replay_scope"], "oof_table_selection_only")
        replay = d_mf["cross_fold_replay"]
        self.assertIsNotNone(replay)
        self.assertEqual(replay["fold_count"], 4)
        self.assertGreater(replay["apparent_posthoc_gain"], 0.0)
        self.assertLess(replay["cross_fold_selected_gain"], 0.0)
        self.assertIn("POSTHOC_GAIN_REVERSES_OUT_OF_FOLD", d_mf["warnings"])

        # Flip labels in fold 0 only -> fold_choices['0'] must remain unchanged
        base_flip = [dict(r) for r in base_rows]
        chall_flip = [dict(r) for r in chall_rows]
        base_flip[0]["y_true"], base_flip[1]["y_true"] = 1, 0
        chall_flip[0]["y_true"], chall_flip[1]["y_true"] = 1, 0
        flip_dir = self.tmp / "flip"
        flip_dir.mkdir()
        f_base2 = flip_dir / "cand_base.csv"
        f_chall2 = flip_dir / "cand_chall.csv"
        _write_csv(f_base2, base_flip)
        _write_csv(f_chall2, chall_flip)
        d_mf2 = json.loads(
            self._run_py(
                EVAL_CONTROLS_SCRIPT, "selection-check",
                "--candidate-files", f_base2, f_chall2,
                "--id-col", "id", "--fold-col", "fold",
                "--n-perms", "99", "--seed", "3",
            ).stdout
        )
        self.assertEqual(d_mf2["cross_fold_replay"]["fold_choices"]["0"], replay["fold_choices"]["0"])

    # --- 3. replay_nested_selection API invariants & QoL --replay-selection ---
    def test_replay_nested_selection_api_and_qol_flag(self) -> None:
        y = [0, 1] * 3
        folds = [0, 0, 1, 1, 2, 2]
        cands = {"a": y, "b": y}
        with self.assertRaises(ValueError):
            eval_controls.replay_nested_selection(cands, y, [1, 2, 1, 3, 4, 4], folds, lambda x, yy, ff: x)
        with self.assertRaises(ValueError):
            eval_controls.replay_nested_selection(cands, y, list(range(6)), [0, 1, 0, 1, 2, 2], lambda x, yy, ff: x)

        # Tie breaks by input order & outer-fold rows never enter oof_fn during inner selection
        fold10 = [0, 0, 1, 1, 2, 2, 3, 3, 4, 4]
        y10 = [0, 1] * 5
        x10 = list(range(10))
        seen_sets: list[set[int]] = []

        def _spy_oof(xs: list[int], ys: list[int], fs: list[int]) -> list[float]:
            seen_sets.append(set(xs))
            return [0.42] * len(ys)

        tie_res = eval_controls.replay_nested_selection({"a": x10, "b": x10}, y10, fold10, fold10, _spy_oof)
        self.assertEqual(tie_res["pooled"]["choices"], "a,a,a,a,a")
        self.assertEqual(tie_res["same"]["nested"], 0.5)
        self.assertEqual(len(seen_sets), 12)
        for k in range(5):
            for seen in seen_sets[2 * k : 2 * k + 2]:
                self.assertEqual(seen, set(x10) - {2 * k, 2 * k + 1})

        # Held-out fold label flip cannot change that fold's selected candidate
        inv_cands = {"a": [0, 1] * 5, "b": [1, 0] * 5}
        base_r = eval_controls.replay_nested_selection(inv_cands, y10, fold10, fold10, lambda x, yy, ff: x)
        for k in range(5):
            y_alt = list(y10)
            y_alt[2 * k : 2 * k + 2] = [1, 0]
            alt_r = eval_controls.replay_nested_selection(inv_cands, y_alt, fold10, fold10, lambda x, yy, ff: x)
            for mode in ("pooled", "same"):
                self.assertEqual(base_r[mode]["choices"].split(",")[k], alt_r[mode]["choices"].split(",")[k])

        # QoL_Stress reproduce.py --replay-selection attaches nested selection replay
        r_qol = self._run_py(QOL_REPRO_SCRIPT, "--n-refits", "5", "--replay-selection")
        self.assertEqual(r_qol.returncode, 0, r_qol.stderr)
        qol_doc = json.loads(r_qol.stdout)
        self.assertIn("selection_replay", qol_doc)
        self.assertIn("pooled", qol_doc["selection_replay"])
        self.assertIn("same", qol_doc["selection_replay"])
        self.assertIn("nested", qol_doc["selection_replay"]["pooled"])

    # --- 4. seal_split dimensions, warnings, root_hash stability, and init_lab metadata ---
    def test_seal_split_dimensions_warnings_and_generalization_target(self) -> None:
        split_csv = self.tmp / "split.csv"
        split_csv.write_text(
            "sample_id,subject_id,split\n"
            "1,A,train\n"
            "2,B,train\n"
            "3,C,test\n"
            "4,A,test\n",
            encoding="utf-8",
        )
        m_id = self.tmp / "id.json"
        r_id = self._run_py(SEAL_SPLIT_SCRIPT, "seal", split_csv, "--id-col", "sample_id", "--out", m_id)
        self.assertEqual(r_id.returncode, 0, r_id.stderr)
        d_id = json.loads(r_id.stdout)
        self.assertEqual(d_id["status"], "SEALED")
        self.assertIn("sample_id_disjointness", d_id["checked_dimensions"])
        self.assertIn("group_disjointness", d_id["skipped_checks"])
        self.assertTrue(any("UNCHECKED_POTENTIAL_GROUP_COLS" in w and "subject_id" in w for w in d_id["warnings"]))

        # Verify root_hash matches pre-v2.3.0 config schema (no generalization_target injected when omitted)
        legacy_cfg = {
            "split_col": "split",
            "fold_col": "",
            "ordered_folds": False,
            "id_col": "sample_id",
            "group_col": "",
            "time_col": "",
            "label_col": "",
            "train_name": "train",
            "val_name": "val",
            "test_name": "test",
        }
        expected_rh = _anchor.compute_split_root_hash(
            seal_split.sha256_file(split_csv), split_csv.stat().st_size, legacy_cfg
        )
        self.assertEqual(d_id["root_hash"], expected_rh)

        # verify also echoes checked_dimensions and skipped_checks
        r_ver = self._run_py(SEAL_SPLIT_SCRIPT, "verify", "--manifest", m_id)
        self.assertEqual(r_ver.returncode, 0, r_ver.stderr)
        d_ver = json.loads(r_ver.stdout)
        self.assertIn("group_disjointness", d_ver["skipped_checks"])
        self.assertTrue(any("UNCHECKED_POTENTIAL_GROUP_COLS" in w for w in d_ver.get("warnings", [])))

        # Declaring --generalization-target new_subject without --group-col fails
        r_need_grp = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", split_csv, "--id-col", "sample_id",
            "--generalization-target", "new_subject", "--out", self.tmp / "need_grp.json",
        )
        self.assertEqual(r_need_grp.returncode, 1)
        self.assertIn("MISSING_GROUP_COL_FOR_TARGET", r_need_grp.stderr)

        # Adding --group-col subject_id catches GROUP_LEAKAGE
        r_leak = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", split_csv, "--id-col", "sample_id", "--group-col", "subject_id",
            "--generalization-target", "new_subject", "--out", self.tmp / "leak.json",
        )
        self.assertEqual(r_leak.returncode, 1)
        self.assertIn("GROUP_LEAKAGE", r_leak.stderr)

        # Declaring --generalization-target future_time without --time-col fails
        r_need_t = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", split_csv, "--id-col", "sample_id",
            "--generalization-target", "future_time", "--out", self.tmp / "need_t.json",
        )
        self.assertEqual(r_need_t.returncode, 1)
        self.assertIn("MISSING_TIME_COL_FOR_TARGET", r_need_t.stderr)

        # init_lab.py writes lab_metadata.json and CRYSTAL_stage0.md with generalization target
        lab = self.tmp / "new_emp_lab"
        r_init = self._run_py(
            INIT_LAB_SCRIPT, lab, "--track", "empirical",
            "--title", "EEG Trial", "--generalization-target", "new_subject",
        )
        self.assertEqual(r_init.returncode, 0, r_init.stderr)
        meta = json.loads((lab / "lab_metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["schema"], "pulse-forge.lab-meta.v1")
        self.assertEqual(meta["generalization_target"], "new_subject")
        crystal_txt = (lab / "CRYSTAL_stage0.md").read_text(encoding="utf-8")
        self.assertIn("new_subject", crystal_txt)
        self.assertIn("Candidate Search & Holdout Access Plan", crystal_txt)

    # --- 5. invoke_research seal_check status & audit_verdict selection_audit guard ---
    def test_invoke_seal_status_and_selection_audit_closure(self) -> None:
        lab = self.tmp / "sess_lab"
        lab.mkdir()
        crystal = self.tmp / "CRYSTAL.md"
        crystal.write_text("# Demo\n", encoding="utf-8")
        stub = _make_stub_codex(self.tmp)

        # Without --sealed-manifest: explicit SKIPPED recorded & surfaced in pulse_status
        r_skip = self._run_py(
            INVOKE_SCRIPT, "--backend", "codex", "--role", "spark", "--tag", "S_SKIP",
            "--lab-root", lab, "--crystal-files", crystal,
            "--prompt", "Check this crystal.", "--backend-bin", stub,
        )
        self.assertEqual(r_skip.returncode, 0, r_skip.stderr)
        self.assertIn("PULSEFORGE_SEAL_CHECK=SKIPPED", r_skip.stdout)
        spark_dirs = list((lab / "_sparks").glob("spark_*_S_SKIP"))
        self.assertEqual(len(spark_dirs), 1)
        m_skip = json.loads((spark_dirs[0] / "logs" / "session_S_SKIP.json").read_text(encoding="utf-8"))
        self.assertEqual(m_skip["preflight_seal_check"], "SKIPPED")
        self.assertEqual(m_skip["postflight_seal_check"], "SKIPPED")
        self.assertEqual(m_skip["visible_inputs"]["crystal_files"], ["CRYSTAL.md"])

        # With --sealed-manifest: explicit VERIFIED recorded
        oracle = lab / "oracle"
        oracle.mkdir()
        (oracle / "case.txt").write_text("ok\n", encoding="utf-8")
        seal_m = lab / "manifests" / "oracle.json"
        self.assertEqual(self._run_py(SEAL_ORACLE_SCRIPT, "seal", oracle, "--out", seal_m).returncode, 0)
        rh = json.loads(seal_m.read_text(encoding="utf-8"))["root_hash"]

        r_ver = self._run_py(
            INVOKE_SCRIPT, "--backend", "codex", "--role", "solver", "--tag", "S_VER",
            "--lab-root", lab, "--sealed-manifest", seal_m,
            "--prompt", "Solve task.", "--backend-bin", stub,
        )
        self.assertEqual(r_ver.returncode, 0, r_ver.stderr)
        self.assertIn("PULSEFORGE_SEAL_CHECK=VERIFIED", r_ver.stdout)
        m_ver = json.loads((lab / "logs" / "session_S_VER.json").read_text(encoding="utf-8"))
        self.assertEqual(m_ver["preflight_seal_check"], "VERIFIED")
        self.assertEqual(m_ver["postflight_seal_check"], "VERIFIED")

        st = json.loads(self._run_py(PULSE_STATUS_SCRIPT, lab, "--json").stdout)
        by_tag = {s["tag"]: s for s in st["sessions"]}
        self.assertEqual(by_tag["S_SKIP"]["preflight_seal_check"], "SKIPPED")
        self.assertEqual(by_tag["S_SKIP"]["postflight_seal_check"], "SKIPPED")
        self.assertEqual(by_tag["S_VER"]["preflight_seal_check"], "VERIFIED")
        self.assertEqual(by_tag["S_VER"]["postflight_seal_check"], "VERIFIED")

        # audit_verdict selection_audit guard on repeated final_holdout access
        metrics_f = lab / "metrics.json"
        metrics_f.write_text(json.dumps({"auroc": 0.8}), encoding="utf-8")
        verdict = {
            "schema": "pulse-forge.audit-verdict.v1",
            "tag": "SEL_CHK",
            "track": "empirical",
            "round": 1,
            "created_at_utc": "2026-12-23T00:00:00Z",
            "light": "GREEN",
            "evidence_level": "L3",
            "summary": "Check holdout reuse guard.",
            "seal_verified": True,
            "blocking_issues": [],
            "verified_claims": ["Candidate AUROC = 0.80"],
            "next_actions": [],
            "manifest_root_hashes": {"oracle.json": rh},
            "evidence_files": ["metrics.json"],
            "selection_audit": {
                "candidate_count": 300,
                "selection_method": "grid_search",
                "evaluation_split_role": "final_holdout",
                "holdout_access_count": 3,
                "equal_budget_baseline": False,
            },
        }
        vp = lab / "audit_verdict_sel.json"
        vp.write_text(json.dumps(verdict), encoding="utf-8")
        r_val = self._run_py(AUDIT_VERDICT_SCRIPT, "validate", vp)
        self.assertEqual(r_val.returncode, 0, r_val.stderr)
        self.assertIn("REPEATED_FINAL_HOLDOUT_ACCESS", json.loads(r_val.stdout)["warnings"])

        r_block = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_block.returncode, 1)
        d_block = json.loads(r_block.stderr)
        self.assertEqual(d_block["closure_decision"], "STALE")
        self.assertTrue(any("REPEATED_HOLDOUT_ACCESS_EXCEEDS_DECLARED_LEVEL" in r for r in d_block["reasons"]))

        # Capping evidence_level at L2 allows strict closure
        verdict["evidence_level"] = "L2"
        vp.write_text(json.dumps(verdict), encoding="utf-8")
        r_l2 = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_l2.returncode, 0, r_l2.stderr)

        # Single final_holdout access keeps L3 allowed
        verdict["evidence_level"] = "L3"
        verdict["selection_audit"]["holdout_access_count"] = 1
        vp.write_text(json.dumps(verdict), encoding="utf-8")
        r_l3 = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_l3.returncode, 0, r_l3.stderr)


if __name__ == "__main__":
    unittest.main()
