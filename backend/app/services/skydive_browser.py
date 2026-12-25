"""Deterministic routing for browser commands. Does not inspect cookies or credentials."""
from __future__ import annotations

import re
from urllib.parse import quote_plus, parse_qs, urlsplit

_SITES = {
    "chatgpt": "chatgpt.com", "openai": "openai.com", "gemini": "gemini.google.com",
    "googlegemini": "gemini.google.com", "claude": "claude.ai", "perplexity": "www.perplexity.ai",
    "copilot": "copilot.microsoft.com", "grok": "grok.com", "deepseek": "chat.deepseek.com",
    "github": "github.com", "gitlab": "gitlab.com", "stackoverflow": "stackoverflow.com",
    "x": "x.com", "twitter": "x.com", "linkedin": "www.linkedin.com",
    "youtube": "www.youtube.com", "instagram": "www.instagram.com", "facebook": "www.facebook.com",
    "reddit": "www.reddit.com", "whatsappweb": "web.whatsapp.com", "discordweb": "discord.com/app",
    "google": "www.google.com", "gmail": "mail.google.com", "googledrive": "drive.google.com",
    "googlemaps": "maps.google.com", "googledocs": "docs.google.com", "googlesheets": "sheets.google.com",
    "googlemeet": "meet.google.com", "googlecalendar": "calendar.google.com", "googlephotos": "photos.google.com",
    "youtubemusic": "music.youtube.com", "youtubestudio": "studio.youtube.com",
    "outlook": "outlook.live.com", "onedrive": "onedrive.live.com", "microsoft": "www.microsoft.com",
    "notion": "www.notion.so", "canva": "www.canva.com", "figma": "www.figma.com",
    "spotifyweb": "open.spotify.com", "twitch": "www.twitch.tv", "pinterest": "www.pinterest.com",
    "medium": "medium.com", "quora": "www.quora.com", "tiktok": "www.tiktok.com",
    "huggingface": "huggingface.co", "vercel": "vercel.com", "npm": "www.npmjs.com",
    "leetcode": "leetcode.com", "hackerrank": "www.hackerrank.com", "kaggle": "www.kaggle.com",
    "googlenews": "news.google.com", "googletranslate": "translate.google.com",
    "googleclassroom": "classroom.google.com", "googlecolab": "colab.research.google.com",
    "wikipedia": "www.wikipedia.org", "amazon": "www.amazon.in", "flipkart": "www.flipkart.com",
    "netflix": "www.netflix.com", "bing": "www.bing.com", "duckduckgo": "duckduckgo.com",
    "physicswallah": "www.pw.live", "pw": "www.pw.live", "pwlive": "www.pw.live",
    "unacademy": "unacademy.com", "vedantu": "www.vedantu.com", "byjus": "byjus.com",
    "geeksforgeeks": "www.geeksforgeeks.org", "gfg": "www.geeksforgeeks.org",
    "codechef": "www.codechef.com", "codeforces": "codeforces.com",
    "coursera": "www.coursera.org", "udemy": "www.udemy.com",
    "hotstar": "www.hotstar.com", "jiocinema": "www.jiocinema.com",
    "primevideo": "www.primevideo.com", "swiggy": "www.swiggy.com",
    "zomato": "www.zomato.com", "irctc": "www.irctc.co.in",
    "internshala": "internshala.com", "nptel": "nptel.ac.in", "swayam": "swayam.gov.in",
    "zerodha": "zerodha.com", "kite": "kite.zerodha.com", "groww": "groww.in",
    "myntra": "www.myntra.com", "meesho": "www.meesho.com", "ajio": "www.ajio.com",
    "linear": "linear.app", "excalidraw": "excalidraw.com", "codepen": "codepen.io",
    "supabase": "supabase.com", "cloudflare": "www.cloudflare.com", "railway": "railway.app",
    "render": "render.com", "netlify": "www.netlify.com", "replit": "replit.com",
    "overleaf": "www.overleaf.com", "arxiv": "arxiv.org", "scholar": "scholar.google.com",
    "googlescholar": "scholar.google.com", "pubmed": "pubmed.ncbi.nlm.nih.gov",
    "duolingo": "www.duolingo.com", "khanacademy": "www.khanacademy.org",
    "crunchyroll": "www.crunchyroll.com", "chess": "www.chess.com", "lichess": "lichess.org",
    "cricbuzz": "www.cricbuzz.com", "espncricinfo": "www.espncricinfo.com",
    "imdb": "www.imdb.com", "letterboxd": "letterboxd.com", "goodreads": "www.goodreads.com",
    "tradingview": "www.tradingview.com", "substack": "substack.com",
    "producthunt": "www.producthunt.com", "hackernews": "news.ycombinator.com",
    "behance": "www.behance.net", "dribbble": "dribbble.com", "jiosaavn": "www.jiosaavn.com",
    "soundcloud": "soundcloud.com", "makemytrip": "www.makemytrip.com",
    "airbnb": "www.airbnb.co.in", "booking": "www.booking.com",
    "paytm": "paytm.com", "phonepe": "www.phonepe.com", "steam": "store.steampowered.com",
    "devto": "dev.to", "hashnode": "hashnode.com", "dockerhub": "hub.docker.com",
    "pypi": "pypi.org", "mdn": "developer.mozilla.org", "w3schools": "www.w3schools.com",
}
_SEARCH = {
    "reddit": "https://www.reddit.com/search/?q=",
    "stackoverflow": "https://stackoverflow.com/search?q=",
    "amazon": "https://www.amazon.in/s?k=",
    "youtube": "https://www.youtube.com/results?search_query=",
    "github": "https://github.com/search?type=repositories&q=",
    "google": "https://www.google.com/search?q=",
    "bing": "https://www.bing.com/search?q=",
    "duckduckgo": "https://duckduckgo.com/?q=",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search=",
    "chatgpt": "https://chatgpt.com/?q=",
    "perplexity": "https://www.perplexity.ai/search?q=",
}
_BROWSER = r"(?:(?:microsoft )?edge|(?:google )?chrome|(?:mozilla )?firefox|brave|(?:web )?browser|new tab)"
_REPOS = r"(?:repos?|repositories|repository)"
_NAV = r"open|launch|visit|go to|navigate to|browse(?: to)?|show(?: me)?|take me to|bring up|head to|pull up"
_QUERY = r"search(?: the web)?(?: for)?|look up|google|bing|find"
_LINK = r"(?:search )?(?:results?|links?|websites?)"
_CHAIN = re.compile(r"(?:,? (?:and |and then |then )|; *)(?:click|tap|open|follow)(?: on)? (.+)$", re.I)


