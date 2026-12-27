"""Neural VAD (WebRTC + Silero ONNX), OpenWakeWord, and custom 3-sample acoustic wake engine."""

from __future__ import annotations

import array
from datetime import datetime
import json
import math
from pathlib import Path
import threading
from typing import Any

from app_paths import data_path

try:
    import numpy as np  # type: ignore[import-untyped]
except ImportError:
    np = None  # type: ignore[assignment]

try:
    import webrtcvad  # type: ignore[import-untyped]
except ImportError:
    webrtcvad = None  # type: ignore[assignment]

try:
    import openwakeword  # type: ignore[import-untyped]
    from openwakeword.model import Model as _OwwModel  # type: ignore[import-untyped]
    from openwakeword.vad import VAD as _OwwSileroVad  # type: ignore[import-untyped]
except ImportError:
    openwakeword = None  # type: ignore[assignment]
    _OwwModel = None  # type: ignore[assignment]
    _OwwSileroVad = None  # type: ignore[assignment]

SAMPLE_RATE = 16000
WEBRTC_FRAME_SAMPLES = 320  # 20 ms at 16 kHz
WEBRTC_FRAME_BYTES = WEBRTC_FRAME_SAMPLES * 2
SILERO_FRAME_SAMPLES = 480  # 30 ms at 16 kHz


def _pcm_to_float32_list(pcm_16k: bytes) -> list[float]:
    arr = array.array("h")
    usable = len(pcm_16k) - (len(pcm_16k) % 2)
    arr.frombytes(pcm_16k[:usable])
    if not arr:
        return []
    return [s / 32768.0 for s in arr]


def _pcm_rms(pcm_16k: bytes) -> float:
    if not pcm_16k:
        return 0.0
    if np is not None:
        usable = len(pcm_16k) - (len(pcm_16k) % 2)
        if usable <= 0:
            return 0.0
        samples = np.frombuffer(pcm_16k[:usable], dtype=np.int16).astype(np.float32)
        return float(np.sqrt(np.mean(samples * samples)))
    arr = array.array("h")
    arr.frombytes(pcm_16k[: len(pcm_16k) - (len(pcm_16k) % 2)])
    if not arr:
        return 0.0
    return math.sqrt(sum(s * s for s in arr) / len(arr))


def _mel_filterbank_matrix(
    sr: int = SAMPLE_RATE,
    n_fft: int = 512,
    n_mels: int = 26,
    fmin: float = 80.0,
    fmax: float = 7600.0,
) -> Any:
    """Construct Mel triangular filterbank matrix purely in NumPy."""
    assert np is not None

    def _hz_to_mel(hz: float) -> float:
        return 2595.0 * math.log10(1.0 + hz / 700.0)

    def _mel_to_hz(mel: float) -> float:
        return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)

    mel_pts = np.linspace(_hz_to_mel(fmin), _hz_to_mel(fmax), n_mels + 2)
    hz_pts = np.array([_mel_to_hz(float(m)) for m in mel_pts], dtype=np.float32)
    bins = np.floor((n_fft + 1) * hz_pts / sr).astype(np.int32)
    fbank = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        left = int(bins[m - 1])
        center = max(left + 1, int(bins[m]))
        right = max(center + 1, int(bins[m + 1]))
        for k in range(left, min(center, fbank.shape[1])):
            fbank[m - 1, k] = (k - left) / float(center - left)
        for k in range(center, min(right, fbank.shape[1])):
            fbank[m - 1, k] = (right - k) / float(right - center)
    return fbank


_MEL_BANK: Any = None
_DCT_MAT: Any = None


def _get_mfcc_Basis() -> tuple[Any, Any]:
    global _MEL_BANK, _DCT_MAT
    assert np is not None
    if _MEL_BANK is None:
        _MEL_BANK = _mel_filterbank_matrix()
    if _DCT_MAT is None:
        n_mels = 26
        n_ceps = 13
        k = np.arange(1, n_ceps + 1, dtype=np.float32)[:, None]
        n = np.arange(n_mels, dtype=np.float32)[None, :]
        _DCT_MAT = np.cos(math.pi * k * (n + 0.5) / n_mels) * math.sqrt(2.0 / n_mels)
    return _MEL_BANK, _DCT_MAT


