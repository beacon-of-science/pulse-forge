# PulseForge

[![CI](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml/badge.svg)](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml)
![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)

简体中文 | [English](./README.en.md)

一套配合 Antigravity 使用的双轨科研工作流（支持 OpenAI Codex CLI、Gemini CLI、OpenAI 兼容接口与自定义本地 CLI），用来做两类事：

- **数学、算法与形式化验证（`formal`）**：推导定理、找更快的算法、写 Lean 4 证明。
- **实验与机器学习研究（`empirical`）**：生物医学信号（脑电/心电/皮电/影像）、化学材料、生物信息、时序预测和一般建模实验。

## 为什么要拆开跑

用大模型做研究，最容易掉进两个坑：

1. **提示词写太死，想不出新招**：模板和清单越多，模型越只会照着填空，不敢推翻原假设或换条思路。
2. **自己出题自己考，容易刷出假高分**：同一个对话既写代码又写测试，很容易避开难例，或者无意中踩进数据泄漏、时间漂移、重复样本这些陷阱。

PulseForge 的做法很简单：**把“想点子”“写方案”“找茬审稿”拆到彼此隔离的文件夹和对话里，测试集上锁只读。**

## 基本流程

```mermaid
flowchart LR
    A["1. 整理题面并锁死考卷"] --> B["2. 空白净室自由想点子"]
    B --> C["3. 查文献排除旧工作"]
    C --> D["4. 专心写证明或跑实验"]
    D --> E["5. 独立审稿写反例挑刺"]
    E -->|"发现问题，退回重改"| D
    E -->|"核验通过"| A
```

1. **整理题面并锁死考卷**：把问题精简成一两页自包含的 `CRYSTAL.md`；测试集和数据切分单独放进只读目录，记下 SHA-256 指纹，防止后面改题目。
2. **空白净室自由想点子**：新建一个只放了 `CRYSTAL.md` 的空目录，不给旧代码也不给长清单，用两三句简短提问让它自由推演（也可以同时开一正一反两个净室：一个找解法，一个专门找漏洞）。
3. **查文献排除旧工作**：拿到想法先去查论文，看看是不是别人早做过的东西。没搜到只说明暂未发现，不能当成原创证明。
4. **求解与独立审稿**：求解器对着只读考卷把代码和证明做扎实；最后另开一个完全隔离的审稿会话，自己写脚本做反例检查、核对数据完整性，问题清零才算过关。

## 三个公开实测案例

下面三个案例都是完整跑通的公开真实测试，没有用人工合成的玩具数据。`examples/` 里都带有派生数据表、重训核验脚本（零第三方依赖）与审稿记录；两个实证案例还附带从 Zenodo 原始文件重建特征的构建脚本（原始传感大文件按 CC-BY-4.0 单独下载，不打包进本仓库）。

### 1. 数学与算法：循环图独立数（[`examples/formal-circulant/`](./examples/formal-circulant/)）

拿一个图论计数题（求循环图 `C_n(1, d)` 的最大独立集大小）走完一整轮：

- **题面埋雷与上锁**：在题面示例表里故意改错 5 个数；另外用两套独立程序算出 417 组标准答案，设成只读考卷。
- **净室探路**：空白目录里的会话自己穷举抓出了全部 5 处错例，推导出统一公式，还用二维格约化把计算复杂度压到了 `O(log n)`。
- **查文献**：检索到该图族已有公开结果和既有线性算法，如实区分了前人结论与本次范围。
- **求解与审稿**：最终代码 417/417 全过（耗时 `1.22 ms`）；独立审稿另写脚本穷举了 `n ≤ 60` 的 841 组图、验证到 4,096 位大整数，给出通过结论，同时指出大数回归盲区与一处措辞不够严谨的地方。

### 2. 反面案例（拦截假高分）：SMARTED 公开手表情绪数据（[`examples/empirical-smarted/`](./examples/empirical-smarted/)）

