import os
from pathlib import Path
import queue
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import hud  # noqa: E402
import main as jarvis_main  # noqa: E402
import voice  # noqa: E402


def test_markdown_display_preservation_and_tts_sanitization() -> None:
    sample = (
        "[excited] Here is your quick script! 😊\n\n"
        "Run **this** with `python app.py`:\n"
        "```python\nprint('hello jarvis')\n```\n"
        "- Item one\n"
        "- See https://example.com/docs"
    )
    em_tts, tts_clean = voice.extract_emotion_and_sanitize(sample)
    em_disp, disp_clean = voice.extract_emotion_for_display(sample)

    assert em_tts == "excited" and em_disp == "excited"
    assert "😊" not in tts_clean and "😊" not in disp_clean
    assert "```" not in tts_clean and "**" not in tts_clean and "`" not in tts_clean
    assert "```python" in disp_clean and "**this**" in disp_clean and "`python app.py`" in disp_clean

    # Verify speak_stream emits markdown via on_display_update while TTS speaks sanitized chunks
    ve = voice.VoiceEngine()
    orig_synth = ve._synthesize_chunk_to_temp
    orig_play = ve._play_mp3_file
    spoken_chunks: list[str] = []
    display_updates: list[tuple[str, str]] = []
    text_updates: list[tuple[str, str]] = []
    created: list[str] = []

    try:
        def fake_synth(chunk: str, *args, **kwargs) -> str:
            spoken_chunks.append(chunk)
            fd, p = tempfile.mkstemp(suffix=".mp3", prefix="jarvis_md_")
            os.close(fd)
            created.append(p)
            return p

        def fake_play(path: str, *args, **kwargs) -> bool:
            return True

        ve._synthesize_chunk_to_temp = fake_synth  # type: ignore[method-assign]
        ve._play_mp3_file = fake_play  # type: ignore[method-assign]
        ve._audio_output_ready = True

        def tokens():
            yield "[happy] Check **this** snippet.\n"
            yield "```bash\necho ok\n```"

        em, _clean = ve.speak_stream(
            tokens(),
            on_text_update=lambda e, t: text_updates.append((e, t)),
            on_display_update=lambda e, t: display_updates.append((e, t)),
        )
        assert em == "happy"
        assert text_updates and "```" not in text_updates[-1][1]
        assert display_updates and "```bash" in display_updates[-1][1] and "**this**" in display_updates[-1][1]
        assert all("```" not in ch and "**" not in ch for ch in spoken_chunks), spoken_chunks
        print("PASS: test_markdown_display_preservation_and_tts_sanitization")
    finally:
        ve._synthesize_chunk_to_temp = orig_synth  # type: ignore[method-assign]
        ve._play_mp3_file = orig_play  # type: ignore[method-assign]
        for p in created:
            try:
                os.remove(p)
            except OSError:
                pass
        ve.cleanup()


