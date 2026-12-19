# Windows Skydive

Control your Windows desktop by voice or text. Open apps, search the web, and switch between **Act** to run a command and **Guide** to see where to click.

![Windows Skydive dashboard with voice controls, desktop preview and quick actions](docs/dashboard.png)

[Download Windows Skydive v1.1.0](https://github.com/Chandan-14r/windows-skydive/releases/download/v1.1.0/WindowsSkydive-Setup-1.1.0.exe) · [Try web mode](https://windows-skydive.vercel.app/#app) · [Run from source](#launch-with-one-script) · [See the narrow-screen layout](docs/dashboard-mobile.png)

Try **Open my GitHub repositories** or choose **Calculator** under Quick Actions. Basic commands work without an API key. Open **History** to review the steps and receipt for a command.

Common desktop actions use Windows controls directly. When a command needs interpretation, Skydive tries an installed local Ollama model first, then configured cloud providers. WhatsApp messages and calls require an exact visible recipient and a separate confirmation before submission.

Desktop preview starts hidden. Select **Start preview** to see your screen. Hiding the preview only changes what the dashboard displays. Desktop automation can still capture screenshots, and live voice can share audio and screen images with Gemini.

---

## Choose where to run commands

- **Windows app** — Install v1.1.0 on Windows 10 or 11 and open Windows Skydive from Start. The dashboard uses Microsoft Edge WebView2. Close the window to stop the local service. You can upgrade in place while the old app is closed. The installer leaves the existing `.env` and local data in place.
- **Web mode** — Try popular sites, new-tab searches, simple arithmetic, App Packs, browser dictation and rock-paper-scissors. The web assistant recognizes specific commands. Try “Search YouTube for piano lessons”. History lives in your browser tab. Camera gestures use a model downloaded from Google and run in the browser.
- **Connected mode** — In the Windows app, select **Web link → Generate code**. On the same PC, visit [the dashboard](https://windows-skydive.vercel.app/#app), select **Connect PC**, and enter the entire code within 90 seconds. Allow local network access if your browser asks. Only pair a tab you trust. It can see apps, open windows, command history and pending drafts and can run commands on your PC. Configure keys only in the Windows app.

The connection uses loopback and expires after an hour. Select **Connected PC → Disconnect PC** or disconnect from **Web link** on Windows. Reloading the website also ends the tab’s connection. Stop running commands before disconnecting. Screen sharing in the browser is optional and separate from the desktop engine’s ability to capture frames. Review dictated text before running commands on the web.

## Building the installer

Use Python 3.12 in `backend/.venv312`, install `installer/requirements.txt`, run `npm ci` in `frontend`, then run `./installer/build.ps1` from PowerShell with Inno Setup 6 installed. The installer is written to `dist`. Never add your local environment file or runtime data to an installer.

## Voice and scrolling

**Voice Assistant** runs commands as you speak. Replies appear in **AI Assistant**. Select **Text only** to enable spoken replies or **Voice on** to mute them. The browser remembers this preference. The expand button shows recent turns until the page reloads.

**Type Command → Dictate** puts speech into the editable command box. Review it before running. Dictation uses browser speech recognition, which may use an online service. If unavailable, focus the box and press **Windows + H**. Switching to Type Command disconnects hands-free voice.

For **Scroll up** and **Scroll down**, hover over the pane you want to move. If a browser sidebar stays still, Skydive retries once over the middle of the page. A change in the content area is a visual check. Animations can affect that check.

## API keys and local models

Select **API Keys** in the dashboard or configure the project’s local `.env` file.

| Environment Variable | Tier | Unlocks | Where to Get |
| --- | --- | --- | --- |
| `GEMINI_API_KEY` | Optional | Gemini Live voice, transcription, desktop planning and camera referee | [Google AI Studio](https://aistudio.google.com/apikey) |
| `OPENAI_API_KEY` (`gsk_*` or `sk-*`) | Optional | Groq or OpenAI desktop planning when local interpretation is unavailable | [Groq Console](https://console.groq.com/keys) |
| `OLLAMA_BASE_URL` | Local, no key | Local interpretation with a running Ollama model (`http://localhost:11434`) | [Ollama](https://ollama.com/download) |

### WhatsApp commands

Use the exact saved contact name, including any emoji. Try `Find Alex Chen on WhatsApp`, `Draft a message to Alex Chen on WhatsApp saying "See you at 5!"`, `Call Alex Chen` or `Video call Alex Chen`. Review the recipient and draft, then issue a separate `confirm` or `cancel`. Confirmation expires after three minutes and can be used once. If the chat or text changes, issue a fresh command. A cleared editor does not establish delivery.

The Windows integration uses the accessibility labels in WhatsApp Beta’s English interface. Skydive checks for a photo or PDF viewer before acting. A generic X needs a visible viewer control such as Zoom in. You can also say `Close the PDF viewer in WhatsApp`.

To message two people in sequence, try these commands one at a time.

1. `Type "See you at five" in WhatsApp chat with Alex Chen`
2. Check the name and text, then say `confirm`.
3. `Now send "Running late" to Sam Reed on WhatsApp`
4. Check Sam’s draft and say `confirm` again.

Starting a new named message for a different recipient leaves any earlier draft unsent and invalidates its confirmation. If Skydive finds multiple matching contacts, give the exact saved name. Skydive leaves existing text in the destination chat untouched.

### Clicking visible controls

Try `Click the Save button` or `Click on the second video on the YouTube page`. Skydive checks the foreground window before clicking. It counts visible YouTube videos from left to right, then top to bottom, counting each video's thumbnail and title once. Playback uses the current YouTube tab. Searches and ordinary website navigation open a new tab.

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
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# Optional: paste your free GEMINI_API_KEY in .env (or configure inside the UI!)
.\start.ps1
```

Open the frontend address printed by the script. It defaults to **http://127.0.0.1:5173** and chooses a free port if needed.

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
