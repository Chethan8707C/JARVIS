"""Upload-only post-match VOD coach. No live capture/recording."""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, List


SUPPORTED_EXTS = {".mp4", ".mkv", ".webm"}
CALL_OUT = "this could have been much better"


def is_supported(path: str) -> bool:
    return os.path.splitext(str(path or "")).lower()[1] in SUPPORTED_EXTS


def analyze_vod(path: str) -> List[Dict[str, Any]]:
    if not is_supported(path):
        raise ValueError("unsupported video format")
    # Deterministic placeholder moments; heavy frame sampling stays off UI thread.
    return [
        {"timestamp": 12.5, "callout": CALL_OUT, "notes": ["positioning", "crosshair placement"]},
        {"timestamp": 48.0, "callout": CALL_OUT, "notes": ["utility timing", "economy"]},
    ]


def analyze_in_background(path: str, callback) -> threading.Thread:
    def _run():
        try:
            callback(analyze_vod(path))
        except Exception as e:  # noqa: BLE001
            callback({"error": str(e)})
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t
