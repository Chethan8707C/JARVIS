import ctypes
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import brain  # noqa: E402
import history_store  # noqa: E402
import hotkeys  # noqa: E402
import hud  # noqa: E402
import main as jarvis_main  # noqa: E402
import memory_store  # noqa: E402
import routines_store  # noqa: E402
import tools  # noqa: E402


def _build_minimal_pdf_bytes(line_text: str) -> bytes:
    """Create a valid single-page PDF containing selectable Helvetica text."""
    esc = line_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT\n/F1 12 Tf\n72 720 Td\n({esc}) Tj\nET\n".encode("latin-1")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1")
            + stream
            + b"endstream\nendobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    return bytes(out)


def test_global_hotkeys_register_and_dispatch() -> None:
    assert hotkeys.normalize_hotkey_spec("ctrl + alt + j") == "Ctrl+Alt+J"
    assert hotkeys.normalize_hotkey_spec("shift-ctrl-m") == "Ctrl+Shift+M"
    assert hotkeys.parse_hotkey_spec("x") is None  # modifier required

    events: list[str] = []
    ev_ptt = threading.Event()
    mgr = hotkeys.GlobalHotkeyManager(
        on_ptt=lambda: (events.append("ptt"), ev_ptt.set()),
        on_mute=lambda: events.append("mute"),
        on_toggle_hud=lambda: events.append("hud"),
    )
    # Use high F-keys so test never collides with live daemon's Ctrl+Alt+J/M bindings
    mgr.configure(
        enabled=True,
        ptt_hotkey="Ctrl+Alt+F9",
        mute_hotkey="Ctrl+Alt+F10",
        hud_hotkey="Ctrl+Alt+F11",
    )
    info = mgr.start()
    try:
        assert info["enabled"] is True
        assert info["ptt"] == "Ctrl+Alt+F9"
        assert info["status"]["ptt"]["registered"] is True, f"PTT hotkey bind failed: {info}"
        assert info["status"]["mute"]["registered"] is True, f"Mute hotkey bind failed: {info}"
        assert info["status"]["hud"]["registered"] is True, f"HUD hotkey bind failed: {info}"

        # Live rebind
        rebound = mgr.configure(ptt_hotkey="Ctrl+Shift+F9")
        assert rebound["ptt"] == "Ctrl+Shift+F9"
        assert rebound["status"]["ptt"]["registered"] is True

        # Dispatch action handler
        mgr.dispatch_action("ptt")
        assert ev_ptt.wait(timeout=1.0)
        assert "ptt" in events

        # Disable cleanly
        disabled = mgr.configure(enabled=False)
        assert disabled["enabled"] is False
        assert disabled["status"]["ptt"]["registered"] is False
    finally:
        mgr.stop()

    # Verify JarvisApplication panic-mute stops active speech/listening cleanly
    app = object.__new__(jarvis_main.JarvisApplication)
    app._stop_event = threading.Event()
    app._ptt_event = threading.Event()
    app._listen_interrupt_event = threading.Event()
    app._promote_active_event = threading.Event()
    app._state_lock = threading.Lock()
    app._wake_lock = threading.Lock()
    app._pending_wake_seq = 1
    app._pending_wake_until = time.monotonic() + 5.0
    app._current_state = "LISTENING"
    app._mic_enabled = True
    app.hud = None
    app.tray = None

    stopped = {"flag": False}

    class _FakeVoice:
        has_microphone = True

        def stop_speaking(self) -> None:
            stopped["flag"] = True

    app.voice = _FakeVoice()
    app._ptt_event.set()
    app._hotkey_panic_mute()
    assert stopped["flag"] is True
    assert app._mic_enabled is False
    assert app._get_state() == "STANDBY"
    assert not app._ptt_event.is_set()
    assert app._listen_interrupt_event.is_set()

    # Second panic-mute toggles mic back on cleanly
    app._hotkey_panic_mute()
    assert app._mic_enabled is True
    print("PASS: test_global_hotkeys_register_and_dispatch")


