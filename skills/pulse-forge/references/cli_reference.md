# PulseForge CLI 工具参考手册（按需加载）

记 `<SKILL_DIR>` 为本技能安装目录（Windows 将 `python3` 替换为 `python`，运行 Python 时**严禁加 `-O`**）。

## 1. 建棚与只读总览

```bash
# 初始化实验目录骨架（--track formal 或 empirical）
python3 -B -X utf8 "<SKILL_DIR>/scripts/init_lab.py" "<LAB_ROOT>" --track empirical --title "<课题标题>"

# 只读汇总会话（含 backend / stance）、封印（含 root_hash / lineage / anchor 回执）、裁决状态（NONE/REVISION_REQUIRED/INCOMPLETE/READY_TO_CLOSE）与 Lean 门禁状态
python3 -B -X utf8 "<SKILL_DIR>/scripts/pulse_status.py" "<LAB_ROOT>"

# 开跑前数据表只读预检（独立单位 p 下界、共线因素探针、半开时间区间 [start, end) 重叠与间隔）
python3 -B -X utf8 "<SKILL_DIR>/scripts/preflight.py" --demo
python3 -B -X utf8 "<SKILL_DIR>/scripts/preflight.py" "<windows.csv>" --mode paired --id-col window_id --group-col subject_id --block-col trial --probe trial_order
python3 -B -X utf8 "<SKILL_DIR>/scripts/preflight.py" "<epochs.csv>" --mode windows --id-col window_id --source-col recording --split-col split --start-col start --end-col end --gap 1.0
```

## 2. 封印、多折防泄漏与防回溯时间锚点

```bash
# 封印外部只读考卷目录（自动跳过 symlink / Windows 目录联接）
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_oracle.py" \
  seal "<ORACLE_DIR>" \
  --out "<MANIFEST_OUT>/oracle_manifest.json" \
  --anchor-git \
  --anchor-file "<MANIFEST_OUT>/oracle_manifest.anchor.json" \
  --set-readonly

# 跨学科多折 GroupKFold / LOSO 与连续时间窗防泄漏切分封印（支持 --generalization-target、--time-end-col / --time-source-col / --embargo，并显式列出 checked_dimensions / skipped_checks）
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_split.py" \
  seal "<cv_folds.csv>" \
  --out "<MANIFEST_OUT>/cv_manifest.json" \
  --generalization-target new_subject \
  --fold-col fold --id-col sample_id --group-col subject_id --label-col label \
  --time-col start --time-end-col end --time-source-col recording --embargo 1.0 \
  --anchor-file "<MANIFEST_OUT>/cv_manifest.anchor.json" \
  --set-readonly

# 独立核验封印与链式回执
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_oracle.py" verify "<ORACLE_DIR>" --manifest "<MANIFEST_OUT>/oracle_manifest.json" --anchor-file "<MANIFEST_OUT>/oracle_manifest.anchor.json"
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_split.py" verify --manifest "<MANIFEST_OUT>/cv_manifest.json" --anchor-file "<MANIFEST_OUT>/cv_manifest.anchor.json"

# 考卷单调进化（保留 v1 只读不动，追加反例生成 v2 并写 lineage / 回执链）
python3 -B -X utf8 "<SKILL_DIR>/scripts/evolve_oracle.py" \
  --base-manifest "<MANIFEST_OUT>/oracle_v1.json" \
  --add "<new_counterexample.py>" \
  --out-dir "<LAB_ROOT>/sealed_oracle_v2" \
  --manifest-out "<MANIFEST_OUT>/oracle_v2.json" \
  --anchor-file "<MANIFEST_OUT>/oracle_v2.anchor.json" \
  --prev-anchor "<MANIFEST_OUT>/oracle_v1.anchor.json" \
  --note "Added confirmed counterexamples" \
  --set-readonly
```

## 3. 负控统计、Lean 4 硬闸门与裁决校验

