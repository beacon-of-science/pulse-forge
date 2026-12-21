# PulseForge Roadmap

本文档记录 PulseForge 的阶段演进计划与当前完成状态。

## 核心定位：双轨通用科研引擎

- **Track 1 — Formal & Theoretical（理论与形式化科研）**：数学证明、算法复杂度、密码学与 Lean 4 / Coq / SMT 形式化验证。
- **Track 2 — Empirical & Experimental（通用实证与 ML 科研）**：生物医学工程（EEG/ECG/EMG、医学影像、临床预测）、化学与材料、生物信息学、物理/地学/时序预测、通用机器学习与系统性能基准。

## v1.1 — 通用实证科研轨（Empirical Track）与工程稳健化（已完成）

- [x] **`scripts/seal_split.py`**：零依赖跨学科防泄漏切分校验与 SHA-256 只读封印器（支持 `--id-col`、`--group-col`、`--time-col`、`--label-col`）。
- [x] **`references/empirical_science_protocol.md`**：通用实证四拍协议、跨学科防泄漏与负控对照表。
- [x] **`references/auditor_empirical_rubric.md`**：面向实验科学的 `L1–L5` 标尺与 `P0–P3` 审计清单。
- [x] **超时熔断**：`invoke_research_codex.py` 支持 `--max-minutes` 与 `--idle-timeout`（超时返回退出码 `124`），并自动分派 `oracle-seal.v1` / `split-seal.v1` 校验。
- [x] **`scripts/pulse_status.py`**：只读实验室状态面板（会话状态、耗时、token 用量、实时 manifest 核验）。
- [x] **`scripts/init_lab.py`**：支持 `--track formal` 与 `--track empirical` 一键初始化实验目录。
- [x] **实证样板间**：`examples/empirical-biosignal/`（合成多受试者生理信号 + 批次混杂反转完整四拍实测记录）。
- [ ] **理论数学样板间**：整理脱敏后的 `C_n(1, d)` 四拍样例补入 `examples/`。

## v1.2 — 辩证对抗闭环

- [ ] **双净室正反平行对撞**：
  - 理论轨：`spark-prover` vs `spark-refuter`。
  - 实证轨：`hypothesis-proposer` vs `confounder-hunter`。
- [ ] **结构化审计裁决**：要求 `auditor` 同步输出 `audit_verdict.json`（灯色、`L1–L5` 等级、阻断项与可复现反例命令）。
- [ ] **反例与失败样例滚雪球回流**：将已确认的真反例或泄漏检查追加封印进下一版只读考卷（`oracle_v2`），并按精确 `session_id` 驱动 `solver` 定向销账。

## v2.0 — 异构跨模型互审与生态扩展

- [ ] **极薄后端适配器层**：保持零第三方依赖，支持 Codex CLI、Claude Code CLI、Gemini CLI 异构互审。
- [ ] **理论轨编译器硬闸门**：新增 `verify_lean.py`（冷构建 + `#print axioms` + 违禁关键字静态拦截）。
- [ ] **微内核 + 扩展姐妹包**：远期非科研领域（深度写作、长篇叙事等）以独立姐妹插件复用微内核，保持科研主仓纯净。
