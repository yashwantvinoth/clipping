"""Speech-to-text with word timestamps (faster-whisper, runs locally for free)."""
import threading
from pathlib import Path
from typing import Callable

from . import config
from .models import Word

_model = None
_model_name = None
_lock = threading.Lock()


def _get_model():
    global _model, _model_name
    from . import settings

    name = settings.get("whisper_model") or config.WHISPER_MODEL
    with _lock:
        if _model is None or _model_name != name:
            from faster_whisper import WhisperModel

            _model = WhisperModel(name, device=config.WHISPER_DEVICE, compute_type=config.WHISPER_COMPUTE)
            _model_name = name
        return _model


def transcribe(wav: Path, progress: Callable[[float], None]) -> tuple[list[Word], str]:
    model = _get_model()
    segments, info = model.transcribe(str(wav), word_timestamps=True, vad_filter=True)
    words: list[Word] = []
    total = info.duration or 1.0
    for seg in segments:
        for w in seg.words or []:
            text = w.word.strip()
            if text:
                words.append(Word(float(w.start), float(w.end), text))
        progress(min(seg.end / total, 1.0))
    return words, info.language
