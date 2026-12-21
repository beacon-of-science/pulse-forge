# PulseForge

[![CI](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml/badge.svg)](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml)
![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)

[简体中文](./README.md) | English

A dual-track research workflow for Antigravity and local OpenAI Codex CLI:

- **Formal & Theoretical (`formal`)**: math proofs, algorithm design, Lean 4 formalization, and low-level systems invariants.
- **Empirical & Experimental (`empirical`)**: biomedical engineering (EEG/ECG/imaging/clinical), chemistry and materials, bioinformatics, physics/time-series, and general ML experiments.

## Background

When using models on research problems, two failure modes show up repeatedly:

- Over-specified prompts push the model toward filling in existing steps rather than questioning assumptions or trying another angle.
- Running solution authoring and test creation in the same session makes it easy to pick convenient test cases that skip degenerate boundaries.

PulseForge separates those stages across isolated directories, read-only benchmark files, and an independent audit session.

## Workflow

```mermaid
flowchart LR
    A["1. Distill & seal oracle"] --> B["2. Clean-room spark"]
    B --> C["3. Prior-art check"]
    C --> D["4. solver run"]
    D --> E["5. Independent auditor"]
    E -->|"Pass"| A
    E -->|"Revise"| D
```

1. **Distill and seal the oracle**: Reduce the problem to a short, self-contained `CRYSTAL.md`. Store evaluation files in a separate directory, mark them read-only, and record their SHA-256 manifest via `seal_oracle.py`.
2. **Clean-room `spark`**: Create an empty directory containing only `CRYSTAL.md`—no existing code or prior logs—and run Codex with a short prompt (1–4 sentences) without prescribing a proof path.
3. **Prior-art check**: Search published literature to rule out known results before investing heavy compute. Absence of search hits does not establish novelty.
4. **`solver` and independent `auditor`**: Run `solver` against the sealed oracle, verifying SHA-256 both before and after execution. Then run a separate `auditor` session under `_independent_auditor/` to write independent checks and counterexample scripts until no blocking defects remain.

## Sample runs (3 public benchmarks)

### 1. Formal track: exact independence number of circulant graphs `C_n(1, d)` (see [`examples/formal-circulant/`](./examples/formal-circulant/))

The workflow was run end-to-end on computing `α(C_n(1, d))` (`n ≥ 4`, `2 ≤ d ≤ floor(n/2)`):

| Stage | Record |
| --- | --- |
| 1. Distill & oracle | Seeded 5 deliberate errors in the problem note's example table; generated 417 ground-truth cases using two independent solvers, marked them read-only, and sealed them with SHA-256. |
| 2. Clean-room `spark` | Caught all 5 errors by brute force in the empty workspace, derived a unified extremal expression, exposed missing-candidate counterexamples at `(16, 6)` and `(20, 8)` via a negative control, and proposed an `O(log n)` algorithm using 2D Gauss lattice reduction. |
| 3. Prior-art check | Found published results for this graph family along with an existing `O(n)` algorithm, and separated known work from the scope of this experiment. |
| 4. `solver` & `auditor` | `solver` narrowed the search to at most 2 lattice lines (8 candidates) and passed the sealed oracle `417/417` (`1.22 ms`). An independent `auditor` wrote its own checks across all 841 graphs with `n ≤ 60`, 12,033 dual orientations, and integers up to 4,096 bits, assigning L3 pass while noting a regression blind spot on trillion-scale inputs, an unsupported wording claim in the screening note, and a 1-line (4-candidate) reduction when only the scalar value is needed. |

A final `seal_oracle.py verify` run confirmed the oracle remained unchanged.

### 2. Empirical track (catching shortcuts & hallucinations): SMARTED (Zenodo `6900984`, see [`examples/empirical-smarted/`](./examples/empirical-smarted/))

On the public multi-cohort smartwatch emotion dataset (`AG` 8 / `PwPD` 9 / `YG` 7, `24` eligible subjects, `501` 60 s non-overlapping windows, fixed order `Rest_1 -> Video_Positivi -> Rest_2 -> Video_Negativi`), locked with `seal_split.py --fold-col`:

