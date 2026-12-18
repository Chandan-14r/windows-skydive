# Windows Skydive

**Voice-first Windows desktop automation with live screen intelligence, safe WhatsApp drafting, app packs, and verifiable flight receipts.**

- **Website:** https://windows-skydive.vercel.app
- **Download Windows installer:** https://github.com/Chandan-14r/windows-skydive/releases/download/v1.0.2/WindowsSkydive-Setup-1.0.2.exe
- **Latest release:** https://github.com/Chandan-14r/windows-skydive/releases

Windows Skydive runs on your Windows PC. It does not require Python, Node.js, login, OTP, or a SaaS account.

## Main Feature: Voice Pilot

Voice Pilot is the primary way to use Skydive:

- Speak natural Windows commands
- Observe the live desktop with UIA + RapidOCR
- Launch apps, click visible controls, and type safely
- Confirm WhatsApp messages before sending
- Use Gemini Live voice or the local fallback

## New Intelligence

- **Correction-aware WhatsApp contact resolution:** phrases such as `change Amith Pat to Amith Bit` resolve to the corrected contact.
- **Safer contact selection:** Skydive never presses Enter blindly when it cannot verify a contact.
- **Faster UIA search:** shorter, more focused UIA scans reduce WhatsApp search latency.
- **First-run API-key guidance:** the desktop app explains which key unlocks Voice Pilot and links directly to the provider.
- **Public website:** the Vercel page highlights Voice Pilot and links to the Windows installer.

## Windows Installer

Download the installer, run it, and launch **Windows Skydive** from the Start menu or desktop shortcut.

The installer includes:

- The Windows desktop executable
- The local FastAPI backend
- The production frontend
- Built-in app packs
- Local database and settings

No Python or Node.js installation is required.

## API Keys

Keys are entered inside the desktop app and stored locally in `.env`. They are never placed in the public website.

| Key | Unlocks | Get a key |
| --- | --- | --- |
| `GEMINI_API_KEY` | Gemini Live Voice, computer-use vision, Camera RPS referee | [Google AI Studio](https://aistudio.google.com/apikey) |
| `OPENAI_API_KEY` / Groq `gsk_*` | Faster planning and optional provider support | [Groq Console](https://console.groq.com/keys) |
| `OLLAMA_BASE_URL` | Free local/offline fallback | [Ollama](https://ollama.com/download) |

## Other Features

- Screen-first UIA + RapidOCR grounding
- Windows taskbar, Start menu, and live-window discovery
- Drop-in JSON app packs
- Draft-first WhatsApp safety gate
- Camera Rock-Paper-Scissors with SHA-256 commit/reveal
- SHA-256 Merkle flight receipts
- MCP server support

## Run from Source

Requirements: Windows 10/11, Python 3.11+, and Node.js 18+.

```powershell
git clone https://github.com/Chandan-14r/windows-skydive.git
cd windows-skydive
Copy-Item .env.example .env
.\start.ps1
```

Open `http://127.0.0.1:5173`.

## License

MIT. See [LICENSE](./LICENSE).
