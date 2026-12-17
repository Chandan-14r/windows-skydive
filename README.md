# Windows Skydive

**Open-source, sub-second Windows Desktop Autopilot with Live Voice, UIA + RapidOCR Screen-First Grounding, Drop-in JSON App Packs, Cryptographic Merkle Flight Receipts, and a Zero-Cheat Camera Rock-Paper-Scissors Arena.**

Zero login screens. Zero OTP gates. Zero SaaS lock-in. Runs free locally via Ollama or with your own API keys.

---

## Required & Optional API Keys (Read Before Running)

Skydive prompts you in the UI on first launch (`Setup Keys`) or reads `.env` at the project root:

| Environment Variable | Tier | Unlocks | Where to Get |
| --- | --- | --- | --- |
| `GEMINI_API_KEY` | **Recommended (Free Tier)** | Gemini 4 Live interactive voice + Screen-to-Action Computer Use + Camera RPS AI Referee | [Google AI Studio](https://aistudio.google.com/apikey) |
| `OPENAI_API_KEY` (`gsk_*` or `sk-*`) | **Optional Speedup** | Sub-second Groq Turn-1 UI planning (`qwen/qwen3.8-27b`, `openai/gpt-oss-20b`) | [Groq Console](https://console.groq.com/keys) |
| `OLLAMA_BASE_URL` | **100% Free Offline (No Key)** | Local intent routing & vision fallback (`http://localhost:11434`) | [Ollama](https://ollama.com/download) |

---

## Why Windows Skydive Stands Out

1. **Screen-First Smart Intent Engine (`UIA + RapidOCR + Win32 SendInput`)**
   - Understands what is **actually on screen right now**: clicks buttons inside modals (`Cancel`, `Continue`, `Scroll to choose`, `Follow`, model menu items, video titles) without opening duplicate apps or hallucinating completion when pixels didn't change.
   - Instant native Windows OS skills: split-screen window tiling, screenshot + paste/open, selection-only deletion (`Backspace`), timed reminders, smooth scrolling, and video fullscreen (`Button` / `f`).

2. **Rapid App Integration via Drop-in JSON App Packs (`app_packs/*.json`)**
   - Automatically indexes Windows taskbar pins, installed Start Menu apps (`400+`), and live windows.
   - Connect any new app (WhatsApp Beta, Spotify, VS Code, Chrome/Edge, Discord, Obsidian, custom internal tools) in seconds either via the **App Packs Drawer** in UI or by dropping a small JSON file into [`app_packs/`](./app_packs).

3. **Draft-First Messaging & In-HUD Safety Gate**
   - WhatsApp chats verify active contact headers before typing and stay in **Draft mode** until you explicitly say `"confirm"` or click **Confirm & Send**.

4. **Provably Fair, Zero-Cheat Live Camera Rock-Paper-Scissors**
   - Locks Skydive's move + random nonce under a `SHA-256` hash **before** countdown starts.
   - Real-time OpenCV hand tracking updates a live gesture emoji (`✊ / ✋ / ✌️`) as you move, auto-falls back to a local Windows OpenCV camera bridge if browser WebRTC is blocked, and returns `"unclear"` instead of guessing dark/empty frames.

5. **SHA-256 Merkle Flight Receipts + MCP Server**
   - Every mission seals step actions and frame hashes into a verifiable Merkle inclusion proof.
   - Ships [`backend/mcp_server.py`](./backend/mcp_server.py) for Cursor, Claude Code, and AntiGravity.

---

## 60-Second Windows Quickstart

### Prerequisites
- Windows 10 / 11
- Python 3.11+
- Node.js 18+

### Launch with One Script
```powershell
git clone https://github.com/Chandan-14r/windows-skydive.git
cd windows-skydive
copy .env.example .env
# Optional: paste your free GEMINI_API_KEY in .env (or configure inside the UI!)
.\start.ps1
```

Open **http://127.0.0.1:5173** — no login, no OTP walls.

---

## Integrate Any App in 10 Seconds (`app_packs/*.json`)

Drop a file like `app_packs/notion.json`:
```json
{
  "id": "notion",
  "name": "Notion",
  "category": "Productivity",
  "window_keywords": ["notion"],
  "actions": [
    {
      "label": "Quick Search",
      "goal": "Quick search in Notion",
      "triggers": ["quick search in notion"],
      "kind": "hotkey",
      "keys": ["ctrl", "p"],
      "focus_app": "notion"
    }
  ]
}
```
Restart or refresh the **App Packs** drawer and speak or click `"Quick search in Notion"`.

---

## Use as an MCP Server (Cursor / Claude Code / AntiGravity)

See [`mcp_config.example.json`](./mcp_config.example.json):
```json
{
  "mcpServers": {
    "windows-skydive": {
      "command": "backend\\.venv\\Scripts\\python.exe",
      "args": ["backend\\mcp_server.py"]
    }
  }
}
```

---

## Contributing & License

Pull requests adding new [`app_packs/`](./app_packs) integrations are welcome! See [`CONTRIBUTING.md`](./CONTRIBUTING.md) and [`INSTAGRAM_REEL_SCRIPT.md`](./INSTAGRAM_REEL_SCRIPT.md) for the showcase video blueprint.

Licensed under the **MIT License** ([`LICENSE`](./LICENSE)).