| Setting / Exposed shortcut | OOF AUROC | Key finding |
| --- | ---: | --- |
| `q_delta` ST denominator lookup (`spark`) | `0.9473` | Quantization denominator of `rest_st_n` leaked via `0.01 °C` mean rounding (raw `q` `0.7667`) |
| HR length proxy (`auditor`) | `0.7772` | Recoverable from `hr_mean_delta` + `hr_std` |
| Resting-phase motion (`Rest_1` vs `Rest_2`) | `0.6823` | Non-video rest segments separate by movement (`p = 0.0350`) |
| `st_delta` (window-level perm `p = 0.0002`) | `0.6567` | Trial-block refit `p = 0.1020`; common `Rest_1` anchor collapses to `0.4961` (`p = 0.9366`) |
| `st_delta_equal_rest_last3` (LR OOF) | `0.3137` | Model-free raw delta was `0.5463` (exact `p = 0.5478`); `0.3137` was cross-fold sign mismatch |
| **Primary clean model (`gsr_log_plus_hrv_delta`)** | **`0.5258`** | `Macro-F1 = 0.5357`; 1,999 trial-block refits `p = 0.7130`; playback-aligned SAM valence `0.5502` |

`R1` issued `YELLOW / L2` (also catching `video.txt` covering only `52.35%` of window time and non-propagated control failure in `eval_oracle.py`). After evolving `oracle_v2` via `evolve_oracle.py` and closing all 8 issues, `R2` verified 23 fault-injection checks and returned **`GREEN / L2`**.

### 3. Empirical track (deduplication & L3 signal recovery): QoL_Stress v1.1 (Zenodo `24345701`, see [`examples/empirical-qol-stress/`](./examples/empirical-qol-stress/))

On the public single-lead ECG + wearable EDA stress dataset, parallel clean-room sparks (`dialectic_spark.py`) caught **14 identical duplicate EDA scan pairs** in the official v1.1 release (`8` duplicate subjects; zero-ML lookup `AUROC = 0.6932`), `5` backward timestamp jumps, and an interval-filter bug. Keeping `v1` untouched, we deduplicated by connected component to **`52` unique subjects (`104` unique SHA-256 EDA hashes)** and rebuilt `4–7 s` binned derivatives:

| Model / Control | OOF AUROC | Macro-F1 | PairWin | Key verification |
| --- | ---: | ---: | ---: | --- |
| `eda_scl_mean` (level baseline, README null) | `0.5152` | `0.5460` | `0.4808` | No detectable mean-level shift |
| 5-feature confounder (`dur/valid/n_samp/age/wire`) | `0.6128` | `0.6191` | `0.6154` | OOF prob `r = 0.0313` vs primary (nearly orthogonal) |
| **Primary single-record `eda_disp3_log1p`** | **`0.6568`** | **`0.6627`** | **`0.7885` (41/52)** | 95% CI `[0.5640, 0.7404]`; 2,000 refits `p = 0.02499` |
| Strict 45-subject sensitivity (drop dup reps) | **`0.6519`** | — | — | Holds after dropping every duplicate cluster |
| **Multimodal `ECG + EDA` (single-record)** | **`0.6775`** | `0.6141` | **`0.7885`** | Cross-watch transfer: `0.5992 / 0.7067` |
| **EDA dispersion + 2 QC features (auditor)** | **`0.7064`** | — | — | Partial **`r = 0.487`**, joint **`p = 0.000210`**, **`OR = 3.64`** |
| Offline paired centered `eda_disp3_log1p`* | **`0.8240`** | **`0.8077`** | **`0.8077` (42/52)** | *Uses 1:1 balanced-pair prior; offline diagnostic only |

The independent auditor issued **`YELLOW / L3`** (`0 P0`), honestly preserving the fixed `relax -> stress` protocol order and non-significant `STAI-S` dose-response (`p = 0.4767 / 0.2306`) as explicit scope boundaries.

## Installation and usage

### Prerequisites

- Python 3.10+
- Node.js and an authenticated OpenAI Codex CLI:

```bash
npm install -g @openai/codex
codex login
```

If the browser callback does not open, use `codex login --device-auth` or set `OPENAI_API_KEY`.

### Install into Antigravity

Install as a plugin:

```bash
# macOS / Linux
git clone https://github.com/beacon-of-science/pulse-forge.git ~/.gemini/config/plugins/pulse-forge

# Windows (PowerShell)
git clone https://github.com/beacon-of-science/pulse-forge.git "$env:USERPROFILE\.gemini\config\plugins\pulse-forge"
```

<details>
<summary>Install as a standalone Skill</summary>

Copy `skills/pulse-forge/` to any of:

- macOS / Linux: `~/.gemini/config/skills/pulse-forge`
- Windows: `%USERPROFILE%\.gemini\config\skills\pulse-forge`
- Project directory: `<YOUR_PROJECT>/.agents/skills/pulse-forge`

</details>

### Prompt examples

Once installed, invoke it directly from a new conversation:

- `Use PulseForge to distill this problem into CRYSTAL.md and seal our benchmark as a read-only oracle.`
- `Run a clean-room spark on CRYSTAL.md to recompute the small examples and check prior literature.`
- `Run an independent auditor on stage1_solver and test boundary cases with counterexample scripts.`

