"""Safe Action confirmation gate and Gemini Vision screen analysis tools."""

from __future__ import annotations

import ctypes
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv

from app_paths import data_path
from secrets_vault import get_gemini_api_key

from . import win_input as _win

_SAFE_GUARD_LOCK = threading.RLock()

_SAFE_GUARD_LISTENER: Callable[[dict[str, Any] | None], None] | None = None

_SAFE_GUARD_ENABLED = True

_SAFE_GUARD_TTL_SEC = 45.0

_CONFIRM_SEQ = 0

_PENDING_CONFIRMATION: dict[str, Any] | None = None

_CONFIRM_EXEC_CTX = threading.local()


def set_confirmation_listener(callback: Callable[[dict[str, Any] | None], None] | None) -> None:
    """Register HUD/UI callback notified when a high-impact action needs user confirmation."""
    global _SAFE_GUARD_LISTENER
    with _SAFE_GUARD_LOCK:
        _SAFE_GUARD_LISTENER = callback


def is_safe_guard_enabled() -> bool:
    """Return True when Safe Action confirmation guard is enabled."""
    with _SAFE_GUARD_LOCK:
        return bool(_SAFE_GUARD_ENABLED)


def set_safe_guard_enabled(enabled: bool) -> bool:
    """Enable or disable high-impact action confirmations cleanly."""
    global _SAFE_GUARD_ENABLED, _PENDING_CONFIRMATION
    with _SAFE_GUARD_LOCK:
        _SAFE_GUARD_ENABLED = bool(enabled)
        if not _SAFE_GUARD_ENABLED and _PENDING_CONFIRMATION is not None:
            _PENDING_CONFIRMATION = None
            cb = _SAFE_GUARD_LISTENER
        else:
            cb = None
    if cb is not None:
        try:
            cb(None)
        except Exception:  # noqa: BLE001
            pass
    return bool(enabled)


def _public_confirmation_payload(entry: dict[str, Any] | None) -> dict[str, Any] | None:
    if entry is None:
        return None
    return {
        "id": str(entry["id"]),
        "action": str(entry["action"]),
        "summary": str(entry["summary"]),
        "expires_at": float(entry["expires_at"]),
    }


def get_pending_confirmation_summary() -> dict[str, Any] | None:
    """Return currently waiting high-impact confirmation request, clearing expired items."""
    global _PENDING_CONFIRMATION
    with _SAFE_GUARD_LOCK:
        if _PENDING_CONFIRMATION is None:
            return None
        if float(_PENDING_CONFIRMATION.get("expires_at", 0.0)) < time.time():
            _PENDING_CONFIRMATION = None
            cb = _SAFE_GUARD_LISTENER
            expired = True
        else:
            return _public_confirmation_payload(_PENDING_CONFIRMATION)
    if expired and cb is not None:
        try:
            cb(None)
        except Exception:  # noqa: BLE001
            pass
    return None


def format_pending_confirmation_prompt() -> str:
    """Format active confirmation state for Gemini system awareness."""
    pending = get_pending_confirmation_summary()
    if pending is None:
        return ""
    return (
        f"PENDING CONFIRMATION (id={pending['id']}): '{pending['summary']}'. "
        "If the user confirms or cancels, immediately call resolve_pending_action(decision='confirm'|'cancel')."
    )


def _maybe_defer_sensitive_action(
    action_type: str,
    summary: str,
    executor: Callable[[], str],
) -> str | None:
    """Pause high-impact tools behind confirmation when Safe Guard listener is active."""
    global _CONFIRM_SEQ, _PENDING_CONFIRMATION
    if getattr(_CONFIRM_EXEC_CTX, "bypass", False):
        return None
    with _SAFE_GUARD_LOCK:
        if _SAFE_GUARD_LISTENER is None or not _SAFE_GUARD_ENABLED:
            return None
        _CONFIRM_SEQ += 1
        req_id = f"cnf_{int(time.time() * 1000)}_{_CONFIRM_SEQ}"
        entry = {
            "id": req_id,
            "action": action_type,
            "summary": summary,
            "expires_at": time.time() + _SAFE_GUARD_TTL_SEC,
            "executor": executor,
        }
        _PENDING_CONFIRMATION = entry
        cb = _SAFE_GUARD_LISTENER
        pub = _public_confirmation_payload(entry)

    try:
        cb(pub)
    except Exception:  # noqa: BLE001
        pass
    return (
        f"CONFIRMATION_REQUIRED ({req_id}): Asking before executing '{summary}'. "
        "Ask the user to confirm by saying 'yes' or clicking Confirm in the HUD (or Cancel to abort)."
    )


