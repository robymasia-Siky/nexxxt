from __future__ import annotations

import io
import os
import re
import threading
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

MODEL_FILENAME = "kokoro-v1.0.int8.onnx"
VOICES_FILENAME = "voices-v1.0.bin"
BASE_DOWNLOAD_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"

LOCAL_VOICES: dict[str, dict[str, str]] = {
    "kokoro:if_sara": {"voice": "if_sara", "lang": "it", "label": "Sara Locale (IT, femminile calda e sensuale)"},
    "kokoro:im_nicola": {"voice": "im_nicola", "lang": "it", "label": "Nicola Locale (IT, maschile naturale)"},
    "kokoro:af_heart": {"voice": "af_heart", "lang": "en-us", "label": "Heart Locale (EN-US, femminile calda)"},
    "kokoro:af_bella": {"voice": "af_bella", "lang": "en-us", "label": "Bella Locale (EN-US, femminile espressiva)"},
    "kokoro:bf_emma": {"voice": "bf_emma", "lang": "en-gb", "label": "Emma Locale (EN-GB, femminile chiara)"},
    "kokoro:bm_george": {"voice": "bm_george", "lang": "en-gb", "label": "George Locale (EN-GB, stile Jarvis)"},
}

_KOKORO_LOCK = threading.Lock()
_KOKORO_INSTANCE: Any = None