def direct_url(query: str) -> str | None:
    q = re.sub(r"^(?:the )| (?:website|site|homepage|home page)$", "", query, flags=re.I)
    if q.lower().startswith("my ") and q[3:].lower().replace(" ", "") in _SITES:
        q = q[3:]
    key = q.lower().replace(" ", "")
    if key in _SITES:
        return "https://" + _SITES[key] + "/"
    # Tolerate single short STT noise prefix before a known site (e.g. "DP DeepSeek" -> "deepseek")
    noise_m = re.fullmatch(r"(?:dp|db|dd|di|uh|um|er|ah)\s+(.+)", q, re.I)
    if noise_m:
        nk = noise_m[1].lower().replace(" ", "")
        if nk in _SITES:
            return "https://" + _SITES[nk] + "/"
    if re.fullmatch(r"(?:my|our) (?:git ?hub )?(?:repos?|repositories|repository)(?: on git ?hub)?", q, re.I):
        return "https://github.com/repos"
    # Never infer an owner from the Windows login, git config or another user's URL.
    slug = re.fullmatch(r"(?:git ?hub (?:repo(?:sitory)? )?)?([\w-]+/[\w.-]+)(?: on git ?hub)?", q, re.I)
    if slug and " " in q and slug[1].split("/")[1] not in (".", ".."):
        return "https://github.com/" + slug[1]
    personal_name = re.fullmatch(rf"my (.+?) {_REPOS} on git ?hub|my {_REPOS} (?:called |named )?(.+?) on git ?hub", q, re.I)
    if personal_name:
        return "https://github.com/repos?q=" + quote_plus(personal_name[1] or personal_name[2])
    named = re.fullmatch(rf"my git ?hub (.+) {_REPOS}", q, re.I)
    if named:
        return "https://github.com/repos?q=" + quote_plus(named[1])
    personal = re.fullmatch(rf"(.+) (?:in|on) my git ?hub {_REPOS}", q, re.I)
    if personal:
        return "https://github.com/repos?q=" + quote_plus(personal[1])
    repo = re.fullmatch(
        rf"(?:my )?git ?hub {_REPOS}(?: (?:named |called |for )?(.+))?"
        rf"|(?:my )?{_REPOS} on git ?hub", q, re.I)
    if repo:
        name = repo[1]
        if not name:
            return "https://github.com/repos"
        if re.fullmatch(r"[\w-]+/[\w.-]+", name) and name.split("/")[1] not in (".", ".."):
            return "https://github.com/" + name
        if q.lower().startswith("my "):
            return "https://github.com/repos?q=" + quote_plus(name)
        return _SEARCH["github"] + quote_plus(name)
    # Exclude local files, Windows paths, arbitrary schemes and extra command-line arguments.
    if re.fullmatch(r'https?://[^\s"\\]+', q, re.I):
        return None if is_lookalike_spoof_host(urlsplit(q).hostname or "") else q
    if re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:[/?#][^\s"\\]*)?', q, re.I):
        if not re.search(r"\.(?:exe|bat|cmd|ps1|pdf|docx?|xlsx?|txt|py|js|jpg|png|zip)$", q, re.I):
            host = urlsplit("https://" + q).hostname or ""
            return None if is_lookalike_spoof_host(host) else "https://" + q
    return None


_KNOWN_BRAND_TLDS = frozenset({
    "github.com", "google.com", "youtube.com", "microsoft.com", "apple.com",
    "amazon.com", "amazon.in", "paypal.com", "facebook.com", "instagram.com",
    "whatsapp.com", "linkedin.com", "openai.com", "chatgpt.com", "claude.ai",
    "x.com", "twitter.com", "reddit.com", "netflix.com",
})
_SITE_CACHE_LOCK = None
_RESOLVED_SITE_CACHE: dict[str, str] = {}
_CACHE_LOADED = False
_BLOCKED_SITE_WORDS = frozenset({
    "popup", "pop-up", "modal", "dialog", "dialogue", "menu", "settings", "setting",
    "folder", "folders", "file", "files", "tab", "tabs", "window", "windows", "app", "apps",
    "screenshot", "screenshots", "downloads", "download", "desktop", "documents", "document",
    "pictures", "picture", "photos", "photo", "music", "videos", "video", "bookmark", "bookmarks",
    "link", "links", "post", "posts", "tweet", "tweets", "result", "results", "chat", "chats",
    "message", "messages", "email", "emails", "camera", "mic", "microphone", "calculator",
    "notepad", "browser", "panel", "sidebar", "drawer", "console", "terminal", "editor",
    "explorer", "manager", "control", "task", "recycle", "bin", "this", "that", "it", "here",
    "there", "door", "page", "screen", "home", "back", "forward", "previous", "next",
})


def is_lookalike_spoof_host(hostname: str) -> bool:
    """Reject spoofed subdomains like github.com.example.net or paypal.com.evil.org."""
    h = (hostname or "").strip().lower().rstrip(".")
    if not h:
        return False
    for brand in _KNOWN_BRAND_TLDS:
        if h != brand and not h.endswith("." + brand) and (brand + ".") in h:
            return True
    return False


def _cache_file_path():
    from pathlib import Path
    try:
        from app.config import settings
        base = Path(str(getattr(settings, "data_dir", "") or "data"))
    except Exception:
        base = Path("data")
    return base / "site_cache.json"


def _load_site_cache() -> dict[str, str]:
    global _CACHE_LOADED
    if _CACHE_LOADED:
        return _RESOLVED_SITE_CACHE
    _CACHE_LOADED = True
    try:
        import json
        p = _cache_file_path()
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(k, str) and isinstance(v, str) and safe_destination(v):
                        _RESOLVED_SITE_CACHE[k.lower()] = v
    except Exception:
        pass
    return _RESOLVED_SITE_CACHE


def _save_site_cache(key: str, url: str) -> None:
    if not safe_destination(url):
        return
    try:
        import json
        cache = _load_site_cache()
        cache[key.lower()] = url
        p = _cache_file_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        # Keep cache bounded to 250 entries
        if len(cache) > 250:
            oldest = list(cache.keys())[0]
            cache.pop(oldest, None)
        p.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except Exception:
        pass


def parse_universal_site_request(text: str) -> str | None:
    """Detect single-target 'Open/Visit/Go to <any site name>' candidates without swallowing OS/UI commands."""
    raw = " ".join((text or "").split()).rstrip(".!?")
    raw = re.sub(r"^(?:(?:(?:hey |ok )?(?:sky ?dive|veritas)|please|could you|would you|can you)[, ]+)+", "", raw, flags=re.I)
    raw = re.sub(r",? please$", "", raw, flags=re.I).strip()
    m = re.fullmatch(rf"(?:{_NAV})\s+(?:the\s+|my\s+)?(.+)", raw, re.I)
    if not m:
        return None
    target = m[1].strip("\"' ").strip()
    target = re.sub(r"\s+(?:website|web\s*site|site|web\s*app|homepage|home\s*page)$", "", target, flags=re.I).strip()
    if not target or len(target) > 48:
        return None
    words = target.lower().split()
    if len(words) > 4:
        return None
    if re.search(r"[\\/:;@#]|(?:\.(?:exe|bat|cmd|ps1|pdf|docx?|xlsx?|txt|py|js|ts|png|jpe?g|mp4|zip))$", target, re.I):
        return None
    if re.search(r"\b(?:and|then|in|on|from|for|with|to|into|desktop)\b", target, re.I):
        return None
    if any(w in _BLOCKED_SITE_WORDS for w in words):
        return None
    # Reject single short generic verbs/adjectives
    if len(words) == 1 and len(words[0]) < 2:
        return None
    return target


def _unwrap_ddg_url(href: str) -> str:
    """Extract the real target HTTPS URL from a DuckDuckGo HTML redirect link."""
    import html as _html
    raw = _html.unescape(href or "").strip()
    if raw.startswith("//"):
        raw = "https:" + raw
    parts = urlsplit(raw)
    if "duckduckgo.com" in (parts.hostname or "").lower() and "/l/" in parts.path:
        uddg = parse_qs(parts.query).get("uddg", [""])[0]
        if uddg:
            raw = uddg
    return raw


def resolve_official_site_url(query: str, *, timeout_sec: float = 1.6) -> tuple[str | None, str]:
    """Resolve ANY website name to its verified official HTTPS URL (cached + DDG lookup, zero CAPTCHA bypass).

    Returns (url, source) where source is one of: 'direct', 'cache', 'live_search', or 'search_fallback'.
    """
    cleaned = re.sub(r"^(?:dp|db|dd|di|uh|um|er|ah)\s+", "", " ".join((query or "").split()), flags=re.I).strip()
    cleaned = re.sub(r"\s+(?:website|web\s*site|site|homepage|home\s*page)$", "", cleaned, flags=re.I).strip()
    if not cleaned:
        return None, "search_fallback"
    direct = direct_url(cleaned)
    if direct and safe_destination(direct):
        return direct, "direct"

    cache_key = re.sub(r"[^a-z0-9]+", "", cleaned.lower())
    cache = _load_site_cache()
    if cache_key and cache_key in cache:
        return cache[cache_key], "cache"

    # Safe live official-site lookup via DuckDuckGo HTML (never bypasses CAPTCHAs or non-200 responses)
    tokens = [t for t in re.findall(r"[a-z0-9]+", cleaned.lower()) if len(t) >= 2]
    try:
        import urllib.request
        ddg_url = f"https://html.duckduckgo.com/html/?q={quote_plus(cleaned + ' official site')}"
        req = urllib.request.Request(
            ddg_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            if getattr(resp, "status", 200) != 200:
                return None, "search_fallback"
            body = resp.read(160_000).decode("utf-8", errors="ignore")
        low_body = body.lower()
        if any(marker in low_body for marker in ("captcha", "anomaly-modal", "bots use duckduckgo")):
            return None, "search_fallback"
        for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', body, re.I | re.S):
            candidate = _unwrap_ddg_url(m.group(1))
            if not candidate.lower().startswith("https://") or not safe_destination(candidate):
                continue
            host = (urlsplit(candidate).hostname or "").lower().removeprefix("www.")
            if not host or "duckduckgo.com" in host or is_lookalike_spoof_host(host):
                continue
            title_txt = re.sub(r"<[^>]+>", " ", m.group(2)).lower()
            host_flat = re.sub(r"[^a-z0-9]+", "", host)
            if tokens and (all(t in host_flat for t in tokens[:2]) or any(t in host_flat for t in tokens) and all(t in (host_flat + " " + title_txt) for t in tokens)):
                # Normalize to clean origin root when user asked for the site homepage
                parsed_c = urlsplit(candidate)
                root_url = f"https://{parsed_c.hostname}/" if len(parsed_c.path.strip("/")) == 0 else candidate
                if cache_key:
                    _save_site_cache(cache_key, root_url)
                return root_url, "live_search"
    except Exception:
        pass
    return None, "search_fallback"


def browser_url(query: str, verb: str) -> str:
    q = query.strip().strip("\"'")
    direct = direct_url(q)
    if direct:
        return direct
    engines = "|".join(_SEARCH)
    site = re.fullmatch(rf"(?:(?:on|in) )?({engines}) for (.+)", q, re.I)
    suffix = re.fullmatch(rf"(.+) (?:on|in|using|via) ({engines})", q, re.I)
    if site:
        engine, q = site.groups()
    elif suffix:
        q, engine = suffix.groups()
    else:
        engine = "bing" if verb.lower() == "bing" else "google"
    return _SEARCH[engine.lower()] + quote_plus(q)


def link_request(text: str) -> str | None:
    text = re.sub(r" (?:on|in) (?:the )?current (?:window|screen|page)$", "", text, flags=re.I)
    short = re.fullmatch(r"(?:(?:open|click(?: on)?|select|choose|follow|tap) )?(?:the )?(first|second|third|fourth|fifth|\d+(?:st|nd|rd|th)) one", text, re.I)
    if short:
        return short[1] + " result"
    number = re.fullmatch(r"(?:open|click(?: on)?|select|choose|follow|tap) (?:the )?(?:search )?(?:link|result) (?:number )?(\d+|one|two|three|four|five)", text, re.I)
    if number:
        word = number[1].lower()
        return str(word if word.isdigit() else "one two three four five".split().index(word)+1) + " result"
    if re.fullmatch(r"(?:(?:go to|show|open|click(?: on)?) (?:the )?)?(next|previous) page", text, re.I):
        return " ".join(text.lower().split()[-2:])
    match = re.fullmatch(r"(?:click(?: on)?|tap(?: on)?|open|follow|select) (?:the )?(.+)", text, re.I)
    if not match:
        return None
    label = re.sub(r" (?:on|from|in) (?:the )?(?:search results|results page|current (?:page|window)|web ?page)$",
                   "", match[1], flags=re.I)
    if re.fullmatch(r"(?:next(?: page)?|(?:first|second|third|fourth|fifth|\d+(?:st|nd|rd|th)?) (?:search )?(?:link|result|website))", label, re.I):
        return label
    if text.lower().startswith(("click", "tap")) and label.lower().endswith(" website"):
        return label[:-8].strip()
    named = re.fullmatch(r"(?:link|result) (?:called |named |for |to )?(.+)|(.+) (?:link|(?:search )?result)", label, re.I)
    return (named[1] or named[2]).strip("\"'") if named else None


def parse_followup_destination(text: str) -> dict | None:
    """Parse short follow-up destination fragments like 'in ChatGPT', 'on YouTube', or 'in Edge'."""
    cleaned = " ".join((text or "").split()).rstrip(".!?").strip()
    cleaned = re.sub(
        r"^(?:(?:(?:hey |ok )?(?:sky ?dive|veritas)|please|actually|no|sorry|i meant|do it|search|try|ask|open it|look it up)[, ]+)+",
        "",
        cleaned,
        flags=re.I,
    ).strip()
    m = re.fullmatch(r"(?:in|on|using|via|with)\s+(?:the\s+|my\s+)?(.{1,36})", cleaned, re.I)
    if not m:
        return None
    dest = m[1].strip("\"' ").strip()
    browser_m = re.fullmatch(rf"({_BROWSER})", dest, re.I)
    if browser_m:
        return {"kind": "browser", "target": browser_m[1].lower()}
    key = re.sub(r"\s+", "", dest.lower())
    if key in _SEARCH:
        return {"kind": "search_site", "target": key}
    if key in _SITES:
        return {"kind": "site", "target": key, "url": "https://" + _SITES[key] + "/"}
    return None


def parse_browser(text: str) -> dict | None:
    """Leave unrelated desktop actions and unsupported multi-step goals to the engine."""
    text = " ".join(text.split()).rstrip(".!?")
    text = re.sub(r"^(?:(?:(?:hey |ok )?(?:sky ?dive|veritas)|please|could you|would you|can you|now|then|okay)[, ]+)+", "", text, flags=re.I)
    text = re.sub(r",? please$", "", text, flags=re.I)
    text = re.sub(r"\b(git hub|you tube|duck duck go|stack overflow)\b(?= (?:for |and |repos?\b|repositor)|$)",
                  lambda m: m[0].replace(" ", ""), text, flags=re.I)
    text = re.sub(r" (?:in|on) (?:a )?new (?:browser )?tab$", "", text.rstrip(".!?"), flags=re.I)
    text = re.sub(r"^open (?:a )?new tab (?:go to|for) ", "visit ", text, flags=re.I)
    browser = ""
    prefix = re.match(rf"^(?:in|on|using) (?:the |my )?({_BROWSER}),? ", text, re.I)
    if prefix:
        browser, text = prefix[1], text[prefix.end():]
    start = re.match(rf"^(?:open|launch|start|use|switch to) (?:a |the |my )?(?:new (?:browser )?tab (?:in|on) )?({_BROWSER})(?:,? (?:and then|and|then|to) |; )", text, re.I)
    if start:
        browser, text = browser or start[1], text[start.end():]
    text = re.sub(rf"^(?:open|visit|go to) git ?hub,? (?:and |then |and then )(?:open|show|go to|visit) (?:my |the )?({_REPOS})\b",
                  r"open my GitHub \1", text, flags=re.I)
    follow = None
    chain = _CHAIN.search(text)
    if chain:
        follow = link_request("click " + chain[1])
        if not follow:
            return None
        text = text[:chain.start()]
    suffix = re.search(rf" (?:in|on|using|via) (?:the |my |a )?({_BROWSER})$", text, re.I)
    if suffix:
        browser, text = suffix[1], text[:suffix.start()]
    site_search = re.fullmatch(
        rf"(?:open|go to|visit) (my git ?hub {_REPOS}|{'|'.join(_SEARCH)}),? (?:and |then |and then )search(?: for)? (.+)",
        text, re.I)
    if site_search:
        text = f"search for {site_search[2]} on {site_search[1]}"
    if re.search(r";|(?:\band|\bthen) (?:then|click|double[- ]click|right[- ]click|type|send|write|open|launch|select|scroll|press|close|download|save|copy|paste|drag|wait|compute|calculate|search)\b", text, re.I):
        return None
    # Explicit "on my desktop" / "desktop app" requests must target the desktop/PWA window, not a new browser tab.
    if not browser and re.search(r"\b(?:on|in|from)\s+(?:my\s+|the\s+)?desktop(?:\s+app)?$|\bdesktop\s+app$", text, re.I):
        return None
    if not follow and (label := link_request(text)):
        return {"kind": "browser_link", "label": label}
    if not browser and re.match(r"^(?:search|look up) .*(?: on this site| in this tab| in my folders?)$", text, re.I):
        return None
    cmd = re.fullmatch(rf"({_NAV}|{_QUERY}) (.+)", text, re.I)
    verb, q = cmd.groups() if cmd and not (cmd[1].lower() == "google" and direct_url(text)) else ("", text)
    q = q.strip("\"'")
    if re.fullmatch(r"[\w-]+(?: dot [\w-]+)* dot (?:com|org|net|io|ai|dev|in|co|edu)", q, re.I):
        q = re.sub(" dot ", ".", q, flags=re.I)
    if re.fullmatch(r"(?:git ?hub |my git ?hub )(?:repo(?:sitory)? )?[\w-]+ slash [\w.-]+", q, re.I):
        q = re.sub(" slash ", "/", q, flags=re.I)
    if re.fullmatch(r"(?:whatsapp|discord|spotify)(?: website| site)?", q, re.I) and (browser or " " in q):
        q = q.split()[0] + " web"
    if re.fullmatch(r"(?:git ?hub|my git ?hub) (?:account|dashboard)", q, re.I):
        q = "github"
    if re.fullmatch(r"(?:git ?hub|my git ?hub) (?:repos?|repositories|repository) (?:page|list)", q, re.I):
        q = "my github repos"
    # Preserve desktop app launches and local file/page searches.
    if not direct_url(q):
        if re.search(r"^(?:[a-z]:|file:|\\\\|my (?:documents|downloads|pictures)|(?:the )?(?:desktop|downloads|documents) folder)", q, re.I):
            return None
        has_provider = re.search(rf" (?:on|in|using|via) ({'|'.join(_SEARCH)})$", q, re.I)
        if not verb or (not browser and not has_provider and verb.lower() in ("open", "show", "show me", "launch", "find", "go to")
                        and not re.match(r"(?:website |web ?site for )", q, re.I)):
            return None
        if re.search(r"\b(?:in|on) (?:this page|the page|my computer|file explorer|my files|whatsapp|notepad)\b", q, re.I):
            return None
    if re.match(r"^(?:javascript|data|file|shell|ftp):", q, re.I):
        return None
    url = browser_url(q, verb)
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if not safe_destination(url):
        return None
    params = parse_qs(parsed.query)
    term = next((params[k][0] for k in ("q", "search_query", "search", "k") if k in params), "")
    if (not follow and parsed.hostname == "github.com" and parsed.path == "/repos" and term
            and verb.lower() in ("open", "visit", "go to", "take me to") and re.fullmatch(r"[\w.-]+", term)):
        follow = term
    return {"kind": "browser_search", "browser": browser, "query": q,
            "url": url, "follow": follow, "search_term": term}


def safe_destination(url: str) -> bool:
    if not re.fullmatch(r'https?://[^\s"\\\x00-\x1f]+', url, re.I):
        return False
    try:
        parts = urlsplit(url)
        return bool(parts.hostname and parts.username is None and parts.port != 0)
    except ValueError:
        return False


def parse_youtube_play(text: str) -> dict | None:
    """Recognize requests to play a video already visible on YouTube."""
    phrase = " ".join(text.strip().rstrip(".!?").split())
    # Never hijack playback speed / media control commands as "play another video link"
    if re.search(
        r"\b(?:speed|faster|slower|playback|rate|pause|resume|mute|unmute|captions?|subtitles?|fullscreen|full\s+screen|volume)\b"
        r"|\b\d+(?:\.\d+)?\s*x\b",
        phrase,
        re.I,
    ):
        return None
    phrase = re.sub(r"\byou tube\b", "youtube", phrase, flags=re.I)
    phrase = re.sub(r"^(?:please |(?:hey |ok )?(?:sky ?dive|veritas)[, ]+)", "", phrase, flags=re.I)
    phrase = re.sub(r"\byoutube (?:page|home ?page|tab|screen|search results?)$", "youtube", phrase, flags=re.I)
    phrase = re.sub(r" (?:that (?:is|you see) |which is )?(?:visible |present )?on (?:the |my |this )?screen$", "", phrase, flags=re.I)
    numbered = re.fullmatch(
        r"(?:play|click(?: on)?|tap(?: on)?|watch|open) (?:the )?(?:youtube )?(?:video|video result)"
        r" (?:number |#)?(one|two|three|four|five|\d+)(?: (?:on|in) (?:the )?youtube)?", phrase, re.I)
    if numbered:
        number = numbered[1].lower()
        return {"kind": "youtube_play", "ordinal": {"one": "first", "two": "second", "three": "third",
                "four": "fourth", "five": "fifth"}.get(number, number), "title": ""}
    phrase = re.sub(r"\b(first|second|third|fourth|fifth|\d+(?:st|nd|rd|th)) one\b", r"\1 video", phrase, flags=re.I)
    if re.fullmatch(
        r"(?:play|click(?: on)?|tap(?: on)?|watch|open) (?:the )?"
        r"(?:first|top|second|third|fourth|fifth|\d+(?:st|nd|rd|th)?)? ?"
        r"(?:(?:this|that) )?(?:video|youtube video|video result)(?: (?:that |which )?(?:i am|i'm|you are|you're|we are) seeing)?"
        r"(?: (?:on|in) (?:the )?youtube)?(?: (?:to )?click on it)?",
        phrase, re.I,
    ):
        ordinal = re.search(r"\b(first|top|second|third|fourth|fifth|\d+(?:st|nd|rd|th)?)\b", phrase, re.I)
        return {"kind": "youtube_play", "ordinal": (ordinal[1].lower() if ordinal else "first"), "title": ""}
    if re.fullmatch(
        r"(?:play|click(?: on)?|tap(?: on)?|watch) (?:what |whatever |the (?:video |one )?)(?:i am|i'm|you are|you're|we are) seeing"
        r"(?: (?:on|in) (?:the )?youtube)?(?: (?:to )?click on it)?",
        phrase, re.I,
    ):
        return {"kind": "youtube_play", "ordinal": "first", "title": ""}
    if re.fullmatch(
        r"(?:play|click(?: on)?|tap(?: on)?|watch) (?:what |the video )(?:i|you|we) (?:can )?see"
        r"(?: (?:on|in) (?:the )?youtube)?(?: (?:to )?click on it)?",
        phrase, re.I,
    ):
        return {"kind": "youtube_play", "ordinal": "first", "title": ""}
    named = re.fullmatch(r"(?:play|click(?: on)?|watch) (?:the )?(?:youtube )?video (?:called|titled|named) (.+?)(?: on youtube)?", phrase, re.I)
    if named:
        return {"kind": "youtube_play", "ordinal": "", "title": named[1].strip("\"'")}
    return None


def choose_youtube_video(items: list[dict], ordinal: str = "first", title: str = "") -> dict | None:
    """Select a visible YouTube video hyperlink, never a tab or page navigation link."""
    documents = [i["norm_bounds"] for i in items if i.get("source") == "foreground"
                 and i.get("control_type") == "document" and i.get("norm_bounds")]
    bounds = max(documents, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])) if documents else None
    videos = {}
    words = " ".join(title.casefold().split())
    def top(item):
        return item["norm_bounds"][1] if item.get("norm_bounds") else item["norm_y"]
    for item in items:
        href = str(item.get("href") or "")
        if (item.get("source") != "foreground" or item.get("control_type") != "hyperlink"
                or not item.get("enabled", True) or not item.get("name") or not safe_destination(href)
                or not 0 < item.get("norm_x", 0) < 999 or not 0 < item.get("norm_y", 0) < 999):
            continue
        url = urlsplit(href)
        host = (url.hostname or "").lower()
        if (host not in ("youtube.com", "www.youtube.com", "m.youtube.com")
                or not (url.path == "/watch" and parse_qs(url.query).get("v")
                        or re.fullmatch(r"/shorts/[^/]+/?", url.path))):
            continue
        if bounds and not (bounds[0] <= item["norm_x"] <= bounds[2]
                           and bounds[1] <= item["norm_y"] <= bounds[3]):
            continue
        if title and words not in " ".join(item["name"].casefold().split()):
            continue
        # Thumbnail and title can have different timestamps or tracking parameters.
        key = parse_qs(url.query)["v"][0] if url.path == "/watch" else url.path.split("/")[2]
        if key not in videos or top(item) < top(videos[key]):
            videos[key] = item
    if title:
        return next(iter(videos.values())) if len(videos) == 1 else None
    # Order cards across the same visual row even when title heights differ.
    rows = []
    for video in sorted(videos.values(), key=top):
        if not rows or top(video) - top(rows[-1][0]) > 10:
            rows.append([])
        rows[-1].append(video)
    ordered = [v for row in rows for v in sorted(row, key=lambda v: v["norm_x"])]
    index = {"first": 0, "top": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4}.get(ordinal)
    if index is None:
        number = re.fullmatch(r"(\d+)(?:st|nd|rd|th)?", ordinal)
        index = int(number[1]) - 1 if number else -1
    return ordered[index] if 0 <= index < len(ordered) else None