def test_mini_overlay_mode_and_bridge_links() -> None:
    resized: list[tuple[int, int]] = []
    shown: list[bool] = []
    mini_callbacks: list[bool] = []

    class _FakeWindow:
        width = 1160
        height = 710
        on_top = False

        def resize(self, w: int, h: int, *_a) -> None:
            self.width = w
            self.height = h
            resized.append((w, h))

        def show(self) -> None:
            shown.append(True)

        def evaluate_js(self, _s: str) -> None:
            pass

    h = hud.JarvisHUD(
        on_text_command=lambda _t: None,
        on_trigger_listen=lambda: False,
        on_toggle_mic=lambda: (False, False),
        on_toggle_mini_mode=mini_callbacks.append,
        persist_history=False,
    )
    h._window = _FakeWindow()  # type: ignore[assignment]
    h._ready.set()
    api = hud.HudBridgeApi(h)

    snap0 = api.get_initial_state()
    assert snap0["mini_mode"] is False
    assert snap0["ui_theme"] == "default"

    th1 = api.select_ui_theme("jarvis")
    assert th1["ok"] is True and th1["ui_theme"] == "jarvis"
    assert api.get_initial_state()["ui_theme"] == "jarvis"
    th2 = api.select_ui_theme("ultron")
    assert th2["ok"] is True and th2["ui_theme"] == "ultron"
    th3 = api.select_ui_theme("unknown-bad")
    assert th3["ui_theme"] == "default"

    res1 = api.toggle_mini_mode()
    assert res1["mini_mode"] is True and h.is_mini_mode is True
    assert resized[-1] == (420, 640)
    assert h._window.on_top is True
    assert mini_callbacks[-1] is True

    res2 = api.toggle_mini_mode()
    assert res2["mini_mode"] is False and h.is_mini_mode is False
    assert resized[-1] == (1160, 710)
    assert h._window.on_top is False
    assert mini_callbacks[-1] is False

    # Verify external URL gate rejects unsafe URI schemes cleanly
    bad_url = api.open_external_url("javascript:alert(1)")
    assert bad_url["ok"] is False
    file_url = api.open_external_url("file:///c:/Windows/win.ini")
    assert file_url["ok"] is False

    # Check create_window enables transparent glass and supports mini mode dimensions
    hud_src = (ROOT / "hud.py").read_text(encoding="utf-8")
    assert "min_size=(360, 110)" in hud_src
    assert "transparent=True" in hud_src
    print("PASS: test_mini_overlay_mode_and_bridge_links")


def test_coordinator_routes_display_markdown_while_tts_stays_clean() -> None:
    app = object.__new__(jarvis_main.JarvisApplication)
    app._stop_event = threading.Event()
    app._ptt_event = threading.Event()
    app._listen_interrupt_event = threading.Event()
    app._promote_active_event = threading.Event()
    app._command_queue = queue.Queue()
    app._state_lock = threading.Lock()
    app._wake_lock = threading.Lock()
    app._pending_wake_seq = -1
    app._pending_wake_until = 0.0
    app._current_state = "STANDBY"
    app._mic_enabled = False
    app._auto_show_on_wake = False

    shown_msgs: list[tuple[str, str, str]] = []
    spoken: list[str] = []

    class _FakeHUD:
        def set_state(self, _s: str) -> None:
            pass

        def set_audio_level(self, _lvl: float) -> None:
            pass

        def add_message(self, sender: str, text: str, emotion: str = "") -> int:
            shown_msgs.append((sender, text, emotion))
            return len(shown_msgs)

        def update_message(self, _mid: int, text: str) -> None:
            if shown_msgs:
                s, _old, e = shown_msgs[-1]
                shown_msgs[-1] = (s, text, e)

    class _FakeBrain:
        def think(self, _t: str, **_kw) -> str:
            return "[happy] Try **this**:\n```py\nx = 1\n```"

    class _FakeVoice:
        has_audio_output = True

        def speak(self, text: str, **_kw) -> None:
            _, clean = voice.extract_emotion_and_sanitize(text)
            spoken.append(clean)

    app.hud = _FakeHUD()
    app.tray = None
    app.brain = _FakeBrain()
    app.voice = _FakeVoice()

    th = threading.Thread(target=app._coordinator_loop, daemon=True)
    th.start()
    app._command_queue.put(("USER", "give me code", [], None))
    import time as _t
    deadline = _t.monotonic() + 3.0
    while _t.monotonic() < deadline and not spoken:
        _t.sleep(0.03)
    app._stop_event.set()
    th.join(timeout=2.0)

    jarvis_msgs = [m for m in shown_msgs if m[0] == "JARVIS"]
    assert jarvis_msgs and "```py" in jarvis_msgs[-1][1] and "**this**" in jarvis_msgs[-1][1], jarvis_msgs
    assert spoken and "```" not in spoken[0] and "**" not in spoken[0], spoken
    print("PASS: test_coordinator_routes_display_markdown_while_tts_stays_clean")


