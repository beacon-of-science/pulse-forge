# 通用实证科研协议（Empirical & Experimental Track）

本协议将 PulseForge 四拍流程推广至**生物医学工程、化学与材料、生物信息学、物理/地学/时序预测、通用机器学习与系统性能基准**等实验科学领域。底层仍复用物理目录隔离、SHA-256 只读硬考卷、净室 `spark` 与独立双盲 `auditor`，仅将“考卷”与“证伪手段”替换为各实验学科的客观检验尺度。

---

## 1. 跨学科防泄漏与负控对照表

| 学科 / 模态 | 典型泄漏风险 | `seal_split.py` 强制约束 | 推荐核心指标 | 必做负控 / 物理核验 |
| --- | --- | --- | --- | --- |
| **生物医学工程**（EEG / ECG / EMG / 医学影像 / 临床） | 同一被试或病人的切片/窗口同时落入训练与测试 | `--group-col subject_id`（或 `patient_id`） | Subject-wise Macro-F1、AUROC、AUPRC、校准度 | Label Shuffle、Confounder-only（如仅用 `device_batch` / 伪影通道） |
| **化学与材料**（分子性质 / 催化 / 配方） | 同一分子骨架或母核散落训练与测试 | `--group-col scaffold_id` | RMSE/MAE、AUPRC、按骨架分层误差 | Label Shuffle、Y-scrambling |
| **生物信息学**（序列 / 蛋白 / 组学） | 高度同源序列或同一批次测序样本跨折 | `--group-col homology_cluster` 或 `batch_id` | Macro-F1、AUPRC、批次分层评估 | Label Shuffle、随机特征基线 |
| **物理 / 地学 / 时序 / 工业** | 未来时间步渗入训练或同一设备跨折 | `--time-col timestamp` 和/或 `--group-col device_id` | 时间窗口滚动误差、尾部误差 | 时间平移负控、基础守恒律与解析退化极限校验 |
| **通用 ML / 系统基准** | 重复样本、测试集早停/选参、弱基线 | `--id-col sample_id` + 冻结评测脚本 | 主任务指标 + 延迟/内存口径对齐 | Label Shuffle、消融对照 |

---

## 2. 四拍标准实验流程

### 第一拍：冻结切分、立干净强基线、写结晶稿

1. 使用 `init_lab.py <lab_dir> --track empirical` 初始化目录。
2. 确定唯一合法的防泄漏切分文件（CSV/TSV/JSON），运行 `seal_split.py seal ... --set-readonly` 校验零交集/严格时间单向性并锁定 SHA-256 与确定性 `root_hash`（多折 GroupKFold / LOSO 表可加 `--fold-col fold`，时序滚动折可加 `--ordered-folds`，推荐加 `--anchor-git` 与 `--anchor-file` 生成防回溯只读回执）；将评测脚本与冻结数据目录用 `seal_oracle.py seal ... --set-readonly` 一并上锁。**注意区分“开发期可多轮复查的回归集（dev/regression）”与“结题时仅开封一次的独立终考集（final holdout）”**：只读属性只能保护文件不被篡改，若研究者或模型反复看同一测试集分数调参，仍会产生自适应过拟合。
3. 先跑一个简单、无泄漏的强基线（例如线性模型、树模型或经典轻量神经网络），记录多种子均值 ± 标准差及失败分组特征，写入 1–2 页纯实验说明 `CRYSTAL_stage0.md`（不塞入冗长训练源码）。

### 第二拍：净室 `spark`（Mode B）

- 仅向空白净室拷入 `CRYSTAL_stage0.md`，提出 1–4 句简短问题（≤ 600 字符），引导模型从**数据生成机理、个体漂移、伪影/批次混杂、领域先验**提出可证伪假设，而不是盲目堆叠复杂模块。
- 续问按精确 `--resume-session-id` 进行，可追问最小消融设计与最危险的混杂/泄漏点。

### 第三拍：查新与物理合理性筛选

- 用文献检索核查候选方法是否已有成熟先例（例如跨被试标准化、欧氏对齐、域泛化去混杂等）；**未检索到不等于原创**。
- 评估算力成本与可证伪性，选定 1–2 条最清晰路线进入第四拍。

### 第四拍：重装收敛（`solver`）+ 独立红队审计（`auditor`）

