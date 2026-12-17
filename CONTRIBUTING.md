# Contributing to VERITAS Skydive

We love contributions—especially new **App Packs** in `app_packs/*.json`!

## Adding a Community App Pack
1. Create a lowercase file `app_packs/<app-name>.json`.
2. Define `"id"`, `"name"`, `"category"`, `"window_keywords"`, and `"actions"` using `"kind": "launch" | "url" | "hotkey" | "press_key"`.
3. Run tests before opening a PR:
   ```powershell
   cd backend
   .\.venv\Scripts\python.exe -m pytest -v
   ```
