# PulseForge

[![CI](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml/badge.svg)](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml)
![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)

[简体中文](./README.md) | English

A dual-track research workflow for Antigravity supporting OpenAI Codex CLI, Gemini CLI, OpenAI-compatible HTTP endpoints, and custom local CLIs, built for two kinds of work:

- **Math, algorithms, and formal verification (`formal`)**: proving theorems, designing faster algorithms, and writing Lean 4 checks.
- **Empirical and ML research (`empirical`)**: biomedical signals (EEG/ECG/EDA/imaging), chemistry and materials, bioinformatics, time-series forecasting, and general modeling studies.

## Why split the work up

When you use coding models for open-ended research, two things go wrong over and over:

1. **Over-specified prompts kill fresh ideas.** The more checklists and templates you hand the model upfront, the more it plays safe and fills in blanks instead of questioning assumptions.
2. **Writing the solution and grading it in the same session invites fake high scores.** It is far too easy to miss edge cases or quietly benefit from duplicate rows, time drift, or leaky splits.

PulseForge keeps it simple: **separate idea generation, implementation, and hostile review into isolated folders and sessions, and lock the benchmark files read-only.**

## How it works

```mermaid
flowchart LR
    A["1. Write short brief & lock tests"] --> B["2. Empty-room brainstorming"]
    B --> C["3. Check prior papers"]
    C --> D["4. Implement & prove"]
    D --> E["5. Independent review & counterexamples"]
    E -->|"Issues found: revise"| D
    E -->|"Checks pass"| A
```

1. **Write a short brief and lock the tests**: Distill the problem into a self-contained `CRYSTAL.md`. Put evaluation files and data splits in a separate read-only folder with SHA-256 hashes so nothing can be quietly altered later.
2. **Empty-room brainstorming (`spark`)**: Open a fresh directory containing only `CRYSTAL.md`—no old code, no long checklist—and ask 1–4 short questions. You can also launch two opposing rooms at once: one looking for a solution, the other hunting for flaws and shortcuts.
3. **Check prior papers**: Search published literature before spending heavy effort. Not finding a paper only means nothing turned up yet—it does not prove novelty.
4. **Solve and independently audit**: Build the proof or pipeline against the locked tests, then launch a separate `auditor` session in its own folder to write counterexample scripts and double-check everything until blocking issues are gone.

## Three public walkthroughs

All three walkthroughs below ran on real, public problems—no synthetic toy datasets. Each folder under `examples/` includes derived tables, zero-dependency reproduction scripts (`reproduce.py` / `alpha_formula.py`), and audit verdict JSONs. Both empirical folders also include builders to reconstruct derived CSVs from the original Zenodo releases (raw sensor downloads are not bundled in this repository).

### 1. Math & algorithms: circulant graph independence number ([`examples/formal-circulant/`](./examples/formal-circulant/))

Computing the exact independence number of circulant graphs `C_n(1, d)`:

- **Brief with planted traps**: Put 5 deliberate errors in the problem note's example table, and locked 417 ground-truth answers from two independent solvers as read-only files.
- **Empty-room run**: Working in an empty folder, the session caught all 5 errors by brute force, derived a unified formula, and proposed an `O(log n)` algorithm via 2D Gauss lattice reduction.
- **Prior-art check**: Found existing results and an `O(n)` algorithm in the literature, keeping known work separate from the experiment's scope.
- **Result**: Passed `417/417` locked cases in `1.22 ms`; an independent auditor checked all 841 graphs with `n ≤ 60` and integers up to 4,096 bits, passing the solution while flagging a large-input regression gap and one loose wording claim.

### 2. Catching fake high scores: SMARTED smartwatch emotion data ([`examples/empirical-smarted/`](./examples/empirical-smarted/))

