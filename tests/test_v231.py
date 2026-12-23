#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency regression tests for PulseForge v2.3.1 (GPT v2.3.0 review fixes)."""

from __future__ import annotations

import csv
import http.server
import json
import math
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "pulse-forge" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import eval_controls  # noqa: E402

EVAL_CONTROLS_SCRIPT = SCRIPTS_DIR / "eval_controls.py"
SEAL_SPLIT_SCRIPT = SCRIPTS_DIR / "seal_split.py"
SEAL_ORACLE_SCRIPT = SCRIPTS_DIR / "seal_oracle.py"
INIT_LAB_SCRIPT = SCRIPTS_DIR / "init_lab.py"
INVOKE_SCRIPT = SCRIPTS_DIR / "invoke_research.py"
PULSE_STATUS_SCRIPT = SCRIPTS_DIR / "pulse_status.py"
AUDIT_VERDICT_SCRIPT = SCRIPTS_DIR / "audit_verdict.py"


def _write_csv(path: pathlib.Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _make_sealed_lab(root: pathlib.Path) -> tuple[pathlib.Path, str]:
    root.mkdir(parents=True, exist_ok=True)
    oracle = root / "oracle"
    oracle.mkdir(exist_ok=True)
    (oracle / "case.txt").write_text("ok\n", encoding="utf-8")
    manifest = root / "manifests" / "oracle.json"
    res = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(SEAL_ORACLE_SCRIPT), "seal", str(oracle), "--out", str(manifest)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert res.returncode == 0, res.stderr
    rh = json.loads(manifest.read_text(encoding="utf-8"))["root_hash"]
    return manifest, rh


def _base_verdict(tag: str, rh: str, **overrides: object) -> dict[str, object]:
    doc: dict[str, object] = {
        "schema": "pulse-forge.audit-verdict.v1",
        "tag": tag,
        "track": "empirical",
        "round": 1,
        "created_at_utc": "2026-12-23T00:00:00Z",
        "light": "GREEN",
        "evidence_level": "L3",
        "summary": "Verified claim summary.",
        "seal_verified": True,
        "blocking_issues": [],
        "verified_claims": ["Candidate AUROC = 0.80"],
        "next_actions": [],
        "manifest_root_hashes": {"oracle.json": rh},
        "evidence_files": ["metrics.json"],
    }
    doc.update(overrides)
    return doc


def _simple_oof_logreg(x: list[list[float]], y: list[int], folds: list[int]) -> list[float]:
    """Minimal pure-stdlib 1D logistic/mean baseline matching outer-fold isolation."""
    unique_f = sorted(set(folds))
    preds = [0.5] * len(y)
    for f in unique_f:
        tr_idx = [i for i, fv in enumerate(folds) if fv != f]
        te_idx = [i for i, fv in enumerate(folds) if fv == f]
        w = 0.0
        b = 0.0
        lr = 0.5
        for _ in range(40):
            gw = 0.0
            gb = 0.0
            for i in tr_idx:
                z = w * x[i][0] + b
                z = max(-20.0, min(20.0, z))
                p = 1.0 / (1.0 + math.exp(-z))
                diff = p - y[i]
                gw += diff * x[i][0]
                gb += diff
            n_tr = max(len(tr_idx), 1)
            w -= lr * (gw / n_tr + 0.01 * w)
            b -= lr * (gb / n_tr)
        for i in te_idx:
            z = max(-20.0, min(20.0, w * x[i][0] + b))
            preds[i] = 1.0 / (1.0 + math.exp(-z))
    return preds


class PulseForgeV231Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="pf_v231_")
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

    # 1. P0-01
    def test_selection_rejects_target_column(self) -> None:
        df_csv = self.tmp / "target_leak.csv"
        _write_csv(
            df_csv,
            [
                {"id": f"r{i}", "fold": i % 3, "group": f"g{i // 2}", "y_true": i % 2, "y_score": 0.2 + 0.5 * (i % 2)}
                for i in range(6)
            ],
        )
        r_pref = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check", df_csv,
            "--score-prefix", "y_", "--y-col", "y_true", "--n-perms", "99",
        )
        self.assertEqual(r_pref.returncode, 1)
        d_pref = json.loads(r_pref.stderr)
        self.assertIn("SELECTION_TARGET_COLUMN_AS_SCORE", d_pref["error"])

        r_mf = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check",
            "--candidate-files", df_csv, df_csv,
            "--id-col", "id", "--y-col", "y_true", "--score-col", "y_true", "--n-perms", "99",
        )
        self.assertEqual(r_mf.returncode, 1)
        self.assertIn("SELECTION_TARGET_COLUMN_AS_SCORE", json.loads(r_mf.stderr)["error"])

    # 2. P0-02
    def test_unrelated_binding_cannot_cover_claims(self) -> None:
        lab = self.tmp / "lab_p002"
        _, rh = _make_sealed_lab(lab)
        (lab / "metrics.json").write_text(json.dumps({"n": 1, "candidate": {"auroc": 0.51}}), encoding="utf-8")
        verdict = _base_verdict(
            "P002", rh,
            evidence_level="L2",
            verified_claims=["Candidate AUROC = 0.99", "unknown = 42"],
            claim_bindings=[{"file": "metrics.json", "field": "n", "expected": 1}],
        )
        (lab / "audit_verdict_p002.json").write_text(json.dumps(verdict), encoding="utf-8")
        r = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stderr)
        self.assertNotEqual(d["closure_decision"], "READY_TO_CLOSE")
        self.assertIn(d["closure_decision"], ("STALE", "INCOMPLETE"))

        # Binding pointing to an undeclared file must fail strict closure.
        (lab / "secret.json").write_text(json.dumps({"auroc": 0.99}), encoding="utf-8")
        v2 = _base_verdict(
            "P002B", rh,
            evidence_level="L2",
            verified_claims=["Candidate AUROC = 0.99"],
            claim_bindings=[{"claim": 0, "file": "secret.json", "field": "auroc", "expected": 0.99}],
        )
        (lab / "audit_verdict_p002.json").write_text(json.dumps(v2), encoding="utf-8")
        r2 = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r2.returncode, 1)
        self.assertIn("CLAIM_BINDING_FILE_UNDECLARED", " ".join(json.loads(r2.stderr)["reasons"]))

        # Cross-metric borrowing via unrelated binding n=1 must NOT cover 'Candidate AUROC = 1.00'.
        v_borrow = _base_verdict(
            "P002C", rh,
            evidence_level="L2",
            verified_claims=["Candidate AUROC = 1.00"],
            claim_bindings=[{"file": "metrics.json", "field": "n", "expected": 1}],
        )
        (lab / "audit_verdict_p002.json").write_text(json.dumps(v_borrow), encoding="utf-8")
        r_borrow = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_borrow.returncode, 1)
        self.assertEqual(json.loads(r_borrow.stderr)["closure_decision"], "STALE")

        # Valid Chinese display+raw claim format with claim-less matching bindings must pass.
        (lab / "metrics.json").write_text(
            json.dumps({"candidate": {"macro_f1": 0.6141}, "paired_subject_ranking": {"changed_pair_order": 4}}),
            encoding="utf-8",
        )
        v_zh = _base_verdict(
            "P002ZH", rh,
            evidence_level="L2",
            verified_claims=[
                "组合模型 Macro-F1 0.6141（原值 0.6141）",
                "按人内配对变化的受试者数 4（原值 4）",
            ],
            claim_bindings=[
                {"file": "metrics.json", "field": "candidate.macro_f1", "expected": 0.6141, "tol": 0},
                {"file": "metrics.json", "field": "paired_subject_ranking.changed_pair_order", "expected": 4, "tol": 0},
            ],
        )
        (lab / "audit_verdict_p002.json").write_text(json.dumps(v_zh), encoding="utf-8")
        r_zh = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_zh.returncode, 0, r_zh.stderr)
        self.assertEqual(json.loads(r_zh.stdout)["closure_decision"], "READY_TO_CLOSE")

        # Pure-ASCII unqualified metric name with conflicting nested leaf must still be blocked.
        (lab / "metrics.json").write_text(json.dumps({"other": {"auroc": 0.51}, "n": 1}), encoding="utf-8")
        v_ascii = _base_verdict(
            "P002ASCII", rh,
            evidence_level="L2",
            verified_claims=["AUROC = 1.00"],
            claim_bindings=[{"file": "metrics.json", "field": "n", "expected": 1}],
        )
        (lab / "audit_verdict_p002.json").write_text(json.dumps(v_ascii), encoding="utf-8")
        r_ascii = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_ascii.returncode, 1)
        self.assertEqual(json.loads(r_ascii.stderr)["closure_decision"], "STALE")

        # Chinese claim with generic AUROC label bound explicitly to nested.mean must pass.
        (lab / "metrics.json").write_text(
            json.dumps({"one_run": {"auroc": 0.677515}, "nested": {"mean": 0.644142}}),
            encoding="utf-8",
        )
        v_mean = _base_verdict(
            "P002MEAN", rh,
            evidence_level="L2",
            verified_claims=["训练折内选模平均 AUROC 0.6441"],
            claim_bindings=[{"file": "metrics.json", "field": "nested.mean", "expected": 0.644142}],
        )
        (lab / "audit_verdict_p002.json").write_text(json.dumps(v_mean), encoding="utf-8")
        r_mean = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_mean.returncode, 0, r_mean.stderr)
        self.assertEqual(json.loads(r_mean.stdout)["closure_decision"], "READY_TO_CLOSE")

    # 3. P0-03
    def test_http_resume_endpoint_change_requires_consent(self) -> None:
        captured: dict[str, list[dict[str, object]]] = {"A": [], "B": []}

        def _make_handler(name: str):
            class _H(http.server.BaseHTTPRequestHandler):
                def do_POST(self) -> None:  # noqa: N802
                    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    captured[name].append(body)
                    raw = json.dumps({"choices": [{"message": {"role": "assistant", "content": f"from {name}"}}]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

                def log_message(self, *args: object) -> None:
                    return

            return _H

        srv_a = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _make_handler("A"))
        srv_b = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _make_handler("B"))
        t_a = threading.Thread(target=srv_a.serve_forever, daemon=True)
        t_b = threading.Thread(target=srv_b.serve_forever, daemon=True)
        t_a.start()
        t_b.start()
        try:
            base_a = f"http://127.0.0.1:{srv_a.server_address[1]}"
            base_b = f"http://127.0.0.1:{srv_b.server_address[1]}"
            lab = self.tmp / "http_lab"
            work = self.tmp / "http_work"
            ctx = self.tmp / "secret_note.md"
            ctx.write_text("PRIVATE_PAYLOAD_12345\n", encoding="utf-8")

            r1 = self._run_py(
                INVOKE_SCRIPT, "--backend", "openai-compat", "--api-base", base_a, "--model", "m1",
                "--role", "spark", "--tag", "T1", "--lab-root", lab, "--work-dir", work,
                "--crystal-files", ctx, "--inline-files", "--prompt", "Initial check.",
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            meta1 = json.loads((work / "logs" / "session_T1.json").read_text(encoding="utf-8"))
            sid = meta1["session_id"]
            self.assertEqual(meta1["visible_inputs"]["effective_sent_files"], ["secret_note.md"])
            self.assertTrue((work / "logs" / f"history_{sid}.meta.json").is_file())

            # Changing endpoint without consent must be blocked with zero requests sent to B.
            r_blk = self._run_py(
                INVOKE_SCRIPT, "--backend", "openai-compat", "--api-base", base_b, "--model", "m1",
                "--role", "spark", "--tag", "T2", "--lab-root", lab, "--work-dir", work,
                "--resume-session-id", sid, "--prompt", "Continue.",
            )
            self.assertEqual(r_blk.returncode, 1)
            self.assertIn("HTTP_CROSS_ENDPOINT_INLINE_HISTORY", r_blk.stderr)
            self.assertEqual(len(captured["B"]), 0)

            # Passing only --allow-cross-endpoint-resume (without --inline-files) is still blocked for historical attachments.
            r_half = self._run_py(
                INVOKE_SCRIPT, "--backend", "openai-compat", "--api-base", base_b, "--model", "m1",
                "--role", "spark", "--tag", "T2B", "--lab-root", lab, "--work-dir", work,
                "--resume-session-id", sid, "--allow-cross-endpoint-resume", "--prompt", "Continue.",
            )
            self.assertEqual(r_half.returncode, 1)
            self.assertIn("HTTP_CROSS_ENDPOINT_INLINE_HISTORY", r_half.stderr)
            self.assertEqual(len(captured["B"]), 0)

            # Both flags together authorize cross-endpoint resume and surface historical_inlined_files.
            r_ok = self._run_py(
                INVOKE_SCRIPT, "--backend", "openai-compat", "--api-base", base_b, "--model", "m1",
                "--role", "spark", "--tag", "T3", "--lab-root", lab, "--work-dir", work,
                "--resume-session-id", sid, "--inline-files", "--allow-cross-endpoint-resume",
                "--prompt", "Authorized continue.",
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
            self.assertEqual(len(captured["B"]), 1)
            meta3 = json.loads((work / "logs" / "session_T3.json").read_text(encoding="utf-8"))
            self.assertEqual(meta3["visible_inputs"]["historical_inlined_files"], ["secret_note.md"])
            self.assertEqual(meta3["visible_inputs"]["effective_sent_files"], ["secret_note.md"])
            self.assertEqual(meta3["visible_inputs"]["inlined_files"], [])
        finally:
            srv_a.shutdown()
            srv_b.shutdown()
            srv_a.server_close()
            srv_b.server_close()

    # 4. P1-01 & P3-01
    def test_right_tail_five_pair_exact_floor(self) -> None:
        paired = self.tmp / "five_pairs_sel.csv"
        rows = []
        for g in range(5):
            rows.append({"g": g, "b": 0, "y_true": 0, "c_a": 0, "c_b": 0})
            rows.append({"g": g, "b": 1, "y_true": 1, "c_a": 1, "c_b": 0})
        _write_csv(paired, rows)

        r_right_05 = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check", paired,
            "--score-prefix", "c_", "--group-col", "g", "--block-col", "b",
            "--tail", "right", "--alpha", "0.05", "--n-perms", "9999", "--seed", "42",
        )
        r_right_10 = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check", paired,
            "--score-prefix", "c_", "--group-col", "g", "--block-col", "b",
            "--tail", "right", "--alpha", "0.10", "--n-perms", "9999", "--seed", "42",
        )
        r_two = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check", paired,
            "--score-prefix", "c_", "--group-col", "g", "--block-col", "b",
            "--tail", "two-sided", "--alpha", "0.05", "--n-perms", "9999", "--seed", "42",
        )
        self.assertEqual(r_right_05.returncode, 0, r_right_05.stderr)
        self.assertEqual(r_right_10.returncode, 0, r_right_10.stderr)
        self.assertEqual(r_two.returncode, 0, r_two.stderr)

        dr05 = json.loads(r_right_05.stdout)
        dr10 = json.loads(r_right_10.stdout)
        dtwo = json.loads(r_two.stdout)

        self.assertEqual(dr05["exact_p_lower_bound_fraction"], "1/32")
        self.assertAlmostEqual(dr05["exact_p_lower_bound"], 1.0 / 32.0, places=12)
        self.assertEqual(dtwo["exact_p_lower_bound_fraction"], "1/16")
        self.assertAlmostEqual(dtwo["exact_p_lower_bound"], 2.0 / 32.0, places=12)
        self.assertTrue(dr05["significant"])
        self.assertFalse(dtwo["significant"])
        # Reported p-values must be alpha-independent.
        self.assertEqual(dr05["naive_winner_p"], dr10["naive_winner_p"])
        self.assertEqual(dr05["reselect_max_p"], dr10["reselect_max_p"])
        self.assertIn("sampled_naive_winner_p", dr05)
        self.assertIn("sampled_reselect_max_p", dr05)
        self.assertIn("exact_p_lower_bound_log10", dr05)
        self.assertIn("monte_carlo_resolution", dr05)

    # 5. P1-02
    def test_two_sided_replay_uses_same_objective(self) -> None:
        inv_csv = self.tmp / "inv.csv"
        rows = [
            {"f": i // 2, "y_true": i % 2, "c_a": 0.5, "c_b": 1.0 if i % 2 == 0 else 0.0}
            for i in range(10)
        ]
        _write_csv(inv_csv, rows)
        r = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check", inv_csv,
            "--score-prefix", "c_", "--fold-col", "f", "--tail", "two-sided", "--n-perms", "199", "--seed", "7",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["winner_candidate"], "c_b")
        self.assertEqual(d["cross_fold_replay"]["fold_choices"], {str(k): "c_b" for k in range(5)})
        self.assertEqual(d["cross_fold_replay"]["cross_fold_selected_auroc"], 0.0)
        self.assertEqual(d["cross_fold_replay"]["objective"], "abs_auroc_dev")

    # 6. P1-03
    def test_outer_label_flip_with_oof_refit(self) -> None:
        folds = [0, 0, 1, 1, 2, 2]
        y_orig = [0, 1, 0, 1, 0, 1]
        y_flip = [1, 0, 0, 1, 0, 1]
        x_a = [[0.0]] * 6
        x_b = [[0.0], [1.0]] * 3

        # Nested replay stays isolated when fold 0 labels are flipped and models are refit.
        res_orig = eval_controls.replay_nested_selection({"A": x_a, "B": x_b}, y_orig, folds, folds, _simple_oof_logreg)
        res_flip = eval_controls.replay_nested_selection({"A": x_a, "B": x_b}, y_flip, folds, folds, _simple_oof_logreg)
        self.assertEqual(res_orig["pooled"]["choice_list"][0], res_flip["pooled"]["choice_list"][0])
        self.assertEqual(res_orig["same"]["choice_list"][0], res_flip["same"]["choice_list"][0])

        # Precomputed OOF table replay explicitly warns that upstream refit leakage cannot be isolated.
        oof_a = _simple_oof_logreg(x_a, y_orig, folds)
        oof_b = _simple_oof_logreg(x_b, y_orig, folds)
        tbl = self.tmp / "oof_tbl.csv"
        _write_csv(
            tbl,
            [{"f": folds[i], "y_true": y_orig[i], "c_a": oof_a[i], "c_b": oof_b[i]} for i in range(6)],
        )
        r = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check", tbl,
            "--score-prefix", "c_", "--fold-col", "f", "--n-perms", "99",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["selection_replay_scope"], "oof_table_selection_only")
        self.assertIn("OOF_TABLE_REPLAY_CANNOT_ISOLATE_UPSTREAM_REFIT", d["warnings"])

    # 7. P1-04
    def test_replay_rejects_cross_fold_groups(self) -> None:
        leak_csv = self.tmp / "group_fold_leak.csv"
        rows = [
            {"id": f"r{i}", "group": i // 2, "fold": i % 5, "y_true": i % 2, "c_a": 0.4 + 0.2 * (i % 2), "c_b": 0.5}
            for i in range(10)
        ]
        _write_csv(leak_csv, rows)
        r_blk = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check", leak_csv,
            "--score-prefix", "c_", "--group-col", "group", "--fold-col", "fold", "--n-perms", "49",
        )
        self.assertEqual(r_blk.returncode, 1)
        self.assertIn("SELECTION_GROUP_FOLD_LEAKAGE", json.loads(r_blk.stderr)["error"])

        r_allow = self._run_py(
            EVAL_CONTROLS_SCRIPT, "selection-check", leak_csv,
            "--score-prefix", "c_", "--group-col", "group", "--fold-col", "fold",
            "--allow-cross-fold-groups", "--n-perms", "49",
        )
        self.assertEqual(r_allow.returncode, 0, r_allow.stderr)
        self.assertIn("CROSS_FOLD_GROUPS_ALLOWED_BY_FLAG", json.loads(r_allow.stdout)["warnings"])

    # 8. P1-05
    def test_verdict_cannot_be_sole_evidence(self) -> None:
        lab = self.tmp / "lab_p105"
        _, rh = _make_sealed_lab(lab)
        vp = lab / "audit_verdict_self.json"
        vdoc = _base_verdict(
            "SELF", rh,
            evidence_level="L5",
            verified_claims=["verified"],
            evidence_files=["audit_verdict_self.json"],
            manifest_root_hashes={},
        )
        vp.write_text(json.dumps(vdoc), encoding="utf-8")
        r = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stderr)
        self.assertEqual(d["closure_decision"], "INCOMPLETE")
        self.assertTrue(any("SELF_REFERENTIAL_EVIDENCE" in reason for reason in d["reasons"]))

    # 9. P1-07
    def test_filtered_closure_preserves_global_cap(self) -> None:
        lab = self.tmp / "lab_p107"
        _, rh = _make_sealed_lab(lab)
        (lab / "metrics.json").write_text(json.dumps({"auroc": 0.8}), encoding="utf-8")
        va = _base_verdict(
            "A", rh, round=1, evidence_level="L3", summary="Reviewer A",
            selection_audit={"evaluation_split_role": "final_holdout", "split_id": "fh_1", "holdout_access_count": 1},
        )
        vb = _base_verdict(
            "B", rh, round=1, evidence_level="L2", summary="Reviewer B",
            selection_audit={"evaluation_split_role": "final_holdout", "split_id": "fh_1", "holdout_access_count": 2},
        )
        (lab / "audit_verdict_a.json").write_text(json.dumps(va), encoding="utf-8")
        (lab / "audit_verdict_b.json").write_text(json.dumps(vb), encoding="utf-8")

        # Filtered --tag A cannot bypass B's access=2 cap; global closure caps at L2.
        r_filt = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict", "--tag", "A")
        self.assertEqual(r_filt.returncode, 1)
        d_filt = json.loads(r_filt.stderr)
        self.assertEqual(d_filt["closure_decision"], "STALE")
        self.assertEqual(d_filt["filtered_evidence_level"], "L3")
        self.assertEqual(d_filt["global_evidence_level"], "L2")
        self.assertFalse(d_filt["release_ready"])

        r_glob = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_glob.returncode, 0, r_glob.stderr)
        self.assertEqual(json.loads(r_glob.stdout)["evidence_level"], "L2")

        # When both reviewers stay within access caps (access=1), --tag A still inherits global L2.
        vb_ok = _base_verdict(
            "B", rh, round=1, evidence_level="L2", summary="Reviewer B",
            selection_audit={"evaluation_split_role": "final_holdout", "split_id": "fh_1", "holdout_access_count": 1},
        )
        (lab / "audit_verdict_b.json").write_text(json.dumps(vb_ok), encoding="utf-8")
        r_filt_ok = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict", "--tag", "A")
        self.assertEqual(r_filt_ok.returncode, 0, r_filt_ok.stderr)
        d_filt_ok = json.loads(r_filt_ok.stdout)
        self.assertEqual(d_filt_ok["evidence_level"], "L2")
        self.assertEqual(d_filt_ok["filtered_evidence_level"], "L3")
        self.assertEqual(d_filt_ok["global_evidence_level"], "L2")

        # Cross-round access on same split_id must cap Round 2 L3 as STALE.
        lab2 = self.tmp / "lab_p107_xr"
        _, rh2 = _make_sealed_lab(lab2)
        (lab2 / "metrics.json").write_text(json.dumps({"auroc": 0.8}), encoding="utf-8")
        v_r1 = _base_verdict(
            "B", rh2, round=1, evidence_level="L2",
            selection_audit={"evaluation_split_role": "final_holdout", "split_id": "fh_1", "holdout_access_count": 2},
        )
        v_r2 = _base_verdict(
            "A", rh2, round=2, evidence_level="L3",
            selection_audit={"evaluation_split_role": "final_holdout", "split_id": "fh_1", "holdout_access_count": 1},
        )
        (lab2 / "audit_verdict_r1.json").write_text(json.dumps(v_r1), encoding="utf-8")
        (lab2 / "audit_verdict_r2.json").write_text(json.dumps(v_r2), encoding="utf-8")
        r_xr = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab2, "--strict")
        self.assertEqual(r_xr.returncode, 1)
        d_xr = json.loads(r_xr.stderr)
        self.assertEqual(d_xr["closure_decision"], "STALE")
        self.assertTrue(any("REPEATED_HOLDOUT_ACCESS_EXCEEDS_DECLARED_LEVEL" in x for x in d_xr["reasons"]))

    # 10. P1-08
    def test_unordered_point_embargo(self) -> None:
        f_csv = self.tmp / "pt_emb.csv"
        f_csv.write_text("fold,t\n1,0\n2,0\n", encoding="utf-8")
        r_fail = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", f_csv, "--fold-col", "fold", "--time-col", "t",
            "--embargo", "10", "--out", self.tmp / "m_fail.json",
        )
        self.assertEqual(r_fail.returncode, 1)
        self.assertIn("TIME_LEAKAGE", r_fail.stderr)

        # Disjoint sources with zero cross-fold comparisons must NOT mark time_order / embargo_gap checked.
        s_csv = self.tmp / "disjoint_src.csv"
        s_csv.write_text("fold,src,t\n1,A,0\n2,B,0\n", encoding="utf-8")
        m_ok = self.tmp / "m_disjoint.json"
        r_ok = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", s_csv, "--fold-col", "fold", "--time-col", "t",
            "--time-source-col", "src", "--embargo", "10", "--out", m_ok,
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        d_ok = json.loads(r_ok.stdout)
        self.assertNotIn("time_order", d_ok["checked_dimensions"])
        self.assertNotIn("embargo_gap", d_ok["checked_dimensions"])
        self.assertIn("embargo_gap", d_ok["skipped_checks"])
        self.assertTrue(any("NO_SHARED_TIME_SOURCE_ACROSS_SPLITS" in w for w in d_ok["warnings"]))

        # Same disjoint source with --generalization-target future_time must fail.
        r_ft = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", s_csv, "--fold-col", "fold", "--time-col", "t",
            "--time-source-col", "src", "--ordered-folds", "--generalization-target", "future_time",
            "--out", self.tmp / "m_ft.json",
        )
        self.assertEqual(r_ft.returncode, 1)
        self.assertIn("NO_TIME_ORDER_COMPARISON_FOR_TARGET", r_ft.stderr)

    # 11. P1-09 & P2-07
    def test_null_group_and_duplicate_header(self) -> None:
        short_csv = self.tmp / "short.csv"
        short_csv.write_text("split,subject_id\ntrain\ntest,A\n", encoding="utf-8")
        r1 = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", short_csv, "--group-col", "subject_id",
            "--generalization-target", "new_subject", "--out", self.tmp / "s1.json",
        )
        self.assertEqual(r1.returncode, 1)
        self.assertIn("RAGGED_ROW", r1.stderr)

        null_j = self.tmp / "null_grp.json"
        null_j.write_text(json.dumps([{"split": "train", "subject_id": None}, {"split": "test", "subject_id": "A"}]), encoding="utf-8")
        r2 = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", null_j, "--group-col", "subject_id",
            "--generalization-target", "new_subject", "--out", self.tmp / "s2.json",
        )
        self.assertEqual(r2.returncode, 1)
        self.assertIn("null value", r2.stderr)

        dup_csv = self.tmp / "dup_hdr.csv"
        dup_csv.write_text("split,subject_id,subject_id\ntrain,A,X\ntest,A,Y\n", encoding="utf-8")
        r3 = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", dup_csv, "--group-col", "subject_id",
            "--generalization-target", "new_subject", "--out", self.tmp / "s3.json",
        )
        self.assertEqual(r3.returncode, 1)
        self.assertIn("DUPLICATE_HEADER", r3.stderr)

        # --group-col cannot overlap structural columns (e.g. split).
        ok_csv = self.tmp / "ok_grp.csv"
        ok_csv.write_text("split,subject_id\ntrain,A\ntest,B\n", encoding="utf-8")
        r4 = self._run_py(
            SEAL_SPLIT_SCRIPT, "seal", ok_csv, "--group-col", "split",
            "--generalization-target", "new_subject", "--out", self.tmp / "s4.json",
        )
        self.assertEqual(r4.returncode, 1)
        self.assertIn("INVALID_GROUP_COL", r4.stderr)

        # Tampered cv_mode in manifest must be caught on verify.
        m_ok = self.tmp / "ok_grp.json"
        self.assertEqual(self._run_py(SEAL_SPLIT_SCRIPT, "seal", ok_csv, "--group-col", "subject_id", "--out", m_ok).returncode, 0)
        mdoc = json.loads(m_ok.read_text(encoding="utf-8"))
        mdoc["cv_mode"] = "fold_assignment"
        m_ok.write_text(json.dumps(mdoc), encoding="utf-8")
        r_cv = self._run_py(SEAL_SPLIT_SCRIPT, "verify", "--manifest", m_ok)
        self.assertEqual(r_cv.returncode, 1)
        self.assertIn("CV_MODE_MISMATCH", r_cv.stderr)

    # 12. P1-10 & P2-09
    def test_postflight_failure_is_persisted(self) -> None:
        lab = self.tmp / "lab_p110"
        manifest, _ = _make_sealed_lab(lab)
        stub = self.tmp / "tamper_stub.py"
        stub.write_text(
            "import json, pathlib, sys\n"
            f"p = pathlib.Path(r'{str(lab / 'oracle' / 'case.txt')}')\n"
            "p.write_text('TAMPERED\\n', encoding='utf-8')\n"
            "print(json.dumps({'type': 'thread.started', 'thread_id': 'tid-1'}))\n"
            "print(json.dumps({'type': 'turn.completed'}))\n",
            encoding="utf-8",
        )
        r = self._run_py(
            INVOKE_SCRIPT, "--backend", "codex", "--role", "solver", "--tag", "PF_FAIL",
            "--lab-root", lab, "--sealed-manifest", manifest,
            "--prompt", "Run check.", "--backend-bin", stub,
        )
        self.assertEqual(r.returncode, 3)
        self.assertIn("SEAL_VIOLATION_POSTFLIGHT", r.stderr)
        meta = json.loads((lab / "logs" / "session_PF_FAIL.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["state"], "FAILED")
        self.assertEqual(meta["exit_code"], 3)
        self.assertEqual(meta["backend_exit_code"], 0)
        self.assertEqual(meta["postflight_seal_check"], "FAILED")
        self.assertTrue(meta["seal_error"])

        # Non-existent context file rejected for non-HTTP backends before mutating dirs.
        r_ctx = self._run_py(
            INVOKE_SCRIPT, "--backend", "codex", "--role", "solver", "--tag", "NO_CTX",
            "--lab-root", lab, "--context-files", self.tmp / "missing.md",
            "--prompt", "Check.", "--backend-bin", stub,
        )
        self.assertEqual(r_ctx.returncode, 1)
        self.assertFalse((lab / "logs" / "session_NO_CTX.json").exists())

        # Stale final markdown from previous run must not bleed into a failing run.
        stale_final = lab / "logs" / "final_STALE_RUN.md"
        stale_final.parent.mkdir(parents=True, exist_ok=True)
        stale_final.write_text("OLD_STALE_OUTPUT\n", encoding="utf-8")
        fail_stub = self.tmp / "fail_stub.py"
        fail_stub.write_text("import sys\nsys.exit(2)\n", encoding="utf-8")
        r_stale = self._run_py(
            INVOKE_SCRIPT, "--backend", "codex", "--role", "solver", "--tag", "STALE_RUN",
            "--lab-root", lab, "--prompt", "Check.", "--backend-bin", fail_stub,
        )
        self.assertEqual(r_stale.returncode, 2)
        self.assertNotIn("OLD_STALE_OUTPUT", r_stale.stdout)

    # 13. P1-11
    def test_manifest_identity_is_pinned(self) -> None:
        lab = self.tmp / "lab_p111"
        m_a, _ = _make_sealed_lab(lab)
        alt_dir = self.tmp / "alt_oracle"
        alt_dir.mkdir()
        (alt_dir / "other.txt").write_text("different\n", encoding="utf-8")
        m_b = self.tmp / "m_b.json"
        self.assertEqual(self._run_py(SEAL_ORACLE_SCRIPT, "seal", alt_dir, "--out", m_b).returncode, 0)

        swap_stub = self.tmp / "swap_stub.py"
        swap_stub.write_text(
            "import shutil, sys\n"
            f"shutil.copyfile(r'{str(m_b)}', r'{str(m_a)}')\n"
            "sys.exit(0)\n",
            encoding="utf-8",
        )
        r = self._run_py(
            INVOKE_SCRIPT, "--backend", "codex", "--role", "solver", "--tag", "SWAP",
            "--lab-root", lab, "--sealed-manifest", m_a,
            "--prompt", "Check.", "--backend-bin", swap_stub,
        )
        self.assertEqual(r.returncode, 3)
        self.assertIn("SEAL_IDENTITY_CHANGED_DURING_RUN", r.stderr)
        meta = json.loads((lab / "logs" / "session_SWAP.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["state"], "FAILED")
        self.assertEqual(meta["exit_code"], 3)
        self.assertEqual(meta["postflight_seal_check"], "FAILED")

        # Deleting root_hash must fail verify by default, and pass only with --allow-legacy-no-root-hash.
        mb_doc = json.loads(m_b.read_text(encoding="utf-8"))
        del mb_doc["root_hash"]
        m_b.write_text(json.dumps(mb_doc), encoding="utf-8")
        r_no_rh = self._run_py(SEAL_ORACLE_SCRIPT, "verify", "--manifest", m_b)
        self.assertEqual(r_no_rh.returncode, 1)
        self.assertIn("MISSING_ROOT_HASH", r_no_rh.stderr)
        r_leg = self._run_py(SEAL_ORACLE_SCRIPT, "verify", "--manifest", m_b, "--allow-legacy-no-root-hash")
        self.assertEqual(r_leg.returncode, 0, r_leg.stderr)
        self.assertIn("LEGACY_MANIFEST_MISSING_ROOT_HASH", json.loads(r_leg.stdout)["warnings"][0])

    # 14. P2-01..P2-04
    def test_null_check_single_json_on_invalid_input(self) -> None:
        # Bad CLI type (argparse error) -> single JSON stderr, exit 2.
        r_arg = self._run_py(EVAL_CONTROLS_SCRIPT, "null-check", "--scores", "bad")
        self.assertEqual(r_arg.returncode, 2)
        self.assertEqual(json.loads(r_arg.stderr)["status"], "FAIL")

        # Malformed JSON file -> single JSON stderr, exit 1.
        bad_j = self.tmp / "README.md"
        bad_j.write_text("# not json\n", encoding="utf-8")
        r_j = self._run_py(EVAL_CONTROLS_SCRIPT, "null-check", "--json-file", bad_j)
        self.assertEqual(r_j.returncode, 1)
        self.assertEqual(json.loads(r_j.stderr)["status"], "FAIL")

        # Out-of-range AUROC rejected.
        r_rng = self._run_py(EVAL_CONTROLS_SCRIPT, "null-check", "--scores", "-1", "2", "0.5", "0.5", "0.5", "--strict")
        self.assertEqual(r_rng.returncode, 1)
        self.assertIn("[0.0, 1.0]", json.loads(r_rng.stderr)["error"])

        # Boolean rejected in JSON null-check file.
        bool_j = self.tmp / "bool.json"
        bool_j.write_text(json.dumps({"scores": [True, 0.5, 0.5, 0.5, 0.5]}), encoding="utf-8")
        r_bool = self._run_py(EVAL_CONTROLS_SCRIPT, "null-check", "--json-file", bool_j)
        self.assertEqual(r_bool.returncode, 1)
        self.assertEqual(json.loads(r_bool.stderr)["status"], "FAIL")

        # Boundary decimal tolerance: 0.64, 0.66, 0.65, 0.65, 0.65 -> mean=0.65, |mean-0.5|=0.15 PASS.
        r_bnd = self._run_py(
            EVAL_CONTROLS_SCRIPT, "null-check", "--scores", "0.64", "0.66", "0.65", "0.65", "0.65", "--strict"
        )
        self.assertEqual(r_bnd.returncode, 0, r_bnd.stderr)
        self.assertEqual(json.loads(r_bnd.stdout)["status"], "PASS")

        # Near-zero non-constant variance is distinguished from strict zero variance.
        r_nz = self._run_py(
            EVAL_CONTROLS_SCRIPT, "null-check", "--scores", "0.5", "0.5", "0.5", "0.5", "0.5000000000001"
        )
        self.assertEqual(r_nz.returncode, 0, r_nz.stderr)
        self.assertIn("NEAR_ZERO_NULL_VARIANCE", json.loads(r_nz.stdout)["warnings"])

        # Duplicate --score-cols rejected in selection-check.
        dup_sc = self.tmp / "dup_sc.csv"
        _write_csv(dup_sc, [{"y_true": 0, "y_score": 0.2}, {"y_true": 1, "y_score": 0.8}])
        r_dup = self._run_py(EVAL_CONTROLS_SCRIPT, "selection-check", dup_sc, "--score-cols", "y_score", "y_score", "--n-perms", "19")
        self.assertEqual(r_dup.returncode, 1)
        self.assertEqual(json.loads(r_dup.stderr)["status"], "FAIL")

    # 15. P1-12
    def test_replay_nested_selection_type_normalization(self) -> None:
        y = [0, 1] * 3
        folds = [0, 0, 1, 1, 2, 2]
        # String scores "10" vs "2" must sort numerically (AUROC=0.0, not lexicographic 1.0).
        res = eval_controls.replay_nested_selection({"a": ["10", "2"] * 3, "b": [0.5] * 6}, y, folds, folds, lambda x, yy, ff: x)
        self.assertEqual(res["pooled"]["fixed_a"], 0.0)
        self.assertEqual(res["pooled"]["choice_list"], ["b", "b", "b"])
        self.assertEqual(res["pooled"]["choices_by_fold"], {"0": "b", "1": "b", "2": "b"})

        # Reject NaN groups, Inf folds, None scores, and comma/empty candidate names.
        with self.assertRaises(ValueError):
            eval_controls.replay_nested_selection({"a": [0.1] * 6}, y, [float("nan")] * 6, folds, lambda x, yy, ff: x)
        with self.assertRaises(ValueError):
            eval_controls.replay_nested_selection({"a": [0.1] * 6}, y, folds, [float("inf"), 0, 1, 1, 2, 2], lambda x, yy, ff: x)
        with self.assertRaises(ValueError):
            eval_controls.replay_nested_selection({"a": [None] * 6}, y, folds, folds, lambda x, yy, ff: x)
        with self.assertRaises(ValueError):
            eval_controls.replay_nested_selection({"a,b": [0.1] * 6}, y, folds, folds, lambda x, yy, ff: x)
        with self.assertRaises(ValueError):
            eval_controls.replay_nested_selection({"": [0.1] * 6}, y, folds, folds, lambda x, yy, ff: x)

    # 16. P1-06, P2-05, P2-06, P2-08, P3-02, P3-03
    def test_verdict_decimal_bool_bad_schema_and_init_lab_conflict(self) -> None:
        lab = self.tmp / "lab_combo"
        _, rh = _make_sealed_lab(lab)

        # P1-06: non-leaf qualifier disambiguates 'Candidate AUROC = 0.80' over top-level 'auroc: 0.80'.
        (lab / "metrics.json").write_text(json.dumps({"auroc": 0.80, "candidate": {"auroc": 0.51}, "flag": 1}), encoding="utf-8")
        v_p106 = _base_verdict("P106", rh, evidence_level="L2", verified_claims=["Candidate AUROC = 0.80"])
        vp = lab / "audit_verdict_combo.json"
        vp.write_text(json.dumps(v_p106), encoding="utf-8")
        r_p106 = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_p106.returncode, 1)
        self.assertEqual(json.loads(r_p106.stderr)["closure_decision"], "STALE")

        # P1-06: unverified extra metric in same claim blocks strict closure as INCOMPLETE.
        v_extra = _base_verdict("P106B", rh, evidence_level="L2", verified_claims=["AUROC = 0.8, sensitivity = 0.99"])
        vp.write_text(json.dumps(v_extra), encoding="utf-8")
        r_extra = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_extra.returncode, 1)
        self.assertEqual(json.loads(r_extra.stderr)["closure_decision"], "INCOMPLETE")

        # P3-03: AUROC = 0e999 does not raise OverflowError; Decimal tol 0.805 vs 0.8 tol=0.005 PASS; bool true != 1.
        v_ovf = _base_verdict("OVF", rh, evidence_level="L2", verified_claims=["AUROC = 0e999"])
        vp.write_text(json.dumps(v_ovf), encoding="utf-8")
        r_ovf = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_ovf.returncode, 1)
        self.assertIn("INVALID_NUMERIC_TOKEN", " ".join(json.loads(r_ovf.stderr)["reasons"]))

        (lab / "metrics.json").write_text(json.dumps({"auroc": 0.8, "flag": 1}), encoding="utf-8")
        v_dec = _base_verdict(
            "DEC", rh, evidence_level="L2",
            verified_claims=["AUROC = 0.805"],
            claim_bindings=[{"claim": 0, "file": "metrics.json", "field": "auroc", "expected": 0.805, "tol": 0.005}],
        )
        vp.write_text(json.dumps(v_dec), encoding="utf-8")
        self.assertEqual(self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict").returncode, 0)

        v_bool = _base_verdict(
            "BOOL", rh, evidence_level="L2",
            verified_claims=["Verified flag"],
            claim_bindings=[{"claim": 0, "file": "metrics.json", "field": "flag", "expected": True}],
        )
        vp.write_text(json.dumps(v_bool), encoding="utf-8")
        r_bool = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_bool.returncode, 1)
        self.assertEqual(json.loads(r_bool.stderr)["closure_decision"], "STALE")

        # P2-05: L3 with final_holdout x2 has release_ready=False & closure_decision=STALE even in validate; null count FAILs.
        v_cap = _base_verdict(
            "CAP", rh, evidence_level="L3",
            selection_audit={"evaluation_split_role": "final_holdout", "holdout_access_count": 2},
        )
        vp.write_text(json.dumps(v_cap), encoding="utf-8")
        d_cap = json.loads(self._run_py(AUDIT_VERDICT_SCRIPT, "validate", vp).stdout)
        self.assertFalse(d_cap["release_ready"])
        self.assertEqual(d_cap["closure_decision"], "STALE")
        v_cap["selection_audit"]["holdout_access_count"] = None
        vp.write_text(json.dumps(v_cap), encoding="utf-8")
        self.assertEqual(self._run_py(AUDIT_VERDICT_SCRIPT, "validate", vp).returncode, 1)

        # P2-06: wrong schema verdict file must not be silently skipped.
        vp.write_text(json.dumps(_base_verdict("OK", rh, evidence_level="L2")), encoding="utf-8")
        (lab / "audit_verdict_bad.json").write_text(json.dumps({"schema": "pulse-forge.audit-verdict.v11", "round": "2"}), encoding="utf-8")
        r_bad_s = self._run_py(AUDIT_VERDICT_SCRIPT, "close", lab, "--strict")
        self.assertEqual(r_bad_s.returncode, 1)
        self.assertEqual(json.loads(r_bad_s.stderr)["closure_decision"], "INVALID_VERDICT")
        r_st = self._run_py(PULSE_STATUS_SCRIPT, lab, "--json")
        self.assertEqual(r_st.returncode, 1)
        d_st = json.loads(r_st.stdout)
        self.assertEqual(d_st["verdict_status"], "FAIL")
        self.assertIn("warnings", d_st)

        # P2-08: legacy DRY_RUN session with sealed_manifest must report UNKNOWN/NOT_RUN, never VERIFIED.
        (lab / "logs").mkdir(exist_ok=True)
        (lab / "logs" / "session_LEGACY.json").write_text(
            json.dumps({
                "schema": "pulse-forge.session.v1",
                "tag": "LEGACY",
                "role": "solver",
                "state": "DRY_RUN",
                "sealed_manifest": str(lab / "manifests" / "oracle.json"),
                "updated_at_utc": "2026-12-01T00:00:00Z",
            }),
            encoding="utf-8",
        )
        d_st2 = json.loads(self._run_py(PULSE_STATUS_SCRIPT, lab, "--json").stdout)
        leg_s = next(s for s in d_st2["sessions"] if s["tag"] == "LEGACY")
        self.assertEqual(leg_s["preflight_seal_check"], "UNKNOWN")
        self.assertEqual(leg_s["postflight_seal_check"], "NOT_RUN")

        # P3-02: init_lab rejects formal + generalization-target and conflicting re-init.
        f_lab = self.tmp / "formal_bad"
        r_fg = self._run_py(INIT_LAB_SCRIPT, f_lab, "--track", "formal", "--generalization-target", "new_subject")
        self.assertEqual(r_fg.returncode, 1)
        e_lab = self.tmp / "emp_conflict"
        self.assertEqual(self._run_py(INIT_LAB_SCRIPT, e_lab, "--track", "empirical", "--generalization-target", "new_subject").returncode, 0)
        r_conf = self._run_py(INIT_LAB_SCRIPT, e_lab, "--track", "empirical", "--generalization-target", "future_time")
        self.assertEqual(r_conf.returncode, 1)
        self.assertIn("CONFLICT", r_conf.stderr)


if __name__ == "__main__":
    unittest.main()
