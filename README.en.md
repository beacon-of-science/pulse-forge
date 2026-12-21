# PulseForge

[![CI](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml/badge.svg)](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml)
![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)

[简体中文](./README.md) | English

A multi-stage research workflow for Antigravity and local OpenAI Codex CLI, aimed at math proofs, algorithm design, Lean 4 formalization, and low-level systems work.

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

## Sample run

The workflow was run end-to-end on computing the exact independence number `α(C_n(1, d))` of circulant graphs (`n ≥ 4`, `2 ≤ d ≤ floor(n/2)`):

| Stage | Record |
| --- | --- |
| 1. Distill & oracle | Seeded 5 deliberate errors in the problem note's example table; generated 417 ground-truth cases using two independent solvers, marked them read-only, and sealed them with SHA-256. |
| 2. Clean-room `spark` | Caught all 5 errors by brute force in the empty workspace, derived a unified extremal expression, exposed missing-candidate counterexamples at `(16, 6)` and `(20, 8)` via a negative control, and proposed an `O(log n)` algorithm using 2D Gauss lattice reduction. |
| 3. Prior-art check | Found published results for this graph family along with an existing `O(n)` algorithm, and separated known work from the scope of this experiment. |
| 4. `solver` & `auditor` | `solver` narrowed the search to at most 2 lattice lines (8 candidates) and passed the sealed oracle `417/417` (`1.22 ms`). An independent `auditor` wrote its own checks across all 841 graphs with `n ≤ 60`, 12,033 dual orientations, and integers up to 4,096 bits, assigning L3 pass while noting a regression blind spot on trillion-scale inputs, an unsupported wording claim in the screening note, and a 1-line (4-candidate) reduction when only the scalar value is needed. |

A final `seal_oracle.py verify` run confirmed the oracle remained unchanged.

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

- Orchestration and sealing scripts use only the Python standard library on Windows, macOS, and Linux. On Windows, `codex.cmd` is bypassed by running `node.exe` and `codex.js` directly to avoid `cmd.exe` quoting issues.
- The orchestrator probes `codex exec --help` to choose approval flags (`--approve-for-me` or legacy fallback) and leaves model and reasoning settings to `~/.codex/config.toml` unless explicitly overridden.
- Reference docs use abstract subagent tiers (`inherit` / `pro` and `flash`) instead of hardcoded model version names.
- Runs sandboxed by default (`--bypass-sandbox` is opt-in) and writes JSONL logs with exact `thread_id` metadata per run. Pass `--allow-ai-identity` to disable the default identity-shield prompt check when researching AI/agent systems.

## Layout and tests

```text
pulse-forge/
├── plugin.json
├── skills/pulse-forge/
│   ├── SKILL.md
│   ├── references/
│   └── scripts/
│       ├── seal_oracle.py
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
