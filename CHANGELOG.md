# Changelog

All notable changes to **Windows Skydive** are documented here.

## Unreleased

- Integrated optional [Mark LVIII](https://github.com/FatihMakes/Mark-LVIII) window placement and system monitoring with Skydive commands, voice and flight receipts. The local desktop panel also controls volume for individual applications.
- Added a separate, version-pinned setup for the noncommercial add-on. Windows installers include the bridge and setup script. Upstream modules stay in the user's local add-on directory.
- Fixed a missing named window falling back to the foreground window during minimize and maximize.

## [1.2.0] — Silent Global Overlay, Write-Anywhere & OpenAI-Compatible Stack

### Added
- **Global floating command & compose overlay** (`Alt+Space` / `Ctrl+Shift+Space` globally, `Ctrl+Space` inside the dashboard, standalone `#overlay` window): interact silently by typing anywhere on Windows without requiring voice. Supports `Enter` submit, `Shift+Enter` newline, `Ctrl+Enter` direct insert, and `Esc` dismiss with focus restoration.
- **Write-anywhere text insertion** (`skydive_writer.py`): insert generated or typed text into focused cursors or targeted visible fields (UIA `field_id` + RapidOCR fallback with post-click caret verification), preserving non-text clipboard contents, handling UIPI boundaries, and blocking password fields (`IsPasswordPropertyId`) and high-risk text.
- **OpenAI-compatible & open-source model providers** (`skydive_providers.py`): `OPENAI_BASE_URL`, `OPENAI_MODEL`, `OLLAMA_MODEL`, `AI_PROVIDER`, and `SKYDIVE_OVERLAY_HOTKEY` with presets for OpenAI, Groq, OpenRouter, LM Studio, vLLM/llama.cpp, and Ollama alongside Gemini and local zero-key reasoning.
- **Persistent alarms, timers & reminders** (`skydive_alarms.py`): natural phrasing (`"schedule an alarm for 7 am"`, `"5 minute timer"`, `"remind me tomorrow at 9 am"`, `"show my alarms"`, `"cancel all alarms"`), persisted in `backend/data/alarms.json` with Windows chime & toast alerts.
- **Open-source local smart intent engine** (`skydive_smart_intent.py` + `rapidfuzz`): typo-tolerant command matching, Indian English aliases, instant time/date/battery/safe AST math, and Windows URI deep-links (`ms-clock:`, Wi-Fi, Bluetooth, Camera).
- **Fast direct WhatsApp send**: defaults to direct single-pass send on local desktop while verifying exact recipient & compose text and closing open media viewers; paired web mode always enforces confirmation (toggleable in Settings).
- **Loopback-only security routes**: `/api/skydive/overlay/{context,show,hide,resize}`, `/api/skydive/compose`, and `/api/skydive/write` (blocked with `403` for paired remote origins).
- **Detection speedups**: disk-cached installed app catalog (`6,927ms → 26ms`), NumPy RapidOCR (`3,857ms → 1,615ms`) with SHA-256 frame cache & background warmup, and TTL-cached Ollama probe (`1,379ms → 0.03ms`).

### Verified
- **115/115** backend pytest tests (+ **39** subtests) and **9/9** frontend tests passing.
- Desktop and showcase Vite production builds passing cleanly.

## [1.1.0] — Synchronized Release & Polish

### Added
- Single-instance Windows launcher (`CreateMutexW`) that restores and focuses the existing window instead of spawning duplicates.
- Dark-blue animated splash screen matching the dashboard aesthetic (with `prefers-reduced-motion` support).
- Optional **Start with Windows** and **Desktop shortcut** installer tasks, plus in-place upgrades preserving `.env`, `backend/data/`, and custom `app_packs/`.
- `/api/skydive/pair-ping` reachability check and **Test connection** button in Connected Mode to distinguish browser Local Network Access blocks from wrong codes.
- Live pairing code countdown (90s), one-click **Copy** button, and local dashboard address fallback (`Browser blocking the connection?`).
- **Dark / Light theme** toggle in Settings (dark blue remains default).
- **Speech language / accent selector** (`en-IN`, `en-US`, `en-GB`, browser default) for improved Indian English and accent dictation.
- Conversational repeat-last-click context (`"click the same button again"`).
- Non-blocking GitHub Release update check endpoint (`/api/skydive/update-check`).
- Expanded Web Mode site directory & search engines (Reddit, Stack Overflow, Wikipedia, Amazon, Bing, DuckDuckGo).
- Automated GitHub Actions CI (`ci.yml`) and Windows installer release pipeline (`release.yml`), plus `SECURITY.md`, `ROADMAP.md`, and issue templates.

### Fixed
- **Performance**: Cached `probe_local_ollama()` (TTL 20s offline / 30s online), cutting repeated `/api/skydive/status` latency from **~1,100–1,400ms down to <5ms** when Ollama is not running.
- Fixed `"scroll down faster"` not matching `\bfast\b` (now uses 720px fast scroll).
- Fixed `"go back to the previous page"` not matching the deterministic `go_back` skill.
- Guarded `"close this popup"` so it refuses to click a top-right main window Close button.
- Added video viewer close matching (`play`/`pause`/`mute`/`unmute` indicators and `close video viewer`) in WhatsApp media viewer dismissal.
- Added `Vary: Origin, Access-Control-Request-Private-Network` and `[::1]` loopback support in `DesktopBoundary`.
- Added 12s request timeout (`AbortController`) to `desktopFetch` so Connected Mode requests never hang indefinitely.
- Eliminated redundant `get_foreground_window_info()` calls inside `_parse_fast_path_intent`.
- Applied Emil Kowalski motion polish: `cubic-bezier(0.23, 1, 0.32, 1)`, tactile `0.97` press scale, hover gated behind `@media (hover: hover) and (pointer: fine)`.

### Prior 1.1.0 Foundation
- Windowed native EdgeChromium desktop app (pywebview), console-free startup.
- Web Mode + Connected Mode with one-time loopback pairing.
- Deterministic browser routing, YouTube visible-video clicking, WhatsApp draft/call confirmation safety gate, and SHA-256 Merkle flight receipts.
