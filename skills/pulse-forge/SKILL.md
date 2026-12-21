---
name: pulse-forge
description: >-
  Cross-platform dual-track research engine supporting both Formal/Theoretical
  research (math proofs, algorithms, Lean 4 formal verification) and Empirical/
  Experimental science (biosignals/BME, chemistry, bioinfo, physics/TS, ML)
  with heterogeneous backends (Codex CLI, Gemini CLI, OpenAI-compatible HTTP,
  Custom CLI), anti-backdating SHA-256 anchor receipts, Lean 4 compiler hard
  gate, and independent double-blind auditing.
---

# PulseForge — 脉冲锻炉双模态科研引擎 (`pulse-forge`)

本技能将高难度**双轨科研任务**组织为一套**脉冲式发散—收敛四拍循环架构**，由 Antigravity 担任**主控架构师与最高验收官**，通过物理隔离的工作目录与精确 `SessionId` 调度多种异构后端（`codex` / `gemini` / `openai-compat` / `custom-cmd`）分饰三种严格正交的执行角色（`spark` / `solver` / `auditor`）：

- **Track 1 — Formal & Theoretical（理论与形式化轨）**：数学证明、算法复杂度、密码学与 Lean 4 / Coq / SMT 形式化验证。
- **Track 2 — Empirical & Experimental（通用实证与 ML 轨）**：生物医学工程（EEG/ECG/EMG、医学影像、临床预测）、化学与材料、生物信息学、物理/地学/时序预测、通用机器学习与系统基准（详情见 [empirical_science_protocol.md](./references/empirical_science_protocol.md)）。

## 1. 核心架构机理：为什么必须双模态脉冲交替

单一科研模式存在固有死穴：
- **纯主控闭口派工（Mode A 单独运行）的盲区**：主控把任务切得越细、交付契约卡得越死，执行端推理模型越会被锁死在“收敛填表态”，不敢推翻既有辅助引理或做大跨度跨文献跃迁；且若未将“出题权”与“解题权”物理隔离，执行端极易潜意识构造秩-1 或强耗散软算例“自己出题自己喂球”。
- **纯自由对话（Mode B 单独运行）的盲区**：在未经提纯的混沌工程代码上直接漫谈会滑向浅层常数修补；即便在干净靶点上迸发出高上限构造，其初稿通常仅覆盖小规模算例，极易在退化输入、平局边界或跨模块接缝处暗藏致命反例。

本技能通过**四拍脉冲循环**将两者的长板焊合、短板互锁：

1. **第一拍：泥潭提纯与考卷锁死（Mode A — 主控主导）**
   - 主控剥离业务杂讯与历史兼容代码，将核心矛盾提纯为 1–5 页定义精确、包含明确未解瓶颈/开放问题的**结晶文档**（`CRYSTAL_<stage>.md` 或阶段定稿 PDF/TeX）。
   - 主控使用 [seal_oracle.py](./scripts/seal_oracle.py) 建立外部只读硬考卷并生成 SHA-256 清单，物理剥夺执行端的改题权。
2. **第二拍：净室极简无锚点火（Mode B — `--role spark`）**
   - 每当产出一版干净结晶稿、撞上指数墙或留有上下界缺口（如 `#P-hard` 与 `PSPACE` 之间未闭合），通过 [invoke_research_codex.py](./scripts/invoke_research_codex.py) 启动 `--role spark`（Windows 下亦可使用同目录 [invoke_research_codex.ps1](./scripts/invoke_research_codex.ps1)）。
   - 脚本自动新建**零历史包袱的空白净室目录**，仅拷入结晶文档，严禁传入旧源码树，严禁写长篇交付清单，按 [prompt_protocols.md](./references/prompt_protocols.md) 施用**无预设路径的极简三连问**捕捞跨界构造火种（默认先开 1 个净室会话自动探路；需并发多路 Spark 前向用户简报）。
3. **第三拍：查新剥离与战略筛种（主控 + 用户协同裁决）**
   - 主控提取 `spark` 产出的候选构造与最小验证脚本，执行**公式级公开文献查重**（区分已有先例与真正无人区增量），评估改造代价，拍板选择：淘汰旧轮子、并入主线进第四拍锻打，或单开进阶专稿。注意：联网检索仅可用于证伪（确认已有先例），严禁将“未检索到”直接当作无人区原创证明，关键原创性定性须复核专业文献库。
