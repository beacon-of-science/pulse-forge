# PulseForge

[![CI](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml/badge.svg)](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml)
![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)

简体中文 | [English](./README.en.md)

配合 Antigravity 和本地 OpenAI Codex CLI 使用的双轨科研工作流，同时支持两类任务：

- **理论与形式化（`formal`）**：数学证明、算法设计、Lean 4 形式化验证与底层系统不变量。
- **通用实证与 ML（`empirical`）**：生物医学工程（EEG/ECG/影像/临床）、化学与材料、生物信息学、物理/时序预测与通用机器学习实验。

## 背景

用模型做偏研究型的任务时，经常遇到两类问题：

- 约束和模板写得太细，模型会倾向于按既定步骤补全，很少主动推翻已有假设或换一条思路。
- 让同一个会话既写解法又写测试，很容易构造出避开边界条件的简单样例，把错误留在退化情形里。

PulseForge 把这两个阶段拆开，通过独立目录、只读基准文件和独立的审稿会话交替推进。

## 工作流

```mermaid
flowchart LR
    A["1. 题面与只读考卷"] --> B["2. 独立净室 spark"]
    B --> C["3. 文献查新"]
    C --> D["4. solver 收敛求解"]
    D --> E["5. 独立 auditor 复核"]
    E -->|"通过"| A
    E -->|"退回修改"| D
```

1. **整理题面与只读考卷**：剥离工程杂项，写成一份简短、自包含的 `CRYSTAL.md`。评估用例放到单独目录，设为只读并生成 SHA-256 清单（`seal_oracle.py`）。
2. **净室 `spark`**：新建只包含 `CRYSTAL.md` 的空目录，不传入旧代码和历史日志，用 1~4 句简短提问让 Codex 自由推演。
3. **文献查新**：拿候选想法检索公开论文，先排除已有工作。检索不到只表示暂未发现，不能当作原创证明。
4. **`solver` 与独立 `auditor`**：`solver` 绑定只读考卷完成证明和实现，运行前后都会校验 SHA-256 清单。之后由另一个隔离在 `_independent_auditor/` 下的 `auditor` 会话编写反例脚本复核，直到没有阻断性问题为止。

## 三次完整的公开试跑记录

### 1. 理论轨：循环图 `C_n(1, d)` 精确独立数（见 [`examples/formal-circulant/`](./examples/formal-circulant/)）

以 `α(C_n(1, d))`（`n ≥ 4`，`2 ≤ d ≤ floor(n/2)`）为题跑完了一轮完整流程：

| 阶段 | 记录 |
| --- | --- |
| 1. 题面与考卷 | 在题面示例表里人为留了 5 处错例；用两套独立求解器生成 417 组基准真值，设为只读并写入 SHA-256 清单。 |
| 2. 净室 `spark` | 在空目录里独立穷举找出全部 5 处错例，给出统一极值表达式，通过负控测试找出 `(16, 6)` 和 `(20, 8)` 的漏解反例，并提出基于二维 Gauss 格约化的 `O(log n)` 算术算法。 |
| 3. 文献查新 | 检索到公开文献中关于该图族独立数的已有结果及既有 `O(n)` 算法，在阶段记录中区分了已有结论与当前实验范围。 |
| 4. `solver` 与 `auditor` | `solver` 将候选搜索缩减到最多 2 条格线（8 个候选点），外部只读考卷 `417/417` 通过（`1.22 ms`）。独立 `auditor` 另写脚本验证了 `n ≤ 60` 的全部 841 组图、12,033 组对偶定向和最高 4,096 位大整数，评定为 L3 通过，同时指出万亿级样例的回归测试盲区与过渡文档中缺少下界依据的措辞，并补充了仅求数值时只需 1 条格线（4 候选）的推论。 |

流程结束后再次运行 `seal_oracle.py verify`，考卷文件无改动。

### 2. 实证轨（拦截假高分与幻觉）：SMARTED（Zenodo `6900984`，见 [`examples/empirical-smarted/`](./examples/empirical-smarted/)）

在公开多人群智能手表生理情绪数据集（`AG` 8 / `PwPD` 9 / `YG` 7，共 `24` 名合格被试、`501` 个 60 s 非重叠窗，固定流程 `Rest_1 -> Video_Positivi -> Rest_2 -> Video_Negativi`）上，用 `seal_split.py --fold-col` 锁定 5 折人群分层 `GroupKFold`，跑完两轮完整辩证闭环：

