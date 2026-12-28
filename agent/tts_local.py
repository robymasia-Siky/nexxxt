from __future__ import annotations

import io
import os
import threading
import urllib.request
from pathlib import Path
from typing import Any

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


def synthesize_local_wav(text: str, voice: str = "kokoro:if_sara", speed: float = 0.78) -> bytes:
    """Synthesize speech locally on CPU via Kokoro ONNX and return WAV bytes."""
    clean = (text or "").strip()
    if not clean:
        return b""
    safe_speed = max(0.55, min(1.4, float(speed or 0.78)))
    voice_id, lang = _resolve_voice(voice)
    kokoro = _get_kokoro()
    with _KOKORO_LOCK:
        samples, sample_rate = kokoro.create(clean, voice=voice_id, speed=safe_speed, lang=lang)
    buf = io.BytesIO()
    sf.write(buf, samples, sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()
