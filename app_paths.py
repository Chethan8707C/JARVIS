"""Frozen-safe resource and writable user-data directory resolution for J.A.R.V.I.S."""

from __future__ import annotations

import os
from pathlib import Path
import sys

IS_FROZEN = bool(getattr(sys, "frozen", False))

if IS_FROZEN:
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    _LOCAL_APP = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    DATA_DIR = Path(_LOCAL_APP) / "JARVIS"
else:
    RESOURCE_DIR = Path(__file__).resolve().parent
    DATA_DIR = Path(__file__).resolve().parent


def resource_path(*parts: str) -> Path:
    """Resolve a bundled read-only asset/UI path for both script and PyInstaller builds."""
    return RESOURCE_DIR.joinpath(*parts)


def data_path(*parts: str) -> Path:
    """Resolve a writable user config/prefs/log path."""
    target = DATA_DIR.joinpath(*parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target
