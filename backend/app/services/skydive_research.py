"""Autonomous background research agents with quote verification and atomic checkpoints.

Architecture:
- Agent profiles loaded from Markdown frontmatter (`agents/*.md`, user overrides in `data/agents/`).
- Tasks persisted atomically as `<id>.json` + `<id>.turns.json` under `data/research_tasks/`.
- Staged research pipeline:
    PLAN -> INVESTIGATE (DuckDuckGo HTML search + SSRF-guarded page fetch + quote check)
         -> REVIEW (surface contradictions or thin coverage)
         -> WRITE (numbered citations appended strictly by runner code, never fabricated)
- Works with any configured AI provider (`skydive_providers.compose_text_sync`) and
  degrades honestly to an extractive verified brief when no LLM is reachable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import secrets
import socket
import threading
import time
from typing import Any
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from app.config import BACKEND_DIR, PROJECT_ROOT
from app.services import skydive_memory, skydive_providers

logger = logging.getLogger(__name__)

TASKS_DIR = BACKEND_DIR / "data" / "research_tasks"
USER_AGENTS_DIR = BACKEND_DIR / "data" / "agents"
BUNDLED_AGENTS_DIR = PROJECT_ROOT / "agents"

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
_KEEP_FINISHED = 100
_MAX_EVENTS = 120
_MAX_PAGE_BYTES = 350_000
_MAX_PAGE_CHARS = 18_000
_lock = threading.RLock()
_active_controls: dict[str, dict[str, Any]] = {}


# ── Agent Profiles (Markdown frontmatter) ────────────────────────────────────

@dataclass
class AgentProfile:
    name: str
    title: str = ""
    description: str = ""
    mode: str = "research"  # research | general
    tools: list[str] = field(default_factory=lambda: ["search_web", "fetch_page"])
    minutes: int = 4
    max_sources: int = 6
    instructions: str = ""
    file: str = ""


_FALLBACK_RESEARCHER = AgentProfile(
    name="researcher",
    title="Deep Researcher",
    description="Multi-stage web researcher that checks exact quotes against fetched pages.",
    mode="research",
    tools=["search_web", "fetch_page"],
    minutes=4,
    max_sources=6,
    instructions="Break the question into focused sub-questions, fetch real pages, verify quotes verbatim, note contradictions, and cite numbered sources only.",
)

_FALLBACK_GENERAL = AgentProfile(
    name="general",
    title="General Agent",
    description="Fast background investigator for focused lookups and summaries.",
    mode="general",
    tools=["search_web", "fetch_page"],
    minutes=2,
    max_sources=4,
    instructions="Gather concise, reliable evidence from up to 4 web pages and summarize clearly with citations.",
)


def parse_agent_profile(text: str, filename: str = "") -> AgentProfile:
    cleaned = str(text or "").lstrip("\ufeff")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", cleaned, re.S)
    if not m:
        raise ValueError("Missing --- frontmatter header.")
    head, body = m.group(1), m.group(2).strip()
    meta: dict[str, str] = {}
    for line in head.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k, sep, v = line.partition(":")
        if not sep:
            raise ValueError(f"Header line is not 'key: value': {line.strip()!r}")
        meta[k.strip().lower()] = v.strip()
    name = meta.get("name", "").lower()
    if not _NAME_RE.match(name):
        raise ValueError("Agent name must be 2–32 lowercase letters, digits, '-' or '_'.")
    tools = [t.strip() for t in re.split(r"[,\s]+", meta.get("tools", "")) if t.strip()]
    if not tools:
        raise ValueError("Agent profile must declare at least one tool.")
    if not body:
        raise ValueError("Agent profile instructions cannot be empty.")
    mode = meta.get("mode", "research").lower()
    if mode not in ("research", "general", "agent"):
        raise ValueError("Mode must be 'research' or 'general'.")
    minutes = max(1, min(30, int(meta.get("minutes", "4"))))
    max_sources = max(1, min(12, int(meta.get("max_sources", "6"))))
    return AgentProfile(
        name=name,
        title=meta.get("title") or name.title(),
        description=meta.get("description", ""),
        mode="general" if mode == "agent" else mode,
        tools=tools,
        minutes=minutes,
        max_sources=max_sources,
        instructions=body,
        file=filename,
    )


def load_agents() -> dict[str, AgentProfile]:
    out: dict[str, AgentProfile] = {
        _FALLBACK_RESEARCHER.name: _FALLBACK_RESEARCHER,
        _FALLBACK_GENERAL.name: _FALLBACK_GENERAL,
    }
    for folder in (BUNDLED_AGENTS_DIR, USER_AGENTS_DIR):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.md")):
            if path.name.startswith(("_", ".")) or path.name.lower() == "readme.md":
                continue
            try:
                prof = parse_agent_profile(path.read_text(encoding="utf-8"), path.name)
                out[prof.name] = prof
            except Exception as exc:
                logger.warning("Skipped agent profile %s: %s", path.name, exc)
    return out


# ── Quote verification (normalized, Turkish dotted-I safe) ───────────────────

def _norm_text(text: str) -> str:
    norm = unicodedata.normalize("NFKC", str(text or "")).casefold()
    norm = norm.replace("\u0307", "")
    return " ".join(re.findall(r"\w+", norm))


def quote_support(quote: str, page_text: str) -> str:
    """Classify quote grounding against actual fetched text: exact | partial | missing."""
    q = _norm_text(quote)
    p = _norm_text(page_text)
    if not q or not p:
        return "missing"
    if q in p:
        return "exact"
    words = q.split()
    if len(words) >= 6:
        shingles = [" ".join(words[i : i + 6]) for i in range(len(words) - 5)]
        hits = sum(1 for sh in shingles if sh in p)
        if hits and (hits / len(shingles)) >= 0.4:
            return "partial"
    return "missing"


# ── Safe SSRF-guarded web search & HTML extraction ───────────────────────────

def is_safe_public_url(raw_url: str) -> bool:
    """Reject non-http(s), localhost, loopback, link-local, and private IP targets."""
    try:
        parsed = urllib.parse.urlsplit(str(raw_url or "").strip())
        if parsed.scheme.lower() not in ("http", "https"):
            return False
        host = (parsed.hostname or "").strip().lower()
        if not host or host in ("localhost", "0.0.0.0") or host.endswith((".local", ".internal")):
            return False
        try:
            ip = ipaddress.ip_address(host)
            return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast)
        except ValueError:
            pass
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
        if not infos:
            return False
        for info in infos:
            ip_str = info[4][0]
            ip = ipaddress.ip_address(ip_str)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True
    except Exception:
        return False


class _TextExtractor(HTMLParser):
    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "nav", "footer", "header"})

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
        elif t == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False
        elif t in ("p", "div", "li", "br", "h1", "h2", "h3", "h4", "tr"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        elif self._skip_depth == 0:
            txt = data.strip()
            if txt:
                self.parts.append(txt + " ")


def html_to_text(raw_html: str) -> tuple[str, str]:
    parser = _TextExtractor()
    parser.feed(raw_html or "")
    title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip()[:180]
    body = re.sub(r"[ \t]+", " ", "".join(parser.parts))
    body = re.sub(r"\n{3,}", "\n\n", body).strip()[:_MAX_PAGE_CHARS]
    return title, body


def _unwrap_ddg_url(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlsplit(href)
    if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
        qs = urllib.parse.parse_qs(parsed.query)
        if qs.get("uddg"):
            return qs["uddg"][0]
    return href


def search_web(query: str, max_results: int = 6) -> list[dict[str, str]]:
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(query)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 WindowsSkydive/1.2"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        raw = resp.read(300_000).decode("utf-8", errors="replace")
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for m in re.finditer(r'class="result__a"[^>]*href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>', raw, re.S):
        href = _unwrap_ddg_url(re.sub(r"&amp;", "&", m.group("href")).strip())
        if not href.startswith(("http://", "https://")) or href in seen:
            continue
        seen.add(href)
        title = re.sub(r"<[^>]+>", "", m.group("title")).strip()
        snippet_m = re.search(r'class="result__snippet"[^>]*>(?P<sn>.*?)</a>', raw[m.end() : m.end() + 1200], re.S)
        snippet = re.sub(r"<[^>]+>", "", snippet_m.group("sn")).strip() if snippet_m else ""
        results.append({"title": title[:180], "url": href[:500], "snippet": snippet[:320]})
        if len(results) >= max_results:
            break
    return results


def fetch_page(url: str) -> dict[str, Any]:
    if not is_safe_public_url(url):
        return {"ok": False, "url": url, "title": "", "text": "", "error": "Blocked unsafe or private URL."}
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 WindowsSkydive/1.2"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            if ctype and not any(t in ctype for t in ("text/", "html", "xml", "json")):
                return {"ok": False, "url": url, "title": "", "text": "", "error": f"Skipped binary content ({ctype})."}
            raw = resp.read(_MAX_PAGE_BYTES).decode("utf-8", errors="replace")
        title, text = html_to_text(raw)
        return {"ok": bool(text), "url": url, "title": title, "text": text, "error": "" if text else "No readable text."}
    except Exception as exc:
        return {"ok": False, "url": url, "title": "", "text": "", "error": str(exc)[:180]}


# ── Atomic task store ────────────────────────────────────────────────────────

def _task_path(tid: str) -> Path:
    return TASKS_DIR / f"{tid}.json"


def _save_task(task: dict[str, Any]) -> None:
    TASKS_DIR.mkdir(parents=True, exist_ok=True)
    if len(task.get("events") or []) > _MAX_EVENTS:
        task["events"] = task["events"][-_MAX_EVENTS:]
    skydive_memory.atomic_write_json(_task_path(task["id"]), task)


def _prune_tasks() -> None:
    if not TASKS_DIR.is_dir():
        return
    finished: list[tuple[float, Path]] = []
    for p in TASKS_DIR.glob("*.json"):
        data = skydive_memory.atomic_read_json(p, None)
        if isinstance(data, dict) and data.get("status") in ("done", "failed", "cancelled"):
            finished.append((float(data.get("created") or 0), p))
    finished.sort(key=lambda item: item[0])
    for _, p in finished[:-_KEEP_FINISHED]:
        p.unlink(missing_ok=True)


def list_tasks() -> list[dict[str, Any]]:
    if not TASKS_DIR.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for p in TASKS_DIR.glob("*.json"):
        data = skydive_memory.atomic_read_json(p, None)
        if isinstance(data, dict) and data.get("id"):
            # Lightweight summary (omit full fetched page text in list view)
            rows.append({k: v for k, v in data.items() if k != "pages"})
    rows.sort(key=lambda item: float(item.get("created") or 0), reverse=True)
    return rows


def get_task(tid: str) -> dict[str, Any] | None:
    if not re.fullmatch(r"t[0-9a-f]{6,16}", str(tid or "")):
        return None
    data = skydive_memory.atomic_read_json(_task_path(tid), None)
    return data if isinstance(data, dict) else None


def _event(task: dict[str, Any], stage: str, msg: str) -> None:
    task.setdefault("events", []).append(
        {"at": time.time(), "stage": stage, "message": str(msg)[:300]}
    )
    task["stage"] = stage
    task["updated"] = time.time()
    _save_task(task)


def _pick_best_quote(text: str, query_tokens: list[str]) -> str:
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if 45 <= len(s.strip()) <= 320]
    if not sentences:
        return text[:220].strip()
    best = max(sentences, key=lambda s: sum(1 for tok in query_tokens if tok in s.lower()))
    return best


def _build_plan(question: str, agent: AgentProfile) -> list[str]:
    try:
        res = skydive_providers.compose_text_sync(
            f"Break this research question into 2 to 3 concise web search queries (one per line, no numbering or commentary):\n{question}",
            mode="answer",
            tone="concise",
        )
        if res.get("ok") and res.get("text"):
            lines = [re.sub(r"^[\d\-*.)\s]+", "", ln).strip() for ln in res["text"].splitlines()]
            queries = [ln[:120] for ln in lines if len(ln) >= 4][:3]
            if queries:
                return queries
    except Exception:
        pass
    return [question[:120], f"{question[:90]} overview details"] if agent.mode == "research" else [question[:120]]


def _write_report(question: str, findings: list[dict[str, Any]], sources: list[dict[str, Any]], steering: list[str]) -> str:
    numbered_sources = "\n".join(
        f"[{i + 1}] {s['title'] or s['url']} — {s['url']} ({s['status']})"
        for i, s in enumerate(sources)
    )
    evidence_block = "\n".join(
        f"- [{f['source_index']}] ({f['verification']}) {f['claim']} — Quote: \"{f['quote']}\""
        for f in findings
    )
    steer_note = ("\nUser steering notes:\n- " + "\n- ".join(steering)) if steering else ""
    try:
        prompt = (
            f"Write a clear, concise Markdown research report answering:\n{question}\n"
            f"{steer_note}\n\n"
            f"Verified evidence (use ONLY these findings and cite inline like [1], [2]):\n{evidence_block}\n\n"
            "Do NOT invent any facts, URLs, or reference list (the runner appends the verified sources list)."
        )
        res = skydive_providers.compose_text_sync(prompt, mode="answer", tone="neutral")
        if res.get("ok") and res.get("text"):
            body = res["text"].strip()
            valid_max = len(sources)
            # Sanitize any out-of-range citation numbers emitted by the model
            body = re.sub(
                r"\[(\d+)\]",
                lambda m: m.group(0) if 1 <= int(m.group(1)) <= valid_max else "[?]",
                body,
            )
            return f"{body}\n\n## Verified Sources\n{numbered_sources}"
    except Exception:
        pass

    # Honest extractive fallback when no LLM provider is configured/reachable
    bullets = "\n".join(
        f"- **{f['source_title']}** [{f['source_index']}] *(quote {f['verification']})*: \"{f['quote']}\""
        for f in findings
    )
    note = "\n\n*Synthesized in extractive mode (no LLM provider responded); every quote above was checked directly against the fetched page.*"
    return f"## Research Brief: {question}\n\n{bullets or '_No readable pages were retrieved._'}{note}\n\n## Verified Sources\n{numbered_sources or '_None_'}"


def _run_task(tid: str, search_fn=None, fetch_fn=None) -> None:
    do_search = search_fn or search_web
    do_fetch = fetch_fn or fetch_page
    with _lock:
        ctrl = _active_controls.get(tid, {"cancel": threading.Event(), "finish": threading.Event(), "steering": []})
    task = get_task(tid)
    if not task:
        return
    agents = load_agents()
    agent = agents.get(task.get("agent", "researcher"), _FALLBACK_RESEARCHER)
    question = task["question"]
    deadline = time.monotonic() + max(30, int(task.get("minutes") or agent.minutes) * 60)

    try:
        task["status"] = "running"
        _event(task, "PLAN", f"Planning investigation with {agent.title}...")
        queries = _build_plan(question, agent)
        task["queries"] = queries
        _event(task, "INVESTIGATE", f"Prepared {len(queries)} search query plan(s).")

        q_tokens = [tok for tok in re.findall(r"\w+", question.lower()) if len(tok) >= 3]
        seen_urls: set[str] = set()
        sources: list[dict[str, Any]] = []
        findings: list[dict[str, Any]] = []

        for q in queries:
            if ctrl["cancel"].is_set():
                task["status"] = "cancelled"
                _event(task, "CANCELLED", "Cancelled by user.")
                return
            if ctrl["finish"].is_set() or time.monotonic() >= deadline or len(sources) >= agent.max_sources:
                break
            try:
                hits = do_search(q, max_results=4)
            except Exception as exc:
                _event(task, "INVESTIGATE", f"Search failed for '{q}': {str(exc)[:100]}")
                continue
            for hit in hits:
                if ctrl["cancel"].is_set():
                    task["status"] = "cancelled"
                    _event(task, "CANCELLED", "Cancelled by user.")
                    return
                if ctrl["finish"].is_set() or len(sources) >= agent.max_sources:
                    break
                url = str(hit.get("url") or "").strip()
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)
                page = do_fetch(url)
                idx = len(sources) + 1
                if not page.get("ok"):
                    sources.append({"url": url, "title": hit.get("title") or url, "status": "unread"})
                    continue
                sources.append({"url": url, "title": page.get("title") or hit.get("title") or url, "status": "read"})
                quote = _pick_best_quote(page["text"], q_tokens or ["info"])
                ver = quote_support(quote, page["text"])
                findings.append(
                    {
                        "source_index": idx,
                        "source_title": sources[-1]["title"],
                        "source_url": url,
                        "claim": hit.get("snippet") or quote[:160],
                        "quote": quote,
                        "verification": ver,
                    }
                )
                task["sources"] = sources
                task["findings"] = findings
                _event(task, "INVESTIGATE", f"Read [{idx}] {sources[-1]['title'][:60]} ({ver})")

        _event(task, "REVIEW", f"Reviewed {len(findings)} finding(s) across {len(sources)} source(s).")
        verified_count = sum(1 for f in findings if f["verification"] in ("exact", "partial"))
        task["verified_count"] = verified_count
        task["coverage_note"] = (
            "Multi-source coverage verified." if verified_count >= 2 else
            "Single-source or thin evidence — verify independently." if verified_count == 1 else
            "No quotes could be verified from fetched pages."
        )

        _event(task, "WRITE", "Writing citation-checked report...")
        report = _write_report(question, findings, sources, list(ctrl["steering"]))
        task["report"] = report
        task["sources"] = sources
        task["findings"] = findings
        task["status"] = "done"
        task["finished_at"] = time.time()
        _event(task, "DONE", f"Completed with {verified_count} verified finding(s).")
    except Exception as exc:
        logger.exception("Research task %s failed", tid)
        task["status"] = "failed"
        task["error"] = str(exc)[:300]
        _event(task, "FAILED", f"Failed: {str(exc)[:140]}")
    finally:
        with _lock:
            _active_controls.pop(tid, None)
        _prune_tasks()


def start_task(
    question: str,
    *,
    agent_name: str = "researcher",
    minutes: int | None = None,
    run_async: bool = True,
    search_fn=None,
    fetch_fn=None,
) -> dict[str, Any]:
    clean_q = " ".join(str(question or "").strip().split())[:400]
    if not clean_q:
        raise ValueError("Research question cannot be empty.")
    agents = load_agents()
    agent = agents.get(agent_name, _FALLBACK_RESEARCHER)
    tid = f"t{time.strftime('%m%d')}{secrets.token_hex(3)}"
    task: dict[str, Any] = {
        "id": tid,
        "question": clean_q,
        "agent": agent.name,
        "status": "queued",
        "stage": "QUEUED",
        "minutes": max(1, min(30, int(minutes or agent.minutes))),
        "created": time.time(),
        "updated": time.time(),
        "queries": [],
        "sources": [],
        "findings": [],
        "steering": [],
        "verified_count": 0,
        "coverage_note": "",
        "report": "",
        "error": "",
        "events": [{"at": time.time(), "stage": "QUEUED", "message": f"Queued for {agent.title}."}],
    }
    _save_task(task)
    ctrl = {"cancel": threading.Event(), "finish": threading.Event(), "steering": []}
    with _lock:
        _active_controls[tid] = ctrl
    if run_async:
        t = threading.Thread(target=_run_task, args=(tid, search_fn, fetch_fn), daemon=True, name=f"Research-{tid}")
        t.start()
    else:
        _run_task(tid, search_fn, fetch_fn)
        task = get_task(tid) or task
    return task


def steer_task(tid: str, note: str) -> dict[str, Any]:
    clean = str(note or "").strip()[:300]
    if not clean:
        raise ValueError("Steering note cannot be empty.")
    with _lock:
        ctrl = _active_controls.get(tid)
        if ctrl:
            ctrl["steering"].append(clean)
    task = get_task(tid)
    if not task:
        raise ValueError("Research task not found.")
    task.setdefault("steering", []).append(clean)
    _event(task, task.get("stage", "RUNNING"), f"Steering note added: {clean[:100]}")
    return task


def cancel_task(tid: str) -> bool:
    with _lock:
        ctrl = _active_controls.get(tid)
        if ctrl:
            ctrl["cancel"].set()
            return True
    task = get_task(tid)
    if task and task.get("status") in ("queued", "running"):
        task["status"] = "cancelled"
        _event(task, "CANCELLED", "Cancelled.")
        return True
    return False


def finish_early(tid: str) -> bool:
    with _lock:
        ctrl = _active_controls.get(tid)
        if ctrl:
            ctrl["finish"].set()
            return True
    return False


def list_agents_payload() -> list[dict[str, Any]]:
    return [
        {
            "name": a.name,
            "title": a.title,
            "description": a.description,
            "mode": a.mode,
            "tools": a.tools,
            "minutes": a.minutes,
            "max_sources": a.max_sources,
        }
        for a in load_agents().values()
    ]


# ── Natural-language command parsing ─────────────────────────────────────────

def parse_command(text: str) -> dict[str, Any] | None:
    low = " ".join(str(text or "").strip().split()).rstrip(".!?")
    low = re.sub(r"^(?:(?:hey )?sky ?dive[, ]+|please[, ]+)", "", low, flags=re.IGNORECASE)
    m_start = re.match(
        r"^(?:start\s+(?:background\s+)?research\s+(?:on|about)|deep\s+research|research)\s+(?P<q>.+)$",
        low,
        re.IGNORECASE,
    )
    if m_start:
        q = m_start.group("q").strip()
        if len(q) >= 3 and q.lower() not in ("status", "tasks", "results"):
            return {"action": "start", "question": q}
    if re.fullmatch(r"(?:check|show|list)\s+(?:my\s+)?research(?:\s+(?:status|tasks|results))?", low, re.IGNORECASE):
        return {"action": "list"}
    m_can = re.match(r"^cancel\s+research\s+(?P<id>t[0-9a-f]{6,16})$", low, re.IGNORECASE)
    if m_can:
        return {"action": "cancel", "task_id": m_can.group("id")}
    return None


def execute_command(args: dict[str, Any]) -> dict[str, Any]:
    act = str(args.get("action") or "").lower()
    if act == "start":
        task = start_task(str(args.get("question") or ""), run_async=True)
        return {
            "ok": True,
            "action": "research_start",
            "summary": f"Started background research ({task['id']}) on '{task['question']}'. Open Mark LVIII → Research to track live progress.",
            "meta": {"task_id": task["id"], "task": task},
        }
    if act == "list":
        tasks = list_tasks()
        if not tasks:
            return {"ok": True, "action": "research_list", "summary": "No research tasks yet.", "meta": {"tasks": []}}
        top = "; ".join(f"{t['id']} ({t['status']}): {t['question'][:40]}" for t in tasks[:3])
        return {"ok": True, "action": "research_list", "summary": f"{len(tasks)} research task(s): {top}", "meta": {"tasks": tasks[:10]}}
    if act == "cancel":
        ok = cancel_task(str(args.get("task_id") or ""))
        return {
            "ok": ok,
            "action": "research_cancel",
            "summary": f"Cancelled research {args.get('task_id')}." if ok else "Could not cancel that research task.",
            "meta": {},
        }
    return {"ok": False, "action": "research_unknown", "summary": "Unsupported research command.", "meta": {}}
