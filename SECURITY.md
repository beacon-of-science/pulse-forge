# Security Policy

## Reporting a Vulnerability

If you find a security issue in PulseForge, please report it privately through GitHub's **Private Vulnerability Reporting** feature:

- Open the **Security** tab of this repository → **Advisories** → **Report a vulnerability**.

Do not post exploit details, credentials, or sensitive local paths in public issues or pull requests.

Please include:

- A short description of the issue and its impact
- Reproduction steps (OS, Python version, and `codex --version` if relevant)
- Suggested fix, if you have one

## Areas of Particular Interest

- Integrity bypasses in `skills/pulse-forge/scripts/seal_oracle.py` (symlinks, Windows directory junctions/reparse points, manifest handling)
- Path traversal or unsafe file copy/overwrite behavior during clean-room `spark` staging
- Command injection or unintended sandbox bypasses in `invoke_research_codex.py` / `invoke_research_codex.ps1`

---

## 安全漏洞上报

如发现 PulseForge 的安全问题，请优先通过仓库 **Security → Advisories → Report a vulnerability**（私密漏洞上报）提交，请勿在公开 Issue 或 PR 中贴出敏感凭据、本机路径或可利用载荷。

重点关注范围：

- `seal_oracle.py` 的 SHA-256 完整性校验绕过（软链接、Windows 目录联接、清单处理）
- 净室 `spark` 目录复制或文件写入时的路径越界风险
- `invoke_research_codex.py` / `invoke_research_codex.ps1` 中的命令注入或沙箱绕过风险