| 设定 / 查获的捷径 | OOF AUROC | 关键结论 |
| --- | ---: | --- |
| `q_delta` 皮温分母查表（`spark` 揪出） | `0.9473` | 静息点数不同留下的 `0.01 °C` 均值约分指纹（原值 `0.7667`） |
| HR 长度代理（`auditor` 揪出） | `0.7772` | 仅靠 `hr_mean_delta` + `hr_std` 即可恢复协议长度代理 |
| 纯静息运动（`Rest_1` vs `Rest_2`） | `0.6823` | 无视频阶段仅靠运动即可分离（`p = 0.0350`） |
| `st_delta` 单特征（窗级假置换 `p = 0.0002`） | `0.6567` | 整段重训 `p = 0.1020`；统一 `Rest_1` 锚点后跌成 `0.4961`（`p = 0.9366`） |
| `st_delta_equal_rest_last3`（LR 折外） | `0.3137` | 无模型原始温差实为 `0.5463`（精确 `p = 0.5478`），`0.3137` 源于跨折方向失配 |
| **主干净模型（`gsr_log_plus_hrv_delta`）** | **`0.5258`** | `Macro-F1 = 0.5357`，1,999 次整段重训 `p = 0.7130`；精确播放 + 自评 `0.5502` |

`R1` 审计给出 `YELLOW / L2`（还查出 `video.txt` 仅覆盖 `52.35%` 窗口时间、`eval_oracle.py` 未传播负控失败退出码）；经 `evolve_oracle.py` 进化出 `oracle_v2` 并逐条销账后，`R2` 复审确认 8 项全部关闭（23 项故障注入全拦截），给出 **`GREEN / L2`**。

### 3. 实证轨（去重查雷后验出 L3 独立信号）：QoL_Stress v1.1（Zenodo `24345701`，见 [`examples/empirical-qol-stress/`](./examples/empirical-qol-stress/)）

在公开单导联 ECG + 可穿戴 EDA 压力数据集上，双净室 `dialectic_spark.py` 事前揪出 **官方 v1.1 发布包内含 `14` 个完全相同的重复 EDA 扫描对**（涉 8 名重复受试者，纯查表记忆可达 `AUROC = 0.6932`）、`5` 次时间倒跳及 `0.5–2.5 s` 间隔过滤漏洞。保留 `v1` 不动，按重复连通簇严格去重到 **`52` 名 100% 唯一受试者（`104` 条唯一 SHA-256 EDA 记录）** 并重建 `4–7 s` 分箱差分后：

| 模型 / 对照 | OOF AUROC | Macro-F1 | 同人配对胜率 | 关键检验 |
| --- | ---: | ---: | ---: | --- |
| 水平均值 `eda_scl_mean`（复现原 README） | `0.5152` | `0.5460` | `0.4808` | 均值无差异 |
| 五列混杂模型（时长/有效率/样本数/年龄/设备） | `0.6128` | `0.6191` | `0.6154` | 与主模型预测 `r = 0.0313`（几乎正交） |
| **主模型 `eda_disp3_log1p`（单记录在线）** | **`0.6568`** | **`0.6627`** | **`0.7885` (41/52)** | 95% CI `[0.5640, 0.7404]`；2,000 次重训 `p = 0.02499` |
| 全剔除重复代表（仅 `45` 名绝对干净人） | **`0.6519`** | — | — | 排除归属争议后依然稳健 |
| **`ECG + EDA` 多模态融合（单记录在线）** | **`0.6775`** | `0.6141` | **`0.7885`** | 双向跨设备 `0.5992 / 0.7067` |
| **EDA 波动 + 两列质控（条件回归）** | **`0.7064`** | — | — | 偏相关 **`r = 0.487`**，联合 **`p = 0.000210`**，**`OR = 3.64`** |
| 离线配对中心化 `eda_disp3_log1p`* | **`0.8240`** | **`0.8077`** | **`0.8077` (42/52)** | *含双记录 1:1 平衡先验，仅作离线诊断 |

独立审计给出 **`YELLOW / L3`**（`0 P0`，如实保留 `relax -> stress` 固定顺序和 `STAI-S` 剂量反应未显著 `p = 0.4767 / 0.2306` 的协议边界）。

## 安装与使用

### 依赖

- Python 3.10+
- Node.js 与已登录的 OpenAI Codex CLI：

```bash
npm install -g @openai/codex
codex login
```

浏览器未自动打开时，可使用 `codex login --device-auth`，或配置 `OPENAI_API_KEY` 环境变量。

### 安装到 Antigravity

作为插件安装：

```bash
# macOS / Linux
git clone https://github.com/beacon-of-science/pulse-forge.git ~/.gemini/config/plugins/pulse-forge

# Windows (PowerShell)
git clone https://github.com/beacon-of-science/pulse-forge.git "$env:USERPROFILE\.gemini\config\plugins\pulse-forge"
```

<details>
<summary>仅作为独立 Skill 安装</summary>

