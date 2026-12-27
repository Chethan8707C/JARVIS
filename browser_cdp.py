"""Pure-Python Chrome DevTools Protocol (CDP) browser automation over WebSockets.

Allows J.A.R.V.I.S. to inspect full page DOMs (including Shadow DOM and offscreen scrolled
elements), type into inputs, click links/buttons, read page content, and switch tabs in either
silent headless mode (port 9226) or visible persistent-login mode (port 9225) without moving the
OS mouse cursor, calling SendInput, or stealing focus from the user's active window.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from websockets.sync.client import connect as ws_connect

VISIBLE_CDP_PORT = 9225
HEADLESS_CDP_PORT = 9226

_SITE_SHORTCUTS: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "yt": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
    "chatgpt": "https://chatgpt.com",
    "github": "https://github.com",
    "instagram": "https://www.instagram.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "netflix": "https://www.netflix.com",
    "whatsapp web": "https://web.whatsapp.com",
    "drive": "https://drive.google.com",
}

_SENSITIVE_CLICK_TERMS = (
    "place order",
    "complete purchase",
    "confirm purchase",
    "pay now",
    "submit payment",
    "buy now",
    "checkout",
    "delete account",
    "permanently delete",
    "close account",
    "send money",
    "transfer money",
)


def _find_browser_executable() -> str | None:
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(local_app, "Google", "Chrome", "Application", "chrome.exe") if local_app else "",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        os.path.join(local_app, "Microsoft", "Edge", "Application", "msedge.exe") if local_app else "",
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return None


def _profile_dir(headless: bool) -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".jarvis"))
    sub = "CdpHeadless" if headless else "CdpVisible"
    path = base / "Jarvis" / sub
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_navigation_url(raw_input: str) -> str:
    raw = (raw_input or "").strip()
    key = raw.lower().strip()
    if key in _SITE_SHORTCUTS:
        return _SITE_SHORTCUTS[key]
    if key.startswith(("http://", "https://", "file://")):
        return raw
    if re_domain_like(key):
        return "https://" + raw
    return f"https://www.google.com/search?q={urllib.parse.quote_plus(raw)}"


def re_domain_like(text: str) -> bool:
    if not text or " " in text:
        return False
    return text.startswith("localhost") or "." in text


def _http_json(url: str, timeout: float = 2.0, method: str = "GET") -> Any:
    req = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


class _CdpModeSession:
    """Manages one Chrome/Edge CDP instance (headless or visible) + active page WebSocket."""

    def __init__(self, port: int, headless: bool) -> None:
        self.port = port
        self.headless = headless
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[Any] | None = None
        self._ws: Any = None
        self._ws_url: str = ""
        self._target_id: str = ""
        self._msg_id = 0

    def _base_http(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _close_ws(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:  # noqa: BLE001
                pass
        self._ws = None
        self._ws_url = ""

    def _list_pages_raw(self) -> list[dict[str, Any]]:
        try:
            items = _http_json(f"{self._base_http()}/json/list", timeout=1.2)
            if not isinstance(items, list):
                return []
            return [t for t in items if isinstance(t, dict) and t.get("type") == "page"]
        except Exception:  # noqa: BLE001
            return []

    def ensure_browser(self) -> tuple[bool, str]:
        with self._lock:
            if self._is_port_up():
                return True, ""

            exe = _find_browser_executable()
            if not exe:
                return False, "Neither Google Chrome nor Microsoft Edge was found for browser automation."

            flags = [
                exe,
                f"--remote-debugging-port={self.port}",
                f"--user-data-dir={_profile_dir(self.headless)}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--window-size=1366,860",
            ]
            if self.headless:
                flags.extend(["--headless=new", "--disable-gpu", "--mute-audio"])

            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0) if self.headless else 0
            try:
                self._proc = subprocess.Popen(
                    flags,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creation,
                )
            except OSError as exc:
                return False, f"Failed to launch browser: {exc}"

            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                if self._is_port_up():
                    return True, ""
                if self._proc is not None and self._proc.poll() is not None:
                    break
                time.sleep(0.12)
            return False, f"Browser CDP port {self.port} did not become ready in time."

    def _is_port_up(self) -> bool:
        try:
            info = _http_json(f"{self._base_http()}/json/version", timeout=0.6)
            return isinstance(info, dict) and bool(info.get("webSocketDebuggerUrl") or info.get("Browser"))
        except Exception:  # noqa: BLE001
            return False

    def _create_tab(self, url: str = "about:blank") -> dict[str, Any] | None:
        encoded = urllib.parse.quote(url, safe=":/?&=#%+~,-.")
        for method in ("PUT", "GET"):
            try:
                res = _http_json(f"{self._base_http()}/json/new?{encoded}", timeout=2.5, method=method)
                if isinstance(res, dict) and res.get("webSocketDebuggerUrl"):
                    return res
            except urllib.error.HTTPError as exc:
                if exc.code == 405:
                    continue
            except Exception:  # noqa: BLE001
                pass
        return None

    def _ensure_page_ws(self, new_tab: bool = False) -> tuple[bool, str]:
        ok, err = self.ensure_browser()
        if not ok:
            return False, err

        pages = self._list_pages_raw()
        target: dict[str, Any] | None = None

        if new_tab or not pages:
            target = self._create_tab("about:blank")
            if target is None:
                pages = self._list_pages_raw()
        if target is None and pages:
            if self._target_id:
                for p in pages:
                    if p.get("id") == self._target_id:
                        target = p
                        break
            if target is None:
                target = pages[0]

        if target is None or not target.get("webSocketDebuggerUrl"):
            return False, "No inspectable browser tab was available."

        ws_url = str(target["webSocketDebuggerUrl"])
        tid = str(target.get("id", ""))
        if self._ws is not None and self._ws_url == ws_url:
            return True, ""

        self._close_ws()
        try:
            self._ws = ws_connect(ws_url, max_size=8_388_608, open_timeout=4.0, close_timeout=2.0)
            self._ws_url = ws_url
            self._target_id = tid
            self._send_raw("Page.enable", {})
            self._send_raw("Runtime.enable", {})
            return True, ""
        except Exception as exc:  # noqa: BLE001
            self._close_ws()
            return False, f"Failed to attach to browser tab: {exc}"

    def _send_raw(self, method: str, params: dict[str, Any] | None = None, timeout: float = 8.0) -> dict[str, Any]:
        if self._ws is None:
            raise RuntimeError("WebSocket is not connected")
        self._msg_id += 1
        req_id = self._msg_id
        payload = json.dumps({"id": req_id, "method": method, "params": params or {}})
        self._ws.send(payload)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remaining = max(0.1, deadline - time.monotonic())
            raw = self._ws.recv(timeout=remaining)
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="replace")
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"].get("message", msg["error"])))
                return dict(msg.get("result") or {})
        raise TimeoutError(f"CDP call '{method}' timed out")

    def cdp(self, method: str, params: dict[str, Any] | None = None, new_tab: bool = False) -> dict[str, Any]:
        with self._lock:
            for attempt in range(2):
                ok, err = self._ensure_page_ws(new_tab=(new_tab and attempt == 0))
                if not ok:
                    raise RuntimeError(err)
                try:
                    return self._send_raw(method, params)
                except Exception:
                    self._close_ws()
                    if attempt == 1:
                        raise
            raise RuntimeError("CDP call failed")

    def eval_js(self, expr: str) -> Any:
        res = self.cdp(
            "Runtime.evaluate",
            {
                "expression": f"(() => {{ {expr} }})()",
                "returnByValue": True,
                "awaitPromise": True,
            },
        )
        exc_details = res.get("exceptionDetails")
        if exc_details:
            txt = exc_details.get("text") or str(exc_details)
            raise RuntimeError(f"Page JS error: {txt}")
        return (res.get("result") or {}).get("value")

    def wait_document_ready(self, timeout: float = 6.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                state = self.eval_js("return document.readyState || 'loading';")
                if state in ("interactive", "complete"):
                    if state == "complete":
                        return
                    time.sleep(0.2)
                    return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.15)

    def navigate(self, url: str, new_tab: bool = False) -> dict[str, Any]:
        with self._lock:
            self.cdp("Page.navigate", {"url": url}, new_tab=new_tab)
            time.sleep(0.25)
            self.wait_document_ready(timeout=6.0)
            time.sleep(0.35)
            info = self.eval_js("return { title: document.title || '', url: location.href || '' };")
            return info if isinstance(info, dict) else {"title": "", "url": url}

    def list_tabs(self) -> list[dict[str, str]]:
        with self._lock:
            pages = self._list_pages_raw()
            out: list[dict[str, str]] = []
            for p in pages:
                out.append(
                    {
                        "id": str(p.get("id", "")),
                        "title": str(p.get("title", "") or "(untitled)"),
                        "url": str(p.get("url", "")),
                        "active": "yes" if str(p.get("id", "")) == self._target_id else "",
                    }
                )
            return out

    def switch_tab(self, target: str) -> tuple[bool, str]:
        with self._lock:
            pages = self._list_pages_raw()
            if not pages:
                return False, "No open browser tabs found."
            t_low = (target or "").strip().lower()
            chosen: dict[str, Any] | None = None
            if t_low.isdigit():
                idx = int(t_low) - 1
                if 0 <= idx < len(pages):
                    chosen = pages[idx]
            if chosen is None:
                for p in pages:
                    hay = f"{p.get('title', '')} {p.get('url', '')} {p.get('id', '')}".lower()
                    if t_low and t_low in hay:
                        chosen = p
                        break
            if chosen is None:
                return False, f"No browser tab matched '{target}'."
            self._target_id = str(chosen["id"])
            self._close_ws()
            ok, err = self._ensure_page_ws(new_tab=False)
            if not ok:
                return False, err
            return True, f"Switched to tab: {chosen.get('title', '')} ({chosen.get('url', '')})"

    def close_tab(self, target: str = "") -> str:
        with self._lock:
            pages = self._list_pages_raw()
            if not pages:
                return "No browser tabs are open."
            tid = self._target_id or str(pages[0].get("id", ""))
            if target.strip():
                t_low = target.strip().lower()
                for idx, p in enumerate(pages):
                    if (t_low.isdigit() and int(t_low) - 1 == idx) or (
                        t_low in f"{p.get('title', '')} {p.get('url', '')}".lower()
                    ):
                        tid = str(p.get("id", ""))
                        break
            try:
                urllib.request.urlopen(f"{self._base_http()}/json/close/{tid}", timeout=1.5).read()
            except Exception:  # noqa: BLE001
                pass
            if tid == self._target_id:
                self._target_id = ""
                self._close_ws()
            return "Closed browser tab cleanly."

    def shutdown(self) -> str:
        with self._lock:
            self._close_ws()
            self._target_id = ""
            if self._proc is not None and self._proc.poll() is None:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=3.0)
                except Exception:  # noqa: BLE001
                    try:
                        self._proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
                self._proc = None
                return "Closed Jarvis-managed browser cleanly."
            return "Browser session reset."


_MANAGERS_LOCK = threading.Lock()
_VISIBLE_SESSION = _CdpModeSession(VISIBLE_CDP_PORT, headless=False)
_HEADLESS_SESSION = _CdpModeSession(HEADLESS_CDP_PORT, headless=True)


def _get_session(headless: bool = False) -> _CdpModeSession:
    return _HEADLESS_SESSION if headless else _VISIBLE_SESSION


def shutdown_all_cdp_browsers() -> None:
    _HEADLESS_SESSION.shutdown()
    _VISIBLE_SESSION.shutdown()


_JS_COMMON_HELPERS = r"""
function jarvisWalkElements(root, out, seen, depth) {
  if (!root || depth > 4) return;
  const nodes = root.querySelectorAll
    ? root.querySelectorAll(
        'a[href], button, input, textarea, select, [role="button"], [role="link"], ' +
        '[role="menuitem"], [role="tab"], [contenteditable="true"], ytd-video-renderer a#video-title'
      )
    : [];
  for (const el of nodes) {
    if (seen.has(el)) continue;
    seen.add(el);
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') continue;
    if (el.disabled) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 4 || rect.height < 4) continue;
    out.push(el);
  }
  const all = root.querySelectorAll ? root.querySelectorAll('*') : [];
  for (const host of all) {
    if (host.shadowRoot) {
      jarvisWalkElements(host.shadowRoot, out, seen, depth + 1);
    }
  }
}

