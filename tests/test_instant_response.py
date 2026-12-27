import queue
import sys
import threading
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import speech_recognition as sr  # noqa: E402
from hud import JarvisHUD  # noqa: E402
from voice import VoiceEngine  # noqa: E402
from main import JarvisApplication  # noqa: E402


def _make_pcm(amplitude: int, n_samples: int = 1024) -> bytes:
    sample = int(amplitude).to_bytes(2, byteorder="little", signed=True)
    return sample * n_samples


class FakeMicStream:
    def __init__(self, chunks: list[bytes], chunk_sleep: float = 0.01) -> None:
        self.sample_rate = 16000
        self.chunk_size = 1024  # 0.064s per chunk
        self.device_name = "Mock Mic"
        self._chunks = list(chunks)
        self._sleep = chunk_sleep
        self.idx = 0

    def read_chunk(self) -> bytes:
        time.sleep(self._sleep)
        if self.idx < len(self._chunks):
            out = self._chunks[self.idx]
            self.idx += 1
            return out
        return _make_pcm(0, self.chunk_size)

    def close(self) -> None:
        pass


def test_ui_and_hud_update_message() -> None:
    app_js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    assert 'coreText: "COMPUTING"' in app_js
    assert 'subtext: "COMPUTING RESPONSE..."' in app_js
    assert "function updateMessage(" in app_js
    assert "updateMessage," in app_js

    hud = JarvisHUD(
        on_text_command=lambda _: None,
        on_trigger_listen=lambda: False,
        on_toggle_mic=lambda: (True, True),
    )
    msg_id = hud.add_message("USER", "(Voice command — transcribing...)")
    assert isinstance(msg_id, int)
    hud.update_message(msg_id, "open youtube")
    snap = hud.get_snapshot()
    matching = [m for m in snap["messages"] if m["id"] == msg_id]
    assert len(matching) == 1
    assert matching[0]["text"] == "open youtube"
    print("PASS: test_ui_and_hud_update_message")


def test_promoted_passive_capture_preserves_speech() -> None:
    ve = object.__new__(VoiceEngine)
    ve._status_callback = None
    ve._mic_lock = threading.Lock()
    ve._speak_lock = threading.Lock()
    ve._stop_speaking_event = threading.Event()
    ve._mic_backend = "pyaudio"
    ve._device_index = None
    ve._active_mic_name = "Mock Mic"
    ve._baseline_rms = 10.0
    ve._threshold = 100.0
    ve._calibrated = True
    ve._is_capturing_speech = False

    # 8 chunks speech (~0.51s) + 10 chunks silence (~0.64s)
    chunks = [_make_pcm(1200) for _ in range(8)] + [_make_pcm(0) for _ in range(12)]
    ve._stream = FakeMicStream(chunks, chunk_sleep=0.015)

    stop_ev = threading.Event()
    int_ev = threading.Event()
    promote_ev = threading.Event()

    def fire_promote() -> None:
        time.sleep(0.06)
        assert ve.is_capturing_speech is True
        promote_ev.set()

    promoter = threading.Thread(target=fire_promote, daemon=True)
    promoter.start()

    levels: list[float] = []
    audio, err = ve.capture_utterance(
        mode="passive",
        stop_event=stop_ev,
        interrupt_event=int_ev,
        on_audio_level=levels.append,
        wait_timeout=5.0,
        max_duration=10.0,
        promote_event=promote_ev,
    )
    promoter.join(timeout=1.0)
    assert ve.is_capturing_speech is False
    assert err == "promoted", f"expected 'promoted', got {err}"
    assert audio is not None
    # Total captured samples should cover all 8 speech chunks + 0.45s silence cutoff cleanly
    assert len(audio.frame_data) >= 8 * 1024 * 2
    assert len(levels) > 0
    print("PASS: test_promoted_passive_capture_preserves_speech")


def test_promoted_timeout_when_silent() -> None:
    ve = object.__new__(VoiceEngine)
    ve._status_callback = None
    ve._mic_lock = threading.Lock()
    ve._speak_lock = threading.Lock()
    ve._stop_speaking_event = threading.Event()
    ve._mic_backend = "pyaudio"
    ve._device_index = None
    ve._active_mic_name = "Mock Mic"
    ve._baseline_rms = 10.0
    ve._threshold = 100.0
    ve._calibrated = True
    ve._is_capturing_speech = False
    ve._stream = FakeMicStream([_make_pcm(0) for _ in range(25)], chunk_sleep=0.02)

    promote_ev = threading.Event()
    promote_ev.set()
    audio, err = ve.capture_utterance(
        mode="passive",
        stop_event=threading.Event(),
        interrupt_event=threading.Event(),
        wait_timeout=0.18,
        max_duration=5.0,
        promote_event=promote_ev,
    )
    assert audio is None
    assert err == "timeout_promoted", f"expected timeout_promoted, got {err}"
    assert ve.is_capturing_speech is False
    print("PASS: test_promoted_timeout_when_silent")


