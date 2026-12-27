import math
import os
import queue
import struct
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import clr  # noqa: E402
import speech_recognition as sr  # noqa: E402

clr.AddReference(
    r"C:\Windows\Microsoft.NET\assembly\GAC_MSIL\System.Speech\v4.0_4.0.0.0__31bf3856ad364e35\System.Speech.dll"
)
from System.Speech.Synthesis import SpeechSynthesizer  # noqa: E402

import voice  # noqa: E402
from hud import JarvisHUD  # noqa: E402
from main import JarvisApplication  # noqa: E402
from voice_neural import CustomAcousticWakeStore, NeuralSpeechVadGate  # noqa: E402

_SYNTH = SpeechSynthesizer()


def _tts_audio(text: str, rate: int = 0) -> sr.AudioData:
    fd, wav_path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    _SYNTH.Rate = rate
    _SYNTH.SetOutputToWaveFile(wav_path)
    _SYNTH.Speak(text)
    _SYNTH.SetOutputToNull()
    with wave.open(wav_path, "rb") as w:
        hz = w.getframerate()
        raw = w.readframes(w.getnframes())
    os.remove(wav_path)
    pcm16k = sr.AudioData(raw, hz, 2).get_raw_data(convert_rate=16000, convert_width=2)
    return sr.AudioData(pcm16k, 16000, 2)


def _tone_pcm(freq: float, amp: int, dur_sec: float = 1.0) -> bytes:
    n = int(16000 * dur_sec)
    samples = [int(amp * math.sin(2.0 * math.pi * freq * i / 16000.0)) for i in range(n)]
    return struct.pack("<" + "h" * n, *samples)


class _OscFakeStream:
    def __init__(self, chunks: list[bytes], sleep_s: float = 0.005) -> None:
        self.sample_rate = 16000
        self.chunk_size = 1024
        self.device_name = "Mock Osc Mic"
        self._chunks = list(chunks)
        self._sleep = sleep_s
        self._idx = 0

    def read_chunk(self) -> bytes:
        time.sleep(self._sleep)
        if self._idx < len(self._chunks):
            out = self._chunks[self._idx]
            self._idx += 1
            return out
        return b"\x00\x00" * self.chunk_size

    def close(self) -> None:
        pass


def test_neural_vad_rejects_noise_and_accepts_speech() -> None:
    vad = NeuralSpeechVadGate(aggressiveness=3)
    click_pcm = (b"\x00\x35" * 120) + (b"\x00\x00" * 12000)
    ok_click, _, reason_click = vad.verify_utterance_speech(click_pcm)
    assert not ok_click, f"Click burst must fail VAD ({reason_click})"

    hum_pcm = _tone_pcm(120.0, 420, 1.0)
    ok_hum, _, reason_hum = vad.verify_utterance_speech(hum_pcm)
    assert not ok_hum, f"120Hz AC hum must fail VAD ({reason_hum})"

    speech_pcm = _tts_audio("Hey Jarvis check battery").get_raw_data(convert_rate=16000, convert_width=2)
    ok_sp, prob_sp, reason_sp = vad.verify_utterance_speech(speech_pcm)
    assert ok_sp and prob_sp > 0.65, f"Real speech failed VAD: {(ok_sp, prob_sp, reason_sp)}"
    print(f"PASS: test_neural_vad_rejects_noise_and_accepts_speech (speech_prob={prob_sp:.3f})")


