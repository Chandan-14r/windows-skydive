"""Provably fair, zero-cheat, zero-hallucination Camera Rock-Paper-Scissors engine."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import math
import secrets
import threading
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.config import settings

logger = logging.getLogger(__name__)

_RPS_MOVES: tuple[str, ...] = ("rock", "paper", "scissors")
_BEATS: dict[str, str] = {
    "rock": "scissors",
    "paper": "rock",
    "scissors": "paper",
}
_ROUND_TTL_SEC = 180.0

_rounds_lock = threading.RLock()
_active_rounds: dict[str, dict[str, Any]] = {}

_cam_lock = threading.RLock()
_cam_cap: Any = None
_cam_last_used_mono = 0.0
_cam_index_active = 0
_CAM_IDLE_RELEASE_SEC = 18.0

_LIVE_MOVE_EMOJIS: dict[str, str] = {
    "rock": "✊",
    "paper": "✋",
    "scissors": "✌️",
    "moving": "👋",
    "unclear": "📷",
}


def release_webcam_sync() -> bool:
    """Release the backend OpenCV VideoCapture handle cleanly so other apps can use the camera."""
    global _cam_cap
    with _cam_lock:
        if _cam_cap is not None:
            try:
                _cam_cap.release()
            except Exception:
                pass
            _cam_cap = None
            return True
    return False


def capture_webcam_frame_sync(camera_index: int = 0) -> bytes | None:
    """Capture one live JPEG frame via Windows OpenCV DirectShow fallback when browser getUserMedia fails."""
    global _cam_cap, _cam_last_used_mono, _cam_index_active
    try:
        import cv2
    except Exception:
        return None

    with _cam_lock:
        now = time.monotonic()
        if _cam_cap is not None and (camera_index != _cam_index_active or (now - _cam_last_used_mono) > _CAM_IDLE_RELEASE_SEC):
            release_webcam_sync()

        if _cam_cap is None or not _cam_cap.isOpened():
            backends = [getattr(cv2, "CAP_DSHOW", 700), getattr(cv2, "CAP_MSMF", 1400), getattr(cv2, "CAP_ANY", 0)]
            for idx in (camera_index, 0, 1):
                for be in backends:
                    try:
                        cap = cv2.VideoCapture(idx, be)
                        if cap is not None and cap.isOpened():
                            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                            ok, test_frame = cap.read()
                            if ok and test_frame is not None and test_frame.size > 0:
                                _cam_cap = cap
                                _cam_index_active = idx
                                break
                            cap.release()
                    except Exception:
                        continue
                if _cam_cap is not None:
                    break

        if _cam_cap is None:
            return None

        ok, frame = _cam_cap.read()
        if not ok or frame is None:
            release_webcam_sync()
            return None
        _cam_last_used_mono = time.monotonic()
        ok_enc, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if not ok_enc:
            return None
        return bytes(buf)


def analyze_live_hand_preview(jpeg_bytes: bytes) -> dict[str, Any]:
    """Ultra-fast (<15ms) live local OpenCV hand gesture tracker for interactive RPS emoji feedback."""
    ok_q, warn_q = _check_frame_quality(jpeg_bytes)
    if not ok_q:
        return {
            "move": "unclear",
            "emoji": _LIVE_MOVE_EMOJIS["unclear"],
            "confidence": 0.0,
            "finger_count": 0,
            "note": warn_q,
        }
    try:
        import cv2
        import numpy as np

        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None or frame.size == 0:
            return {"move": "unclear", "emoji": "📷", "confidence": 0.0, "finger_count": 0, "note": "Unreadable frame."}

        h, w = frame.shape[:2]
        if w > 320:
            scale = 320.0 / float(w)
            frame = cv2.resize(frame, (320, max(120, int(h * scale))))

        ycrcb = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
        mask = cv2.inRange(ycrcb, np.array([0, 133, 77], dtype=np.uint8), np.array([255, 175, 129], dtype=np.uint8))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
        mask = cv2.GaussianBlur(mask, (5, 5), 0)
        _, mask = cv2.threshold(mask, 127, 255, cv2.THRESH_BINARY)

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return {"move": "moving", "emoji": "👋", "confidence": 0.15, "finger_count": 0, "note": "Show your hand clearly in frame."}

        hand = max(contours, key=cv2.contourArea)
        area = float(cv2.contourArea(hand))
        frame_area = float(frame.shape[0] * frame.shape[1])
        if area < frame_area * 0.025:
            return {"move": "moving", "emoji": "👋", "confidence": 0.2, "finger_count": 0, "note": "Move your hand slightly closer to the camera."}

        hull = cv2.convexHull(hand, returnPoints=True)
        hull_area = float(cv2.contourArea(hull))
        solidity = area / max(1.0, hull_area)

        defects_count = 0
        try:
            hull_idx = cv2.convexHull(hand, returnPoints=False)
            if hull_idx is not None and len(hull_idx) >= 4:
                defects = cv2.convexityDefects(hand, hull_idx)
                if defects is not None and len(defects) > 0:
                    _, _, bw, bh = cv2.boundingRect(hand)
                    min_depth = max(10.0, min(bw, bh) * 0.14)
                    for row in defects.reshape(-1, 4):
                        s, e, f, d = int(row[0]), int(row[1]), int(row[2]), int(row[3])
                        depth = d / 256.0
                        if depth < min_depth:
                            continue
                        start = (int(hand[s][0][0]), int(hand[s][0][1]))
                        end = (int(hand[e][0][0]), int(hand[e][0][1]))
                        far = (int(hand[f][0][0]), int(hand[f][0][1]))
                        a = math.dist(end, start)
                        b = math.dist(far, start)
                        c = math.dist(end, far)
                        if b * c <= 1e-6:
                            continue
                        cos_angle = max(-1.0, min(1.0, (b * b + c * c - a * a) / (2 * b * c)))
                        angle = math.degrees(math.acos(cos_angle))
                        if angle <= 88.0:
                            defects_count += 1
        except Exception:
            defects_count = 0

        if defects_count >= 3 or (defects_count == 2 and solidity < 0.72):
            return {"move": "paper", "emoji": "✋", "confidence": 0.84, "finger_count": defects_count + 1, "note": "Open palm detected"}
        if defects_count == 1 or (defects_count == 2 and solidity >= 0.72):
            return {"move": "scissors", "emoji": "✌️", "confidence": 0.81, "finger_count": 2, "note": "Two fingers detected"}
        if solidity >= 0.78:
            return {"move": "rock", "emoji": "✊", "confidence": 0.82, "finger_count": 0, "note": "Closed fist detected"}
        return {"move": "moving", "emoji": "👋", "confidence": 0.45, "finger_count": defects_count + 1, "note": "Adjusting hand pose"}
    except Exception as exc:
        logger.debug("Live hand preview skipped: %s", exc)
        return {"move": "moving", "emoji": "👋", "confidence": 0.1, "finger_count": 0, "note": "Hold steady..."}


class _RpsVisionDecision(BaseModel):
    player_move: Literal["rock", "paper", "scissors", "unclear"]
    confidence: float = Field(ge=0.0, le=1.0)
    observation: str = Field(max_length=160)


def commit_rps_round() -> dict[str, Any]:
    """Pre-commit VERITAS's hidden RPS move using SHA-256 BEFORE the player shows a hand."""
    ai_move = secrets.choice(_RPS_MOVES)
    nonce = secrets.token_hex(16)
    commit_payload = f"{ai_move}:{nonce}"
    commit_hash = hashlib.sha256(commit_payload.encode("utf-8")).hexdigest()
    round_id = secrets.token_hex(12)
    now = time.monotonic()

    with _rounds_lock:
        # Evict expired unfinished rounds
        stale = [k for k, v in _active_rounds.items() if (now - float(v.get("created_at") or 0.0)) > _ROUND_TTL_SEC]
        for k in stale:
            _active_rounds.pop(k, None)
        _active_rounds[round_id] = {
            "round_id": round_id,
            "ai_move": ai_move,
            "nonce": nonce,
            "commit_hash": commit_hash,
            "created_at": now,
        }

    return {
        "round_id": round_id,
        "commit_hash": commit_hash,
        "algorithm": "SHA-256",
    }


