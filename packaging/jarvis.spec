# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building standalone J.A.R.V.I.S. Windows desktop application."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all

ROOT_DIR = Path(SPECPATH).resolve().parent
ICON_FILE = ROOT_DIR / "assets" / "jarvis.ico"

datas = [
    (str(ROOT_DIR / "ui"), "ui"),
]
if ICON_FILE.is_file():
    datas.append((str(ICON_FILE), "assets"))

binaries = []
hiddenimports = [
    "app_paths",
    "browser_cdp",
    "history_store",
    "hotkeys",
    "lan_sync",
    "mcp_bridge",
    "memory_store",
    "ollama_bridge",
    "query_router",
    "routines_store",
    "secrets_vault",
    "security_guard",
    "tools",
    "tools.apps",
    "tools.media",
    "tools.productivity",
    "tools.research",
    "tools.safety_vision",
    "tools.system_power",
    "tools.ui_automation",
    "tools.win_input",
    "trace_store",
    "voice_neural",
    "clr",
    "clr_loader",
    "pythonnet",
    "edge_tts",
    "pystray",
    "webview",
    "websockets",
    "websockets.sync.client",
    "speech_recognition",
    "faster_whisper",
    "ctranslate2",
    "tokenizers",
    "huggingface_hub",
    "av",
    "pyaudio",
    "psutil",
    "pygame",
    "cryptography",
    "numpy",
    "webrtcvad",
    "onnxruntime",
    "openwakeword",
    "qrcode",
    "pypdf",
    "google.genai",
    "dotenv",
]

for pkg in (
    "webview",
    "edge_tts",
    "pystray",
    "speech_recognition",
    "faster_whisper",
    "ctranslate2",
    "google.genai",
    "pythonnet",
    "clr_loader",
    "openwakeword",
    "onnxruntime",
    "webrtcvad",
    "pypdf",
    "qrcode",
):
    try:
        pkg_datas, pkg_bins, pkg_hiddens = collect_all(pkg)
        datas.extend(pkg_datas)
        binaries.extend(pkg_bins)
        hiddenimports.extend(pkg_hiddens)
    except Exception:
        pass

block_cipher = None

a = Analysis(
    [str(ROOT_DIR / "main.py")],
    pathex=[str(ROOT_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter.test", "pytest"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="JARVIS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ICON_FILE) if ICON_FILE.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="JARVIS",
)
