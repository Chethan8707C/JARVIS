import ctypes
import io
import os
import queue
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import speech_recognition as sr  # noqa: E402

import tools  # noqa: E402
import voice  # noqa: E402
import brain  # noqa: E402
from main import JarvisApplication  # noqa: E402


def _make_pcm(amplitude: int, n_samples: int = 1024) -> bytes:
    sample = int(amplitude).to_bytes(2, byteorder="little", signed=True)
    return sample * n_samples


class FakeMicStream:
    def __init__(self, chunks: list[bytes], chunk_sleep: float = 0.008) -> None:
        self.sample_rate = 16000
        self.chunk_size = 1024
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


def _synth_16k_pcm(phrase: str) -> bytes:
    import clr
    speech_dll = r"C:\Windows\Microsoft.NET\assembly\GAC_MSIL\System.Speech\v4.0_4.0.0.0__31bf3856ad364e35\System.Speech.dll"
    clr.AddReference(speech_dll if os.path.exists(speech_dll) else "System.Speech")
    from System.IO import MemoryStream
    from System.Speech.AudioFormat import (
        AudioBitsPerSample,
        AudioChannel,
        SpeechAudioFormatInfo,
    )
    from System.Speech.Synthesis import SpeechSynthesizer

    synth = SpeechSynthesizer()
    synth.Rate = 0
    ms = MemoryStream()
    fmt = SpeechAudioFormatInfo(16000, AudioBitsPerSample.Sixteen, AudioChannel.Mono)
    synth.SetOutputToAudioStream(ms, fmt)
    synth.Speak(phrase)
    synth.SetOutputToNull()
    synth.Dispose()
    return bytes(ms.ToArray())


def test_inproc_uia_and_com() -> None:
    ok_uia = tools._ensure_inproc_uia()
    assert ok_uia is True, "tools._ensure_inproc_uia() failed"

    activator = tools._ensure_inproc_activator()
    assert activator is not None, "tools._ensure_inproc_activator() returned None"

    # Use the active foreground window (or first visible titled window if headless)
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd or not user32.IsWindowVisible(hwnd):
        hwnd = 0
        enum_cb = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        found: list[int] = []

        def _cb(w_hwnd, _lparam):
            if user32.IsWindowVisible(w_hwnd) and user32.GetWindowTextLengthW(w_hwnd) > 0:
                found.append(int(w_hwnd))
                return False
            return True

        user32.EnumWindows(enum_cb(_cb), 0)
        if found:
            hwnd = found[0]
    assert hwnd, "No visible window found for UIA scan test"

    t0 = time.perf_counter()
    elems_cold = tools._uia_inspect_elements(hwnd)
    cold_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    elems_warm = tools._uia_inspect_elements(hwnd)
    warm_ms = (time.perf_counter() - t1) * 1000.0

    assert isinstance(elems_cold, list) and len(elems_cold) > 0, f"Empty cold UIA scan on hwnd={hwnd}"
    assert isinstance(elems_warm, list) and len(elems_warm) > 0, f"Empty warm UIA scan on hwnd={hwnd}"
    assert warm_ms < 250.0, f"Warm in-process UIA scan too slow: {warm_ms:.1f}ms"
    print(f"PASS: test_inproc_uia_and_com (cold={cold_ms:.1f}ms, warm={warm_ms:.1f}ms, count={len(elems_warm)})")


