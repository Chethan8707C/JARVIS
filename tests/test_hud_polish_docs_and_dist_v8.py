from pathlib import Path
import sys
import threading
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import brain  # noqa: E402
import hud  # noqa: E402
import main as jarvis_main  # noqa: E402
import tools  # noqa: E402
import voice  # noqa: E402


def test_offline_sapi_tts_fallback_and_health_banner() -> None:
    alerts: list[dict] = []
    ve = voice.VoiceEngine(on_health_event=alerts.append)
    try:
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None

        # 1. Verify Windows System.Speech offline WAV synthesis produces a real WAV file
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            wav_file = Path(tmpdir) / "sapi_test.wav"
            ok = ve._synthesize_sapi_wav(
                "Offline voice check ready.",
                str(wav_file),
                voice.VOICE_PROFILES["teen_girl"],
                emotion="happy",
            )
            assert ok is True and wav_file.is_file()
            raw = wav_file.read_bytes()
            assert raw[:4] == b"RIFF" and len(raw) > 2000, f"Invalid SAPI WAV: {len(raw)} bytes"

        # 2. Verify Edge-TTS failure falls back to SAPI WAV & emits tts_fallback health alert, then recovers
        orig_synth = ve._synthesize_chunk_to_temp

        def _failing_edge(*_a, **_kw):
            raise RuntimeError("No internet / Edge TTS down")

        ve._synthesize_chunk_to_temp = _failing_edge  # type: ignore[method-assign]
        try:
            fallback_path = ve._synthesize_chunk_with_fallback(
                "Offline fallback works.",
                voice.VOICE_PROFILES["teen_girl"],
                "neutral",
            )
            assert fallback_path.endswith(".wav") and Path(fallback_path).is_file()
            ve._safe_remove_temp_file(fallback_path)
            assert any(a["id"] == "tts_fallback" and a["active"] is True for a in alerts), alerts

            # Recover when Edge-TTS returns
            with tempfile.NamedTemporaryFile(prefix="edge_ok_", suffix=".mp3", delete=False) as tf:
                tf.write(b"ID3fake")
                fake_mp3 = tf.name
            ve._synthesize_chunk_to_temp = lambda *_a, **_kw: fake_mp3  # type: ignore[method-assign]
            rec_path = ve._synthesize_chunk_with_fallback(
                "Back online.",
                voice.VOICE_PROFILES["teen_girl"],
                "happy",
            )
            assert rec_path == fake_mp3
            ve._safe_remove_temp_file(rec_path)
            assert alerts[-1]["id"] == "tts_fallback" and alerts[-1]["active"] is False
        finally:
            ve._synthesize_chunk_to_temp = orig_synth  # type: ignore[method-assign]

        # 3. Verify Brain quota & API key health banner emission
        b_alerts: list[dict] = []
        jb = brain.JarvisBrain(persist_history=False, on_health_event=b_alerts.append)
        q_msg = jb._classify_and_emit_api_error("429 RESOURCE_EXHAUSTED: Quota exceeded for metric")
        assert "quota" in q_msg.lower()
        assert any(a["id"] == "gemini_quota" and a["active"] and a["action"] == "open_settings_api" for a in b_alerts)

        k_msg = jb._classify_and_emit_api_error("API_KEY_INVALID: API key not valid")
        assert "invalid" in k_msg.lower()
        assert any(a["id"] == "gemini_key" and a["active"] and a["level"] == "error" for a in b_alerts)
        print("PASS: test_offline_sapi_tts_fallback_and_health_banner")
    finally:
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None


