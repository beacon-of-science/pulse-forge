# PulseForge

English | [简体中文](./README.md)

A cross-platform **dual-mode research orchestration engine** for **Antigravity + OpenAI Codex CLI**, designed for hard mathematics, theoretical computer science, formal verification (e.g., Lean 4), and high-reliability systems research.

It separates divergent exploration from rigorous verification through physically isolated working directories, OS read-only SHA-256 sealed oracles, and three orthogonal execution roles (`spark` / `solver` / `auditor`).

```mermaid
flowchart LR
    A["Beat 1: Purify & Seal<br/>CRYSTAL.md + SHA-256 Oracle"] --> B["Beat 2: Clean-Room Spark<br/>Mode B: --role spark"]
    B --> C["Beat 3: Prior-Art Screening<br/>Literature check & selection"]
    C --> D["Beat 4: Convergent Forging<br/>Mode A: --role solver"]
    D --> E["Double-Blind Audit<br/>--role auditor"]
    E -->|"Green Light"| A
    E -->|"Yellow / Red Fixes"| D
```

## Key Features

- **Pulsed Dual-Mode Loop**: Prevents over-specified prompts from stifling creative breakthroughs while ensuring candidate constructions face strict degenerate-boundary checks and adversarial auditing.
- **Physical SHA-256 Sealed Oracles**: `seal_oracle.py` creates deterministic SHA-256 manifests and applies OS read-only permissions (preserving execute bits on POSIX, setting read-only attributes on Windows, and safely skipping symlinks / Windows directory junctions). Enforces both `PREFLIGHT` and `POSTFLIGHT` checks.
- **Cross-Platform, Zero Dependencies**: `invoke_research_codex.py` uses Python 3.10+ stdlib only and works on **Windows, macOS, and Linux**. On Windows, it invokes `node.exe` + `codex.js` directly when encountering `codex.cmd`, avoiding `cmd.exe` quoting pitfalls. An equivalent PowerShell script (`invoke_research_codex.ps1`) is also included.
- **Codex CLI Version Auto-Detection**: Probes `codex exec --help` automatically (modern `--approve-for-me` vs. legacy fallback). Defaults to your local `~/.codex/config.toml` model and reasoning effort.
- **Abstract Subagent Model Aliases**: Documentation references platform-agnostic tiers (`inherit` / `pro` for heavyweight leads, `flash` for lightweight scouts and monitors) instead of hardcoded model names.
- **Exact UUID Session Recovery**: Every run records `logs/stream_<Tag>.jsonl`, `logs/final_<Tag>.md`, `logs/stderr_<Tag>.log`, and `logs/session_<Tag>.json` with the exact `thread_id` so parallel runs never collide.

## Prerequisites

- **Python 3.10+** (do not pass `-O` when running verification scripts so `assert` remains active)
- **Node.js** and **OpenAI Codex CLI**:
  ```bash
  npm install -g @openai/codex
  codex login
  ```
  (Alternatively, use `codex login --device-auth` or set `OPENAI_API_KEY`.)

## Installation

### Option A: Install as an Antigravity Plugin (Recommended)

Clone or extract this repository into your Antigravity plugins directory:

- **macOS / Linux**: `~/.gemini/config/plugins/pulse-forge`
- **Windows**: `%USERPROFILE%\.gemini\config\plugins\pulse-forge`

```bash
# macOS / Linux
git clone https://github.com/beacon-of-science/pulse-forge.git ~/.gemini/config/plugins/pulse-forge

# Windows (PowerShell)
git clone https://github.com/beacon-of-science/pulse-forge.git "$env:USERPROFILE\.gemini\config\plugins\pulse-forge"
```

Open a new conversation and `PulseForge` will be discovered automatically.

### Option B: Install as a Standalone Skill

Copy `skills/pulse-forge/` to:

- **macOS / Linux**: `~/.gemini/config/skills/pulse-forge`
- **Windows**: `%USERPROFILE%\.gemini\config\skills\pulse-forge`
- **Project-scoped**: `<PROJECT_ROOT>/.agents/skills/pulse-forge`

## Quick Start

Let `<SKILL_DIR>` be the installed path of `pulse-forge` (replace `python3` with `python` on Windows):

### 1. Seal an External Read-Only Oracle

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_oracle.py" \
  seal "<ORACLE_DIR>" \
  --out "<MANIFEST_OUT>/oracle_manifest.json" \
  --set-readonly
```

> Store `oracle_manifest.json` outside the solver's working directory.

### 2. Beat 2: Clean-Room Spark (`spark`)

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T1" \
  --lab-root "<LAB_ROOT>" \
  --crystal-files "<LAB_ROOT>/CRYSTAL_stage0.md" \
  --prompt "Independently recompute the small examples, check related literature, and evaluate whether the open problem admits a clean closed form or sharper bound."
```

Resume strictly by `session_id` (avoid `--last` in parallel runs):

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T2" \
  --lab-root "<LAB_ROOT>" \
  --work-dir "<SPARK_WORK_DIR>" \
  --resume-session-id "<SESSION_ID>" \
  --prompt "Stress-test the candidate construction with a zero-dependency script covering degenerate boundaries, plus a negative control with one guard removed."
```

### 3. Beat 4: Convergent Solver & Independent Auditor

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

## Safety & Research Integrity

- Runs sandboxed by default (`workspace-write` / `read-only`). Only pass `--bypass-sandbox` in controlled environments when cross-directory toolchains truly require it.
- `IDENTITY_SHIELD` is enabled by default to avoid biasing prompts with orchestrator identity; pass `--allow-ai-identity` when explicitly researching AI/agent systems.
- **Prior-art rule**: Web search can disprove novelty (by finding prior work), never prove originality by absence.

## Running Tests

Zero-dependency smoke tests cover oracle sealing/tamper detection, symlink safety, CLI flag probing, role isolation, identity shield behavior, and preflight integrity blocking:

```bash
python3 -B -X utf8 -m unittest discover -s tests -v
```

## License

Released under the [MIT License](./LICENSE) (Copyright (c) 2026 科学の灯塔).