4. **第四拍：重装收敛与双盲红队铸铁（Mode A — `--role solver` + `--role auditor`）**
   - 将选定火种拆解为**纯数学抽骨子题**（零工程背景干扰，汇总阶段再拉回真实机器语义接口），绑定只读封印考卷并行派发 `--role solver`，能机械化的核心代数/离散构件一律推入定理证明器内核（如 Lean 4，`sorryAx = 0`、零自定义公理、禁用手写 `native_decide / unsafe`）。
   - 交付前强制启动完全独立的第三方首席审稿官（`--role auditor`，规范见 [auditor_rubric.md](./references/auditor_rubric.md)），视一切 `REPORT_*.md` 与 `PASS` 日志为待审自述，用独立反例脚本剥皮挑刺，直至阻断项清零亮出 **🟢 绿灯**；随后凝结出新一代结晶稿，按需触发下一轮第二拍脉冲。

---

## 2. 铁律红线（全程强制执行）

1. **对外身份屏蔽（默认开启）**：发往 Codex / GPT 的 Prompt 默认采用第一人称人类项目负责人口吻（调度脚本内置 `IDENTITY_SHIELD` 静态拦截，命中即以退出码 `2` 阻断；如确有研究 AI/Agent 自身的场景，可显式传入 `--allow-ai-identity` / `-AllowAiIdentity`）。
2. **禁止给 `spark` 穿紧身衣**：`--role spark` 单轮提问控制在 **1–4 句（≤ 600 字符）**，只指明靶点与上限追问，不预设证明路线、不规定输出大纲。
3. **禁止让 `solver` 既当运动员又当裁判员**：`--role solver` 涉及算法或定理验证时，必须绑定由 `seal_oracle.py` 锁死的外部考卷或定理证明器内核检查，严禁凭自编软算例报捷。
4. **禁止触碰已封存历史树**：所有已获红队绿灯签发的阶段目录与 `_independent_auditor` 历史记录保持严格只读；新阶段一律另建 `stage<N>_...` 目录作业。遍历含镜像备份的审计树时必须使用 `seal_oracle.py`（自动跳过 symlink 与 Windows 目录联接 `Reparse Point`，防止自指死循环）。
5. **双层子代理护航与及时刹车**：严守主控上下文纯净度——预计 `< 8` 分钟的短任务直接依赖后台原生完成唤醒（零监测子代理）；长时并行攻坚全场仅派 **1 个** 7 分钟游标增量巡检的轻量级督导哨兵（`Model="flash"`，只带证据拉警报、绝不越权杀进程，收官自毁定时器）；重度源码抽骨、多轨数学合龙与顶刊执笔改稿委派长驻旗舰副总师（`Model="inherit"` / `"pro"`）隔离吞吐（完整规程见 [subagent_orchestration.md](./references/subagent_orchestration.md)）。一旦抓获喂球、死循环或边际收益枯竭，由主控果断刹车换向。

---

## 3. 标准工具调用速查（跨平台）

记 `<SKILL_DIR>` 为本技能实际安装目录：
- **macOS / Linux**：`~/.gemini/config/skills/pulse-forge`（或插件安装路径 `~/.gemini/config/plugins/pulse-forge/skills/pulse-forge`）
- **Windows**：`%USERPROFILE%\.gemini\config\skills\pulse-forge`（命令中将 `python3` 替换为 `python` 即可）
- **项目级安装**：`<PROJECT_ROOT>/.agents/skills/pulse-forge`

### 3.0 一键建棚（`init_lab.py`）与只读状态总览（`pulse_status.py`）

```bash
# 初始化双轨实验目录骨架（--track formal 或 empirical）
python3 -B -X utf8 "<SKILL_DIR>/scripts/init_lab.py" "<LAB_ROOT>" --track empirical --title "<课题标题>"

# 只读汇总全部会话状态（含 stance）、耗时、token 用量、manifest 核验（含 lineage）与审计裁决校验
python3 -B -X utf8 "<SKILL_DIR>/scripts/pulse_status.py" "<LAB_ROOT>"
```

### 3.1 封印与核验只读硬考卷、多折切分与负控工具（`seal_oracle.py` / `seal_split.py` / `eval_controls.py`）

运行 Python 时**严禁加 `-O`**（保留全部 `assert`）：

