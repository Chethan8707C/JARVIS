# J.A.R.V.I.S. — Windows Desktop AI Voice Assistant & Sci-Fi HUD

A local-first Windows desktop AI voice assistant powered by **Google Gemini (`gemini-3.5-flash-lite` primary with model fallback & offline local Ollama fallback)**, **Microsoft Edge Neural TTS (`en-IN-NeerjaExpressiveNeural` Desi default + Windows SAPI offline fallback)**, **Silero VAD + OpenWakeWord + System.Speech offline wake**, **PyWebView** tactical HUD with Mini Overlay & Rich Markdown/code cards, and an Android companion app.

---

## Project Structure

```text
Jarvis/
├── main.py             # Entry point, tray/HUD coordinator, fast routine trigger, lifecycle
├── brain.py            # Gemini + Ollama client, adaptive routing, loop guard, security scrubbing & trace telemetry
├── voice.py            # Persistent mic stream, echo guard, Google + faster-whisper STT, Edge-TTS & SAPI fallback
├── voice_neural.py     # Silero VAD, OpenWakeWord detector & 3-sample custom DTW wake trainer
├── ollama_bridge.py    # Offline local Ollama client, model discovery, streaming & guarded tool-calling adapter
├── query_router.py     # OpenJarvis-inspired query complexity analyzer, model router & cost-savings estimator
├── security_guard.py   # Credential redaction, prompt-injection scanner & anti-loop guard
├── trace_store.py      # SQLite + FTS5 local execution traces, latency/token telemetry & user feedback
├── mcp_bridge.py       # JSON-RPC 2.0 stdio MCP client/server manager (mcp_servers.json)
├── tools/              # Modular automation package (win_input, apps, media, ui_automation, safety_vision, system_power, productivity, research)
├── browser_cdp.py      # Non-focus-stealing Chrome/Edge DevTools Protocol web automation
├── hotkeys.py          # System-wide Win32 RegisterHotKey shortcuts (Ctrl+Alt+J / Ctrl+Alt+M / Ctrl+Alt+H)
├── history_store.py    # DPAPI-encrypted persistent HUD transcripts & multi-turn LLM context
├── memory_store.py     # Persistent contacts, folder/URL shortcuts, facts & auto-memory extraction
├── routines_store.py   # Wall-clock/daily recurring alarms & custom multi-step voice routines
├── lan_sync.py         # TLS + HMAC-SHA256 Phone <-> Laptop sync, UDP/mDNS discovery & QR pairing
├── secrets_vault.py    # Windows DPAPI secret storage + LAN TLS certificate/HMAC helpers
├── hud.py              # PyWebView desktop window, Compact Mini Overlay & Rich Markdown/Copy JS bridge
├── tray.py             # Taskbar tray icon, dynamic hotkey labels & Windows login auto-start
├── app_paths.py        # Portable user-data & frozen PyInstaller resource paths
├── ui/                 # Tactical HUD HTML/CSS/JS frontend (Settings, Mini mode, QR modal, VU meter)
├── JarvisAndroid/      # Native Android companion app (QR pairing, Alarms/Routines, Notifications, Edge-TTS)
├── tests/              # Promoted regression test suite & unified runner (`python tests/run_all.py`)
├── packaging/          # PyInstaller spec (jarvis.spec) & build script (build_installer.ps1)
└── requirements.txt    # Python dependencies (including pythonnet, websockets, audio/AI stack)
```

---

## Windows Setup Instructions

### 1. Create and Activate Virtual Environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install Dependencies

```powershell
pip install -r requirements.txt
```

> **Note:** On Windows, if `pyaudio` cannot compile because Visual C++ Build Tools are absent, `voice.py` also supports `sounddevice` (`pip install sounddevice`).

### 3. Configure Your Gemini API Key

- Either open **Settings (`⋮`)** in the HUD and save your `GEMINI_API_KEY` encrypted via **Windows DPAPI**, or copy `.env.example` to `.env`:

```powershell
Copy-Item .env.example .env
```

```env
GEMINI_API_KEY=your_actual_gemini_api_key
```

### 4. Run J.A.R.V.I.S.

```powershell
python main.py
```

