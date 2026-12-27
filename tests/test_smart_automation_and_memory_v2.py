import functools
import http.server
import socketserver
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import brain  # noqa: E402
import browser_cdp  # noqa: E402
import hud  # noqa: E402
import memory_store  # noqa: E402
import tools  # noqa: E402


TEST_HTML = """<!doctype html>
<html>
<head><meta charset="utf-8"><title>Jarvis CDP Arena</title></head>
<body>
  <main>
    <h1>Jarvis Browser Test</h1>
    <form id="search-form" onsubmit="document.getElementById('result').textContent='SEARCHED:' + document.getElementById('search-box').value; return false;">
      <input id="search-box" type="search" placeholder="Search songs..." />
      <button id="search-btn" type="submit">Go Search</button>
    </form>
    <div id="shadow-host"></div>
    <div id="result">INITIAL</div>
    <div style="margin-top: 2200px;">
      <button id="deep-btn" type="button" onclick="document.getElementById('result').textContent='FOUND_BELOW_FOLD';">
        Reveal Treasure
      </button>
      <button id="danger-btn" type="button" onclick="document.getElementById('result').textContent='DANGER_CLICKED';">
        Place Order Now
      </button>
    </div>
  </main>
  <script>
    const host = document.getElementById('shadow-host');
    const root = host.attachShadow({ mode: 'open' });
    const btn = document.createElement('button');
    btn.textContent = 'Shadow Click Me';
    btn.onclick = () => {
      document.getElementById('result').textContent = 'SHADOW_OK';
    };
    root.appendChild(btn);
  </script>
</body>
</html>
"""


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = TEST_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def test_memory_store_and_integrations() -> None:
    orig_mem_path = memory_store.get_memory_path()
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_mem = Path(tmpdir) / "test_jarvis_memory.json"
        memory_store.set_memory_path(tmp_mem)
        try:
            r1 = memory_store.remember_item("contact", "Mom", "8073380425", "mother")
            r2 = memory_store.remember_item("shortcut", "main workspace", str(ROOT))
            r3 = memory_store.remember_item("shortcut", "college portal", "https://example.org/portal")
            r4 = memory_store.remember_item("fact", "Favorite music language", "Kannada")
            assert "8073380425" in r1
            assert str(ROOT) in r2
            assert "example.org" in r3
            assert "Kannada" in r4

            # Persistence + alias lookup
            assert memory_store.resolve_contact_phone("my mom's") == ("Mom", "8073380425")
            assert memory_store.resolve_shortcut_target("my main workspace") == ("main workspace", str(ROOT))
            recalled = memory_store.recall_items("Mom")
            assert "Mom" in recalled and "8073380425" in recalled

            prompt_block = memory_store.format_memory_prompt_block()
            assert "Contact 'Mom'" in prompt_block
            assert "Shortcut 'main workspace'" in prompt_block
            assert "Kannada" in prompt_block

            # System instruction injection in JarvisBrain
            jb = brain.JarvisBrain(voice_profile="teen_girl")
            sys_inst = jb._build_system_instruction()
            assert "Contact 'Mom'" in sys_inst and "8073380425" in sys_inst
            assert "browser_open_url" in sys_inst

            # open_application & open_website shortcut resolution
            orig_startfile = getattr(tools.os, "startfile", None)
            orig_webopen = tools.webbrowser.open
            opened_targets: list[tuple[str, str]] = []
            tools.os.startfile = lambda p: opened_targets.append(("startfile", str(p)))  # type: ignore[attr-defined]
            tools.webbrowser.open = lambda u, new=2: opened_targets.append(("webopen", str(u))) or True
            try:
                app_res = tools.open_application("my main workspace")
                web_res = tools.open_website("college portal")
                assert "Opened remembered shortcut 'main workspace'" in app_res
                assert "Opened remembered website shortcut 'college portal'" in web_res
                assert ("startfile", str(ROOT)) in opened_targets
                assert ("webopen", "https://example.org/portal") in opened_targets
            finally:
                if orig_startfile is not None:
                    tools.os.startfile = orig_startfile  # type: ignore[attr-defined]
                tools.webbrowser.open = orig_webopen

            # whatsapp_action resolves 'Mom' -> '918073380425' cleanly and verifies 'Mom' header
            orig_ensure_wa = tools._ensure_whatsapp_window
            orig_scan_wa = tools._scan_whatsapp_regions
            orig_resolve_win = tools._resolve_target_window
            orig_send_wa = tools._send_verified_whatsapp_composer
            orig_startfile2 = getattr(tools.os, "startfile", None)
            wa_urls: list[str] = []
            wa_sent: list[tuple[str, bool, str]] = []

            tools.os.startfile = lambda p: wa_urls.append(str(p))  # type: ignore[attr-defined]
            tools._ensure_whatsapp_window = lambda wait_up_to=4.5: (101, "WhatsApp", (0, 0, 1200, 800))
            tools._resolve_target_window = lambda title, wait_up_to=0.5: (101, "WhatsApp", (0, 0, 1200, 800))
            scan_count = 0

            def fake_scan(hwnd, rect):
                nonlocal scan_count
                scan_count += 1
                if scan_count == 1:
                    return {
                        "header_text": "Other Group",
                        "composer": {"cx": 600, "cy": 750},
                        "sidebar_search": None,
                        "elements": [],
                        "ocr": [],
                        "edit_rects": [],
                        "errors": [],
                    }
                return {
                    "header_text": "Mom",
                    "composer": {"cx": 600, "cy": 750},
                    "sidebar_search": None,
                    "elements": [],
                    "ocr": [],
                    "edit_rects": [],
                    "errors": [],
                }

            tools._scan_whatsapp_regions = fake_scan
            tools._send_verified_whatsapp_composer = lambda hwnd, rect, msg, send, label: (
                wa_sent.append((msg, send, label)) or f"Verified & sent '{msg}' to {label}"
            )
            try:
                wa_res = tools.whatsapp_action("Mom", "Reached safely!", send=True)
                assert any("whatsapp://send?phone=918073380425" in u for u in wa_urls), f"Expected 918073380425 URL, got {wa_urls}"
                assert wa_sent and wa_sent[0][0] == "Reached safely!" and wa_sent[0][1] is True
                assert "Mom" in wa_res
            finally:
                tools._ensure_whatsapp_window = orig_ensure_wa
                tools._scan_whatsapp_regions = orig_scan_wa
                tools._resolve_target_window = orig_resolve_win
                tools._send_verified_whatsapp_composer = orig_send_wa
                if orig_startfile2 is not None:
                    tools.os.startfile = orig_startfile2  # type: ignore[attr-defined]

            # Forget + verify removal
            f_res = memory_store.forget_item("contact:mom")
            assert f_res.startswith("Forgot")
            assert memory_store.resolve_contact_phone("Mom") is None
            print("PASS: test_memory_store_and_integrations")
        finally:
            memory_store.set_memory_path(orig_mem_path)