```bash
# 1. 封印外部硬考卷目录并设为操作系统只读属性（自动跳过 symlink / Reparse Point）
#    可选：--anchor-git / --require-clean-git / --anchor-file <receipt.json> / --prev-anchor <v1.receipt.json>
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_oracle.py" \
  seal "<考卷或封存目录路径>" \
  --out "<清单输出路径.json>" \
  --anchor-git \
  --anchor-file "<清单输出路径.anchor.json>" \
  --set-readonly

# 2. 跨学科防泄漏数据切分校验并封印（支持 --group-col / --time-col / --id-col / --label-col / --fold-col / --ordered-folds）
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_split.py" \
  seal "<splits.csv>" \
  --out "<MANIFEST_OUT>/split_manifest.json" \
  --id-col sample_id \
  --group-col subject_id \
  --label-col label \
  --anchor-file "<MANIFEST_OUT>/split_manifest.anchor.json" \
  --set-readonly

# 多折 GroupKFold / LOSO 校验并封印（按 fold 列逐折核验零泄漏）
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_split.py" \
  seal "<folds.csv>" \
  --out "<MANIFEST_OUT>/cv_manifest.json" \
  --fold-col fold \
  --id-col sample_id \
  --group-col subject_id \
  --label-col label \
  --set-readonly

# 3. 零依赖实证负控工具（双侧置换/整段互换、双侧+离群+方差 Label-Shuffle 核验、预测塌缩检测）
python3 -B -X utf8 "<SKILL_DIR>/scripts/eval_controls.py" permutation "<preds.csv>" --y-col y_true --score-col y_score --group-col subject_id --block-col trial --perm-mode group --n-perms 200
python3 -B -X utf8 "<SKILL_DIR>/scripts/eval_controls.py" null-check --scores 0.47 0.52 0.49 0.54 0.48 --max-single-dev 0.25 --max-std 0.15
python3 -B -X utf8 "<SKILL_DIR>/scripts/eval_controls.py" collapse-check --input-file "<preds.csv>" --score-col y_score

# 4. 理论轨 Lean 4 编译器硬闸门（静态违禁词扫描 + 可选冷构建 + #print axioms 白名单校验）
python3 -B -X utf8 "<SKILL_DIR>/scripts/verify_lean.py" "<LEAN_PROJECT_OR_FILE>" \
  --cold-build \
  --theorems main_theorem \
  --out "<LAB_ROOT>/lean_verify_stage1.json"

# 5. 独立核验封存目录、切分清单或防回溯回执链（0=无篡改/无泄漏，1=异常）
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_oracle.py" verify "<考卷路径>" --manifest "<oracle_manifest.json>" --anchor-file "<oracle_manifest.anchor.json>"
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_split.py" verify --manifest "<split_manifest.json>" --anchor-file "<split_manifest.anchor.json>"
```

### 3.1b 辩证闭环工具（`dialectic_spark.py` / `audit_verdict.py` / `evolve_oracle.py`）

```bash
# 1. 并行双净室正反对撞（formal: prover vs refuter; empirical: proposer vs confounder-hunter）
python3 -B -X utf8 "<SKILL_DIR>/scripts/dialectic_spark.py" \
  --track empirical \
  --tag "DIALECTIC_S1" \
  --lab-root "<LAB_ROOT>" \
  --crystal-files "<LAB_ROOT>/CRYSTAL_stage0.md"

# 2. 结构化审计裁决模板、校验与销账提示词生成
python3 -B -X utf8 "<SKILL_DIR>/scripts/audit_verdict.py" template --track empirical --tag "AUDIT_EMP1" --out "<AUDIT_DIR>/audit_verdict_AUDIT_EMP1.json"
python3 -B -X utf8 "<SKILL_DIR>/scripts/audit_verdict.py" validate "<AUDIT_DIR>/audit_verdict_AUDIT_EMP1.json"
python3 -B -X utf8 "<SKILL_DIR>/scripts/audit_verdict.py" build-fix-prompt --verdict "<AUDIT_DIR>/audit_verdict_AUDIT_EMP1.json" --oracle-manifest "<MANIFEST_OUT>/oracle_v2.json" --out "<LAB_ROOT>/fix_prompt_r2.md"

# 3. 考卷单调进化封印（保留 oracle_v1 只读不动，追加新反例封印为 oracle_v2 并写 lineage）
python3 -B -X utf8 "<SKILL_DIR>/scripts/evolve_oracle.py" \
  --base-manifest "<MANIFEST_OUT>/oracle_v1.json" \
  --add "<new_counterexample.py>" \
  --out-dir "<LAB_ROOT>/sealed_oracle_v2" \
  --manifest-out "<MANIFEST_OUT>/oracle_v2.json" \
  --note "Added counterexamples from AUDIT_EMP1" \
  --set-readonly
```

### 3.2 异构多后端持久化调度与精确会话恢复（`invoke_research.py` / 兼容 `invoke_research_codex.py`）