def test_offline_wake_and_barge_in() -> None:
    voice.set_wake_keywords(["jarvis", "rimaru"])
    ve = voice.VoiceEngine()
    try:
        # Clean up any open physical stream before offline tests
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None

        pcm_exact = _synth_16k_pcm("Jarvis")
        pcm_hey = _synth_16k_pcm("Hey Jarvis")
        pcm_cmd = _synth_16k_pcm("Jarvis open valorant")
        pcm_custom = _synth_16k_pcm("Rimaru, open youtube")
        pcm_non = _synth_16k_pcm("What is the battery percentage")
        pcm_chat = _synth_16k_pcm("Alright lets play one match")
        pcm_stop = _synth_16k_pcm("Stop")
        import random
        pcm_noise = b"".join(
            int(random.randint(-900, 900)).to_bytes(2, "little", signed=True)
            for _ in range(16000)
        )

        # Warm all offline engines cleanly once before timing subsequent warm lookups
        ve._oww_wake.warm_up()
        audio_exact = sr.AudioData(pcm_exact, 16000, 2)
        audio_hey = sr.AudioData(pcm_hey, 16000, 2)
        audio_cmd = sr.AudioData(pcm_cmd, 16000, 2)
        audio_custom = sr.AudioData(pcm_custom, 16000, 2)
        audio_non = sr.AudioData(pcm_non, 16000, 2)
        audio_chat = sr.AudioData(pcm_chat, 16000, 2)
        audio_noise = sr.AudioData(pcm_noise, 16000, 2)
        audio_stop = sr.AudioData(pcm_stop, 16000, 2)

        _ = ve.offline_detect_wake(audio_exact)

        t0 = time.perf_counter()
        res_exact = ve.offline_detect_wake(audio_exact)
        dt_exact = (time.perf_counter() - t0) * 1000.0

        res_hey = ve.offline_detect_wake(audio_hey)

        t1 = time.perf_counter()
        res_cmd = ve.offline_detect_wake(audio_cmd)
        dt_cmd = (time.perf_counter() - t1) * 1000.0

        res_custom = ve.offline_detect_wake(audio_custom)
        res_non = ve.offline_detect_wake(audio_non)
        res_chat = ve.offline_detect_wake(audio_chat)
        res_noise = ve.offline_detect_wake(audio_noise)
        res_stop = ve.offline_detect_barge_in(audio_stop)
        res_non_barge = ve.offline_detect_barge_in(audio_non)

        print(
            f"Offline wake results: exact={res_exact} ({dt_exact:.1f}ms), hey={res_hey}, "
            f"cmd={res_cmd} ({dt_cmd:.1f}ms), custom={res_custom}, non={res_non}, "
            f"chat={res_chat}, noise={res_noise}, stop={res_stop}, non_barge={res_non_barge}"
        )
        assert res_exact == "exact", f"Expected 'exact' for 'Jarvis', got {res_exact!r}"
        assert res_hey == "exact", f"Expected 'exact' for 'Hey Jarvis', got {res_hey!r}"
        assert res_cmd == "with_command", f"Expected 'with_command' for 'Jarvis open valorant', got {res_cmd!r}"
        assert res_non is None, f"False wake positive on non-wake speech: {res_non!r}"
        assert res_chat is None, f"False wake positive on casual speech: {res_chat!r}"
        assert res_noise is None, f"False wake positive on room noise: {res_noise!r}"
        assert res_stop in ("stop", "exact", "with_command"), f"Expected barge-in stop hit, got {res_stop!r}"
        assert res_non_barge is None, f"False barge-in positive on non-stop speech: {res_non_barge!r}"
        assert dt_cmd < 450.0, f"Warm offline wake detection slower than expected: {dt_cmd:.1f}ms"
        # Also verify stray [c caring] tag stripping in voice sanitizer
        em_typo, clean_typo = voice.extract_emotion_and_sanitize("[c caring] Done, reminder set!")
        assert em_typo == "caring" and clean_typo == "Done, reminder set!", f"Bad tag parse: {(em_typo, clean_typo)}"

        # Also verify transient single-frame click is ignored cleanly by capture_utterance
        ve._baseline_rms = 15.0
        ve._threshold = 90.0
        ve._calibrated = True
        stop_click = threading.Event()
        ve._stream = FakeMicStream([_make_pcm(2500)] + [_make_pcm(0)] * 25, chunk_sleep=0.005)
        threading.Timer(0.18, stop_click.set).start()
        click_audio, _ = ve.capture_utterance(
            mode="passive", stop_event=stop_click, interrupt_event=threading.Event()
        )
        assert click_audio is None, f"Single-frame click should be discarded cleanly, got {click_audio}"
        print("PASS: test_offline_wake_and_barge_in")
    finally:
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None


def test_capture_barge_in_burst() -> None:
    ve = voice.VoiceEngine()
    try:
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None

        ve._baseline_rms = 15.0
        ve._threshold = 120.0
        ve._calibrated = True
        ve._stop_speaking_event.clear()

        # Case A: soft speaker bleed (~60 amplitude, below echo floor) should return None quickly when speaking ends
        soft_chunks = [_make_pcm(60) for _ in range(8)]
        ve._stream = FakeMicStream(soft_chunks, chunk_sleep=0.005)
        t0 = time.monotonic()
        soft_res = ve.capture_barge_in_burst(
            stop_event=threading.Event(),
            is_speaking_fn=lambda: (time.monotonic() - t0) < 0.08,
        )
        assert soft_res is None, f"Expected None on quiet bleed, got {soft_res}"

        # Case B: loud intentional speech (~3000 amplitude across sustained chunks) must capture burst AudioData
        loud_chunks = [_make_pcm(3000) for _ in range(12)] + [_make_pcm(0) for _ in range(10)]
        ve._stream = FakeMicStream(loud_chunks, chunk_sleep=0.005)
        loud_res = ve.capture_barge_in_burst(
            stop_event=threading.Event(),
            is_speaking_fn=lambda: True,
        )
        assert isinstance(loud_res, sr.AudioData), f"Expected AudioData on loud barge-in, got {loud_res!r}"
        assert len(loud_res.frame_data) >= 3 * 1024 * 2
        print("PASS: test_capture_barge_in_burst")
    finally:
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None


