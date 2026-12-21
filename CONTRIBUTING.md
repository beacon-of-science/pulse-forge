# Contributing

Thanks for contributing to PulseForge. Keep changes focused, cross-platform, and easy to verify.

## Workflow

1. Fork this repository and create a branch from `main`.
2. Make your change while keeping these constraints intact:
   - Python scripts must rely only on the standard library (Python 3.10+).
   - Support Windows, macOS, and Linux where applicable.
   - Do not hardcode personal usernames, local machine paths, or specific model version names in docs/scripts.
   - Preserve the default sandboxed execution behavior and `seal_oracle.py` preflight/postflight verification.
3. Run the local test suite:
   ```bash
   python3 -B -X utf8 -m unittest discover -s tests -v
   ```
   (On Windows, use `python` if `python3` is not mapped.)
4. Open a pull request against `main` using the PR template and wait for both `ubuntu-latest` and `windows-latest` CI checks to pass.

---

## 贡献流程

1. Fork 本仓库并从 `main` 新建分支。
2. 保持改动聚焦并遵守以下约束：
   - Python 脚本仅使用标准库（Python 3.10+）。
   - 兼顾 Windows / macOS / Linux 跨平台兼容性。
   - 不硬编码个人用户名、本地路径或具体模型版本名。
   - 保留默认沙箱运行策略与 `seal_oracle.py` 前后双重校验。
3. 运行本地测试：`python3 -B -X utf8 -m unittest discover -s tests -v`。
4. 提交 PR 到 `main`，确保 Ubuntu 与 Windows 双平台 CI 检查全部通过。
