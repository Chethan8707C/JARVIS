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


def _find_jarvis_hud_hwnds() -> list[int]:
    """Return visible HWND(s) belonging to the J.A.R.V.I.S. HUD overlay window."""
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    hwnds: list[int] = []
    enum_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd: int, _lp: int) -> bool:
        if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            if "j.a.r.v.i.s." in _win._get_window_title(int(hwnd)).lower():
                hwnds.append(int(hwnd))
        return True

    user32.EnumWindows(enum_type(_cb), 0)
    return hwnds


def _lower_hud_windows(hwnds: list[int]) -> None:
    """Push Jarvis HUD behind target apps without activating or destroying it."""
    if sys.platform != "win32" or not hwnds:
        return
    user32 = ctypes.windll.user32
    # HWND_BOTTOM = 1, SWP_NOSIZE|SWP_NOMOVE|SWP_NOACTIVATE = 0x0013
    for hwnd in hwnds:
        try:
            user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(1), 0, 0, 0, 0, 0x0013)
        except Exception:  # noqa: BLE001
            pass


def _region_pixel_changed(
    before_img: Any,
    after_img: Any,
    cx: int,
    cy: int,
    radius: int = 80,
) -> bool:
    """Return True if pixels changed noticeably after a click (around target or globally)."""
    try:
        from PIL import ImageChops, ImageStat

        if before_img.size != after_img.size:
            return True
        w, h = before_img.size
        box = (max(0, cx - radius), max(0, cy - radius), min(w, cx + radius), min(h, cy + radius))
        for crop_box in (box, None):
            a = before_img.crop(crop_box) if crop_box else before_img
            b = after_img.crop(crop_box) if crop_box else after_img
            diff = ImageChops.difference(a, b)
            mean_diff = sum(ImageStat.Stat(diff).mean) / 3.0
            if mean_diff >= (3.5 if crop_box else 1.8):
                return True
        return False
    except Exception:  # noqa: BLE001
        return True


def _capture_image_for_vision(
    source: str = "screen",
    target: str = "",
    max_w: int = 1600,
    draw_grid: bool = False,
    return_origin: bool = False,
) -> Any:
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
    origin = (0, 0)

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
            err_ret = (None, (0, 0), (0, 0), "Your clipboard does not contain an image right now.")
            return (*err_ret, origin) if return_origin else err_ret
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
            err_ret = (None, (0, 0), (0, 0), f"Could not find image file '{target}'.")
            return (*err_ret, origin) if return_origin else err_ret
        if img_path.name.lower() in _prod._SENSITIVE_READ_BLOCKLIST:
            err_ret = (None, (0, 0), (0, 0), f"Refusing to read protected file '{img_path.name}'.")
            return (*err_ret, origin) if return_origin else err_ret
        img = Image.open(img_path).convert("RGB")
    else:
        bbox: tuple[int, int, int, int] | None = None
        if target and target.strip() and sys.platform == "win32":
            win = _win._resolve_target_window(target.strip(), wait_up_to=1.0)
            if win is not None:
                l, t, r, b = win[2]
                if (r - l) > 100 and (b - t) > 100:
                    bbox = (max(0, l), max(0, t), r, b)
                    origin = (bbox[0], bbox[1])
        try:
            img = (ImageGrab.grab(bbox=bbox) if bbox else ImageGrab.grab()).convert("RGB")
        except OSError:
            origin = (0, 0)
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
    if draw_grid:
        scaled.save(buf, format="PNG")
    else:
        scaled.save(buf, format="JPEG", quality=88)
    res = (buf.getvalue(), (orig_w, orig_h), (scaled_w, scaled_h), None)
    return (*res, origin) if return_origin else res


_VISION_CLIENT_LOCK = threading.Lock()
_VISION_CLIENT_CACHE: dict[tuple[str, int], Any] = {}