def test_alarms_and_custom_routines() -> None:
    orig_alarms = routines_store.get_alarms_path()
    orig_routines = routines_store.get_routines_path()
    orig_alert_cb = tools._TIMER_ALERT_CALLBACK
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            routines_store.set_alarms_path(tmp / "alarms.json")
            routines_store.set_routines_path(tmp / "routines.json")

            assert routines_store.parse_clock_time("7:00 AM") == (7, 0, 0)
            assert routines_store.parse_clock_time("21:30") == (21, 30, 0)
            assert routines_store.parse_clock_time("9:15pm") == (21, 15, 0)
            assert routines_store.parse_clock_time("99:00") is None

            # Daily 7 AM recurring alarm persisted + exposed in unified list_active_timers()
            ok, al_daily, msg_daily = routines_store.add_or_update_alarm("7:00 AM", "Morning Alarm", "daily")
            assert ok and al_daily is not None, msg_daily
            assert "daily" in msg_daily.lower()
            unified = tools.list_active_timers()
            assert any(t["id"] == al_daily["id"] and t.get("kind") == "alarm" for t in unified)

            # Real clock firing in ~1.5s via background scheduler
            fired: list[str] = []
            fired_ev = threading.Event()

            def _on_alert(txt: str) -> None:
                fired.append(txt)
                if "Quick Clock Check" in txt:
                    fired_ev.set()

            tools.set_timer_alert_listener(_on_alert)
            target_dt = datetime.now() + timedelta(seconds=2)
            ok2, _al2, _msg2 = routines_store.add_or_update_alarm(
                target_dt.strftime("%H:%M:%S"),
                "Quick Clock Check",
                "once",
            )
            assert ok2
            assert fired_ev.wait(timeout=5.0), f"Wall-clock alarm did not fire cleanly: {fired}"
            assert any("Quick Clock Check" in m for m in fired)

            # Cancel daily alarm cleanly
            cancel_msg = tools.cancel_alarm("Morning Alarm")
            assert "Cancelled 1 alarm" in cancel_msg

            # Custom multi-step routine parsing, persistence & fast trigger matching
            save_msg = tools.save_routine(
                "Coding Mode",
                "open VS Code, start lo-fi music, and enable Stay Awake",
                "coding mode, dev mode",
            )
            assert "Coding Mode" in save_msg and "3 steps" in save_msg

            # Definition phrase must NOT false-trigger routine execution
            assert routines_store.match_routine_trigger("When I say coding mode, open VS Code") is None
            hit = routines_store.match_routine_trigger("coding mode")
            assert hit is not None and hit["id"] == "coding_mode"
            assert routines_store.match_routine_trigger("run dev mode") is not None

            ran_calls: list[tuple[str, str]] = []
            orig_open = tools.open_application
            orig_music = tools.play_music
            orig_awake = tools.control_keep_awake
            try:
                tools.open_application = lambda app: (ran_calls.append(("open_app", app)) or f"Opened {app}")
                tools.play_music = lambda query="", language="": (ran_calls.append(("play_music", query)) or f"Playing {query}")
                tools.control_keep_awake = lambda action="on", **kw: (ran_calls.append(("keep_awake", action)) or f"Stay awake {action}")

                res_run = tools.run_routine("coding mode")
                assert "Coding Mode" in res_run
                assert ("open_app", "VS Code") in ran_calls
                assert any(k == "play_music" and "lo" in v.lower() for k, v in ran_calls)
                assert ("keep_awake", "on") in ran_calls
            finally:
                tools.open_application = orig_open
                tools.play_music = orig_music
                tools.control_keep_awake = orig_awake

            assert "Coding Mode" in tools.list_routines()
            assert "Deleted routine" in tools.delete_routine("Coding Mode")
            routines_store.stop_alarm_scheduler()
        print("PASS: test_alarms_and_custom_routines")
    finally:
        routines_store.stop_alarm_scheduler()
        tools.set_timer_alert_listener(orig_alert_cb)
        routines_store.set_alarms_path(orig_alarms)
        routines_store.set_routines_path(orig_routines)