def trim_silence_pcm(pcm_16k: bytes, min_keep_sec: float = 0.25) -> bytes:
    """Trim leading and trailing low-energy silence from 16 kHz mono PCM cleanly."""
    usable = len(pcm_16k) - (len(pcm_16k) % 2)
    if usable < 640:
        return pcm_16k[:usable]
    if np is None:
        return pcm_16k[:usable]
    samples = np.frombuffer(pcm_16k[:usable], dtype=np.int16).astype(np.float32)
    frame_len = 160  # 10 ms
    n_frames = len(samples) // frame_len
    if n_frames < 5:
        return pcm_16k[:usable]
    framed = samples[: n_frames * frame_len].reshape(n_frames, frame_len)
    rms = np.sqrt(np.mean(framed * framed, axis=1))
    peak = float(np.max(rms))
    if peak <= 1e-3:
        return b""
    gate = max(65.0, peak * 0.14)
    active = np.where(rms >= gate)[0]
    if len(active) == 0:
        return pcm_16k[:usable]
    pad = 4  # 40ms edge pad
    start = max(0, int(active[0]) - pad) * frame_len
    end = min(n_frames, int(active[-1]) + 1 + pad) * frame_len
    trimmed = pcm_16k[start * 2 : end * 2]
    if len(trimmed) < int(SAMPLE_RATE * min_keep_sec) * 2:
        return pcm_16k[:usable]
    return trimmed


def _cmvn(feats: Any) -> Any:
    """Apply utterance/window-level Cepstral Mean & Variance Normalization."""
    mean = np.mean(feats, axis=0, keepdims=True)
    std = np.maximum(1e-4, np.std(feats, axis=0, keepdims=True))
    return ((feats - mean) / std).astype(np.float32)


def extract_raw_mfcc_features(pcm_16k: bytes, trim: bool = True) -> Any:
    """Extract raw 26-dim (13 MFCC + 13 delta) features at 100 Hz frame rate."""
    if np is None or not pcm_16k:
        return None
    raw = trim_silence_pcm(pcm_16k) if trim else pcm_16k
    usable = len(raw) - (len(raw) % 2)
    if usable < 1600:
        return None
    sig = np.frombuffer(raw[:usable], dtype=np.int16).astype(np.float32)
    max_abs = float(np.max(np.abs(sig)))
    if max_abs < 30.0:
        return None
    sig = sig / max_abs
    # Pre-emphasis
    emph = np.empty_like(sig)
    emph[0] = sig[0]
    emph[1:] = sig[1:] - 0.97 * sig[:-1]

    win_len = 400  # 25 ms
    hop = 160      # 10 ms
    if len(emph) < win_len:
        return None
    n_frames = 1 + (len(emph) - win_len) // hop
    idx = np.arange(win_len)[None, :] + np.arange(n_frames)[:, None] * hop
    frames = emph[idx] * np.hamming(win_len).astype(np.float32)[None, :]
    spec = np.fft.rfft(frames, n=512, axis=1)
    power = (spec.real ** 2 + spec.imag ** 2) / 512.0

    mel_bank, dct_mat = _get_mfcc_Basis()
    mel_e = np.log(np.maximum(1e-6, power @ mel_bank.T))
    mfcc = mel_e @ dct_mat.T  # (T, 13)

    # First-order temporal delta
    padded = np.pad(mfcc, ((1, 1), (0, 0)), mode="edge")
    delta = (padded[2:] - padded[:-2]) * 0.5
    return np.concatenate([mfcc, delta], axis=1).astype(np.float32)