```bash
# 固定预测分数双侧置换（--perm-mode auto 自动对齐组粒度；--p-mode auto 小空间精确枚举、配对大空间折半 DP；退化无可动单位返 INVALID_DESIGN）
python3 -B -X utf8 "<SKILL_DIR>/scripts/eval_controls.py" permutation "<preds.csv>" --y-col y_true --score-col y_score --group-col subject_id --block-col trial --perm-mode auto --p-mode auto --n-perms 1999

# 同折配对模型比较（输出合并/折均/同折加权 AUROC 增量、方向冲突、阈值与个体配对得失及多因素消融提醒）
python3 -B -X utf8 "<SKILL_DIR>/scripts/eval_controls.py" compare "<cand_preds.csv>" --baseline-file "<base_preds.csv>" --id-col sample_id --group-col subject_id --fold-col fold --changed-factors eda_rate ecg_features

# 管线重训 Label-Shuffle 汇总核验（双侧均值 + 单次最大偏差 + 标准差门禁；--strict 强制足量次数并拒绝零方差常数分数）
python3 -B -X utf8 "<SKILL_DIR>/scripts/eval_controls.py" null-check --scores 0.47 0.52 0.49 0.54 0.48 --max-single-dev 0.25 --max-std 0.15 --strict

# 多候选选模偏差置换检验（单表宽矩阵 / 多文件对齐；--tail 支持 two-sided 或 right；--fold-col 仅做表级回放，若组跨折默认拒绝对齐）
python3 -B -X utf8 "<SKILL_DIR>/scripts/eval_controls.py" selection-check "<candidates.csv>" --y-col y_true --score-prefix cand_ --tail two-sided --fold-col fold --group-col subject_id --n-perms 999 --seed 42
python3 -B -X utf8 "<SKILL_DIR>/scripts/eval_controls.py" selection-check --candidate-files "<cand_base.csv>" "<cand_alt.csv>" --id-col record_id --y-col y_true --score-col y_score --group-col subject_id --tail right --n-perms 999 --seed 42

# 单窗常数预测塌缩检测
python3 -B -X utf8 "<SKILL_DIR>/scripts/eval_controls.py" collapse-check --input-file "<preds.csv>" --score-col y_score

# Lean 4 编译器硬闸门（静态违禁词 + 可选冷构建 + #print axioms 白名单 + 冻结签名契约防弱化）
python3 -B -X utf8 "<SKILL_DIR>/scripts/verify_lean.py" "<LEAN_PROJECT_OR_FILE>" \
  --cold-build \
  --expected-signatures "<ORACLE_DIR>/signatures.json" \
  --theorems main_theorem "helper_thm'" \
  --out "<LAB_ROOT>/lean_verify_stage1.json"

# 结构化裁决单与实时证据绑定结项（NONE / INCOMPLETE / STALE / REVISION_REQUIRED / READY_TO_CLOSE）
python3 -B -X utf8 "<SKILL_DIR>/scripts/audit_verdict.py" template --track empirical --tag "AUDIT_R1" --out "<AUDIT_DIR>/audit_verdict_R1.json"
python3 -B -X utf8 "<SKILL_DIR>/scripts/audit_verdict.py" validate "<AUDIT_DIR>/audit_verdict_R1.json"
python3 -B -X utf8 "<SKILL_DIR>/scripts/audit_verdict.py" close "<LAB_ROOT>" --strict
python3 -B -X utf8 "<SKILL_DIR>/scripts/audit_verdict.py" build-fix-prompt --verdict "<AUDIT_DIR>/audit_verdict_R1.json" --oracle-manifest "<MANIFEST_OUT>/oracle_v2.json" --out "<LAB_ROOT>/fix_prompt_r2.md"
```

### 严格结项的数值绑定与终考集封顶

`audit_verdict.py validate` 仅验证单份裁决单的结构、枚举、一致性与声明级 `declaration_ready`（兼容字段 `release_ready`）；只有 `audit_verdict.py close <LAB_ROOT> --strict` 才会现场核验封印清单、防回溯回执、独立证据文件（拒绝裁决自身或封装清单充当唯一证据）、跨轮/多审稿人终考集访问封顶与数值绑定。

在 `close --strict` 下，含数字的 `verified_claims` 的每个数值都必须通过显式 `claim_bindings` 或词级配对校验到 `evidence_files` 中的 JSON 指标叶子（同一句内出现未核验的新指标会直接返回 `INCOMPLETE`，不再仅发警告）。`claim_bindings` 中的 `file` 必须列在 `evidence_files` 内，且不支持无命中时兜底覆盖全部声明。涉及同名指标（如基线与候选模型均有 `auroc`）、百分比、科学计数法或显式舍入容差时，建议同时填写 `evidence_sha256` 与 `claim_bindings`（`file`、`field`、`expected` 为必填，`tol` 必须是非负有限数字，`claim` 可选为 0 基下标或原文）。

`selection_audit` 可选字段包括 `candidate_count`、`selection_method`、`evaluation_split_role`（`dev_regression` / `final_holdout` / `nested_cv`）、`split_id`（用于跨轮追踪同一终考集）、`holdout_access_count`（当角色为 `final_holdout` 时必须为正整数）与 `equal_budget_baseline`。同一 `split_id` 跨轮或同轮任一审稿人累计访问 `> 1` 次时，`L3+` 裁决在 `validate` 与 `close --strict` 均返 `STALE`（且 `--tag` 过滤始终继承全局最保守证据等级）。

单指标绑定示例：

```json
{
  "verified_claims": ["Accuracy = 80%", "perm_p = 6.8163e-4"],
  "evidence_files": ["metrics.json"],
  "evidence_sha256": {"metrics.json": "<sha256>"},
  "claim_bindings": [
    {"claim": 0, "file": "metrics.json", "field": "accuracy", "expected": 0.8, "tol": 0.005},
    {"claim": 1, "file": "metrics.json", "field": "perm_p", "expected": 0.00068163, "tol": 1e-8}
  ]
}
```