def test_desktop_ui_and_android_alarms_routines_wiring() -> None:
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")
    tray_py = (ROOT / "tray.py").read_text(encoding="utf-8")

    for marker in ("btn-mini-mode", "mini-status-strip", "mini-last-reply", "hero-state-title", "nav-chat", "fonts/fonts.css", "ui-theme-select", "theme-btn-jarvis", "theme-btn-ultron"):
        assert marker in html, marker
    for marker in ("btn-mini-mode", "mini-status-strip", "mini-last-reply", "hero-state-title", "drawJarvisOrb", "drawUltronOrb", "setUiTheme"):
        assert marker in js, marker
    for marker in ("renderRichMessageBody", "code-copy-btn", "msg-copy-btn", "copyTextWithFeedback", "open_external_url", "setMiniMode"):
        assert marker in js, marker
    for marker in (".code-block-card", "body.mini-mode", ".msg-copy-btn", "background: transparent !important", ".hud-nav", ".hud-right", 'body[data-theme="jarvis"]', 'body[data-theme="ultron"]'):
        assert marker in css, marker
    assert (ROOT / "ui" / "fonts" / "fonts.css").is_file()
    assert "Compact Mini Overlay" in tray_py

    # Verify JS uses safe textContent/DOM nodes instead of raw HTML injection in Markdown renderer
    renderer_slice = js[js.index("function appendInlineRichText") : js.index("function addMessage")]
    assert "innerHTML" not in renderer_slice.replace('bodyEl.innerHTML = "";', ""), "Unsafe innerHTML found inside Markdown renderer!"

    # Verify Android alarms & routines files + wiring + minSdk 21 compatibility
    android_dir = ROOT / "JarvisAndroid" / "app" / "src" / "main"
    store_java = (android_dir / "java" / "com" / "jarvis" / "mobile" / "JarvisRoutineAlarmStore.java").read_text(encoding="utf-8")
    recv_java = (android_dir / "java" / "com" / "jarvis" / "mobile" / "JarvisAlarmReceiver.java").read_text(encoding="utf-8")
    manifest = (android_dir / "AndroidManifest.xml").read_text(encoding="utf-8")
    brain_java = (android_dir / "java" / "com" / "jarvis" / "mobile" / "JarvisBrain.java").read_text(encoding="utf-8")
    main_java = (android_dir / "java" / "com" / "jarvis" / "mobile" / "MainActivity.java").read_text(encoding="utf-8")
    bg_java = (android_dir / "java" / "com" / "jarvis" / "mobile" / "JarvisBackgroundService.java").read_text(encoding="utf-8")
    layout_xml = (android_dir / "res" / "layout" / "activity_main.xml").read_text(encoding="utf-8")

    assert "String.join" not in store_java and "String.join" not in main_java, "String.join requires API 26+, minSdk is 21!"
    assert "AlarmManager" in store_java and "addOrUpdateAlarm" in store_java and "executeRoutineSteps" in store_java
    assert "ACTION_ALARM_FIRED" in recv_java and "rescheduleAllEnabledAlarms" in recv_java
    assert "JarvisAlarmReceiver" in manifest and "SCHEDULE_EXACT_ALARM" in manifest and "RECEIVE_BOOT_COMPLETED" in manifest
    for tool in ("set_alarm", "cancel_alarm", "save_routine", "run_routine", "list_routines", "delete_routine"):
        assert tool in brain_java, tool
    for view_id in ("drawer_alarm_time", "spinner_alarm_repeat", "btn_drawer_add_alarm", "drawer_routine_name", "drawer_routine_actions", "btn_drawer_save_routine", "drawer_routines_list"):
        assert view_id in layout_xml and view_id in main_java, view_id
    assert "RECEIVER_NOT_EXPORTED" in main_java and "matchRoutineTrigger" in main_java and "matchRoutineTrigger" in bg_java
    print("PASS: test_desktop_ui_and_android_alarms_routines_wiring")


if __name__ == "__main__":
    test_markdown_display_preservation_and_tts_sanitization()
    test_mini_overlay_mode_and_bridge_links()
    test_coordinator_routes_display_markdown_while_tts_stays_clean()
    test_desktop_ui_and_android_alarms_routines_wiring()
    print("ALL SECTION-4 UI, MINI OVERLAY & ANDROID ALARMS/ROUTINES TESTS PASSED!")