def test_streaming_tts_pipeline() -> None:
    import tempfile
    ve = voice.VoiceEngine()
    orig_synth = ve._synthesize_chunk_to_temp
    orig_play = ve._play_mp3_file
    created_paths: list[str] = []
    try:
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None
        ve._audio_output_ready = True

        events: list[tuple[str, float, str]] = []
        t0 = time.perf_counter()

        def fake_synth(text: str, *args, **kwargs) -> str:
            events.append(("synth", time.perf_counter() - t0, text))
            fd, p = tempfile.mkstemp(suffix=".mp3", prefix="jarvis_test_")
            os.close(fd)
            created_paths.append(p)
            return p

        def fake_play(path: str, *args, **kwargs) -> bool:
            events.append(("play", time.perf_counter() - t0, path))
            time.sleep(0.03)
            try:
                os.remove(path)
            except OSError:
                pass
            return not ve._stop_speaking_event.is_set()

        ve._synthesize_chunk_to_temp = fake_synth
        ve._play_mp3_file = fake_play

        def token_gen():
            yield "[happy] First "
            yield "sentence here. "
            events.append(("yield_s1_done", time.perf_counter() - t0, ""))
            time.sleep(0.35)
            events.append(("yield_s2_start", time.perf_counter() - t0, ""))
            yield "Second sentence "
            yield "follows! 😊🚀"

        emotions: list[str] = []
        text_updates: list[tuple[str, str]] = []
        speaking_started: list[float] = []

        emotion_out, full_clean = ve.speak_stream(
            token_gen(),
            on_emotion=emotions.append,
            on_text_update=lambda em, txt: text_updates.append((em, txt)),
            on_speaking_start=lambda: speaking_started.append(time.perf_counter() - t0),
        )

        synth_times = [(t, txt) for kind, t, txt in events if kind == "synth"]
        s2_start_t = [t for kind, t, _ in events if kind == "yield_s2_start"][0]

        assert emotion_out == "happy", f"Expected emotion_out='happy', got {emotion_out!r}"
        assert emotions == ["happy"], f"Expected ['happy'], got {emotions}"
        assert len(speaking_started) >= 1, "on_speaking_start was not invoked"
        assert len(synth_times) >= 2, f"Expected >=2 synthesized sentences, got {synth_times}"
        assert "First sentence here." in synth_times[0][1], f"First synth wrong: {synth_times[0]}"
        assert synth_times[0][0] < s2_start_t, (
            f"Sentence 1 did not synthesize before Sentence 2 arrived! s1={synth_times[0][0]:.3f}s, s2_start={s2_start_t:.3f}s"
        )
        assert "😊" not in full_clean and "🚀" not in full_clean, f"Emojis leaked: {full_clean!r}"
        assert "First sentence here." in full_clean and "Second sentence follows!" in full_clean
        assert len(text_updates) >= 2
        print(
            f"PASS: test_streaming_tts_pipeline (s1_synth={synth_times[0][0]*1000:.1f}ms < "
            f"s2_start={s2_start_t*1000:.1f}ms, clean={full_clean!r})"
        )
    finally:
        ve._synthesize_chunk_to_temp = orig_synth
        ve._play_mp3_file = orig_play
        for p in created_paths:
            try:
                os.remove(p)
            except OSError:
                pass
        if getattr(ve, "_stream", None) is not None:
            ve._stream.close()
            ve._stream = None


