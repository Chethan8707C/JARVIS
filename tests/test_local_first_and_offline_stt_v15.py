"""Tests for local_first routing/handoff, Qwen3 think:false, and strict faster-whisper local STT."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest.mock

import speech_recognition as sr

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import brain as brain_mod  # noqa: E402
from hud import HudBridgeApi, JarvisHUD  # noqa: E402
import memory_store  # noqa: E402
import ollama_bridge  # noqa: E402
import tools  # noqa: E402
import voice as voice_mod  # noqa: E402


class _MockLocalFirstState:
    def __init__(self) -> None:
        self.models = [{"name": "qwen3:4b"}]
        self.requests: list[dict] = []
        self.mode = "answer"  # "answer" | "handoff_tool" | "cutoff_refusal" | "fail"
        self.reject_think_400 = False


def _start_mock_server(state: _MockLocalFirstState):
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            if self.path == "/api/tags":
                body = json.dumps({"models": state.models}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
            state.requests.append(payload)

            if "think" in payload and state.reject_think_400:
                err = json.dumps({"error": "invalid field think"}).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return

            if state.mode == "fail":
                self.send_response(500)
                self.end_headers()
                return

            if payload.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                if state.mode == "handoff_tool":
                    lines = [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_ho",
                                        "function": {
                                            "name": "handoff_to_cloud",
                                            "arguments": {"reason": "Live internet info required"},
                                        },
                                    }
                                ],
                            },
                            "done": True,
                        }
                    ]
                elif state.mode == "cutoff_refusal":
                    lines = [
                        {"message": {"role": "assistant", "content": "[neutral] I don't have access "}, "done": False},
                        {"message": {"role": "assistant", "content": "to real-time internet updates right now."}, "done": True},
                    ]
                else:
                    lines = [
                        {"message": {"role": "assistant", "content": "[happy] Handled locally "}, "done": False},
                        {"message": {"role": "assistant", "content": "with fast Qwen3!"}, "done": True},
                    ]
                for item in lines:
                    self.wfile.write((json.dumps(item) + "\n").encode("utf-8"))
                return

            if state.mode == "handoff_tool":
                resp = {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_ho",
                                "function": {
                                    "name": "handoff_to_cloud",
                                    "arguments": {"reason": "Needs Gemini cloud research"},
                                },
                            }
                        ],
                    }
                }
            elif state.mode == "cutoff_refusal":
                resp = {
                    "message": {
                        "role": "assistant",
                        "content": "[neutral] I cannot browse the internet due to my knowledge cutoff.",
                    }
                }
            else:
                resp = {
                    "message": {
                        "role": "assistant",
                        "content": "[happy] Answered cleanly by local Qwen3!",
                    }
                }
            body = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class _FakeGeminiResp:
    def __init__(self, text: str) -> None:
        self.text = text
        self.usage_metadata = None


class _FakeGeminiChat:
    def __init__(self, reply_text: str) -> None:
        self._reply = reply_text

    def get_history(self):
        return []

    def send_message(self, _p):
        return _FakeGeminiResp(self._reply)

    def send_message_stream(self, _p):
        yield _FakeGeminiResp(self._reply)


def test_local_first_routing_qwen_think_false_and_gemini_handoff() -> None:
    assert ollama_bridge.normalize_offline_mode("local_first") == "local_first"
    assert ollama_bridge.normalize_offline_mode("local-first") == "local_first"

    state = _MockLocalFirstState()
    srv, base_url = _start_mock_server(state)
    orig_mem = memory_store.get_memory_path()
    orig_prefs = voice_mod.VOICE_PREFS_PATH
    orig_env_mode = os.environ.get("JARVIS_OLLAMA_MODE")
    orig_env_url = os.environ.get("JARVIS_OLLAMA_URL")
    orig_env_think = os.environ.get("JARVIS_OLLAMA_THINK")
    orig_env_key = os.environ.get("GEMINI_API_KEY")

    try:
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            memory_store.set_memory_path(tp / "mem.json")
            memory_store.set_auto_memory_enabled(False)
            voice_mod.VOICE_PREFS_PATH = tp / "prefs.json"
            os.environ["JARVIS_OLLAMA_MODE"] = "local_first"
            os.environ["JARVIS_OLLAMA_URL"] = base_url
            os.environ["JARVIS_OLLAMA_THINK"] = "0"
            os.environ["GEMINI_API_KEY"] = "AIzaSyFakeKeyForLocalFirstUnitTest12"

            events: list[str] = []
            jb = brain_mod.JarvisBrain(
                env_path=tp / "missing.env",
                persist_history=False,
                on_tool_event=events.append,
            )
            fake_chat = _FakeGeminiChat("[happy] Gemini cloud took over cleanly!")

            class _FakeChats:
                def create(self, **_kw):
                    return fake_chat

            class _FakeClient:
                chats = _FakeChats()

            jb._client = _FakeClient()  # type: ignore[assignment]
            jb._chat = fake_chat
            assert jb.prefers_ollama_first() is True

            # 1. Local model succeeds first AND passes think: False for qwen3:4b
            state.mode = "answer"
            local_res = jb.think("What is my system time?")
            assert "local Qwen3" in local_res, local_res
            assert state.requests[-1].get("think") is False, f"Expected think: False in {state.requests[-1]}"

            # 2. HTTP 400 rejecting 'think' retries cleanly without 'think'
            state.requests.clear()
            state.reject_think_400 = True
            local_retry = jb.think("Ping local retry")
            assert "local Qwen3" in local_retry
            assert state.requests[0].get("think") is False
            assert "think" not in state.requests[1]
            state.reject_think_400 = False

            # 3. Explicit handoff_to_cloud tool hands off cleanly to Gemini (think + think_stream)
            state.mode = "handoff_tool"
            ho_res = jb.think("Find latest Formula 1 standings right now")
            assert "Gemini cloud took over" in ho_res, ho_res
            assert any("handed off to Gemini" in e for e in events), events

            ho_stream = "".join(jb.think_stream("Stream live Formula 1 news"))
            assert ho_stream == "[happy] Gemini cloud took over cleanly!", repr(ho_stream)

            # 4. Knowledge-cutoff refusal in stream is buffered & suppressed before handing over to Gemini!
            state.mode = "cutoff_refusal"
            cut_stream = "".join(jb.think_stream("What is today's stock price?"))
            assert cut_stream == "[happy] Gemini cloud took over cleanly!", repr(cut_stream)
            assert "don't have access" not in cut_stream

            # 5. Confident local stream emits cleanly without touching Gemini
            state.mode = "answer"
            ok_stream = "".join(jb.think_stream("Say hello locally"))
            assert ok_stream == "[happy] Handled locally with fast Qwen3!", repr(ok_stream)

            # 6. Turning Qwen3 thinking ON stops sending think=False
            state.requests.clear()
            jb.configure_ollama(think=True)
            _ = jb.think("Test thinking on")
            assert "think" not in state.requests[-1]
    finally:
        memory_store.set_memory_path(orig_mem)
        voice_mod.VOICE_PREFS_PATH = orig_prefs
        for k, v in (
            ("JARVIS_OLLAMA_MODE", orig_env_mode),
            ("JARVIS_OLLAMA_URL", orig_env_url),
            ("JARVIS_OLLAMA_THINK", orig_env_think),
            ("GEMINI_API_KEY", orig_env_key),
        ):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        srv.shutdown()
        srv.server_close()
    print("[PASS] Local-first routing, Qwen3 think:false + downgrade, and seamless Gemini handoff verified.")


def test_strict_local_stt_and_faster_whisper_packaging() -> None:
    # 1. Confirm faster-whisper is in requirements.txt and imports cleanly in .venv
    req_txt = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "faster-whisper" in req_txt, "faster-whisper missing from requirements.txt"
    import faster_whisper  # noqa: F401

    spec_txt = (ROOT / "packaging" / "jarvis.spec").read_text(encoding="utf-8")
    assert '"faster_whisper"' in spec_txt and '"ctranslate2"' in spec_txt

    orig_prefs = voice_mod.VOICE_PREFS_PATH
    orig_env_stt = os.environ.get("JARVIS_STT_MODE")
    orig_fw_model = voice_mod.VoiceEngine._FASTER_WHISPER_MODEL
    orig_fw_err = voice_mod.VoiceEngine._FASTER_WHISPER_ERROR

    try:
        with tempfile.TemporaryDirectory() as td:
            voice_mod.VOICE_PREFS_PATH = Path(td) / "prefs.json"
            os.environ.pop("JARVIS_STT_MODE", None)

            ve = voice_mod.VoiceEngine()
            try:
                sample_pcm = b"\x00\x00" * 1600
                audio = sr.AudioData(sample_pcm, 16000, 2)

                google_calls = {"count": 0}

                def _spy_google(*_a, **_kw):
                    google_calls["count"] += 1
                    return {"alternative": [{"transcript": "leaked to google"}]}

                # Enable strict local mode -> empty faster-whisper output MUST NOT touch Google STT!
                stt_status, _msg = ve.set_stt_mode("local")
                assert stt_status["mode"] == "local"
                assert stt_status["faster_whisper_installed"] is True

                with (
                    unittest.mock.patch.object(ve._recognizer, "recognize_google", side_effect=_spy_google),
                    unittest.mock.patch.object(ve, "transcribe_offline_faster_whisper", return_value=""),
                ):
                    voice_mod.VoiceEngine._FASTER_WHISPER_MODEL = False
                    voice_mod.VoiceEngine._FASTER_WHISPER_ERROR = "simulated load error"
                    cands, err = ve.transcribe_candidates(audio)
                    assert google_calls["count"] == 0, "Strict local STT mode MUST NEVER call Google!"
                    assert cands == [] and err == "offline_stt_unavailable", (cands, err)

                    # Even when model loaded fine but utterance was silent -> still ZERO Google calls
                    voice_mod.VoiceEngine._FASTER_WHISPER_MODEL = object()
                    voice_mod.VoiceEngine._FASTER_WHISPER_ERROR = ""
                    cands2, err2 = ve.transcribe_candidates(audio)
                    assert google_calls["count"] == 0
                    assert cands2 == [] and err2 == "unintelligible"

                # Verify local success returns transcript without Google
                with (
                    unittest.mock.patch.object(ve._recognizer, "recognize_google", side_effect=_spy_google),
                    unittest.mock.patch.object(ve, "transcribe_offline_faster_whisper", return_value="open notepad"),
                ):
                    cands3, err3 = ve.transcribe_candidates(audio)
                    assert google_calls["count"] == 0
                    assert cands3 == ["open notepad"] and err3 is None

                # Verify 'auto' mode falls back to faster-whisper cleanly when Google raises RequestError
                ve.set_stt_mode("auto")
                with (
                    unittest.mock.patch.object(ve._recognizer, "recognize_google", side_effect=sr.RequestError("offline")),
                    unittest.mock.patch.object(ve, "transcribe_offline_faster_whisper", return_value="offline fallback ok"),
                ):
                    cands4, err4 = ve.transcribe_candidates(audio)
                    assert cands4 == ["offline fallback ok"] and err4 is None
            finally:
                ve.cleanup()
    finally:
        voice_mod.VoiceEngine._FASTER_WHISPER_MODEL = orig_fw_model
        voice_mod.VoiceEngine._FASTER_WHISPER_ERROR = orig_fw_err
        voice_mod.VOICE_PREFS_PATH = orig_prefs
        if orig_env_stt is None:
            os.environ.pop("JARVIS_STT_MODE", None)
        else:
            os.environ["JARVIS_STT_MODE"] = orig_env_stt

    # HUD UI & API checks
    hud = JarvisHUD(
        on_text_command=lambda t: None,
        on_trigger_listen=lambda: True,
        on_toggle_mic=lambda: (True, True),
        persist_history=False,
        on_configure_ollama=lambda m, u, mod, th=None: ({"mode": m, "think": bool(th)}, "ok"),
        on_set_stt_mode=lambda m: ({"mode": m, "faster_whisper_installed": True}, "ok"),
    )
    api = HudBridgeApi(hud)
    r1 = api.configure_ollama("local_first", "", "qwen3:4b", False)
    assert r1["ok"] and r1["ollama_status"]["mode"] == "local_first"
    r2 = api.set_stt_mode("local")
    assert r2["ok"] and r2["stt_status"]["mode"] == "local"

    html_txt = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    js_txt = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    assert 'value="local_first"' in html_txt
    assert 'id="stt-mode-select"' in html_txt
    assert 'id="btn-ollama-think"' in html_txt
    assert "setSttStatus" in js_txt
    print("[PASS] Strict local faster-whisper STT, requirements/spec packaging & HUD controls verified.")


def main() -> None:
    test_local_first_routing_qwen_think_false_and_gemini_handoff()
    test_strict_local_stt_and_faster_whisper_packaging()
    print("\nALL LOCAL-FIRST ROUTING & OFFLINE STT CHECKS PASSED!")


if __name__ == "__main__":
    main()
