#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Backward-compatible Codex CLI wrapper for `pulse-forge`.

Delegates directly to `invoke_research.py` defaulting to `--backend codex`.
"""

from __future__ import annotations

import pathlib
import sys

_SCRIPTS_DIR = str(pathlib.Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import invoke_research  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    return invoke_research.main(argv, default_backend="codex")


if __name__ == "__main__":
    sys.exit(main())