`solver` 交付必须同时满足：
1. **严格隔离预处理**：归一化、滤波参数估计、过采样（SMOTE 等）、特征选择与阈值调优，一律仅在训练折（或严格定义的单样本/单无标签受试者内规则）上完成，严禁读取测试集标签或偷用跨测试集全局统计。
2. **强基线 + 多种子 + 单变量消融**：至少跑多个固定随机种子（如 5 个）报均值 ± 标准差；每项改进做单变量消融对比。
3. **必跑负控实验（推荐使用 `scripts/eval_controls.py`）**：
   - **双侧置换检验与 Label Shuffle 负控**：不要只用少量单侧阈值（例如 3 次 `mean AUROC <= 0.65` 会漏掉强反向捷径）。**必须区分两类检验**：`eval_controls.py permutation` 固定预测分数置换标签（`evaluation_mode: "fixed_predictions"`），仅检验分数与标签的对齐方向与显著性（先按 `p_two_sided < alpha` 判显著性，再输出 `PASS` / `SIGNIFICANT_INVERSE` / `NOT_SIGNIFICANT`；反向显著也可能是跨折符号翻反，不能单凭此断言存在数据捷径）；若要声称整条建模管线显著优于随机，必须做打乱训练标签后重新训练与交叉验证的管线级置换（建议 `>= 5` 次，推荐 `200–2000` 次）并用 `eval_controls.py null-check` 检查双侧偏差 `|mean - 0.5| <= 0.15`。
   - **Confounder-only 负控**（若数据含设备/批次/采样率等潜在混杂变量）：仅用混杂变量训练模型，揭示捷径学习风险。
   - **预测塌缩与极简基线检查**：若采用被试内无标签标准化等依赖多窗统计的变换，须补充“仅减均值”最小对照及 `eval_controls.py collapse-check`（如单窗推理是否退化为常数预测）。
4. **过外部只读考卷**：实测运行 `sealed_oracle/eval_oracle.py` 并通过 `seal_oracle.py` / `seal_split.py` 前后双重核验。
5. **交由独立 `auditor`（建议用异构 `--backend` 跨模型互审）按 [auditor_empirical_rubric.md](./auditor_empirical_rubric.md) 审计**，亮绿灯才算实验结论成立。

---

## 3. 候选搜索预算登记与选模偏差核验

当实验涉及多组模型、特征子集、随机种子或训练轮次筛选时，必须把选模过程纳入审计范围：

1. **声明泛化目标与检查范围**：使用 `init_lab.py --track empirical --generalization-target <target>` 与 `seal_split.py seal ... --generalization-target <target>` 显式登记目标（`within_subject_windows`、`new_subject`、`new_group`、`new_device`、`future_time` 或 `iid_sample`），核对 `checked_dimensions` 与 `skipped_checks`，避免把未启用的分组或时间检查误读为已通过。
2. **登记完整搜索空间与预算**：在裁决单的 `selection_audit` 中记录 `candidate_count`（含弃用候选、种子和轮次筛选次数）、`selection_method`、`evaluation_split_role`（`dev_regression` / `final_holdout` / `nested_cv`）、`holdout_access_count` 与 `equal_budget_baseline`；对比基线与新方法时须对齐调参预算，避免只把精调优胜者与单次弱基线对比。
3. **强制负控次数与选模置换校验**：自动化闸门调用 `eval_controls.py null-check --strict`（次数不足返 `INSUFFICIENT_RUNS`，零方差常数分数返 `FAIL`，极小非零波动单独标记 `NEAR_ZERO_NULL_VARIANCE`）；多候选预测表运行 `eval_controls.py selection-check`（在同一批打乱标签上比较固定赢家 `naive_winner_p` 与重选最大统计量 `reselect_max_p`，按检验尾部报告精确下界并保留抽样值与分数表示）。**边界说明**：固定候选矩阵置换只能校正已提交矩阵内的筛优，无法覆盖未提交的特征探索、早停轮次或丢弃候选；表级 `--fold-col` 回放（`oof_table_selection_only`）无法隔离上游 OOF 预测间接带入的外折标签影响。完整重训回放须调用 `replay_nested_selection()`（示例见 `examples/empirical-qol-stress/reproduce.py --replay-selection`），并确保传入回调本身不提前读取外折标签。
4. **终考集访问次数封顶**：若 `final_holdout` 被反复读取用于迭代调优（声明次数或跨轮 `split_id` 累计访问次数 `> 1`），应将其降级为 `dev_regression` 或在 `audit_verdict.py close --strict` 下将证据等级封顶在 `L2`。