同名指标路径绑定示例（区分 `baseline.auroc` 与 `candidate.auroc`）：

```json
{
  "verified_claims": ["Candidate AUROC = 0.80"],
  "evidence_files": ["metrics.json"],
  "claim_bindings": [
    {"claim": 0, "file": "metrics.json", "field": "candidate.auroc", "expected": 0.8, "tol": 0.005}
  ]
}
```

形式化轨迹（`track: "formal"` 且 `lean_verified: true`）请在 `evidence_files` 或 `lean_reports` 中显式列出本轮签发的 `lean_verify_*.json`；若只冻结了部分定理签名，报告会在 `uncovered_signatures` 中列明未覆盖项（也可向 `verify_lean.py` 传 `--require-full-signature-coverage` 直接阻断）。

## 4. 异构多后端调度（`invoke_research.py` / `dialectic_spark.py`）

支持的后端：`codex`（默认）、`gemini`、`openai-compat`（DeepSeek / Qwen / Ollama / vLLM 等，密钥仅从环境变量读取且永不落盘）、`custom-cmd`（`shell=False`）。

```bash
# 单路净室 spark（codex / gemini 可直接读本地副本）
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research.py" \
  --backend codex --role spark --tag "SPARK_T1" \
  --lab-root "<LAB_ROOT>" --crystal-files "<LAB_ROOT>/CRYSTAL_stage0.md" \
  --prompt "独立复算算例并查文献，评估开放问题能不能直接做出来。"

# 精确按 session_id 续问（禁用 --last 防并发串线）
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research.py" \
  --backend codex --role spark --tag "SPARK_T2" \
  --lab-root "<LAB_ROOT>" --work-dir "<SPARK_WORK_DIR>" \
  --resume-session-id "<SESSION_ID>" \
  --prompt "写个零依赖脚本测退化边界，并去掉一层保护做负控检查。"

# HTTP 纯文本后端（openai-compat）带题面时必须显式传 --inline-files 确认外发 UTF-8 文本
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research.py" \
  --backend openai-compat --api-base "https://api.deepseek.com/v1" \
  --api-key-env DEEPSEEK_API_KEY --model "<MODEL_ID>" \
  --role spark --tag "SPARK_HTTP" --lab-root "<LAB_ROOT>" \
  --crystal-files "<LAB_ROOT>/CRYSTAL_stage0.md" --inline-files --max-inline-bytes 262144 \
  --prompt "独立核查这份题面中最容易出错的假设与混杂。"

# 注意：openai-compat 续接时若变更 --api-base，须显式传 --allow-cross-endpoint-resume（若历史含内联附件，还须同时传 --inline-files）。
# 会话元数据 visible_inputs 会分别记录 copied_crystal_files、referenced_context_files、inlined_files、historical_inlined_files 与 effective_sent_files；
# 对不含显式封印记录的遗留会话，pulse_status.py 会将缺失检查标为 UNKNOWN（DRY_RUN 后验标为 NOT_RUN）。

# 异构双净室正反对撞（若任一方使用 openai-compat，同样需显式传 --inline-files）
python3 -B -X utf8 "<SKILL_DIR>/scripts/dialectic_spark.py" \
  --track empirical --tag "DIA_MIX" --lab-root "<LAB_ROOT>" \
  --crystal-files "<LAB_ROOT>/CRYSTAL_stage0.md" \
  --pro-backend codex --anti-backend gemini

# solver 与独立 auditor（支持 --sealed-anchor 前后核验、--max-minutes 与 --idle-timeout 熔断）
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research.py" \
  --backend codex --role solver --tag "SOLVE_S1" \
  --lab-root "<LAB_ROOT>" --work-dir "<LAB_ROOT>/stage1_solver" \
  --sealed-manifest "<MANIFEST_OUT>/oracle_manifest.json" \
  --sealed-anchor "<MANIFEST_OUT>/oracle_manifest.anchor.json" \
  --sandbox workspace-write --max-minutes 30 --idle-timeout 300 \
  --prompt-file "<LAB_ROOT>/stage1_solver/prompt_solver.md"

python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research.py" \
  --backend gemini --role auditor --tag "AUDIT_S1" \
  --lab-root "<LAB_ROOT>" \
  --sealed-manifest "<MANIFEST_OUT>/oracle_manifest.json" \
  --sealed-anchor "<MANIFEST_OUT>/oracle_manifest.anchor.json" \
  --sandbox workspace-write \
  --prompt-file "<LAB_ROOT>/audit_prompt_s1.md"
```

向后兼容入口：`invoke_research_codex.py`（直接委托给 `invoke_research.py --backend codex`）与 Windows PowerShell `invoke_research_codex.ps1`（支持 `-SealedAnchor`）。