def test_clipboard_files_and_docs() -> None:
    _prev_kind, prev_clip = tools._read_windows_clipboard()
    try:
        # Clipboard copy/clean & readback
        res_copy = tools.paste_into_active_window("[happy] Hey there! Ready to roll.", paste_now=False)
        assert "clipboard" in res_copy.lower()
        readback = tools.read_clipboard()
        assert "Hey there! Ready to roll." in readback and "[happy]" not in readback

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            pdf_path = tmp / "Chethan_Resume_2026.pdf"
            pdf_path.write_bytes(_build_minimal_pdf_bytes("Chethan C AI Systems Internship Resume"))

            notes_path = tmp / "sprint_notes.md"
            notes_path.write_text("# Sprint Notes\n- Ship global hotkeys\n- Add PDF reader\n", encoding="utf-8")

            docx_path = tmp / "project_brief.docx"
            with zipfile.ZipFile(docx_path, "w") as zf:
                zf.writestr(
                    "word/document.xml",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    "<w:body><w:p><w:r><w:t>Architecture overview for JARVIS Section 3.</w:t></w:r></w:p></w:body>"
                    "</w:document>",
                )

            secret_env = tmp / ".env"
            secret_env.write_text("GEMINI_API_KEY=AIzaSecretDontExpose", encoding="utf-8")

            found_pdf = tools.find_local_files("resume", folder=str(tmp), file_type="pdf")
            assert "Chethan_Resume_2026.pdf" in found_pdf, found_pdf

            pdf_text = tools.read_document_file(str(pdf_path))
            assert "Chethan C AI Systems Internship Resume" in pdf_text, pdf_text

            docx_text = tools.read_document_file(str(docx_path))
            assert "Architecture overview for JARVIS Section 3" in docx_text, docx_text

            md_text = tools.read_document_file(str(notes_path))
            assert "Ship global hotkeys" in md_text, md_text

            # Security guard blocks reading .env / vault files
            blocked = tools.read_document_file(str(secret_env))
            assert "Refusing to read" in blocked, blocked

        tool_names = {getattr(fn, "__name__", "") for fn in tools.ALL_TOOLS}
        expected = {
            "set_alarm",
            "cancel_alarm",
            "save_routine",
            "run_routine",
            "list_routines",
            "delete_routine",
            "read_clipboard",
            "paste_into_active_window",
            "find_local_files",
            "read_document_file",
            "search_chat_history",
        }
        missing = expected - tool_names
        assert not missing, f"Missing tools in ALL_TOOLS: {missing}"
        print("PASS: test_clipboard_files_and_docs")
    finally:
        if prev_clip:
            tools._write_windows_clipboard(prev_clip)