def resolve_pending_confirmation(
    approve: bool,
    request_id: str = "",
) -> tuple[bool, str]:
    """Confirm or cancel the pending high-impact action cleanly."""
    global _PENDING_CONFIRMATION
    with _SAFE_GUARD_LOCK:
        entry = _PENDING_CONFIRMATION
        if entry is None:
            return False, "No pending action needs confirmation right now."
        if request_id and entry["id"] != request_id:
            return False, "That confirmation request has already been superseded or closed."
        if float(entry.get("expires_at", 0.0)) < time.time():
            _PENDING_CONFIRMATION = None
            cb = _SAFE_GUARD_LISTENER
            expired = True
        else:
            _PENDING_CONFIRMATION = None
            cb = _SAFE_GUARD_LISTENER
            expired = False

    if cb is not None:
        try:
            cb(None)
        except Exception:  # noqa: BLE001
            pass

    if expired:
        return False, "Confirmation timed out cleanly without running the action."

    summary = str(entry["summary"])
    if not approve:
        return True, f"Cancelled safely: {summary}"

    _CONFIRM_EXEC_CTX.bypass = True
    try:
        result = str(entry["executor"]())
        return True, result
    finally:
        _CONFIRM_EXEC_CTX.bypass = False


def resolve_pending_action(decision: str = "confirm") -> str:
    """Confirm or cancel a pending high-impact action (power, closing apps, bulk delete, sending messages)."""
    low = (decision or "").strip().lower()
    is_no = any(
        w == low or low.startswith(w)
        for w in ("no", "nope", "cancel", "abort", "stop", "deny", "don't", "nahi", "illa")
    )
    _ok, msg = resolve_pending_confirmation(approve=(not is_no))
    return msg


def _resolve_vision_api_key() -> str:
    """Load Gemini API key from Windows DPAPI vault first, then .env/env fallback."""
    try:
        key = get_gemini_api_key(data_path(".env")).strip()
        if key:
            return key
    except Exception:  # noqa: BLE001
        pass
    env_path = Path(__file__).resolve().parent / ".env"
    if env_path.is_file():
        load_dotenv(dotenv_path=env_path, override=False)
    return os.getenv("GEMINI_API_KEY", "").strip()


def _capture_image_for_vision(
    source: str = "screen",
    target: str = "",
    max_w: int = 1600,
    draw_grid: bool = False,
) -> tuple[bytes | None, tuple[int, int], tuple[int, int], str | None]:
    """Capture screen, specific window, clipboard image, or local image file cleanly."""
    from . import productivity as _prod
    import io
    from PIL import Image, ImageDraw, ImageGrab

    if sys.platform == "win32":
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:  # noqa: BLE001
            pass

    src_mode = (source or "screen").strip().lower()
    img: Image.Image | None = None

    if src_mode == "clipboard":
        clip = ImageGrab.grabclipboard()
        if isinstance(clip, Image.Image):
            img = clip.convert("RGB")
        elif isinstance(clip, list):
            for p_str in clip:
                cand = Path(str(p_str))
                if cand.is_file() and cand.suffix.lower() in _prod._DOC_TYPE_EXTS["image"]:
                    img = Image.open(cand).convert("RGB")
                    break
        if img is None:
            return None, (0, 0), (0, 0), "Your clipboard does not contain an image right now."
    elif src_mode == "file" or (
        target.strip()
        and Path(target.strip()).suffix.lower() in _prod._DOC_TYPE_EXTS["image"]
    ):
        raw_t = (target or "").strip().strip("\"'")
        img_path = Path(os.path.expanduser(raw_t))
        is_explicit_path = img_path.is_absolute() or ("/" in raw_t) or ("\\" in raw_t)
        if not img_path.is_file() and raw_t and not is_explicit_path:
            search_q = Path(raw_t).stem if Path(raw_t).suffix.lower() in _prod._DOC_TYPE_EXTS["image"] else raw_t
            hits = _prod._search_files_internal(search_q, file_type="image", max_results=2)
            if hits:
                img_path = Path(hits[0]["path"])
        if not img_path.is_file():
            return None, (0, 0), (0, 0), f"Could not find image file '{target}'."
        if img_path.name.lower() in _prod._SENSITIVE_READ_BLOCKLIST:
            return None, (0, 0), (0, 0), f"Refusing to read protected file '{img_path.name}'."
        img = Image.open(img_path).convert("RGB")
    else:
        bbox: tuple[int, int, int, int] | None = None
        if target and target.strip() and sys.platform == "win32":
            win = _win._resolve_target_window(target.strip(), wait_up_to=0.6)
            if win is not None:
                l, t, r, b = win[2]
                if (r - l) > 100 and (b - t) > 100:
                    bbox = (max(0, l), max(0, t), r, b)
        try:
            img = (ImageGrab.grab(bbox=bbox) if bbox else ImageGrab.grab()).convert("RGB")
        except OSError:
            img = ImageGrab.grab().convert("RGB")

    orig_w, orig_h = img.size
    if orig_w > max_w:
        new_h = max(1, int(round(orig_h * (max_w / float(orig_w)))))
        scaled = img.resize((max_w, new_h))
    else:
        scaled = img.copy()
    scaled_w, scaled_h = scaled.size

    if draw_grid:
        draw = ImageDraw.Draw(scaled)
        for gx in range(0, scaled_w, 200):
            draw.line([(gx, 0), (gx, scaled_h)], fill=(0, 240, 255), width=1)
            draw.rectangle([gx + 2, 2, gx + 42, 16], fill=(5, 12, 24))
            draw.text((gx + 4, 3), str(gx), fill=(0, 255, 255))
        for gy in range(0, scaled_h, 200):
            draw.line([(0, gy), (scaled_w, gy)], fill=(0, 240, 255), width=1)
            draw.rectangle([2, gy + 2, 42, gy + 16], fill=(5, 12, 24))
            draw.text((4, gy + 3), str(gy), fill=(0, 255, 255))

    buf = io.BytesIO()
    scaled.save(buf, format="PNG")
    return buf.getvalue(), (orig_w, orig_h), (scaled_w, scaled_h), None


