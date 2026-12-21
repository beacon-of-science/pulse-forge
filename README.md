<div align="center">

# PulseForge

**脉冲锻炉 — 给 Antigravity + OpenAI Codex 用的硬核科研工作流**

把“放飞脑洞找思路”和“铁面无私防作弊”拆开来做，用来啃数学证明、算法优化、Lean 4 形式化验证和底层系统难题。

[![CI](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml/badge.svg)](https://github.com/beacon-of-science/pulse-forge/actions/workflows/ci.yml)
![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)

**简体中文** · [English](./README.en.md)

</div>

---

## 为什么要折腾这一套？

平时让 AI 帮忙啃难题，最容易踩两个坑：

1. **管得太死，就没灵感。** 你把步骤切得越细、格式卡得越死，AI 就越像个乖乖填表的打工人，不敢推翻老思路，更不会跳出框框找新解法。
2. **放得太开，就会糊弄。** 如果不把“出题”和“解题”隔开，AI 很容易顺手编几个简单的软柿子算例骗过测试，或者在边界条件和退化情形里偷偷藏着致命反例。

**PulseForge** 干的事很简单：把这两个阶段彻底分开，轮流上场。

---

## 它是怎么干活的？

```mermaid
flowchart LR
    A["1. 整理题面 & 锁死考卷"] --> B["2. 净室 Spark 找灵感"]
    B --> C["3. 查文献筛掉旧轮子"]
    C --> D["4. Solver 闭卷攻坚"]
    D --> E["5. 独立 Auditor 挑刺"]
    E -->|"通过"| A
    E -->|"发现漏洞，打回重修"| D
```

- **整理题面并上锁**：把业务杂音剥干净，写一份 1~5 页的纯问题说明 `CRYSTAL.md`；把用来打分的测试考卷放到独立目录，设为系统只读，并记下 SHA-256 指纹。
- **净室 Spark 找灵感**：另建一个空文件夹，只塞进那份干净的 `CRYSTAL.md`，不带任何旧代码和历史包袱，用 1~4 句极简提问让 Codex 自由发挥。
- **查文献筛思路**：拿它给的新想法去搜公开论文，先看是不是别人十几年前早写过了。**没搜到不代表就是原创**，只把真正靠谱的方向留进下一步。
- **Solver 交卷 + Auditor 挑刺**：让 `solver` 绑定只读考卷做严格证明和实现（运行前后自动比对考卷指纹，改一个字节都会报错拦截）。交卷后，再请一个完全独立的 `auditor` 专门写反例脚本挑刺，直到硬伤清零才算过关。

---

## 实测战例：拿一道图论题跑完完整四拍

我们拿**循环图 $C_n(1, d)$ 的精确独立数 $\alpha(C_n(1, d))$**（$n \ge 4,\; 2 \le d \le \lfloor n/2 \rfloor$）从头到尾跑了一次实测，结果比预期扎实得多：

| 阶段 | 实际发生了什么 |
| --- | --- |
| **1. 整理题面 & 上锁** | 故意在题面示例表里混入 5 处错例；用两套独立求解器生成 417 组真值锁进只读考卷，记录 SHA-256 清单。 |
| **2. 净室 Spark** | 在零代码空目录里独立穷举，当场揪出全部 5 处错例；推导出全参数极值公式，负控抓出 `(16, 6)`、`(20, 8)` 漏解反例，并跨界用二维 Gauss 格约化把复杂度压到 $O(\log n)$。 |
| **3. 查文献** | 查出 Xu 等（2009）与 Carotenuto 等（2026，$O(n)$ 算法）的已有先例，诚实剥离，不把前人成果冒充原创。 |
| **4. Solver + 独立 Auditor** | `solver` 把候选收紧到最多 2 条格线 8 个候选点，外部只读考卷 **417/417 PASS（1.22 ms）**。独立 `auditor` 自写脚本完成 $n \le 60$ 全域 841 组穷举、12,033 组对偶定向核对与最高 4,096 位大整数验证，最终亮出 **绿灯（L3）**——同时抓出万亿级回归盲区与过渡文档里一句缺下界证明的“最优”措辞，并顺手推出单求最值只需 1 条格线（4 候选）的更紧界。 |

全程收官后复跑 `seal_oracle.py verify`，考卷 0 字节篡改。

---

## 3 分钟上手

### 1. 准备工作

- **Python 3.10+**
- **Node.js** 和已登录的 **OpenAI Codex CLI**：

```bash
npm install -g @openai/codex
codex login
```

> 浏览器没自动弹窗的话，可以改用 `codex login --device-auth`，或者直接配 `OPENAI_API_KEY` 环境变量。

### 2. 装进 Antigravity

推荐直接作为插件安装，一行命令搞定：

```bash
# macOS / Linux
git clone https://github.com/beacon-of-science/pulse-forge.git ~/.gemini/config/plugins/pulse-forge

# Windows (PowerShell)
git clone https://github.com/beacon-of-science/pulse-forge.git "$env:USERPROFILE\.gemini\config\plugins\pulse-forge"
```

<details>
<summary>不想装插件？只装成独立 Skill</summary>

把仓库里的 `skills/pulse-forge/` 目录复制到以下任一位置即可：

- **macOS / Linux**：`~/.gemini/config/skills/pulse-forge`
- **Windows**：`%USERPROFILE%\.gemini\config\skills\pulse-forge`
- **单个项目内**：`<你的项目>/.agents/skills/pulse-forge`

</details>

### 3. 直接说话就能用

装好后打开一个新对话，平时不用自己敲命令行，直接像平时布置任务一样说就行：

- `帮我用 PulseForge 把当前问题提纯成一份 CRYSTAL.md，再把测试数据锁成只读考卷。`
- `拿这份 CRYSTAL.md 开一轮净室 spark，让 Codex 独立复算并看看能不能找到更简洁的解法。`
- `给 stage1_solver 的证明和代码开个独立 auditor，写反例脚本狠狠挑一遍刺。`

<details>
<summary>想自己手动跑脚本？（进阶 / 调试）</summary>

记 `<SKILL_DIR>` 为 `pulse-forge` 技能所在目录（Windows 下把 `python3` 换成 `python`，也可以用同目录的 `invoke_research_codex.ps1`）。

**封印只读考卷：**

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/seal_oracle.py" \
  seal "<ORACLE_DIR>" \
  --out "<MANIFEST_OUT>/oracle_manifest.json" \
  --set-readonly
```

> `oracle_manifest.json` 建议放在执行端工作目录之外，别和解题代码放一起。

**启动净室 Spark（以及按 session ID 续问）：**

```bash
python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T1" \
  --lab-root "<LAB_ROOT>" \
  --crystal-files "<LAB_ROOT>/CRYSTAL_stage0.md" \
  --prompt "独立复算这份文档里的小算例并查查公开文献，看看开放问题能不能直接突破。"

python3 -B -X utf8 "<SKILL_DIR>/scripts/invoke_research_codex.py" \
  --role spark \
  --tag "SPARK_T2" \
  --lab-root "<LAB_ROOT>" \
  --work-dir "<SPARK_WORK_DIR>" \
  --resume-session-id "<SESSION_ID>" \
  --prompt "针对你刚给的构造，写个零依赖小脚本穷举检查退化边界，再故意去掉一层保护做负控。"
```

**启动 Solver 收敛攻坚 & 独立 Auditor 审计：**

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

## 几个实在的细节

- **不折腾环境**：调度和校验脚本全用 Python 标准库写成，零第三方依赖，Windows / macOS / Linux 通吃（Windows 下自动直调 `node.exe` + `codex.js`，绕开 `cmd.exe` 引号坑）。
- **跟着你的本机配置走**：自动识别新旧版 Codex CLI 的审批参数（`--approve-for-me` 或旧版回退），默认直接沿用 `~/.codex/config.toml` 里的模型与推理档位。
- **不硬写死旧模型名**：文档里的子代理统一用平台抽象档位（重活 `inherit` / `pro`，巡检与跑腿 `flash`），平台以后出新模型自动跟着换。
- **安全边界清楚**：默认跑在沙箱里，只有明确需要跨目录工具链时才手动加 `--bypass-sandbox`；每次会话都按真实 `thread_id` 记录日志，多路并行不会串线。研究 AI/Agent 自身课题时，可加 `--allow-ai-identity` 关掉默认的身份屏蔽检查。

---

## 目录一览

```text
pulse-forge/
├── plugin.json                     # Antigravity 插件清单
├── skills/pulse-forge/
│   ├── SKILL.md                    # 技能主说明
│   ├── references/                 # 提示词协议、子代理编排、红队审稿标准
│   └── scripts/
│       ├── seal_oracle.py          # 只读考卷封印与 SHA-256 核验
│       ├── invoke_research_codex.py   # 跨平台主调度脚本
│       └── invoke_research_codex.ps1  # Windows PowerShell 等价脚本
├── tests/test_smoke.py             # 零依赖冒烟测试
└── .github/workflows/ci.yml        # Ubuntu + Windows 自动测试
```

本地跑一遍测试：

```bash
python3 -B -X utf8 -m unittest discover -s tests -v
```

---

## 开源许可

[MIT License](./LICENSE) · Copyright (c) 2026 科学の灯塔
