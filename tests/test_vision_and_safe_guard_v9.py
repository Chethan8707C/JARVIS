from collections import Counter
import os
from pathlib import Path
import re
import sys
import tempfile
import threading

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import brain  # noqa: E402
import hud  # noqa: E402
import main as jarvis_main  # noqa: E402
import secrets_vault  # noqa: E402
import tools  # noqa: E402


def test_vision_dpapi_key_and_analyze_screen() -> None:
    orig_prefs = secrets_vault.get_vault_prefs_path()
    orig_env_key = os.environ.get("GEMINI_API_KEY")
    orig_run_vision = tools._run_gemini_vision
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            secrets_vault.set_vault_prefs_path(tmp / "jarvis_prefs.json")
            os.environ.pop("GEMINI_API_KEY", None)

            # Save key ONLY inside Windows DPAPI vault (not in .env / os.environ initially)
            secrets_vault.save_gemini_api_key("AIzaTestDpapiVisionKey12345")
            # Also verify _resolve_vision_api_key works even when os.environ doesn't have it
            os.environ.pop("GEMINI_API_KEY", None)
            resolved = tools._resolve_vision_api_key()
            assert resolved == "AIzaTestDpapiVisionKey12345", f"Expected DPAPI key, got {resolved!r}"

            # Test image capture + file/screen modes
            img_path = tmp / "terminal_error.png"
            Image.new("RGB", (400, 200), (15, 25, 45)).save(img_path)

            captured_calls: list[dict] = []

            def _fake_vision(png_bytes: bytes, prompt: str, temperature: float = 0.2) -> str:
                captured_calls.append({"len": len(png_bytes), "prompt": prompt, "temp": temperature})
                if "JSON:" in prompt:
                    return '{"found": true, "x": 120, "y": 80, "label": "Play Button"}'
                return "Terminal shows a missing import error on line 4."

            tools._run_gemini_vision = _fake_vision  # type: ignore[assignment]

            qa_file = tools.analyze_screen("What error is shown?", source="file", target=str(img_path))
            assert "Terminal shows a missing import error" in qa_file, qa_file
            assert captured_calls[-1]["len"] > 100

            qa_screen = tools.analyze_screen("What is on screen right now?", source="screen")
            assert "Terminal shows a missing import error" in qa_screen, qa_screen

            loc = tools.find_on_screen_with_vision("Play Button", click_immediately=False)
            assert "Found 'Play Button'" in loc, loc

            # Verify empty image blocking & non-existent file handling
            miss = tools.analyze_screen("Explain", source="file", target=str(tmp / "nope.png"))
            assert "Could not find image file" in miss

        assert "analyze_screen" in {fn.__name__ for fn in tools.ALL_TOOLS}
        assert "resolve_pending_action" in {fn.__name__ for fn in tools.ALL_TOOLS}
        assert "timeout=30000" in (ROOT / "brain.py").read_text(encoding="utf-8") or "JARVIS_HTTP_TIMEOUT_MS" in (ROOT / "brain.py").read_text(encoding="utf-8")
        print("PASS: test_vision_dpapi_key_and_analyze_screen")
    finally:
        tools._run_gemini_vision = orig_run_vision  # type: ignore[assignment]
        secrets_vault.set_vault_prefs_path(orig_prefs)
        if orig_env_key is not None:
            os.environ["GEMINI_API_KEY"] = orig_env_key
        else:
            os.environ.pop("GEMINI_API_KEY", None)


