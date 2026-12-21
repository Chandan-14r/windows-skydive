"""Intelligent Multi-Platform Social Post Organizer & Local Media Attacher.

Features:
- Parses natural commands like:
  "post to reddit, instagram and twitter about launching Windows Skydive with pics"
  "upload the latest screenshot to x"
  "post video from Videos to youtube and instagram"
- Organizes platform-specific Title, Body, Hashtags, and Subreddit via the user's
  configured AI provider (OpenAI-compatible / Groq / Gemini / Ollama) with a clean
  zero-key local fallback formatter.
- Discovers real local pictures, videos, and screenshots strictly inside approved
  Windows Known Folders (Pictures, Screenshots, Videos, Downloads, Desktop).
- Stages real media files using native Win32 CF_HDROP clipboard format (for instant
  Ctrl+V attachment in browser/desktop composers) and opens signed-in composers
  in new tabs. Never silently publishes publicly without user action.
"""

from __future__ import annotations

import ctypes
from datetime import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import struct
import sys
import time
from typing import Any
from urllib.parse import quote, quote_plus

from app.services import skydive_perception, skydive_providers, skydive_smart_intent, skydive_win32

logger = logging.getLogger(__name__)

IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
VIDEO_EXTS = frozenset({".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"})
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS

PLATFORM_META: dict[str, dict[str, Any]] = {
    "reddit": {
        "display_name": "Reddit",
        "max_chars": 40000,
        "title_limit": 300,
        "supports_media": True,
        "home_url": "https://www.reddit.com/submit",
        "note": "Review subreddit & attach image/video before clicking Post.",
    },
    "x": {
        "display_name": "X (Twitter)",
        "max_chars": 280,
        "title_limit": 0,
        "supports_media": True,
        "home_url": "https://x.com/intent/tweet",
        "note": "Press Ctrl+V in composer to paste staged media before posting.",
    },
    "instagram": {
        "display_name": "Instagram",
        "max_chars": 2200,
        "title_limit": 0,
        "supports_media": True,
        "home_url": "https://www.instagram.com/",
        "note": "Click + Create → Select from computer (or paste caption & upload media).",
    },
    "linkedin": {
        "display_name": "LinkedIn",
        "max_chars": 3000,
        "title_limit": 0,
        "supports_media": True,
        "home_url": "https://www.linkedin.com/feed/?shareActive=true",
        "note": "Attach media via photo/video icon or Ctrl+V, then review & post.",
    },
    "facebook": {
        "display_name": "Facebook",
        "max_chars": 63206,
        "title_limit": 0,
        "supports_media": True,
        "home_url": "https://www.facebook.com/",
        "note": "Click What's on your mind, paste caption & attach media.",
    },
    "threads": {
        "display_name": "Threads",
        "max_chars": 500,
        "title_limit": 0,
        "supports_media": True,
        "home_url": "https://www.threads.net/",
        "note": "Open new thread, paste text & attach media before posting.",
    },
    "bluesky": {
        "display_name": "Bluesky",
        "max_chars": 300,
        "title_limit": 0,
        "supports_media": True,
        "home_url": "https://bsky.app/",
        "note": "Open new post, paste text & attach media before posting.",
    },
    "youtube": {
        "display_name": "YouTube",
        "max_chars": 5000,
        "title_limit": 100,
        "supports_media": True,
        "home_url": "https://studio.youtube.com/",
        "note": "Click Create → Upload videos, paste title & description.",
    },
}

_PLATFORM_ALIASES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\breddit\b", re.I), "reddit"),
    (re.compile(r"\b(?:twitter|x\.com)\b|\bon\s+x\b|\bto\s+x\b|\btweet\b", re.I), "x"),
    (re.compile(r"\b(?:instagram|insta|ig)\b", re.I), "instagram"),
    (re.compile(r"\blinkedin\b", re.I), "linkedin"),
    (re.compile(r"\bfacebook\b|\bfb\b", re.I), "facebook"),
    (re.compile(r"\bthreads\b", re.I), "threads"),
    (re.compile(r"\b(?:bluesky|bsky)\b", re.I), "bluesky"),
    (re.compile(r"\byou\s*tube\b", re.I), "youtube"),
]

_FOLDER_HINTS: dict[str, str] = {
    "screenshot": "screenshots",
    "screenshots": "screenshots",
    "screen shot": "screenshots",
    "picture": "pictures",
    "pictures": "pictures",
    "photo": "pictures",
    "photos": "pictures",
    "gallery": "pictures",
    "video": "videos",
    "videos": "videos",
    "download": "downloads",
    "downloads": "downloads",
    "desktop": "desktop",
}


