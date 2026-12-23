#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Scaffold a new PulseForge lab directory for either:
  - `--track formal`: math proofs, algorithms, complexity, Lean 4 / formal verification
  - `--track empirical`: empirical science & ML (biomed, chemistry, bioinfo, physics/TS, systems)

Zero third-party dependencies (Python 3.10+ stdlib only).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys

VALID_GENERALIZATION_TARGETS = (
    "",
    "within_subject_windows",
    "new_subject",
    "new_group",
    "new_device",
    "future_time",
    "iid_sample",
)

FORMAL_TEMPLATE = """# {title}

## 1. Self-Contained Definitions

Define every set, graph, operator, parameter range, and edge/degenerate case explicitly.

## 2. Known Baseline and Verified Small Cases

List verified small instances (include exact verification method) and trivial bounds.

## 3. Open Problems / Target Theorems

1. **Open Problem 1**: State quantifiers, domain, and exact target statement.
2. **Open Problem 2**: Specify boundary/degenerate regimes and complexity model.
"""

EMPIRICAL_TEMPLATE = """# {title}

## 1. Research Question and Hypothesis

State the concrete scientific or modeling question and falsifiable hypothesis.

## 2. Data / Simulation Protocol and Leakage Boundaries

- **Modality / Domain**: (e.g., EEG/ECG/imaging, molecular scaffolds, sequences, time series, simulation)
- **Generalization Target**: {gen_target_line}
- **Sample Count & Class Balance**:
- **Anti-Leakage Split Key**: (e.g., `--group-col subject_id` / `scaffold_id` / `cluster_id` / `--time-col timestamp`)
- **Candidate Search & Holdout Access Plan**: (declare total candidate models/seeds, inner selection rule, and separate dev/regression split from one-shot final holdout)
- **Primary Evaluation Metrics**: (avoid Accuracy-only on imbalanced data; include group-wise or calibration metrics)
- **Negative Controls**: (e.g., Label Shuffle, confounder-only baseline, physical conservation law / analytical limit)

## 3. Clean Baseline and Known Failure Modes

Record the strong, leak-free baseline results (mean ± std across seeds) and specific failure groups/confounders.

## 4. Open Bottlenecks for Clean-Room Exploration

List concrete hypotheses or mechanisms to investigate without pasting raw training code.
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Initialize a PulseForge lab directory.")
    parser.add_argument("lab_dir", help="Target lab directory path.")
    parser.add_argument("--track", required=True, choices=("formal", "empirical"))
    parser.add_argument("--title", default="", help="Optional title for CRYSTAL_stage0.md.")
    parser.add_argument(
        "--generalization-target",
        choices=VALID_GENERALIZATION_TARGETS,
        default="",
        help="Optional declared generalization target recorded in lab_metadata.json and CRYSTAL_stage0.md.",
    )
    args = parser.parse_args(argv)

    if args.track == "formal" and args.generalization_target:
        print(
            "CONFLICT: --generalization-target is only applicable to '--track empirical', not '--track formal'.",
            file=sys.stderr,
        )
        return 1

    lab_dir = pathlib.Path(args.lab_dir).resolve()
    meta_path = lab_dir / "lab_metadata.json"
    if meta_path.is_file():
        try:
            existing_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"ERROR: Existing lab_metadata.json is unreadable ({meta_path}): {exc}", file=sys.stderr)
            return 1
        if isinstance(existing_meta, dict):
            prev_track = existing_meta.get("track")
            if prev_track and prev_track != args.track:
                print(
                    f"CONFLICT: Lab already initialized with track='{prev_track}' (requested '{args.track}'). "
                    "Leaving existing files untouched.",
                    file=sys.stderr,
                )
                return 1
            prev_target = existing_meta.get("generalization_target") or ""
            req_target = args.generalization_target or ""
            if req_target and prev_target and req_target != prev_target:
                print(
                    f"CONFLICT: Lab already initialized with generalization_target='{prev_target}' "
                    f"(requested '{req_target}'). Leaving existing files untouched.",
                    file=sys.stderr,
                )
                return 1
            if req_target and not prev_target:
                print(
                    f"CONFLICT: Lab already initialized without generalization_target "
                    f"(requested '{req_target}'). Leaving existing files untouched.",
                    file=sys.stderr,
                )
                return 1

    for sub in ("sealed_oracle", "manifests", "stage1_solver"):
        (lab_dir / sub).mkdir(parents=True, exist_ok=True)

    default_title = (
        "Crystal Problem Specification (Formal Track)"
        if args.track == "formal"
        else "Crystal Problem Specification (Empirical Track)"
    )
    eff_title = args.title or default_title

    crystal_path = lab_dir / "CRYSTAL_stage0.md"
    if crystal_path.exists():
        print(f"SKIP: {crystal_path} already exists (leaving untouched).")
    else:
        gen_target_line = (
            args.generalization_target
            if args.generalization_target
            else "(choose: within_subject_windows / new_subject / new_group / new_device / future_time / iid_sample)"
        )
        if args.track == "formal":
            body = FORMAL_TEMPLATE.format(title=eff_title)
        else:
            body = EMPIRICAL_TEMPLATE.format(title=eff_title, gen_target_line=gen_target_line)
        crystal_path.write_text(body, encoding="utf-8")
        print(f"CREATED: {crystal_path}")

    if not meta_path.exists():
        meta = {
            "schema": "pulse-forge.lab-meta.v1",
            "track": args.track,
            "title": eff_title,
            "generalization_target": args.generalization_target or None,
            "created_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"LAB_READY: {lab_dir} (track={args.track})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