def test_hud_settings_memory_ui_and_bridge() -> None:
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")
    for tok in ("memory-kind-select", "memory-key-input", "memory-value-input", "btn-save-memory", "memory-list"):
        assert tok in html, f"Missing UI id {tok} in index.html"
        assert tok in js, f"Missing UI hook {tok} in app.js"
    assert ".memory-item" in css and "setMemoryEntries" in js

    saved_calls = []
    deleted_calls = []

    def fake_save(kind: str, key: str, value: str):
        saved_calls.append((kind, key, value))
        return True, [{"id": "contact:test", "kind": kind, "label": key, "value": value, "note": ""}], "Saved"

    def fake_del(entry_id: str):
        deleted_calls.append(entry_id)
        return True, [], "Deleted"

    h = hud.JarvisHUD(
        on_text_command=lambda _: None,
        on_trigger_listen=lambda: False,
        on_toggle_mic=lambda: (True, True),
        memory_entries=[{"id": "fact:1", "kind": "fact", "label": "Likes filter coffee", "value": "", "note": ""}],
        on_save_memory=fake_save,
        on_delete_memory=fake_del,
    )
    bridge = hud.HudBridgeApi(h)
    snap = bridge.get_initial_state()
    assert len(snap["memory_entries"]) == 1
    res_add = bridge.save_memory_entry("contact", "Anna", "9988776655")
    assert res_add["ok"] is True and saved_calls == [("contact", "Anna", "9988776655")]
    res_del = bridge.delete_memory_entry("contact:test")
    assert res_del["ok"] is True and deleted_calls == ["contact:test"]
    print("PASS: test_hud_settings_memory_ui_and_bridge")


def test_real_headless_cdp_automation() -> None:
    httpd = socketserver.TCPServer(("127.0.0.1", 0), _QuietHandler)
    port = httpd.server_address[1]
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}/"
        open_msg = browser_cdp.browser_open_url(base_url, headless=True)
        assert "Jarvis CDP Arena" in open_msg, f"Unexpected open message: {open_msg}"

        insp = browser_cdp.browser_inspect_page(headless=True)
        assert "Go Search" in insp and "Shadow Click Me" in insp and "Reveal Treasure" in insp, (
            f"Inspect missed Shadow DOM or below-fold element:\n{insp}"
        )

        # Type into search box + Enter
        t_msg = browser_cdp.browser_type_text("Search songs", "kannada hits", press_enter=True, headless=True)
        assert "Typed 'kannada hits'" in t_msg, t_msg
        read_1 = browser_cdp.browser_read_page(headless=True)
        assert "SEARCHED:kannada hits" in read_1, f"Form submit missed: {read_1}"

        # Click inside open Shadow DOM without OS cursor/focus
        c_shadow = browser_cdp.browser_click_element("Shadow Click Me", headless=True)
        assert "Clicked 'Shadow Click Me'" in c_shadow, c_shadow
        assert "SHADOW_OK" in browser_cdp.browser_read_page(headless=True)

        # Click far below-the-fold button (auto scrollIntoView + CDP mouse click)
        c_deep = browser_cdp.browser_click_element("Reveal Treasure", headless=True)
        assert "Clicked 'Reveal Treasure'" in c_deep, c_deep
        assert "FOUND_BELOW_FOLD" in browser_cdp.browser_read_page(headless=True)

        # Safety guard blocks checkout/destructive click
        c_danger = browser_cdp.browser_click_element("Place Order Now", headless=True)
        assert c_danger.startswith("SAFETY_CONFIRM_REQUIRED:"), f"Safety guard failed: {c_danger}"
        assert "DANGER_CLICKED" not in browser_cdp.browser_read_page(headless=True)

        tabs_txt = browser_cdp.browser_tabs("list", headless=True)
        assert "Jarvis CDP Arena" in tabs_txt, tabs_txt
        print("PASS: test_real_headless_cdp_automation")
    finally:
        browser_cdp.browser_tabs("close_browser", headless=True)
        httpd.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    test_memory_store_and_integrations()
    test_hud_settings_memory_ui_and_bridge()
    test_real_headless_cdp_automation()
    print("ALL SECTION-2 SMART AUTOMATION & MEMORY TESTS PASSED!")