将仓库中的 `skills/pulse-forge/` 复制到以下任一目录：

- macOS / Linux：`~/.gemini/config/skills/pulse-forge`
- Windows：`%USERPROFILE%\.gemini\config\skills\pulse-forge`
- 项目目录：`<YOUR_PROJECT>/.agents/skills/pulse-forge`

</details>

### 对话调用示例

安装后在新对话中直接描述任务即可：

- `使用 PulseForge 把当前问题整理成 CRYSTAL.md，并将测试集封存为只读考卷。`
- `基于 CRYSTAL.md 启动一轮净室 spark，独立复算小算例并检索公开文献先例。`
- `针对 stage1_solver 的证明与实现启动独立 auditor，编写脚本检查边界和反例。`

<details>
<summary>手动命令行调用</summary>

记 `<SKILL_DIR>` 为 `pulse-forge` 技能目录（Windows 下可将 `python3` 替换为 `python`，或使用同目录的 `invoke_research_codex.ps1`）。

封印只读考卷（建议将清单文件放在执行目录之外）：

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_oracle.py" \
  seal "<ORACLE_DIR>" \
  --out "<MANIFEST_OUT>/oracle_manifest.json" \
  --set-readonly
```

净室 `spark` 及按 `session_id` 续问：

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T1" \
  --lab-root "<LAB_ROOT>" \
  --crystal-files "<LAB_ROOT>/CRYSTAL_stage0.md" \
  --prompt "独立复算这份文档中的算例并检索相关文献，评估开放问题是否可直接求解。"

python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T2" \
  --lab-root "<LAB_ROOT>" \
  --work-dir "<SPARK_WORK_DIR>" \
  --resume-session-id "<SESSION_ID>" \
  --prompt "编写零依赖脚本检查该构造的退化边界，并移除一层保护做负控测试。"
```

`solver` 与独立 `auditor`：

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

## 实现说明

- 调度与校验脚本仅依赖 Python 标准库，支持 Windows / macOS / Linux。Windows 下遇到 `codex.cmd` 时会直接调用 `node.exe` 和 `codex.js`，避免 `cmd.exe` 引号解析问题；`invoke_research_codex.ps1` 已同步 `-Stance`、`-MaxMinutes`、`-IdleTimeout` 与 `split-seal.v1` 自动分派。
- `seal_split.py` 支持单次 `train/val/test` 切分与 `--fold-col` 多折交叉验证（GroupKFold / LOSO 与 `--ordered-folds` 时间滚动折）防泄漏校验；`eval_controls.py` 提供双侧置换检验（`v1.2.1` 新增 `--block-col` 整段互换）、双侧 Label-Shuffle 核验（`v1.2.1` 新增 `--max-single-dev` / `--max-std` 离群与方差门禁）及预测塌缩检测。
- `v1.2` 引入辩证对抗闭环：`dialectic_spark.py` 支持双净室正反对撞，`audit_verdict.py` 校验 `audit_verdict_<TAG>.json` 一致性并生成按严重度排序的销账提示词，`evolve_oracle.py` 在保留历史考卷只读的前提下追加反例生成新版考卷并记录 `lineage`。
- 启动时探测 `codex exec --help` 自动选择审批参数（`--approve-for-me` 或旧版回退），未显式传入 `--model` 或 `--reasoning-effort` 时沿用 `~/.codex/config.toml`。
- 参考文档使用抽象子代理档位（`inherit` / `pro` 与 `flash`），不绑定具体模型版本名。
- 默认在沙箱内运行（`--bypass-sandbox` 仅按需手动开启），每次运行记录 JSONL 日志和精确 `thread_id`。研究 AI/Agent 自身问题时可传入 `--allow-ai-identity` 关闭默认的身份屏蔽检查。

## 目录结构与测试

```text
pulse-forge/
├── plugin.json
├── ROADMAP.md
├── examples/
│   ├── formal-circulant/
│   ├── empirical-smarted/
│   └── empirical-qol-stress/
├── skills/pulse-forge/
│   ├── SKILL.md
│   ├── references/
│   └── scripts/
│       ├── init_lab.py
│       ├── seal_oracle.py
│       ├── seal_split.py
│       ├── eval_controls.py
│       ├── audit_verdict.py
│       ├── evolve_oracle.py
│       ├── dialectic_spark.py
│       ├── pulse_status.py
│       ├── invoke_research_codex.py
│       └── invoke_research_codex.ps1
├── tests/test_smoke.py
└── .github/workflows/ci.yml
```

运行冒烟测试：

```bash
python3 -B -X utf8 -m unittest discover -s tests -v
```

## License

[MIT License](./LICENSE) — Copyright (c) 2026 科学の灯塔