def test_safe_action_confirmation_gate() -> None:
    events: list[dict | None] = []
    orig_sub = tools.subprocess.run
    executed_cmds: list[list[str]] = []

    def _mock_subproc(cmd, *a, **kw):
        executed_cmds.append(list(cmd))

        class _R:
            returncode = 0
            stdout = ""
            stderr = ""

        return _R()

    tools.subprocess.run = _mock_subproc  # type: ignore[assignment]
    tools.set_safe_guard_enabled(True)
    tools.set_confirmation_listener(events.append)
    try:
        # 1. Shutdown requires confirmation and does NOT call shutdown immediately
        res_gate = tools.control_power("shutdown", delay_seconds=10)
        assert res_gate.startswith("CONFIRMATION_REQUIRED"), res_gate
        assert not executed_cmds, f"Shutdown must NOT run before confirm: {executed_cmds}"
        assert events[-1] is not None and "Shut down" in events[-1]["summary"]
        assert "PENDING CONFIRMATION" in tools.format_pending_confirmation_prompt()

        # 2. Cancelling clears pending and never executes shutdown
        cancel_msg = tools.resolve_pending_action("no cancel it")
        assert "Cancelled safely" in cancel_msg
        assert not executed_cmds
        assert events[-1] is None
        assert tools.get_pending_confirmation_summary() is None

        # 3. Confirming executes exact stored action inside bypass context
        res_gate2 = tools.control_power("shutdown", delay_seconds=7)
        assert res_gate2.startswith("CONFIRMATION_REQUIRED")
        assert not executed_cmds
        ok_msg = tools.resolve_pending_action("confirm")
        assert "Shutting down" in ok_msg, ok_msg
        assert executed_cmds == [["shutdown", "/s", "/t", "7"]], executed_cmds

        # 4. Non-destructive 'lock' / 'cancel' power commands do NOT block behind gate
        executed_cmds.clear()
        cancel_power = tools.control_power("cancel")
        assert "Cancelled the scheduled shutdown" in cancel_power
        assert executed_cmds == [["shutdown", "/a"]]

        # 5. Bulk forget / bulk routine delete / close_application gated safely
        res_forget = tools.forget_memory("all")
        assert res_forget.startswith("CONFIRMATION_REQUIRED"), res_forget
        tools.resolve_pending_confirmation(False)

        res_del_rt = tools.delete_routine("all")
        assert res_del_rt.startswith("CONFIRMATION_REQUIRED"), res_del_rt
        tools.resolve_pending_confirmation(False)

        res_close = tools.close_application("notepad")
        assert res_close.startswith("CONFIRMATION_REQUIRED"), res_close
        tools.resolve_pending_confirmation(False)

        # 6. Turning Safe Guard off bypasses gate cleanly
        tools.set_safe_guard_enabled(False)
        tools.close_application("notepad")  # executes without CONFIRMATION_REQUIRED
        assert tools.get_pending_confirmation_summary() is None

        # 7. JarvisApplication fast voice/text confirmation resolver
        tools.set_safe_guard_enabled(True)
        app = object.__new__(jarvis_main.JarvisApplication)
        res_gate3 = tools.control_power("restart", delay_seconds=5)
        assert res_gate3.startswith("CONFIRMATION_REQUIRED")
        fast_no = app._try_fast_confirm_decision("Jarvis nope cancel")
        assert fast_no is not None and fast_no[0] is True and "Cancelled" in fast_no[1]
        print("PASS: test_safe_action_confirmation_gate")
    finally:
        tools.resolve_pending_confirmation(False)
        tools.set_confirmation_listener(None)
        tools.set_safe_guard_enabled(True)
        tools.subprocess.run = orig_sub  # type: ignore[assignment]


def test_hud_safe_guard_wiring_and_no_duplicate_js_consts() -> None:
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")
    hud_py = (ROOT / "hud.py").read_text(encoding="utf-8")

    for tok in ("confirm-banner", "btn-confirm-yes", "btn-confirm-no", "btn-safe-guard"):
        assert tok in html and tok in js, f"Missing UI token: {tok}"
    assert ".confirm-banner" in css
    assert "def resolve_confirmation(" in hud_py and "def toggle_safe_guard(" in hud_py

    # Check top-level IIFE const bindings in ui/app.js for duplicate declarations
    iife_consts = re.findall(r"^  const ([A-Za-z0-9_]+)\s*=", js, flags=re.MULTILINE)
    dupes = [k for k, cnt in Counter(iife_consts).items() if cnt > 1]
    assert not dupes, f"Duplicate top-level const declarations in app.js: {dupes}"
    print("PASS: test_hud_safe_guard_wiring_and_no_duplicate_js_consts")


if __name__ == "__main__":
    test_vision_dpapi_key_and_analyze_screen()
    test_safe_action_confirmation_gate()
    test_hud_safe_guard_wiring_and_no_duplicate_js_consts()
    print("ALL SECTION-1 MULTIMODAL VISION & SAFE GUARD TESTS PASSED!")
