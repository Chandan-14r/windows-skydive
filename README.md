<div align="center">

# Windows Skydive

**Open-source, local-first AI desktop assistant for Windows.**  
Control apps, browse your signed-in tabs, draft WhatsApp messages safely, and automate your screen by voice or text — **no API key required to start.**

[![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?logo=windows&logoColor=white)](https://github.com/Chandan-14r/windows-skydive/releases/latest)
[![Release v1.2.0](https://img.shields.io/badge/Release-v1.2.0-10b981)](https://github.com/Chandan-14r/windows-skydive/releases/tag/v1.2.0)
[![Live Web Mode](https://img.shields.io/badge/Web%20Mode-Live%20Demo-38bdf8)](https://windows-skydive.vercel.app/#app)
[![License: MIT](https://img.shields.io/badge/License-MIT-slate)](LICENSE)

[**Download Windows Installer (v1.2.0)**](https://github.com/Chandan-14r/windows-skydive/releases/download/v1.2.0/WindowsSkydive-Setup-1.2.0.exe) · [**Try Web Mode**](https://windows-skydive.vercel.app/#app) · [**Run from Source**](#run-from-source) · [**Roadmap**](ROADMAP.md)

<br />

![Windows Skydive dashboard with voice controls, live desktop preview and quick actions](docs/dashboard.png)

</div>

---

## Why Windows Skydive?

- **Instant local-first execution** — Common Windows commands run deterministically via Win32 APIs and UI Automation in milliseconds, with no cloud round-trip.
- **No API key required** — Start immediately with deterministic controls and optional local [Ollama](https://ollama.com) models. Add Gemini, Groq, or OpenAI keys later only if you want live voice or complex vision planning.
- **Draft-first safety** — WhatsApp messages, voice/video calls, and public YouTube comments require an exact visible target and a separate explicit confirmation before submission.
- **Native Windows app** — Launches cleanly in its own WebView2 window with no terminal, a splash screen, single-instance focus, and upgrade-safe installs.
- **Verifiable flight receipts** — Every executed step is logged with latency and sealed with a SHA-256 Merkle receipt you can inspect and verify.

---

## Choose Your Mode

| Feature | Web Mode | Connected Mode | Windows Desktop App |
| --- | :---: | :---: | :---: |
| Try instantly in browser | Yes | Paired to PC | Native window |
| Popular site navigation & new-tab search | Yes | Yes | Yes |
| Built-in App Packs & Camera RPS | Yes | Yes | Yes |
| Speech dictation (Indian English & accents) | Yes | Yes | Yes |
| Launch/control installed Windows apps | — | Yes | Yes |
| UI Automation + RapidOCR screen clicking | — | Yes | Yes |
| WhatsApp drafts, calls & media viewer close | — | Yes (confirmed) | Yes (confirmed) |
| Live Gemini voice & API key management | — | Desktop only | Yes |
| Local Ollama offline models | — | Desktop only | Yes |

- **Windows app** — Download [`WindowsSkydive-Setup-1.2.0.exe`](https://github.com/Chandan-14r/windows-skydive/releases/download/v1.2.0/WindowsSkydive-Setup-1.2.0.exe), install on Windows 10/11, and launch from Start. Upgrades preserve your existing `.env`, database, and custom App Packs.
- **Web mode** — Open [windows-skydive.vercel.app/#app](https://windows-skydive.vercel.app/#app) directly on desktop or mobile.
- **Connected mode** — In the Windows app, click **Web link → Generate code**. On the same PC, open [windows-skydive.vercel.app/#app](https://windows-skydive.vercel.app/#app), click **Connect PC**, and enter the code within 90 seconds. Connections use loopback (`127.0.0.1`), expire after 1 hour, and can be revoked immediately.

---

## Architecture (Local-First Priority)

```mermaid
flowchart LR
  U["Voice or Text Command"] --> D["1. Deterministic Win32 / OS Rules"]
  D -->|handled| V["Verify Result & Log Step Receipt"]
  D -->|unresolved| A["2. Windows UI Automation (UIA)"]
  A -->|unique control| V
  A -->|sparse DOM / canvas| O["3. Local RapidOCR Grounding"]
  O -->|exact match| V
  O -->|needs reasoning| L["4. Local Ollama Model (Offline)"]
  L -->|no local model| C["5. Optional Cloud AI (Gemini / Groq / OpenAI)"]
  L --> V
  C --> V
```

---

## Supported Commands

**Desktop & Windows**
- *"Open Calculator"*, *"Open File Explorer"*, *"Open Notepad"*
- *"Take a screenshot"*, *"Minimize this window"*, *"Split screen with Edge and Notepad"*
- *"Scroll down faster"*, *"Scroll up a little"*, *"Go back to the previous page"*
- *"Zoom in"*, *"Set tab scale to 125%"*, *"Volume up"*, *"Mute"*
- *"Set a reminder for 15 minutes to stretch"*

**Mark LVIII add-on for Windows**
- *"Show system status"* or *"List open windows"*
- *"Snap Notepad left"*, *"Restore Notepad"* or *"Move Edge to the second monitor"*
- *"Mute Discord"*, *"Unmute Discord"* or *"Set Spotify volume to 35%"*

**Browser & YouTube**
- *"Open my GitHub repositories"* (preserves your signed-in account & tabs)
- *"Search Google for Python and click the third result"*
- *"Search Reddit for Windows 11 tips"* / *"Search YouTube for piano lessons"*
- *"Play the second video"*, *"Maximize the YouTube video"*
- *"Add a YouTube comment saying 'Great explanation!'"* *(requires explicit confirmation)*

**WhatsApp (Draft-First & Confirmed)**
- *"Send Hello there to Alex Chen on WhatsApp"* *(drafts only, waits for confirmation)*
- *"Video call Alex Chen on WhatsApp"* *(waits for confirmation before calling)*
- *"Close the photo viewer in WhatsApp"* *(clicks the actual viewer Close button)*
- *"Confirm"* or *"Cancel"*

**Screen Understanding & Follow-ups**
- *"Click the download icon"*, *"Click the same button again"*, *"Close this popup"*
- Press `Ctrl+K` or `/` to jump to command input; press `Esc` twice or click **Stop** to halt immediately.

---

## Run from Source

```powershell
git clone https://github.com/Chandan-14r/windows-skydive.git
cd windows-skydive
.\start.ps1
```

`start.ps1` creates `.env` from `.env.example`, prepares the Python virtual environment and frontend dependencies, picks free loopback ports, and starts both backend and UI.

### Optional Mark LVIII integration

The **Mark LVIII** sidebar panel shows CPU, RAM, system disk use, uptime, and GPU usage when available. Select a window name to focus it, use the icons to arrange it, or open **App audio** to adjust an app on the default playback device. The panel refreshes while open on the local desktop. Standard Skydive sessions handle commands and record results without taking an extra screenshot for Mark actions.

For noncommercial use, install Python 3.12 and run this once from the project root.

```powershell
py -3.12 backend\install_mark_lviii.py
```

For an installed build with this feature, run `py -3.12 _internal\install_mark_lviii.py` from the application folder instead. Both use the same per-user installation. Setup downloads the selected files and Python dependencies. Commands run locally after setup and require no API key. Live voice still uses the voice provider you configured.

- Named snap and restore commands choose the frontmost matching app. Use the panel to choose among multiple windows. Displays are numbered from left to right. Restore a minimized window before moving it between displays.
- Audio controls apply to all matching sessions of the executable. A browser's volume affects all its tabs on that device. Setting a percentage unmutes the app. Play audio first if an app is missing.
- The worker runs separately from Skydive. It uses the window, screen and system modules from [Mark LVIII by FatihMakes](https://github.com/FatihMakes/Mark-LVIII/tree/87ae1c6c50acbbee19020fe646b0f04512a70635). Skydive handles routing, target validation and per-app volume. The worker checks file hashes before importing the pinned modules. It never starts Mark's GUI, microphone, plugin loader or background agent.
- The [upstream license](https://github.com/FatihMakes/Mark-LVIII/blob/87ae1c6c50acbbee19020fe646b0f04512a70635/LICENSE) is [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/). The upstream files and license are installed separately in `%LOCALAPPDATA%\WindowsSkydive\MarkLVIII\87ae1c6c\source`. Skydive's MIT distribution includes the adapter and setup script. To disable the integration, close Skydive and rename the `87ae1c6c` folder. Rerun setup to repair an installation.

### Building the Windows Installer

Use Python 3.12 in `backend/.venv312`, install `installer/requirements.txt`, run `npm ci` in `frontend`, and run `./installer/build.ps1` with [Inno Setup 6](https://jrsoftware.org/isinfo.php) installed. Output lands in `dist/`. Never include `.env` or `backend/data/` in any build.

---

## Troubleshooting

- **Connected Mode says "Couldn't reach Windows Skydive"** — Ensure the desktop app is open on the same PC, click **Test connection**, and allow **Local Network Access** when Chrome/Edge prompts you. If your browser blocks loopback requests, use the **Copy local address** fallback card to open the local dashboard directly.
- **Voice dictation unavailable** — Allow microphone access in your browser/WebView2. Choose **Settings → Speech language** (defaults to `English (India)`). As a fallback, focus the command box and press `Win + H`.
- **SmartScreen warning on install** — Public builds are not yet Authenticode-signed (see [ROADMAP.md](ROADMAP.md)). Click **More info → Run anyway** only if you downloaded the installer from this repository's official Releases page.

---

## Privacy, Security & Contributing

- [Security Policy](SECURITY.md) — loopback-only architecture, one-time pairing, confirmation gates, API key safety.
- [Changelog](CHANGELOG.md) — release history and performance fixes.
- [Roadmap](ROADMAP.md) — upcoming milestones.
- [Contributing](CONTRIBUTING.md) — how to add community App Packs (`app_packs/*.json`) and run tests.

<div align="center">
  <img src="docs/dashboard-mobile.png" alt="Windows Skydive responsive mobile web layout" width="320" />
</div>