def test_openwakeword_and_custom_3sample_trainer() -> None:
    ve = voice.VoiceEngine()
    orig_store = ve._acoustic_wake
    orig_words = voice.get_wake_keywords()
    try:
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None
        with tempfile.TemporaryDirectory() as tmpdir:
            store = CustomAcousticWakeStore(Path(tmpdir) / "wake_templates.json")
            ve._acoustic_wake = store
            voice._apply_wake_keywords(["jarvis", "rimaru"])

            # Training with non-speech noise must fail cleanly
            ok_bad, _, msg_bad = ve.train_wake_sample_from_pcm("rimaru", _tone_pcm(120.0, 500, 0.8))
            assert not ok_bad, f"Noise training sample must be rejected: {msg_bad}"

            # Record 3 valid spoken samples for custom word 'rimaru'
            for rate in (-1, 0, 1):
                pcm = _tts_audio("Rimaru", rate=rate).get_raw_data(convert_rate=16000, convert_width=2)
                ok_t, cnt_t, msg_t = ve.train_wake_sample_from_pcm("rimaru", pcm)
                assert ok_t, f"Sample {rate} failed: {msg_t}"
            assert ve.get_trained_wake_words().get("rimaru") == 3

            # Verify detection offline:
            hit_hey = ve.offline_detect_wake(_tts_audio("Hey Jarvis"))
            assert hit_hey in ("exact", "with_command"), f"OpenWakeWord missed Hey Jarvis: {hit_hey}"

            hit_rimaru = ve.offline_detect_wake(_tts_audio("Rimaru", rate=2))
            assert hit_rimaru == "exact", f"Custom DTW missed fast 'Rimaru': {hit_rimaru}"

            hit_rimaru_cmd = ve.offline_detect_wake(_tts_audio("Rimaru open YouTube"))
            assert hit_rimaru_cmd == "with_command", f"Custom DTW missed 'Rimaru open YouTube': {hit_rimaru_cmd}"

            hit_chat = ve.offline_detect_wake(_tts_audio("Alright lets play one match"))
            assert hit_chat is None, f"False wake on casual chatter: {hit_chat}"

            hit_noise = ve.offline_detect_wake(sr.AudioData(_tone_pcm(120.0, 500, 1.0), 16000, 2))
            assert hit_noise is None, f"False wake on hum: {hit_noise}"

            summary = ve.clear_trained_wake_word("rimaru")
            assert "rimaru" not in summary
            print("PASS: test_openwakeword_and_custom_3sample_trainer")
    finally:
        ve._acoustic_wake = orig_store
        voice._apply_wake_keywords(orig_words)
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None


def test_speaker_echo_suppression_windows() -> None:
    ve = voice.VoiceEngine()
    orig_echo = ve.echo_guard_enabled
    try:
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None
        ve.set_echo_guard(True)
        assert ve.echo_guard_enabled is True

        # During TTS playback + tail, is_in_echo_window() must drain passive speech without triggering
        ve._baseline_rms = 15.0
        ve._threshold = 80.0
        ve._calibrated = True
        ve._is_tts_playing = True
        speech_wav = _tts_audio("Hey call me Jarvis anytime").get_raw_data(convert_rate=16000, convert_width=2)
        chunks = [speech_wav[i : i + 2048] for i in range(0, len(speech_wav) - 2048, 2048)]
        ve._stream = _OscFakeStream(chunks + [b"\x00\x00" * 1024] * 6, sleep_s=0.005)
        stop_ev = threading.Event()
        threading.Timer(0.18, stop_ev.set).start()
        captured, _ = ve.capture_utterance(
            mode="passive", stop_event=stop_ev, interrupt_event=threading.Event()
        )
        assert captured is None, "Echo Guard should suppress passive capture while TTS playback active"

        # Test self-echo transcript similarity filter
        ve._is_tts_playing = False
        ve.record_spoken_text("Hey! All set and ready here, just call me Jarvis or type whenever you need me!")
        assert ve.is_tts_self_echo("just call me Jarvis or type") is True
        assert ve.is_tts_self_echo("Jarvis stop") is False
        assert ve.is_tts_self_echo("open Valorant") is False

        # Test JarvisApplication drops echoed passive utterance automatically
        app = object.__new__(JarvisApplication)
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
        app._mic_enabled = True
        app._auto_show_on_wake = False
        app.hud = None
        app.tray = None

        class _EchoVoice:
            def verify_speech(self, a):
                return True, 0.99, "ok"

            def offline_detect_wake(self, a):
                return "with_command"

            def transcribe_candidates(self, a):
                return ["Jarvis or type whenever you need me"], None

            def is_tts_self_echo(self, txt):
                return ve.is_tts_self_echo(txt)

        app.voice = _EchoVoice()
        app._process_passive_utterance(_tts_audio("call me jarvis"))
        assert app._command_queue.empty(), "Self-echo must be dropped before entering command queue"
        assert app._get_state() == "STANDBY"
        print("PASS: test_speaker_echo_suppression_windows")
    finally:
        ve._is_tts_playing = False
        ve._echo_guard_enabled = orig_echo
        voice.save_jarvis_pref("echo_guard_enabled", "1" if orig_echo else "0")
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None


