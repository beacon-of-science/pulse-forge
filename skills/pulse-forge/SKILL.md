---
name: pulse-forge
description: >-
  Use when tackling hard formal/math proofs, algorithm complexity, Lean 4
  verification, or empirical/ML studies vulnerable to data leakage, shortcuts,
  and confounders, or when running an independent audit on an existing research
  result. Do not use for simple single-step Q&A or routine app coding.
---

# PulseForge (`pulse-forge`)

双轨科研工作流：把“提点子（`spark`）”“写方案（`solver`）”“独立挑刺（`auditor`）”拆进彼此隔离的目录与会话，并对测试集和切分上锁只读，支持 `codex` / `gemini` / `openai-compat` / `custom-cmd` 异构互审。

## 1. 何时启用与如何选轨

- **理论与形式化轨（`formal`）**：数学证明、算法边界、密码学、Lean 4 / Coq / SMT 验证。
- **实证与机器学习轨（`empirical`）**：生物医学信号与影像、化学材料、生信、时序预测、通用建模。
- **单次独立审稿轻量入口**：如果手头已有代码、证明或预测表，不需要硬走全四拍——直接单独跑一轮 `auditor`，配上 `verify_lean.py`（含 `--expected-signatures` 冻结题面）或 `preflight.py` + `seal_split.py` + `eval_controls.py`（实证）即可。

## 2. 四拍循环与停止准则

1. **体检、提纯并上锁**：先用 `preflight.py` 检查数据表的独立交换单位分辨率、顺序共线与时间窗口边界；把核心问题压成 1–5 页自包含 `CRYSTAL.md`，把考卷、切分（含 `--time-end-col` / `--embargo`）与定理签名契约用 `seal_oracle.py` / `seal_split.py` 锁为只读（建议加 `--anchor-git` 与 `--anchor-file` 生成防回溯回执链）。
2. **净室点火（`spark`）**：新建只放 `CRYSTAL.md` 的空目录，不给旧源码和长清单，用 1–4 句简短追问自由探路（可用 `dialectic_spark.py` 正反双净室对撞）。
3. **查新筛种**：检索公开文献排除已有先例。**未搜到先例不等于原创证明**，须复核专业数据库后再投入重装攻坚。
4. **求解与独立审稿（`solver` + `auditor`）**：对着只读考卷完成证明或实验；另开隔离目录的 `auditor` 独立写反例核查并输出 `audit_verdict_<TAG>.json`。

**何时停手**：
- 裁决满足 `release_ready=true` 且通过 `audit_verdict.py close <LAB_ROOT> --strict` 实时核验（清单、锚点回执、证据文件与 `verified_claims` 均在位）方可结项；
- 若受原始实验设计硬上限约束（例如固定顺序无法分离时间效应），诚实把证据等级封顶在 `L2/L3` 结项，不强行吹高；
- 检出无法修复的致命真反例、或连续两轮无实质增益时，立即刹车换向。

## 3. 核心护栏与可配置项

- **硬护栏**：
  - 严禁让 `solver` 改写考卷，严禁触碰已封存历史目录（追加反例走 `evolve_oracle.py`）；
  - `spark` 单轮提问保持 `<= 600` 字符，避免长契约压死发散思路；
  - `audit_verdict.py` 强制 `OPEN P0 => RED`（一票否决），将 `schema_valid` 与 `release_ready` 分离，禁止空 `verified_claims` 绿灯自动结项；
  - `eval_controls.py permutation` 传 `--group-col` 默认走组置换，退化无可动单位时直接返回 `INVALID_DESIGN`；`compare` 标出多因素混杂改动与指标方向冲突；
  - HTTP 纯文本后端（`openai-compat`）无本地读文件工具：传 `--crystal-files` / `--context-files` 时必须显式加 `--inline-files` 确认发送可读 UTF-8 文本，拒绝二进制与静默漏发；API Key 仅从环境变量读取且永不落盘。
- **可选配置**（按场景显式指定，不写死）：
  - 后端与模型：`--backend` / `--model` / `--pro-backend` / `--anti-backend`；
  - 熔断与巡检：`--max-minutes` / `--idle-timeout` 及长时任务巡检周期；
  - 提问口吻：默认开启人类第一人称 `IDENTITY_SHIELD`，研究 AI/Agent 本身时加 `--allow-ai-identity` 关闭。

## 4. 按需加载参考手册

- 完整命令行速查与参数表：[cli_reference.md](./references/cli_reference.md)
- 净室 `spark` 与纯数学 `solver` 提问模板：[prompt_protocols.md](./references/prompt_protocols.md)
- 理论轨审稿规范与 `L1–L5` 标尺：[auditor_rubric.md](./references/auditor_rubric.md)
- 实证轨防泄漏、回归集/终考集与负控协议：[empirical_science_protocol.md](./references/empirical_science_protocol.md)
- 实证轨审稿规范与 `L1–L5` 标尺：[auditor_empirical_rubric.md](./references/auditor_empirical_rubric.md)
- 长时多路任务子代理编组与巡检规程：[subagent_orchestration.md](./references/subagent_orchestration.md)
