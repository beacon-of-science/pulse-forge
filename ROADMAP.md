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
- [x] **实证样板间**：替换早期合成样例为两套真实公开 Zenodo 数据集实测档案——`examples/empirical-smarted/`（Zenodo `6900984`，假高分拦截与 `R1 -> R2` 闭环）与 `examples/empirical-qol-stress/`（Zenodo `24345701`，官方重复泄漏去重与 `L3` 独立信号验证）。
- [x] **理论数学样板间**：整理脱敏后的 `C_n(1, d)` 四拍样例补入 `examples/formal-circulant/`。

## v1.1.1 — 工程稳健化与实证负控工具化（已完成）

- [x] **`scripts/seal_split.py` 多折 CV 支持**：新增 `--fold-col` 与 `--ordered-folds`，支持 `fold_assignment`（GroupKFold/LOSO）与 `explicit_folds` 逐折防泄漏校验。
- [x] **`scripts/eval_controls.py`**：零依赖双侧置换检验（`permutation`）、双侧 Label-Shuffle 核验（`null-check`）与预测塌缩检测（`collapse-check`）。
- [x] **`invoke_research_codex.ps1` 功能对齐**：同步 `-Stance`、`-MaxMinutes`、`-IdleTimeout` 与 `split-seal.v1` 自动分派，并在 CI 增加 Windows `.ps1` AST 语法检查与目录联接实测。

## v1.2 — 辩证对抗闭环（已完成）

- [x] **双净室正反平行对撞（`scripts/dialectic_spark.py`）**：
  - 理论轨：`prover` vs `refuter`。
  - 实证轨：`proposer` vs `confounder-hunter`。
- [x] **结构化审计裁决（`scripts/audit_verdict.py`）**：要求 `auditor` 同步输出 `audit_verdict_<TAG>.json`（灯色、`L1–L5` 等级、阻断项与可复现反例命令），内置一致性校验与销账提示词生成。
- [x] **反例与失败样例滚雪球回流（`scripts/evolve_oracle.py`）**：将已确认的真反例或泄漏检查追加封印进下一版只读考卷（`oracle_v2`），记录 `lineage` 并联动 `pulse_status.py` 汇总展示。

## v1.2.1 — 负控置换粒度与离群门禁加固（已完成）

- [x] **`eval_controls.py permutation --block-col`**：支持被试内整段（trial-block）标签互换置换，保留段内相关性并返回 `perm_granularity: "group_block"`。
- [x] **`eval_controls.py null-check --max-single-dev / --max-std`**：拦截 `[0.0, 1.0, 0.0, 1.0, 0.5]` 等均值居中但极端震荡的假阴性负控。

## v2.0 — 异构跨模型互审、Lean 4 硬闸门与防回溯锚点（已完成）

- [x] **极薄多后端适配器层（`scripts/_backends.py` + `scripts/invoke_research.py`）**：保持零第三方依赖，支持 `Codex CLI`、`Gemini CLI`、`OpenAI-compatible HTTP`（兼容 DeepSeek/Qwen/Ollama/vLLM 等）与 `Custom CLI` 异构互审；`dialectic_spark.py` 支持 `--pro-backend` / `--anti-backend` 正反不同模型对撞，并完整保留 `invoke_research_codex.py/.ps1` 向后兼容。
- [x] **理论轨编译器硬闸门（`scripts/verify_lean.py`）**：支持嵌套注释/字符串/撇号安全的 7 类违禁结构静态扫描、可选 `--cold-build` 冷构建与 `#print axioms` 白名单公理校验，输出 `pulse-forge.lean-verify.v1` 报告并联动 `pulse_status.py` 与 `audit_verdict.py`。
- [x] **防回溯完整性锚点（`scripts/_anchor.py`）**：`seal_oracle.py`、`seal_split.py` 与 `evolve_oracle.py` 统一计算确定性顶层 `root_hash`，支持 Git HEAD 绑定（`--anchor-git` / `--require-clean-git`）及只读链式回执（`--anchor-file` / `--prev-anchor`），并在调度前后与状态面板自动核验。

> 说明：非科研场景（如长篇写作、内容创作等）不并入本科研主仓，建议作为独立 workflow 另行维护，保持科研引擎简洁纯粹。

## v2.1 — 外部评测纠偏、可复现案例套件与入口精简（已完成）