def test_hud_mic_meter_macro_chips_and_health_ui() -> None:
    # Build lightweight JarvisApplication instance without opening WebView
    app = object.__new__(jarvis_main.JarvisApplication)
    app._stop_event = threading.Event()
    app._ptt_event = threading.Event()
    app._listen_interrupt_event = threading.Event()
    app._promote_active_event = threading.Event()
    app._state_lock = threading.Lock()
    app._wake_lock = threading.Lock()
    app._pending_wake_seq = -1
    app._pending_wake_until = 0.0
    app._current_state = "STANDBY"
    app._mic_enabled = True
    app._auto_show_on_wake = True
    app._gaming_mode = False
    app._pre_game_mic = True
    app._pre_game_autoshow = True
    app._health_alerts = {}
    app.tray = None
    app._command_queue = __import__("queue").Queue()

    class _FakeVoice:
        has_microphone = True

        def stop_speaking(self) -> None:
            pass

        def get_mic_meter_snapshot(self) -> dict:
            return {
                "has_mic": True,
                "level": 0.42,
                "rms": 210.0,
                "baseline": 20.0,
                "threshold": 83.0,
                "threshold_norm": 0.16,
                "capturing": True,
            }

    class _FakeHotkeys:
        def get_info(self) -> dict:
            return {"ptt": "Ctrl+Alt+J", "mute": "Ctrl+Alt+M"}

    class _FakeBrain:
        def think(self, text: str) -> str:
            return text

    app.voice = _FakeVoice()
    app.hotkeys = _FakeHotkeys()
    app.brain = _FakeBrain()

    h = hud.JarvisHUD(
        on_text_command=lambda _t: None,
        on_trigger_listen=lambda: True,
        on_toggle_mic=lambda: (True, True),
        persist_history=False,
        get_mic_level=app._get_mic_meter_from_hud,
        on_run_macro=app._run_macro_from_hud,
    )
    app.hud = h

    meter = h._handle_get_mic_level()
    assert meter["has_mic"] is True and meter["level"] == 0.42 and meter["muted"] is False

    # Health ordering: error sorts before warn; dismiss removes target alert
    app._on_health_event({"id": "tts_fallback", "active": True, "level": "warn", "title": "TTS", "message": "Offline"})
    app._on_health_event({"id": "gemini_key", "active": True, "level": "error", "title": "KEY", "message": "Missing"})
    snap = h.get_snapshot()
    assert [a["id"] for a in snap["health_alerts"]] == ["gemini_key", "tts_fallback"]
    h._handle_dismiss_health("gemini_key")
    assert [a["id"] for a in h.get_snapshot()["health_alerts"]] == ["tts_fallback"]

    # Macro 1: Gaming Mode ON then OFF
    orig_keep_awake = tools.control_keep_awake("off")
    try:
        res_on = h._handle_run_macro("gaming_mode")
        assert res_on["ok"] and res_on["gaming_mode"] is True
        assert app._mic_enabled is False and app._auto_show_on_wake is False
        assert tools.is_keep_awake_active() is True
        # Muted meter reflects 0.0 cleanly
        assert h._handle_get_mic_level()["muted"] is True

        res_off = h._handle_run_macro("gaming_mode")
        assert res_off["ok"] and res_off["gaming_mode"] is False
        assert app._mic_enabled is True and app._auto_show_on_wake is True
        assert tools.is_keep_awake_active() is False

        # Macro 2: Stay Awake 1h toggle
        res_awake = h._handle_run_macro("stay_awake_1h")
        assert res_awake["keep_awake"] is True
        res_awake2 = h._handle_run_macro("stay_awake_1h")
        assert res_awake2["keep_awake"] is False

        # Macro 3: Read Clipboard queues command cleanly
        res_clip = h._handle_run_macro("read_clipboard")
        assert res_clip["queued"] is True
        queued_item = app._command_queue.get_nowait()
        assert "clipboard" in queued_item[1].lower()
    finally:
        tools.control_keep_awake("off")

    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")
    for tok in (
        "health-banner",
        "btn-health-action",
        "btn-health-dismiss",
        "chip-gaming-mode",
        "chip-awake-1h",
        "chip-mute-mic",
        "chip-read-clipboard",
        "mic-meter-fill",
        "mic-meter-threshold",
        "mic-meter-label",
    ):
        assert tok in html and tok in js, f"Missing HUD token '{tok}'"
    for tok in (".health-banner", ".macro-chips-bar", ".macro-chip", ".mic-meter-track", ".mic-meter-fill"):
        assert tok in css, f"Missing CSS rule '{tok}'"
    print("PASS: test_hud_mic_meter_macro_chips_and_health_ui")


def test_requirements_readme_and_standalone_dist() -> None:
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    for dep in (
        "pythonnet",
        "websockets",
        "openwakeword",
        "onnxruntime",
        "webrtcvad-wheels",
        "cryptography",
        "qrcode",
        "pypdf",
        "audioop-lts",
    ):
        assert dep in reqs, f"Missing dependency '{dep}' in requirements.txt"

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "gemini-3.5-flash-lite" in readme
    assert "en-IN-NeerjaExpressiveNeural" in readme
    assert "gemini-3.8-flash**" not in readme
    assert "en-GB-RyanNeural" not in readme
    assert "Ctrl+Alt+J" in readme and "Ctrl+Alt+M" in readme
    assert "build_installer.ps1" in readme

    exe_path = ROOT / "dist" / "JARVIS" / "JARVIS.exe"
    zip_path = ROOT / "dist" / "JARVIS-Portable-Win64.zip"
    internal = ROOT / "dist" / "JARVIS" / "_internal"
    assert exe_path.is_file() and exe_path.stat().st_size > 1_000_000, f"Missing EXE: {exe_path}"
    assert zip_path.is_file() and zip_path.stat().st_size > 10_000_000, f"Missing ZIP: {zip_path}"
    assert (internal / "ui" / "index.html").is_file()
    assert (internal / "ui" / "app.js").is_file()
    assert (internal / "ui" / "style.css").is_file()
    assert (internal / "assets" / "jarvis.ico").is_file()

    for req_dir in ("google", "webview", "openwakeword", "onnxruntime", "clr_loader", "websockets", "pypdf", "qrcode", "cryptography"):
        assert (internal / req_dir).exists(), f"Missing bundled package in dist/_internal: {req_dir}"

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
        assert "JARVIS.exe" in names
    print(f"PASS: test_requirements_readme_and_standalone_dist (exe={exe_path.stat().st_size // 1024} KB, zip={zip_path.stat().st_size // (1024 * 1024)} MB)")


if __name__ == "__main__":
    test_offline_sapi_tts_fallback_and_health_banner()
    test_hud_mic_meter_macro_chips_and_health_ui()
    test_requirements_readme_and_standalone_dist()
    print("ALL SECTION-4 HUD POLISH, DOCS & STANDALONE DIST TESTS PASSED!")
