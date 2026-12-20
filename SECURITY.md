# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in **Windows Skydive**, please **do not** open a public GitHub issue.

Instead, report it privately via GitHub Security Advisories on this repository:
`https://github.com/Chandan-14r/windows-skydive/security/advisories/new`

Please include:
- Affected version and mode (Desktop / Web / Connected)
- Reproduction steps or proof of concept
- Potential impact

## Security Architecture

Windows Skydive is designed with a **local-first, least-privilege** model:

1. **Loopback-only server** — The Windows backend binds strictly to `127.0.0.1` on an ephemeral port. It never listens on public network interfaces.
2. **One-time short-lived pairing** — Connected Mode only accepts the production origin (`https://windows-skydive.vercel.app`), requires an 8-digit one-time pairing code (valid 90 seconds, max 5 guesses), issues a 1-hour Bearer token in memory (no cookies, no URL tokens), and can be revoked instantly from either side.
3. **API key protection** — Personal API keys live exclusively in your local `.env` file. They are never embedded in frontend bundles, Git commits, installers, or Vercel deployments.
4. **Explicit confirmation gates** — Sending WhatsApp messages, placing voice/video calls, posting YouTube comments, and high-impact actions require a separate, exact, single-claim confirmation before submission.
5. **Prompt-injection resistance** — Paired browser sessions always enforce safety confirmations (`require_safety_confirmations=True`), and `voice/intent` classifies commands without executing them.
6. **Emergency stop** — Press `Esc` twice or click **Stop** at any time to halt active automation immediately.
7. **Screen & mic permissions** — Screen sharing in Web/Connected mode uses the browser's permission picker; microphone access is strictly opt-in.