def extract_mfcc_features(pcm_16k: bytes, trim: bool = True) -> Any:
    """Extract CMVN-normalized 26-dim (13 MFCC + 13 delta) features at 100 Hz frame rate."""
    feats = extract_raw_mfcc_features(pcm_16k, trim=trim)
    if feats is None:
        return None
    return _cmvn(feats)


def _dtw_aligned_distance(tmpl_normed: Any, seg_raw: Any) -> tuple[float, int]:
    """Run DTW between CMVN template (T,D) and locally CMVN-normalized window (Q,D)."""
    seg = _cmvn(seg_raw)
    t_len, q_len = int(tmpl_normed.shape[0]), int(seg.shape[0])
    if t_len < 8 or q_len < max(8, int(t_len * 0.55)):
        return 999.0, 0

    t_u = tmpl_normed / np.maximum(1e-5, np.linalg.norm(tmpl_normed, axis=1, keepdims=True))
    q_u = seg / np.maximum(1e-5, np.linalg.norm(seg, axis=1, keepdims=True))
    cos_sim = np.clip(t_u @ q_u.T, -1.0, 1.0)
    dist_mat = np.sqrt(np.maximum(0.0, 2.0 - 2.0 * cos_sim)).astype(np.float32)

    dp = np.full((t_len, q_len), 1e9, dtype=np.float32)
    dp[0, : min(q_len, 18)] = np.minimum.accumulate(dist_mat[0, : min(q_len, 18)])
    inf_col = np.full((1,), 1e9, dtype=np.float32)
    for i in range(1, t_len):
        prev_up = dp[i - 1]
        prev_diag = np.concatenate([inf_col, dp[i - 1, :-1]])
        if q_len >= 3:
            # 2-frame query hop pays intermediate frame dist_mat[i, j-1] so path cost is never artificially shrunk.
            prev_skip = np.concatenate([inf_col, inf_col, dp[i - 1, :-2] + dist_mat[i, 1:-1]])
            best_prev = np.minimum(prev_up, np.minimum(prev_diag, prev_skip))
        else:
            best_prev = np.minimum(prev_up, prev_diag)
        dp[i] = dist_mat[i] + best_prev

    min_end = max(0, int(t_len * 0.55) - 1)
    row = dp[t_len - 1, min_end:]
    if len(row) == 0:
        return 999.0, 0
    best_rel = int(np.argmin(row))
    best_end = min_end + best_rel
    norm_dist = float(dp[t_len - 1, best_end]) / float(t_len)
    return norm_dist, best_end


def subsequence_dtw_distance(tmpl: Any, query_raw: Any) -> tuple[float, int]:
    """Match template (T,D) against prefix windows of raw MFCC query so trailing words never shift CMVN."""
    if np is None or tmpl is None or query_raw is None:
        return 999.0, 0
    t_len, q_len = int(tmpl.shape[0]), int(query_raw.shape[0])
    if t_len < 8 or q_len < max(8, int(t_len * 0.55)):
        return 999.0, 0

    if q_len <= int(t_len * 1.45):
        return _dtw_aligned_distance(tmpl, query_raw)

    best_dist = 999.0
    best_end = int(t_len)
    # Test clean local windows covering leading wake-word spans (without downstream command words diluting CMVN).
    for start in (0, 8, 18):
        if start >= q_len - int(t_len * 0.6):
            break
        for mult in (0.95, 1.22):
            end = min(q_len, start + max(10, int(round(t_len * mult))))
            if end - start < max(8, int(t_len * 0.6)):
                continue
            d, rel_end = _dtw_aligned_distance(tmpl, query_raw[start:end])
            if d < best_dist:
                best_dist = d
                best_end = start + rel_end
    return best_dist, best_end