每次运行均在目标工作目录 `logs/` 下自动生成 `stream_<Tag>.jsonl`、`final_<Tag>.md`、`stderr_<Tag>.log` 与记录真实 UUID 和 `backend` 的 `session_<Tag>.json`：
- 通过 `--backend` 切换 `codex`（默认）、`gemini`、`openai-compat`（直连 DeepSeek / Qwen / Ollama / vLLM 等，API Key 仅从 `--api-key-env` 环境变量读取且永不落盘）或 `custom-cmd`；
- `dialectic_spark.py` 支持 `--pro-backend` 与 `--anti-backend` 异构双净室对撞；
- 默认**自动探测 Codex / Gemini CLI 版本参数**；
- 支持 `--max-minutes <M>` 与 `--idle-timeout <SEC>` 防卡死熔断（超时终止并返回退出码 `124`）；
- `--sealed-manifest` 自动识别 `oracle-seal.v1` 与 `split-seal.v1` 清单，并支持 `--sealed-anchor` 在运行前后双重核验防回溯回执链；
- 默认走安全沙箱；仅在需要跨目录工具链且确认环境可控时才显式附加 `--bypass-sandbox`，且 `manifest.json` 必须存放在执行端工作目录之外。

```bash
# 【异构双净室示例：codex 提方案 vs gemini 找漏洞】
python3 -B -X utf8 "<SKILL_DIR>/scripts/dialectic_spark.py" \
  --track empirical --tag "DIA_MIX" --lab-root "<实验室根目录>" \
  --crystal-files "<CRYSTAL.md>" \
  --pro-backend codex --anti-backend gemini

# 【OpenAI-compatible 后端示例（如 DeepSeek / 本地 Ollama）】
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research.py" \
  --backend openai-compat --api-base "https://api.deepseek.com/v1" \
  --api-key-env DEEPSEEK_API_KEY --model "<MODEL_ID>" \
  --role auditor --tag "AUDIT_ALT" --lab-root "<实验室根目录>" \
  --sealed-manifest "<MANIFEST_OUT>/oracle_manifest.json" \
  --sealed-anchor "<MANIFEST_OUT>/oracle_manifest.anchor.json" \
  --prompt-file "<审计委托书.md>"
```

```bash
# 【第二拍：Mode B 净室极简点火】自动建空白净室、仅拷入结晶稿
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_OPEN82" \
  --lab-root "<实验室根目录>" \
  --crystal-files "<干净定稿或CRYSTAL.pdf/.md路径>" \
  --prompt "独立复算核心算例并查阅相关文献，严格评价这份工作的真实水平，看看文中开放问题能不能直接攻克？"

# 【第二拍续问：精确按 session_id 追问（绝不用 --last 防并行串线）】
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_OPEN82_T2" \
  --lab-root "<实验室根目录>" \
  --work-dir "<上一轮 session_SPARK_OPEN82.json 记录的 work_dir>" \
  --resume-session-id "<session_SPARK_OPEN82.json 中的 session_id>" \
  --prompt "继续深挖这个构造最容易出错的退化边界，写个最小零依赖程序穷举验证并做负控测试。"

# 【第四拍：Mode A 纯数学/内核收敛攻坚（前后自动校验只读考卷未篡改）】
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role solver \
  --tag "SOLVE_TRACK_A" \
  --lab-root "<实验室根目录>" \
  --work-dir "<专项攻坚子目录>" \
  --sealed-manifest "<外部考卷 manifest.json>" \
  --sandbox workspace-write \
  --prompt-file "<纯数学抽骨题面文件.md>"

# 【第四拍终验：独立第三方双盲首席红队审稿官】
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role auditor \
  --tag "AUDIT_STAGE_FINAL" \
  --lab-root "<实验室根目录>" \
  --sealed-manifest "<封存基线 manifest.json>" \
  --sandbox workspace-write \
  --prompt-file "<按 references/auditor_rubric.md 编写的独立审稿委托书.md>"
```

Windows PowerShell 用户亦可直接调用同目录等价脚本 `invoke_research_codex.ps1`（参数采用 `-Role` / `-Stance` / `-Tag` / `-LabRoot` / `-CrystalFiles` / `-SealedManifest` / `-SealedAnchor` / `-PromptFile` / `-MaxMinutes` / `-IdleTimeout`）。

---

## 4. 按需加载参考手册

- 派发长驻旗舰副总师（工程抽骨、多轨合龙、顶刊总编）或轻量级轻骑兵（`Model="flash"`，1 拖 N 7 分钟增量哨兵、实时公式查新、日志脱水微核验、送审前对账）之前，先读取 [subagent_orchestration.md](./references/subagent_orchestration.md)。
- 编写第二拍极简点火提问或第四拍纯数学抽骨题面之前，先读取 [prompt_protocols.md](./references/prompt_protocols.md)。
- 启动或恢复理论/形式化轨独立双盲审稿官（`--role auditor`）之前，先读取 [auditor_rubric.md](./references/auditor_rubric.md)。
- 开展生物医学工程、化学/材料、生信、物理/时序或通用机器学习实证科研之前，先读取 [empirical_science_protocol.md](./references/empirical_science_protocol.md)；启动实证轨独立审计官之前，先读取 [auditor_empirical_rubric.md](./references/auditor_empirical_rubric.md)。
