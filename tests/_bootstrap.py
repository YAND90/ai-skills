"""Shared sys.path bootstrap so tests run with or without `-t .` or editable install."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = (
    REPO_ROOT
    / "plugins"
    / "antigravity-env-doctor"
    / "skills"
    / "antigravity-env-doctor"
    / "scripts"
)
PM_SCRIPTS_DIR = REPO_ROOT / "plugins" / "portable-memory" / "scripts"
for path in (SCRIPTS_DIR, PM_SCRIPTS_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