<details>
<summary>Manual CLI usage</summary>

Let `<SKILL_DIR>` be the installed `pulse-forge` skill path (on Windows, replace `python3` with `python`, or use `invoke_research_codex.ps1`).

Seal a read-only oracle (store the manifest outside the solver working directory):

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_oracle.py" \
  seal "<ORACLE_DIR>" \
  --out "<MANIFEST_OUT>/oracle_manifest.json" \
  --set-readonly
```

Clean-room `spark` and exact `session_id` resume:

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T1" \
  --lab-root "<LAB_ROOT>" \
  --crystal-files "<LAB_ROOT>/CRYSTAL_stage0.md" \
  --prompt "Recompute the small examples independently, search related literature, and assess whether the open problem is directly solvable."

python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T2" \
  --lab-root "<LAB_ROOT>" \
  --work-dir "<SPARK_WORK_DIR>" \
  --resume-session-id "<SESSION_ID>" \
  --prompt "Write a zero-dependency script checking degenerate boundaries of the construction, plus a negative control removing one guard."
```

`solver` and independent `auditor`:

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role solver \
  --tag "SOLVE_STAGE1" \
  --lab-root "<LAB_ROOT>" \
  --work-dir "<LAB_ROOT>/stage1_solver" \
  --sealed-manifest "<MANIFEST_OUT>/oracle_manifest.json" \
  --sandbox workspace-write \
  --prompt-file "<LAB_ROOT>/stage1_solver/prompt_solver.md"

python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role auditor \
  --tag "AUDIT_STAGE1" \
  --lab-root "<LAB_ROOT>" \
  --sealed-manifest "<MANIFEST_OUT>/oracle_manifest.json" \
  --sandbox workspace-write \
  --prompt-file "<LAB_ROOT>/audit_prompt_stage1.md"
```

</details>

## Implementation notes

- Orchestration and sealing scripts use only the Python standard library on Windows, macOS, and Linux. On Windows, `codex.cmd` is bypassed by running `node.exe` and `codex.js` directly to avoid `cmd.exe` quoting issues; `invoke_research_codex.ps1` matches Python parity for `-Stance`, `-MaxMinutes`, `-IdleTimeout`, and `split-seal.v1` dispatch.
- `seal_split.py` validates both single `train/val/test` tables and multi-fold CV tables (`--fold-col` for GroupKFold/LOSO and `--ordered-folds` for chronological folds); `eval_controls.py` provides two-sided permutation tests (`v1.2.1` adds `--block-col` trial-block swaps), two-sided Label-Shuffle checks (`v1.2.1` adds `--max-single-dev` / `--max-std` spread guards), and prediction-collapse detection.
- `v1.2` closes the dialectic loop: `dialectic_spark.py` launches parallel opposing clean-room sparks, `audit_verdict.py` validates `audit_verdict_<TAG>.json` consistency and builds severity-sorted fix prompts, and `evolve_oracle.py` appends confirmed counterexamples into a new read-only oracle with `lineage` metadata.
- The orchestrator probes `codex exec --help` to choose approval flags (`--approve-for-me` or legacy fallback) and leaves model and reasoning settings to `~/.codex/config.toml` unless explicitly overridden.
- Reference docs use abstract subagent tiers (`inherit` / `pro` and `flash`) instead of hardcoded model version names.
- Runs sandboxed by default (`--bypass-sandbox` is opt-in) and writes JSONL logs with exact `thread_id` metadata per run. Pass `--allow-ai-identity` to disable the default identity-shield prompt check when researching AI/agent systems.

## Layout and tests

```text
pulse-forge/
├── plugin.json
├── ROADMAP.md
├── examples/
│   ├── formal-circulant/
│   ├── empirical-smarted/
│   └── empirical-qol-stress/
├── skills/pulse-forge/
│   ├── SKILL.md
│   ├── references/
│   └── scripts/
│       ├── init_lab.py
│       ├── seal_oracle.py
│       ├── seal_split.py
│       ├── eval_controls.py
│       ├── audit_verdict.py
│       ├── evolve_oracle.py
│       ├── dialectic_spark.py
│       ├── pulse_status.py
│       ├── invoke_research_codex.py
│       └── invoke_research_codex.ps1
├── tests/test_smoke.py
└── .github/workflows/ci.yml
```

Run smoke tests:

```bash
python3 -B -X utf8 -m unittest discover -s tests -v
```

## License

[MIT License](./LICENSE) — Copyright (c) 2026 科学の灯塔
