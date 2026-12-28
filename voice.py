"""Voice pipeline: Persistent-stream STT, wake-word detection, and Edge-TTS + Pygame."""

from __future__ import annotations

import array
import asyncio
import atexit
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Iterable

import edge_tts
import pygame
try:
    import pygame._sdl2.audio as sdl_audio
except ImportError:
    sdl_audio = None  # type: ignore[assignment]
import speech_recognition as sr

from app_paths import data_path
from voice_neural import (
    CustomAcousticWakeStore,
    NeuralOpenWakeWordDetector,
    NeuralSpeechVadGate,
)

try:
    import audioop  # Provided by stdlib (<3.13) or audioop-lts (>=3.13)
except ImportError:
    audioop = None  # type: ignore[assignment]

try:
    import pyaudio
except ImportError:
    pyaudio = None  # type: ignore[assignment]

try:
    import sounddevice as sd
except ImportError:
    sd = None  # type: ignore[assignment]

DEFAULT_VOICE_PROFILE = "teen_girl"
DEFAULT_STT_MODE = "auto"  # "auto" | "local" | "cloud"
VALID_STT_MODES = ("auto", "local", "cloud")


def normalize_stt_mode(mode: str | None) -> str:
    """Normalize speech-to-text mode to 'auto', 'local', or 'cloud'."""
    norm = (mode or DEFAULT_STT_MODE).strip().lower()
    if norm in ("local", "offline", "whisper", "faster_whisper", "faster-whisper", "local_only"):
        return "local"
    if norm in ("cloud", "google", "online"):
        return "cloud"
    return "auto"


VOICE_PREFS_PATH = data_path("jarvis_prefs.json")
VOICE_PROFILES: dict[str, dict[str, str]] = {
    "teen_girl": {
        "id": "teen_girl",
        "label": "Teenage Girl (Desi)",
        "voice": "en-IN-NeerjaExpressiveNeural",
        "fallback_voice": "en-IN-NeerjaExpressiveNeural",
        "pitch": "+10Hz",
        "rate": "+12%",
    },
    "soft_girl": {
        "id": "soft_girl",
        "label": "Sweet Gentle Girl (Desi)",
        "voice": "en-IN-NeerjaExpressiveNeural",
        "fallback_voice": "en-IN-NeerjaExpressiveNeural",
        "pitch": "+2Hz",
        "rate": "+2%",
    },
    "boy": {
        "id": "boy",
        "label": "Desi Boy",
        "voice": "en-IN-PrabhatNeural",
        "fallback_voice": "en-IN-PrabhatNeural",
        "pitch": "+6Hz",
        "rate": "+10%",
    },
    "anime_girl": {
        "id": "anime_girl",
        "label": "Anime Girl (Cute)",
        "voice": "en-US-AnaNeural",
        "fallback_voice": "en-IN-NeerjaExpressiveNeural",
        "pitch": "+12Hz",
        "rate": "+12%",
    },
    "warm_lover": {
        "id": "warm_lover",
        "label": "Warm Partner (Female)",
        "voice": "en-US-AvaMultilingualNeural",
        "fallback_voice": "en-IN-NeerjaExpressiveNeural",
        "pitch": "+4Hz",
        "rate": "+8%",
    },
    "gentle_british": {
        "id": "gentle_british",
        "label": "Sweet British Girl",
        "voice": "en-GB-LibbyNeural",
        "fallback_voice": "en-GB-LibbyNeural",
        "pitch": "+6Hz",
        "rate": "+10%",
    },
    "cool_guy": {
        "id": "cool_guy",
        "label": "Warm Chill Guy",
        "voice": "en-US-AndrewMultilingualNeural",
        "fallback_voice": "en-IN-PrabhatNeural",
        "pitch": "+2Hz",
        "rate": "+8%",
    },
    "classic_jarvis": {
        "id": "classic_jarvis",
        "label": "Classic J.A.R.V.I.S.",
        "voice": "en-GB-RyanNeural",
        "fallback_voice": "en-GB-RyanNeural",
        "pitch": "+0Hz",
        "rate": "+8%",
    },
}
TTS_VOICE = VOICE_PROFILES[DEFAULT_VOICE_PROFILE]["voice"]
DEFAULT_WAKE_WORDS: tuple[str, ...] = ("jarvis",)
JARVIS_STT_ALIASES: tuple[str, ...] = (
    "jarvis",
    "jervis",
    "jarvish",
    "jarves",
    "javis",
    "jarwis",
    "jarviz",
    "jarvies",
    "charvis",
    "garvis",
    "jaavis",
    "jar was",
    "jar is",
)
_WAKE_LOCK = threading.RLock()
_ACTIVE_WAKE_WORDS: list[str] = list(DEFAULT_WAKE_WORDS)
WAKE_WORD_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(alias) for alias in JARVIS_STT_ALIASES) + r")\b",
    re.IGNORECASE,
)
EMOTION_TAG_PATTERN = re.compile(
    r"^\s*\[\s*(?:(?:mood|emotion|c)\s*[:\s]\s*)?(happy|sad|caring|excited|neutral)\s*\]\s*",
    re.IGNORECASE,
)
_STRAY_LEAD_BRACKET_RE = re.compile(r"^\s*\[([a-zA-Z\s:_-]{1,26})\]\s*")
EMOJI_AND_SYMBOL_PATTERN = re.compile(
    "["
    "\U00010000-\U0010FFFF"
    "\u2600-\u27BF"
    "\u2300-\u23FF"
    "\u2B00-\u2BFF"
    "\uFE00-\uFE0F"
    "\u200D\u20E3"
    "\u2190-\u21FF"
    "]+",
    flags=re.UNICODE,
)
TEXT_EMOTICON_PATTERN = re.compile(r"(?<!\w)(?:[:;=8][\-^]?[)D(\]pP/\\*]|<3)(?!\w)")
EMOTION_DELTAS: dict[str, tuple[int, int]] = {
    "happy": (3, 4),
    "excited": (5, 6),
    "sad": (-4, -6),
    "caring": (-2, -4),
    "neutral": (0, 0),
}


_TTS_CACHE_LOCK = threading.Lock()
_TTS_CACHE_DIR = Path(tempfile.gettempdir()) / "jarvis_tts_cache"
_TTS_CACHE_MAX_CHARS = 160
_TTS_CACHE_MAX_MEM_ITEMS = 96
_TTS_CACHE_MAX_DISK_FILES = 160
_TTS_MEM_CACHE: "OrderedDict[str, bytes]" = OrderedDict()
_DEFAULT_MIXER_IDLE_SEC = 30.0


def _tts_cache_key(text: str, voice: str, pitch: str, rate: str) -> str:
    raw = f"{voice}|{pitch}|{rate}|{text.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _is_tts_cache_path(path: str) -> bool:
    if not path:
        return False
    try:
        return Path(path).resolve().parent == _TTS_CACHE_DIR.resolve()
    except OSError:
        return False


def _get_cached_tts_path(key: str) -> str | None:
    if not key:
        return None
    cache_file = _TTS_CACHE_DIR / f"{key}.mp3"
    with _TTS_CACHE_LOCK:
        if key in _TTS_MEM_CACHE:
            _TTS_MEM_CACHE.move_to_end(key)
            if cache_file.is_file():
                return str(cache_file)
            try:
                _TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                cache_file.write_bytes(_TTS_MEM_CACHE[key])
                return str(cache_file)
            except OSError:
                return None
    if cache_file.is_file():
        try:
            data = cache_file.read_bytes()
            if len(data) > 128:
                with _TTS_CACHE_LOCK:
                    _TTS_MEM_CACHE[key] = data
                    _TTS_MEM_CACHE.move_to_end(key)
                    while len(_TTS_MEM_CACHE) > _TTS_CACHE_MAX_MEM_ITEMS:
                        _TTS_MEM_CACHE.popitem(last=False)
                return str(cache_file)
        except OSError:
            return None
    return None