function jarvisLabelOf(el) {
  const txt = (
    el.getAttribute('aria-label') ||
    el.innerText ||
    el.textContent ||
    el.getAttribute('title') ||
    el.getAttribute('placeholder') ||
    el.getAttribute('alt') ||
    el.getAttribute('name') ||
    el.value ||
    ''
  ).replace(/\s+/g, ' ').trim();
  return txt.slice(0, 110);
}
"""


def browser_open_url(url_or_site: str, headless: bool = False, new_tab: bool = False) -> str:
    """Open a URL or site shortcut inside the CDP-controlled browser tab (visible or headless)."""
    target_raw = (url_or_site or "").strip()
    if not target_raw:
        return "Tell me which website or search query to open."
    url = resolve_navigation_url(target_raw)
    sess = _get_session(headless=headless)
    try:
        info = sess.navigate(url, new_tab=new_tab)
        mode_note = "silently in background headless browser" if headless else "in focused CDP browser tab"
        title = (info.get("title") or "").strip() or "(loading)"
        cur_url = info.get("url") or url
        return f"Opened {cur_url} {mode_note}. Page title: {title}"
    except Exception as exc:  # noqa: BLE001
        return f"Browser automation error opening '{url}': {exc}"


def browser_inspect_page(query: str = "", max_items: int = 50, headless: bool = False) -> str:
    """List interactive DOM elements (including scrolled below-the-fold and Shadow DOM items) with numeric IDs."""
    sess = _get_session(headless=headless)
    limit = max(10, min(100, int(max_items or 50)))
    q_json = json.dumps((query or "").strip().lower())
    expr = (
        _JS_COMMON_HELPERS
        + f"""
        const q = {q_json};
        const out = [];
        const seen = new WeakSet();
        jarvisWalkElements(document, out, seen, 0);
        const items = [];
        let uid = 0;
        for (const el of out) {{
          const tag = (el.tagName || '').toLowerCase();
          const role = (el.getAttribute('role') || '').toLowerCase();
          const itype = (el.getAttribute('type') || '').toLowerCase();
          const label = jarvisLabelOf(el);
          const placeholder = (el.getAttribute('placeholder') || '').trim();
          const val = (tag === 'input' || tag === 'textarea' || tag === 'select') ? String(el.value || '').slice(0, 60) : '';
          const href = tag === 'a' ? String(el.getAttribute('href') || '').slice(0, 80) : '';
          const hay = (label + ' ' + placeholder + ' ' + val + ' ' + href + ' ' + tag + ' ' + role).toLowerCase();
          if (q && !hay.includes(q)) continue;
          if (!label && !placeholder && tag !== 'input' && tag !== 'textarea') continue;
          uid += 1;
          el.setAttribute('data-jarvis-uid', String(uid));
          items.push({{
            uid,
            kind: role || (itype ? tag + ':' + itype : tag),
            label: label || placeholder || '(input)',
            val,
            href,
          }});
          if (items.length >= {limit}) break;
        }}
        return {{
          title: document.title || '',
          url: location.href || '',
          items,
          totalFound: out.length,
        }};
        """
    )
    try:
        res = sess.eval_js(expr)
        if not isinstance(res, dict):
            return "Could not inspect page DOM."
        lines = [f"Page: {res.get('title', '')} ({res.get('url', '')})"]
        items = res.get("items") or []
        if not items:
            lines.append("No matching interactive DOM controls found.")
        else:
            for it in items:
                extra = ""
                if it.get("val"):
                    extra += f" value='{it['val']}'"
                if it.get("href"):
                    extra += f" href='{it['href']}'"
                lines.append(f"[{it['uid']}] <{it['kind']}> {it['label']}{extra}")
        return "\n".join(lines)
    except Exception as exc:  # noqa: BLE001
        return f"Browser inspect failed: {exc}"


def browser_click_element(target: str, headless: bool = False) -> str:
    """Click a web page button, link, video title, or element by UID ('3') or visible text/label via CDP."""
    raw = (target or "").strip()
    if not raw:
        return "Tell me which element text or UID to click."
    sess = _get_session(headless=headless)
    target_json = json.dumps(raw)
    expr = (
        _JS_COMMON_HELPERS
        + f"""
        const rawTarget = {target_json};
        const uidMatch = rawTarget.match(/^#?(\\d+)$/);
        let chosen = null;
        if (uidMatch) {{
          chosen = document.querySelector('[data-jarvis-uid="' + uidMatch[1] + '"]');
        }}
        if (!chosen) {{
          const q = rawTarget.toLowerCase();
          const out = [];
          const seen = new WeakSet();
          jarvisWalkElements(document, out, seen, 0);
          let bestScore = 0;
          for (const el of out) {{
            const lbl = jarvisLabelOf(el).toLowerCase();
            if (!lbl) continue;
            let s = 0;
            if (lbl === q) s = 100;
            else if (lbl.startsWith(q)) s = 80;
            else if (lbl.includes(q)) s = 60;
            if (s > bestScore) {{
              bestScore = s;
              chosen = el;
            }}
          }}
        }}
        if (!chosen) return {{ ok: false, reason: 'not_found' }};
        const label = jarvisLabelOf(chosen);
        chosen.scrollIntoView({{ block: 'center', inline: 'center', behavior: 'instant' }});
        const r = chosen.getBoundingClientRect();
        const cx = r.left + r.width / 2;
        const cy = r.top + r.height / 2;
        const inViewport = cx >= 0 && cy >= 0 && cx <= window.innerWidth && cy <= window.innerHeight && r.width > 0 && r.height > 0;
        const hit = inViewport ? document.elementFromPoint(cx, cy) : null;
        const hitMatches = !!(hit && (hit === chosen || chosen.contains(hit) || hit.contains(chosen)));
        const useMouseEvent = inViewport && hitMatches;
        const lowLabel = label.toLowerCase();
        const sensitiveTerms = [
          'place order', 'complete purchase', 'confirm purchase', 'pay now',
          'submit payment', 'buy now', 'checkout', 'delete account',
          'permanently delete', 'close account', 'send money', 'transfer money'
        ];
        if (sensitiveTerms.some((t) => lowLabel.includes(t))) {{
          return {{ ok: true, sensitive: true, label }};
        }}
        if (!useMouseEvent) {{
          chosen.click();
        }}
        return {{
          ok: true,
          sensitive: false,
          label,
          tag: (chosen.tagName || '').toLowerCase(),
          cx,
          cy,
          useMouseEvent,
        }};
        """
    )
    try:
        info = sess.eval_js(expr)
        if not isinstance(info, dict) or not info.get("ok"):
            return f"Could not find clickable element matching '{raw}' on this page."

        label = str(info.get("label") or raw)
        if info.get("sensitive"):
            return (
                f"SAFETY_CONFIRM_REQUIRED: Found sensitive action button '{label}'. "
                "Stopped safely without clicking — ask the user to confirm first."
            )

        if info.get("useMouseEvent"):
            cx = float(info["cx"])
            cy = float(info["cy"])
            sess.cdp("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": cx, "y": cy})
            sess.cdp("Input.dispatchMouseEvent", {"type": "mousePressed", "x": cx, "y": cy, "button": "left", "clickCount": 1})
            sess.cdp("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": cx, "y": cy, "button": "left", "clickCount": 1})
        time.sleep(0.45)
        sess.wait_document_ready(timeout=4.0)
        page_info = sess.eval_js("return { title: document.title || '', url: location.href || '' };")
        title = (page_info or {}).get("title", "")
        cur_url = (page_info or {}).get("url", "")
        return f"Clicked '{label}'. Page is now: {title} ({cur_url})"
    except Exception as exc:  # noqa: BLE001
        return f"Browser click failed: {exc}"


def browser_type_text(target: str, text: str, press_enter: bool = True, headless: bool = False) -> str:
    """Focus a web input/search box by UID or label/placeholder and type cleanly via CDP without touching OS focus."""
    if text is None:
        return "Provide text to type."
    sess = _get_session(headless=headless)
    target_json = json.dumps((target or "").strip())
    focus_expr = (
        _JS_COMMON_HELPERS
        + f"""
        const rawTarget = {target_json};
        const uidM = rawTarget.match(/^#?(\\d+)$/);
        let el = uidM ? document.querySelector('[data-jarvis-uid="' + uidM[1] + '"]') : null;
        if (!el) {{
          const out = [], seen = new WeakSet();
          jarvisWalkElements(document, out, seen, 0);
          const editables = out.filter((n) => {{
            const t = (n.tagName || '').toLowerCase();
            return t === 'input' || t === 'textarea' || n.getAttribute('contenteditable') === 'true' || n.getAttribute('role') === 'textbox' || n.getAttribute('role') === 'searchbox';
          }});
          const q = rawTarget.toLowerCase();
          if (q) {{
            el = editables.find((n) => jarvisLabelOf(n).toLowerCase().includes(q) || (n.getAttribute('placeholder') || '').toLowerCase().includes(q) || (n.getAttribute('name') || '').toLowerCase().includes(q));
          }}
          if (!el && !q && editables.length > 0) {{
            el = editables.find((n) => (n.getAttribute('type') || '').toLowerCase() === 'search' || jarvisLabelOf(n).toLowerCase().includes('search')) || editables[0];
          }}
        }}
        if (!el) return {{ ok: false }};
        el.scrollIntoView({{ block: 'center', inline: 'center', behavior: 'instant' }});
        el.focus();
        const isNativeVal = el.tagName === 'INPUT' || el.tagName === 'TEXTAREA';
        if (isNativeVal) {{
          el.value = '';
          el.dispatchEvent(new Event('input', {{ bubbles: true }}));
        }} else {{
          const sel = window.getSelection();
          const range = document.createRange();
          range.selectNodeContents(el);
          sel.removeAllRanges();
          sel.addRange(range);
        }}
        const r = el.getBoundingClientRect();
        return {{
          ok: true,
          label: jarvisLabelOf(el) || el.getAttribute('placeholder') || el.tagName,
          cx: r.left + r.width / 2,
          cy: r.top + r.height / 2,
        }};
        """
    )
    try:
        info = sess.eval_js(focus_expr)
        if not isinstance(info, dict) or not info.get("ok"):
            return f"Could not find input field matching '{target}'."

        cx = float(info["cx"])
        cy = float(info["cy"])
        if cx > 0 and cy > 0:
            sess.cdp("Input.dispatchMouseEvent", {"type": "mousePressed", "x": cx, "y": cy, "button": "left", "clickCount": 1})
            sess.cdp("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": cx, "y": cy, "button": "left", "clickCount": 1})

        sess.cdp("Input.insertText", {"text": text})
        if press_enter:
            sess.cdp(
                "Input.dispatchKeyEvent",
                {"type": "rawKeyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13},
            )
            sess.cdp(
                "Input.dispatchKeyEvent",
                {"type": "char", "text": "\r", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13},
            )
            sess.cdp(
                "Input.dispatchKeyEvent",
                {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13},
            )
            time.sleep(0.55)
            sess.wait_document_ready(timeout=4.0)
        page_info = sess.eval_js("return { title: document.title || '', url: location.href || '' };")
        return (
            f"Typed '{text}' into '{info.get('label', 'input')}'"
            + (" and submitted Enter." if press_enter else ".")
            + f" Page: {(page_info or {}).get('title', '')} ({(page_info or {}).get('url', '')})"
        )
    except Exception as exc:  # noqa: BLE001
        return f"Browser type failed: {exc}"


def browser_read_page(max_chars: int = 3500, headless: bool = False) -> str:
    """Read structured visible text content and headings from the active browser tab via CDP."""
    sess = _get_session(headless=headless)
    bounded = max(400, min(12000, int(max_chars or 3500)))
    try:
        res = sess.eval_js(
            f"""
            const root = document.querySelector('main, article, [role="main"]') || document.body;
            const raw = root ? (root.innerText || root.textContent || '') : '';
            const text = raw.replace(/\\n{{3,}}/g, '\\n\\n').trim().slice(0, {bounded});
            return {{
              title: document.title || '',
              url: location.href || '',
              text,
            }};
            """
        )
        if not isinstance(res, dict):
            return "Could not read page content."
        return f"Title: {res.get('title', '')}\nURL: {res.get('url', '')}\n\n{res.get('text', '')}"
    except Exception as exc:  # noqa: BLE001
        return f"Browser read failed: {exc}"


def browser_scroll_page(direction: str = "down", amount: int = 650, headless: bool = False) -> str:
    """Scroll the CDP browser tab without needing OS focus."""
    sess = _get_session(headless=headless)
    px = max(120, min(4000, int(amount or 650)))
    dy = -px if (direction or "down").strip().lower() == "up" else px
    try:
        pos = sess.eval_js(
            f"""
            window.scrollBy({{ top: {dy}, left: 0, behavior: 'instant' }});
            return {{ y: Math.round(window.scrollY), h: document.documentElement.scrollHeight }};
            """
        )
        y = (pos or {}).get("y", 0)
        h = (pos or {}).get("h", 0)
        return f"Scrolled {'up' if dy < 0 else 'down'} ({y}/{h} px)."
    except Exception as exc:  # noqa: BLE001
        return f"Browser scroll failed: {exc}"


def browser_tabs(action: str = "list", target: str = "", headless: bool = False) -> str:
    """Manage CDP browser tabs and history ('list', 'switch', 'close', 'back', 'close_browser')."""
    sess = _get_session(headless=headless)
    norm = (action or "list").strip().lower()
    if norm == "list":
        tabs = sess.list_tabs()
        if not tabs:
            return "No CDP browser tabs are currently open."
        return "\n".join(
            f"[{i+1}]{'*' if t['active'] else ''} {t['title']} ({t['url']})"
            for i, t in enumerate(tabs)
        )
    if norm == "switch":
        _, msg = sess.switch_tab(target)
        return msg
    if norm == "close":
        return sess.close_tab(target)
    if norm == "back":
        try:
            sess.eval_js("history.back(); return true;")
            time.sleep(0.4)
            info = sess.eval_js("return { title: document.title || '', url: location.href || '' };")
            return f"Went back to: {(info or {}).get('title', '')} ({(info or {}).get('url', '')})"
        except Exception as exc:  # noqa: BLE001
            return f"Browser back failed: {exc}"
    if norm in ("close_browser", "quit", "shutdown"):
        return sess.shutdown()
    return "Valid browser_tabs actions: 'list', 'switch', 'close', 'back', 'close_browser'."