Using the public [SMARTED dataset on Zenodo (6900984)](https://zenodo.org/records/6900984): 24 eligible participants (adults, young adults, and Parkinson's patients) wearing a Microsoft Band 2 through a fixed sequence (`rest 1 -> positive videos -> rest 2 -> negative videos`), yielding 501 non-overlapping 60 s windows with 5-fold cross-subject splits.

This run shows **how easily an unguarded pipeline fools itself**:

| Approach / Shortcut caught | Test AUC | Plain takeaway |
| --- | ---: | --- |
| Temperature-difference lookup trick | `0.947` | Because the two rest periods had different lengths, rounding decimals leaked which phase the row came from—zero emotion signal needed |
| Heart-rate length proxy | `0.777` | Decimal patterns from integer heart rates alone recovered rest-period length |
| Wrist movement during rest only | `0.682` | Even when no video played, participants moved differently in the two halves |
| Clean model with shortcuts stripped | **`0.526`** | Essentially a coin flip (`p = 0.713`); the auditor also found nearly half the window time had no video playing |

**Outcome**: Round 1 returned yellow with 8 issues (including a bug where the outer evaluator ignored a failed negative control, and a misleading `0.314` score caused by fold sign flips). After locking the new counterexamples into `oracle_v2` and fixing every issue, Round 2 cleared the run (**green, L2**): no reliable cross-subject emotion signal exists under this setup—far better than publishing a hollow high score.

### 3. Finding a real signal after cleaning bad data: QoL_Stress ([`examples/empirical-qol-stress/`](./examples/empirical-qol-stress/))

Using the public [QoL_Stress v1.1 dataset on Zenodo (24345701)](https://zenodo.org/records/24345701): single-lead ECG, wearable EDA, and anxiety questionnaires collected during a relaxation video and a stress task (game + Stroop).

Before final modeling, **two opposing empty-room sessions caught a major upstream flaw**: among 60 paired participants (`120` records) in the official v1.1 release, **14 groups of EDA recordings were byte-for-byte duplicates** (12 pairs and 2 triples = **18 equal-record pairs**, spanning **15 participants / 7 connected components**—simple lookup scored `AUC = 0.693`), plus 5 backward timestamp jumps.

Keeping one canonical participant per connected component (**dropping 8 participants**, leaving **52 unique participants / 104 unique EDA hashes**; dropping all 15 involved leaves 45), a genuine physiological signal held up:

| Setting | Test AUC | What it shows |
| --- | ---: | --- |
| Average EDA level only (matches authors' README) | `0.515` | Just like the dataset authors reported, average level shows no gap |
| Duration, valid fraction, age, device only | `0.613` | Nearly uncorrelated with the main model's predictions (`r = 0.031`) |
| **Single-record EDA variability (main model)** | **`0.657`** | Higher during stress for 78.8% (41/52) of participants; 2,000 refit swaps gave `p = 0.016` with stdlib seed 42 (archived NumPy RNG `p = 0.025`; same decision at `0.05`) |
| Drop every subject from any duplicate group (45 left) | **`0.652`** | Still holds after removing all cluster representatives |
| **EDA rate + ECG combined (single-record)** | **`0.678`** | On the preset 5 folds, jointly adding EDA rate and three ECG-related features raised AUROC from `0.657` to `0.678` while lowering Macro-F1 from `0.663` to `0.614`; gains vary across subject splits, so ECG's standalone contribution remains unconfirmed (cross-watch transfer `0.599 / 0.707`) |
| **EDA variability + data-quality controls** | **`0.706`** | After controlling for duration and valid fraction: partial **`r = 0.487`**, joint **`p = 0.00021`** (`OR = 3.64`) |
| Offline paired comparison within the same person* | **`0.824`** | *Requires both unlabeled recordings from the person; not a single-record online score |

**Outcome**: The independent auditor awarded **L3 evidence (yellow)**. The fluctuation signal survives deduplication and quality controls, while staying honest about the fixed `relax -> stress` session order and the non-significant questionnaire dose-response.

## Installation and usage

### Prerequisites

- Python 3.10+
- Node.js and an authenticated OpenAI Codex CLI:

```bash
npm install -g @openai/codex
codex login
```

If the browser does not open automatically, run `codex login --device-auth` or set `OPENAI_API_KEY`.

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

Copy `skills/pulse-forge/` into any of:

- macOS / Linux: `~/.gemini/config/skills/pulse-forge`
- Windows: `%USERPROFILE%\.gemini\config\skills\pulse-forge`
- Project directory: `<YOUR_PROJECT>/.agents/skills/pulse-forge`

</details>

### Prompt examples

Once installed, just ask in a new chat:

- `Use PulseForge to turn this project into CRYSTAL.md, split by subject, and lock the tests read-only.`
- `Run two opposing clean-room sparks on CRYSTAL.md: one proposing a clean model, one hunting for leakage and shortcuts.`
- `Run an independent auditor on stage1_solver with counterexample checks and output a structured verdict JSON.`

<details>
<summary>Manual CLI usage</summary>

Let `<SKILL_DIR>` be the installed `pulse-forge` skill path (on Windows, replace `python3` with `python`, or use `invoke_research_codex.ps1`).

Seal a read-only oracle (keep the manifest outside the solver working directory):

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
  --prompt "Recompute the small examples independently, check related papers, and assess whether the open problem is directly solvable."

python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T2" \
  --lab-root "<LAB_ROOT>" \
  --work-dir "<SPARK_WORK_DIR>" \
  --resume-session-id "<SESSION_ID>" \
  --prompt "Write a zero-dependency script testing edge cases of this idea, plus a negative control removing one safeguard."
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

## How it's built

- **Zero third-party dependencies**: All orchestration scripts, validators, and the `reproduce.py` walkthrough runners use only the Python standard library on Windows, macOS, and Linux, plus an equivalent PowerShell runner.
- **Cross-model review without vendor lock-in**: `invoke_research.py` supports `codex`, `gemini`, `openai-compat` (DeepSeek, Qwen, Ollama, vLLM, etc., reading API keys strictly from env vars without logging them; text context files require explicit `--inline-files` to avoid silent omission), and `custom-cmd`. Dual clean-room sparks can pit different models against each other.
- **Lean 4 compiler hard gate**: `verify_lean.py` strips comments, strings, and prime identifiers cleanly, statically catches `sorry`, `admit`, `axiom`, `native_decide`, `unsafe`, and friends, and supports cold builds, `#print axioms` allowlist checks (including primed theorem names), and `--expected-signatures` frozen theorem signature guards.
- **Anti-backdating anchor receipts**: Sealed manifests carry a deterministic top-level `root_hash`, optionally pinned to the current Git commit (`--anchor-git` / `--require-clean-git`) with chained read-only receipts (`--anchor-file` / `--prev-anchor`).
- **Built-in preflight, anti-leakage, and negative controls**: `preflight.py` checks exact p-value lower bounds for exchangeable units, collinear design factors, and window overlaps before training; `seal_split.py` enforces multi-fold group splits plus half-open `[start, end)` intervals with `--embargo`; `eval_controls.py` runs auto-grouped permutation tests (rejecting degenerate zero-move designs as `INVALID_DESIGN`), `compare` paired same-fold checks with multi-factor warnings, spread-guarded label-shuffle checks, and prediction collapse checks.
- **Closed review loop**: Parallel opposing brainstorm sessions (`dialectic_spark.py`), validated verdict JSONs (`OPEN P0 => RED`, blocking hollow `GREEN` verdicts without `verified_claims`, plus `close --strict` verifying live manifests and evidence files) with auto-generated fix briefs (`audit_verdict.py`), and monotonic oracle updates that keep older benchmarks untouched (`evolve_oracle.py`).
- **Sandboxed by default**: Cross-directory access is opt-in, and the default human-voice prompt check can be turned off when researching AI/agent behavior directly.

## Layout and tests

```text
pulse-forge/
├── plugin.json
├── ROADMAP.md
├── examples/
│   ├── formal-circulant/        # alpha_formula.py + crystal + README
│   ├── empirical-smarted/       # derived CSVs + reproduce.py + build_dataset.py + verdicts
│   └── empirical-qol-stress/    # derived CSVs + reproduce.py + build_qol_v2_dataset.py + verdict
├── skills/pulse-forge/
│   ├── SKILL.md
│   ├── references/
│   └── scripts/
│       ├── _anchor.py
│       ├── _backends.py
│       ├── init_lab.py
│       ├── seal_oracle.py
│       ├── seal_split.py
│       ├── preflight.py
│       ├── eval_controls.py
│       ├── verify_lean.py
│       ├── audit_verdict.py
│       ├── evolve_oracle.py
│       ├── dialectic_spark.py
│       ├── pulse_status.py
│       ├── invoke_research.py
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