def test_app_offline_wake_and_streaming_coordinator() -> None:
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

    messages: dict[int, list[str]] = {}
    msg_seq = 0
    msg_lock = threading.Lock()
    states: list[str] = []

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
                messages[msg_seq] = [sender, text, emotion]
                return msg_seq

        def update_message(self, msg_id: int, text: str, emotion: str | None = None) -> None:
            with msg_lock:
                if msg_id in messages:
                    messages[msg_id][1] = text
                    if emotion is not None:
                        messages[msg_id][2] = emotion

    stt_calls: list[str] = []

    class MockVoice:
        voice_profile = "teen_girl"
        has_audio_output = True

        def offline_detect_wake(self, audio_obj):
            tag = getattr(audio_obj, "tag", "")
            if tag == "offline_exact":
                return "exact"
            if tag == "offline_cmd":
                return "with_command"
            return None

        def transcribe_candidates(self, audio_obj):
            tag = getattr(audio_obj, "tag", "")
            stt_calls.append(tag)
            if tag == "offline_cmd":
                return ["Jarvis open settings"], None
            if tag == "offline_noise":
                return [], "unintelligible"
            return [], "no match"

        def speak_stream(
            self,
            text_chunks,
            on_emotion=None,
            on_text_update=None,
            on_speaking_start=None,
            on_audio_level=None,
        ) -> tuple[str, str]:
            acc = []
            for ch in text_chunks:
                acc.append(ch)
            joined = "".join(acc)
            if on_emotion:
                on_emotion("happy")
            if on_speaking_start:
                on_speaking_start()
            clean = joined.replace("[happy] ", "")
            if on_text_update:
                on_text_update("happy", clean)
            return "happy", clean

        def speak(self, text: str, on_audio_level=None) -> None:
            pass

    class FakeAudio:
        def __init__(self, tag: str) -> None:
            self.tag = tag

        def get_wav_data(self, convert_rate: int = 16000, convert_width: int = 2) -> bytes:
            return b"RIFF" + b"\x00" * 64

    app.hud = MockHUD()
    app.tray = None
    app.voice = MockVoice()

    # 1) Offline exact wake transitions to LISTENING WITHOUT HTTP transcribe_candidates call
    ev1 = threading.Event()
    app._process_passive_utterance(FakeAudio("offline_exact"), seq=1, prev_done_event=None, own_done_event=ev1)
    assert app._get_state() == "LISTENING", f"Expected LISTENING, got {app._get_state()}"
    assert "offline_exact" not in stt_calls, "Offline exact wake unexpectedly called Google STT!"

    # 2) Offline with_command switches immediately to THINKING and verifies via STT -> 'open settings'
    app._set_state("STANDBY")
    ev2 = threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        app._process_passive_utterance(
            FakeAudio("offline_cmd"),
            seq=2,
            prev_done_event=ev1,
            own_done_event=ev2,
            stt_pool=pool,
        )
        assert app._get_state() == "THINKING", f"Expected THINKING after offline_cmd, got {app._get_state()}"
        item = app._command_queue.get(timeout=0.5)
        assert item[0] == "USER" and item[1] == "open settings", f"Expected verified 'open settings', got {item}"

        # Now feed into streaming coordinator
        class MockBrain:
            def think_stream(self, user_input, voice_alternatives=None, audio_wav=None):
                assert user_input == "open settings"
                yield "[happy] Hi buddy. "
                yield "All set!"

        app.brain = MockBrain()
        app._command_queue.put(item)
        coord = threading.Thread(target=app._coordinator_loop, daemon=True)
        coord.start()
        deadline = time.monotonic() + 1.0
        while "SPEAKING" not in states and time.monotonic() < deadline:
            time.sleep(0.02)
        app._stop_event.set()
        coord.join(timeout=1.0)
        assert "SPEAKING" in states, f"Coordinator never entered SPEAKING: {states}"
        jarvis_msgs = [v for v in messages.values() if v[0] == "JARVIS"]
        assert jarvis_msgs and "All set!" in jarvis_msgs[-1][1], f"Missing streamed HUD text: {messages}"
        assert jarvis_msgs[-1][2] == "happy", f"Missing emotion update on HUD: {jarvis_msgs[-1]}"

    # 3) Noise false-positive on offline_detect_wake aborts back to STANDBY cleanly when STT sees unintelligible
    app._stop_event.clear()
    app._set_state("STANDBY")
    app.voice.offline_detect_wake = lambda audio_obj: "with_command"
    app._process_passive_utterance(FakeAudio("offline_noise"), seq=3)
    assert app._get_state() == "STANDBY", f"Expected noise abort back to STANDBY, got {app._get_state()}"
    assert app._command_queue.empty(), "Noise false-positive should not queue Gemini command!"

    print("PASS: test_app_offline_wake_and_streaming_coordinator")


if __name__ == "__main__":
    test_inproc_uia_and_com()
    test_offline_wake_and_barge_in()
    test_capture_barge_in_burst()
    test_streaming_tts_pipeline()
    test_app_offline_wake_and_streaming_coordinator()
    print("ALL SECTION-1 SPEED & VOICE VERIFICATION TESTS PASSED!")