用的是 Zenodo 上公开的 [SMARTED 数据集（6900984）](https://zenodo.org/records/6900984)：24 名有效被试（成人、青年、帕金森患者）戴着 Microsoft Band 2 按固定顺序“静息 1 → 看正面视频 → 静息 2 → 看负面视频”，共 501 个 60 秒窗口，按人分成 5 折交叉验证。

这个案例展示了**如果不设防，假高分有多容易骗到自己**：

| 做法 / 查出的漏洞 | 测试集 AUC | 通俗说明 |
| --- | ---: | --- |
| 直接拿皮温差值让查表模型学 | `0.947` | 两段静息时长不同，均值保留的小数分母偷偷暴露了是前段还是后段，零情绪信息也能拿高分 |
| 看心率差值和标准差推算时长 | `0.777` | 仅凭整数心率的均值小数痕迹，就能反推采集阶段长度 |
| 只看两段静息时的手腕晃动 | `0.682` | 根本没放视频，前后半场人坐累了动得不一样也能分开 |
| 剔除上述捷径和漂移后的干净模型 | **`0.526`** | 几乎等于抛硬币（`p = 0.713`）；独立审稿还发现原始文件夹里将近一半时间根本没在放视频 |

**结果**：第一轮审稿直接亮黄灯，查出 8 个问题（包括评估脚本漏报负控失败、以及某处看似“反向显著”其实是 5 折斜率正负号撞反）。把新发现的反例锁进新版考卷逐条改完后，第二轮复审亮出 **绿灯（L2）**：这份数据在当前设置下拿不到可靠的跨人情绪识别结论——与其发一篇假高分的灌水稿，不如当场拦住。

### 3. 正面案例（先排雷，再挖出真信号）：QoL_Stress 公开压力数据（[`examples/empirical-qol-stress/`](./examples/empirical-qol-stress/)）

用的是 Zenodo 上公开的 [QoL_Stress v1.1 数据集（24345701）](https://zenodo.org/records/24345701)：成年受试者在放松视频和高压任务（游戏 + Stroop 测试）下采集的单导联心电、手表皮肤电（EDA）和焦虑量表。

开跑前，**一正一反两个净室会话直接抓出官方数据包里的隐患**：60 名完整配对受试者（120 条记录）里，竟然藏着 **14 组一字节不差的重复皮电记录**（12 组双份、2 组三份，合计 **18 对**，涉及 **15 人 / 7 个连通组**——直接背答案查表就能拿到 `AUC = 0.693`！），另有 5 段数据时间戳倒跳。

严格按连通组每组保留 1 人（**剔除 8 人**，留下 **52 名唯一受试者、104 条零重复记录**；若把涉及重复的 15 人全部剔除则剩 45 人）后，真实结果依然很能打：

| 对比方案 | 测试集 AUC | 关键观察 |
| --- | ---: | --- |
| 只看皮电平均值（复现原作者结论） | `0.515` | 跟原作者报告一样，均值确实分不开放松和压力 |
| 只看时长、有效率、年龄等混杂项 | `0.613` | 与下方主模型的预测结果几乎无关（相关系数仅 `0.031`） |
| **单条记录看皮电波动幅度（主模型）** | **`0.657`** | 78.8%（41/52）的人压力期分数更高；2,000 次整人重训置换标准库种子 42 得 `p = 0.016`（早期 NumPy 归档 `p = 0.025`，`0.05` 阈值下结论一致） |
| 踢掉所有涉及重复组的人（只留 45 人） | **`0.652`** | 即使彻底删光相关记录，效果依然稳得住 |
| **皮电变化率 + 心电联合组合（单条记录）** | **`0.678`** | 在预设五折中，联合加入皮电变化率和三项心电相关特征，AUROC 从 `0.657` 升至 `0.678`，Macro-F1 从 `0.663` 降至 `0.614`；不同被试分折下的增益存在波动，心电的独立贡献仍待确认（两块手表之间泛化为 `0.599 / 0.707`） |
| **皮电波动 + 时长与有效率联合回归** | **`0.706`** | 独立审稿控制采集质量后，偏相关 **`0.487`**，联合 **`p = 0.00021`**（`OR = 3.64`） |
| 离线看同一人的两条记录做对比* | **`0.824`** | *允许用同一个人放松和压力两段无标签数据居中对比，不能直接当单次在线预测用 |

**结果**：独立审稿给出 **L3 级证据（黄灯）**——虽然波动信号本身经住了去重和控制混杂的检验，但因为原实验依然是固定“先放松、后任务”的顺序，且问卷焦虑变化相关性还没达到显著，所以严格把结论限定在“同流程下的阶段区分”，不吹过头。

## 安装与使用

### 准备环境

- Python 3.10 或更高版本
- Node.js 与已登录的 OpenAI Codex CLI：

```bash
npm install -g @openai/codex
codex login
```

如果浏览器没自动打开，改用 `codex login --device-auth`，或者设置 `OPENAI_API_KEY` 环境变量。

### 安装到 Antigravity

作为插件安装：

```bash
# macOS / Linux
git clone https://github.com/beacon-of-science/pulse-forge.git ~/.gemini/config/plugins/pulse-forge

# Windows (PowerShell)
git clone https://github.com/beacon-of-science/pulse-forge.git "$env:USERPROFILE\.gemini\config\plugins\pulse-forge"
```

<details>
<summary>只装成独立 Skill</summary>

把仓库里的 `skills/pulse-forge/` 复制到下面任一路径即可：

- macOS / Linux：`~/.gemini/config/skills/pulse-forge`
- Windows：`%USERPROFILE%\.gemini\config\skills\pulse-forge`
- 某个项目内：`<YOUR_PROJECT>/.agents/skills/pulse-forge`

</details>

### 怎么用

装好后在新对话里直接说就行，例如：

- `用 PulseForge 把我这个课题整理成 CRYSTAL.md，把数据集按人头分折并锁成只读考卷。`
- `基于这份 CRYSTAL.md 同时开一正一反两个净室，一个想方案，一个专门挑泄漏和混杂。`
- `对 stage1_solver 的结果启动独立审稿，写脚本核验边界和负控，顺便输出结构化裁决单。`

<details>
<summary>手动命令行示例</summary>

记 `<SKILL_DIR>` 为 `pulse-forge` 技能目录（Windows 下把 `python3` 换成 `python`，也可以用同目录的 `invoke_research_codex.ps1`）。

封印只读考卷（建议把清单放在求解目录外面）：

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_oracle.py" \
  seal "<ORACLE_DIR>" \
  --out "<MANIFEST_OUT>/oracle_manifest.json" \
  --set-readonly
```

起净室 `spark` 和按 `session_id` 续问：

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T1" \
  --lab-root "<LAB_ROOT>" \
  --crystal-files "<LAB_ROOT>/CRYSTAL_stage0.md" \
  --prompt "独立复算文档里的算例并查相关文献，评估开放问题能不能直接做出来。"

python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T2" \
  --lab-root "<LAB_ROOT>" \
  --work-dir "<SPARK_WORK_DIR>" \
  --resume-session-id "<SESSION_ID>" \
  --prompt "写个零依赖脚本测这个思路的边界，再故意去掉一层保护做负控检查。"
```

跑 `solver` 与独立 `auditor`：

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

## 工程特点

- **零第三方依赖**：全部调度、校验和三个案例的 `reproduce.py` 复现脚本只用 Python 标准库，Windows、macOS、Linux 都能直接跑，并带 PowerShell 等价脚本。
- **支持跨模型互审**：通过统一的 `invoke_research.py` 适配 `codex`、`gemini`、`openai-compat`（DeepSeek、Qwen、Ollama、vLLM 等，密钥只从环境变量读取且绝不写日志；传文本题面须显式加 `--inline-files`，拒绝静默漏发）和 `custom-cmd`；双净室可以正反分用不同模型。
- **理论轨 Lean 4 硬闸门**：`verify_lean.py` 会跳过注释、字符串和带撇号变量名，静态拦截 `sorry`、`admit`、`axiom`、`native_decide`、`unsafe` 等漏洞，支持冷构建、`#print axioms` 白名单检查（含带撇号定理名）与 `--expected-signatures` 冻结命题签名防弱化校验。
- **防回溯时间锚点**：所有封存清单带确定性顶层 `root_hash`，可选绑定当前 Git 提交（`--anchor-git` / `--require-clean-git`）并生成只读链式回执（`--anchor-file` / `--prev-anchor`），防止送审前把考卷和清单一块儿调包。
- **防泄漏、开跑前预检与负控工具**：`preflight.py` 在开跑前计算独立交换单位的理论精确 p 下界、共线因素与窗口重叠；`seal_split.py` 支持多折分组、连续半开区间 `[start, end)` 与 `--embargo` 间隔校验；`eval_controls.py` 支持自动对齐组粒度的置换检验（不可动设计报 `INVALID_DESIGN`）、`compare` 同折对比与多因素归因告警、双侧标签打乱与塌缩检测。
- **审稿能形成闭环**：可以同时开一正一反两个净室对撞（`dialectic_spark.py`），让审稿输出结构化裁决（强制 `OPEN P0` 必须亮红灯，禁止空 `verified_claims` 绿灯自动放行，并提供 `close --strict` 核验现场清单与证据文件）并自动生成修改清单（`audit_verdict.py`），把新发现的反例追加进新版只读考卷（`evolve_oracle.py`）。
- **默认沙箱隔离**：需要跨目录操作时才手动开启放行参数；研究 AI/Agent 本身问题时可显式关掉默认的身份屏蔽检查。

## 目录结构与测试

```text
pulse-forge/
├── plugin.json
├── ROADMAP.md
├── examples/
│   ├── formal-circulant/        # alpha_formula.py + crystal + README
│   ├── empirical-smarted/       # derived CSVs + reproduce.py + build_dataset.py + verdicts
│   └── empirical-qol-stress/    # derived CSVs + reproduce.py + build_qol_v2_dataset.py + verdict
├── skills/pulse-forge/
│   ├── SKILL.md
│   ├── references/
│   └── scripts/
│       ├── _anchor.py
│       ├── _backends.py
│       ├── init_lab.py
│       ├── seal_oracle.py
│       ├── seal_split.py
│       ├── preflight.py
│       ├── eval_controls.py
│       ├── verify_lean.py
│       ├── audit_verdict.py
│       ├── evolve_oracle.py
│       ├── dialectic_spark.py
│       ├── pulse_status.py
│       ├── invoke_research.py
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
