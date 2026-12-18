"""Frozen Windows Skydive launcher."""

import os
import threading
import time
import webbrowser

import uvicorn

from app.main import app


def main() -> None:
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    port = int(os.environ.get("SKYDIVE_PORT", "8000"))
    browser_thread = threading.Thread(
        target=lambda: (time.sleep(1.5), webbrowser.open(f"http://127.0.0.1:{port}")),
        daemon=True,
    )
    browser_thread.start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
