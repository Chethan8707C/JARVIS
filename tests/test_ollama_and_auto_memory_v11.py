from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import brain  # noqa: E402
import history_store  # noqa: E402
import hud  # noqa: E402
import memory_store  # noqa: E402
import ollama_bridge  # noqa: E402
import secrets_vault  # noqa: E402
import tools  # noqa: E402
import voice  # noqa: E402


class _MockOllamaState:
    def __init__(self) -> None:
        self.models = [
            {"name": "nomic-embed-text:latest"},
            {"name": "llama3.2:latest"},
            {"name": "qwen2.5:3b"},
        ]
        self.chat_requests: list[dict] = []
        self.tool_call_mode = True
        self.reject_tools_400 = False
        self.json_extract_reply: list[dict] = [
            {"kind": "fact", "key": "User has a golden retriever named Bruno", "value": ""},
            {"kind": "fact", "key": "Secret AIzaSyFakeKey1234567890abcd", "value": ""},
        ]


def _start_mock_ollama(state: _MockOllamaState):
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
            raw = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(raw.decode("utf-8"))
            state.chat_requests.append(payload)

            if self.path != "/api/chat":
                self.send_response(404)
                self.end_headers()
                return

            if payload.get("tools") and state.reject_tools_400:
                err = json.dumps({"error": "model does not support tools"}).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return

            if payload.get("format") == "json":
                body = json.dumps(
                    {"message": {"role": "assistant", "content": json.dumps(state.json_extract_reply)}}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            msgs = payload.get("messages") or []
            has_tool_result = any(m.get("role") == "tool" for m in msgs)

            if payload.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                chunks = [
                    "<think>checking ",
                    "internal thought</think>[excited] Streamed ",
                    "offline reply!",
                ]
                for c in chunks:
                    line = json.dumps({"message": {"role": "assistant", "content": c}, "done": False}).encode("utf-8") + b"\n"
                    self.wfile.write(line)
                self.wfile.write(json.dumps({"message": {"role": "assistant", "content": ""}, "done": True}).encode("utf-8") + b"\n")
                return

            if state.tool_call_mode and payload.get("tools") and not has_tool_result:
                resp = {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_dt",
                                "function": {"name": "get_current_datetime", "arguments": {}},
                            }
                        ],
                    }
                }
            else:
                user_msg = next((m.get("content", "") for m in reversed(msgs) if m.get("role") == "user"), "")
                hist_count = sum(1 for m in msgs if m.get("role") == "user")
                resp = {
                    "message": {
                        "role": "assistant",
                        "content": f"<think>hidden chain</think>[happy] Offline handled (u={hist_count}): {user_msg[:40]}",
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


def test_ollama_probe_tool_calling_and_downgrade() -> None:
    state = _MockOllamaState()
    srv, base_url = _start_mock_ollama(state)
    try:
        probe = ollama_bridge.probe_ollama(base_url)
        assert probe["available"] is True
        assert "nomic-embed-text:latest" not in probe["models"]
        assert probe["selected_model"] == "qwen2.5:3b", probe

        tool_events: list[str] = []
        reply = ollama_bridge.ollama_chat(
            base_url=base_url,
            model=probe["selected_model"],
            system_instruction="Be concise.",
            history_turns=[],
            user_prompt="What time is it?",
            tools=[tools.get_current_datetime, tools.remember_contact_or_fact],
            on_tool_event=tool_events.append,
        )
        assert "<think>" not in reply and "Offline handled" in reply, reply
        assert len(state.chat_requests) == 2
        assert any(m.get("role") == "tool" for m in state.chat_requests[1]["messages"])
        assert any("get_current_datetime" in ev for ev in tool_events)

        # Verify HTTP 400 tool-unsupported automatic downgrade retries cleanly without tools
        state.chat_requests.clear()
        state.reject_tools_400 = True
        reply_plain = ollama_bridge.ollama_chat(
            base_url=base_url,
            model="llama3.2:latest",
            system_instruction="Be concise.",
            history_turns=[],
            user_prompt="Hello offline!",
            tools=[tools.get_current_datetime],
        )
        assert "Offline handled" in reply_plain
        assert "tools" in state.chat_requests[0]
        assert "tools" not in state.chat_requests[1]
        print("PASS: test_ollama_probe_tool_calling_and_downgrade")
    finally:
        srv.shutdown()
        srv.server_close()


def test_brain_ollama_fallback_streaming_and_history_continuity() -> None:
    state = _MockOllamaState()
    state.tool_call_mode = False
    srv, base_url = _start_mock_ollama(state)

    orig_mem = memory_store.get_memory_path()
    orig_hist = history_store.get_history_path()
    orig_vault = secrets_vault.get_vault_prefs_path()
    orig_prefs = voice.VOICE_PREFS_PATH
    orig_env_mode = os.environ.get("JARVIS_OLLAMA_MODE")
    orig_env_url = os.environ.get("JARVIS_OLLAMA_URL")
    orig_env_key = os.environ.get("GEMINI_API_KEY")

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            memory_store.set_memory_path(tmp / "mem.json")
            history_store.set_history_path(tmp / "hist.json")
            secrets_vault.set_vault_prefs_path(tmp / "vault.json")
            voice.VOICE_PREFS_PATH = tmp / "prefs.json"

            # Empty .env & no GEMINI_API_KEY -> auto mode falls back cleanly to local Ollama
            empty_env = tmp / ".env"
            empty_env.write_text("", encoding="utf-8")
            os.environ["GEMINI_API_KEY"] = ""
            os.environ["JARVIS_OLLAMA_MODE"] = "auto"
            os.environ["JARVIS_OLLAMA_URL"] = base_url

            alerts: list[dict] = []
            jb = brain.JarvisBrain(
                env_path=empty_env,
                persist_history=True,
                on_health_event=alerts.append,
            )
            streamed = "".join(jb.think_stream("Hi Jarvis offline check"))
            assert streamed.strip() == "[excited] Streamed offline reply!", repr(streamed)
            assert any(a["id"] == "ollama_fallback" and a["active"] is True for a in alerts), alerts

            # Verify continuity on second turn + encrypted persistence
            reply2 = jb.think("Remember what I just asked")
            assert "Offline handled (u=2)" in reply2, reply2
            loaded_turns = history_store.load_brain_turns(12)
            assert len(loaded_turns) == 4, loaded_turns

            # Verify 429 Gemini error falls back in auto mode, and 'off' does NOT fall back
            alerts.clear()
            state.chat_requests.clear()

            class _FailingChat:
                def get_history(self):
                    return []

                def send_message(self, _p):
                    raise RuntimeError("429 RESOURCE_EXHAUSTED quota")

                def send_message_stream(self, _p):
                    raise RuntimeError("429 RESOURCE_EXHAUSTED quota")

            class _FakeChats:
                def create(self, **_kw):
                    return _FailingChat()

            class _FakeClient:
                chats = _FakeChats()

            jb._client = _FakeClient()  # type: ignore[assignment]
            jb._chat = _FailingChat()
            fb = jb.think("Fallback after quota")
            assert "Offline handled" in fb, fb
            assert any(a["id"] == "ollama_fallback" and a["active"] is True for a in alerts)

            jb.configure_ollama(mode="off")
            alerts.clear()
            err_msg = jb.think("Should report quota error now")
            assert "quota" in err_msg.lower(), err_msg
            assert any(a["id"] == "gemini_quota" and a["active"] is True for a in alerts)

            print("PASS: test_brain_ollama_fallback_streaming_and_history_continuity")
    finally:
        memory_store.set_memory_path(orig_mem)
        history_store.set_history_path(orig_hist)
        secrets_vault.set_vault_prefs_path(orig_vault)
        voice.VOICE_PREFS_PATH = orig_prefs
        for k, v in (
            ("JARVIS_OLLAMA_MODE", orig_env_mode),
            ("JARVIS_OLLAMA_URL", orig_env_url),
            ("GEMINI_API_KEY", orig_env_key),
        ):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        srv.shutdown()
        srv.server_close()


def test_auto_extract_memory_deterministic_and_privacy_guards() -> None:
    orig_mem = memory_store.get_memory_path()
    notify_calls: list[int] = []
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            memory_store.set_memory_path(tmp / "mem.json")
            memory_store.set_memory_change_listener(lambda entries: notify_calls.append(len(entries)))

            # Contacts, shortcuts (paths + URLs with dots!), and personal facts
            cands = memory_store.extract_memories_from_text(
                "Mom's number is 8073380425. "
                "My project folder is C:\\VS_Code\\Demo. "
                "Bookmark https://github.com/chethan/repo as work github. "
                "My name is Chethan, I am allergic to peanuts and my favorite color is cyan."
            )
            saved = memory_store.merge_auto_extracted_memories(cands)
            assert len(saved) >= 5, saved

            entries = memory_store.list_memory_entries()
            assert any(e["kind"] == "contact" and e["value"] == "8073380425" and e["source"] == "auto" for e in entries)
            assert any(e["kind"] == "shortcut" and e["value"] == "C:\\VS_Code\\Demo" for e in entries)
            assert any(e["kind"] == "shortcut" and e["value"] == "https://github.com/chethan/repo" for e in entries)
            assert any(e["kind"] == "fact" and "peanuts" in e["label"].lower() for e in entries)

            # Re-extracting exact same text must produce 0 duplicates and 0 notifications
            before_notifs = len(notify_calls)
            dup = memory_store.merge_auto_extracted_memories(
                memory_store.extract_memories_from_text("Mom's number is 8073380425.")
            )
            assert dup == [], dup
            assert len(notify_calls) == before_notifs

            # Contact update works cleanly
            upd = memory_store.merge_auto_extracted_memories(
                memory_store.extract_memories_from_text("Mom's new phone is 9988776655")
            )
            assert len(upd) == 1 and upd[0]["action"] == "updated" and upd[0]["value"] == "9988776655"

            # Secrets, OTPs, questions, and ephemeral states must NEVER be auto-saved
            bad_texts = [
                "My Gemini API key is AIzaSyFakeKey1234567890abcdef",
                "My bank OTP is 482910 and pin is 9876",
                "My Wi-Fi password is SuperSecret99",
                "What is Mom's number?",
                "I am tired right now and going out",
            ]
            for bad in bad_texts:
                ex = memory_store.extract_memories_from_text(bad)
                assert ex == [], f"Unexpected extraction for {bad!r}: {ex}"

            # Respect toggle OFF
            memory_store.set_auto_memory_enabled(False)
            assert memory_store.is_auto_memory_enabled() is False
            blocked = memory_store.merge_auto_extracted_memories(
                [{"kind": "fact", "key": "User speaks Kannada", "value": ""}]
            )
            assert blocked == []

            print("PASS: test_auto_extract_memory_deterministic_and_privacy_guards")
    finally:
        memory_store.set_memory_change_listener(None)
        memory_store.set_memory_path(orig_mem)


def test_brain_end_to_end_auto_memory_and_ai_extractor() -> None:
    state = _MockOllamaState()
    state.tool_call_mode = False
    srv, base_url = _start_mock_ollama(state)

    orig_mem = memory_store.get_memory_path()
    orig_hist = history_store.get_history_path()
    orig_vault = secrets_vault.get_vault_prefs_path()
    orig_prefs = voice.VOICE_PREFS_PATH
    orig_env_mode = os.environ.get("JARVIS_OLLAMA_MODE")
    orig_env_url = os.environ.get("JARVIS_OLLAMA_URL")
    orig_env_key = os.environ.get("GEMINI_API_KEY")

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            memory_store.set_memory_path(tmp / "mem.json")
            history_store.set_history_path(tmp / "hist.json")
            secrets_vault.set_vault_prefs_path(tmp / "vault.json")
            voice.VOICE_PREFS_PATH = tmp / "prefs.json"
            empty_env = tmp / ".env"
            empty_env.write_text("", encoding="utf-8")

            os.environ["GEMINI_API_KEY"] = ""
            os.environ["JARVIS_OLLAMA_MODE"] = "always"
            os.environ["JARVIS_OLLAMA_URL"] = base_url

            state.json_extract_reply = []
            auto_events: list[list[dict[str, str]]] = []
            jb = brain.JarvisBrain(
                env_path=empty_env,
                persist_history=False,
                on_auto_memory=auto_events.append,
            )
            jb.think("Text Mom at 8073380425 please")
            bg = getattr(jb, "_last_extract_thread", None)
            if bg is not None:
                bg.join(timeout=2.0)
            assert any(
                item["kind"] == "contact" and item["label"] == "Mom" and item["value"] == "8073380425"
                for batch in auto_events
                for item in batch
            ), auto_events
            resolved = memory_store.resolve_contact_phone("Mom")
            assert resolved is not None and resolved[1] == "8073380425"

            # Direct test of AI JSON extractor using Ollama fallback (filters out secret item!)
            state.json_extract_reply = [
                {"kind": "fact", "key": "User has a golden retriever named Bruno", "value": ""},
                {"kind": "fact", "key": "Secret AIzaSyFakeKey1234567890abcd", "value": ""},
            ]
            extracted = jb.extract_memories_with_ai_from_turn(
                "Hey I adopted a cute puppy dog named Bruno yesterday",
                "[happy] Aw congrats!",
            )
            assert len(extracted) == 1 and "Bruno" in extracted[0]["label"], extracted
            assert not any("AIza" in e["label"] for e in memory_store.list_memory_entries())
            print("PASS: test_brain_end_to_end_auto_memory_and_ai_extractor")
    finally:
        memory_store.set_memory_path(orig_mem)
        history_store.set_history_path(orig_hist)
        secrets_vault.set_vault_prefs_path(orig_vault)
        voice.VOICE_PREFS_PATH = orig_prefs
        for k, v in (
            ("JARVIS_OLLAMA_MODE", orig_env_mode),
            ("JARVIS_OLLAMA_URL", orig_env_url),
            ("GEMINI_API_KEY", orig_env_key),
        ):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        srv.shutdown()
        srv.server_close()


def test_section3_hud_main_ui_and_spec_wiring() -> None:
    auto_state = {"enabled": True}
    cfg_calls: list[tuple] = []

    h = hud.JarvisHUD(
        on_text_command=lambda _t: None,
        on_trigger_listen=lambda: False,
        on_toggle_mic=lambda: (False, False),
        ollama_status={"available": True, "mode": "auto", "url": "http://127.0.0.1:11434", "models": ["llama3.2"], "selected_model": "llama3.2"},
        on_configure_ollama=lambda m, u, mod: (cfg_calls.append((m, u, mod)) or ({"available": True, "mode": m or "auto", "url": u or "http://127.0.0.1:11434", "models": ["llama3.2"], "selected_model": mod or "llama3.2"}, "Configured")),
        on_refresh_ollama=lambda: {"available": True, "mode": "auto", "url": "http://127.0.0.1:11434", "models": ["llama3.2", "qwen2.5:3b"], "selected_model": "qwen2.5:3b"},
        auto_memory=True,
        on_toggle_auto_memory=lambda: auto_state.__setitem__("enabled", not auto_state["enabled"]) or auto_state["enabled"],
        persist_history=False,
    )
    api = hud.HudBridgeApi(h)
    snap = api.get_initial_state()
    assert snap["auto_memory"] is True
    assert snap["ollama_status"]["selected_model"] == "llama3.2"

    res_cfg = api.configure_ollama("always", "http://127.0.0.1:11434", "qwen2.5:3b")
    assert res_cfg["ok"] is True and cfg_calls[-1] == ("always", "http://127.0.0.1:11434", "qwen2.5:3b")
    res_ref = api.refresh_ollama()
    assert "qwen2.5:3b" in res_ref["ollama_status"]["models"]
    res_tog = api.toggle_auto_memory()
    assert res_tog["auto_memory"] is False

    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    main_py = (ROOT / "main.py").read_text(encoding="utf-8")
    spec = (ROOT / "packaging" / "jarvis.spec").read_text(encoding="utf-8")

    for marker in ("ollama-mode-select", "ollama-model-select", "ollama-url-input", "btn-refresh-ollama", "btn-save-ollama", "btn-auto-memory"):
        assert marker in html and marker in js, f"Missing UI marker {marker}"
    assert "configure_ollama" in js and "toggle_auto_memory" in js and "setOllamaStatus" in js and "setAutoMemory" in js
    assert "prefers_ollama_first" in main_py and "_configure_ollama_from_hud" in main_py and "_on_auto_memories_saved" in main_py
    assert '"ollama_bridge"' in spec
    print("PASS: test_section3_hud_main_ui_and_spec_wiring")


if __name__ == "__main__":
    test_ollama_probe_tool_calling_and_downgrade()
    test_brain_ollama_fallback_streaming_and_history_continuity()
    test_auto_extract_memory_deterministic_and_privacy_guards()
    test_brain_end_to_end_auto_memory_and_ai_extractor()
    test_section3_hud_main_ui_and_spec_wiring()
    print("ALL SECTION-3 OLLAMA & AUTO-MEMORY TESTS PASSED!")
