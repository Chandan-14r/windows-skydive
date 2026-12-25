"""Custom voice wake-word configuration, phrase matcher & optional local ONNX detector.

Two cooperating layers:
1. Custom phrase matching (always available, zero extra dependencies): matches
   configurable wake phrases (e.g. "hey skydive", "hey jarvis", custom aliases)
   using normalized word boundaries plus optional RapidFuzz similarity and a
   cooldown gate so a single utterance triggers only once.
2. Optional local `openwakeword` ONNX neural detector: lazily imported ONLY when
   explicitly started. Audio frames are pushed into a bounded non-blocking queue
   and scored on a dedicated background thread; the detector resets and drains
   its buffer after every hit to avoid multi-fire loops.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import importlib.util
import logging
from pathlib import Path
import queue
import re
import threading
import time
from typing import Any, Callable

from rapidfuzz import fuzz

from app.config import BACKEND_DIR
from app.services.skydive_memory import atomic_read_json, atomic_write_json

logger = logging.getLogger(__name__)

WAKE_PATH = BACKEND_DIR / "data" / "wake_word.json"
DEFAULT_MODEL = "hey_jarvis"
DEFAULT_PHRASES = ["hey skydive", "skydive", "hey jarvis"]
_lock = threading.RLock()
_events: deque[dict[str, Any]] = deque(maxlen=40)
_last_trigger_mono = 0.0

_DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "phrases": list(DEFAULT_PHRASES),
    "threshold": 0.72,
    "cooldown_seconds": 3.0,
    "engine": "auto",  # auto | transcript | openwakeword
    "openwakeword_model": DEFAULT_MODEL,
    "play_chime": True,
    "auto_listen_after_wake": True,
}


def openwakeword_installed() -> bool:
    try:
        return importlib.util.find_spec("openwakeword") is not None
    except Exception:
        return False


def openwakeword_ready(model_name: str = DEFAULT_MODEL) -> bool:
    if not openwakeword_installed():
        return False
    try:
        import openwakeword  # type: ignore

        models_dir = Path(openwakeword.__file__).resolve().parent / "resources" / "models"
        if not models_dir.is_dir():
            return False
        has_wake = any(models_dir.glob(f"{model_name}*.onnx")) or any(models_dir.glob(f"{model_name}*.tflite"))
        has_mel = any(models_dir.glob("melspectrogram*.onnx")) or any(models_dir.glob("melspectrogram*.tflite"))
        has_emb = any(models_dir.glob("embedding_model*.onnx")) or any(models_dir.glob("embedding_model*.tflite"))
        return bool(has_wake and has_mel and has_emb)
    except Exception:
        return False


def get_config() -> dict[str, Any]:
    with _lock:
        raw = atomic_read_json(WAKE_PATH, None)
        cfg = dict(_DEFAULT_CONFIG)
        if isinstance(raw, dict):
            for k in cfg:
                if k in raw and raw[k] is not None:
                    cfg[k] = raw[k]
        phrases = [str(p).strip().lower() for p in (cfg.get("phrases") or []) if str(p).strip()]
        cfg["phrases"] = list(dict.fromkeys(phrases))[:12] or list(DEFAULT_PHRASES)
        cfg["threshold"] = max(0.35, min(0.99, float(cfg.get("threshold") or 0.72)))
        cfg["cooldown_seconds"] = max(0.5, min(30.0, float(cfg.get("cooldown_seconds") or 3.0)))
        if cfg.get("engine") not in ("auto", "transcript", "openwakeword"):
            cfg["engine"] = "auto"
        return cfg


def update_config(updates: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        cfg = get_config()
        if "enabled" in updates and updates["enabled"] is not None:
            cfg["enabled"] = bool(updates["enabled"])
        if "phrases" in updates and updates["phrases"] is not None:
            cleaned = [
                re.sub(r"\s+", " ", str(p).strip().lower())
                for p in updates["phrases"]
                if str(p).strip()
            ]
            cleaned = [p[:48] for p in dict.fromkeys(cleaned) if len(p) >= 2][:12]
            if not cleaned:
                raise ValueError("Provide at least one wake phrase (2+ characters).")
            cfg["phrases"] = cleaned
        if "threshold" in updates and updates["threshold"] is not None:
            val = float(updates["threshold"])
            if not 0.35 <= val <= 0.99:
                raise ValueError("Threshold must be between 0.35 and 0.99.")
            cfg["threshold"] = round(val, 2)
        if "cooldown_seconds" in updates and updates["cooldown_seconds"] is not None:
            cd = float(updates["cooldown_seconds"])
            if not 0.5 <= cd <= 30.0:
                raise ValueError("Cooldown must be between 0.5 and 30 seconds.")
            cfg["cooldown_seconds"] = round(cd, 1)
        if "engine" in updates and updates["engine"] is not None:
            eng = str(updates["engine"]).strip().lower()
            if eng not in ("auto", "transcript", "openwakeword"):
                raise ValueError("Engine must be auto, transcript, or openwakeword.")
            cfg["engine"] = eng
        if "openwakeword_model" in updates and updates["openwakeword_model"] is not None:
            cfg["openwakeword_model"] = re.sub(r"[^a-z0-9_-]", "", str(updates["openwakeword_model"]).lower())[:40] or DEFAULT_MODEL
        if "play_chime" in updates and updates["play_chime"] is not None:
            cfg["play_chime"] = bool(updates["play_chime"])
        if "auto_listen_after_wake" in updates and updates["auto_listen_after_wake"] is not None:
            cfg["auto_listen_after_wake"] = bool(updates["auto_listen_after_wake"])
        atomic_write_json(WAKE_PATH, cfg)
        return cfg


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9\s]", " ", str(text or "").lower()).strip()


def _record_event(phrase: str, score: float, command: str, source: str) -> dict[str, Any]:
    evt = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "phrase": phrase,
        "score": round(float(score), 3),
        "command": command[:240],
        "source": source,
    }
    with _lock:
        _events.appendleft(evt)
    return evt


def match_transcript(
    transcript: str,
    *,
    phrases: list[str] | None = None,
    threshold: float | None = None,
    enforce_cooldown: bool = True,
    source: str = "transcript",
) -> dict[str, Any]:
    """Check whether `transcript` contains or starts with a configured wake phrase."""
    global _last_trigger_mono

    cfg = get_config()
    active_phrases = [p.lower().strip() for p in (phrases if phrases is not None else cfg["phrases"]) if p.strip()]
    eff_thresh = float(threshold if threshold is not None else cfg["threshold"])
    norm_text = re.sub(r"\s+", " ", _normalize(transcript))
    if not norm_text or not active_phrases:
        return {"detected": False, "phrase": "", "score": 0.0, "command": "", "cooled_down": False}

    best_phrase = ""
    best_score = 0.0
    remainder = ""

    for phrase in active_phrases:
        norm_p = re.sub(r"\s+", " ", _normalize(phrase))
        if not norm_p:
            continue
        exact = re.search(rf"(?:^|\s)({re.escape(norm_p)})(?:\s+|$)(.*)", norm_text)
        if exact:
            best_phrase = phrase
            best_score = 1.0
            remainder = (exact.group(2) or "").strip()
            break
        p_words = norm_p.split()
        t_words = norm_text.split()
        win_len = len(p_words)
        for start in range(max(1, len(t_words) - win_len + 1)):
            window = " ".join(t_words[start : start + win_len])
            ratio = fuzz.ratio(norm_p, window) / 100.0
            if ratio > best_score:
                best_score = ratio
                best_phrase = phrase
                remainder = " ".join(t_words[start + win_len :]).strip()

    if best_score < eff_thresh:
        return {
            "detected": False,
            "phrase": best_phrase,
            "score": round(best_score, 3),
            "command": "",
            "cooled_down": False,
        }

    now = time.monotonic()
    with _lock:
        if enforce_cooldown and _last_trigger_mono > 0 and (now - _last_trigger_mono) < cfg["cooldown_seconds"]:
            return {
                "detected": False,
                "phrase": best_phrase,
                "score": round(best_score, 3),
                "command": remainder,
                "cooled_down": True,
            }
        if enforce_cooldown:
            _last_trigger_mono = now

    evt = _record_event(best_phrase, best_score, remainder, source)
    return {
        "detected": True,
        "phrase": best_phrase,
        "score": round(best_score, 3),
        "command": remainder,
        "cooled_down": False,
        "event": evt,
    }


def reset_cooldown() -> None:
    global _last_trigger_mono
    with _lock:
        _last_trigger_mono = 0.0


def get_events(limit: int = 20) -> list[dict[str, Any]]:
    with _lock:
        return list(_events)[: max(1, min(limit, 40))]


def status() -> dict[str, Any]:
    cfg = get_config()
    model_name = str(cfg.get("openwakeword_model") or DEFAULT_MODEL)
    oww_inst = openwakeword_installed()
    oww_ready = openwakeword_ready(model_name) if oww_inst else False
    return {
        "config": cfg,
        "openwakeword_installed": oww_inst,
        "openwakeword_ready": oww_ready,
        "active_engine": "openwakeword" if (cfg["engine"] == "openwakeword" and oww_ready) else "transcript",
        "events": get_events(15),
    }


class WakeWordDetector:
    """Optional background-thread detector for local openwakeword ONNX models."""

    def __init__(
        self,
        on_detect: Callable[[str, float], None],
        *,
        model_name: str = DEFAULT_MODEL,
        threshold: float = 0.5,
        cooldown_seconds: float = 3.0,
    ) -> None:
        self._on_detect = on_detect
        self._model_name = model_name
        self._threshold = max(0.1, min(0.99, float(threshold)))
        self._cooldown = max(0.5, float(cooldown_seconds))
        self._queue: queue.Queue[Any] = queue.Queue(maxsize=50)
        self._running = False
        self._reset_pending = False
        self._last_hit = 0.0
        self._model: Any = None
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> bool:
        if self._running:
            return True
        try:
            from openwakeword.model import Model  # type: ignore

            self._model = Model(wakeword_models=[self._model_name], inference_framework="onnx")
        except Exception as exc:
            logger.warning("openwakeword failed to load (%s); use transcript wake mode.", exc)
            self._model = None
            return False
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="SkydiveWakeWord")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._running = False
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass
        self._model = None

    def reset(self) -> None:
        self._reset_pending = True

    def feed(self, frame_int16: Any) -> None:
        """Non-blocking producer called from real-time audio capture threads."""
        if not self._running:
            return
        try:
            data = frame_int16[:, 0].copy() if getattr(frame_int16, "ndim", 1) > 1 else frame_int16.copy()
            self._queue.put_nowait(data)
        except Exception:
            pass

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except Exception:
            pass

    def _reset_model(self) -> None:
        try:
            if self._model is not None:
                self._model.reset()
        except Exception:
            pass

    def _loop(self) -> None:
        import numpy as np

        while self._running:
            try:
                frame = self._queue.get()
                if frame is None or not self._running:
                    break
                if self._reset_pending:
                    self._reset_pending = False
                    self._reset_model()
                scores = self._model.predict(np.asarray(frame, dtype=np.int16))
                best_key, best_score = "", 0.0
                if isinstance(scores, dict):
                    for k, v in scores.items():
                        fv = float(v)
                        if fv > best_score:
                            best_score = fv
                            best_key = str(k)
                now = time.monotonic()
                if best_score >= self._threshold and (now - self._last_hit) >= self._cooldown:
                    self._last_hit = now
                    self._drain()
                    self._reset_model()
                    _record_event(best_key or self._model_name, best_score, "", "openwakeword")
                    self._on_detect(best_key or self._model_name, best_score)
            except Exception as exc:
                logger.debug("WakeWord inference error: %s", exc)