def get_approved_media_roots() -> list[tuple[str, Path]]:
    """Return approved Windows user media folders with friendly labels."""
    roots: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def _add(label: str, path: Path) -> None:
        try:
            if not path.is_dir():
                return
            key = str(path.resolve()).lower()
            if key not in seen:
                seen.add(key)
                roots.append((label, path.resolve()))
        except Exception:
            pass

    pics = Path(skydive_perception._get_known_folder_path("Pictures"))
    _add("screenshots", pics / "Screenshots")
    _add("pictures", pics)
    _add("videos", Path(skydive_perception._get_known_folder_path("Videos")))
    _add("downloads", Path(skydive_perception._get_known_folder_path("Downloads")))
    _add("desktop", Path(skydive_perception._get_known_folder_path("Desktop")))
    return roots


def is_safe_media_path(raw_path: str) -> Path | None:
    """Ensure a file path is an existing image/video strictly inside approved user media folders."""
    try:
        p = Path(raw_path).resolve()
        if not p.is_file() or p.suffix.lower() not in MEDIA_EXTS:
            return None
        for _lbl, root in get_approved_media_roots():
            try:
                p.relative_to(root)
                return p
            except ValueError:
                continue
        return None
    except Exception:
        return None


def _media_id(path: Path) -> str:
    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:12]