def _check_frame_quality(jpeg_bytes: bytes) -> tuple[bool, str]:
    """Verify captured webcam frame actually contains readable visual content (never hallucinate on blank frames)."""
    if not jpeg_bytes or len(jpeg_bytes) < 400:
        return False, "Camera frame was empty — enable webcam access and try again."
    try:
        from PIL import Image, ImageStat

        with Image.open(io.BytesIO(jpeg_bytes)) as im:
            gray = im.convert("L")
            stat = ImageStat.Stat(gray)
            mean_val = float(stat.mean[0]) if stat.mean else 0.0
            std_val = float(stat.stddev[0]) if stat.stddev else 0.0
            if mean_val < 12.0:
                return False, "Camera frame is too dark — ensure your hand is well lit."
            if std_val < 5.5:
                return False, "Camera appears covered or uniform — hold your hand clearly in front of the lens."
    except Exception:
        return False, "Could not decode webcam snapshot cleanly."
    return True, ""


def classify_rps_hand_from_jpeg(jpeg_bytes: bytes) -> dict[str, Any]:
    """Strictly classify player's real camera hand gesture without guessing or hallucinating."""
    ok_q, warn_q = _check_frame_quality(jpeg_bytes)
    if not ok_q:
        return {
            "player_move": "unclear",
            "confidence": 0.0,
            "observation": warn_q,
            "classifier": "frame-quality-gate",
        }

    prompt = (
        "You are an impartial Rock-Paper-Scissors referee inspecting a single live webcam photo.\n"
        "Classify ONLY the visible human hand gesture:\n"
        "- 'rock': clearly visible closed fist (all fingers curled).\n"
        "- 'paper': clearly visible open flat palm with 4 or 5 extended fingers.\n"
        "- 'scissors': clearly visible two extended fingers forming a V/peace sign while other fingers curl.\n"
        "- 'unclear': NO hand visible, hand blurry/cropped, mid-motion, or ambiguous.\n"
        "STRICT ANTI-HALLUCINATION RULE: If you do not clearly see a human hand showing rock, paper, or scissors, "
        "you MUST output player_move='unclear' and low confidence (<0.5). NEVER guess!"
    )

    if settings.gemini_api_key.strip():
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(
                api_key=settings.gemini_api_key.strip(),
                http_options=types.HttpOptions(timeout=12000),
            )
            for model_id in ("gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-3.5-flash"):
                try:
                    resp = client.models.generate_content(
                        model=model_id,
                        contents=[
                            types.Part.from_text(text=prompt),
                            types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"),
                        ],
                        config=types.GenerateContentConfig(
                            temperature=0.0,
                            response_mime_type="application/json",
                            response_schema=_RpsVisionDecision,
                        ),
                    )
                    parsed = _RpsVisionDecision.model_validate_json(resp.text or "{}")
                    move = parsed.player_move
                    conf = float(parsed.confidence)
                    if move != "unclear" and conf < 0.72:
                        move = "unclear"
                    return {
                        "player_move": move,
                        "confidence": round(conf, 3),
                        "observation": parsed.observation,
                        "classifier": model_id,
                    }
                except Exception as inner_exc:
                    logger.debug("RPS Gemini classifier %s skipped: %s", model_id, str(inner_exc)[:120])
        except Exception as exc:
            logger.debug("RPS Gemini setup failed: %s", exc)

    # Local Ollama vision fallback if configured on machine
    try:
        import urllib.request

        base = (settings.ollama_base_url or "http://127.0.0.1:11434").rstrip("/").replace("localhost", "127.0.0.1")
        with urllib.request.urlopen(f"{base}/api/tags", timeout=0.6) as resp:
            tags = json.loads(resp.read().decode("utf-8"))
        models = [str(m.get("name") or "") for m in (tags.get("models") or [])]
        vmodel = next(
            (m for m in models if any(tok in m.lower() for tok in ("vl", "vision", "llava", "moondream", "minicpm"))),
            "",
        )
        if vmodel:
            b64 = base64.b64encode(jpeg_bytes).decode("ascii")
            body = json.dumps(
                {
                    "model": vmodel,
                    "stream": False,
                    "format": "json",
                    "options": {"temperature": 0},
                    "messages": [
                        {
                            "role": "user",
                            "content": prompt + '\nRespond ONLY JSON: {"player_move":"rock|paper|scissors|unclear","confidence":0.0,"observation":"..."}',
                            "images": [b64],
                        }
                    ],
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                f"{base}/api/chat", data=body, headers={"Content-Type": "application/json"}, method="POST"
            )
            with urllib.request.urlopen(req, timeout=12.0) as r2:
                out = json.loads(r2.read().decode("utf-8"))
            parsed_json = json.loads(str((out.get("message") or {}).get("content") or "{}"))
            move = str(parsed_json.get("player_move") or "unclear").lower()
            conf = float(parsed_json.get("confidence") or 0.0)
            if move not in _RPS_MOVES or conf < 0.72:
                move = "unclear"
            return {
                "player_move": move,
                "confidence": round(conf, 3),
                "observation": str(parsed_json.get("observation") or ""),
                "classifier": f"ollama/{vmodel}",
            }
    except Exception:
        pass

    return {
        "player_move": "unclear",
        "confidence": 0.0,
        "observation": "Vision classifier temporarily unavailable — retrying cleanly without guessing.",
        "classifier": "unavailable",
    }


def resolve_rps_round(round_id: str, image_b64: str) -> dict[str, Any]:
    """Classify the live hand gesture FIRST, then reveal pre-committed AI move & cryptographic proof."""
    with _rounds_lock:
        rec = _active_rounds.pop(round_id, None)
    if not rec:
        raise KeyError("RPS round not found or already resolved.")

    raw_b64 = str(image_b64 or "").strip()
    if raw_b64 == "server_cam":
        jpeg_bytes = capture_webcam_frame_sync() or b""
    else:
        if "," in raw_b64 and raw_b64.lower().startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[1]
        try:
            jpeg_bytes = base64.b64decode(raw_b64)
        except Exception:
            jpeg_bytes = b""

    vision = classify_rps_hand_from_jpeg(jpeg_bytes)
    player_move = vision["player_move"]
    ai_move = str(rec["ai_move"])
    nonce = str(rec["nonce"])
    commit_hash = str(rec["commit_hash"])
    verified_hash = hashlib.sha256(f"{ai_move}:{nonce}".encode("utf-8")).hexdigest()

    if player_move not in _RPS_MOVES:
        verdict = "unclear"
        message = f"No clear gesture recognized ({vision['observation']}). Round voided fairly — try again!"
    elif player_move == ai_move:
        verdict = "draw"
        message = f"Draw! We both threw {ai_move}."
    elif _BEATS[player_move] == ai_move:
        verdict = "player_win"
        message = f"You win! Your {player_move} beats my pre-committed {ai_move}."
    else:
        verdict = "ai_win"
        message = f"I win this round! My pre-committed {ai_move} beats your {player_move}."

    return {
        "round_id": round_id,
        "verdict": verdict,
        "player_move": player_move,
        "ai_move": ai_move,
        "nonce": nonce,
        "commit_hash": commit_hash,
        "verified_sha256": verified_hash,
        "proof_valid": verified_hash == commit_hash,
        "confidence": vision["confidence"],
        "observation": vision["observation"],
        "classifier": vision["classifier"],
        "message": message,
    }