def _search_navigation(href: str) -> bool:
    if not href:
        return False
    url = urlsplit(href)
    host = (url.hostname or "").removeprefix("www.")
    if re.fullmatch(r"google\.(?:com|[a-z]{2}|co\.[a-z]{2}|com\.[a-z]{2})", host):
        return url.path in ("", "/", "/webhp", "/search", "/preferences", "/advanced_search", "/aclk")
    if host in ("accounts.google.com", "policies.google.com", "googleadservices.com", "ad.doubleclick.net"):
        return True
    if host in ("bing.com", "duckduckgo.com"):
        return url.path in ("", "/", "/search", "/images/search", "/videos/search", "/news/search")
    return False


def repository_link(items: list[dict], name: str) -> dict | None:
    """Only auto-open a unique GitHub owner/name match from a personal repository list."""
    matches = {}
    for item in items:
        href = item.get("href", "")
        if (item.get("source") != "foreground" or item.get("control_type") != "hyperlink"
                or not item.get("enabled", True) or not safe_destination(href)
                or not 0 < item["norm_x"] < 999 or not 0 < item["norm_y"] < 999):
            continue
        url = urlsplit(href)
        if (url.netloc.casefold() == "github.com" and url.scheme == "https"
                and re.fullmatch(r"/[\w-]+/" + re.escape(name) + r"/?", url.path, re.I)):
            matches[url.path.rstrip("/").casefold()] = item
    return next(iter(matches.values())) if len(matches) == 1 else None