class NeuralSpeechVadGate:
    """Three-stage VAD filtering non-speech clicks, music, and fan/AC hum."""

    def __init__(self, aggressiveness: int = 3) -> None:
        self._aggressiveness = max(0, min(3, int(aggressiveness)))
        self._lock = threading.Lock()
        self._webrtc = None
        if webrtcvad is not None:
            try:
                self._webrtc = webrtcvad.Vad(self._aggressiveness)
            except Exception:  # noqa: BLE001
                self._webrtc = None
        self._silero: Any = None
        self._silero_probed = False

    def _ensure_silero_locked(self) -> Any:
        if self._silero_probed:
            return self._silero
        self._silero_probed = True
        if _OwwSileroVad is None or openwakeword is None or np is None:
            return None
        try:
            model_path = Path(openwakeword.__file__).resolve().parent / "resources" / "models" / "silero_vad.onnx"
            if model_path.is_file():
                self._silero = _OwwSileroVad(model_path=str(model_path), n_threads=1)
        except Exception:  # noqa: BLE001
            self._silero = None
        return self._silero

    @staticmethod
    def _spectral_speech_score(pcm_16k: bytes) -> float:
        """Compute [0..1] human speech spectral band (280–3500 Hz) + ZCR score."""
        usable = len(pcm_16k) - (len(pcm_16k) % 2)
        if usable < 320:
            return 0.0
        if np is None:
            arr = array.array("h")
            arr.frombytes(pcm_16k[:usable])
            n = len(arr)
            zc = sum(1 for i in range(1, n) if (arr[i] >= 0) != (arr[i - 1] >= 0))
            zcr = zc / float(max(1, n - 1))
            return 0.8 if 0.02 <= zcr <= 0.35 else 0.25

        sig = np.frombuffer(pcm_16k[:usable], dtype=np.int16).astype(np.float32)
        n = len(sig)
        spec = np.fft.rfft(sig * np.hanning(n).astype(np.float32))
        power = spec.real ** 2 + spec.imag ** 2
        total = float(np.sum(power)) + 1e-6
        freqs = np.fft.rfftfreq(n, d=1.0 / SAMPLE_RATE)
        speech_mask = (freqs >= 260.0) & (freqs <= 3600.0)
        low_rumble_mask = (freqs > 20.0) & (freqs < 200.0)
        speech_ratio = float(np.sum(power[speech_mask])) / total
        rumble_ratio = float(np.sum(power[low_rumble_mask])) / total
        zc = int(np.sum((sig[1:] >= 0) != (sig[:-1] >= 0)))
        zcr = zc / float(max(1, n - 1))
        zcr_ok = 1.0 if 0.015 <= zcr <= 0.38 else 0.35
        score = max(0.0, min(1.0, (speech_ratio * 1.15 - rumble_ratio * 0.45) * zcr_ok))
        return score

    def is_speech_chunk(
        self,
        pcm_16k: bytes,
        baseline_rms: float = 20.0,
        min_rms_floor: float = 55.0,
    ) -> tuple[bool, float]:
        """Classify a real-time microphone chunk (~64ms) in <1ms using WebRTC VAD + spectral gate."""
        rms = _pcm_rms(pcm_16k)
        if rms < max(min_rms_floor, baseline_rms * 1.55):
            return False, 0.0

        webrtc_ratio = -1.0
        if self._webrtc is not None and len(pcm_16k) >= WEBRTC_FRAME_BYTES:
            voiced = 0
            total = 0
            usable_end = len(pcm_16k) - (len(pcm_16k) % WEBRTC_FRAME_BYTES)
            for off in range(0, usable_end, WEBRTC_FRAME_BYTES):
                sub = pcm_16k[off : off + WEBRTC_FRAME_BYTES]
                total += 1
                try:
                    if self._webrtc.is_speech(sub, SAMPLE_RATE):
                        voiced += 1
                except Exception:  # noqa: BLE001
                    pass
            if total > 0:
                webrtc_ratio = voiced / float(total)

        spec_score = self._spectral_speech_score(pcm_16k)
        if webrtc_ratio >= 0.0:
            if webrtc_ratio == 0.0 and spec_score < 0.60:
                return False, spec_score * 0.25
            combined = 0.72 * webrtc_ratio + 0.28 * spec_score
            return (webrtc_ratio >= 0.34 or (webrtc_ratio > 0.0 and spec_score >= 0.50)), combined

        return spec_score >= 0.42, spec_score

    def verify_utterance_speech(self, pcm_16k: bytes) -> tuple[bool, float, str]:
        """Verify an entire recorded utterance contains real human speech via Silero ONNX + WebRTC."""
        usable = len(pcm_16k) - (len(pcm_16k) % 2)
        if usable < 4800:  # <150ms
            return False, 0.0, "too_short"
        rms = _pcm_rms(pcm_16k[:usable])
        if rms < 70.0:
            return False, 0.0, "silence"

        # 1) WebRTC frame density across utterance
        webrtc_voiced = 0
        webrtc_total = 0
        if self._webrtc is not None:
            for off in range(0, usable - (usable % WEBRTC_FRAME_BYTES), WEBRTC_FRAME_BYTES):
                webrtc_total += 1
                try:
                    if self._webrtc.is_speech(pcm_16k[off : off + WEBRTC_FRAME_BYTES], SAMPLE_RATE):
                        webrtc_voiced += 1
                except Exception:  # noqa: BLE001
                    pass
        webrtc_ratio = (webrtc_voiced / float(webrtc_total)) if webrtc_total > 0 else 1.0

        # 2) Silero ONNX probability across 30ms frames
        silero_peak = -1.0
        silero_mean_top = -1.0
        with self._lock:
            silero = self._ensure_silero_locked()
            if silero is not None and np is not None:
                try:
                    samples = np.frombuffer(pcm_16k[:usable], dtype=np.int16)
                    rem = len(samples) % SILERO_FRAME_SAMPLES
                    if rem:
                        samples = np.pad(samples, (0, SILERO_FRAME_SAMPLES - rem))
                    silero.reset_states()
                    probs: list[float] = []
                    for off in range(0, len(samples), SILERO_FRAME_SAMPLES):
                        chunk = samples[off : off + SILERO_FRAME_SAMPLES]
                        p = float(silero.predict(chunk, frame_size=SILERO_FRAME_SAMPLES))
                        probs.append(p)
                    if probs:
                        silero_peak = max(probs)
                        top_k = sorted(probs, reverse=True)[: max(1, min(6, len(probs)))]
                        silero_mean_top = sum(top_k) / float(len(top_k))
                except Exception:  # noqa: BLE001
                    silero_peak = -1.0

        if silero_peak >= 0.0:
            if silero_peak < 0.34 or (silero_mean_top < 0.22 and webrtc_voiced < 4):
                return False, silero_peak, "non_speech_noise"
            if webrtc_total > 0 and webrtc_voiced < 3 and silero_peak < 0.65:
                return False, silero_peak, "transient_click"
            return True, silero_peak, "silero_ok"

        if webrtc_total > 0 and (webrtc_voiced < 3 or webrtc_ratio < 0.14):
            return False, webrtc_ratio, "webrtc_non_speech"

        spec = self._spectral_speech_score(pcm_16k[:usable])
        return spec >= 0.32, spec, ("spectral_ok" if spec >= 0.32 else "spectral_noise")