def _tts_models_dir() -> Path:
    env_dir = os.getenv("NEXXXT_TTS_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return Path(__file__).resolve().parent.parent / "models" / "tts"


def ensure_kokoro_models(models_dir: Path | None = None) -> tuple[Path, Path]:
    """Ensure local Kokoro ONNX model and voice pack exist on disk."""
    target_dir = models_dir or _tts_models_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    model_path = target_dir / MODEL_FILENAME
    voices_path = target_dir / VOICES_FILENAME

    for fname, dest in ((MODEL_FILENAME, model_path), (VOICES_FILENAME, voices_path)):
        if not dest.exists() or dest.stat().st_size < 1024:
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            urllib.request.urlretrieve(f"{BASE_DOWNLOAD_URL}/{fname}", tmp)
            tmp.replace(dest)
    return model_path, voices_path


def _get_kokoro() -> Any:
    global _KOKORO_INSTANCE
    if _KOKORO_INSTANCE is not None:
        return _KOKORO_INSTANCE
    with _KOKORO_LOCK:
        if _KOKORO_INSTANCE is None:
            from kokoro_onnx import Kokoro

            model_path, voices_path = ensure_kokoro_models()
            _KOKORO_INSTANCE = Kokoro(str(model_path), str(voices_path))
    return _KOKORO_INSTANCE


def is_local_voice(voice: str) -> bool:
    v = (voice or "").strip()
    return v in LOCAL_VOICES or v.startswith("kokoro:") or v in {m["voice"] for m in LOCAL_VOICES.values()}


def _resolve_voice(voice: str) -> tuple[str, str]:
    v = (voice or "kokoro:if_sara").strip()
    if v in LOCAL_VOICES:
        meta = LOCAL_VOICES[v]
        return meta["voice"], meta["lang"]
    raw = v.removeprefix("kokoro:")
    if raw.startswith(("if_", "im_")):
        return raw, "it"
    if raw.startswith(("bf_", "bm_")):
        return raw, "en-gb"
    if raw.startswith(("af_", "am_")):
        return raw, "en-us"
    return "if_sara", "it"


def normalize_speech_text(text: str, lang: str = "it") -> str:
    """Normalize brand names, acronyms, code identifiers, and punctuation for human-like reading."""
    s = (text or "").strip()
    if not s:
        return ""
    s = re.sub(r"\bnexxxt\b", "next", s, flags=re.IGNORECASE)
    s = re.sub(r"\bqwen\s*4\b", "Quen 4", s, flags=re.IGNORECASE)
    s = re.sub(r"\(([^()]{1,120})\)", r", \1, ", s)
    s = re.sub(r"\.{2,}", ", ", s)
    if lang == "it":
        replacements = (
            (r"\bCPU\b", "processore"),
            (r"\bGPU\b", "scheda video"),
            (r"\bUI\b", "interfaccia"),
            (r"\bTTS\b", "voce"),
            (r"\bONNX\b", "onex"),
            (r"\bWAV\b", "audio"),
            (r"\bJSON\b", "dati"),
            (r"\bAPI\b", "a p i"),
            (r"\bHTML\b", "pagina"),
            (r"\bCSS\b", "stile"),
            (r"\bOK\b", "ok"),
        )
        for pat, rep in replacements:
            s = re.sub(pat, rep, s)
        s = re.sub(r"(\d+(?:[.,]\d+)?)\s*ms\b", r"\1 millisecondi", s, flags=re.IGNORECASE)
        s = re.sub(r"(\d+(?:[.,]\d+)?)\s*s\b", r"\1 secondi", s)
        s = re.sub(r"(\d+(?:[.,]\d+)?)\s*MB\b", r"\1 megabyte", s, flags=re.IGNORECASE)
        s = re.sub(r"(\d+(?:[.,]\d+)?)\s*GB\b", r"\1 gigabyte", s, flags=re.IGNORECASE)
    s = re.sub(r"\b([A-Za-z0-9_-]+)\.(?:py|js|ts|tsx|json|md|html|css|wav|mp3|onnx|bin)\b", r"\1", s, flags=re.IGNORECASE)
    s = re.sub(r"\b([a-z0-9]+)_([a-z0-9_]+)\b", lambda m: m.group(0).replace("_", " "), s)
    s = re.sub(r"\s+([.,!?;:])", r"\1", s)
    s = re.sub(r"([.,!?;:])\s*([.,!?;:])+", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip(" ,")
    return s


def _split_sentences_for_prosody(text: str) -> list[tuple[str, float]]:
    parts = re.findall(r"[^.!?]+[.!?]*", text)
    out: list[tuple[str, float]] = []
    for part in parts:
        piece = part.strip()
        if not piece:
            continue
        pause_s = 0.32 if piece.endswith(("?", "!")) else 0.25
        out.append((piece, pause_s))
    return out or [(text, 0.0)]


def _warm_polish(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    if samples.size == 0:
        return samples
    audio = samples.astype(np.float32, copy=True)
    # Gentle fade-in/out to prevent boundary clicks
    fade_in = min(int(sample_rate * 0.010), audio.size // 4)
    fade_out = min(int(sample_rate * 0.015), audio.size // 4)
    if fade_in > 1:
        audio[:fade_in] *= np.linspace(0.0, 1.0, fade_in, dtype=np.float32)
    if fade_out > 1:
        audio[-fade_out:] *= np.linspace(1.0, 0.0, fade_out, dtype=np.float32)
    # Subtle warmth smoothing (softens harsh sibilance without dulling voice)
    alpha = 0.12
    for i in range(1, audio.size):
        audio[i] = audio[i] * (1.0 - alpha) + audio[i - 1] * alpha
    return audio


def synthesize_local_wav(text: str, voice: str = "kokoro:if_sara", speed: float = 0.78) -> bytes:
    """Synthesize speech locally on CPU via Kokoro ONNX with natural human pauses and warm tone."""
    voice_id, lang = _resolve_voice(voice)
    clean = normalize_speech_text(text, lang=lang)
    if not clean:
        return b""
    safe_speed = max(0.55, min(1.4, float(speed or 0.78)))
    kokoro = _get_kokoro()
    segments = _split_sentences_for_prosody(clean)
    rendered_parts: list[np.ndarray] = []
    sr_out = 24000
    with _KOKORO_LOCK:
        for idx, (seg_text, pause_s) in enumerate(segments):
            samples, sample_rate = kokoro.create(seg_text, voice=voice_id, speed=safe_speed, lang=lang)
            sr_out = int(sample_rate)
            polished = _warm_polish(np.asarray(samples, dtype=np.float32), sr_out)
            if polished.size > 0:
                rendered_parts.append(polished)
                if idx < len(segments) - 1 and pause_s > 0:
                    rendered_parts.append(np.zeros(int(sr_out * pause_s), dtype=np.float32))
    if not rendered_parts:
        return b""
    combined = np.concatenate(rendered_parts)
    peak = float(np.max(np.abs(combined))) if combined.size else 0.0
    if peak > 0.0:
        combined = combined * (0.90 / peak)
    buf = io.BytesIO()
    sf.write(buf, combined, sr_out, format="WAV", subtype="PCM_16")
    return buf.getvalue()