def choose_link(items: list[dict], label: str, *, search_page: bool) -> dict | None:
    """Only use visible foreground hyperlinks. Never rank tab titles, search fields or OCR."""
    links = [i for i in items if i.get("source") == "foreground" and i.get("enabled", True)
             and i.get("control_type") == "hyperlink" and i.get("name")
             and (not i.get("href") or safe_destination(i["href"]))
             and 0 < i["norm_x"] < 999 and 0 < i["norm_y"] < 999]
    # Ignore browser chrome (e.g. favourites) above the page viewport.
    docs = [i["norm_bounds"] for i in items if i.get("control_type") == "document"
            and i.get("source") == "foreground" and i.get("norm_bounds")]
    if docs:
        left, top, right, bottom = max(docs, key=lambda a: (a[2]-a[0])*(a[3]-a[1]))
        links = [i for i in links if left <= i["norm_x"] <= right and top <= i["norm_y"] <= bottom]
    links.sort(key=lambda i: (i["norm_y"], i["norm_x"]))
    label = label.casefold().strip()
    ordinal = re.fullmatch(r"(first|second|third|fourth|fifth|\d+)(?:st|nd|rd|th)? " + _LINK, label)
    if ordinal:
        words = ("first", "second", "third", "fourth", "fifth")
        n = int(ordinal[1]) if ordinal[1].isdigit() else words.index(ordinal[1]) + 1
        # Ignore search navigation and footer links, keeping page order.
        if search_page:
            skip = re.compile(r"(?:all|news|images|videos|short videos|maps|more|shopping|forums|web|books|"
                              r"home|shorts|subscriptions|history|trending|explore|filter|filters|reels|ai mode|search labs|tools|sign in|settings|help|privacy|terms|feedback|"
                              r"next|previous|page \d+|\d+|google|bing|cached|translate this page|"
                              r"skip to .*|accessibility .*|.*sponsored.*|.*advertisement.*)", re.I)
            links = [i for i in links if not skip.fullmatch(i["name"].strip())
                     and not _search_navigation(i.get("href", ""))
                     and not re.match(r"(?:go to )?google (?:account|apps|home)|go to bing|search settings|ai overview|about this result|send feedback|"
                                      r"search modes|advanced search|more results|people also ask|"
                                      r"change location|your location|learn more|see more|show more", i["name"], re.I)]
            # Some providers expose the breadcrumb URL and title as separate links.
            links = [i for i in links if not re.fullmatch(r"https?://\S+|www\.\S+", i["name"], re.I)]
            seen_urls = set()
            unique = []
            for item in links:
                href = item.get("href")
                if href and href in seen_urls:
                    continue
                if href:
                    seen_urls.add(href)
                unique.append(item)
            # Google exposes the result title and its URL in one accessible label.
            # Prefer these entries to shortcut chips, sitelinks and related questions.
            titles = [i for i in unique if re.search(r"\shttps?://", i["name"], re.I)]
            links = titles or unique
        return links[n-1] if 0 < n <= len(links) else None
    if label in ("next", "next page", "previous page"):
        direction = label.split()[0]
        matches = [i for i in links if i["name"].casefold().strip(" ›»→‹«←") in (direction, direction + " page")]
        return matches[0] if len(matches) == 1 else None
    def normalize(name: str) -> str:
        return " ".join(re.sub(r"[-_./]+", " ", name.casefold()).split())
    label = normalize(label)
    if not label:
        return None
    exact = [i for i in links if normalize(i["name"]) == label]
    if exact:
        return exact[0] if len(exact) == 1 else None
    pattern = re.compile(r"(?<!\w)" + re.escape(label) + r"(?!\w)", re.I)
    matches = [i for i in links if pattern.search(normalize(i["name"]))]
    return matches[0] if len(matches) == 1 else None