Useful flags:
- `python main.py --tray` — Starts minimized in the Windows system tray.
- `python main.py --listen` — Activates listening immediately.
- `python main.py --install-shortcuts` — Re-creates Desktop and Start Menu shortcuts with the Arc Reactor icon.
- `python main.py --self-test` — Runs a fast non-destructive headless check (bundled assets, `tools/`, stores) and exits `0`.

### 5. Run the Regression Suite

```powershell
python tests\run_all.py
```

### 6. Build Standalone EXE / Portable Bundle (`dist\JARVIS\`)

```powershell
.\packaging\build_installer.ps1 -InstallPyInstaller
```

This compiles `dist\JARVIS\JARVIS.exe` via [jarvis.spec](packaging/jarvis.spec) and produces either `dist\JarvisSetup.exe` (when Inno Setup 6 is installed) or `dist\JARVIS-Portable-Win64.zip`.

---

## Everyday Features & Shortcuts

- **System-Wide Hotkeys (Work in Full-Screen Games):** `Ctrl+Alt+J` to show HUD & listen immediately, `Ctrl+Alt+M` for instant Panic Mute/Unmute, `Ctrl+Alt+H` to show/hide HUD (customizable in Settings).
- **Compact Mini Overlay & Rich HUD Cards:** Toggle between the full HUD and a compact floating Arc Reactor overlay (`Ctrl+Alt+H` / Mini toggle), with syntax-highlighted Markdown & code blocks and 1-click Copy buttons.
- **Offline Ollama Fallback & Auto-Memory:** Automatically switches to local Ollama (`auto` / `always` / `off`) if Gemini quota/internet drops, and extracts contacts, shortcuts & facts automatically into persistent memory (toggleable in Settings).
- **Safe Action Confirmation Gate & Vision:** Protects destructive OS/WhatsApp actions with a 1-click confirmation gate and supports Gemini Vision screen analysis (`analyze_screen` / `find_on_screen_with_vision`).
- **Smart Complexity Routing, Local-First Mode & AI Trace Telemetry:** Supports `Local First` (Ollama with `qwen3` `think: false` tries first and hands off cleanly to Gemini on live-info/capability needs), `Auto` (`speed` / `quality`), and `Always Local`, tracking TTFT, latency, local offload %, estimated USD savings, and `▲` / `▼` response feedback in SQLite + FTS5 (`trace_store.py`).
- **Strict Offline STT (`faster-whisper`):** Bundled `faster-whisper` in `requirements.txt` with selectable `Local Only` privacy mode (`JARVIS_STT_MODE=local` / Settings drawer) that never sends microphone audio to Google even if local transcription fails.
- **Prompt-Injection Defense, Credential Scrubbing & Tool Loop Guard:** Redacts leaked API keys/tokens, wraps flagged external web/doc/notification outputs safely, and halts repetitive/ping-pong tool-call loops (`security_guard.py`).
- **Daily Briefing, Live Weather, Deep Research & Stdio MCP Bridge:** Grounded `BRIEFING` quick macro + `get_weather`, cited local+web `deep_research`, RRF hybrid memory search, optional offline `faster-whisper` STT fallback, and extensible local MCP servers via `mcp_servers.json`.
- **1-Click HUD Quick Macros:** `GAMING MODE`, `STAY AWAKE 1H`, `MUTE MIC`, `CLIPBOARD`, and `BRIEFING` right under the Arc Reactor core.
- **Settings Mic Meter & Offline Wake Trainer:** Real-time microphone pickup VU meter, 3-sample acoustic wake trainer, Speaker Echo Guard toggle, and 16 personas / 8 expressive Desi/international voices.
- **Productivity Tools & Android Alarms/Routines:** Wall-clock/daily recurring alarms and multi-step routines on both Windows and Android (*"When I say 'coding mode', open VS Code, start lo-fi music, and enable Stay Awake"*), clipboard reader & clean paste, local file/PDF/DOCX search & summarizer, and DPAPI-encrypted searchable chat history.
- **Encrypted Bidirectional Phone Bridge & QR Pairing:** TLS + HMAC-SHA256 LAN sync with mDNS/UDP discovery, live QR pairing + Android CameraX scanner, synced memory/timers, clipboard/file sharing, and Android notification reader/replies.