def _run_gemini_vision(
    png_bytes: bytes,
    prompt: str,
    temperature: float = 0.2,
) -> str:
    """Send image + prompt through Gemini Vision with DPAPI key resolution and fallback."""
    from google import genai
    from google.genai import types

    api_key = _resolve_vision_api_key()
    if not api_key or api_key == "your_api_key_here":
        raise RuntimeError("GEMINI_API_KEY is missing, so screen/image analysis cannot run.")

    timeout_ms = int(os.getenv("JARVIS_HTTP_TIMEOUT_MS", "30000") or "30000")
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=max(10000, timeout_ms),
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )
    vision_models: list[str] = []
    env_m = os.getenv("GEMINI_MODEL", "").strip()
    for mname in (
        env_m,
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
    ):
        if mname and mname not in vision_models:
            vision_models.append(mname)

    last_err: Exception | None = None
    for mname in vision_models:
        try:
            resp = client.models.generate_content(
                model=mname,
                contents=[
                    types.Part.from_bytes(data=png_bytes, mime_type="image/png"),
                    prompt,
                ],
                config=types.GenerateContentConfig(temperature=temperature),
            )
            txt = (getattr(resp, "text", None) or "").strip()
            if txt:
                return txt
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            continue
    raise last_err or RuntimeError("No Gemini vision model succeeded.")


def analyze_screen(
    question: str = "Describe what is currently visible on the screen cleanly.",
    source: str = "screen",
    target: str = "",
) -> str:
    """Answer questions about the current laptop screen, a specific window, a clipboard screenshot, or an image file.

    Args:
        question: What the user wants to know or explain (e.g. terminal error, chart, photo, UI).
        source: 'screen' (default), 'clipboard' (copied screenshot/image), or 'file'.
        target: Optional window title/app name (when source='screen') or image file path/name (when source='file').
    """
    try:
        png_bytes, _orig, _scaled, err = _capture_image_for_vision(
            source=source,
            target=target,
            max_w=1600,
            draw_grid=False,
        )
        if err or png_bytes is None:
            return err or "Could not capture image to inspect."
        prompt = (
            "Answer the user's question about this screenshot/image accurately and concisely in plain text "
            "(no markdown formatting or emojis).\n"
            f"Question: {(question or 'Describe what is on screen.').strip()}"
        )
        return _run_gemini_vision(png_bytes, prompt, temperature=0.25)
    except Exception as exc:  # noqa: BLE001
        return f"Visual screen analysis failed: {exc}"


def find_on_screen_with_vision(goal: str, click_immediately: bool = False) -> str:
    """Visually locate an icon, thumbnail, or UI target on screen using Gemini Vision and optionally click it."""
    if not goal or not goal.strip():
        return "Provide a short description of what to look for on screen."
    try:
        png_bytes, (orig_w, orig_h), (scaled_w, scaled_h), err = _capture_image_for_vision(
            source="screen",
            target="",
            max_w=1280,
            draw_grid=True,
        )
        if err or png_bytes is None:
            return err or "Could not capture screen for visual target lookup."

        scale_x = orig_w / float(scaled_w)
        scale_y = orig_h / float(scaled_h)
        prompt = (
            f"Image resolution is {scaled_w}x{scaled_h} with cyan grid lines labeled every 200px.\n"
            f"Locate this UI target on screen: {goal.strip()}\n"
            "Respond ONLY with valid JSON: "
            '{"found": true/false, "x": integer, "y": integer, "label": "short description"}'
        )
        raw_text = _run_gemini_vision(png_bytes, prompt, temperature=0.1)
        m = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
        if not m:
            return f"Vision inspection couldn't parse target coordinates: {raw_text[:160]}"
        parsed = json.loads(m.group(0))
        if not parsed.get("found"):
            return f"Could not find '{goal}' visibly on screen right now."

        sx = max(0, min(orig_w - 1, int(round(float(parsed["x"]) * scale_x))))
        sy = max(0, min(orig_h - 1, int(round(float(parsed["y"]) * scale_y))))
        desc = str(parsed.get("label") or goal)
        if click_immediately:
            _win._click_screen_point(sx, sy)
            return f"Located and clicked '{desc}' at ({sx}, {sy})."
        return f"Found '{desc}' at screen coordinates ({sx}, {sy})."
    except Exception as exc:  # noqa: BLE001
        return f"Visual screen lookup failed: {exc}"
