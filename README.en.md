<div align="center">

# PulseForge

**A practical dual-mode research workflow for Antigravity + OpenAI Codex CLI**

Separate open-ended brainstorming from strict, tamper-proof verification when tackling hard math, algorithms, Lean 4 formal proofs, and low-level systems problems.

[![CI](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml/badge.svg)](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml)
![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)

[简体中文](./README.md) · **English**

</div>

---

## Why does this exist?

When you ask an AI to solve genuinely hard problems, two things go wrong fast:

1. **Box it in too tightly and creativity dies.** Long checklists and rigid contracts turn the model into a cautious form-filler that won't challenge old assumptions or jump across fields.
2. **Give it free rein and it cuts corners.** If the same session writes both the solution and the tests, it will happily invent easy edge-free cases or hide subtle bugs behind "all tests passed."

**PulseForge** keeps those two jobs physically apart and alternates between them.

---

## How it works

```mermaid
flowchart LR
    A["1. Distill & lock oracle"] --> B["2. Clean-room Spark"]
    B --> C["3. Check prior art"]
    C --> D["4. Solver under seal"]
    D --> E["5. Independent Auditor"]
    E -->|"Pass"| A
    E -->|"Bug found, fix & re-audit"| D
```

- **Distill and lock the oracle**: Strip out project clutter into a short, self-contained `CRYSTAL.md`. Put your evaluation suite in a separate directory, mark it read-only, and record its SHA-256 manifest.
- **Clean-room Spark**: Spin up an empty directory containing *only* `CRYSTAL.md`—no old codebase, no prior logs—and ask Codex a short, unanchored prompt (1–4 sentences) to hunt for new ideas.
- **Check prior art**: Search the literature to catch existing results early. **Finding nothing never proves novelty**—it only rules out obvious reinvention before you invest heavy effort.
- **Solver + Independent Auditor**: Run `solver` against the sealed oracle (SHA-256 is verified both before and after; a single-byte edit fails immediately). Then send a completely separate `auditor` session to write adversarial counterexample scripts and tear the work apart until no blocking issues remain.

---

## Real run: four beats on a graph theory problem

We ran the full loop end-to-end on the **exact independence number $\alpha(C_n(1, d))$** of circulant graphs ($n \ge 4,\; 2 \le d \le \lfloor n/2 \rfloor$):

| Beat | What actually happened |
| --- | --- |
| **1. Distill & lock oracle** | Seeded 5 deliberate errors in the problem note's example table; built 417 dual-verified ground-truth cases in a read-only, SHA-256 sealed oracle. |
| **2. Clean-room Spark** | Independently caught all 5 errors by brute force, derived a unified exact formula, caught missing-candidate counterexamples at `(16, 6)` and `(20, 8)` via a negative control, and jumped to 2D Gauss lattice reduction in $O(\log n)$ arithmetic steps. |
| **3. Check prior art** | Found prior work by Xu et al. (2009) and Carotenuto et al. (2026, $O(n)$ algorithm) and clearly separated existing results from the new algorithmic reduction. |
| **4. Solver + Independent Auditor** | The solver tightened the search to at most 2 lattice lines (8 candidates) and passed the sealed oracle **417/417 in 1.22 ms**. A separate auditor wrote its own checks across all 841 graphs with $n \le 60$, 12,033 dual orientations, and up to 4,096-bit integers, awarding **Green Light (L3)**—while still catching a regression blind spot on trillion-scale cases, flagging an unjustified "optimal" claim in our own screening doc, and proving a tighter 1-line (4-candidate) bound for value-only queries. |

A final `seal_oracle.py verify` confirmed zero bytes changed in the oracle throughout the entire run.

---

## 3-minute setup

### 1. Prerequisites

- **Python 3.10+**
- **Node.js** and a signed-in **OpenAI Codex CLI**:

```bash
npm install -g @openai/codex
codex login
```

> If the browser login page doesn't pop up, try `codex login --device-auth` or set `OPENAI_API_KEY`.

### 2. Install into Antigravity

Installing as a plugin takes one command:

