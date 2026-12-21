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
import pathlib
import sys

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
- **Sample Count & Class Balance**:
- **Anti-Leakage Split Key**: (e.g., `--group-col subject_id` / `scaffold_id` / `cluster_id` / `--time-col timestamp`)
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
    args = parser.parse_args(argv)

    lab_dir = pathlib.Path(args.lab_dir).resolve()
    for sub in ("sealed_oracle", "manifests", "stage1_solver"):
        (lab_dir / sub).mkdir(parents=True, exist_ok=True)

    crystal_path = lab_dir / "CRYSTAL_stage0.md"
    if crystal_path.exists():
        print(f"SKIP: {crystal_path} already exists (leaving untouched).")
    else:
        default_title = (
            "Crystal Problem Specification (Formal Track)"
            if args.track == "formal"
            else "Crystal Problem Specification (Empirical Track)"
        )
        tmpl = FORMAL_TEMPLATE if args.track == "formal" else EMPIRICAL_TEMPLATE
        crystal_path.write_text(tmpl.format(title=args.title or default_title), encoding="utf-8")
        print(f"CREATED: {crystal_path}")

    print(f"LAB_READY: {lab_dir} (track={args.track})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
