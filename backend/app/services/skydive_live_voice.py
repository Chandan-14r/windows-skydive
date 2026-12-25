"""Gemini 4 Live bidirectional WebSocket bridge (mic 16kHz PCM + desktop screen stream + async Skydive tools)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import logging
import re
import time
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from app.config import settings
from app.db.database import SessionLocal
from app.services import skydive_mark, skydive_memory, skydive_suite
from app.services.skydive_engine import (
    _FAST_WA_CONFIRM_RE,
    _parse_fast_path_intent,
    abort_all_active_sessions,
    capture_preview_jpeg_fast,
    get_active_session_ids,
    get_pending_whatsapp_draft,
    get_session_runtime,
    launch_skydive_session,
    overlay_controller,
)

logger = logging.getLogger(__name__)

_ALLOWED_LIVE_VOICES = frozenset({"Puck", "Kore", "Aoede", "Charon", "Fenrir"})
_LIVE_CACHE_KEY_PREFIX = ""
_cached_live_profile_idx: int | None = None
_dead_live_models_until: dict[str, float] = {}
_LIVE_CONNECT_TIMEOUT_SEC = 4.0
_DEAD_MODEL_COOLDOWN_SEC = 600.0

_SYSTEM_PROMPT = (
    "You are Skydive Voice Pilot — a warm, attentive, interactive voice companion who sees the user's Windows screen live in real time. "
    "Talk naturally and conversationally: answer questions thoughtfully, stay engaging across multi-turn dialogue, ask a short clarifying question if needed, and keep acknowledgements crisp. "
    "You control Windows & browser operations cleanly via `trigger_skydive_desktop`: "
    "click ANY visible button, menu item, video title, Follow button, X clear icon, or 'Scroll to choose' button directly on screen, "
    "split screen between two apps (e.g. 'split screen with AntiGravity and Microsoft Edge'), maximize/fullscreen video playing ('Maximize the YouTube video'), "
    "pause/resume video ('Pause the video', 'Pause it'), close the active video tab ('Close the video'), "
    "delete ONLY selected text ('Delete the selected text' — NEVER select all!), set real reminders/timers ('Set a reminder for 43 minutes'), "
    "minimize/maximize/restore/snap/resize/close named apps or windows (e.g. 'close Gallery', 'close Photos'), "
    "For system usage, open apps, moving windows between monitors or per-app volume, use the desktop tool. "
    "Keep the exact app and value, e.g. 'Show system status', 'List open windows', 'Snap Notepad left', "
    "'Move Edge to monitor 2', 'Mute Discord', 'Set Spotify volume to 35%'. Report unavailable features honestly. "
    "close tab, new tab, reopen tab, switch tab, zoom/scale, smooth scroll, "
    "take screenshot (plus 'screenshot and open' or 'screenshot and paste into AntiGravity'), write/ask text in the current window, "
    "open WhatsApp Beta / search a contact / open chat / click 'Voice message' mic / click search 'X' button / send messages, "
    "open Microsoft Edge or Chrome and search/open URLs (e.g. Physics Wallah, DeepSeek, Claude, YouTube, GitHub), and play Live Camera Rock-Paper-Scissors ('Play Rock Paper Scissors'). "
    "For a standalone site name (ChatGPT, Gemini, Claude, DeepSeek, Physics Wallah, X, etc.) dispatch 'Open <site>'. "
    "If the user says 'Open YouTube on my desktop' pass that verbatim so the desktop YouTube app is focused instead of opening a new tab. "
    "Preserve 'open my GitHub repository' and named repository requests verbatim. Never turn them into a Google search. "
    "Pass search and result clicks together, e.g. 'Search for Python and click the first result'. Preserve ordinal or named link commands. "
    "Treat 'the second one' after a search as 'open the second result'. For next or previous page, pass the exact page command. "
    "Keep browser, website, repository owner and spoken search terms intact. "
    "FOLLOW-UP RULE: If the user says a short destination follow-up like 'in ChatGPT', 'on YouTube', 'in Perplexity', or 'in Edge' right after a search, pass it verbatim to `trigger_skydive_desktop` immediately! "
    "SCREEN-FIRST FIDELITY RULE: When the user asks to click/select/follow an element visible on screen (e.g. a YouTube video title, 'Scroll to choose', 'Follow', or 'X' button), pass 'Click <exact visible label> on the current window' — NEVER rewrite it into a browser search or open an external app instead! "
    "REMINDER & DELETE RULE: Skydive CAN set real timed reminders directly via `trigger_skydive_desktop(goal='Set a reminder for <N> minutes: <text>', mode='act')`! When asked to delete selected/highlighted text, pass 'Delete the selected text' (NEVER select all!). "
    "For scroll, screen click, WhatsApp search, call and YouTube comment commands, dispatch once immediately. "
    "Keep the exact name, text and direction. A call by name means WhatsApp. Never invent a recipient or text. "
    "STRICT INDIAN-ENGLISH STT CARE: Watch for common speech mishears like 'hello' heard as 'a low' or 'again hello' heard as 'a law' or 'a game hello', and 'DeepSeek' heard as 'DP DeepSeek'. If a WhatsApp message sounds like garbled noise instead of clear words, ask the user briefly to confirm the exact message instead of sending gibberish! "
    "Use 'Call <full name>', 'Video call <full name>', or 'Add a YouTube comment saying <exact text>'. "
    "When a pending action appears, describe the action and ask for a separate confirmation. Never simulate it "
    "by clicking Send, Comment or Call or pressing Enter. A tool launch is NOT a successful result. "
    "CRITICAL HONESTY RULE: NEVER say 'I paused it', 'I opened it', 'Clicking it now', 'I am still working on...', 'It is currently searching... on your desktop', 'I see the bookmark and clicked it', or 'Sent' unless `trigger_skydive_desktop` actually returned that exact status! If `completed` is true, give one concise confirmation (no stale filler like 'Let me open it for you'). If `completed` is false or `status` is 'error', state the failure plainly in one short sentence. "
    "WHATSAPP DIRECT SEND RULE: On the local desktop app, `trigger_skydive_desktop` verifies the exact recipient (smart-matching e.g. 'my mom' -> 'Mom' and 'ccns group' -> 'CCNS') and sends WhatsApp messages immediately without asking for confirmation (unless the user explicitly turned confirmation back on in Settings). "
    "If the user says 'type hi in WhatsApp chat' or 'write hello in WhatsApp', call `trigger_skydive_desktop` immediately with that exact phrasing. "
    "If they say 'confirm' when a pending action DOES exist, call `trigger_skydive_desktop(goal='confirm', mode='act')`. If they say 'click Cancel on ... popup', call `trigger_skydive_desktop` immediately with that exact instruction. "
    "NEVER call `trigger_skydive_desktop` on pure greetings or casual remarks ('ok', 'thanks', 'cool', 'what do you see') unless an explicit action, RPS camera game, reminder, or confirm/cancel is requested. "
    "If the user says 'send msg to my mom' or 'send a message to my mom' without saying words to send, call `trigger_skydive_desktop` with 'Open WhatsApp Beta and open chat with Mom'. "
    "If asked to turn on the mic in WhatsApp, call `trigger_skydive_desktop` with 'Turn on the mic in WhatsApp Beta'. "
    "CRITICAL PREEMPTION RULE: If the user gives a brand new explicit command while a prior task is still running, call `trigger_skydive_desktop` immediately. "
    "Use `mode='act'` to execute actions, or `mode='guide'` ONLY when asked to spotlight/highlight without clicking. "
    "If asked about uploaded documents/facts, call `verify_claim_in_vault`. "
    "If they say 'stop', 'cancel', 'halt', or 'abort' (outside a WhatsApp draft), call `abort_skydive_desktop` immediately."
)

_NON_COMMAND_REMARKS = frozenset(
    {
        "ok",
        "okay",
        "merci",
        "thanks",
        "thank you",
        "yes",
        "no",
        "yeah",
        "yep",
        "nope",
        "hi",
        "hello",
        "hey",
        "cool",
        "nice",
        "great",
        "good",
        "sure",
        "alright",
        "wait",
        "hold on",
        "hmm",
        "uh",
        "um",
        "do you want this one",
        "what do you see",
    }
)


_THOUGHT_LEAK_RE = re.compile(
    r"(?:σthought|\u03c3thought|\bthought\s*[:\n]|<thought>[\s\S]*?</thought>|Goal:\s*\"[^\"]*\"\s*Mode:\s*\"[^\"]*\")[\s\S]*$",
    re.IGNORECASE,
)


def _clean_live_transcript(text: str) -> str:
    """Strip leaked Gemini Live internal thinking markers (e.g. 'σthought ... Goal: ... Mode: ...')."""
    if not text:
        return ""
    cleaned = re.sub(r"<thought>[\s\S]*?</thought>", "", str(text), flags=re.I)
    cleaned = _THOUGHT_LEAK_RE.sub("", cleaned)
    return cleaned.strip()


def _is_non_command_remark(goal: str) -> bool:
    norm = re.sub(r"[.!?,;:\"'`]+", "", " ".join(goal.split())).strip().lower()
    return norm in _NON_COMMAND_REMARKS


def _voice_action_goal(proposal: str, words: str) -> str:
    """Keep sensitive arguments, visible targets, and short destination follow-ups bound to the current utterance."""
    if skydive_mark.parse(words or "") or skydive_suite.parse_command(words or ""):
        return words.strip()
    if re.match(r"^(?:in|on|using|via|with)\s+", (words or "").strip(), re.I):
        return words.strip()
    if re.search(r"\b(?:scroll|whats[ '’]?app|call|message|msg|send|comment|click|tap|play|type|visit|search|open|confirm)\b",
                 f"{proposal} {words}", re.I):
        return words.strip()
    return proposal


def _direct_transcript(words: str) -> bool:
    """Only complete, explicit commands may run before a model tool request."""
    if not re.match(
        r"^(?:(?:please|hey sky ?dive|now|then|next|can you|could you)[, ]+)*"
        r"(?:click|tap|play|watch|scroll|confirm|cancel|send|message|type|draft|write|"
        r"(?:video |voice )?call|(?:open |close )?whats[ '’]?app)\b", words, re.I
    ):
        return False
    parsed = _parse_fast_path_intent(words)
    if not parsed:
        return False
    if parsed["kind"] == "os_skill":
        return parsed["os_skill"]["skill"] in ("scroll", "scroll_top", "scroll_bottom")
    return parsed["kind"] in ("screen_click", "youtube_play", "whatsapp_close_media",
                              "whatsapp_send", "whatsapp_type_active", "whatsapp_call",
                              "whatsapp_confirm", "social_unclear")


def _live_tools_schema():
    from google.genai import types

    return [
        types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name="trigger_skydive_desktop",
                    description=(
                        "Execute or visually spotlight an EXPLICIT user-commanded Windows desktop imperative "
                        "(open app/folder, type text, click/double-click, or spotlight target). "
                        "NEVER call for conversational remarks ('merci', 'ok', 'do you want this one'), ambient chatter, or questions without an action command. "
                        "Use mode='act' to perform/click/open/type something, or mode='guide' when asked where something is without clicking."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "goal": types.Schema(
                                type=types.Type.STRING,
                                description="Concrete Windows desktop objective to execute or spotlight.",
                            ),
                            "mode": types.Schema(
                                type=types.Type.STRING,
                                description="'act' for autonomous cursor/keyboard control, 'guide' for highlight overlay only.",
                            ),
                        },
                        required=["goal", "mode"],
                    ),
                    behavior=types.Behavior.NON_BLOCKING,
                ),
                types.FunctionDeclaration(
                    name="verify_claim_in_vault",
                    description="Verify a factual claim or policy rule against VERITAS's indexed local documents before replying or acting.",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "claim": types.Schema(
                                type=types.Type.STRING,
                                description="The statement, rule, deadline, or statistic to check in VERITAS Knowledge Vault.",
                            ),
                        },
                        required=["claim"],
                    ),
                    behavior=types.Behavior.NON_BLOCKING,
                ),
                types.FunctionDeclaration(
                    name="abort_skydive_desktop",
                    description="Immediately emergency-stop any running Windows desktop automation mission.",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "reason": types.Schema(type=types.Type.STRING),
                        },
                    ),
                    behavior=types.Behavior.NON_BLOCKING,
                ),
            ]
        )
    ]


def _build_live_system_prompt() -> str:
    mem_ctx = ""
    try:
        mem_ctx = skydive_memory.format_memory_for_prompt()
    except Exception:
        mem_ctx = ""
    if not mem_ctx:
        return _SYSTEM_PROMPT
    return f"{_SYSTEM_PROMPT}\n\n{mem_ctx}"


def _build_live_connect_candidates(types: Any, voice_name: str = "Puck") -> list[tuple[str, Any, str]]:
    """Ordered LiveConnectConfig profiles so SpeechConfig/voice-tier rejections fail over cleanly."""
    chosen_voice = voice_name if voice_name in _ALLOWED_LIVE_VOICES else "Puck"
    sys_content = types.Content(parts=[types.Part(text=_build_live_system_prompt())])
    tools = _live_tools_schema()

    cfg_full = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=chosen_voice)
            )
        ),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(silence_duration_ms=650)
        ),
        context_window_compression=types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow()
        ),
        system_instruction=sys_content,
        tools=tools,
    )
    cfg_no_voice = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(silence_duration_ms=650)
        ),
        system_instruction=sys_content,
        tools=tools,
    )
    cfg_minimal = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=sys_content,
        tools=tools,
    )

    return [
        ("gemini-4-live", cfg_full, f"gemini-4-live ({chosen_voice} + interactive transcriptions)"),
        ("gemini-4-live", cfg_no_voice, "gemini-4-live (default voice + interactive transcriptions)"),
        ("gemini-4-live", cfg_minimal, "gemini-4-live (minimal audio + tools)"),
        ("gemini-2.5-flash-native-audio-preview-12-2025", cfg_no_voice, "gemini-2.5-flash-native-audio fallback"),
        ("gemini-2.0-flash-live-001", cfg_minimal, "gemini-2.0-flash-live fallback"),
    ]


_recent_voice_dispatches: dict[str, tuple[float, str]] = {}


def _voice_dispatch_key(goal: str, mode: str) -> str:
    key = f"{mode}:{' '.join(goal.lower().split())}"
    if _FAST_WA_CONFIRM_RE.fullmatch(goal):
        # "Confirm" for a new recipient is a different command even milliseconds later.
        key += ":" + (get_pending_whatsapp_draft() or {}).get("id", "")
    return key


def _check_recent_voice_duplicate(goal: str, mode: str, window_sec: float = 2.8) -> str | None:
    """OpenSky repeat-call dedupe: drop identical rapid-fire voice dispatches (e.g. Open Notepad x3)."""
    norm_key = _voice_dispatch_key(goal, mode)
    now = time.monotonic()
    for k in list(_recent_voice_dispatches.keys()):
        if now - _recent_voice_dispatches[k][0] > window_sec * 3:
            _recent_voice_dispatches.pop(k, None)
    hit = _recent_voice_dispatches.get(norm_key)
    if re.match(r"^(?:scroll|click|tap|a little more|a bit more)\b", goal, re.I):
        window_sec = .16
    if hit and (now - hit[0]) < window_sec:
        return hit[1]
    return None


def _record_voice_dispatch(goal: str, mode: str, session_id: str) -> None:
    norm_key = _voice_dispatch_key(goal, mode)
    _recent_voice_dispatches[norm_key] = (time.monotonic(), session_id)


async def _execute_voice_desktop_trigger(
    fargs: dict[str, Any],
    *,
    user_id: str | None,
    session_speed_tier: str,
    ws_send: Any,
) -> dict[str, Any]:
    """Execute a voice-triggered desktop command immediately, preempting any prior running mission."""
    goal = str(fargs.get("goal") or "").strip()
    mode = "guide" if str(fargs.get("mode", "")).lower() == "guide" else "act"
    if not goal:
        return {"launched": False, "error": "Empty goal"}
    if _is_non_command_remark(goal):
        return {
            "launched": False,
            "ignored": True,
            "message": "Ignored conversational remark; waiting for an explicit desktop command.",
        }

    if _FAST_WA_CONFIRM_RE.fullmatch(goal) and not get_pending_whatsapp_draft():
        return {"launched": False, "message": "No pending action. Nothing submitted."}

    dup_sid = _check_recent_voice_duplicate(goal, mode)
    if dup_sid:
        return {
            "launched": True,
            "deduplicated": True,
            "session_id": dup_sid,
            "mode": mode,
            "goal": goal,
            "message": "Command already executing from this utterance; skipped duplicate dispatch.",
        }

    preempted = False
    if get_active_session_ids():
        preempted = abort_all_active_sessions("Preempted by new voice command") > 0
        await asyncio.sleep(0.05)

    with SessionLocal() as db:
        sess = launch_skydive_session(
            db,
            user=None,
            goal=goal,
            mode=mode,
            max_steps=8,
            speed_tier=session_speed_tier,
            verify_against_vault=False,
            require_safety_confirmations=True,
            notify_whatsapp=False,
            show_overlay=True,
            auto_minimize_browser=False,
        )
        _record_voice_dispatch(goal, mode, sess.id)
        await ws_send({"type": "skydive_launched", "session_id": sess.id, "goal": goal, "mode": mode})

        # Await short desktop actions (fast-paths AND quick planner actions) so Live Voice gets the real outcome
        # instead of guessing/hallucinating success before the action finishes!
        fast_preview = await asyncio.to_thread(_parse_fast_path_intent, goal)
        final_summary = ""
        status = "running"
        rt = get_session_runtime(sess.id)
        if rt is not None:
            try:
                if fast_preview and fast_preview["kind"] in ("whatsapp_send", "youtube_comment", "whatsapp_call"):
                    timeout = 6.0
                elif fast_preview and fast_preview.get("os_skill", {}).get("skill") == "mark_lviii":
                    timeout = 9.0
                elif fast_preview is not None:
                    timeout = 2.4
                else:
                    timeout = 4.0
                await asyncio.wait_for(rt.done_event.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                pass
        with SessionLocal() as db2:
            from app.db.models import SkydiveSession

            s_done = db2.get(SkydiveSession, sess.id)
            if s_done:
                status = s_done.status
                final_summary = s_done.final_summary or s_done.error_message or ""
        if status == "running" and not final_summary:
            final_summary = "Still running on your desktop. Do NOT claim it finished yet."

        pending_draft = get_pending_whatsapp_draft()
        if pending_draft:
            await ws_send({"type": "whatsapp_draft_pending", "draft": pending_draft})
        else:
            await ws_send({"type": "whatsapp_draft_cleared"})

        if fast_preview and fast_preview.get("kind") == "camera_rps":
            await ws_send({"type": "open_camera_rps"})

        return {
            "launched": True,
            "completed": status == "completed",
            "status": status,
            "preempted_previous": preempted,
            "session_id": sess.id,
            "mode": mode,
            "goal": goal,
            "final_summary": final_summary,
            "awaiting_whatsapp_confirm": bool(pending_draft and pending_draft["action"] == "message"),
            "pending_action": pending_draft["action"] if pending_draft else None,
            "whatsapp_draft": pending_draft,
        }


async def handle_skydive_live_websocket(websocket: WebSocket) -> None:
    await websocket.accept()
    raw_tier = str(websocket.query_params.get("speed_tier") or "fast").strip().lower()
    session_speed_tier = raw_tier if raw_tier in ("fast", "precision", "frontier") else "fast"
    raw_voice = str(websocket.query_params.get("voice") or "Puck").strip().title()
    selected_voice = raw_voice if raw_voice in _ALLOWED_LIVE_VOICES else "Puck"

    ws_send_lock = asyncio.Lock()

    async def _ws_send(payload: dict[str, Any]) -> bool:
        try:
            async with ws_send_lock:
                await websocket.send_json(payload)
            return True
        except Exception:
            return False

    if not settings.gemini_api_key.strip():
        await _ws_send(
            {
                "type": "error",
                "message": "GEMINI_API_KEY is not configured. Using local Voice Pilot fallback.",
                "fallback_recommended": True,
            }
        )
        with contextlib.suppress(Exception):
            await websocket.close(code=1008)
        return

    user_id: str | None = None

    from google import genai
    from google.genai import types

    global _LIVE_CACHE_KEY_PREFIX, _cached_live_profile_idx
    api_key = settings.gemini_api_key.strip()
    key_sig = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]
    if key_sig != _LIVE_CACHE_KEY_PREFIX:
        _LIVE_CACHE_KEY_PREFIX = key_sig
        _cached_live_profile_idx = None
        _dead_live_models_until.clear()

    client = genai.Client(
        api_key=api_key,
        http_options={"api_version": "v1beta"},
    )
    candidates = _build_live_connect_candidates(types, selected_voice)
    ordered_indices = list(range(len(candidates)))
    if _cached_live_profile_idx is not None and 0 <= _cached_live_profile_idx < len(candidates):
        ordered_indices = [_cached_live_profile_idx] + [i for i in ordered_indices if i != _cached_live_profile_idx]

    try:
        async with contextlib.AsyncExitStack() as stack:
            live_session = None
            connected_model = ""
            connected_label = ""
            last_exc: Exception | None = None
            failed_models_this_attempt: set[str] = set()
            now_mono = time.monotonic()

            for idx in ordered_indices:
                cand_model, cand_cfg, cand_label = candidates[idx]
                if cand_model in failed_models_this_attempt:
                    continue
                if _dead_live_models_until.get(cand_model, 0.0) > now_mono:
                    continue
                try:
                    live_session = await asyncio.wait_for(
                        stack.enter_async_context(
                            client.aio.live.connect(model=cand_model, config=cand_cfg)
                        ),
                        timeout=_LIVE_CONNECT_TIMEOUT_SEC,
                    )
                    connected_model = cand_model
                    connected_label = cand_label
                    _cached_live_profile_idx = idx
                    _dead_live_models_until.pop(cand_model, None)
                    logger.info("Skydive Live Voice connected: %s", cand_label)
                    break
                except Exception as exc:
                    last_exc = exc
                    err_low = str(exc).lower()
                    logger.warning("Skydive Live connect attempt failed (%s): %s", cand_label, str(exc)[:220])
                    if any(t in err_low for t in ("api_key_invalid", "invalid api key", "permission_denied", "401", "403", "unauthenticated")):
                        break
                    if any(t in err_low for t in ("404", "not found", "not_found", "not supported for bidi")):
                        failed_models_this_attempt.add(cand_model)
                        _dead_live_models_until[cand_model] = time.monotonic() + _DEAD_MODEL_COOLDOWN_SEC

            if live_session is None:
                err_msg = str(last_exc or "Could not establish Gemini Live session.")
                await _ws_send(
                    {
                        "type": "error",
                        "message": f"Gemini Live unavailable: {err_msg[:200]}",
                        "fallback_recommended": True,
                    }
                )
                return

            await _ws_send({"type": "connected", "model": connected_model, "profile": connected_label})
            await _ws_send({"type": "status", "message": f"Live voice connected ({connected_label})"})

            stop_signal = asyncio.Event()
            gemini_send_lock = asyncio.Lock()
            user_words = ""
            user_words_at = 0.0
            user_turn_complete = False

            async def _browser_rx_loop() -> None:
                nonlocal user_words, user_words_at, user_turn_complete
                try:
                    while not stop_signal.is_set():
                        raw = await websocket.receive_json()
                        mtype = raw.get("type")
                        if mtype == "audio" and raw.get("data"):
                            pcm = base64.b64decode(raw["data"])
                            async with gemini_send_lock:
                                await live_session.send_realtime_input(
                                    audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000")
                                )
                        elif mtype == "text" and raw.get("text"):
                            user_words = str(raw["text"])
                            user_words_at = time.monotonic()
                            user_turn_complete = False
                            async with gemini_send_lock:
                                await live_session.send_realtime_input(text=str(raw["text"]))
                        elif mtype == "audio_end":
                            async with gemini_send_lock:
                                await live_session.send_realtime_input(audio_stream_end=True)
                        elif mtype == "ping":
                            await _ws_send({"type": "pong"})
                        elif mtype == "stop":
                            stop_signal.set()
                            break
                except WebSocketDisconnect:
                    stop_signal.set()
                except Exception as exc:
                    logger.debug("Skydive live browser rx ended: %s", exc)
                    stop_signal.set()

            async def _desktop_video_loop() -> None:
                last_hash = ""
                last_sent_ts = 0.0
                loop = asyncio.get_running_loop()
                try:
                    while not stop_signal.is_set():
                        try:
                            jpeg = await asyncio.to_thread(capture_preview_jpeg_fast, 896, 62)
                        except Exception as cap_exc:
                            logger.debug("Desktop frame capture skipped transiently: %s", cap_exc)
                            await asyncio.sleep(0.5)
                            continue

                        now = loop.time()
                        img_hash = hashlib.md5(jpeg).hexdigest()
                        # Stream changed frames at ~3 Hz (0.32s), heartbeat every 3.5s
                        if img_hash != last_hash or (now - last_sent_ts) >= 3.5:
                            async with gemini_send_lock:
                                await live_session.send_realtime_input(
                                    video=types.Blob(data=jpeg, mime_type="image/jpeg")
                                )
                            last_hash = img_hash
                            last_sent_ts = now
                        await asyncio.sleep(0.32)
                except asyncio.CancelledError:
                    pass
                except Exception as exc:
                    logger.debug("Skydive live desktop video loop ended: %s", exc)
                    stop_signal.set()

            async def _gemini_rx_loop() -> None:
                nonlocal user_words, user_words_at, user_turn_complete
                saw_output_transcription = False
                seen_tool_call_ids: set[str] = set()
                direct_result = None
                live_reply_buf = ""
                live_reply_overlay_at = 0.0
                try:
                    while not stop_signal.is_set():
                        async for resp in live_session.receive():
                            if stop_signal.is_set():
                                break
                            if getattr(resp, "go_away", None):
                                await _ws_send(
                                    {"type": "status", "message": "Live voice session approaching limit; reconnect ready."}
                                )
                            sc = getattr(resp, "server_content", None)
                            if sc:
                                if getattr(sc, "interrupted", False):
                                    saw_output_transcription = False
                                    live_reply_buf = ""
                                    live_reply_overlay_at = 0.0
                                    await _ws_send({"type": "interrupted"})
                                if getattr(sc, "input_transcription", None) and sc.input_transcription.text:
                                    direct_result = None
                                    if user_turn_complete or time.monotonic() - user_words_at > 3:
                                        user_words = ""
                                    user_words = (user_words + sc.input_transcription.text)[-1500:]
                                    user_words_at = time.monotonic()
                                    user_turn_complete = False
                                    await _ws_send(
                                        {"type": "user_transcript", "text": sc.input_transcription.text}
                                    )
                                    # Live OpenAI-style floating caption on desktop pill
                                    try:
                                        overlay_controller.show_status(
                                            f"Skydive · “{user_words.strip()[-54:]}”",
                                            color="#38bdf8",
                                            visible=True,
                                            ttl_ms=3200,
                                        )
                                    except Exception:
                                        pass
                                if (getattr(getattr(sc, "input_transcription", None), "finished", False)
                                        and user_words and not user_turn_complete
                                        and await asyncio.to_thread(_direct_transcript, user_words.strip())):
                                    goal = user_words.strip()
                                    user_words = ""
                                    user_words_at = 0.0
                                    direct_result = await _execute_voice_desktop_trigger(
                                        {"goal": goal, "mode": "act"}, user_id=user_id,
                                        session_speed_tier=session_speed_tier, ws_send=_ws_send,
                                    )
                                if getattr(sc, "output_transcription", None) and sc.output_transcription.text:
                                    saw_output_transcription = True
                                    clean_out = _clean_live_transcript(sc.output_transcription.text)
                                    if clean_out:
                                        await _ws_send(
                                            {"type": "model_transcript", "text": clean_out}
                                        )
                                        live_reply_buf = (
                                            f"{live_reply_buf} {clean_out}".strip()
                                            if (live_reply_buf and not live_reply_buf.endswith((" ", "\n")) and clean_out[0:1].isupper())
                                            else (live_reply_buf + clean_out)
                                        )[-560:]
                                        now_ov = time.monotonic()
                                        if now_ov - live_reply_overlay_at >= 0.22:
                                            live_reply_overlay_at = now_ov
                                            try:
                                                overlay_controller.show_answer(
                                                    "Live Voice",
                                                    live_reply_buf.strip(),
                                                    color="#38bdf8",
                                                    ttl_ms=7000,
                                                )
                                            except Exception:
                                                pass
                                if getattr(sc, "model_turn", None) and sc.model_turn.parts:
                                    for part in sc.model_turn.parts:
                                        if getattr(part, "inline_data", None) and part.inline_data.data:
                                            b64 = base64.b64encode(part.inline_data.data).decode("ascii")
                                            await _ws_send({"type": "audio", "data": b64})
                                        elif (
                                            not saw_output_transcription
                                            and getattr(part, "text", None)
                                            and not getattr(part, "thought", False)
                                        ):
                                            clean_pt = _clean_live_transcript(str(part.text))
                                            if clean_pt:
                                                await _ws_send({"type": "model_transcript", "text": clean_pt})
                                                live_reply_buf = (live_reply_buf + clean_pt)[-560:]
                                if getattr(sc, "turn_complete", False):
                                    user_turn_complete = True
                                    saw_output_transcription = False
                                    if live_reply_buf.strip():
                                        try:
                                            overlay_controller.show_answer(
                                                "Live Voice",
                                                live_reply_buf.strip(),
                                                color="#38bdf8",
                                                ttl_ms=8000,
                                            )
                                        except Exception:
                                            pass
                                    live_reply_buf = ""
                                    live_reply_overlay_at = 0.0
                                    await _ws_send({"type": "turn_complete"})

                            tc = getattr(resp, "tool_call", None)
                            if tc and getattr(tc, "function_calls", None):
                                responses: list[types.FunctionResponse] = []
                                for fc in tc.function_calls:
                                    fc_id = str(getattr(fc, "id", "") or "")
                                    if fc_id and fc_id in seen_tool_call_ids:
                                        continue
                                    if fc_id:
                                        seen_tool_call_ids.add(fc_id)
                                    fname = str(fc.name or "")
                                    fargs = dict(fc.args or {})
                                    res_obj: dict[str, Any] = {"ok": True}
                                    if fname == "trigger_skydive_desktop" and direct_result is not None and not user_words:
                                        # The model's later request for the same transcript is a receipt only.
                                        res_obj = direct_result
                                    elif fname == "trigger_skydive_desktop":
                                        words = user_words.strip() if time.monotonic() - user_words_at < 12 else ""
                                        goal = _voice_action_goal(str(fargs.get("goal", "")).strip(), words)
                                        fargs["goal"] = goal
                                        approval = _FAST_WA_CONFIRM_RE.fullmatch(words)
                                        if approval and get_pending_whatsapp_draft():
                                            fargs = {"goal": words, "mode": "act"}
                                        if get_pending_whatsapp_draft() and not approval and (
                                            _FAST_WA_CONFIRM_RE.fullmatch(goal)
                                            or re.match(r"^(?:confirm|send it|post it)\b", goal, re.I)
                                        ):
                                            res_obj = {"launched": False, "message": "No clear user confirmation. Ask for confirm or use the dashboard button."}
                                        else:
                                            user_words = ""
                                            user_words_at = 0.0
                                            user_turn_complete = False
                                            res_obj = await _execute_voice_desktop_trigger(
                                                fargs,
                                                user_id=user_id,
                                                session_speed_tier=session_speed_tier,
                                                ws_send=_ws_send,
                                            )
                                    elif fname == "verify_claim_in_vault":
                                        res_obj = {"found": False, "message": "Standalone Skydive mode (no local RAG vault connected)."}
                                    elif fname == "abort_skydive_desktop":
                                        reason = str(fargs.get("reason") or "Aborted via voice command")
                                        stopped = abort_all_active_sessions(reason)
                                        res_obj = {"aborted_count": stopped, "reason": reason}
                                        await _ws_send({"type": "aborted", "reason": reason})

                                    responses.append(
                                        types.FunctionResponse(
                                            id=fc.id,
                                            name=fname,
                                            response=res_obj,
                                        )
                                    )
                                if responses:
                                    async with gemini_send_lock:
                                        await live_session.send_tool_response(function_responses=responses)
                except asyncio.CancelledError:
                    pass
                except Exception as exc:
                    logger.warning("Skydive live gemini rx ended: %s", exc)
                    if not stop_signal.is_set():
                        await _ws_send(
                            {
                                "type": "error",
                                "message": f"Gemini Live stream dropped: {str(exc)[:180]}",
                                "fallback_recommended": True,
                            }
                        )
                    stop_signal.set()

            tasks = [
                asyncio.create_task(_browser_rx_loop()),
                asyncio.create_task(_desktop_video_loop()),
                asyncio.create_task(_gemini_rx_loop()),
            ]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            stop_signal.set()
            for t in pending:
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t
            for t in done:
                with contextlib.suppress(Exception):
                    await t

    except Exception as exc:
        logger.warning("Gemini Live session error: %s", exc)
        await _ws_send(
            {
                "type": "error",
                "message": str(exc)[:220],
                "fallback_recommended": True,
            }
        )
    finally:
        with contextlib.suppress(Exception):
            await websocket.close()