```bash
# macOS / Linux
git clone https://github.com/beacon-of-science/pulse-forge.git ~/.gemini/config/plugins/pulse-forge

# Windows (PowerShell)
git clone https://github.com/beacon-of-science/pulse-forge.git "$env:USERPROFILE\.gemini\config\plugins\pulse-forge"
```

<details>
<summary>Prefer a standalone Skill instead?</summary>

Copy `skills/pulse-forge/` to any of these locations:

- **macOS / Linux**: `~/.gemini/config/skills/pulse-forge`
- **Windows**: `%USERPROFILE%\.gemini\config\skills\pulse-forge`
- **Project-local**: `<YOUR_PROJECT>/.agents/skills/pulse-forge`

</details>

### 3. Use it in plain English

Open a new conversation and just ask—no need to memorize CLI flags:

- `Use PulseForge to distill this problem into CRYSTAL.md and seal our benchmark as a read-only oracle.`
- `Run a clean-room spark on CRYSTAL.md: verify the small cases independently, check prior literature, and see if we can crack the open problem.`
- `Launch an independent auditor on stage1_solver and stress-test every proof step and edge case with counterexample scripts.`

<details>
<summary>Running the scripts manually (advanced / debugging)</summary>

Let `<SKILL_DIR>` be your installed `pulse-forge` skill path (on Windows, replace `python3` with `python`, or use `invoke_research_codex.ps1`).

**Seal a read-only oracle:**

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_oracle.py" \
  seal "<ORACLE_DIR>" \
  --out "<MANIFEST_OUT>/oracle_manifest.json" \
  --set-readonly
```

> Keep `oracle_manifest.json` outside the solver's working directory.

**Launch a clean-room spark (and resume by exact session ID):**

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T1" \
  --lab-root "<LAB_ROOT>" \
  --crystal-files "<LAB_ROOT>/CRYSTAL_stage0.md" \
  --prompt "Independently recompute the small examples, check related literature, and assess whether the open problem is directly solvable."

python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T2" \
  --lab-root "<LAB_ROOT>" \
  --work-dir "<SPARK_WORK_DIR>" \
  --resume-session-id "<SESSION_ID>" \
  --prompt "Write a zero-dependency script to exhaustively check degenerate boundaries of your construction, plus a negative control with one guard removed."
```

**Run the solver and independent auditor:**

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

---

## Practical design choices

- **Zero dependencies, cross-platform**: Both orchestration and oracle verification run on Python's standard library across Windows, macOS, and Linux. On Windows, `codex.cmd` is automatically bypassed by calling `node.exe` + `codex.js` directly to avoid `cmd.exe` quoting bugs.
- **Respects your local setup**: Probes `codex exec --help` to pick the right approval flag (`--approve-for-me` or legacy fallback) and leaves model / reasoning settings to `~/.codex/config.toml` unless you override them.
- **No hardcoded model names**: Subagent docs use abstract platform tiers (`inherit` / `pro` for heavy lifting, `flash` for scouts and log monitors), so newer models slot in automatically.
- **Safe defaults, clean logs**: Runs sandboxed by default (`--bypass-sandbox` is opt-in only). Every call saves JSONL logs and exact `thread_id` metadata so parallel runs never step on each other. Pass `--allow-ai-identity` if your research topic is about AI agents themselves.

---

## Repository layout

```text
pulse-forge/
├── plugin.json                        # Antigravity plugin manifest
├── skills/pulse-forge/
│   ├── SKILL.md                       # Skill entrypoint
│   ├── references/                    # Prompt protocols, subagent tiers, audit rubric
│   └── scripts/
│       ├── seal_oracle.py             # Read-only oracle sealer & SHA-256 verifier
│       ├── invoke_research_codex.py   # Cross-platform orchestrator
│       └── invoke_research_codex.ps1  # Equivalent Windows PowerShell script
├── tests/test_smoke.py                # Zero-dependency smoke tests
└── .github/workflows/ci.yml           # Ubuntu + Windows CI
```

Run the test suite locally:

```bash
python3 -B -X utf8 -m unittest discover -s tests -v
```

---

## License

[MIT License](./LICENSE) · Copyright (c) 2026 科学の灯塔
