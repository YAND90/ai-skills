#!/usr/bin/env python3
"""Standalone launcher for the Antigravity Environment Doctor CLI."""

from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from agy_env_doctor.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