def _get_vision_client(api_key: str, timeout_ms: int) -> Any:
    from google import genai
    from google.genai import types

    cache_key = (api_key, timeout_ms)
    with _VISION_CLIENT_LOCK:
        cached = _VISION_CLIENT_CACHE.get(cache_key)
        if cached is not None:
            return cached
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=max(5000, timeout_ms),
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        _VISION_CLIENT_CACHE.clear()
        _VISION_CLIENT_CACHE[cache_key] = client
        return client


def _run_gemini_vision(
    png_bytes: bytes,
    prompt: str,
    temperature: float = 0.2,
) -> str:
    """Send image + prompt through Gemini Vision with cached client and fallback."""
    from google.genai import types

    api_key = _resolve_vision_api_key()
    if not api_key or api_key == "your_api_key_here":
        raise RuntimeError("GEMINI_API_KEY is missing, so screen/image analysis cannot run.")

    timeout_ms = int(os.getenv("JARVIS_HTTP_TIMEOUT_MS", "12000") or "12000")
    client = _get_vision_client(api_key, timeout_ms)
    mime = "image/png" if png_bytes[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    cfg_kwargs: dict[str, Any] = {"temperature": temperature}
    if temperature <= 0.1:
        cfg_kwargs["response_mime_type"] = "application/json"
        cfg_kwargs["max_output_tokens"] = 160

    vision_models: list[str] = []
    env_m = os.getenv("GEMINI_MODEL", "").strip()
    for mname in (
        env_m,
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash-lite",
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
                    types.Part.from_bytes(data=png_bytes, mime_type=mime),
                    prompt,
                ],
                config=types.GenerateContentConfig(**cfg_kwargs),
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


def find_on_screen_with_vision(
    goal: str,
    click_immediately: bool = False,
    target_window: str = "",
) -> str:
    """Visually locate an icon, button, account tile, or UI target using Gemini Vision and optionally click it.

    Pass target_window (e.g. 'Riot Client', 'Settings', 'Chrome') so Jarvis lowers its own HUD,
    focuses that window, captures it unobstructed, and verifies whether the screen changed after clicking.
    """
    if not goal or not goal.strip():
        return "Provide a short description of what to look for on screen."
    try:
        from PIL import ImageGrab

        hud_hwnds = _find_jarvis_hud_hwnds()
        _lower_hud_windows(hud_hwnds)
        win_hint = target_window.strip()
        resolved_win = None
        if sys.platform == "win32":
            # Focus target_window if provided, or bring the top non-Jarvis window forward when uncovered.
            resolved_win = _win._resolve_target_window(win_hint, wait_up_to=1.5 if win_hint else 0.4)
            if not win_hint and resolved_win is not None:
                win_hint = resolved_win[1]
        time.sleep(0.12)

        png_bytes, (orig_w, orig_h), (scaled_w, scaled_h), err, (origin_x, origin_y) = (
            _capture_image_for_vision(
                source="screen",
                target=win_hint,
                max_w=1280,
                draw_grid=False,
                return_origin=True,
            )
        )
        if err or png_bytes is None:
            return err or "Could not capture screen for visual target lookup."

        prompt = (
            f'Locate "{goal.strip()}" in this UI screenshot.\n'
            "Do NOT match the J.A.R.V.I.S. assistant overlay itself.\n"
            "Respond ONLY with valid JSON: "
            '{"found": true/false, "box_2d": [ymin, xmin, ymax, xmax], "label": "short description"} '
            "where box_2d are normalized integer coordinates in [0, 1000] relative to this image."
        )
        raw_text = _run_gemini_vision(
            png_bytes,
            prompt,
            temperature=0.05,
        )
        m = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
        if not m:
            return f"Vision inspection couldn't parse target coordinates: {raw_text[:160]}"
        parsed = json.loads(m.group(0))
        if not parsed.get("found"):
            return f"Could not find '{goal}' visibly on screen right now."

        box = parsed.get("box_2d")
        if isinstance(box, (list, tuple)) and len(box) == 4:
            ymin, xmin, ymax, xmax = [float(v) for v in box]
            rel_x = int(round(((xmin + xmax) / 2000.0) * orig_w))
            rel_y = int(round(((ymin + ymax) / 2000.0) * orig_h))
        elif "x" in parsed and "y" in parsed:
            rel_x = int(round(float(parsed["x"]) * (orig_w / float(scaled_w))))
            rel_y = int(round(float(parsed["y"]) * (orig_h / float(scaled_h))))
        else:
            return f"Vision response missed coordinates: {raw_text[:160]}"

        rel_x = max(0, min(orig_w - 1, rel_x))
        rel_y = max(0, min(orig_h - 1, rel_y))
        sx = origin_x + rel_x
        sy = origin_y + rel_y
        desc = str(parsed.get("label") or goal)
        if click_immediately:
            bbox = (origin_x, origin_y, origin_x + orig_w, origin_y + orig_h)
            before_img = None
            try:
                before_img = ImageGrab.grab(bbox=bbox).convert("RGB")
            except Exception:  # noqa: BLE001
                pass
            if resolved_win is not None and sys.platform == "win32":
                _win._focus_window(resolved_win[0])
                time.sleep(0.05)
            _win._click_screen_point(sx, sy)
            changed = True
            if before_img is not None:
                time.sleep(0.45)
                try:
                    after_img = ImageGrab.grab(bbox=bbox).convert("RGB")
                    changed = _region_pixel_changed(before_img, after_img, rel_x, rel_y)
                except Exception:  # noqa: BLE001
                    changed = True
            if changed:
                return f"Located and clicked '{desc}' at ({sx}, {sy}); the screen updated."
            return (
                f"Clicked '{desc}' at ({sx}, {sy}), but the screen looked unchanged right after. "
                "The click may have missed or the app did not respond."
            )
        return f"Found '{desc}' at screen coordinates ({sx}, {sy})."
    except Exception as exc:  # noqa: BLE001
        return f"Visual screen lookup failed: {exc}"


def _match_account_ocr_line(account_hint: str, cand_text: str) -> float:
    """Score how well a visible OCR line matches a spoken Google account name (e.g. 'chidanandar', 'chethan')."""
    import difflib

    q = re.sub(r"[^a-z0-9@._]+", "", (account_hint or "").lower())
    cand_raw = (cand_text or "").strip().lower()
    cand_compact = re.sub(r"[^a-z0-9@._]+", "", cand_raw)
    if not q or not cand_compact:
        return 0.0
    if q in cand_compact:
        return 1.0
    for word in re.findall(r"[a-z0-9._]+", cand_raw):
        if len(word) < 3:
            continue
        if q in word or (len(word) >= 5 and q.startswith(word[:5])):
            return 0.92
        ratio = difflib.SequenceMatcher(None, q, word).ratio()
        if ratio >= 0.72:
            return ratio
    return difflib.SequenceMatcher(None, q, cand_compact[: len(q) + 4]).ratio()


def _find_google_account_chooser_window() -> tuple[int, str, tuple[int, int, int, int]] | None:
    """Find a visible browser window showing Google Sign-In / Choose an account."""
    if sys.platform != "win32":
        return None
    import psutil

    browser_exes = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe"}
    browser_pids: set[int] = set()
    for p in psutil.process_iter(["pid", "name"]):
        try:
            if (p.info.get("name") or "").lower() in browser_exes:
                browser_pids.add(int(p.info["pid"]))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    user32 = ctypes.windll.user32

    class _RECT(ctypes.Structure):
        _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]

    found: list[tuple[int, str, tuple[int, int, int, int]]] = []
    enum_t = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd: int, _lp: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in browser_pids:
            return True
        title = _win._get_window_title(int(hwnd))
        low = title.lower()
        if "choose an account" in low or ("sign in" in low and "google" in low) or "google accounts" in low or "accounts.google" in low:
            r = _RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(r)) and (r.r - r.l) >= 350 and (r.b - r.t) >= 250:
                found.append((int(hwnd), title, (r.l, r.t, r.r, r.b)))
                return False
        return True

    user32.EnumWindows(enum_t(_cb), 0)
    return found[0] if found else None