def _store_cached_tts_bytes(key: str, data: bytes) -> str | None:
    if not key or len(data) <= 128:
        return None
    try:
        _TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_file = _TTS_CACHE_DIR / f"{key}.mp3"
        tmp_file = _TTS_CACHE_DIR / f"{key}.{os.getpid()}.{threading.get_ident()}.tmp"
        tmp_file.write_bytes(data)
        os.replace(tmp_file, cache_file)
        with _TTS_CACHE_LOCK:
            _TTS_MEM_CACHE[key] = data
            _TTS_MEM_CACHE.move_to_end(key)
            while len(_TTS_MEM_CACHE) > _TTS_CACHE_MAX_MEM_ITEMS:
                _TTS_MEM_CACHE.popitem(last=False)
        try:
            files = sorted(_TTS_CACHE_DIR.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
            if len(files) > _TTS_CACHE_MAX_DISK_FILES:
                for old in files[: len(files) - _TTS_CACHE_MAX_DISK_FILES]:
                    try:
                        old.unlink()
                    except OSError:
                        pass
        except OSError:
            pass
        return str(cache_file)
    except OSError:
        return None


def _shift_signed_value(base: str, delta: int, unit: str) -> str:
    try:
        val = int(base.replace(unit, "").strip())
    except ValueError:
        val = 0
    total = val + delta
    return f"{total:+d}{unit}"


def extract_emotion_and_sanitize(text: str) -> tuple[str, str]:
    """Extract optional leading mood tag and strip all emojis, emoticons, and markdown."""
    raw = (text or "").strip()
    emotion = ""
    match = EMOTION_TAG_PATTERN.match(raw)
    if match:
        emotion = match.group(1).lower()
        raw = raw[match.end() :].strip()
    else:
        stray = _STRAY_LEAD_BRACKET_RE.match(raw)
        if stray:
            inside = stray.group(1).lower()
            for known in ("happy", "sad", "caring", "excited", "neutral"):
                if known in inside:
                    emotion = known
                    break
            raw = raw[stray.end() :].strip()

    cleaned = EMOJI_AND_SYMBOL_PATTERN.sub(" ", raw)
    cleaned = TEXT_EMOTICON_PATTERN.sub(" ", cleaned)
    cleaned = cleaned.replace("```", " ").replace("`", "")
    cleaned = re.sub(r"[*_~#]+", "", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\s+([,.!?])", r"\1", cleaned)
    cleaned = re.sub(r"\n{2,}", "\n", cleaned).strip()
    return emotion, cleaned


def extract_emotion_for_display(text: str) -> tuple[str, str]:
    """Extract optional leading mood tag and strip emojis while preserving Markdown/code formatting."""
    raw = (text or "").strip()
    emotion = ""
    match = EMOTION_TAG_PATTERN.match(raw)
    if match:
        emotion = match.group(1).lower()
        raw = raw[match.end() :].strip()
    else:
        stray = _STRAY_LEAD_BRACKET_RE.match(raw)
        if stray:
            inside = stray.group(1).lower()
            for known in ("happy", "sad", "caring", "excited", "neutral"):
                if known in inside:
                    emotion = known
                    break
            raw = raw[stray.end() :].strip()

    cleaned = EMOJI_AND_SYMBOL_PATTERN.sub(" ", raw)
    cleaned = TEXT_EMOTICON_PATTERN.sub(" ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return emotion, cleaned


def _prepare_tts_chunks(clean_text: str) -> list[str]:
    """Normalize pause triggers and split into concise sentences for low-latency synthesis."""
    spoken = clean_text.replace("...", ", ").replace("…", ", ")
    spoken = re.sub(r"\s*[—–]\s*|\s+--\s+", ", ", spoken)
    spoken = re.sub(r"\s*\n+\s*", ". ", spoken)
    spoken = " ".join(spoken.split()).strip()
    if not spoken:
        return []

    raw_parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", spoken) if p.strip()]
    if not raw_parts:
        return [spoken]

    chunks: list[str] = []
    for part in raw_parts:
        # Merge very short lead-ins ("Hey!") with the next sentence so Edge-TTS starts cleanly in one call.
        if chunks and (len(chunks[-1]) < 18 or len(part) < 15):
            chunks[-1] = f"{chunks[-1]} {part}"
        else:
            chunks.append(part)
    return chunks


def load_jarvis_pref(key: str, default: str = "") -> str:
    """Read a saved preference string from jarvis_prefs.json cleanly."""
    try:
        if VOICE_PREFS_PATH.is_file():
            data = json.loads(VOICE_PREFS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and key in data:
                return str(data[key]).strip()
    except Exception:  # noqa: BLE001
        pass
    return default


_SAVE_PREF_LOCK = threading.Lock()


def save_jarvis_pref(key: str, value: str) -> None:
    """Persist a preference string to jarvis_prefs.json cleanly."""
    try:
        with _SAVE_PREF_LOCK:
            data: dict[str, Any] = {}
            if VOICE_PREFS_PATH.is_file():
                loaded = json.loads(VOICE_PREFS_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            data[key] = value
            tmp = VOICE_PREFS_PATH.with_suffix(VOICE_PREFS_PATH.suffix + ".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(tmp, VOICE_PREFS_PATH)
    except Exception:  # noqa: BLE001
        pass


def _load_saved_voice_profile() -> str:
    env_profile = os.getenv("JARVIS_VOICE_PROFILE", "").strip().lower()
    if env_profile in VOICE_PROFILES:
        return env_profile
    saved = load_jarvis_pref("voice_profile", DEFAULT_VOICE_PROFILE).lower()
    return saved if saved in VOICE_PROFILES else DEFAULT_VOICE_PROFILE


def _save_voice_profile(profile_id: str) -> None:
    save_jarvis_pref("voice_profile", profile_id)


def parse_wake_keywords(raw: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Parse comma/newline-separated wake keywords into a normalized unique list."""
    items: list[str]
    if raw is None:
        items = []
    elif isinstance(raw, (list, tuple)):
        items = [str(x) for x in raw]
    else:
        items = re.split(r"[,;\n]+", str(raw))

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in items:
        word = re.sub(r"\s+", " ", item.strip(" \"'`\t\r\n")).lower()
        if not word:
            continue
        if word not in seen:
            seen.add(word)
            cleaned.append(word)

    return cleaned or list(DEFAULT_WAKE_WORDS)


def format_wake_keywords(words: list[str] | tuple[str, ...] | None) -> str:
    """Render wake keywords cleanly for UI display and persistence."""
    return ", ".join(parse_wake_keywords(words))


def _compile_wake_pattern(words: list[str]) -> re.Pattern[str]:
    """Build a boundary-aware regex covering active keywords and Jarvis STT aliases."""
    alts: list[str] = []
    seen: set[str] = set()
    for word in words:
        if word == "jarvis":
            for alias in JARVIS_STT_ALIASES:
                if alias not in seen:
                    seen.add(alias)
                    alts.append(re.escape(alias).replace(r"\ ", r"\s+"))
        elif word not in seen:
            seen.add(word)
            alts.append(re.escape(word).replace(r"\ ", r"\s+"))

    alts.sort(key=len, reverse=True)
    if not alts:
        alts = [re.escape(a) for a in JARVIS_STT_ALIASES]
    return re.compile(r"\b(?:" + "|".join(alts) + r")\b", re.IGNORECASE)


def _apply_wake_keywords(words: list[str]) -> list[str]:
    global _ACTIVE_WAKE_WORDS, WAKE_WORD_PATTERN
    normalized = parse_wake_keywords(words)
    pattern = _compile_wake_pattern(normalized)
    with _WAKE_LOCK:
        _ACTIVE_WAKE_WORDS = normalized
        WAKE_WORD_PATTERN = pattern
    return list(normalized)


def load_wake_keywords() -> list[str]:
    """Load saved wake keywords from jarvis_prefs.json."""
    saved = load_jarvis_pref("wake_words", "")
    return parse_wake_keywords(saved)


def get_wake_keywords() -> list[str]:
    """Return active wake keywords safely."""
    with _WAKE_LOCK:
        return list(_ACTIVE_WAKE_WORDS)


def set_wake_keywords(raw: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Compile and persist updated custom wake keywords."""
    normalized = _apply_wake_keywords(parse_wake_keywords(raw))
    save_jarvis_pref("wake_words", ", ".join(normalized))
    return normalized


_apply_wake_keywords(load_wake_keywords())

_SYS_SPEECH_DLL = Path(
    r"C:\Windows\Microsoft.NET\assembly\GAC_MSIL\System.Speech\v4.0_4.0.0.0__31bf3856ad364e35\System.Speech.dll"
)


class _OfflineWakeEngine:
    """In-process offline Windows System.Speech recognizer for sub-15ms wake/stop triggers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._checked = False
        self._ready = False
        self._engine: Any = None
        self._audio_fmt: Any = None
        self._mem_stream_cls: Any = None
        self._choices_cls: Any = None
        self._gb_cls: Any = None
        self._grammar_cls: Any = None
        self._dict_cls: Any = None
        self._grammar_exact: Any = None
        self._grammar_wild: Any = None
        self._grammar_stop: Any = None
        self._grammar_dict: Any = None
        self._built_words: tuple[str, ...] = ()

    def _init_locked(self) -> bool:
        if self._checked:
            return self._ready
        self._checked = True
        if sys.platform != "win32":
            return False
        try:
            import clr  # type: ignore[import-untyped]

            # Re-register warmup joiner after pythonnet's atexit hook so LIFO joins threads BEFORE PythonEngine.Shutdown().
            try:
                atexit.unregister(_join_warmup_threads)
                atexit.register(_join_warmup_threads)
            except Exception:  # noqa: BLE001
                pass

            if _SYS_SPEECH_DLL.is_file():
                clr.AddReference(str(_SYS_SPEECH_DLL))
            else:
                clr.AddReference("System.Speech")
            import System  # type: ignore[import-untyped]
            from System.IO import MemoryStream  # type: ignore[import-untyped]
            from System.Speech.AudioFormat import (  # type: ignore[import-untyped]
                AudioBitsPerSample,
                AudioChannel,
                SpeechAudioFormatInfo,
            )
            from System.Speech.Recognition import (  # type: ignore[import-untyped]
                Choices,
                DictationGrammar,
                Grammar,
                GrammarBuilder,
                SpeechRecognitionEngine,
            )

            self._engine = SpeechRecognitionEngine(System.Globalization.CultureInfo("en-US"))
            self._audio_fmt = SpeechAudioFormatInfo(
                16000, AudioBitsPerSample.Sixteen, AudioChannel.Mono
            )
            self._mem_stream_cls = MemoryStream
            self._choices_cls = Choices
            self._gb_cls = GrammarBuilder
            self._grammar_cls = Grammar
            self._dict_cls = DictationGrammar
            self._ready = True
            self._rebuild_grammars_locked(tuple(get_wake_keywords()))
        except Exception:  # noqa: BLE001
            self._ready = False
        return self._ready

    def _rebuild_grammars_locked(self, words: tuple[str, ...]) -> None:
        if not self._ready or self._engine is None:
            return
        if words == self._built_words and self._grammar_exact is not None:
            return

        phrases: list[str] = []
        seen: set[str] = set()
        prefixes = ("", "hey ", "ok ", "okay ")
        base_terms: list[str] = []
        for w in words:
            clean = w.strip().lower()
            if clean:
                base_terms.append(clean)
        for term in dict.fromkeys(base_terms):
            for pref in prefixes:
                p = f"{pref}{term}".strip()
                if p not in seen:
                    seen.add(p)
                    phrases.append(p)
        if not phrases:
            phrases = ["jarvis", "hey jarvis"]

        stop_phrases = [
            "stop",
            "stop talking",
            "be quiet",
            "shut up",
            "cancel",
            "wait",
            "hold on",
        ]
        for term in dict.fromkeys(base_terms):
            for act in ("stop", "cancel", "wait"):
                stop_phrases.append(f"{term} {act}")
                stop_phrases.append(f"hey {term} {act}")

        self._engine.UnloadAllGrammars()

        c_exact = self._choices_cls(*phrases)
        g_exact = self._grammar_cls(self._gb_cls(c_exact))
        g_exact.Name = "exact"

        gb_wild = self._gb_cls(self._choices_cls(*phrases))
        gb_wild.AppendWildcard()
        g_wild = self._grammar_cls(gb_wild)
        g_wild.Name = "wild"
        g_wild.Weight = 0.85

        g_stop = self._grammar_cls(self._gb_cls(self._choices_cls(*stop_phrases)))
        g_stop.Name = "stop"
        g_stop.Enabled = False

        # Competing DictationGrammar prevents background chatter/noise from being forced into wake choices.
        g_dict = self._dict_cls()
        g_dict.Name = "dict"
        g_dict.Weight = 1.0

        self._engine.LoadGrammar(g_exact)
        self._engine.LoadGrammar(g_wild)
        self._engine.LoadGrammar(g_stop)
        self._engine.LoadGrammar(g_dict)
        self._grammar_exact = g_exact
        self._grammar_wild = g_wild
        self._grammar_stop = g_stop
        self._grammar_dict = g_dict
        self._built_words = words

    def warm_up(self) -> None:
        with self._lock:
            self._init_locked()

    def classify(
        self,
        raw_pcm_16k: bytes,
        wake_words: list[str],
        mode: str = "wake",
    ) -> tuple[str | None, float]:
        if not raw_pcm_16k or len(raw_pcm_16k) < 9600 or _pcm_rms(raw_pcm_16k) < 180.0:
            return None, 0.0
        with self._lock:
            if not self._init_locked():
                return None, 0.0
            self._rebuild_grammars_locked(tuple(wake_words or ["jarvis"]))
            try:
                if self._grammar_stop is not None:
                    self._grammar_stop.Enabled = mode == "barge_in"
                ms = self._mem_stream_cls(raw_pcm_16k)
                try:
                    self._engine.SetInputToAudioStream(ms, self._audio_fmt)
                    res = self._engine.Recognize()
                finally:
                    try:
                        ms.Dispose()
                    except Exception:  # noqa: BLE001
                        pass
                if res is None:
                    return None, 0.0
                conf = float(getattr(res, "Confidence", 0.0) or 0.0)
                gname = str(getattr(res.Grammar, "Name", "") or "")
                r_text = str(getattr(res, "Text", "") or "").strip()
                if gname == "stop" and conf >= 0.80:
                    return "stop", conf
                if gname == "exact" and conf >= 0.84:
                    return "exact", conf
                if gname == "wild":
                    exact_alt = any(
                        str(getattr(getattr(alt, "Grammar", None), "Name", "") or "") == "exact"
                        and float(getattr(alt, "Confidence", 0.0) or 0.0) >= max(0.82, conf - 0.05)
                        for alt in (getattr(res, "Alternates", None) or ())
                    )
                    if (not r_text.endswith("...") or exact_alt) and conf >= 0.84:
                        return "exact", conf
                    if conf >= 0.86:
                        return "with_command", conf
                if gname == "dict" and r_text:
                    if mode == "barge_in" and conf >= 0.55:
                        low_dict = r_text.lower().strip()
                        if low_dict in ("stop", "stop talking", "cancel", "wait", "be quiet"):
                            return "stop", conf
                    ok, rem = extract_wake_command(r_text)
                    if ok:
                        if rem and len(rem) >= 2 and conf >= 0.30:
                            return "with_command", conf
                        if not rem and conf >= 0.82:
                            return "exact", conf
            except Exception:  # noqa: BLE001
                pass
            return None, 0.0


_OFFLINE_WAKE = _OfflineWakeEngine()
_VAD_GATE = NeuralSpeechVadGate(aggressiveness=3)
_ACOUSTIC_WAKE = CustomAcousticWakeStore()
_OWW_WAKE = NeuralOpenWakeWordDetector()
_WARMUP_LOCK = threading.Lock()
_WARMUP_THREADS: list[threading.Thread] = []


def _join_warmup_threads(timeout: float = 3.0) -> None:
    with _WARMUP_LOCK:
        pending = [t for t in _WARMUP_THREADS if t.is_alive()]
    for t in pending:
        try:
            t.join(timeout=timeout)
        except Exception:  # noqa: BLE001
            pass


atexit.register(_join_warmup_threads)


def _resample_16k(pcm_bytes: bytes, sample_rate: int) -> bytes:
    """Resample 16-bit mono PCM cleanly to 16 kHz when hardware opens at 44.1/48 kHz."""
    if not pcm_bytes or sample_rate == TARGET_SAMPLE_RATE or sample_rate <= 0:
        return pcm_bytes
    if audioop is not None:
        try:
            converted, _ = audioop.ratecv(pcm_bytes, 2, 1, int(sample_rate), TARGET_SAMPLE_RATE, None)
            return converted
        except Exception:  # noqa: BLE001
            pass
    return pcm_bytes


def _is_oscillatory_pcm(pcm_bytes: bytes) -> bool:
    """Return True for real alternating PCM audio (False for constant-DC unit-test stubs)."""
    if len(pcm_bytes) < 16:
        return False
    arr = array.array("h")
    usable = min(len(pcm_bytes) - (len(pcm_bytes) % 2), 512)
    arr.frombytes(pcm_bytes[:usable])
    if len(arr) < 4:
        return False
    return min(arr) != max(arr)

TARGET_SAMPLE_RATE = 16000
CHUNK_SECONDS = 0.064  # ~64 ms per frame read


def _pcm_rms(pcm_bytes: bytes) -> float:
    """Compute RMS amplitude of 16-bit signed mono PCM bytes."""
    if not pcm_bytes:
        return 0.0
    if audioop is not None:
        return float(audioop.rms(pcm_bytes, 2))
    samples = array.array("h")
    samples.frombytes(pcm_bytes)
    if not samples:
        return 0.0
    return math.sqrt(sum(sample * sample for sample in samples) / len(samples))


def _phonetic_skeleton(text: str) -> str:
    """Fold common vowel/consonant ambiguities for fuzzy custom wake-word STT matching."""
    cleaned = re.sub(r"[^a-z0-9]", "", (text or "").lower())
    if not cleaned:
        return ""
    cleaned = cleaned.replace("ph", "f").replace("w", "v").replace("ee", "i").replace("oo", "u")
    # Collapse consecutive duplicate characters (e.g. 'riimaaru' -> 'rimaru').
    out: list[str] = []
    for ch in cleaned:
        if not out or out[-1] != ch:
            out.append(ch)
    return "".join(out)


def _fuzzy_extract_custom_wake(transcript: str, custom_words: list[str]) -> tuple[bool, str]:
    """Catch near-miss Google STT spellings of custom keywords (e.g. rimuru -> rimaru)."""
    candidates = [w for w in custom_words if w and w != "jarvis"]
    if not candidates:
        return False, ""

    spans = list(re.finditer(r"[a-zA-Z0-9']+", transcript))
    if not spans:
        return False, ""

    # Check single words and adjacent 2-word splits (e.g. 'ri maru' -> 'rimaru').
    probes: list[tuple[str, str, int]] = []
    for idx, match in enumerate(spans):
        single = re.sub(r"[^a-z0-9]", "", match.group(0).lower())
        if len(single) >= 3:
            probes.append((single, _phonetic_skeleton(single), match.end()))
        if idx + 1 < len(spans):
            pair = single + re.sub(r"[^a-z0-9]", "", spans[idx + 1].group(0).lower())
            if len(pair) >= 4:
                probes.append((pair, _phonetic_skeleton(pair), spans[idx + 1].end()))

    for kw in candidates:
        kw_clean = re.sub(r"[^a-z0-9]", "", kw.lower())
        if len(kw_clean) < 4:
            continue
        kw_phon = _phonetic_skeleton(kw_clean)
        for cand_clean, cand_phon, end_idx in probes:
            if not cand_phon or not kw_phon:
                continue
            raw_ratio = SequenceMatcher(None, cand_clean, kw_clean).ratio()
            phon_ratio = SequenceMatcher(None, cand_phon, kw_phon).ratio()
            score = max(raw_ratio, phon_ratio)
            same_head = cand_phon[0] == kw_phon[0]
            if (same_head and score >= 0.78) or score >= 0.86:
                remainder = transcript[end_idx:].strip(" ,.:;!?-")
                return True, remainder

    return False, ""


def extract_wake_command(
    transcript: str,
    wake_words: list[str] | tuple[str, ...] | None = None,
) -> tuple[bool, str]:
    """Detect active wake keywords (built-in + custom) and extract any trailing command."""
    if not transcript:
        return False, ""

    if wake_words is not None:
        words = parse_wake_keywords(wake_words)
        pattern = _compile_wake_pattern(words)
    else:
        with _WAKE_LOCK:
            words = list(_ACTIVE_WAKE_WORDS)
            pattern = WAKE_WORD_PATTERN

    match = pattern.search(transcript)
    if match:
        remainder = transcript[match.end() :].strip(" ,.:;!?-")
        return True, remainder

    return _fuzzy_extract_custom_wake(transcript, words)


class _PersistentMicStream:
    """Persistent non-thrashing audio input stream backed by PyAudio or sounddevice."""

    def __init__(
        self,
        backend: str,
        device_index: int | None = None,
    ) -> None:
        self.backend = backend
        self.device_index = device_index
        self.sample_rate = TARGET_SAMPLE_RATE
        self.chunk_size = 1024
        self.device_name = "Unknown Microphone"

        self._pa: Any = None
        self._stream: Any = None
        self._open()

    def _open(self) -> None:
        if self.backend == "pyaudio":
            assert pyaudio is not None
            self._pa = pyaudio.PyAudio()
            if self.device_index is None:
                info = self._pa.get_default_input_device_info()
                idx = int(info["index"])
            else:
                idx = int(self.device_index)
                info = self._pa.get_device_info_by_index(idx)
            self.device_name = str(info.get("name", f"Device {idx}"))

            try:
                self._pa.is_format_supported(
                    TARGET_SAMPLE_RATE,
                    input_device=idx,
                    input_channels=1,
                    input_format=pyaudio.paInt16,
                )
                self.sample_rate = TARGET_SAMPLE_RATE
            except Exception:  # noqa: BLE001
                self.sample_rate = int(info.get("defaultSampleRate", 44100))

            self.chunk_size = max(1024, int(self.sample_rate * CHUNK_SECONDS))
            self._stream = self._pa.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=self.sample_rate,
                input=True,
                input_device_index=idx,
                frames_per_buffer=self.chunk_size,
            )
            return

        if self.backend == "sounddevice":
            assert sd is not None
            info = sd.query_devices(self.device_index, "input")
            self.device_name = str(info.get("name", "Default Input"))
            try:
                sd.check_input_settings(
                    device=self.device_index,
                    samplerate=TARGET_SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                )
                self.sample_rate = TARGET_SAMPLE_RATE
            except Exception:  # noqa: BLE001
                self.sample_rate = int(info.get("default_samplerate", 44100))

            self.chunk_size = max(1024, int(self.sample_rate * CHUNK_SECONDS))
            self._stream = sd.RawInputStream(
                samplerate=self.sample_rate,
                blocksize=self.chunk_size,
                device=self.device_index,
                channels=1,
                dtype="int16",
            )
            self._stream.start()
            return

        raise OSError("No supported microphone backend available.")

    def read_chunk(self) -> bytes:
        """Read one audio chunk of 16-bit mono PCM bytes."""
        if self._stream is None:
            raise OSError("Microphone stream is closed.")
        if self.backend == "pyaudio":
            return bytes(self._stream.read(self.chunk_size, exception_on_overflow=False))
        data, _overflowed = self._stream.read(self.chunk_size)
        return bytes(data)

    def close(self) -> None:
        """Release underlying audio stream and backend cleanly."""
        if self._stream is not None:
            try:
                if self.backend == "pyaudio":
                    self._stream.stop_stream()
                    self._stream.close()
                else:
                    self._stream.stop()
                    self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._stream = None

        if self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._pa = None


class VoiceEngine:
    """Handles persistent microphone STT, wake-word detection, and Edge-TTS playback."""

    def __init__(
        self,
        status_callback: Callable[[str], None] | None = None,
        on_health_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._status_callback = status_callback
        self._on_health_event = on_health_event
        self._recognizer = sr.Recognizer()
        self._mic_lock = threading.Lock()
        self._speak_lock = threading.Lock()
        self._stop_speaking_event = threading.Event()

        self._mic_backend: str = "none"
        self._device_index: int | None = None
        self._active_mic_name: str = "None"
        self._stream: _PersistentMicStream | None = None
        self._baseline_rms: float = 20.0
        self._threshold: float = 75.0
        self._calibrated: bool = False
        self._is_capturing_speech: bool = False
        self._latest_mic_level: float = 0.0
        self._latest_mic_rms: float = 0.0
        self._tts_fallback_active: bool = False
        self._vad_gate = _VAD_GATE
        self._acoustic_wake = _ACOUSTIC_WAKE
        self._oww_wake = _OWW_WAKE
        self._echo_guard_enabled: bool = load_jarvis_pref("echo_guard_enabled", "1") != "0"
        self._is_tts_playing: bool = False
        self._playback_level: float = 0.0
        self._echo_cooldown_until: float = 0.0
        self._recent_spoken_lock = threading.Lock()
        self._recent_spoken: deque[tuple[float, str]] = deque(maxlen=8)
        self._voice_profile: str = _load_saved_voice_profile()
        self._stt_mode: str = normalize_stt_mode(
            os.getenv("JARVIS_STT_MODE") or load_jarvis_pref("stt_mode", DEFAULT_STT_MODE)
        )
        self._stt_warned_unavailable: bool = False
        saved_out = load_jarvis_pref("output_device", "")
        self._output_device: str | None = saved_out or None

        self._audio_output_ready = self._probe_audio_output()
        self._detect_microphone_backend()
        if self.has_microphone:
            t_oww = threading.Thread(target=self._oww_wake.warm_up, name="jarvis-oww-warmup", daemon=True)
            with _WARMUP_LOCK:
                _WARMUP_THREADS[:] = [t for t in _WARMUP_THREADS if t.is_alive()]
                if sys.platform == "win32":
                    t_wake = threading.Thread(target=_OFFLINE_WAKE.warm_up, name="jarvis-wake-warmup", daemon=True)
                    _WARMUP_THREADS.append(t_wake)
                    t_wake.start()
                _WARMUP_THREADS.append(t_oww)
            t_oww.start()

    @property
    def voice_profile(self) -> str:
        """Return active TTS voice profile id ('teen_girl' or 'boy')."""
        return self._voice_profile

    @staticmethod
    def list_voice_profiles() -> list[dict[str, str]]:
        """Return selectable voice profile descriptors."""
        return [
            {"id": key, "label": spec["label"]}
            for key, spec in VOICE_PROFILES.items()
        ]

    def set_voice_profile(self, profile_id: str) -> tuple[bool, str]:
        """Switch TTS voice profile between teenage girl and boy."""
        norm = (profile_id or "").strip().lower()
        if norm not in VOICE_PROFILES:
            return False, self._voice_profile
        self._voice_profile = norm
        _save_voice_profile(norm)
        return True, VOICE_PROFILES[norm]["label"]

    @property
    def stt_mode(self) -> str:
        """Return effective STT mode ('auto', 'local', or 'cloud')."""
        env_m = os.getenv("JARVIS_STT_MODE", "").strip()
        return normalize_stt_mode(env_m) if env_m else self._stt_mode

    def set_stt_mode(self, mode: str) -> tuple[dict[str, Any], str]:
        """Persist STT privacy/routing mode ('auto', 'local', or 'cloud')."""
        norm = normalize_stt_mode(mode)
        self._stt_mode = norm
        save_jarvis_pref("stt_mode", norm)
        status = self.get_stt_status()
        if norm == "local" and not status["faster_whisper_installed"]:
            msg = "STT set to Local Only, but faster-whisper isn't installed yet (no audio will be sent to Google)."
        elif norm == "local":
            msg = f"STT set to strict Local Offline Only (faster-whisper {status['model_size']} on {status['device']})."
        elif norm == "cloud":
            msg = "STT set to Cloud Google STT."
        else:
            msg = "STT set to Auto (Google STT with local faster-whisper offline fallback)."
        return status, msg

    def get_stt_status(self) -> dict[str, Any]:
        """Return current STT mode and local faster-whisper readiness metadata."""
        try:
            import importlib.util

            fw_installed = importlib.util.find_spec("faster_whisper") is not None
        except Exception:  # noqa: BLE001
            fw_installed = False
        size = os.getenv("JARVIS_WHISPER_MODEL", "base.en").strip() or "base.en"
        device = os.getenv("JARVIS_WHISPER_DEVICE", "cpu").strip() or "cpu"
        loaded_obj = VoiceEngine._FASTER_WHISPER_MODEL
        return {
            "mode": self.stt_mode,
            "faster_whisper_installed": fw_installed,
            "model_size": size,
            "device": device,
            "loaded": bool(loaded_obj and loaded_obj is not False),
            "error": VoiceEngine._FASTER_WHISPER_ERROR,
        }

    @property
    def has_microphone(self) -> bool:
        return self._mic_backend != "none"

    @property
    def mic_backend(self) -> str:
        return self._mic_backend

    @property
    def active_mic_name(self) -> str:
        return self._active_mic_name

    @property
    def active_device_index(self) -> int | None:
        return self._device_index

    @property
    def active_output_device(self) -> str:
        return self._output_device or ""

    @property
    def has_audio_output(self) -> bool:
        return self._audio_output_ready

    @property
    def is_capturing_speech(self) -> bool:
        """True while active speech energy is currently being recorded."""
        return self._is_capturing_speech

    def set_health_callback(self, callback: Callable[[dict[str, Any]], None] | None) -> None:
        """Register or update callback notified when TTS fallback status changes."""
        self._on_health_event = callback

    def _emit_health(
        self,
        alert_id: str,
        active: bool,
        level: str = "warn",
        title: str = "",
        message: str = "",
        action: str = "",
    ) -> None:
        cb = getattr(self, "_on_health_event", None)
        if cb is not None:
            try:
                cb(
                    {
                        "id": alert_id,
                        "active": bool(active),
                        "level": level,
                        "title": title,
                        "message": message,
                        "action": action,
                    }
                )
            except Exception:  # noqa: BLE001
                pass

    def get_mic_meter_snapshot(self) -> dict[str, Any]:
        """Return latest live microphone RMS/normalized level for the Settings UI meter."""
        thresh_norm = max(0.05, min(0.95, float(self._threshold) / 520.0))
        return {
            "has_mic": self.has_microphone,
            "level": round(float(getattr(self, "_latest_mic_level", 0.0)), 3),
            "rms": round(float(getattr(self, "_latest_mic_rms", 0.0)), 1),
            "baseline": round(float(self._baseline_rms), 1),
            "threshold": round(float(self._threshold), 1),
            "threshold_norm": round(thresh_norm, 3),
            "capturing": bool(self._is_capturing_speech),
        }

    @property
    def echo_guard_enabled(self) -> bool:
        """True when Speaker-Echo Suppression gating and self-echo rejection are active."""
        return bool(getattr(self, "_echo_guard_enabled", True))

    def set_echo_guard(self, enabled: bool) -> bool:
        """Enable or disable Speaker-Echo Suppression and persist preference cleanly."""
        flag = bool(enabled)
        self._echo_guard_enabled = flag
        save_jarvis_pref("echo_guard_enabled", "1" if flag else "0")
        if not flag:
            self._echo_cooldown_until = 0.0
        return flag

    def is_in_echo_window(self) -> bool:
        """True while speaker TTS is playing or lingering in the post-playback echo tail."""
        if not self.echo_guard_enabled:
            return False
        return bool(getattr(self, "_is_tts_playing", False)) or (
            time.monotonic() < float(getattr(self, "_echo_cooldown_until", 0.0))
        )

    def record_spoken_text(self, text: str) -> None:
        """Track recently spoken TTS sentences for downstream speaker-echo transcript rejection."""
        cleaned = " ".join(re.findall(r"[a-z0-9']+", (text or "").lower())).strip()
        if not cleaned:
            return
        lock = getattr(self, "_recent_spoken_lock", None)
        buf = getattr(self, "_recent_spoken", None)
        if buf is None:
            return
        now = time.monotonic()
        if lock is not None:
            with lock:
                buf.append((now, cleaned))
        else:
            buf.append((now, cleaned))

    def is_tts_self_echo(self, candidate_text: str, window_sec: float = 5.5) -> bool:
        """Return True if a captured transcript looks like Jarvis's own speaker playback tail."""
        if not self.echo_guard_enabled:
            return False
        cand_tokens = re.findall(r"[a-z0-9']+", (candidate_text or "").lower())
        if len(cand_tokens) < 2:
            return False
        # Never block explicit barge-in stop words.
        if any(w in ("stop", "cancel", "quiet", "pause") for w in cand_tokens):
            return False
        cand_str = " ".join(cand_tokens)

        lock = getattr(self, "_recent_spoken_lock", None)
        buf = getattr(self, "_recent_spoken", None)
        if buf is None:
            return False
        cutoff = time.monotonic() - window_sec
        if lock is not None:
            with lock:
                recent = [txt for ts, txt in buf if ts >= cutoff]
        else:
            recent = [txt for ts, txt in buf if ts >= cutoff]
        if not recent:
            return False

        cand_set = set(cand_tokens)
        for spoken in recent:
            if cand_str in spoken and len(cand_tokens) >= 3:
                return True
            spoken_tokens = spoken.split()
            if not spoken_tokens:
                continue
            overlap = len(cand_set & set(spoken_tokens)) / float(max(1, len(cand_set)))
            seq_ratio = SequenceMatcher(None, cand_str, spoken).ratio()
            if overlap >= 0.65 or seq_ratio >= 0.68:
                return True
        return False

    def get_trained_wake_words(self) -> dict[str, int]:
        """Return {keyword: sample_count} of locally trained custom acoustic wake words."""
        store = getattr(self, "_acoustic_wake", _ACOUSTIC_WAKE)
        return store.get_summary()

    def clear_trained_wake_word(self, keyword: str = "all") -> dict[str, int]:
        """Remove trained acoustic samples for a keyword or 'all'."""
        store = getattr(self, "_acoustic_wake", _ACOUSTIC_WAKE)
        return store.clear_keyword(keyword)

    def train_wake_sample_from_pcm(self, keyword: str, pcm_16k: bytes) -> tuple[bool, int, str]:
        """Add one 16 kHz PCM wake-word training sample after verifying real speech via neural VAD."""
        vad = getattr(self, "_vad_gate", _VAD_GATE)
        ok_v, _sc, reason = vad.verify_utterance_speech(pcm_16k)
        if not ok_v:
            return False, 0, f"No clear voice detected ({reason}) — please speak '{keyword}' clearly."
        store = getattr(self, "_acoustic_wake", _ACOUSTIC_WAKE)
        return store.add_sample(keyword, pcm_16k)

    def capture_training_sample(
        self,
        keyword: str,
        stop_event: threading.Event,
        on_audio_level: Callable[[float], None] | None = None,
        wait_timeout: float = 6.0,
    ) -> tuple[bool, int, str]:
        """Capture one spoken wake-word sample from the live microphone and store acoustic template."""
        if not self.has_microphone:
            return False, 0, "No microphone detected."
        audio, err = self.capture_utterance(
            mode="active",
            stop_event=stop_event,
            interrupt_event=threading.Event(),
            on_audio_level=on_audio_level,
            wait_timeout=wait_timeout,
            max_duration=3.2,
        )
        if audio is None:
            return False, 0, (
                "Timed out waiting for your voice."
                if err in ("timeout", "timeout_flat", "timeout_promoted")
                else "Training sample capture interrupted."
            )
        try:
            pcm = audio.get_raw_data(convert_rate=TARGET_SAMPLE_RATE, convert_width=2)
        except Exception as exc:  # noqa: BLE001
            return False, 0, f"Audio conversion failed: {exc}"
        return self.train_wake_sample_from_pcm(keyword, pcm)

    def verify_speech(self, audio_data: sr.AudioData) -> tuple[bool, float, str]:
        """Verify captured AudioData contains human speech via Silero Neural VAD + WebRTC."""
        try:
            pcm = audio_data.get_raw_data(convert_rate=TARGET_SAMPLE_RATE, convert_width=2)
        except Exception:  # noqa: BLE001
            return True, 1.0, "unreadable"
        if not _is_oscillatory_pcm(pcm):
            return True, 1.0, "synthetic_tone"
        vad = getattr(self, "_vad_gate", _VAD_GATE)
        return vad.verify_utterance_speech(pcm)

    def _emit_status(self, message: str) -> None:
        if self._status_callback:
            self._status_callback(message)

    def _init_mixer(self) -> None:
        if self._output_device:
            try:
                pygame.mixer.init(frequency=24000, devicename=self._output_device)
                return
            except pygame.error:
                pass
        pygame.mixer.init(frequency=24000)

    def _probe_audio_output(self) -> bool:
        """Verify pygame.mixer can initialize audio output, then release it until speaking."""
        try:
            if not pygame.mixer.get_init():
                self._init_mixer()
            pygame.mixer.quit()
            return True
        except pygame.error:
            return False

    def list_output_devices(self) -> list[dict[str, str]]:
        """Return available audio output speakers/headphones for playback."""
        devices: list[dict[str, str]] = [{"id": "", "name": "System Default"}]
        if sdl_audio is None:
            return devices
        was_init = bool(pygame.mixer.get_init())
        try:
            if not was_init:
                pygame.mixer.init(frequency=24000)
            names = sdl_audio.get_audio_device_names(False) or []
            seen: set[str] = set()
            for name in names:
                cleaned = str(name).strip()
                if cleaned and cleaned not in seen:
                    seen.add(cleaned)
                    devices.append({"id": cleaned, "name": cleaned})
        except Exception:  # noqa: BLE001
            pass
        finally:
            if not was_init:
                try:
                    pygame.mixer.quit()
                except pygame.error:
                    pass
        return devices

    def set_output_device(self, device_name: str | None) -> tuple[bool, str]:
        """Switch audio output device (speaker / headphones) cleanly."""
        target = (device_name or "").strip() or None
        with self._speak_lock:
            prev = self._output_device
            self._output_device = target
            try:
                if pygame.mixer.get_init():
                    pygame.mixer.music.stop()
                    pygame.mixer.quit()
                self._init_mixer()
                pygame.mixer.quit()
                save_jarvis_pref("output_device", target or "")
                label = target or "System Default"
                return True, f"Switched audio output to: {label}"
            except Exception as exc:  # noqa: BLE001
                self._output_device = prev
                return False, f"Couldn't switch output device: {exc}"

    def _detect_microphone_backend(self) -> None:
        """Detect PyAudio first, then sounddevice, keeping stream ready."""
        if pyaudio is not None:
            try:
                stream = _PersistentMicStream("pyaudio", device_index=None)
                self._mic_backend = "pyaudio"
                self._active_mic_name = stream.device_name
                self._stream = stream
                return
            except Exception:  # noqa: BLE001
                pass

        if sd is not None:
            try:
                devices = sd.query_devices()
                has_input = any(int(dev.get("max_input_channels", 0)) > 0 for dev in devices)
                if has_input:
                    stream = _PersistentMicStream("sounddevice", device_index=None)
                    self._mic_backend = "sounddevice"
                    self._active_mic_name = stream.device_name
                    self._stream = stream
                    return
            except Exception:  # noqa: BLE001
                pass

        self._mic_backend = "none"
        self._active_mic_name = "None"

    def list_input_devices(self) -> list[dict[str, Any]]:
        """Return available clean input microphone options for the HUD selector."""
        if not self.has_microphone:
            return []

        devices: list[dict[str, Any]] = []
        if self._mic_backend == "pyaudio" and pyaudio is not None:
            pa = pyaudio.PyAudio()
            try:
                try:
                    default_info = pa.get_default_input_device_info()
                    default_name = str(default_info.get("name", "System Default"))
                except Exception:  # noqa: BLE001
                    default_name = "System Default"
                devices.append({"index": None, "name": f"Default ({default_name})"})

                seen_names: set[str] = set()
                for idx in range(pa.get_device_count()):
                    info = pa.get_device_info_by_index(idx)
                    # Filter to Windows MME hostApi=0 (or default hostApi) to avoid duplicate endpoints.
                    if int(info.get("maxInputChannels", 0)) <= 0:
                        continue
                    if int(info.get("hostApi", 0)) != 0:
                        continue
                    name = str(info.get("name", f"Mic {idx}")).strip()
                    if "Sound Mapper" in name or name in seen_names:
                        continue
                    seen_names.add(name)
                    devices.append({"index": idx, "name": name})
            finally:
                pa.terminate()
            return devices

        if self._mic_backend == "sounddevice" and sd is not None:
            devices.append({"index": None, "name": "System Default"})
            seen_names = set()
            for idx, info in enumerate(sd.query_devices()):
                if int(info.get("max_input_channels", 0)) <= 0:
                    continue
                name = str(info.get("name", f"Mic {idx}")).strip()
                if "Sound Mapper" in name or name in seen_names:
                    continue
                seen_names.add(name)
                devices.append({"index": idx, "name": name})
        return devices

    def _ensure_stream(self) -> _PersistentMicStream:
        """Return active persistent stream, reopening if necessary."""
        if self._stream is None:
            if self._mic_backend == "none":
                raise OSError("No microphone backend is available.")
            self._stream = _PersistentMicStream(self._mic_backend, device_index=self._device_index)
            self._active_mic_name = self._stream.device_name
            self._calibrated = False
        return self._stream

    def _close_stream(self) -> None:
        if self._stream is not None:
            self._stream.close()
            self._stream = None

    def set_input_device(self, device_index: int | None) -> tuple[bool, str]:
        """Switch the active microphone input device cleanly."""
        if not self.has_microphone:
            return False, "No microphone backend detected."

        with self._mic_lock:
            previous_idx = self._device_index
            self._close_stream()
            self._device_index = device_index
            self._calibrated = False
            try:
                stream = self._ensure_stream()
                self._active_mic_name = stream.device_name
                self._calibrate_stream(stream, duration=0.4)
                return True, f"Switched microphone to: {self._active_mic_name}"
            except Exception as exc:  # noqa: BLE001
                self._device_index = previous_idx
                self._close_stream()
                return False, f"Failed to open selected microphone: {exc}"

    def _calibrate_stream(self, stream: _PersistentMicStream, duration: float = 0.5) -> None:
        """Measure ambient room noise RMS on an open stream."""
        chunks_needed = max(3, int(duration * stream.sample_rate / stream.chunk_size))
        rms_samples: list[float] = []
        for _ in range(chunks_needed):
            pcm = stream.read_chunk()
            rms_samples.append(_pcm_rms(pcm))
        avg_rms = sum(rms_samples) / max(1, len(rms_samples))
        self._baseline_rms = avg_rms
        self._threshold = max(75.0, min(420.0, avg_rms * 2.4 + 35.0))
        self._calibrated = True

    def calibrate_ambient_noise(self, duration: float = 0.5) -> bool:
        """Calibrate ambient RMS threshold using the persistent microphone stream."""
        if not self.has_microphone:
            return False

        with self._mic_lock:
            try:
                stream = self._ensure_stream()
                self._calibrate_stream(stream, duration=duration)
                return True
            except Exception as exc:  # noqa: BLE001
                self._emit_status(f"Microphone calibration skipped: {exc}")
                return False

    def capture_utterance(
        self,
        mode: str,
        stop_event: threading.Event,
        interrupt_event: threading.Event,
        on_audio_level: Callable[[float], None] | None = None,
        wait_timeout: float = 7.0,
        max_duration: float = 12.0,
        promote_event: threading.Event | None = None,
    ) -> tuple[sr.AudioData | None, str | None]:
        """Capture one spoken phrase from the persistent stream with low-latency interrupts.

        When ``promote_event`` fires mid-capture in passive mode, the stream seamlessly
        upgrades in-place to active mode without dropping already-captured speech frames.

        Args:
            mode: 'passive' (wake-word loop) or 'active' (push-to-talk / command capture).
        """
        if not self.has_microphone:
            return None, "no_mic"

        is_active = mode == "active"
        was_promoted = False
        try:
            active_silence_sec = max(
                0.35, float(os.getenv("JARVIS_SILENCE_TIMEOUT_SEC", "2.0") or "2.0")
            )
        except ValueError:
            active_silence_sec = 2.0
        try:
            passive_silence_sec = max(
                0.35, float(os.getenv("JARVIS_PASSIVE_SILENCE_SEC", "2.0") or "2.0")
            )
        except ValueError:
            passive_silence_sec = 2.0
        try:
            passive_max_sec = max(
                4.5, float(os.getenv("JARVIS_PASSIVE_MAX_SEC", "20.0") or "20.0")
            )
        except ValueError:
            passive_max_sec = 20.0
        silence_limit = active_silence_sec if is_active else passive_silence_sec
        phrase_limit = max_duration if is_active else passive_max_sec

        with self._mic_lock:
            try:
                stream = self._ensure_stream()
                if not self._calibrated:
                    self._calibrate_stream(stream, duration=0.45)

                chunk_dur = stream.chunk_size / float(stream.sample_rate)
                pre_roll_len = max(4, int(0.45 / chunk_dur))
                pre_roll: deque[bytes] = deque(maxlen=pre_roll_len)
                frames: list[bytes] = []

                speaking = False
                silence_seconds = 0.0
                speech_seconds = 0.0
                wait_seconds = 0.0
                peak_rms = 0.0
                voiced_chunks = 0
                chunk_counter = 0

                while not stop_event.is_set() and not interrupt_event.is_set():
                    if not is_active and promote_event is not None and promote_event.is_set():
                        promote_event.clear()
                        is_active = True
                        was_promoted = True
                        silence_limit = active_silence_sec
                        phrase_limit = max_duration
                        wait_seconds = 0.0

                    pcm = stream.read_chunk()
                    rms = _pcm_rms(pcm)
                    peak_rms = max(peak_rms, rms)
                    chunk_counter += 1

                    # Speaker-Echo Suppression: drain residual playback reverb silently in standby.
                    if not is_active and self.is_in_echo_window():
                        speaking = False
                        self._is_capturing_speech = False
                        frames.clear()
                        pre_roll.clear()
                        voiced_chunks = 0
                        silence_seconds = 0.0
                        speech_seconds = 0.0
                        continue

                    if chunk_counter % 2 == 0:
                        meter_floor = min(self._baseline_rms * 0.65, 14.0)
                        mic_norm = max(0.0, min(1.0, (rms - meter_floor) / 520.0))
                        self._latest_mic_level = mic_norm
                        self._latest_mic_rms = rms
                        if is_active and on_audio_level is not None:
                            level_norm = max(0.0, min(1.0, (rms - self._baseline_rms) / 650.0))
                            on_audio_level(level_norm)

                    vad_gate = getattr(self, "_vad_gate", _VAD_GATE)

                    if not speaking:
                        pre_roll.append(pcm)
                        wait_seconds += chunk_dur

                        onset_ok = rms >= self._threshold
                        if onset_ok and not is_active:
                            oscillatory = _is_oscillatory_pcm(pcm)
                            if oscillatory:
                                pcm_16k_chunk = _resample_16k(pcm, stream.sample_rate)
                                vad_ok, _vscore = vad_gate.is_speech_chunk(
                                    pcm_16k_chunk,
                                    baseline_rms=self._baseline_rms,
                                    min_rms_floor=max(60.0, self._threshold * 0.85),
                                )
                                onset_ok = vad_ok

                        if onset_ok:
                            speaking = True
                            self._is_capturing_speech = True
                            frames.extend(pre_roll)
                            speech_seconds = len(frames) * chunk_dur
                            voiced_chunks = 1
                            silence_seconds = 0.0
                        else:
                            # Slow ambient EMA update during silence so threshold never drifts wild.
                            self._baseline_rms = 0.97 * self._baseline_rms + 0.03 * rms
                            self._threshold = max(75.0, min(420.0, self._baseline_rms * 2.4 + 35.0))
                            if is_active and wait_seconds >= wait_timeout:
                                return None, (
                                    "timeout_promoted"
                                    if was_promoted
                                    else ("timeout_flat" if peak_rms < 15.0 else "timeout")
                                )
                    else:
                        frames.append(pcm)
                        speech_seconds += chunk_dur
                        chunk_voiced = rms >= self._threshold * 0.85
                        if chunk_voiced:
                            oscillatory = _is_oscillatory_pcm(pcm)
                            if not is_active and oscillatory:
                                pcm_16k_chunk = _resample_16k(pcm, stream.sample_rate)
                                chunk_voiced, _ = vad_gate.is_speech_chunk(
                                    pcm_16k_chunk,
                                    baseline_rms=self._baseline_rms,
                                    min_rms_floor=max(50.0, self._threshold * 0.75),
                                )
                            elif is_active and speech_seconds >= 0.8:
                                # Ignore non-speech breathing/fan hum after speech onset so silence timeout completes cleanly.
                                if not oscillatory:
                                    chunk_voiced = False
                                else:
                                    pcm_16k_chunk = _resample_16k(pcm, stream.sample_rate)
                                    chunk_voiced, _ = vad_gate.is_speech_chunk(
                                        pcm_16k_chunk,
                                        baseline_rms=self._baseline_rms,
                                        min_rms_floor=max(45.0, self._threshold * 0.65),
                                    )
                        if chunk_voiced:
                            voiced_chunks += 1
                            silence_seconds = 0.0
                        else:
                            silence_seconds += chunk_dur

                        if silence_seconds >= silence_limit or speech_seconds >= phrase_limit:
                            if voiced_chunks < 3:
                                # Ignore brief clicks, thumps, or breath pops cleanly.
                                speaking = False
                                self._is_capturing_speech = False
                                frames.clear()
                                pre_roll.clear()
                                silence_seconds = 0.0
                                speech_seconds = 0.0
                                voiced_chunks = 0
                                continue
                            raw_bytes = b"".join(frames)
                            if not is_active and not was_promoted and _is_oscillatory_pcm(raw_bytes):
                                pcm_16k_full = _resample_16k(raw_bytes, stream.sample_rate)
                                ok_speech, _sp, _rs = vad_gate.verify_utterance_speech(pcm_16k_full)
                                if not ok_speech:
                                    speaking = False
                                    self._is_capturing_speech = False
                                    frames.clear()
                                    pre_roll.clear()
                                    silence_seconds = 0.0
                                    speech_seconds = 0.0
                                    voiced_chunks = 0
                                    continue
                            audio = sr.AudioData(raw_bytes, stream.sample_rate, 2)
                            return audio, ("promoted" if was_promoted else None)

                if speaking and frames and voiced_chunks >= 3 and speech_seconds >= 0.45 and not stop_event.is_set():
                    return (
                        sr.AudioData(b"".join(frames), stream.sample_rate, 2),
                        ("promoted" if was_promoted else None),
                    )
                return None, "interrupted"

            except OSError as exc:
                self._close_stream()
                self._emit_status(f"Microphone stream error: {exc}")
                return None, "hardware_error"
            except Exception as exc:  # noqa: BLE001
                self._close_stream()
                self._emit_status(f"Audio capture error: {exc}")
                return None, "hardware_error"
            finally:
                self._is_capturing_speech = False

    _FASTER_WHISPER_LOCK = threading.Lock()
    _FASTER_WHISPER_MODEL: Any = None
    _FASTER_WHISPER_ERROR: str = ""

    @staticmethod
    def _load_faster_whisper_model(force_cpu: bool = False) -> Any:
        """Lazy-load faster-whisper CTranslate2 model for offline local STT."""
        with VoiceEngine._FASTER_WHISPER_LOCK:
            if not force_cpu and VoiceEngine._FASTER_WHISPER_MODEL is not None:
                return VoiceEngine._FASTER_WHISPER_MODEL
            try:
                from faster_whisper import WhisperModel
            except ImportError:
                VoiceEngine._FASTER_WHISPER_MODEL = False
                VoiceEngine._FASTER_WHISPER_ERROR = "faster-whisper is not installed."
                return False
            size = os.getenv("JARVIS_WHISPER_MODEL", "base.en").strip() or "base.en"
            # Default to CPU int8 so the 4 GB RTX 3050 VRAM stays free for local LLMs.
            pref_dev = "cpu" if force_cpu else (os.getenv("JARVIS_WHISPER_DEVICE", "cpu").strip() or "cpu")
            attempts = [(pref_dev, "int8")]
            if pref_dev != "cpu":
                attempts.append(("cpu", "int8"))
            last_err = ""
            for dev, ctype in attempts:
                try:
                    VoiceEngine._FASTER_WHISPER_MODEL = WhisperModel(size, device=dev, compute_type=ctype)
                    VoiceEngine._FASTER_WHISPER_ERROR = ""
                    return VoiceEngine._FASTER_WHISPER_MODEL
                except Exception as exc:  # noqa: BLE001
                    last_err = str(exc)
            VoiceEngine._FASTER_WHISPER_MODEL = False
            VoiceEngine._FASTER_WHISPER_ERROR = last_err or "Failed to load faster-whisper model."
            return False

    def transcribe_offline_faster_whisper(self, audio_data: sr.AudioData) -> str:
        """Transcribe AudioData locally via faster-whisper using in-memory float32 PCM (avoids PyAV container issues)."""
        model = self._load_faster_whisper_model()
        if not model:
            return ""
        try:
            import numpy as np

            raw_pcm = audio_data.get_raw_data(convert_rate=16000, convert_width=2)
            audio_f32 = np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0
            kws = ", ".join(get_wake_keywords()[:6])
            extra_terms = "Riot Client, Valorant, Google account, File Explorer, VS Code, Internship, Settings, Display"
            prompt_hint = (
                f"J.A.R.V.I.S. assistant command. Keywords: {kws}, {extra_terms}"
                if kws
                else f"J.A.R.V.I.S. assistant command. Keywords: {extra_terms}"
            )
            try:
                segs, _info = model.transcribe(
                    audio_f32,
                    beam_size=1,
                    vad_filter=True,
                    initial_prompt=prompt_hint,
                )
                return " ".join(str(getattr(s, "text", "")).strip() for s in segs).strip()
            except Exception as exc:  # noqa: BLE001
                err_low = str(exc).lower()
                if any(k in err_low for k in ("cublas", "cudnn", "cuda")):
                    cpu_model = self._load_faster_whisper_model(force_cpu=True)
                    if cpu_model:
                        segs, _info = cpu_model.transcribe(
                            audio_f32,
                            beam_size=1,
                            vad_filter=True,
                            initial_prompt=prompt_hint,
                        )
                        return " ".join(str(getattr(s, "text", "")).strip() for s in segs).strip()
                VoiceEngine._FASTER_WHISPER_ERROR = str(exc)
                return ""
        except Exception as exc:  # noqa: BLE001
            VoiceEngine._FASTER_WHISPER_ERROR = str(exc)
            return ""

    def transcribe_candidates(self, audio_data: sr.AudioData) -> tuple[list[str], str | None]:
        """Transcribe AudioData honoring strict 'local', 'cloud', or 'auto' STT modes."""
        mode = self.stt_mode
        if mode == "local":
            local_txt = self.transcribe_offline_faster_whisper(audio_data)
            if local_txt:
                self._stt_warned_unavailable = False
                return [local_txt], None
            # Strict privacy rule: NEVER fall back to Google STT in 'local' mode.
            if VoiceEngine._FASTER_WHISPER_MODEL is False or VoiceEngine._FASTER_WHISPER_ERROR:
                if not self._stt_warned_unavailable:
                    self._stt_warned_unavailable = True
                    msg = VoiceEngine._FASTER_WHISPER_ERROR or "Local faster-whisper STT is unavailable."
                    self._emit_status(f"Offline STT unavailable (strict local mode blocked Google upload): {msg}")
                    self._emit_health(
                        "stt_offline",
                        active=True,
                        level="warn",
                        title="OFFLINE STT UNAVAILABLE",
                        message=f"Local STT is active so audio stays private, but faster-whisper failed: {msg}",
                    )
                return [], "offline_stt_unavailable"
            return [], "unintelligible"

        stt_lang = os.getenv("JARVIS_STT_LANGUAGE", "en-IN").strip() or "en-IN"
        try:
            raw = self._recognizer.recognize_google(audio_data, language=stt_lang, show_all=True)
            candidates: list[str] = []
            if isinstance(raw, dict):
                for alt in raw.get("alternative", []) or []:
                    t = str(alt.get("transcript", "")).strip()
                    if t and t not in candidates:
                        candidates.append(t)
            elif isinstance(raw, str) and raw.strip():
                candidates.append(raw.strip())

            if candidates:
                return candidates[:5], None
            return [], "unintelligible"
        except sr.UnknownValueError:
            return [], "unintelligible"
        except sr.RequestError as exc:
            if mode == "auto":
                local_txt = self.transcribe_offline_faster_whisper(audio_data)
                if local_txt:
                    self._emit_status("Offline faster-whisper STT used.")
                    return [local_txt], None
            self._emit_status(f"Speech recognition service unavailable: {exc}")
            return [], "service_error"

    def offline_detect_wake(self, audio_data: sr.AudioData) -> str | None:
        """Detect wake words offline using Neural VAD + OpenWakeWord + custom acoustic DTW + SAPI."""
        try:
            pcm = audio_data.get_raw_data(convert_rate=16000, convert_width=2)
        except Exception:  # noqa: BLE001
            return None

        vad = getattr(self, "_vad_gate", _VAD_GATE)
        if _is_oscillatory_pcm(pcm):
            ok_speech, _prob, _rs = vad.verify_utterance_speech(pcm)
            if not ok_speech:
                return None

        wake_words = get_wake_keywords()
        store = getattr(self, "_acoustic_wake", _ACOUSTIC_WAKE)
        _kw, custom_kind, _score = store.match(
            pcm, active_keywords=wake_words, vad_gate=vad, verify_full_vad=False
        )
        if custom_kind in ("exact", "with_command"):
            return custom_kind

        oww = getattr(self, "_oww_wake", _OWW_WAKE)
        if any("jarvis" in w.lower() for w in wake_words):
            oww_kind, _oww_score = oww.detect_jarvis(pcm, vad_gate=vad)
            if oww_kind in ("exact", "with_command"):
                return oww_kind

        kind, _conf = _OFFLINE_WAKE.classify(pcm, wake_words, mode="wake")
        return kind

    def offline_detect_barge_in(self, audio_data: sr.AudioData) -> str | None:
        """Detect 'stop'/'cancel' or wake-word barge-in offline during TTS playback."""
        try:
            pcm = audio_data.get_raw_data(convert_rate=16000, convert_width=2)
        except Exception:  # noqa: BLE001
            return None
        vad = getattr(self, "_vad_gate", _VAD_GATE)
        if _is_oscillatory_pcm(pcm):
            ok_speech, _prob, _rs = vad.verify_utterance_speech(pcm)
            if not ok_speech:
                return None
        kind, _conf = _OFFLINE_WAKE.classify(pcm, get_wake_keywords(), mode="barge_in")
        if kind:
            return kind
        store = getattr(self, "_acoustic_wake", _ACOUSTIC_WAKE)
        _kw, custom_kind, _score = store.match(
            pcm, active_keywords=get_wake_keywords(), vad_gate=vad, verify_full_vad=False
        )
        if custom_kind:
            return custom_kind
        return None

    def capture_barge_in_burst(
        self,
        stop_event: threading.Event,
        is_speaking_fn: Callable[[], bool],
    ) -> sr.AudioData | None:
        """Listen with speaker-echo guard while speaking for loud user interruptions."""
        if not self.has_microphone:
            return None
        with self._mic_lock:
            try:
                stream = self._ensure_stream()
                chunk_dur = stream.chunk_size / float(stream.sample_rate)
                pre_roll: deque[bytes] = deque(maxlen=max(4, int(0.32 / chunk_dur)))
                frames: list[bytes] = []
                loud_streak = 0
                triggered = False
                silence_seconds = 0.0
                speech_seconds = 0.0
                echo_guard = self.echo_guard_enabled
                playback_lvl = float(getattr(self, "_playback_level", 0.0))
                echo_boost = (playback_lvl * 220.0) if echo_guard else 0.0
                barge_threshold = max(
                    self._threshold * (3.0 if echo_guard else 2.6),
                    self._baseline_rms * 4.2,
                    220.0 + echo_boost,
                )
                req_streak = 4 if echo_guard else 3
                vad = getattr(self, "_vad_gate", _VAD_GATE)

                while not stop_event.is_set() and (triggered or is_speaking_fn()):
                    pcm = stream.read_chunk()
                    rms = _pcm_rms(pcm)
                    if not triggered:
                        pre_roll.append(pcm)
                        echo_boost = (float(getattr(self, "_playback_level", 0.0)) * 220.0) if echo_guard else 0.0
                        cur_thresh = max(barge_threshold, 220.0 + echo_boost)
                        chunk_ok = rms >= cur_thresh
                        if chunk_ok and echo_guard and _is_oscillatory_pcm(pcm):
                            pcm_16k = _resample_16k(pcm, stream.sample_rate)
                            chunk_ok, _ = vad.is_speech_chunk(
                                pcm_16k, baseline_rms=self._baseline_rms, min_rms_floor=cur_thresh * 0.9
                            )
                        if chunk_ok:
                            loud_streak += 1
                            if loud_streak >= req_streak:
                                triggered = True
                                frames.extend(pre_roll)
                                speech_seconds = len(frames) * chunk_dur
                                silence_seconds = 0.0
                        else:
                            loud_streak = 0
                    else:
                        frames.append(pcm)
                        speech_seconds += chunk_dur
                        if rms < barge_threshold * 0.65:
                            silence_seconds += chunk_dur
                        else:
                            silence_seconds = 0.0
                        if silence_seconds >= 0.38 or speech_seconds >= 1.8:
                            return sr.AudioData(b"".join(frames), stream.sample_rate, 2)
                return None
            except Exception:  # noqa: BLE001
                self._close_stream()
                return None

    def transcribe(self, audio_data: sr.AudioData) -> tuple[str | None, str | None]:
        """Transcribe AudioData using Google Speech Recognition."""
        candidates, err = self.transcribe_candidates(audio_data)
        if candidates:
            return candidates[0], None
        return None, err

    def listen_once(
        self,
        timeout: float = 5.0,
        phrase_time_limit: float = 10.0,
        calibrate_if_needed: bool = True,
    ) -> tuple[str | None, str | None]:
        """Capture and transcribe one active phrase (convenience wrapper)."""
        if calibrate_if_needed and not self._calibrated:
            self.calibrate_ambient_noise(duration=0.45)

        stop_dummy = threading.Event()
        interrupt_dummy = threading.Event()
        audio, err = self.capture_utterance(
            mode="active",
            stop_event=stop_dummy,
            interrupt_event=interrupt_dummy,
            wait_timeout=timeout,
            max_duration=phrase_time_limit,
        )
        if audio is None:
            return None, err
        return self.transcribe(audio)

    def stop_speaking(self) -> None:
        """Interrupt active TTS playback immediately."""
        self._stop_speaking_event.set()
        try:
            if pygame.mixer.get_init() and pygame.mixer.music.get_busy():
                pygame.mixer.music.stop()
        except pygame.error:
            pass

    @staticmethod
    async def _synthesize_mp3(
        text: str,
        output_path: str,
        voice: str,
        pitch: str,
        rate: str,
    ) -> None:
        kwargs: dict[str, str] = {"text": text, "voice": voice}
        if pitch and pitch not in ("+0Hz", "0Hz"):
            kwargs["pitch"] = pitch
        if rate and rate not in ("+0%", "0%"):
            kwargs["rate"] = rate
        communicate = edge_tts.Communicate(**kwargs)  # type: ignore[arg-type]
        await communicate.save(output_path)

    @classmethod
    def _synthesize_with_retry(
        cls,
        text: str,
        output_path: str,
        profile: dict[str, str],
        emotion: str = "",
    ) -> None:
        """Try primary expressive/pitched voice with emotion modulation and resilient backoff retries."""
        fallback = profile.get("fallback_voice") or profile["voice"]
        dp, dr = EMOTION_DELTAS.get(emotion, (0, 0))
        pitch_str = _shift_signed_value(profile["pitch"], dp, "Hz")
        rate_str = _shift_signed_value(profile["rate"], dr, "%")
        attempts: list[tuple[str, str, str]] = [
            (profile["voice"], pitch_str, rate_str),
            (fallback, pitch_str, rate_str),
            (fallback, "+0Hz", "+0%"),
            (VOICE_PROFILES[DEFAULT_VOICE_PROFILE]["voice"], "+0Hz", "+0%"),
        ]

        last_exc: Exception | None = None
        for idx, (v_name, v_pitch, v_rate) in enumerate(attempts):
            try:
                asyncio.run(cls._synthesize_mp3(text, output_path, v_name, v_pitch, v_rate))
                return
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if idx < len(attempts) - 1:
                    time.sleep(0.35 * (idx + 1))
        if last_exc is not None:
            raise last_exc

    @staticmethod
    def _synthesize_sapi_wav(
        text: str,
        output_wav_path: str,
        profile: dict[str, str],
        emotion: str = "",
    ) -> bool:
        """Synthesize offline speech to a WAV file via Windows System.Speech when Edge-TTS fails."""
        if sys.platform != "win32" or not text.strip():
            return False
        try:
            import clr  # type: ignore[import-not-found]

            speech_dll = r"C:\Windows\Microsoft.NET\assembly\GAC_MSIL\System.Speech\v4.0_4.0.0.0__31bf3856ad364e35\System.Speech.dll"
            clr.AddReference(speech_dll if os.path.exists(speech_dll) else "System.Speech")
            from System.Speech.Synthesis import SpeechSynthesizer, VoiceGender  # type: ignore[import-not-found]

            synth = SpeechSynthesizer()
            try:
                prof_id = str(profile.get("id", "teen_girl"))
                want_male = prof_id in ("boy", "cool_guy", "classic_jarvis")
                try:
                    synth.SelectVoiceByHints(
                        VoiceGender.Male if want_male else VoiceGender.Female
                    )
                except Exception:  # noqa: BLE001
                    pass
                synth.Rate = 1 if emotion == "excited" else (-1 if emotion == "sad" else 0)
                synth.SetOutputToWaveFile(output_wav_path)
                synth.Speak(text)
                synth.SetOutputToNull()
            finally:
                synth.Dispose()
            return os.path.isfile(output_wav_path) and os.path.getsize(output_wav_path) > 44
        except Exception:  # noqa: BLE001
            return False

    @classmethod
    def _synthesize_chunk_to_temp(
        cls,
        chunk: str,
        profile: dict[str, str],
        emotion: str,
    ) -> str:
        # Check bounded disk/memory cache for concise recurring phrases (<0.2ms vs ~2s Edge-TTS call).
        cache_key = ""
        if len(chunk) <= _TTS_CACHE_MAX_CHARS:
            dp, dr = EMOTION_DELTAS.get(emotion, (0, 0))
            pitch_str = _shift_signed_value(profile["pitch"], dp, "Hz")
            rate_str = _shift_signed_value(profile["rate"], dr, "%")
            cache_key = _tts_cache_key(chunk, profile["voice"], pitch_str, rate_str)
            cached = _get_cached_tts_path(cache_key)
            if cached is not None:
                return cached

        fd, path = tempfile.mkstemp(prefix="jarvis_tts_", suffix=".mp3")
        os.close(fd)
        try:
            cls._synthesize_with_retry(chunk, path, profile, emotion=emotion)
            if cache_key and os.path.isfile(path):
                try:
                    cached_stored = _store_cached_tts_bytes(cache_key, Path(path).read_bytes())
                    if cached_stored is not None:
                        cls._safe_remove_temp_file(path)
                        return cached_stored
                except OSError:
                    pass
            return path
        except Exception:
            cls._safe_remove_temp_file(path)
            raise

    def _synthesize_chunk_with_fallback(
        self,
        chunk: str,
        profile: dict[str, str],
        emotion: str,
    ) -> str:
        """Synthesize Edge-TTS MP3 first, falling back cleanly to offline Windows SAPI WAV."""
        try:
            path = self._synthesize_chunk_to_temp(chunk, profile, emotion)
            if getattr(self, "_tts_fallback_active", False):
                self._tts_fallback_active = False
                self._emit_health("tts_fallback", active=False)
            return path
        except Exception as edge_exc:  # noqa: BLE001
            fd, wav_path = tempfile.mkstemp(prefix="jarvis_tts_sapi_", suffix=".wav")
            os.close(fd)
            if self._synthesize_sapi_wav(chunk, wav_path, profile, emotion=emotion):
                if not getattr(self, "_tts_fallback_active", False):
                    self._tts_fallback_active = True
                    self._emit_health(
                        "tts_fallback",
                        active=True,
                        level="warn",
                        title="OFFLINE TTS FALLBACK",
                        message="Edge neural voices unreachable — using built-in Windows offline voice.",
                        action="dismiss",
                    )
                return wav_path
            self._safe_remove_temp_file(wav_path)
            raise edge_exc

    @staticmethod
    def _safe_remove_temp_file(path: str) -> None:
        if _is_tts_cache_path(path):
            return
        for _ in range(5):
            try:
                if os.path.exists(path):
                    os.remove(path)
                return
            except PermissionError:
                time.sleep(0.06)
            except OSError:
                return

    def _cancel_mixer_idle_quit(self) -> None:
        timer = getattr(self, "_mixer_idle_timer", None)
        if timer is not None:
            try:
                timer.cancel()
            except Exception:  # noqa: BLE001
                pass
            self._mixer_idle_timer = None

    def _schedule_mixer_idle_quit(self) -> None:
        self._cancel_mixer_idle_quit()
        try:
            idle_sec = float(os.getenv("JARVIS_MIXER_IDLE_SEC", str(_DEFAULT_MIXER_IDLE_SEC)) or _DEFAULT_MIXER_IDLE_SEC)
        except ValueError:
            idle_sec = _DEFAULT_MIXER_IDLE_SEC
        if idle_sec <= 0:
            try:
                if pygame.mixer.get_init():
                    pygame.mixer.music.stop()
                    pygame.mixer.music.unload()
                    pygame.mixer.quit()
            except pygame.error:
                pass
            return

        def _release_if_idle() -> None:
            lock = getattr(self, "_speak_lock", None)
            if lock is not None and not lock.acquire(blocking=False):
                return
            try:
                if not getattr(self, "_is_tts_playing", False) and pygame.mixer.get_init():
                    pygame.mixer.music.stop()
                    pygame.mixer.music.unload()
                    pygame.mixer.quit()
            except pygame.error:
                pass
            finally:
                if lock is not None:
                    lock.release()

        t = threading.Timer(idle_sec, _release_if_idle)
        t.daemon = True
        self._mixer_idle_timer = t
        t.start()

    def _play_mp3_file(
        self,
        mp3_path: str,
        on_audio_level: Callable[[float], None] | None = None,
        unload_after: bool = True,
    ) -> bool:
        """Play one synthesized MP3 chunk with synthetic waveform modulation. Returns False if stopped."""
        if self._stop_speaking_event.is_set():
            return False
        if not pygame.mixer.get_init():
            self._init_mixer()
        pygame.mixer.music.load(mp3_path)
        self._is_tts_playing = True
        pygame.mixer.music.play()

        start_time = time.monotonic()
        try:
            while pygame.mixer.music.get_busy() and not self._stop_speaking_event.is_set():
                elapsed = time.monotonic() - start_time
                envelope = max(
                    0.08,
                    min(
                        1.0,
                        0.45
                        + 0.25 * math.sin(elapsed * 13.0)
                        + 0.18 * math.sin(elapsed * 23.0 + 0.8)
                        + 0.12 * math.cos(elapsed * 7.0),
                    ),
                )
                self._playback_level = envelope
                if on_audio_level is not None:
                    on_audio_level(envelope)
                time.sleep(0.03)
        finally:
            self._playback_level = 0.0

        if self._stop_speaking_event.is_set():
            pygame.mixer.music.stop()
            return False
        if unload_after:
            try:
                pygame.mixer.music.unload()
            except pygame.error:
                pass
        return True

    def synthesize_mp3_bytes(
        self,
        text: str,
        voice_profile: str = "",
        emotion: str = "",
    ) -> bytes:
        """Synthesize clean Edge-TTS speech to MP3 bytes (used for phone LAN neural TTS relay)."""
        parsed_em, sanitized = extract_emotion_and_sanitize(text)
        eff_emotion = emotion or parsed_em
        clean = " ".join(_prepare_tts_chunks(sanitized))
        if not clean:
            return b""
        prof_id = (voice_profile or self._voice_profile or DEFAULT_VOICE_PROFILE).strip().lower()
        profile = VOICE_PROFILES.get(prof_id, VOICE_PROFILES[DEFAULT_VOICE_PROFILE])
        mp3_path = self._synthesize_chunk_to_temp(clean, profile, eff_emotion)
        try:
            return Path(mp3_path).read_bytes()
        finally:
            self._safe_remove_temp_file(mp3_path)

    def speak(
        self,
        text: str,
        on_audio_level: Callable[[float], None] | None = None,
    ) -> None:
        """Synthesize emoji-free speech via pipelined Edge-TTS chunks for minimal latency."""
        emotion, sanitized = extract_emotion_and_sanitize(text)
        chunks = _prepare_tts_chunks(sanitized)
        if not chunks or not self._audio_output_ready:
            return
        self.record_spoken_text(sanitized)

        profile = VOICE_PROFILES.get(self._voice_profile, VOICE_PROFILES[DEFAULT_VOICE_PROFILE])

        with self._speak_lock:
            self._cancel_mixer_idle_quit()
            self._stop_speaking_event.clear()
            self._is_tts_playing = True
            temp_paths: list[str] = []

            try:
                with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as pool:
                    futures = [
                        pool.submit(self._synthesize_chunk_with_fallback, chunk, profile, emotion)
                        for chunk in chunks
                    ]

                    for idx, fut in enumerate(futures):
                        if self._stop_speaking_event.is_set():
                            break
                        temp_path = fut.result()
                        temp_paths.append(temp_path)
                        if not self._play_mp3_file(
                            temp_path,
                            on_audio_level=on_audio_level,
                            unload_after=(idx < len(futures) - 1),
                        ):
                            break
            except Exception as exc:  # noqa: BLE001
                self._emit_status(f"Voice playback hit a snag: {exc}")
            finally:
                self._is_tts_playing = False
                self._playback_level = 0.0
                if self.echo_guard_enabled:
                    self._echo_cooldown_until = time.monotonic() + 0.50
                if on_audio_level is not None:
                    on_audio_level(0.0)
                try:
                    if pygame.mixer.get_init():
                        pygame.mixer.music.stop()
                        pygame.mixer.music.unload()
                except pygame.error:
                    pass
                # Keep mixer warm across rapid commands; auto-release after idle window for BT HFP mics.
                self._schedule_mixer_idle_quit()
                for path in temp_paths:
                    self._safe_remove_temp_file(path)

    @staticmethod
    def _pop_stream_sentences(buf: str, is_first_chunk: bool) -> tuple[list[str], str]:
        """Extract complete spoken sentences (or long opening clause) from streaming buffer."""
        ready: list[str] = []
        rest = buf
        while True:
            match = re.search(r"[.!?](?:\s+|$)", rest)
            if match:
                idx = match.end()
                cand = rest[:idx].strip()
                tail = rest[idx:]
                if len(cand) >= 14 or not ready:
                    ready.append(cand)
                    rest = tail
                    is_first_chunk = False
                    continue
            if is_first_chunk and not ready and len(rest) >= 26:
                clause_m = re.search(r"[,;:]\s+", rest[10:])
                if clause_m:
                    split_at = 10 + clause_m.end()
                    ready.append(rest[:split_at].strip())
                    rest = rest[split_at:]
                    is_first_chunk = False
                    continue
            break
        return ready, rest

    def speak_stream(
        self,
        text_chunks: Iterable[str],
        on_emotion: Callable[[str], None] | None = None,
        on_text_update: Callable[[str, str], None] | None = None,
        on_speaking_start: Callable[[], None] | None = None,
        on_audio_level: Callable[[float], None] | None = None,
        on_display_update: Callable[[str, str], None] | None = None,
    ) -> tuple[str, str]:
        """Consume streamed Gemini text tokens, synthesize completed sentences immediately, and speak."""
        profile = VOICE_PROFILES.get(self._voice_profile, VOICE_PROFILES[DEFAULT_VOICE_PROFILE])

        with self._speak_lock:
            self._cancel_mixer_idle_quit()
            self._stop_speaking_event.clear()
            raw_acc = ""
            tag_end_idx = 0
            emotion = ""
            emotion_resolved = False
            pending_raw_buf = ""
            submitted_any = False
            last_ui_push_mono = 0.0

            play_queue: queue.Queue[Any] = queue.Queue()
            temp_paths: list[str] = []
            temp_lock = threading.Lock()
            speaking_notified = False

            def _playback_worker() -> None:
                nonlocal speaking_notified
                while True:
                    fut = play_queue.get()
                    if fut is None:
                        break
                    if self._stop_speaking_event.is_set():
                        continue
                    try:
                        mp3_path = fut.result()
                    except Exception:  # noqa: BLE001
                        continue
                    with temp_lock:
                        temp_paths.append(mp3_path)
                    if self._stop_speaking_event.is_set():
                        continue
                    if not speaking_notified:
                        speaking_notified = True
                        if on_speaking_start is not None:
                            on_speaking_start()
                    if not self._play_mp3_file(mp3_path, on_audio_level=on_audio_level, unload_after=True):
                        break

            try:
                with ThreadPoolExecutor(max_workers=3, thread_name_prefix="jarvis-stream-tts") as synth_pool:
                    player_thread = (
                        threading.Thread(target=_playback_worker, daemon=True)
                        if self._audio_output_ready
                        else None
                    )
                    if player_thread is not None:
                        player_thread.start()

                    for delta in text_chunks:
                        if self._stop_speaking_event.is_set():
                            break
                        if not delta:
                            continue
                        raw_acc += delta

                        if not emotion_resolved:
                            lead_ws = len(raw_acc) - len(raw_acc.lstrip())
                            stripped = raw_acc[lead_ws:]
                            if stripped.startswith("["):
                                m = EMOTION_TAG_PATTERN.match(stripped)
                                if m:
                                    emotion = m.group(1).lower()
                                    emotion_resolved = True
                                    tag_end_idx = lead_ws + m.end()
                                    pending_raw_buf = raw_acc[tag_end_idx:]
                                    if on_emotion is not None:
                                        on_emotion(emotion)
                                elif "]" in stripped and stripped.index("]") < 28:
                                    close_idx = stripped.index("]")
                                    inside = stripped[1:close_idx].lower()
                                    for known in ("happy", "sad", "caring", "excited", "neutral"):
                                        if known in inside:
                                            emotion = known
                                            break
                                    emotion_resolved = True
                                    tag_end_idx = lead_ws + close_idx + 1
                                    pending_raw_buf = raw_acc[tag_end_idx:]
                                    if emotion and on_emotion is not None:
                                        on_emotion(emotion)
                                elif "]" not in stripped and len(stripped) < 32:
                                    continue
                                else:
                                    emotion_resolved = True
                                    pending_raw_buf = raw_acc
                            elif len(stripped) >= 2:
                                emotion_resolved = True
                                pending_raw_buf = raw_acc
                        else:
                            pending_raw_buf += delta

                        if not emotion_resolved:
                            continue

                        now_mono = time.monotonic()
                        if last_ui_push_mono == 0.0 or (now_mono - last_ui_push_mono) >= 0.04:
                            last_ui_push_mono = now_mono
                            if on_text_update is not None:
                                _, sanitized_full = extract_emotion_and_sanitize(raw_acc)
                                if sanitized_full:
                                    on_text_update(emotion, sanitized_full)
                            if on_display_update is not None:
                                _, display_full = extract_emotion_for_display(raw_acc)
                                if display_full:
                                    on_display_update(emotion, display_full)

                        if self._audio_output_ready and pending_raw_buf:
                            raw_sentences, pending_raw_buf = self._pop_stream_sentences(
                                pending_raw_buf, is_first_chunk=(not submitted_any)
                            )
                            for raw_sent in raw_sentences:
                                _, clean_sent = extract_emotion_and_sanitize(raw_sent)
                                for part in _prepare_tts_chunks(clean_sent):
                                    self.record_spoken_text(part)
                                    submitted_any = True
                                    play_queue.put(
                                        synth_pool.submit(
                                            self._synthesize_chunk_with_fallback, part, profile, emotion
                                        )
                                    )

                    em_final, final_clean = extract_emotion_and_sanitize(raw_acc)
                    em_disp, final_display = extract_emotion_for_display(raw_acc)
                    if em_final or em_disp:
                        emotion = em_final or em_disp
                    if final_clean:
                        self.record_spoken_text(final_clean)
                    if not emotion_resolved:
                        pending_raw_buf = raw_acc[tag_end_idx:] if tag_end_idx else raw_acc
                    if final_clean and on_text_update is not None:
                        on_text_update(emotion, final_clean)
                    if final_display and on_display_update is not None:
                        on_display_update(emotion, final_display)

                    if self._audio_output_ready and not self._stop_speaking_event.is_set():
                        _, tail_clean = extract_emotion_and_sanitize(pending_raw_buf)
                        if tail_clean:
                            for part in _prepare_tts_chunks(tail_clean):
                                self.record_spoken_text(part)
                                play_queue.put(
                                    synth_pool.submit(
                                        self._synthesize_chunk_with_fallback, part, profile, emotion
                                    )
                                )

                    if player_thread is not None:
                        play_queue.put(None)
                        player_thread.join()

                    return emotion, final_clean
            except Exception as exc:  # noqa: BLE001
                self._emit_status(f"Streaming playback hit a snag: {exc}")
            finally:
                self._is_tts_playing = False
                self._playback_level = 0.0
                if self.echo_guard_enabled:
                    self._echo_cooldown_until = time.monotonic() + 0.50
                if on_audio_level is not None:
                    on_audio_level(0.0)
                try:
                    if pygame.mixer.get_init():
                        pygame.mixer.music.stop()
                        pygame.mixer.music.unload()
                except pygame.error:
                    pass
                self._schedule_mixer_idle_quit()
                with temp_lock:
                    for path in temp_paths:
                        self._safe_remove_temp_file(path)

            _, final_clean = extract_emotion_and_sanitize(raw_acc)
            return emotion, final_clean

    def cleanup(self) -> None:
        """Release microphone stream and pygame audio resources cleanly on shutdown."""
        self._cancel_mixer_idle_quit()
        self.stop_speaking()
        _join_warmup_threads(timeout=2.5)
        with self._mic_lock:
            self._close_stream()
        try:
            if pygame.mixer.get_init():
                pygame.mixer.music.unload()
                pygame.mixer.quit()
        except pygame.error:
            pass