- [x] **HTTP 后端显式内联题面（`_backends.py` / `invoke_research.py` / `dialectic_spark.py`）**：`openai-compat` 传入 `--crystal-files` / `--context-files` 时必须显式加 `--inline-files`，拒绝二进制/超限与静默漏发，并在会话元数据记录 `inlined_files`。
- [x] **双侧置换显著性与方向解耦（`eval_controls.py`）**：先按 `p_two_sided < alpha` 判显著性，再拆 `PASS` 与 `SIGNIFICANT_INVERSE`，显式标注 `evaluation_mode: "fixed_predictions"`。
- [x] **裁决否决权与状态分离（`audit_verdict.py`）**：强制 `OPEN P0 => RED`（拒绝 `P0 + YELLOW`），分开输出 `schema_valid`、`release_ready` 与 `closure_decision`。
- [x] **Lean 撇号定理名解析修复（`verify_lean.py`）**：按右侧固定短语定界，支持 `add_zero_demo'` 等合法带撇号定理名。
- [x] **两套公开实证案例可复跑套件**：在 `examples/empirical-smarted/` 与 `examples/empirical-qol-stress/` 补齐匿名派生 CSV、构建脚本与零依赖一键重训核验脚本 `reproduce.py`。
- [x] **精简 `SKILL.md` 入口**：压至百行以内，将命令行示例拆入 `references/cli_reference.md`，并补充“开发回归集 vs 结题终考集”规范。

## v2.1.1 — 跨表一致性强校验与续问边界收口（已完成）

- [x] **`eval_controls.py permutation --reference-file`**：支持逐行核对预测表与参考折分/特征表的主键集合、标签、分组、折号与 `[0, 1]` 概率边界。
- [x] **示例 `reproduce.py` 三表对齐与 RR 敏感性**：`SMARTED` 与 `QoL_Stress` 复现脚本在训练前强制校验三表逐行一致性；`SMARTED` 支持可选 `--raw-dir` 复算仅保留相邻有效 RR 差分的敏感性结果。
- [x] **HTTP 续问显式新题面透传**：`invoke_research.py` 在 `--resume-session-id` 续问时若显式传入 `--crystal-files`，不再静默跳过，改为按本轮显式文件拷贝或内联发送。
- [x] **文档口径与 Shell 引号修复**：修正 `cli_reference.md` 中 `helper_thm'` 的 Bash 引号，准确区分 `QoL_Stress` 重复组数/对数/涉及人数/连通组/剔除人数（`14 组 / 18 对 / 15 人 / 7 连通组 / 剔除 8 人`），并列标注置换随机流 p 值。

## v2.2 — 实验预检、连续窗口防重叠、命题签名守卫与证据绑定结项（已完成）

- [x] **`scripts/preflight.py`**：零依赖开跑前设计体检（组间/配对独立交换单位的理论精确 p 下界、分折单类检查、标签与顺序因素共线探针、半开时间区间 `[start, end)` 重叠与最小间隔检查）。
- [x] **`scripts/seal_split.py` 连续时间窗与安全间隔**：新增 `--time-end-col`、`--time-source-col` 与 `--embargo`，拦截同一录制内滑动窗重叠与跨折区间重叠。
- [x] **`scripts/eval_controls.py` 置换防呆与同折对比**：`--perm-mode auto` 随 `--group-col` 自动对齐组粒度、拦截退化不可动设计（`INVALID_DESIGN`）、补全跨表校验防静默跳过，并新增 `compare` 子命令核查同折胜平负、指标方向冲突与多因素混杂变更。
- [x] **`scripts/verify_lean.py --expected-signatures`**：支持 `.json` / `.lean` 冻结命题签名契约，调用 Lean 内核拦截追加永假前提或弱化结论。
- [x] **`scripts/audit_verdict.py close --strict` 与 `scripts/pulse_status.py`**：区分空状态（`NONE`）、待修订（`REVISION_REQUIRED`）、缺材料（`INCOMPLETE`）、过期/篡改（`STALE`）与可结项（`READY_TO_CLOSE`），防止无 `verified_claims` 或无清单的空壳绿灯自动结项。
- [x] **`scripts/invoke_research.py` 失败续问零污染**：先完成封印、权限与 HTTP 内联检查再落盘拷贝题面，同文件自拷贝安全跳过。
- [x] **示例科学表述与校验收紧**：`SMARTED` 与 `QoL_Stress` 的 `reproduce.py` 拒绝 `--n-refits < 1` 并核验共享 `trial`/`dup_cluster_id` 列；修正首页 `QoL_Stress` 组合模型归因表述并补充单因素消融读数。

