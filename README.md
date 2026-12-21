# PulseForge（脉冲锻炉）

[English](./README.en.md) | 简体中文

面向 **Antigravity + OpenAI Codex CLI** 的跨平台脉冲式双模态科研引擎，用于组织高难度数学证明、算法突破、形式化验证（如 Lean 4）与高可靠性底层系统研究。

它通过物理隔离的工作目录、外部只读 SHA-256 硬考卷以及严格正交的三角色会话（`spark` / `solver` / `auditor`），把“自由发散找突破”和“严格收敛防作弊”拆开再咬合。

```mermaid
flowchart LR
    A["第一拍：泥潭提纯<br/>写 CRYSTAL.md + 封印考卷"] --> B["第二拍：净室点火<br/>Mode B: --role spark"]
    B --> C["第三拍：查新筛种<br/>文献证伪 + 拍板路线"]
    C --> D["第四拍：重装收敛<br/>Mode A: --role solver"]
    D --> E["双盲红队审计<br/>--role auditor"]
    E -->|"🟢 绿灯放行"| A
    E -->|"🔴/🟡 打回修补"| D
```

## 核心特性

- **双模态脉冲交替**：避免单一“闭口填表”锁死创造力，也避免纯“自由漫谈”在退化边界藏反例。
- **物理防作弊硬考卷**：`seal_oracle.py` 生成确定性 SHA-256 清单、设置操作系统只读权限（POSIX 保留可执行位，Windows 设只读属性，安全跳过 symlink 与 Windows Directory Junction），并在调度前后执行 `PREFLIGHT` / `POSTFLIGHT` 双重校验。
- **全平台零依赖调度**：`invoke_research_codex.py` 仅使用 Python 3.10+ 标准库，原生支持 **Windows / macOS / Linux**，在 Windows 下直调 `node.exe` + `codex.js` 绕开 `cmd.exe` 引号二次解析坑；另附等价 PowerShell 脚本 `invoke_research_codex.ps1`。
- **新旧版 Codex CLI 自动兼容**：自动探测 `codex exec --help`，新版使用 `--approve-for-me`，旧版自动回退兼容模式；默认沿用本机 `~/.codex/config.toml` 的模型与推理配置。
- **抽象子代理模型别名**：文档使用平台抽象档位（长驻副总师 `inherit` / `pro`，轻量级轻骑兵与哨兵 `flash`），不绑死特定模型代号，随平台更新自动升级。
- **精确 UUID 会话续接**：每次调用自动保存 `logs/stream_<Tag>.jsonl`、`logs/final_<Tag>.md`、`logs/stderr_<Tag>.log` 与记录真实 `thread_id` 的 `logs/session_<Tag>.json`，多路并行绝不串线。

## 环境要求

- **Python 3.10+**（运行校验脚本时请勿加 `-O`，以保留 `assert`）
- **Node.js** 与 **OpenAI Codex CLI**：
  ```bash
  npm install -g @openai/codex
  codex login
  ```
  （若浏览器回调未弹出，可使用 `codex login --device-auth` 或配置 `OPENAI_API_KEY` 环境变量。）

## 安装方式

### 方式 A：作为 Antigravity Plugin 整体安装（推荐）

将本仓库克隆或解压到 Antigravity 全局插件目录：

- **macOS / Linux**：`~/.gemini/config/plugins/pulse-forge`
- **Windows**：`%USERPROFILE%\.gemini\config\plugins\pulse-forge`

```bash
# macOS / Linux
git clone https://github.com/beacon-of-science/pulse-forge.git ~/.gemini/config/plugins/pulse-forge

# Windows (PowerShell)
git clone https://github.com/beacon-of-science/pulse-forge.git "$env:USERPROFILE\.gemini\config\plugins\pulse-forge"
```

重启或打开新对话后即可在插件列表中看到 `PulseForge`，技能自动就绪。

### 方式 B：仅作为独立 Skill 安装

将本仓库中的 `skills/pulse-forge/` 目录复制到：

- **macOS / Linux**：`~/.gemini/config/skills/pulse-forge`
- **Windows**：`%USERPROFILE%\.gemini\config\skills\pulse-forge`
- **项目级**：`<PROJECT_ROOT>/.agents/skills/pulse-forge`

## 快速上手

记 `<SKILL_DIR>` 为 `pulse-forge` 技能的实际安装路径（Windows 下将 `python3` 换为 `python`）：

### 1. 封印外部只读硬考卷

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_oracle.py" \
  seal "<ORACLE_DIR>" \
  --out "<MANIFEST_OUT>/oracle_manifest.json" \
  --set-readonly
```

> 建议将 `oracle_manifest.json` 放在执行端工作目录之外。

### 2. 第二拍：净室极简点火（`spark`）

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T1" \
  --lab-root "<LAB_ROOT>" \
  --crystal-files "<LAB_ROOT>/CRYSTAL_stage0.md" \
  --prompt "请独立复算这份结晶稿的核心算例并查阅公开文献，指出先例与薄弱点，看看开放问题能否突破。"
```

按真实 `session_id` 续问（不要依赖 `--last`）：

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T2" \
  --lab-root "<LAB_ROOT>" \
  --work-dir "<SPARK_WORK_DIR>" \
  --resume-session-id "<SESSION_ID>" \
  --prompt "针对你提出的构造，写一个零依赖最小脚本穷举检查退化边界，并做负控测试。"
```

### 3. 第四拍：重装收敛（`solver`）与双盲红队审计（`auditor`）

```bash
# Solver 攻坚（绑定封印清单，前后自动校验）
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role solver \
  --tag "SOLVE_STAGE1" \
  --lab-root "<LAB_ROOT>" \
  --work-dir "<LAB_ROOT>/stage1_solver" \
  --sealed-manifest "<MANIFEST_OUT>/oracle_manifest.json" \
  --sandbox workspace-write \
  --prompt-file "<LAB_ROOT>/stage1_solver/prompt_solver.md"

# 独立双盲首席审稿官（自动隔离至 _independent_auditor/）
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role auditor \
  --tag "AUDIT_STAGE1" \
  --lab-root "<LAB_ROOT>" \
  --sealed-manifest "<MANIFEST_OUT>/oracle_manifest.json" \
  --sandbox workspace-write \
  --prompt-file "<LAB_ROOT>/audit_prompt_stage1.md"
```

## 安全与使用原则

- 默认运行于安全沙箱（`workspace-write` / `read-only`）；仅在明确可控环境且确需跨目录工具链时才显式使用 `--bypass-sandbox`。
- `IDENTITY_SHIELD` 默认开启（防暴露 AI 身份干扰科研语境）；若课题本身涉及 AI/Agent 评估，可显式传 `--allow-ai-identity`。
- **文献查新红线**：联网检索只能用来证伪（确认已有先例），严禁将“未检索到”直接等同于无人区原创确证。

## 本地自测

本项目内置零依赖冒烟测试（覆盖考卷封印/篡改/symlink 防循环、三角色调度、新旧版 CLI 参数探测、身份护栏与前后完整性阻断）：

```bash
python3 -B -X utf8 -m unittest discover -s tests -v
```

## 开源许可

本项目基于 [MIT License](./LICENSE) 开源（Copyright (c) 2026 科学の灯塔）。