def _pick_google_account_on_screen(
    browser_win: tuple[int, str, tuple[int, int, int, int]],
    account_hint: str,
) -> tuple[bool, str]:
    """Select the requested Google account inside Chrome/Edge's Choose an account page."""
    from . import ui_automation as _ui

    hwnd, title, rect = browser_win
    _lower_hud_windows(_find_jarvis_hud_hwnds())
    _win._focus_window(hwnd)
    time.sleep(0.25)

    ocr_items = _ui._ocr_scan_window(rect)
    best_score = 0.0
    best_item: dict[str, Any] | None = None
    for item in ocr_items:
        txt = str(item.get("text") or "")
        low = txt.lower()
        if any(stop_w in low for stop_w in ("choose an account", "privacy policy", "terms of service", "use another")):
            continue
        score = _match_account_ocr_line(account_hint, txt)
        if score > best_score:
            best_score = score
            best_item = item

    clicked_desc = ""
    if best_item is not None and best_score >= 0.72:
        _win._focus_window(hwnd)
        _win._click_screen_point(int(best_item["cx"]), int(best_item["cy"]))
        clicked_desc = str(best_item.get("text") or account_hint)
    else:
        vis_res = find_on_screen_with_vision(
            goal=f"the Google account row for '{account_hint}'",
            click_immediately=True,
            target_window=title,
        )
        if not vis_res.startswith("Located and clicked"):
            return False, f"Couldn't locate Google account '{account_hint}' cleanly ({vis_res})."
        clicked_desc = account_hint

    time.sleep(1.6)
    after_ocr = " ".join(str(it.get("text") or "").lower() for it in _ui._ocr_scan_window(rect))
    if any(auth_w in after_ocr for auth_w in ("enter your password", "2-step verification", "verify it's you", "captcha", "wrong password")):
        return False, f"Clicked '{clicked_desc}', but Google asks for password/verification in Chrome — please finish it there."
    return True, clicked_desc


