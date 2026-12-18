"""Frozen Windows Skydive launcher."""

import os
import socket
import threading
import time
import urllib.error
import urllib.request

import uvicorn
import webview

from app.main import app


def _is_skydive_server(port: int) -> bool:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/",
            timeout=1.5,
        ) as response:
            page = response.read().decode("utf-8", errors="ignore")
        return "Windows Skydive" in page
    except (OSError, urllib.error.URLError):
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


def _wait_for_server(port: int) -> bool:
    for _ in range(60):
        if _is_skydive_server(port):
            return True
        time.sleep(0.5)
    return False


def _run_server(port: int) -> None:
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="info",
    )
    uvicorn.Server(config).run()


def main() -> None:
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    try:
        preferred = int(os.environ.get("SKYDIVE_PORT", "8000"))
    except ValueError:
        preferred = 8000
    port = _find_available_port(preferred)
    if _is_skydive_server(port):
        url = f"http://127.0.0.1:{port}"
    else:
        server_thread = threading.Thread(target=_run_server, args=(port,), daemon=True)
        server_thread.start()
        if not _wait_for_server(port):
            raise RuntimeError("Windows Skydive server did not start.")
        url = f"http://127.0.0.1:{port}"

    webview.create_window(
        "Windows Skydive",
        url=url,
        width=1280,
        height=820,
        min_size=(960, 640),
        background_color="#05070b",
        text_select=False,
    )
    webview.start(gui="edgechromium", private_mode=False)


if __name__ == "__main__":
    main()