class CustomAcousticWakeStore:
    """Stores and matches user-trained 3-sample custom wake-word acoustic templates."""

    def __init__(self, store_path: str | Path | None = None) -> None:
        self._path = Path(store_path) if store_path else data_path("wake_templates.json")
        self._lock = threading.Lock()
        self._templates: dict[str, list[dict[str, Any]]] = {}
        self._load_locked()

    def _load_locked(self) -> None:
        try:
            if self._path.is_file():
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                kws = raw.get("keywords", {}) if isinstance(raw, dict) else {}
                if isinstance(kws, dict):
                    loaded: dict[str, list[dict[str, Any]]] = {}
                    for k, entries in kws.items():
                        norm_k = str(k).strip().lower()
                        if norm_k and isinstance(entries, list):
                            loaded[norm_k] = [e for e in entries if isinstance(e, dict) and e.get("mfcc")]
                    self._templates = loaded
        except Exception:  # noqa: BLE001
            self._templates = {}

    def _save_locked(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"version": 1, "keywords": self._templates}
            self._path.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def get_summary(self) -> dict[str, int]:
        """Return {keyword: sample_count} for all locally trained wake words."""
        with self._lock:
            return {k: len(v) for k, v in self._templates.items() if v}

    def clear_keyword(self, keyword: str = "") -> dict[str, int]:
        norm = (keyword or "").strip().lower()
        with self._lock:
            if not norm or norm == "all":
                self._templates.clear()
            else:
                self._templates.pop(norm, None)
            self._save_locked()
            return {k: len(v) for k, v in self._templates.items() if v}

    def add_sample(self, keyword: str, pcm_16k: bytes) -> tuple[bool, int, str]:
        """Extract MFCC+delta acoustic template from a spoken sample and store up to 5 samples."""
        norm = " ".join((keyword or "").strip().lower().split())
        if not norm:
            return False, 0, "Wake keyword cannot be empty."
        feats = extract_mfcc_features(pcm_16k, trim=True)
        if feats is None or feats.shape[0] < 14:
            return False, 0, "Sample was too quiet or too short — please speak clearly."
        dur_sec = round(feats.shape[0] * 0.01, 2)
        if dur_sec > 2.4:
            return False, 0, "Please say only the wake word cleanly during training."

        entry = {
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "duration_sec": dur_sec,
            "mfcc": [[round(float(x), 4) for x in row] for row in feats],
        }
        with self._lock:
            items = list(self._templates.get(norm, []))
            items.append(entry)
            self._templates[norm] = items[-5:]
            self._save_locked()
            count = len(self._templates[norm])
        return True, count, f"Recorded sample {count} for '{norm}'."

    def match(
        self,
        pcm_16k: bytes,
        active_keywords: list[str] | None = None,
        vad_gate: NeuralSpeechVadGate | None = None,
        verify_full_vad: bool = True,
    ) -> tuple[str | None, str | None, float]:
        """Match an incoming utterance against trained custom wake templates offline."""
        if np is None:
            return None, None, 0.0
        allowed = {w.strip().lower() for w in (active_keywords or []) if w.strip()}
        with self._lock:
            candidates = [
                (kw, list(entries))
                for kw, entries in self._templates.items()
                if entries and (not allowed or kw in allowed)
            ]
        if not candidates:
            return None, None, 0.0
        if verify_full_vad and vad_gate is not None:
            ok_v, _sc, _rs = vad_gate.verify_utterance_speech(pcm_16k)
            if not ok_v:
                return None, None, 0.0
        query_raw = trim_silence_pcm(pcm_16k)
        q_feats = extract_raw_mfcc_features(query_raw, trim=False)
        if q_feats is None or q_feats.shape[0] < 14:
            return None, None, 0.0

        best_kw: str | None = None
        best_dist = 999.0
        best_end = 0
        for kw, entries in candidates:
            dists: list[tuple[float, int]] = []
            for entry in entries:
                tmpl = np.array(entry["mfcc"], dtype=np.float32)
                d, end_f = subsequence_dtw_distance(tmpl, q_feats)
                dists.append((d, end_f))
            if not dists:
                continue
            dists.sort(key=lambda pair: pair[0])
            top_d = dists[0][0]
            # Require either tight top match or consistent median across 2+ templates.
            med_d = dists[min(len(dists) - 1, 1)][0]
            agg = 0.65 * top_d + 0.35 * med_d if len(dists) >= 2 else top_d
            if agg < best_dist:
                best_dist = agg
                best_kw = kw
                best_end = dists[0][1]

        # Normalized CMVN-cosine DTW <= 0.72 matches same speaker saying custom wake word cleanly.
        if best_kw is None or best_dist > 0.72:
            return None, None, max(0.0, 1.0 - min(1.0, best_dist))

        end_byte = min(len(query_raw), (best_end * 160 + 400) * 2)
        tail = query_raw[end_byte:]
        has_cmd = False
        if len(tail) >= int(SAMPLE_RATE * 0.28) * 2:
            if vad_gate is not None:
                ok_tail, _sc, _rs = vad_gate.verify_utterance_speech(tail)
                has_cmd = ok_tail
            elif _pcm_rms(tail) >= 110.0:
                has_cmd = True
        score = max(0.0, min(1.0, 1.0 - best_dist / 1.4))
        return best_kw, ("with_command" if has_cmd else "exact"), score