def test_hud_and_android_wiring() -> None:
    echo_state = {"val": True}
    trained_state = {"rimaru": 3}

    hud = JarvisHUD(
        on_text_command=lambda _: None,
        on_trigger_listen=lambda: False,
        on_toggle_mic=lambda: (True, True),
        echo_guard=True,
        on_toggle_echo_guard=lambda: echo_state.update(val=not echo_state["val"]) or echo_state["val"],
        trained_wake_words=trained_state,
        on_train_wake_word=lambda kw: (True, f"Started training {kw}"),
        on_clear_wake_training=lambda kw: trained_state.clear() or dict(trained_state),
    )
    snap = hud.get_snapshot()
    assert snap["echo_guard"] is True
    assert snap["trained_wake_words"] == {"rimaru": 3}
    toggled = hud._handle_toggle_echo_guard()
    assert toggled["echo_guard"] is False
    tr = hud._handle_train_wake_word("rimaru")
    assert tr["ok"] is True
    cl = hud._handle_clear_wake_training("all")
    assert cl["trained_wake_words"] == {}

    index_html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    for token in ("btn-train-wake", "btn-clear-wake-train", "wake-train-status", "btn-echo-guard"):
        assert token in index_html, f"Missing UI element {token}"
    for fn in ("train_wake_word", "clear_wake_training", "toggle_echo_guard", "setTrainedWakeWords", "setEchoGuard"):
        assert fn in app_js, f"Missing JS bridge hook {fn}"

    android_src = ROOT / "JarvisAndroid" / "app" / "src" / "main"
    wake_java = (android_src / "java" / "com" / "jarvis" / "mobile" / "JarvisWakeEngine.java").read_text(encoding="utf-8")
    speech_java = (android_src / "java" / "com" / "jarvis" / "mobile" / "JarvisSpeechSupport.java").read_text(encoding="utf-8")
    svc_java = (android_src / "java" / "com" / "jarvis" / "mobile" / "JarvisBackgroundService.java").read_text(encoding="utf-8")
    brain_java = (android_src / "java" / "com" / "jarvis" / "mobile" / "JarvisBrain.java").read_text(encoding="utf-8")
    main_java = (android_src / "java" / "com" / "jarvis" / "mobile" / "MainActivity.java").read_text(encoding="utf-8")
    layout_xml = (android_src / "res" / "layout" / "activity_main.xml").read_text(encoding="utf-8")

    assert "AcousticEchoCanceler" in wake_java and "goertzelPower" in wake_java and "dtwWindow" in wake_java
    assert "boolean isSelfEcho(" in speech_java
    assert "wakeEngine.startMonitor(" in svc_java and "handleAudioDirective(" in svc_java
    assert "thinkStreamAudio(" in brain_java and "stripInlineAudioFromHistory(" in brain_java
    assert "startAndroidWakeTraining(" in main_java and "btn_drawer_echo_guard" in layout_xml and "btn_drawer_train_wake" in layout_xml
    print("PASS: test_hud_and_android_wiring")


if __name__ == "__main__":
    test_neural_vad_rejects_noise_and_accepts_speech()
    test_openwakeword_and_custom_3sample_trainer()
    test_speaker_echo_suppression_windows()
    test_hud_and_android_wiring()
    print("ALL SECTION-1 NEXT-GEN VOICE & WAKE TESTS PASSED!")