## v2.2.1 — 结项聚合统一、精确配对置换计数与 Lean 报告新鲜度绑定（已完成）

- [x] **统一结项聚合函数（`audit_verdict.py` / `pulse_status.py`）**：`close` 与状态页共享 `evaluate_lab_closure`，同轮全体裁决聚合不受 `tag` 字典序影响（任一 `RED`/`P0` 必否决）；严格模式要求显式 `evidence_files` 并自动核对主张文本与 JSON 指标文件的数值一致性（篡改后报 `STALE`）。
- [x] **Lean 报告哈希绑定与契约加固（`verify_lean.py`）**：记录 `target_file_hashes` 与 `signature_contract_sha256` 拦截旧报告顶替新源码/新失败；拒绝纯注释 `.lean` 空契约；将 JSON 契约的 `imports` 正确合并到文件最顶部。
- [x] **精确双侧固定分数置换（`eval_controls.py permutation`）**：小空间直接枚举、大规模两块配对自动走纯标准库折半动态规划（`exact_paired_dp`）；修复含固定层时的全局补集对称性判断，不再把极小正下界截成 `0.0`。
- [x] **原生 `null` 拦截与增强 `compare`（`eval_controls.py`）**：JSON `null` 主键/折号在字符串转换前直接拒绝；`compare` 新增 `delta_fold_mean_auroc`、`delta_within_fold_pair_weighted_auroc`、`POOLED_VS_FOLD_CONFLICT`、`NO_VALID_WITHIN_FOLD_AUROC`、阈值记录得失与同折配对人员排序转移矩阵。

## v2.2.2 — 词级数值绑定、多审稿保守聚合、Lean 声明式报告与精确置换边界加固（已完成）

- [x] **词级数值配对与严格 `claim_bindings` 校验（`audit_verdict.py`）**：阻止跨模型同名指标借值、同句指标互换与空/截断 JSON 静默放行；支持百分比、科学计数法、显式路径消歧与容差类型校验；补充 `template` 与 `cli_reference.md` 绑定示例。
- [x] **多审稿全局否决与最保守证据等级聚合（`audit_verdict.py`）**：`close --tag` 同步核查同轮全局裁决并标注 `closure_scope`，防止局部过滤绕过同轮 `RED` 否决；同轮多份绿灯按最低 `evidence_level` 聚合 `allowed_scope`，不再受 `tag` 字典序影响。
- [x] **Lean 声明式报告核验与部分覆盖率透明化（`verify_lean.py` / `audit_verdict.py`）**：仅核验裁决声明的 `lean_reports` / `evidence_files` 报告（并检查未声明的同哈希当前失败报告）；拒绝缺失 `target_file_hashes` 的旧版报告顶替重验；输出 `axioms_checked_theorems`、`signature_covered_theorems` 与 `uncovered_signatures`（支持 `--require-full-signature-coverage`）。
- [x] **精确置换硬边界与参数校验（`eval_controls.py permutation`）**：校验 `alpha`、`exact_limit`、`threshold`、`n_perms`；强制 `--p-mode exact` 超限时返回 `EXACT_UNAVAILABLE` 而不静默回退抽样；保留极小精确 `p_two_sided` 有效数字与分数字符串；禁止显式 Monte Carlo 越过已知精确下界报 `PASS`。

## v2.3.0 — 选模偏差置换、严格负控门禁、显式切分维度与访问审计（已完成）