def discover_local_media(
    query: str = "",
    *,
    kind: str = "any",
    folder_hint: str = "",
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Intelligently locate real local photos, screenshots, and videos."""
    roots = get_approved_media_roots()
    if folder_hint:
        fh = folder_hint.lower().strip()
        filtered = [r for r in roots if r[0] == fh]
        if filtered:
            roots = filtered

    allowed_exts = IMAGE_EXTS if kind == "image" else (VIDEO_EXTS if kind == "video" else MEDIA_EXTS)
    q_clean = " ".join(re.findall(r"[a-z0-9]+", (query or "").lower()))
    q_tokens = [t for t in q_clean.split() if len(t) >= 2 and t not in {
        "the", "my", "add", "with", "pic", "pics", "picture", "pictures", "photo", "photos",
        "image", "images", "video", "videos", "latest", "recent", "newest", "last", "from",
        "and", "for", "about", "post", "upload", "attach", "some", "this", "that",
    }]

    candidates: list[tuple[float, dict[str, Any]]] = []
    seen_files: set[str] = set()
    now_ts = time.time()
    max_scanned = 500

    for label, root in roots:
        scanned = 0
        try:
            entries = sorted(
                root.iterdir(),
                key=lambda x: x.stat().st_mtime if x.exists() else 0.0,
                reverse=True,
            )
        except Exception:
            continue
        for p in entries:
            if scanned >= max_scanned:
                break
            try:
                if not p.is_file():
                    continue
                ext = p.suffix.lower()
                if ext not in allowed_exts:
                    continue
                resolved = str(p.resolve())
                rkey = resolved.lower()
                if rkey in seen_files:
                    continue
                seen_files.add(rkey)
                scanned += 1
                st = p.stat()
                stem_norm = " ".join(re.findall(r"[a-z0-9]+", p.stem.lower()))
                score = 0.0
                reason = "Recent"
                if q_tokens:
                    joined_q = " ".join(q_tokens)
                    if joined_q in stem_norm:
                        score += 100.0
                        reason = f"Matches '{joined_q}'"
                    else:
                        hits = sum(1 for tok in q_tokens if tok in stem_norm)
                        if hits:
                            score += (hits / len(q_tokens)) * 75.0
                            reason = f"Matches {hits}/{len(q_tokens)} keywords"
                        else:
                            fz = skydive_smart_intent._fuzzy_score(joined_q, stem_norm)
                            if fz >= 62.0:
                                score += fz * 0.65
                                reason = "Fuzzy filename match"
                # Small recency boost (newest files rise cleanly)
                age_days = max(0.0, (now_ts - st.st_mtime) / 86400.0)
                score += max(0.0, 25.0 - min(25.0, age_days * 0.5))
                if label == "screenshots" and ("screenshot" in (query or "").lower() or folder_hint == "screenshots"):
                    score += 35.0
                    reason = "Latest screenshot"
                candidates.append((
                    score,
                    {
                        "id": _media_id(p.resolve()),
                        "path": resolved,
                        "name": p.name,
                        "folder": label,
                        "kind": "video" if ext in VIDEO_EXTS else "image",
                        "size_bytes": int(st.st_size),
                        "modified_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                        "match_reason": reason,
                    },
                ))
            except Exception:
                continue

    candidates.sort(key=lambda pair: (pair[0], pair[1]["modified_at"]), reverse=True)
    return [item for _s, item in candidates[: max(1, min(40, int(limit)))]]


def parse_social_post_command(raw_text: str) -> dict[str, Any] | None:
    """Detect and parse multi-platform social posting commands cleanly."""
    text = " ".join((raw_text or "").split()).strip().rstrip(".!?")
    if not text:
        return None
    low = text.lower()
    # Must look like creating/sharing/uploading a post (never steal YouTube comment or WhatsApp msg!)
    if re.search(r"\b(?:whats[ '’]?app|comment|reply|dm|message|call)\b", low):
        return None
    is_post_intent = bool(re.search(
        r"\b(?:post|publish|share|upload|tweet|make\s+(?:a\s+)?(?:post|tweet)|create\s+(?:a\s+)?(?:post|tweet))\b",
        low,
    ))
    if not is_post_intent:
        return None

    matched_platforms: list[tuple[int, str]] = []
    seen_slugs: set[str] = set()
    for pat, slug in _PLATFORM_ALIASES:
        m = pat.search(text)
        if m and slug not in seen_slugs:
            seen_slugs.add(slug)
            matched_platforms.append((m.start(), slug))
    matched_platforms.sort(key=lambda pair: pair[0])
    platforms = [slug for _pos, slug in matched_platforms]

    sub_match = re.search(r"\b(r/[a-zA-Z0-9_]{2,24})\b", text)
    subreddit = sub_match.group(1) if sub_match else ""
    if subreddit and "reddit" not in platforms:
        platforms.insert(0, "reddit")

    # Support "post to all" / "post everywhere" / "social media"
    if not platforms and re.search(r"\b(?:all\s+(?:platforms|socials|social\s+media)|everywhere|social\s+media)\b", low):
        platforms = ["reddit", "x", "instagram", "linkedin"]
    if not platforms:
        return None

    media_wanted = bool(re.search(
        r"\b(?:pic|pics|picture|pictures|photo|photos|image|images|screenshot|screenshots|video|videos|clip|clips|media|attach|upload)\b",
        low,
    ))
    media_kind = "any"
    if re.search(r"\b(?:video|videos|clip|clips|mp4|reel|reels|short|shorts)\b", low) and not re.search(
        r"\b(?:pic|pics|picture|pictures|photo|photos|image|images|screenshot|screenshots)\b", low
    ):
        media_kind = "video"
    elif re.search(r"\b(?:pic|pics|picture|pictures|photo|photos|image|images|screenshot|screenshots|png|jpg)\b", low) and not re.search(
        r"\b(?:video|videos|clip|clips)\b", low
    ):
        media_kind = "image"

    folder_hint = ""
    for kw, folder in _FOLDER_HINTS.items():
        if re.search(rf"\b(?:from|in)\s+(?:my\s+)?{re.escape(kw)}\b", low):
            folder_hint = folder
            break
    if not folder_hint and re.search(r"\bscreenshots?\b", low):
        folder_hint = "screenshots"

    count_match = re.search(r"\b(\d+)\s+(?:pic|pics|picture|pictures|photo|photos|image|images|screenshot|screenshots|clip|clips|video|videos|files?)\b", low)
    media_count = max(1, min(10, int(count_match.group(1)))) if count_match else 1

    # Extract clean topic by stripping command & platform boilerplate
    topic = text
    m_about = re.search(r"\b(?:about|saying|that\s+says|caption(?:ed)?|text|body|for)\s+(.+)$", text, re.I)
    if m_about:
        topic = m_about.group(1).strip()
    topic = re.sub(
        r"\s+(?:with|and\s+add|adding|attaching|including)\s+(?:my\s+|the\s+|some\s+|all\s+|\d+\s+)?(?:latest\s+|recent\s+)?(?:pic|pics|picture|pictures|photo|photos|image|images|screenshot|screenshots|video|videos|media|files?)(?:\s+from\s+(?:my\s+)?[a-z]+)?.*$",
        "",
        topic,
        flags=re.I,
    ).strip()
    topic = re.sub(r"^(?:(?:hey|ok)\s+skydive[, ]+)?(?:please\s+)?(?:post|publish|share|upload|tweet|make\s+(?:a\s+)?post|create\s+(?:a\s+)?post)\s+", "", topic, flags=re.I).strip()
    topic = re.sub(r"^(?:to|on|in|into)\s+(?:reddit|instagram|insta|ig|twitter|x|linkedin|facebook|fb|threads|bluesky|bsky|youtube|r/[a-zA-Z0-9_]+|and|,|\s)+", "", topic, flags=re.I).strip()
    topic = topic.strip(" \"'“”:-")
    if not topic:
        topic = text

    return {
        "kind": "social_post",
        "platforms": platforms,
        "topic": topic,
        "subreddit": subreddit,
        "media_wanted": media_wanted,
        "media_kind": media_kind,
        "folder_hint": folder_hint,
        "media_query": topic if media_wanted else "",
        "media_count": media_count,
    }


def _extract_hashtags(topic: str, limit: int = 5) -> list[str]:
    stop = {
        "about", "with", "from", "that", "this", "have", "your", "just", "into", "will",
        "they", "them", "been", "also", "very", "more", "some", "make", "like", "what",
        "when", "where", "which", "would", "could", "should", "post", "share", "launch",
    }
    words = re.findall(r"[A-Za-z][A-Za-z0-9]{2,20}", topic)
    tags: list[str] = []
    seen: set[str] = set()
    for w in words:
        lw = w.lower()
        if lw in stop or lw in seen:
            continue
        seen.add(lw)
        tags.append(f"#{w.capitalize()}")
        if len(tags) >= limit:
            break
    return tags or ["#Windows", "#Productivity", "#AI"]


def _build_composer_url(platform: str, title: str, body: str, subreddit: str = "") -> str:
    if platform == "reddit":
        base = f"https://www.reddit.com/{subreddit.strip('/')}/submit" if subreddit.startswith("r/") else "https://www.reddit.com/submit"
        return f"{base}?title={quote_plus(title[:280])}&text={quote_plus(body[:2000])}"
    if platform == "x":
        return f"https://x.com/intent/tweet?text={quote(body[:280])}"
    return PLATFORM_META.get(platform, {}).get("home_url", "https://www.google.com/")


def _fallback_draft(platform: str, topic: str, subreddit: str, media_items: list[dict[str, Any]]) -> dict[str, Any]:
    meta = PLATFORM_META[platform]
    clean_topic = topic.strip() or "New update"
    tags = _extract_hashtags(clean_topic, 5 if platform == "instagram" else 3)
    tag_line = " ".join(tags)
    title = ""
    if platform == "reddit":
        title = clean_topic[:100].rstrip(".")
        body = f"{clean_topic}\n\nHappy to hear your feedback and answer any questions!"
        if media_items:
            body += f"\n\n*(Attach selected media: {', '.join(m['name'] for m in media_items)})*"
        sub = subreddit or "r/opensource"
    elif platform == "x":
        body = f"{clean_topic}\n\n{tag_line}".strip()
        if len(body) > 280:
            body = clean_topic[: 276 - len(tag_line)].rstrip() + "... " + tag_line if len(tag_line) < 60 else clean_topic[:277] + "..."
        sub = ""
    elif platform == "instagram":
        body = f"{clean_topic}\n\n.\n.\n{tag_line}"
        sub = ""
    elif platform == "linkedin":
        body = (
            f"Excited to share: {clean_topic}\n\n"
            f"• Focused on speed, reliability, and real-world usability.\n"
            f"• Open to thoughts, suggestions, and feedback from the community.\n\n"
            f"{tag_line}"
        )
        sub = ""
    elif platform == "youtube":
        title = clean_topic[:95]
        body = f"{clean_topic}\n\n{tag_line}"
        sub = ""
    else:
        body = f"{clean_topic}\n\n{tag_line}"[: meta["max_chars"]]
        sub = ""

    return {
        "platform": platform,
        "display_name": meta["display_name"],
        "title": title,
        "body": body,
        "hashtags": tags,
        "subreddit": sub,
        "character_limit": meta["max_chars"],
        "character_count": len(body),
        "composer_url": _build_composer_url(platform, title, body, sub),
        "media_paths": [m["path"] for m in media_items],
        "media_note": meta["note"],
    }


def _try_parse_json_dict(raw: str) -> dict[str, Any] | None:
    s = (raw or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I | re.S).strip()
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None
    return None


def organize_social_posts(
    topic: str,
    platforms: list[str],
    *,
    subreddit: str = "",
    tone: str = "engaging",
    media_wanted: bool = False,
    media_kind: str = "any",
    folder_hint: str = "",
    media_query: str = "",
    media_count: int = 1,
    media_paths: list[str] | None = None,
    provider: str = "auto",
    model: str = "",
) -> dict[str, Any]:
    """Organize platform-tailored social posts and discover/attach matching local media."""
    t0 = time.perf_counter()
    valid_platforms = [p.lower().strip() for p in platforms if p.lower().strip() in PLATFORM_META]
    if not valid_platforms:
        valid_platforms = ["reddit", "x", "instagram"]
    valid_platforms = list(dict.fromkeys(valid_platforms))

    selected_media: list[dict[str, Any]] = []
    if media_paths:
        for raw_p in media_paths[:10]:
            safe = is_safe_media_path(raw_p)
            if safe:
                st = safe.stat()
                selected_media.append({
                    "id": _media_id(safe),
                    "path": str(safe),
                    "name": safe.name,
                    "folder": safe.parent.name.lower(),
                    "kind": "video" if safe.suffix.lower() in VIDEO_EXTS else "image",
                    "size_bytes": int(st.st_size),
                    "modified_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                    "match_reason": "Selected",
                })
    elif media_wanted:
        selected_media = discover_local_media(
            media_query or topic,
            kind=media_kind,
            folder_hint=folder_hint,
            limit=max(1, min(6, media_count)),
        )

    # Always provide a few recent suggestions so the user can attach pics/videos effortlessly
    suggested_media = discover_local_media(
        media_query or topic,
        kind=media_kind,
        folder_hint=folder_hint,
        limit=12,
    )

    ai_drafts_map: dict[str, dict[str, Any]] = {}
    used_provider = "local-formatter"
    used_model = "deterministic"

    # Attempt smart AI organization via user's configured OpenAI-compat / Gemini / Ollama stack
    schema_hint = {
        p: {
            "title": "compelling title (required for reddit/youtube, else empty string)",
            "body": f"ready-to-post copy within {PLATFORM_META[p]['max_chars']} chars",
            "hashtags": ["#Tag1", "#Tag2"],
            "subreddit": "r/relevant (only for reddit, else empty string)",
        }
        for p in valid_platforms
    }
    instruction = (
        f"You are an expert social media strategist. Organize a polished, authentic, platform-native post "
        f"for each requested platform ({', '.join(valid_platforms)}). "
        f"Tone: {tone}. "
        f"{('Preferred subreddit: ' + subreddit + '. ') if subreddit else ''}"
        f"{('Attached local media filenames: ' + ', '.join(m['name'] for m in selected_media) + '. ') if selected_media else ''}"
        "Respond with ONLY valid JSON matching this exact object shape (no markdown fences, no commentary):\n"
        + json.dumps(schema_hint)
    )
    ai_res = skydive_providers.compose_text_sync(
        topic,
        instruction=instruction,
        mode="compose",
        tone=tone,
        provider=provider,
        model=model,
    )
    if ai_res.get("ok") and ai_res.get("text"):
        parsed_json = _try_parse_json_dict(str(ai_res["text"]))
        if parsed_json:
            ai_drafts_map = parsed_json
            used_provider = str(ai_res.get("provider") or "ai")
            used_model = str(ai_res.get("model") or "")

    drafts: list[dict[str, Any]] = []
    for p in valid_platforms:
        fb = _fallback_draft(p, topic, subreddit, selected_media)
        raw_p = ai_drafts_map.get(p) if isinstance(ai_drafts_map.get(p), dict) else None
        if raw_p and isinstance(raw_p.get("body"), str) and raw_p["body"].strip():
            title = str(raw_p.get("title") or fb["title"]).strip()[: PLATFORM_META[p]["title_limit"] or 300]
            body = str(raw_p["body"]).strip()[: PLATFORM_META[p]["max_chars"]]
            tags = [
                str(t).strip() if str(t).strip().startswith("#") else f"#{str(t).strip()}"
                for t in (raw_p.get("hashtags") or fb["hashtags"])
                if str(t).strip()
            ][:10]
            sub = str(raw_p.get("subreddit") or subreddit or fb["subreddit"]).strip() if p == "reddit" else ""
            if sub and not sub.startswith("r/"):
                sub = "r/" + sub.lstrip("/")
            drafts.append({
                "platform": p,
                "display_name": PLATFORM_META[p]["display_name"],
                "title": title,
                "body": body,
                "hashtags": tags,
                "subreddit": sub,
                "character_limit": PLATFORM_META[p]["max_chars"],
                "character_count": len(body),
                "composer_url": _build_composer_url(p, title, body, sub),
                "media_paths": [m["path"] for m in selected_media],
                "media_note": PLATFORM_META[p]["note"],
            })
        else:
            drafts.append(fb)

    return {
        "ok": True,
        "topic": topic,
        "provider": used_provider,
        "model": used_model,
        "latency_ms": int((time.perf_counter() - t0) * 1000),
        "drafts": drafts,
        "selected_media": selected_media,
        "suggested_media": suggested_media,
    }


def copy_media_files_to_clipboard_cf_hdrop(raw_paths: list[str]) -> dict[str, Any]:
    """Place validated local image/video files onto the Windows clipboard as CF_HDROP (Ctrl+V ready)."""
    safe_paths: list[Path] = []
    for rp in raw_paths[:10]:
        sp = is_safe_media_path(rp)
        if sp is not None:
            safe_paths.append(sp)
    if not safe_paths:
        return {"ok": False, "copied": 0, "error": "No valid media files in approved Pictures/Videos/Downloads/Desktop folders."}
    if sys.platform != "win32" or os.environ.get("PYTEST_CURRENT_TEST"):
        return {"ok": True, "copied": len(safe_paths), "files": [str(p) for p in safe_paths], "simulated": True}

    CF_HDROP = 15
    GMEM_MOVEABLE = 0x0002
    # DROPFILES struct: pFiles (DWORD=20), pt.x (LONG), pt.y (LONG), fNC (BOOL), fWide (BOOL=1)
    header = struct.pack("<IiiiI", 20, 0, 0, 0, 1)
    file_list = ("\0".join(str(p) for p in safe_paths) + "\0\0").encode("utf-16-le")
    payload = header + file_list

    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p

    if not user32.OpenClipboard(None):
        return {"ok": False, "copied": 0, "error": "Could not open Windows clipboard."}
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(payload))
        if not hmem:
            return {"ok": False, "copied": 0, "error": "Clipboard memory allocation failed."}
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            return {"ok": False, "copied": 0, "error": "Clipboard memory lock failed."}
        ctypes.memmove(ptr, payload, len(payload))
        kernel32.GlobalUnlock(hmem)
        if not user32.SetClipboardData(CF_HDROP, hmem):
            return {"ok": False, "copied": 0, "error": "SetClipboardData(CF_HDROP) failed."}
        return {"ok": True, "copied": len(safe_paths), "files": [str(p) for p in safe_paths]}
    finally:
        user32.CloseClipboard()


def stage_and_open_social_post(
    platform: str,
    title: str,
    body: str,
    *,
    subreddit: str = "",
    media_paths: list[str] | None = None,
    open_browser: bool = True,
    copy_mode: str = "auto",
) -> dict[str, Any]:
    """Open the platform composer in default browser and stage text or CF_HDROP media on clipboard.

    Never clicks the public Post/Publish button silently.
    """
    p = (platform or "").lower().strip()
    if p not in PLATFORM_META:
        return {"ok": False, "error": f"Unsupported platform: {platform}"}
    url = _build_composer_url(p, title, body, subreddit)
    staged_media: list[str] = []
    clipboard_status = "none"

    if media_paths and copy_mode in ("media", "auto"):
        clip_res = copy_media_files_to_clipboard_cf_hdrop(media_paths)
        if clip_res.get("ok"):
            staged_media = list(clip_res.get("files") or [])
            clipboard_status = "media_cf_hdrop"

    if copy_mode == "text" or (copy_mode == "auto" and not staged_media):
        try:
            import pyperclip
            full_text = f"{title}\n\n{body}".strip() if (title and p not in ("reddit", "x")) else body
            pyperclip.copy(full_text)
            clipboard_status = "text"
        except Exception:
            pass

    opened = False
    if open_browser and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            res = skydive_win32.launch_target(url)
            opened = bool(res.get("ok", True))
        except Exception as exc:
            logger.debug("Could not open composer URL: %s", exc)
    elif open_browser:
        opened = True

    return {
        "ok": True,
        "platform": p,
        "display_name": PLATFORM_META[p]["display_name"],
        "composer_url": url,
        "opened_browser": opened,
        "clipboard_status": clipboard_status,
        "staged_media": staged_media,
        "note": (
            f"Opened {PLATFORM_META[p]['display_name']} composer with {len(staged_media)} media file(s) staged on clipboard — press Ctrl+V to attach, review, and post."
            if staged_media
            else f"Opened {PLATFORM_META[p]['display_name']} composer and copied organized text to clipboard — review and post."
        ),
    }