def test_followup_and_parallel_computing_flow() -> None:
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

    states: list[str] = []
    messages: dict[int, list[str]] = {}
    msg_seq = 0
    msg_lock = threading.Lock()

    class MockHUD:
        is_visible = True

        def show(self) -> None:
            pass

        def set_state(self, state: str) -> None:
            states.append(state)

        def set_audio_level(self, level: float) -> None:
            pass

        def add_message(self, sender: str, text: str, emotion: str = "") -> int:
            nonlocal msg_seq
            with msg_lock:
                msg_seq += 1
                messages[msg_seq] = [sender, text]
                return msg_seq

        def update_message(self, msg_id: int, text: str) -> None:
            with msg_lock:
                if msg_id in messages:
                    messages[msg_id][1] = text

    class MockVoice:
        voice_profile = "teen_girl"
        has_audio_output = False

        def transcribe_candidates(self, audio_obj):
            tag = getattr(audio_obj, "tag", "")
            if tag == "wake_only":
                return ["Jarvis"], None
            if tag == "cmd_only":
                return ["open chrome"], None
            time.sleep(0.6)
            return ["open valorant"], None

    class FakeAudio:
        def __init__(self, tag: str) -> None:
            self.tag = tag

        def get_wav_data(self, convert_rate: int = 16000, convert_width: int = 2) -> bytes:
            return b"RIFF" + b"\x00" * 64

    app.hud = MockHUD()
    app.tray = None
    app.voice = MockVoice()

    # 1) Standalone 'Jarvis' followed quickly by 'open chrome' without repeating 'Jarvis'
    ev1 = threading.Event()
    ev2 = threading.Event()
    app._process_passive_utterance(FakeAudio("wake_only"), seq=1, prev_done_event=None, own_done_event=ev1)
    assert app._get_state() == "LISTENING"
    assert app._promote_active_event.is_set()
    app._process_passive_utterance(FakeAudio("cmd_only"), seq=2, prev_done_event=ev1, own_done_event=ev2)
    assert app._get_state() == "THINKING", f"expected immediate THINKING/COMPUTING, got {app._get_state()}"
    queued = app._command_queue.get(timeout=0.5)
    assert queued[1] == "open chrome"

    # 2) Parallel active audio submission: immediate COMPUTING + background STT update
    app._set_state("LISTENING")
    with ThreadPoolExecutor(max_workers=2) as pool:
        t0 = time.monotonic()
        app._submit_active_audio(FakeAudio("slow_stt"), pool)
        elapsed_submit = time.monotonic() - t0
        assert elapsed_submit < 0.15, f"submit blocked on STT ({elapsed_submit:.2f}s)!"
        assert app._get_state() == "THINKING"
        q_item = app._command_queue.get(timeout=0.5)
        assert q_item[0] == "USER_ASYNC"
        mid = q_item[1]
        fut = q_item[2]
        # Before slow STT completes, card already exists
        assert messages[mid][0] == "USER"
        # Wait for background STT callback to update the HUD card
        fut.result(timeout=2.0)
        time.sleep(0.05)
        assert messages[mid][1] == "open valorant", f"HUD update failed: {messages[mid]}"

    # 3) Verify _coordinator_loop finishes brain.think BEFORE slow STT returns!
    class MockBrain:
        def think(self, user_input, voice_alternatives=None, audio_wav=None):
            assert audio_wav is not None
            return "[happy] Opening it right now."

    app.brain = MockBrain()
    app._set_state("LISTENING")
    app.voice.has_audio_output = True
    spoken_lines: list[str] = []
    app.voice.speak = lambda text, on_audio_level=None: spoken_lines.append(text)
    with ThreadPoolExecutor(max_workers=2) as pool:
        coord = threading.Thread(target=app._coordinator_loop, daemon=True)
        coord.start()
        t0 = time.monotonic()
        app._submit_active_audio(FakeAudio("slow_stt"), pool)
        deadline = time.monotonic() + 0.40
        while not spoken_lines and time.monotonic() < deadline:
            time.sleep(0.02)
        coord_elapsed = time.monotonic() - t0
        app._stop_event.set()
        coord.join(timeout=1.0)
        assert spoken_lines == ["[happy] Opening it right now."], f"got {spoken_lines}"
        assert coord_elapsed < 0.40, f"coordinator waited on slow STT ({coord_elapsed:.2f}s)!"

    print("PASS: test_followup_and_parallel_computing_flow")


if __name__ == "__main__":
    test_ui_and_hud_update_message()
    test_promoted_passive_capture_preserves_speech()
    test_promoted_timeout_when_silent()
    test_followup_and_parallel_computing_flow()
    print("ALL INSTANT RESPONSE TESTS PASSED!")