- [x] **`eval_controls.py null-check --strict`**：参数前置校验，支持 `--strict` 在运行次数不足时返回 `INSUFFICIENT_RUNS`（退出码 `1`），检测并标记零方差重复分数（`ZERO_NULL_VARIANCE` / `DEGENERATE_CONSTANT_NULL_RUNS`）。
- [x] **`eval_controls.py selection-check` 与 `replay_nested_selection()`**：在同一批打乱标签上同步计算固定赢家 `naive_winner_p` 与全候选最大统计量 `reselect_max_p`，拦截纯噪声多候选筛优假显著（`SELECTION_BIAS_SIGNIFICANCE_LOST`）；支持多文件对齐与 `--fold-col` 折外选模回放，并在 `examples/empirical-qol-stress/reproduce.py` 接入可选 `--replay-selection`。
- [x] **`seal_split.py` 与 `init_lab.py` 泛化目标及已检/未检维度**：显式输出 `checked_dimensions` 与 `skipped_checks`，对未传 `--group-col` 但表头存在疑似分组列的情况告警（`UNCHECKED_POTENTIAL_GROUP_COLS`）；支持 `--generalization-target` 并在 `init_lab.py` 生成 `lab_metadata.json`（不传时保持既有 `root_hash` 不变）。
- [x] **会话封印状态与 `selection_audit` 结项守卫**：`invoke_research.py` 与 `pulse_status.py` 显式记录 `preflight_seal_check`、`postflight_seal_check`（`VERIFIED`/`SKIPPED`/`NOT_RUN`）及 `visible_inputs`；`audit_verdict.py` 支持可选 `selection_audit`，严格结项拦截多次访问 `final_holdout` 却申报 `L3+` 的裁决。

## v2.3.1 — 统计精度、证据绑定防绕过与审计落盘加固（已完成）

- [x] **`eval_controls.py` 选模置换与负控边界修复**：阻断将标签或结构列选入候选集（`SELECTION_TARGET_COLUMN_AS_SCORE`）；按尾部与补集对称性计算精确下界（五组配对右尾 `1/32`、双侧 `2/32`）并保留抽样值/精确分数/log10 与蒙特卡洛分辨率字段；统一全表与折外回放的 `Fraction` 目标函数；阻断未授权的跨折分组回放并提示表级回放无法隔离上游 OOF 间接泄漏；强制 `null-check` 校验 `[0, 1]`、拒绝布尔值、区分 `ZERO_NULL_VARIANCE` 与 `NEAR_ZERO_NULL_VARIANCE`、规范化 `replay_nested_selection()` 输入并统一单 JSON 错误出口。
- [x] **`audit_verdict.py` 与 `pulse_status.py` 证据绑定与保守封顶加固**：移除 `claim_bindings` 宽泛兜底覆盖并强制绑定文件位于 `evidence_files`；拦截自证式裁决与封装清单作为唯一证据（`SELF_REFERENTIAL_EVIDENCE` / `NO_SUBSTANTIVE_EVIDENCE`）；优先以非叶子路径段消歧同名指标并将同句未验证新指标升级为 `INCOMPLETE`；实现跨轮/多审稿人 `final_holdout` 访问聚合封顶并让 `--tag` 过滤继承全局保守等级；改用 `Decimal` 精确比较与严格布尔比较，不静默跳过错误 schema 的 `audit_verdict*.json`，面板透传 `warnings`、`visible_inputs`、`backend_exit_code` 并将缺失遗留检查标为 `UNKNOWN`。
- [x] **`seal_split.py`、`seal_oracle.py` 与 `init_lab.py` 严格校验**：改用 `csv.reader` 拦截重复表头、空列名与短/长行，严格拒绝结构列 `null`/`bool`/`NaN`/`Inf`；无序折点时间数据真实执行 `--embargo` 检查且仅在确有比较执行时写入 `checked_dimensions`；拦截 `--group-col` 覆盖结构列并重算 `cv_mode`；默认要求 64 位 `root_hash`（旧清单需显式传 `--allow-legacy-no-root-hash`）；`init_lab.py` 拒绝 `--track formal` 传入 `--generalization-target` 及已有元数据冲突。
- [x] **`_backends.py`、`invoke_research.py` 与 `invoke_research_codex.ps1` 审计落盘与跨端点拦截**：HTTP 续接持久化 `history_<sid>.meta.json`，跨端点复用历史附件须同时传 `--inline-files` 与 `--allow-cross-endpoint-resume`；校验所有后端 `--context-files`、区分申报与实际输入、启动前清理旧 `final_*.md` 并写 `PENDING` 记录；前后钉扎清单 SHA-256、`root_hash` 与目标，后验失败或身份变化时持久化 `state="FAILED"`、`exit_code=3`、`postflight_seal_check="FAILED"` 与 `backend_exit_code`。