class NeuralOpenWakeWordDetector:
    """Offline neural ONNX wake detector (hey_jarvis_v0.1) via OpenWakeWord + ONNX Runtime."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model: Any = None
        self._ready = False
        self._attempted = False

    def _ensure_loaded_locked(self) -> bool:
        if self._attempted:
            return self._ready
        self._attempted = True
        if _OwwModel is None or openwakeword is None or np is None:
            return False
        try:
            mdir = Path(openwakeword.__file__).resolve().parent / "resources" / "models"
            hey_onnx = mdir / "hey_jarvis_v0.1.onnx"
            mel_onnx = mdir / "melspectrogram.onnx"
            emb_onnx = mdir / "embedding_model.onnx"
            if not (hey_onnx.is_file() and mel_onnx.is_file() and emb_onnx.is_file()):
                return False
            self._model = _OwwModel(
                wakeword_models=[str(hey_onnx)],
                inference_framework="onnx",
                vad_threshold=0.0,
            )
            self._ready = True
        except Exception:  # noqa: BLE001
            self._model = None
            self._ready = False
        return self._ready

    def warm_up(self) -> None:
        with self._lock:
            self._ensure_loaded_locked()

    def detect_jarvis(
        self,
        pcm_16k: bytes,
        vad_gate: NeuralSpeechVadGate | None = None,
    ) -> tuple[str | None, float]:
        """Run OpenWakeWord ONNX inference over one trimmed 16 kHz PCM utterance."""
        if np is None or not pcm_16k:
            return None, 0.0
        usable = len(pcm_16k) - (len(pcm_16k) % 2)
        if usable < 6400:
            return None, 0.0

        with self._lock:
            if not self._ensure_loaded_locked() or self._model is None:
                return None, 0.0
            try:
                self._model.reset()
                samples = np.frombuffer(pcm_16k[:usable], dtype=np.int16)
                # Flush OpenWakeWord's random-noise reset feature buffer with clean silence before onset.
                lead_samples = int(SAMPLE_RATE * 0.80)  # 10x 80ms frames
                tail_samples = int(SAMPLE_RATE * 0.48)  # 480ms tail flush through CNN
                padded = np.concatenate([
                    np.zeros(lead_samples, dtype=np.int16),
                    samples,
                    np.zeros(tail_samples, dtype=np.int16),
                ])
                hop = 1280  # 80ms per OpenWakeWord frame
                peak_score = 0.0
                peak_sample = 0
                for off in range(0, len(padded) - (len(padded) % hop), hop):
                    preds = self._model.predict(padded[off : off + hop])
                    score = max((float(v) for v in preds.values()), default=0.0)
                    if score > peak_score:
                        peak_score = score
                        peak_sample = max(0, (off + hop) - lead_samples)

                if peak_score < 0.30:
                    return None, peak_score

                tail_start = min(len(samples), peak_sample) * 2
                tail_pcm = pcm_16k[tail_start:usable]
                has_cmd = False
                if len(tail_pcm) >= int(SAMPLE_RATE * 0.30) * 2:
                    if vad_gate is not None:
                        ok_tail, _sc, _rs = vad_gate.verify_utterance_speech(tail_pcm)
                        has_cmd = ok_tail
                    elif _pcm_rms(tail_pcm) >= 110.0:
                        has_cmd = True
                return ("with_command" if has_cmd else "exact"), peak_score
            except Exception:  # noqa: BLE001
                return None, 0.0
