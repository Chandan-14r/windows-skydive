"""Console-free Windows entry point. The UI and API share a private loopback socket."""
import ctypes
import multiprocessing
import os
from pathlib import Path
import socket
import sys
import threading
import time
import traceback


def run():
    if sys.argv[1:3] == ["--overlay", "--parent-pid"]:
        if sys.stdin is None:
            import msvcrt
            kernel = ctypes.windll.kernel32
            kernel.GetStdHandle.restype = ctypes.c_void_p
            sys.stdin = os.fdopen(msvcrt.open_osfhandle(kernel.GetStdHandle(-10), os.O_RDONLY), encoding="utf8")
        from app.services.skydive_overlay import SkydiveOverlayHUD
        SkydiveOverlayHUD(parent_pid=int(sys.argv[3])).run()
        return
    import webview
    import uvicorn

    # Claim the socket before starting the server. Never trust an existing listener.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        window = webview.create_window(
            "Windows Skydive",
            html='<body style="background:#060e24;color:#63dcff;font:22px Segoe UI;display:grid;'
                 'place-items:center">Starting Windows Skydive…</body>',
            width=1320, height=840, min_size=(830, 600), background_color="#060e24",
            text_select=True,
        )
        server = uvicorn.Server(uvicorn.Config("app.main:app", log_config=None, access_log=False,
                                                loop="asyncio", ws="websockets-sansio", http="h11"))

        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)

        def start():
            worker.start()
            while worker.is_alive() and not server.started:
                time.sleep(0.04)
            if server.started:
                window.load_url(url)
            else:
                window.load_html('<body style="color:white;background:#060e24;font:18px Segoe UI">'
                                 'Could not start Skydive. Check the startup log in the app folder.</body>')

        try:
            webview.start(start, gui="edgechromium", private_mode=False)
        finally:
            server.should_exit = True
            if worker.is_alive():
                worker.join(timeout=5)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    folder = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
    if sys.stderr is None:
        sys.stdout = sys.stderr = open(folder / "startup.log", "a", encoding="utf8", buffering=1)
    try:
        run()
    except Exception:
        traceback.print_exc()
        if "--overlay" not in sys.argv:
            ctypes.windll.user32.MessageBoxW(0, "Could not start Windows Skydive. Check startup.log and "
                                             "ensure Microsoft Edge WebView2 Runtime is installed.", "Windows Skydive", 16)
