#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency regression tests for PulseForge v2.2 features and hardened checks."""

from __future__ import annotations

import csv
from fractions import Fraction
import http.server
from itertools import combinations
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "pulse-forge" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import preflight  # noqa: E402

PREFLIGHT_SCRIPT = SCRIPTS_DIR / "preflight.py"
SEAL_ORACLE_SCRIPT = SCRIPTS_DIR / "seal_oracle.py"
SEAL_SPLIT_SCRIPT = SCRIPTS_DIR / "seal_split.py"
EVAL_CONTROLS_SCRIPT = SCRIPTS_DIR / "eval_controls.py"
AUDIT_VERDICT_SCRIPT = SCRIPTS_DIR / "audit_verdict.py"
PULSE_STATUS_SCRIPT = SCRIPTS_DIR / "pulse_status.py"
VERIFY_LEAN_SCRIPT = SCRIPTS_DIR / "verify_lean.py"
INVOKE_SCRIPT = SCRIPTS_DIR / "invoke_research.py"


def _dump_csv(path: pathlib.Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _between_rows(n: int = 6, positives: int = 3) -> list[dict[str, object]]:
    return [
        {"id": f"{i}-{k}", "group": i, "label": int(i < positives), "fold": i % 3}
        for i in range(n)
        for k in range(20)
    ]


def _paired_rows(n: int = 6) -> list[dict[str, object]]:
    return [
        {"id": f"{g}-{s}-{k}", "group": g, "label": s, "order": 2 * s + 1, "block": s + 10, "fold": g % 3}
        for g in range(n)
        for s in (0, 1)
        for k in range(2)
    ]


def _win_rows(start: str = "4", source: str = "A") -> list[dict[str, object]]:
    return [
        {"window_id": 0, "recording": "A", "split": "train", "start": "2", "end": "6"},
        {"window_id": 1, "recording": source, "split": "test", "start": start, "end": "8"},
    ]


class PulseForgeV22Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="pf_v22_")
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

    def _find_real_lean(self) -> str:
        found = shutil.which("lean")
        if found:
            return found
        for cand in (
            pathlib.Path.home() / ".elan" / "bin" / "lean.exe",
            pathlib.Path.home() / ".elan" / "bin" / "lean",
        ):
            if cand.is_file():
                return str(cand)
        return ""

    # --- 1. preflight.py (all 17 design/window invariants + CLI --demo) ---
    def test_preflight_design_and_window_checks(self) -> None:
        res = preflight.inspect(_between_rows(), mode="between", id_col="id", group_col="group", fold_col="fold")
        self.assertEqual(res["schema"], "pulse-forge.preflight.v1")
        self.assertEqual(res["label_configurations"], 20)
        self.assertEqual(res["exact_two_sided_fixed_score_p_lower_bound"]["decimal"], 0.1)
        self.assertTrue(res["p_below_alpha_ruled_out_by_count"])

        self.assertFalse(
            preflight.inspect(_between_rows(8, 4), mode="between", id_col="id", group_col="group")[
                "p_below_alpha_ruled_out_by_count"
            ]
        )

        for n in range(2, 10):
            for k in range(1, n):
                r = preflight.inspect(_between_rows(n, k), mode="between", id_col="id", group_col="group")
                labeled = list(combinations(range(n), k))
                self.assertEqual(r["label_configurations"], len(labeled))
                f = r["exact_two_sided_fixed_score_p_lower_bound"]
                bound = Fraction(f["numerator"], f["denominator"])
                actual = Fraction(2, len(labeled))
                self.assertLessEqual(bound, actual)
                if n == 2 * k:
                    self.assertEqual(bound, actual)

        with self.assertRaises(ValueError):
            preflight.inspect(_paired_rows(), mode="between", id_col="id", group_col="group")

        pr = preflight.inspect(
            _paired_rows(), mode="paired", id_col="id", group_col="group", block_col="block", probe=["order"], fold_col="fold"
        )
        self.assertEqual(pr["label_configurations"], 64)
        self.assertEqual(pr["probes"]["order"]["pure_levels"], 2)
        self.assertEqual(pr["probes"]["order"]["levels_repeated_across_units"], 2)

        with self.assertRaises(ValueError):
            preflight.inspect(_paired_rows()[:-2], mode="paired", id_col="id", group_col="group", block_col="block")

        mixed = _paired_rows()
        mixed[0]["label"] = 1
        with self.assertRaises(ValueError):
            preflight.inspect(mixed, mode="paired", id_col="id", group_col="group", block_col="block")

        dup = _paired_rows()
        with self.assertRaises(ValueError):
            preflight.inspect(dup + dup[:1], mode="paired", id_col="id", group_col="group", block_col="block")

        blank_fold = _paired_rows()
        blank_fold[0]["fold"] = " "
        with self.assertRaises(ValueError):
            preflight.inspect(blank_fold, mode="paired", id_col="id", group_col="group", block_col="block", fold_col="fold")

        shared = _paired_rows()
        shared[0]["fold"] = 1
        with self.assertRaises(ValueError):
            preflight.inspect(shared, mode="paired", id_col="id", group_col="group", block_col="block", fold_col="fold")

        empty_u = _paired_rows()
        empty_u[0]["group"] = None
        with self.assertRaises(ValueError):
            preflight.inspect(empty_u, mode="paired", id_col="id", group_col="group", block_col="block")

        ov = preflight.inspect_windows(_win_rows())
        self.assertEqual(ov["status"], "STOP")
        self.assertEqual(ov["first_violations"][0]["boundary_gap"], "-2")
        self.assertEqual(preflight.inspect_windows(_win_rows("6"))["status"], "STRUCTURE_OK")
        self.assertEqual(preflight.inspect_windows(_win_rows(source="B"))["status"], "NO_SHARED_SOURCE")
        self.assertEqual(preflight.inspect_windows(_win_rows("6.2"), gap=".2")["violations"], 0)
        self.assertEqual(preflight.inspect_windows(_win_rows("6.2"), gap=".201")["violations"], 1)

        for bad_start in ("8", "10", "", "1x", "NaN", "-Inf"):
            with self.assertRaises(ValueError):
                preflight.inspect_windows(_win_rows(bad_start))

        multi = _win_rows("7")
        multi.append({"window_id": 2, "recording": "A", "split": "val", "start": "6", "end": "7.5"})
        self.assertEqual(preflight.inspect_windows(multi)["violations"], 1)

        demo_res = self._run_py(PREFLIGHT_SCRIPT, "--demo")
        self.assertEqual(demo_res.returncode, 0, demo_res.stderr)
        demo_doc = json.loads(demo_res.stdout)
        self.assertEqual(demo_doc["status"], "REVIEW")
        self.assertTrue(demo_doc["p_below_alpha_ruled_out_by_count"])

    # --- 2. seal_split.py interval overlap, source grouping, and embargo ---
    def test_seal_split_intervals_and_embargo(self) -> None:
        touch_csv = self.tmp / "win_touch.csv"
        _dump_csv(
            touch_csv,
            [
                {"window_id": "w0", "rec": "R1", "split": "train", "start": 0, "end": 4},
                {"window_id": "w1", "rec": "R1", "split": "train", "start": 2, "end": 6},
                {"window_id": "w2", "rec": "R1", "split": "test", "start": 6, "end": 10},
                {"window_id": "w3", "rec": "R2", "split": "train", "start": 10, "end": 14},
                {"window_id": "w4", "rec": "R2", "split": "test", "start": 14, "end": 18},
            ],
        )
        m_touch = self.tmp / "m_touch.json"
        r_ok = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", touch_csv, "--out", m_touch,
            "--id-col", "window_id", "--split-col", "split",
            "--time-col", "start", "--time-end-col", "end", "--time-source-col", "rec",
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertEqual(self._run_py(SEAL_SPLIT_SCRIPT, "verify", "--manifest", m_touch).returncode, 0)

        # Embargo=1.0 rejects touching windows (gap=0 < 1)
        r_emb = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", touch_csv, "--out", self.tmp / "m_emb.json",
            "--id-col", "window_id", "--split-col", "split",
            "--time-col", "start", "--time-end-col", "end", "--time-source-col", "rec", "--embargo", "1.0",
        )
        self.assertEqual(r_emb.returncode, 1)
        self.assertIn("TIME_LEAKAGE", r_emb.stderr)

        # Overlapping windows [2, 6) vs [4, 8) inside same recording must fail
        ov_csv = self.tmp / "win_ov.csv"
        _dump_csv(
            ov_csv,
            [
                {"window_id": "w0", "rec": "R1", "split": "train", "start": 0, "end": 4},
                {"window_id": "w1", "rec": "R1", "split": "train", "start": 2, "end": 6},
                {"window_id": "w2", "rec": "R1", "split": "test", "start": 4, "end": 8},
            ],
        )
        r_ov = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", ov_csv, "--out", self.tmp / "m_ov.json",
            "--id-col", "window_id", "--split-col", "split",
            "--time-col", "start", "--time-end-col", "end", "--time-source-col", "rec",
        )
        self.assertEqual(r_ov.returncode, 1)
        self.assertIn("TIME_LEAKAGE", r_ov.stderr)

        # Unordered multi-fold CV with overlapping windows across folds must fail
        mf_ov = self.tmp / "mf_ov.csv"
        _dump_csv(
            mf_ov,
            [
                {"window_id": "w0", "rec": "R1", "fold": 0, "start": 0, "end": 5},
                {"window_id": "w1", "rec": "R1", "fold": 1, "start": 3, "end": 8},
            ],
        )
        r_mf = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", mf_ov, "--out", self.tmp / "m_mf.json",
            "--id-col", "window_id", "--fold-col", "fold",
            "--time-col", "start", "--time-end-col", "end", "--time-source-col", "rec",
        )
        self.assertEqual(r_mf.returncode, 1)
        self.assertIn("cross-fold window overlap", r_mf.stderr)

        # Different recordings R1 vs R2 are checked independently
        sep_csv = self.tmp / "win_sep.csv"
        _dump_csv(
            sep_csv,
            [
                {"window_id": "w0", "rec": "R1", "split": "train", "start": 0, "end": 10},
                {"window_id": "w1", "rec": "R2", "split": "test", "start": 0, "end": 10},
            ],
        )
        r_sep = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", sep_csv, "--out", self.tmp / "m_sep.json",
            "--id-col", "window_id", "--split-col", "split",
            "--time-col", "start", "--time-end-col", "end", "--time-source-col", "rec",
        )
        self.assertEqual(r_sep.returncode, 0, r_sep.stderr)

    # --- 3. eval_controls.py permutation safeguards, cross-table strictness, and compare ---
    def test_eval_controls_v22_hardening_and_compare(self) -> None:
        pred = self.tmp / "pred.csv"
        ref = self.tmp / "ref.csv"
        rows = [
            {"id": f"w{i}_{j}", "device": f"d{i}", "fold": i % 3, "y_true": int(i >= 3),
             "y_score": (0.2 if i < 3 else 0.7) + i * 0.01 + 0.001 * j}
            for i in range(6)
            for j in range(20)
        ]
        controls = [{"id": r["id"], "device": r["device"], "fold": r["fold"], "label": r["y_true"]} for r in rows]
        _dump_csv(pred, rows)
        _dump_csv(ref, controls)
        base = [
            "--reference-file", ref, "--id-col", "id", "--pred-fold-col", "fold",
            "--ref-fold-col", "fold", "--prob-bounds", "--n-perms", 499, "--seed", 42,
        ]

        # Omitting --perm-mode with --group-col now defaults to group (whole_group, exact p floor 0.1)
        r_auto = self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", pred, *base, "--group-col", "device")
        self.assertEqual(r_auto.returncode, 0, r_auto.stderr)
        d_auto = json.loads(r_auto.stdout)
        self.assertEqual(d_auto["perm_mode"], "group")
        self.assertEqual(d_auto["perm_granularity"], "whole_group")
        self.assertAlmostEqual(d_auto["exact_p_lower_bound"], 0.1, places=6)
        self.assertFalse(d_auto["p_below_alpha_possible"])
        self.assertIn("EXACT_P_FLOOR_AT_OR_ABOVE_ALPHA", d_auto["warnings"])

        # Degenerate single block per device -> INVALID_DESIGN (exit 1)
        r_deg = self._run_py(
            EVAL_CONTROLS_SCRIPT, "permutation", pred, *base, "--group-col", "device", "--block-col", "device"
        )
        self.assertEqual(r_deg.returncode, 1)
        d_deg = json.loads(r_deg.stderr)
        self.assertEqual(d_deg["status"], "INVALID_DESIGN")
        self.assertIsNone(d_deg["p_two_sided"])
        self.assertEqual(d_deg["movable_units"], 0)

        # Single-sided --ref-group-col must fail
        r_one_side = self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", pred, *base, "--ref-group-col", "device")
        self.assertEqual(r_one_side.returncode, 1)
        self.assertIn("CROSS_TABLE_GROUP_FLAG_MISMATCH", r_one_side.stderr)

        # Renamed group column without --ref-group-col must fail
        _dump_csv(ref, [{"id": r["id"], "instrument": r["device"], "fold": r["fold"], "label": r["label"]} for r in controls])
        r_ren = self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", pred, *base, "--group-col", "device")
        self.assertEqual(r_ren.returncode, 1)
        self.assertIn("CROSS_TABLE_MISSING_REF_GROUP_COL", r_ren.stderr)

        # Explicit mapping passes
        r_map = self._run_py(
            EVAL_CONTROLS_SCRIPT, "permutation", pred, *base, "--group-col", "device", "--ref-group-col", "instrument"
        )
        self.assertEqual(r_map.returncode, 0, r_map.stderr)
        self.assertTrue(json.loads(r_map.stdout)["cross_table"]["checked_group"])

        # Blank folds in both tables must fail
        _dump_csv(pred, [{**r, "fold": ""} for r in rows])
        _dump_csv(ref, [{**r, "fold": ""} for r in controls])
        r_blank = self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", pred, *base, "--group-col", "device")
        self.assertEqual(r_blank.returncode, 1)
        self.assertIn("CROSS_TABLE_EMPTY_FOLD", r_blank.stderr)

        # compare subcommand: multi-factor change + metric direction conflict
        base_p = self.tmp / "cmp_base.csv"
        cand_p = self.tmp / "cmp_cand.csv"
        _dump_csv(
            base_p,
            [
                {"id": "a", "fold": 0, "y_true": 0, "y_score": 0.4},
                {"id": "b", "fold": 0, "y_true": 1, "y_score": 0.6},
                {"id": "c", "fold": 1, "y_true": 0, "y_score": 0.3},
                {"id": "d", "fold": 1, "y_true": 1, "y_score": 0.7},
            ],
        )
        _dump_csv(
            cand_p,
            [
                {"id": "a", "fold": 0, "y_true": 0, "y_score": 0.55},
                {"id": "b", "fold": 0, "y_true": 1, "y_score": 0.85},
                {"id": "c", "fold": 1, "y_true": 0, "y_score": 0.1},
                {"id": "d", "fold": 1, "y_true": 1, "y_score": 0.9},
            ],
        )
        # Base has AUROC=1.0, Macro-F1=1.0; flip one positive score slightly lower to create direction conflict
        _dump_csv(
            base_p,
            [
                {"id": "a", "fold": 0, "y_true": 0, "y_score": 0.45},
                {"id": "b", "fold": 0, "y_true": 1, "y_score": 0.42},
                {"id": "c", "fold": 1, "y_true": 0, "y_score": 0.2},
                {"id": "d", "fold": 1, "y_true": 1, "y_score": 0.8},
            ],
        )
        _dump_csv(
            cand_p,
            [
                {"id": "a", "fold": 0, "y_true": 0, "y_score": 0.55},
                {"id": "b", "fold": 0, "y_true": 1, "y_score": 0.40},
                {"id": "c", "fold": 1, "y_true": 0, "y_score": 0.2},
                {"id": "d", "fold": 1, "y_true": 1, "y_score": 0.8},
            ],
        )
        # Better AUROC with worse thresholded Macro-F1
        _dump_csv(
            base_p,
            [
                {"id": "a", "fold": 0, "y_true": 0, "y_score": 0.45},
                {"id": "b", "fold": 0, "y_true": 1, "y_score": 0.55},
                {"id": "c", "fold": 1, "y_true": 0, "y_score": 0.49},
                {"id": "d", "fold": 1, "y_true": 1, "y_score": 0.46},
            ],
        )
        _dump_csv(
            cand_p,
            [
                {"id": "a", "fold": 0, "y_true": 0, "y_score": 0.52},
                {"id": "b", "fold": 0, "y_true": 1, "y_score": 0.90},
                {"id": "c", "fold": 1, "y_true": 0, "y_score": 0.51},
                {"id": "d", "fold": 1, "y_true": 1, "y_score": 0.80},
            ],
        )
        r_cmp = self._run_py(
            EVAL_CONTROLS_SCRIPT, "compare", cand_p, "--baseline-file", base_p,
            "--id-col", "id", "--fold-col", "fold", "--changed-factors", "eda_rate", "ecg_features",
        )
        self.assertEqual(r_cmp.returncode, 0, r_cmp.stderr)
        cmp_d = json.loads(r_cmp.stdout)
        self.assertEqual(cmp_d["attribution_status"], "CONFOUNDED_MULTI_FACTOR")
        self.assertIn("MULTI_FACTOR_CHANGE_REQUIRES_ABLATION", cmp_d["warnings"])
        self.assertIn("METRIC_DIRECTION_CONFLICT", cmp_d["warnings"])
        self.assertEqual(cmp_d["fold_auroc_wins"], 1)
        self.assertEqual(cmp_d["fold_auroc_ties"], 1)

    # --- 4. Examples reject --n-refits 0 and tampered trial/dup_cluster_id ---
    def test_examples_reject_zero_refits_and_metadata_mismatch(self) -> None:
        copy = self.tmp / "copy"
        dest = copy / "skills" / "pulse-forge" / "scripts"
        dest.mkdir(parents=True)
        for name in ("_anchor.py", "seal_split.py", "eval_controls.py", "audit_verdict.py"):
            shutil.copyfile(SCRIPTS_DIR / name, dest / name)
        for ex, col in (("empirical-smarted", "trial"), ("empirical-qol-stress", "dup_cluster_id")):
            src = REPO_ROOT / "examples" / ex
            folder = copy / "examples" / ex
            folder.mkdir(parents=True)
            for item in src.iterdir():
                if item.is_file() and (item.suffix in (".csv", ".json") or item.name == "reproduce.py"):
                    shutil.copyfile(item, folder / item.name)
            r_zero = self._run_py(folder / "reproduce.py", "--n-refits", 0)
            self.assertNotEqual(r_zero.returncode, 0)
            split_p = folder / "cv_folds.csv"
            with split_p.open(encoding="utf-8-sig", newline="") as f:
                srows = list(csv.DictReader(f))
            srows[0][col] = next(r[col] for r in srows if r[col] != srows[0][col])
            _dump_csv(split_p, srows)
            r_tamper = self._run_py(folder / "reproduce.py", "--n-refits", 5)
            self.assertNotEqual(r_tamper.returncode, 0)
            self.assertIn("MISMATCH", r_tamper.stderr)

    # --- 5. invoke_research.py does not overwrite snapshot on rejected resume or fail on self-copy ---
    def test_invoke_resume_failure_isolation_and_self_copy(self) -> None:
        received: list[str] = []

        class _Echo(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append(payload["messages"][-1]["content"])
                raw = json.dumps({"choices": [{"message": {"role": "assistant", "content": "ok"}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args: object) -> None:
                return

        room = self.tmp / "room"
        src = self.tmp / "CRYSTAL.md"
        local = room / src.name
        src.write_text("version_one", encoding="utf-8")
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Echo)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            opts = [
                "--role", "spark", "--backend", "openai-compat", "--model", "fixture",
                "--api-base", f"http://127.0.0.1:{srv.server_port}/v1",
                "--lab-root", self.tmp / "lab", "--work-dir", room, "--prompt", "Check crystal.",
            ]
            r1 = self._run_py(INVOKE_SCRIPT, *opts, "--tag", "V1", "--crystal-files", src, "--inline-files")
            self.assertEqual(r1.returncode, 0, r1.stderr)
            sid = json.loads((room / "logs" / "session_V1.json").read_text(encoding="utf-8"))["session_id"]

            src.write_text("version_two", encoding="utf-8")
            r_deny = self._run_py(
                INVOKE_SCRIPT, *opts, "--resume-session-id", sid, "--tag", "V2", "--crystal-files", src
            )
            self.assertNotEqual(r_deny.returncode, 0)
            self.assertEqual(len(received), 1)
            self.assertEqual(local.read_text(encoding="utf-8"), "version_one")

            r_same = self._run_py(
                INVOKE_SCRIPT, *opts, "--resume-session-id", sid, "--tag", "V3",
                "--crystal-files", local, "--inline-files",
            )
            self.assertEqual(r_same.returncode, 0, r_same.stderr)
            self.assertEqual(len(received), 2)
            self.assertIn("version_one", received[-1])
        finally:
            srv.shutdown()
            srv.server_close()

    # --- 6. verify_lean.py --expected-signatures blocks weakened theorems ---
    def test_verify_lean_expected_signatures_guard(self) -> None:
        sig_json = self.tmp / "sigs.json"
        sig_json.write_text(
            json.dumps(
                {
                    "schema": "pulse-forge.lean-signatures.v1",
                    "theorems": {"requested": "∀ n : Nat, n + 0 = n"},
                }
            ),
            encoding="utf-8",
        )
        orig = self.tmp / "orig.lean"
        weak = self.tmp / "weak.lean"
        orig.write_text("theorem requested (n : Nat) : n + 0 = n := by rfl\n", encoding="utf-8")
        weak.write_text(
            "theorem requested (n : Nat) (h : n < 0) : n + 0 = n := by\n"
            "  exact False.elim (Nat.not_lt_zero n h)\n",
            encoding="utf-8",
        )

        # Cannot silently skip signature check with --static-only
        r_static = self._run_py(VERIFY_LEAN_SCRIPT, orig, "--static-only", "--expected-signatures", sig_json)
        self.assertEqual(r_static.returncode, 1)
        self.assertIn("SIGNATURE_CHECK_REQUIRES_COMPILER", r_static.stderr)

        # Stub compiler test (always runs on CI)
        stub = self.tmp / "stub_lean_sig.py"
        stub.write_text(
            "import pathlib, sys\n"
            "txt = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
            "if '_PulseForgeSigGuard' in txt:\n"
            "    if '(h : n < 0)' in txt:\n"
            "        print('type mismatch', file=sys.stderr)\n"
            "        sys.exit(1)\n"
            "    sys.exit(0)\n"
            "if '#print axioms requested' in txt:\n"
            "    print(\"'requested' does not depend on any axioms\")\n",
            encoding="utf-8",
        )
        r_ok = self._run_py(VERIFY_LEAN_SCRIPT, orig, "--lean-bin", stub, "--expected-signatures", sig_json)
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertTrue(json.loads(r_ok.stdout)["signature_verified"])

        r_bad = self._run_py(VERIFY_LEAN_SCRIPT, weak, "--lean-bin", stub, "--expected-signatures", sig_json)
        self.assertEqual(r_bad.returncode, 1)
        bad_doc = json.loads(r_bad.stderr)
        self.assertFalse(bad_doc["signature_verified"])
        self.assertIn("SIGNATURE_MISMATCH", str(bad_doc["errors"]))

        # Real Lean compiler check when available locally
        real_lean = self._find_real_lean()
        if real_lean:
            rr_ok = self._run_py(VERIFY_LEAN_SCRIPT, orig, "--lean-bin", real_lean, "--expected-signatures", sig_json)
            self.assertEqual(rr_ok.returncode, 0, rr_ok.stderr)
            self.assertTrue(json.loads(rr_ok.stdout)["signature_verified"])

            rr_bad = self._run_py(VERIFY_LEAN_SCRIPT, weak, "--lean-bin", real_lean, "--expected-signatures", sig_json)
            self.assertEqual(rr_bad.returncode, 1)
            rr_doc = json.loads(rr_bad.stderr)
            self.assertFalse(rr_doc["signature_verified"])
            self.assertIn("type mismatch", str(rr_doc["errors"]).lower())

    # --- 7. pulse_status.py & audit_verdict.py close --strict ---
    def test_status_empty_states_and_strict_close(self) -> None:
        empty = self.tmp / "empty_lab"
        empty.mkdir()
        r_empty = self._run_py(PULSE_STATUS_SCRIPT, empty, "--json")
        self.assertEqual(r_empty.returncode, 0)
        d_empty = json.loads(r_empty.stdout)
        self.assertEqual(d_empty["seal_status"], "NONE")
        self.assertEqual(d_empty["verdict_status"], "NONE")
        self.assertEqual(d_empty["verdict_schema_status"], "NONE")

        r_close_none = self._run_py(AUDIT_VERDICT_SCRIPT, "close", empty, "--strict")
        self.assertEqual(r_close_none.returncode, 1)
        self.assertEqual(json.loads(r_close_none.stderr)["closure_decision"], "NONE")

        # Empty verified_claims GREEN verdict cannot be release_ready
        hollow = {
            "schema": "pulse-forge.audit-verdict.v1",
            "tag": "HOLLOW",
            "track": "empirical",
            "round": 1,
            "created_at_utc": "2026-12-22T00:00:00Z",
            "light": "GREEN",
            "evidence_level": "L5",
            "summary": "Synthetic hollow verdict.",
            "seal_verified": True,
            "blocking_issues": [],
            "verified_claims": [],
            "next_actions": [],
        }
        hp = empty / "audit_verdict_hollow.json"
        hp.write_text(json.dumps(hollow), encoding="utf-8")
        rv_h = json.loads(self._run_py(AUDIT_VERDICT_SCRIPT, "validate", hp).stdout)
        self.assertTrue(rv_h["schema_valid"])
        self.assertFalse(rv_h["release_ready"])
        self.assertEqual(rv_h["closure_decision"], "INCOMPLETE")

        # With verified_claims but no sealed manifest -> close returns INCOMPLETE
        hollow["verified_claims"] = ["Claim verified against real run."]
        hp.write_text(json.dumps(hollow), encoding="utf-8")
        r_inc = self._run_py(AUDIT_VERDICT_SCRIPT, "close", empty, "--strict")
        self.assertEqual(r_inc.returncode, 1)
        self.assertEqual(json.loads(r_inc.stderr)["closure_decision"], "INCOMPLETE")

        # Add valid sealed oracle + evidence file -> READY_TO_CLOSE
        oracle_dir = empty / "oracle"
        oracle_dir.mkdir()
        case_f = oracle_dir / "case.txt"
        case_f.write_text("ok\n", encoding="utf-8")
        m_out = empty / "manifests" / "oracle.json"
        self.assertEqual(self._run_py(SEAL_ORACLE_SCRIPT, "seal", oracle_dir, "--out", m_out).returncode, 0)
        ev_f = empty / "report.txt"
        ev_f.write_text("evidence\n", encoding="utf-8")
        hollow["evidence_files"] = ["report.txt"]
        hp.write_text(json.dumps(hollow), encoding="utf-8")
        r_ready = self._run_py(AUDIT_VERDICT_SCRIPT, "close", empty, "--strict")
        self.assertEqual(r_ready.returncode, 0, r_ready.stderr)
        self.assertEqual(json.loads(r_ready.stdout)["closure_decision"], "READY_TO_CLOSE")

        # Tamper oracle -> close returns STALE
        case_f.write_text("tampered\n", encoding="utf-8")
        r_stale = self._run_py(AUDIT_VERDICT_SCRIPT, "close", empty, "--strict")
        self.assertEqual(r_stale.returncode, 1)
        self.assertEqual(json.loads(r_stale.stderr)["closure_decision"], "STALE")

        # QoL yellow verdict dashboard reports REVISION_REQUIRED (schema PASS)
        r_qol = self._run_py(PULSE_STATUS_SCRIPT, REPO_ROOT / "examples" / "empirical-qol-stress", "--json")
        self.assertEqual(r_qol.returncode, 0)
        d_qol = json.loads(r_qol.stdout)
        self.assertEqual(d_qol["verdict_schema_status"], "PASS")
        self.assertEqual(d_qol["verdict_status"], "REVISION_REQUIRED")

    # --- 8. v2.2.1 regression checks (same-round veto, claim drift, Lean freshness/imports, exact perm, JSON null) ---
    def test_v221_closure_exact_perm_and_compare_edges(self) -> None:
        # 1. Same-round RED beats GREEN regardless of tag alphabetical order; metrics drift -> STALE
        lab = self.tmp / "v221_lab"
        oracle = lab / "oracle"
        oracle.mkdir(parents=True)
        (oracle / "case.txt").write_text("v1\n", encoding="utf-8")
        seal_m = lab / "manifests" / "oracle.json"
        self.assertEqual(self._run_py(SEAL_ORACLE_SCRIPT, "seal", oracle, "--out", seal_m).returncode, 0)
        rh = json.loads(seal_m.read_text(encoding="utf-8"))["root_hash"]

        metrics_f = lab / "metrics.json"
        metrics_f.write_text(json.dumps({"auroc": 0.80}), encoding="utf-8")
        base_v = {
            "schema": "pulse-forge.audit-verdict.v1",
            "tag": "AUDIT_B",
            "track": "empirical",
            "round": 2,
            "created_at_utc": "2026-12-22T02:00:00Z",
            "light": "GREEN",
            "evidence_level": "L2",
            "summary": "Round 2 test",
            "seal_verified": True,
            "blocking_issues": [],
            "verified_claims": ["AUROC for this run was 0.80"],
            "next_actions": [],
            "manifest_root_hashes": {"oracle.json": rh},
        }
        v_main = lab / "audit_verdict_main.json"
        v_main.write_text(json.dumps(base_v), encoding="utf-8")
        # Without evidence_files, strict close returns INCOMPLETE
        r_no_ev = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_no_ev.returncode, 1)
        self.assertEqual(json.loads(r_no_ev.stderr)["closure_decision"], "INCOMPLETE")

        # Add evidence_files -> READY_TO_CLOSE
        base_v["evidence_files"] = ["metrics.json"]
        v_main.write_text(json.dumps(base_v), encoding="utf-8")
        self.assertEqual(self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict").returncode, 0)

        # Mutate metrics.json from 0.80 -> 0.51 -> STALE in both close and pulse_status
        metrics_f.write_text(json.dumps({"auroc": 0.51}), encoding="utf-8")
        r_drift = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_drift.returncode, 1)
        self.assertEqual(json.loads(r_drift.stderr)["closure_decision"], "STALE")
        r_st_drift = json.loads(self._run_py(PULSE_STATUS_SCRIPT, lab, "--json").stdout)
        self.assertEqual(r_st_drift["verdict_status"], "STALE")
        metrics_f.write_text(json.dumps({"auroc": 0.80}), encoding="utf-8")

        # Same-round RED with earlier tag AUDIT_A must veto GREEN AUDIT_B
        v_red = lab / "audit_verdict_second.json"
        red_doc = {
            **base_v,
            "tag": "AUDIT_A",
            "light": "RED",
            "verified_claims": [],
            "blocking_issues": [
                {
                    "id": "D1",
                    "severity": "P0",
                    "title": "Bad unit",
                    "location": "metrics.json",
                    "repro_cmd": "check",
                    "evidence": "counterexample",
                    "status": "OPEN",
                }
            ],
        }
        v_red.write_text(json.dumps(red_doc), encoding="utf-8")
        r_veto = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_veto.returncode, 1)
        self.assertEqual(json.loads(r_veto.stderr)["closure_decision"], "VETOED")
        self.assertEqual(json.loads(self._run_py(PULSE_STATUS_SCRIPT, lab, "--json").stdout)["verdict_status"], "VETOED")

        # 2. Lean comment-only contract rejected + top-level import ordering
        lean_f = self.tmp / "ord.lean"
        lean_f.write_text("theorem requested (n : Nat) : n + 0 = n := by rfl\n", encoding="utf-8")
        comment_contract = self.tmp / "comment_only.lean"
        comment_contract.write_text("-- only a comment\n", encoding="utf-8")
        lean_stub = self.tmp / "stub_lean_v221.py"
        lean_stub.write_text(
            "import pathlib, sys\n"
            "txt = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
            "if 'import Std' in txt:\n"
            "    first_code = next(ln.strip() for ln in txt.splitlines() if ln.strip() and not ln.strip().startswith('--'))\n"
            "    if not first_code.startswith('import '):\n"
            "        print('import must be at beginning of file', file=sys.stderr)\n"
            "        sys.exit(1)\n"
            "if '#print axioms requested' in txt:\n"
            "    print(\"'requested' does not depend on any axioms\")\n",
            encoding="utf-8",
        )
        r_cmt = self._run_py(VERIFY_LEAN_SCRIPT, lean_f, "--lean-bin", lean_stub, "--expected-signatures", comment_contract)
        self.assertEqual(r_cmt.returncode, 1)
        self.assertFalse(json.loads(r_cmt.stderr)["signature_verified"])

        sig_imp = self.tmp / "sig_std.json"
        sig_imp.write_text(
            json.dumps({"theorems": {"requested": "∀ n : Nat, n + 0 = n"}, "imports": ["Std"]}),
            encoding="utf-8",
        )
        r_imp = self._run_py(VERIFY_LEAN_SCRIPT, lean_f, "--lean-bin", lean_stub, "--expected-signatures", sig_imp)
        self.assertEqual(r_imp.returncode, 0, r_imp.stderr)
        d_imp = json.loads(r_imp.stdout)
        self.assertTrue(d_imp["signature_verified"])
        self.assertIn(str(lean_f.resolve()), d_imp["target_file_hashes"])

        # Real Lean check for top-level import Std and formal stale report rejection
        real_lean = self._find_real_lean()
        if real_lean:
            r_real_imp = self._run_py(VERIFY_LEAN_SCRIPT, lean_f, "--lean-bin", real_lean, "--expected-signatures", sig_imp)
            self.assertEqual(r_real_imp.returncode, 0, r_real_imp.stderr)

        # 3. Exact permutation for 5 pairs (0.0625 regardless of seed), 5 pairs + 1 fixed (1/32), QoL non-zero floor + exact DP
        five_p = self.tmp / "five_pairs.csv"
        _dump_csv(
            five_p,
            [{"id": 2 * i + j, "group": i, "trial": "AB"[j], "y_true": j, "y_score": 0.2 + 0.6 * j}
             for i in range(5) for j in (0, 1)],
        )
        r_5p = self._run_py(
            EVAL_CONTROLS_SCRIPT, "permutation", five_p, "--group-col", "group", "--block-col", "trial",
            "--n-perms", 200, "--seed", 19,
        )
        self.assertEqual(r_5p.returncode, 0, r_5p.stderr)
        d_5p = json.loads(r_5p.stdout)
        self.assertEqual(d_5p["p_method"], "exact_enumerated")
        self.assertAlmostEqual(d_5p["p_two_sided"], 0.0625, places=8)
        self.assertEqual(d_5p["status"], "NOT_SIGNIFICANT")

        five_fixed = self.tmp / "five_fixed.csv"
        _dump_csv(
            five_fixed,
            [{"id": 2 * i + j, "group": i, "trial": "AB"[j], "y_true": j, "y_score": 0.2 + 0.6 * j}
             for i in range(5) for j in (0, 1)]
            + [{"id": 10, "group": 5, "trial": "A", "y_true": 0, "y_score": 0.2}],
        )
        r_5f = self._run_py(
            EVAL_CONTROLS_SCRIPT, "permutation", five_fixed, "--group-col", "group", "--block-col", "trial", "--n-perms", 200
        )
        self.assertEqual(r_5f.returncode, 0, r_5f.stderr)
        d_5f = json.loads(r_5f.stdout)
        self.assertAlmostEqual(d_5f["exact_p_lower_bound"], 0.03125, places=8)
        self.assertTrue(d_5f["p_below_alpha_possible"])
        self.assertAlmostEqual(d_5f["p_two_sided"], 0.03125, places=8)

        r_qol_p = self._run_py(
            EVAL_CONTROLS_SCRIPT, "permutation", REPO_ROOT / "examples" / "empirical-qol-stress" / "oof_preds_primary.csv",
            "--group-col", "subject_id", "--n-perms", 200,
        )
        self.assertEqual(r_qol_p.returncode, 0, r_qol_p.stderr)
        d_qol_p = json.loads(r_qol_p.stdout)
        self.assertGreater(d_qol_p["exact_p_lower_bound"], 0.0)
        self.assertEqual(d_qol_p["p_method"], "exact_paired_dp")
        self.assertAlmostEqual(d_qol_p["p_two_sided"], 0.000681629397, places=9)

        # 4. JSON null ID/fold rejected; all-single-class-folds warns; paired ranking summary populated
        null_j = self.tmp / "null_id.json"
        null_j.write_text(
            json.dumps([
                {"id": None, "subject_id": 0, "fold": 0, "y_true": 0, "y_score": 0.2},
                {"id": 1, "subject_id": 0, "fold": 0, "y_true": 1, "y_score": 0.8},
            ]),
            encoding="utf-8",
        )
        self.assertEqual(
            self._run_py(EVAL_CONTROLS_SCRIPT, "compare", null_j, "--baseline-file", null_j, "--id-col", "id").returncode,
            1,
        )
        sc_j = self.tmp / "single_class_folds.json"
        sc_j.write_text(
            json.dumps([
                {"id": 0, "subject_id": 0, "fold": 0, "y_true": 0, "y_score": 0.2},
                {"id": 1, "subject_id": 1, "fold": 0, "y_true": 0, "y_score": 0.3},
                {"id": 2, "subject_id": 2, "fold": 1, "y_true": 1, "y_score": 0.8},
                {"id": 3, "subject_id": 3, "fold": 1, "y_true": 1, "y_score": 0.9},
            ]),
            encoding="utf-8",
        )
        d_sc = json.loads(
            self._run_py(EVAL_CONTROLS_SCRIPT, "compare", sc_j, "--baseline-file", sc_j, "--id-col", "id", "--fold-col", "fold").stdout
        )
        self.assertIn("NO_VALID_WITHIN_FOLD_AUROC", d_sc["warnings"])

    # --- 9. v2.2.2 hardened claim bindings, multi-reviewer scope, declared Lean reports, and exact perm bounds ---
    def test_v222_bindings_scope_lean_and_exact_modes(self) -> None:
        lab = self.tmp / "v222_lab"
        oracle = lab / "oracle"
        oracle.mkdir(parents=True)
        (oracle / "prompt.txt").write_text("paired benchmark\n", encoding="utf-8")
        seal_m = lab / "manifests" / "oracle.json"
        self.assertEqual(self._run_py(SEAL_ORACLE_SCRIPT, "seal", oracle, "--out", seal_m).returncode, 0)
        rh = json.loads(seal_m.read_text(encoding="utf-8"))["root_hash"]

        metrics_f = lab / "metrics.json"
        v_a = lab / "audit_verdict_A.json"
        v_b = lab / "audit_verdict_B.json"
        base = {
            "schema": "pulse-forge.audit-verdict.v1",
            "tag": "A",
            "track": "empirical",
            "round": 2,
            "created_at_utc": "2026-12-22T03:00:00Z",
            "light": "GREEN",
            "evidence_level": "L2",
            "summary": "Dataset only",
            "seal_verified": True,
            "blocking_issues": [],
            "next_actions": [],
            "verified_claims": ["Candidate AUROC = 0.80"],
            "manifest_root_hashes": {"oracle.json": rh},
            "evidence_files": ["metrics.json"],
        }

        def _close(*extra: str) -> subprocess.CompletedProcess[str]:
            return self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict", *extra)

        def _claim(payload: object, claim: str, bindings: list[dict[str, object]] | None = None, raw: str | None = None) -> subprocess.CompletedProcess[str]:
            if raw is None:
                metrics_f.write_text(json.dumps(payload), encoding="utf-8")
            else:
                metrics_f.write_text(raw, encoding="utf-8")
            doc = dict(base, verified_claims=[claim])
            if bindings is not None:
                doc["claim_bindings"] = bindings
            v_a.write_text(json.dumps(doc), encoding="utf-8")
            return _close()

        # C02: other model same value cannot validate candidate
        r_c02 = _claim({"baseline": {"auroc": 0.8}, "candidate": {"auroc": 0.51}}, "Candidate AUROC = 0.80")
        self.assertEqual(r_c02.returncode, 1)
        self.assertEqual(json.loads(r_c02.stderr)["closure_decision"], "STALE")

        # C03: swapped metric values caught
        r_c03 = _claim({"auroc": 0.65, "accuracy": 0.8}, "AUROC = 0.80, accuracy = 0.65")
        self.assertEqual(r_c03.returncode, 1)
        self.assertEqual(json.loads(r_c03.stderr)["closure_decision"], "STALE")

        # C05: missing field, empty object, truncated JSON -> INCOMPLETE
        for pl, raw in (({"macro_f1": 0.8}, None), ({}, None), (None, '{"auroc":')):
            r_c05 = _claim(pl, "Candidate AUROC = 0.80", raw=raw)
            self.assertEqual(r_c05.returncode, 1)
            self.assertEqual(json.loads(r_c05.stderr)["closure_decision"], "INCOMPLETE")

        # C06: percent & scientific notation pass with complete binding
        r_pct = _claim(
            {"accuracy": 0.8},
            "Accuracy = 80%",
            [{"file": "metrics.json", "field": "accuracy", "expected": 0.8}],
        )
        self.assertEqual(r_pct.returncode, 0, r_pct.stderr)
        r_sci = _claim(
            {"perm_p": 0.00068163},
            "perm_p = 6.8163e-4",
            [{"file": "metrics.json", "field": "perm_p", "expected": 0.00068163}],
        )
        self.assertEqual(r_sci.returncode, 0, r_sci.stderr)

        # C07: explicit path binding prevents false positives from unrelated same-named leaves
        r_mean = _claim(
            {"one_run": {"auroc": 0.677515}, "nested": {"mean": 0.644142}},
            "Nested mean AUROC 0.6441",
            [{"file": "metrics.json", "field": "nested.mean", "expected": 0.644142}],
        )
        self.assertEqual(r_mean.returncode, 0, r_mean.stderr)
        r_coll = _claim(
            {"seed42": {"nested": 0.677515}, "observed_pooled": {"nested": {"mean": 0.644142}}},
            "observed_pooled.nested.mean = 0.644142",
            [{"file": "metrics.json", "field": "observed_pooled.nested.mean", "expected": 0.644142}],
        )
        self.assertEqual(r_coll.returncode, 0, r_coll.stderr)

        # C08: partial binding and non-numeric tol fail schema cleanly
        r_part = _claim({"auroc": 0.51}, "Candidate score", [{"file": "metrics.json", "field": "auroc"}])
        self.assertEqual(r_part.returncode, 1)
        self.assertEqual(json.loads(r_part.stderr)["closure_decision"], "INVALID_VERDICT")
        r_tol = _claim(
            {"auroc": 0.51},
            "Candidate score",
            [{"file": "metrics.json", "field": "auroc", "expected": 0.8, "tol": "0.2%"}],
        )
        self.assertEqual(r_tol.returncode, 1)
        self.assertEqual(json.loads(r_tol.stderr)["closure_decision"], "INVALID_VERDICT")

        # R02: filtered --tag A must still reflect same-round RED under tag B
        metrics_f.write_text(json.dumps({"auroc": 0.8}), encoding="utf-8")
        v_a.write_text(json.dumps(base), encoding="utf-8")
        issue = {
            "id": "D1", "severity": "P0", "title": "Wrong unit", "location": "metrics.json",
            "repro_cmd": "check", "evidence": "counterexample", "status": "OPEN",
        }
        v_b.write_text(json.dumps(dict(base, tag="B", light="RED", blocking_issues=[issue], verified_claims=[])), encoding="utf-8")
        r_filt = _close("--tag", "A")
        self.assertEqual(r_filt.returncode, 1)
        d_filt = json.loads(r_filt.stderr)
        self.assertEqual(d_filt["closure_scope"], "filtered")
        self.assertEqual(d_filt["filtered_closure_decision"], "READY_TO_CLOSE")
        self.assertEqual(d_filt["global_closure_decision"], "VETOED")
        self.assertFalse(d_filt["release_ready"])

        # R03: two GREEN reviewers choose lowest evidence_level regardless of tag ordering
        scopes = []
        for tag_a, tag_b in (("A", "Z"), ("Z", "A")):
            v_a.write_text(json.dumps(dict(base, tag=tag_a, evidence_level="L2", summary="Dataset only")), encoding="utf-8")
            v_b.write_text(json.dumps(dict(base, tag=tag_b, evidence_level="L5", summary="All sites", verified_claims=["Replication"])), encoding="utf-8")
            r_r3 = _close()
            self.assertEqual(r_r3.returncode, 0, r_r3.stderr)
            d_r3 = json.loads(r_r3.stdout)
            self.assertTrue(d_r3["evidence_level_conflict"])
            scopes.append((d_r3["closure_decision"], d_r3["evidence_level"], d_r3["allowed_scope"]))
        self.assertEqual(scopes[0], scopes[1])
        self.assertEqual(scopes[0], ("READY_TO_CLOSE", "L2", "Dataset only"))
        v_b.unlink()

        # L02-L05 synthetic Lean reports: declared vs unrelated vs legacy-no-hash vs partial signatures
        import hashlib as _hl
        model_f = lab / "Model.lean"
        model_f.write_text("theorem first : True := by trivial\ntheorem second : True := by trivial\n", encoding="utf-8")
        model_sha = _hl.sha256(model_f.read_bytes()).hexdigest()
        other_f = lab / "Other.lean"
        other_f.write_text("theorem other : True := by trivial\n", encoding="utf-8")
        other_sha = _hl.sha256(other_f.read_bytes()).hexdigest()
        contract_f = lab / "goal.json"
        contract_f.write_text(json.dumps({"theorems": {"first": "True", "second": "True"}}), encoding="utf-8")
        contract_sha = _hl.sha256(contract_f.read_bytes()).hexdigest()

        def _write_lean_rep(name: str, target: pathlib.Path, t_hashes: dict[str, str] | None, status: str = "PASS", uncovered: list[str] | None = None) -> str:
            rep = {
                "schema": "pulse-forge.lean-verify.v1",
                "target": str(target),
                "status": status,
                "compiler_checked": True,
                "signature_checked": True,
                "signature_contract": str(contract_f),
                "signature_contract_sha256": contract_sha,
                "uncovered_signatures": uncovered if uncovered is not None else [],
            }
            if t_hashes is not None:
                rep["target_file_hashes"] = t_hashes
            (lab / name).write_text(json.dumps(rep), encoding="utf-8")
            return name

        # Old history PASS report ignored when new declared report is fresh PASS
        _write_lean_rep("lean_verify_old.json", model_f, {str(model_f): "0" * 64})
        v2_name = _write_lean_rep("lean_verify_v2.json", model_f, {str(model_f): model_sha})
        formal_v = dict(base, tag="FORMAL", track="formal", lean_verified=True, verified_claims=["Verified Lean proofs"], evidence_files=[v2_name])
        v_a.write_text(json.dumps(formal_v), encoding="utf-8")
        r_l2 = _close()
        self.assertEqual(r_l2.returncode, 0, r_l2.stderr)

        # Unrelated Other.lean PASS cannot substitute for undeclared Model.lean report
        _write_lean_rep("lean_verify_other.json", other_f, {str(other_f): other_sha})
        v_a.write_text(json.dumps(dict(formal_v, evidence_files=["metrics.json"])), encoding="utf-8")
        r_l3 = _close()
        self.assertEqual(r_l3.returncode, 1)
        self.assertEqual(json.loads(r_l3.stderr)["closure_decision"], "INCOMPLETE")

        # Legacy report lacking target_file_hashes is rejected as STALE
        leg_name = _write_lean_rep("lean_verify_legacy.json", model_f, None)
        v_a.write_text(json.dumps(dict(formal_v, evidence_files=[leg_name])), encoding="utf-8")
        r_l4 = _close()
        self.assertEqual(r_l4.returncode, 1)
        self.assertEqual(json.loads(r_l4.stderr)["closure_decision"], "STALE")

        # Uncovered signatures block strict formal closure as INCOMPLETE
        part_name = _write_lean_rep("lean_verify_partial.json", model_f, {str(model_f): model_sha}, uncovered=["second"])
        v_a.write_text(json.dumps(dict(formal_v, evidence_files=[part_name])), encoding="utf-8")
        r_l5_close = _close()
        self.assertEqual(r_l5_close.returncode, 1)
        self.assertEqual(json.loads(r_l5_close.stderr)["closure_decision"], "INCOMPLETE")

        # Undeclared failing report matching current hashes vetoes closure as STALE
        _write_lean_rep("lean_verify_fail_now.json", model_f, {str(model_f): model_sha}, status="FAIL")
        v_a.write_text(json.dumps(formal_v), encoding="utf-8")
        r_curr_fail = _close()
        self.assertEqual(r_curr_fail.returncode, 1)
        self.assertEqual(json.loads(r_curr_fail.stderr)["closure_decision"], "STALE")

        # verify_lean.py reports uncovered_signatures and enforces --require-full-signature-coverage
        partial_sig = self.tmp / "partial.json"
        partial_sig.write_text(json.dumps({"theorems": {"first": "True"}}), encoding="utf-8")
        stub = self.tmp / "stub_v222.py"
        stub.write_text(
            "import pathlib, sys\n"
            "txt = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
            "for name in ('first', 'second'):\n"
            "    if f'#print axioms {name}' in txt:\n"
            "        print(f\"'{name}' does not depend on any axioms\")\n",
            encoding="utf-8",
        )
        r_part_lean = self._run_py(
            VERIFY_LEAN_SCRIPT, model_f, "--lean-bin", stub,
            "--theorems", "first", "second", "--expected-signatures", partial_sig,
        )
        self.assertEqual(r_part_lean.returncode, 0, r_part_lean.stderr)
        d_pl = json.loads(r_part_lean.stdout)
        self.assertEqual(d_pl["signature_covered_theorems"], ["first"])
        self.assertEqual(d_pl["uncovered_signatures"], ["second"])
        self.assertEqual(d_pl["axioms_checked_theorems"], ["first", "second"])
        self.assertTrue(any("SIGNATURES_PARTIALLY_COVERED" in w for w in d_pl["warnings"]))

        r_req_full = self._run_py(
            VERIFY_LEAN_SCRIPT, model_f, "--lean-bin", stub,
            "--theorems", "first", "second", "--expected-signatures", partial_sig,
            "--require-full-signature-coverage",
        )
        self.assertEqual(r_req_full.returncode, 1)
        self.assertIn("SIGNATURE_COVERAGE_INCOMPLETE", str(json.loads(r_req_full.stderr)["errors"]))

        # P02-P05 exact permutation safeguards
        def _pairs(n: int) -> pathlib.Path:
            pf = self.tmp / f"pairs_{n}.json"
            pf.write_text(
                json.dumps([{"g": i, "b": str(j), "y_true": j, "y_score": 0.2 if j == 0 else 0.8} for i in range(n) for j in (0, 1)]),
                encoding="utf-8",
            )
            return pf

        # P02: --p-mode exact exceeding --exact-limit fails explicitly with EXACT_UNAVAILABLE
        r_p02 = self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", _pairs(10), "--p-mode", "exact", "--n-perms", 200)
        self.assertEqual(r_p02.returncode, 1)
        self.assertEqual(json.loads(r_p02.stderr)["status"], "EXACT_UNAVAILABLE")

        # P03: exact tiny p (2 / 2**52) keeps precision and stays strictly positive
        r_p03 = self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", _pairs(52), "--group-col", "g", "--block-col", "b", "--p-mode", "exact")
        self.assertEqual(r_p03.returncode, 0, r_p03.stderr)
        d_p03 = json.loads(r_p03.stdout)
        self.assertGreater(d_p03["p_two_sided"], 0.0)
        self.assertAlmostEqual(d_p03["p_two_sided"], 2.0 / (2 ** 52), delta=1e-25)
        self.assertEqual(d_p03["p_two_sided_fraction"], f"1/{2 ** 51}")

        # P04: explicit monte-carlo cannot report PASS when exact floor >= alpha
        r_p04 = self._run_py(
            EVAL_CONTROLS_SCRIPT, "permutation", _pairs(5), "--group-col", "g", "--block-col", "b",
            "--p-mode", "monte-carlo", "--n-perms", 200, "--seed", 19,
        )
        self.assertEqual(r_p04.returncode, 0, r_p04.stderr)
        d_p04 = json.loads(r_p04.stdout)
        self.assertEqual(d_p04["status"], "NOT_SIGNIFICANT")
        self.assertFalse(d_p04["significant"])
        self.assertGreaterEqual(d_p04["p_two_sided"], 0.0625)

        # P05: invalid alpha / exact-limit / threshold rejected cleanly
        for bad_flags in (
            ["--alpha", "1.2"],
            ["--alpha", "0"],
            ["--exact-limit", "0"],
            ["--threshold", "nan"],
        ):
            r_bad = self._run_py(EVAL_CONTROLS_SCRIPT, "permutation", _pairs(3), *bad_flags)
            self.assertEqual(r_bad.returncode, 1)
            self.assertEqual(json.loads(r_bad.stderr)["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