def _launch_valorant_with_google(
    account_hint: str = "",
    want_google: bool = True,
    launch_game: bool = True,
) -> str:
    """Launch Riot Client, sign in via Google account chooser if signed out, and click Play for VALORANT."""
    if sys.platform != "win32":
        return "VALORANT is only supported on Windows."

    import subprocess
    from . import apps as _apps, ui_automation as _ui

    clean_acct = re.sub(r"\b(?:the|my|account|google|gmail|id|using|with|in|from|on|or)\b", " ", account_hint or "", flags=re.I)
    clean_acct = re.sub(r"\s+", " ", clean_acct).strip()

    if _win._is_process_running(("VALORANT-Win64-Shipping.exe", "VALORANT.exe")):
        win = _win._find_window_by_process_or_title(("VALORANT-Win64-Shipping.exe", "VALORANT.exe"), title_substr="VALORANT")
        if win is not None:
            _win._focus_window(win[0])
        if clean_acct:
            return f"VALORANT is already running; close VALORANT and sign out of Riot Client if you want the '{clean_acct}' account."
        return "VALORANT is already running."

    signed_in_now = False
    chooser_now = _find_google_account_chooser_window()
    if chooser_now is not None and clean_acct:
        ok_pick, pick_msg = _pick_google_account_on_screen(chooser_now, clean_acct)
        if not ok_pick:
            return pick_msg
        signed_in_now = True
        time.sleep(2.5)

    riot_win = _win._find_window_by_process_or_title(("Riot Client.exe", "RiotClientUx.exe"), title_substr="Riot Client")
    if riot_win is None:
        riot_services = Path(r"C:\Riot Games\Riot Client\RiotClientServices.exe")
        if riot_services.is_file():
            args = [str(riot_services)]
            if launch_game:
                args.extend(["--launch-product=valorant", "--launch-patchline=live"])
            subprocess.Popen(args, cwd=str(riot_services.parent))
        else:
            start_hit = _apps._find_start_app("valorant") or _apps._find_start_app("riot client")
            if start_hit is None:
                return "I could not locate VALORANT or Riot Client on this system."
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{start_hit[1]}"])

        wait_dl = time.monotonic() + 16.0
        while time.monotonic() < wait_dl:
            if _win._is_process_running(("VALORANT-Win64-Shipping.exe", "VALORANT.exe")):
                return "Launched VALORANT directly."
            riot_win = _win._find_window_by_process_or_title(("Riot Client.exe", "RiotClientUx.exe"), title_substr="Riot Client")
            if riot_win is not None:
                break
            time.sleep(0.45)

    if riot_win is None:
        return "Started Riot Client, but its window didn't appear within 16 seconds."

    time.sleep(1.0)
    clicked_google = signed_in_now
    deadline = time.monotonic() + 26.0
    while time.monotonic() < deadline:
        if _win._is_process_running(("VALORANT-Win64-Shipping.exe", "VALORANT.exe")):
            return (
                f"Signed in with Google ('{clean_acct}') and launched VALORANT!"
                if (signed_in_now and clean_acct)
                else "VALORANT is starting up!"
            )
        riot_win = _win._find_window_by_process_or_title(("Riot Client.exe", "RiotClientUx.exe"), title_substr="Riot Client")
        if riot_win is None:
            time.sleep(0.5)
            continue
        hwnd, rect = riot_win
        _lower_hud_windows(_find_jarvis_hud_hwnds())
        _win._focus_window(hwnd)
        time.sleep(0.2)

        matched_play = _ui._find_and_click_via_uia(hwnd, ("play",))
        if matched_play == "play":
            time.sleep(1.5)
            if clean_acct and not signed_in_now:
                return f"Riot Client was already signed in, so I clicked Play for VALORANT (sign out first to switch to '{clean_acct}')."
            return (
                f"Signed in using '{clean_acct}' Google account and clicked Play for VALORANT!"
                if (signed_in_now and clean_acct)
                else "Opened Riot Client and clicked Play for VALORANT!"
            )

        ocr_items = _ui._ocr_scan_window(rect)
        ocr_texts = [str(it.get("text") or "").lower() for it in ocr_items]
        joined = " | ".join(ocr_texts)
        if not ocr_items:
            time.sleep(0.8)
            continue

        if any(w == "play" or w.startswith("play ") for w in ocr_texts) and "username" not in joined:
            if _ui._find_and_click_via_ocr(rect, target_word="play"):
                time.sleep(1.5)
                if clean_acct and not signed_in_now:
                    return f"Riot Client was already signed in, so I clicked Play for VALORANT (sign out first to switch to '{clean_acct}')."
                return (
                    f"Signed in using '{clean_acct}' Google account and clicked Play for VALORANT!"
                    if (signed_in_now and clean_acct)
                    else "Opened Riot Client and clicked Play for VALORANT!"
                )

        is_login_screen = any(k in joined for k in ("username", "password", "stay signed in", "sign-in", "qr code"))
        if is_login_screen and want_google and not clicked_google:
            g_res = find_on_screen_with_vision(
                goal="the white Google 'G' sign-in button directly below the PASSWORD box",
                click_immediately=True,
                target_window="Riot Client",
            )
            if not g_res.startswith("Located and clicked"):
                return f"Opened Riot Client login, but couldn't click Google sign-in reliably ({g_res})."
            clicked_google = True

            ch_dl = time.monotonic() + 9.0
            chooser_hit = None
            while time.monotonic() < ch_dl:
                chooser_hit = _find_google_account_chooser_window()
                if chooser_hit is not None:
                    break
                time.sleep(0.45)

            if chooser_hit is not None:
                if not clean_acct:
                    _win._focus_window(chooser_hit[0])
                    return "Opened Riot Client and clicked Google sign-in — Google's account chooser is open in Chrome!"
                ok_pick, pick_msg = _pick_google_account_on_screen(chooser_hit, clean_acct)
                if not ok_pick:
                    return pick_msg
                signed_in_now = True
                time.sleep(2.2)
                continue

        time.sleep(0.8)

    return "Opened Riot Client, but sign-in or VALORANT Play didn't finish in time — check Riot Client on screen."
