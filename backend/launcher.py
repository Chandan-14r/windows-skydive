"""Frozen Windows Skydive launcher."""

import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
import webbrowser

import uvicorn

from app.main import app


def _is_skydive_server(port: int) -> bool:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/health",
            timeout=0.75,
        ) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return payload.get("service") == "Windows Skydive Standalone API"
    except (OSError, ValueError, urllib.error.URLError):
        return False


def _find_available_port(preferred: int) -> int:
    for port in (preferred, *range(8001, 8101)):
        if port == preferred and _is_skydive_server(port):
            return port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("No free local port available for Windows Skydive.")


def _open_browser_when_ready(port: int) -> None:
    url = f"http://127.0.0.1:{port}"
    for _ in range(60):
        if _is_skydive_server(port):
            webbrowser.open(url)
            return
        time.sleep(0.5)


def main() -> None:
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    try:
        preferred = int(os.environ.get("SKYDIVE_PORT", "8000"))
    except ValueError:
        preferred = 8000
    port = _find_available_port(preferred)
    browser_thread = threading.Thread(
        target=_open_browser_when_ready,
        args=(port,),
        daemon=True,
    )
    browser_thread.start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