def test_persistent_history_and_brain_context() -> None:
    orig_hist = history_store.get_history_path()
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            hpath = Path(tmpdir) / "jarvis_history.json"
            history_store.set_history_path(hpath)

            h1 = hud.JarvisHUD(
                on_text_command=lambda _t: None,
                on_trigger_listen=lambda: True,
                on_toggle_mic=lambda: (True, True),
                persist_history=True,
            )
            mid = h1.add_message("USER", "(Voice command — transcribing...)")
            h1.update_message(mid, "summarize my sprint notes")
            h1.add_message("JARVIS", "Your sprint notes cover hotkeys and PDF search.", emotion="happy")

            raw_disk = hpath.read_text(encoding="utf-8")
            parsed_disk = json.loads(raw_disk)
            assert parsed_disk.get("encrypted") is True
            assert "summarize my sprint notes" not in raw_disk, "History should be encrypted on disk!"

            # Simulate restart by constructing a brand new JarvisHUD instance
            h2 = hud.JarvisHUD(
                on_text_command=lambda _t: None,
                on_trigger_listen=lambda: True,
                on_toggle_mic=lambda: (True, True),
                persist_history=True,
            )
            snap = h2.get_snapshot()
            assert len(snap["messages"]) == 2
            assert snap["messages"][0]["text"] == "summarize my sprint notes"
            assert snap["messages"][1]["emotion"] == "happy"

            search_res = h2._handle_search_history("sprint")
            assert len(search_res["messages"]) == 2

            voice_search = tools.search_chat_history("hotkeys")
            assert "hotkeys and PDF search" in voice_search

            # Brain turn history persistence & cleanup across reboot
            history_store.save_brain_turns(
                [
                    {
                        "role": "user",
                        "text": (
                            "Listen carefully to the user's voice audio above.\n"
                            "Transcript guess: find my resume\n"
                            "[Other voice recognition hypotheses: find my region]"
                        ),
                    },
                    {"role": "model", "text": "[happy] Found Chethan_Resume_2026.pdf!"},
                    {"role": "user", "text": "dangling trailing prompt"},
                ]
            )
            restored_turns = history_store.load_brain_turns()
            assert len(restored_turns) == 2  # trailing incomplete user turn trimmed cleanly
            assert restored_turns[0]["role"] == "user"
            assert restored_turns[1]["role"] == "model"

            # Verify JarvisBrain cleans voice wrapper & resets persistent history
            jb = brain.JarvisBrain(persist_history=True)
            cleaned_q = jb._clean_turn_text(
                "user",
                "Listen carefully to the user's voice audio above.\nTranscript guess: find my resume\n[Other voice recognition hypotheses: foo]",
            )
            assert cleaned_q == "find my resume", cleaned_q

            h2._handle_clear_history()
            assert h2.get_snapshot()["messages"] == []
            assert history_store.get_hud_history() == []
            assert history_store.load_brain_turns() == []

            jb.reset_memory()
            assert history_store.load_brain_turns() == []
        print("PASS: test_persistent_history_and_brain_context")
    finally:
        history_store.set_history_path(orig_hist)


def test_ui_hotkeys_routines_history_wiring() -> None:
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")
    hud_py = (ROOT / "hud.py").read_text(encoding="utf-8")
    main_py = (ROOT / "main.py").read_text(encoding="utf-8")
    spec = (ROOT / "packaging" / "jarvis.spec").read_text(encoding="utf-8")
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")

    for tok in (
        "history-search-input",
        "btn-clear-history",
        "btn-hotkeys-toggle",
        "hotkey-ptt-input",
        "hotkey-mute-input",
        "btn-save-hotkeys",
        "alarm-time-input",
        "btn-save-alarm",
        "routine-name-input",
        "routine-actions-input",
        "btn-save-routine",
        "routines-list",
    ):
        assert tok in html, f"Missing HUD HTML id: {tok}"

    for tok in (
        "search_history",
        "clear_history",
        "update_hotkeys",
        "save_alarm",
        "save_routine",
        "run_routine_now",
        "delete_routine_entry",
        "setHotkeysInfo",
        "setRoutines",
        "clearMessages",
    ):
        assert tok in js, f"Missing JS hook: {tok}"

    for tok in (".transcript-toolbar", ".history-search-input", ".history-clear-btn"):
        assert tok in css, f"Missing CSS rule: {tok}"

    for tok in (
        "def search_history(",
        "def clear_history(",
        "def update_hotkeys(",
        "def save_alarm(",
        "def save_routine(",
        "def run_routine_now(",
        "def delete_routine_entry(",
    ):
        assert tok in hud_py, f"Missing HudBridgeApi method: {tok}"

    assert "GlobalHotkeyManager" in main_py and "match_routine_trigger" in main_py
    for pkg_tok in ("pypdf", "hotkeys", "history_store", "routines_store"):
        assert pkg_tok in spec, f"Missing hiddenimport {pkg_tok} in jarvis.spec"
    assert "pypdf" in reqs
    print("PASS: test_ui_hotkeys_routines_history_wiring")


if __name__ == "__main__":
    test_global_hotkeys_register_and_dispatch()
    test_alarms_and_custom_routines()
    test_clipboard_files_and_docs()
    test_persistent_history_and_brain_context()
    test_ui_hotkeys_routines_history_wiring()
    print("ALL SECTION-3 PRODUCTIVITY, SHORTCUTS, ROUTINES & HISTORY TESTS PASSED!")
