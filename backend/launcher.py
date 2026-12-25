"""Console-free Windows entry point. Single-instance, splash screen, clean shutdown."""
import ctypes
from ctypes import wintypes
import multiprocessing
import os
from pathlib import Path
import socket
import sys
import threading
import time
import traceback

APP_TITLE = "Windows Skydive"
OVERLAY_TITLE = "Windows Skydive Overlay"
MUTEX_NAME = "Local\\WindowsSkydive_SingleInstance_v1"
ERROR_ALREADY_EXISTS = 183
PREFERRED_PORTS = (48721, 48722, 48723, 48724, 48725)

OVERLAY_PLACEHOLDER_HTML = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8" /></head>
<body style="margin:0;height:100%;display:grid;place-items:center;overflow:hidden;background:#0b1120;color:#9ab2e8;font:13px 'Segoe UI',system-ui,sans-serif;">Loading Skydive Overlay…</body>
</html>"""

SPLASH_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<style>
  html, body {
    margin: 0; height: 100%; overflow: hidden;
    background: radial-gradient(ellipse at 50% 35%, #102454, #040818 68%);
    color: #f5f8ff; font-family: "Segoe UI", system-ui, sans-serif;
    display: grid; place-items: center; user-select: none;
  }
  .wrap { text-align: center; display: grid; gap: 18px; justify-items: center; }
  .mark {
    width: 68px; height: 68px; display: grid; grid-template-columns: 44% 1fr; gap: 4px;
    transform: perspective(120px) rotateY(-18deg);
    filter: drop-shadow(0 0 18px rgba(5, 186, 255, 0.55));
    animation: float 1.8s cubic-bezier(0.23, 1, 0.32, 1) infinite alternate;
  }
  .mark i {
    border-radius: 3px;
    background: linear-gradient(135deg, #7fffff, #00beff 58%, #267aff);
  }
  .mark i:nth-child(n+3) { background: linear-gradient(150deg, #0ae4ff, #066aff); }
  h1 { margin: 0; font-size: 26px; font-weight: 700; letter-spacing: -0.03em; }
  p { margin: 0; font-size: 13px; color: #9ab2e8; }
  .bar {
    width: 190px; height: 3px; border-radius: 99px;
    background: rgba(122, 234, 255, 0.16); overflow: hidden;
  }
  .bar span {
    display: block; height: 100%; width: 45%; border-radius: 99px;
    background: linear-gradient(90deg, #267aff, #44dbff);
    animation: slide 1.15s cubic-bezier(0.77, 0, 0.175, 1) infinite;
  }
  @keyframes slide {
    from { transform: translateX(-100%); }
    to { transform: translateX(240%); }
  }
  @keyframes float {
    from { transform: perspective(120px) rotateY(-18deg) translateY(0); }
    to { transform: perspective(120px) rotateY(-18deg) translateY(-5px); }
  }
  @media (prefers-reduced-motion: reduce) {
    .mark, .bar span { animation: none; }
    .bar span { width: 100%; opacity: 0.65; }
  }
</style>
</head>
<body>
  <div class="wrap">
    <div class="mark" aria-hidden="true"><i></i><i></i><i></i><i></i></div>
    <div>
      <h1>Windows Skydive</h1>
      <p>Starting desktop engine…</p>
    </div>
    <div class="bar"><span></span></div>
  </div>
</body>
</html>"""


def _focus_existing_window() -> bool:
    """Bring an already-running Windows Skydive window to the foreground."""
    if os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, APP_TITLE)
    if not hwnd:
        return False
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _claim_stable_local_socket() -> tuple[socket.socket, int]:
    """Bind to a deterministic loopback port so WebView2 preserves mic permissions & settings."""
    for candidate in PREFERRED_PORTS:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", candidate))
            return sock, int(sock.getsockname()[1])
        except OSError:
            sock.close()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    return sock, int(sock.getsockname()[1])


def _apply_overlay_toolwindow_styles(win_obj, *, ensure_hidden: bool = False) -> None:
    """Keep the auxiliary command overlay out of the Windows taskbar, previews, and Alt-Tab.

    Uses pure Win32 GWL_EXSTYLE flags (WS_EX_TOOLWINDOW, clearing WS_EX_APPWINDOW) rather than
    mutating WinForms Form.ShowInTaskbar, which calls RecreateHandle() and aborts WebView2 init.
    """
    if os.name != "nt" or win_obj is None:
        return
    hwnd = 0
    try:
        native = getattr(win_obj, "native", None)
        if native is not None:
            try:
                hwnd = int(native.Handle.ToInt64())
            except Exception:
                hwnd = 0
    except Exception:
        hwnd = 0
    if not hwnd:
        try:
            hwnd = int(ctypes.windll.user32.FindWindowW(None, OVERLAY_TITLE) or 0)
        except Exception:
            hwnd = 0
    if hwnd:
        try:
            _strip_taskbar_hwnd_flags(hwnd, hide=ensure_hidden)
        except Exception:
            pass


def _strip_taskbar_hwnd_flags(hwnd: int, *, hide: bool = False) -> None:
    """Apply WS_EX_TOOLWINDOW and remove WS_EX_APPWINDOW on a Win32 HWND."""
    user32 = ctypes.windll.user32
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_APPWINDOW = 0x00040000
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_FRAMECHANGED = 0x0020
    SW_HIDE = 0
    get_style = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_style = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    get_style.argtypes = [wintypes.HWND, ctypes.c_int]
    get_style.restype = ctypes.c_ssize_t
    set_style.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    set_style.restype = ctypes.c_ssize_t
    style = int(get_style(wintypes.HWND(hwnd), GWL_EXSTYLE) or 0)
    new_style = (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
    if new_style != style:
        set_style(wintypes.HWND(hwnd), GWL_EXSTYLE, new_style)
    user32.SetWindowPos(
        wintypes.HWND(hwnd),
        None,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )
    if hide:
        user32.ShowWindow(wintypes.HWND(hwnd), SW_HIDE)


def _acquire_single_instance_mutex():
    """Return a mutex handle if this is the primary instance, else None."""
    if os.name != "nt":
        return True
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return True
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return None
    return handle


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

    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        _focus_existing_window()
        return

    t_launch = time.perf_counter()
    import webview
    import uvicorn
    from app.config import settings
    from app.services import skydive_overlay_bridge, skydive_win32

    wx, wy, ww, wh = skydive_win32.get_work_area()
    overlay_w, overlay_h = 680, 220
    overlay_x = wx + max(0, (ww - overlay_w) // 2)
    overlay_y = wy + max(24, int(wh * 0.18))
    shutting_down = threading.Event()

    # Claim a stable loopback socket before starting the server so WebView2 keeps
    # microphone permissions and localStorage across restarts (never trusting an existing listener).
    sock, port = _claim_stable_local_socket()
    with sock:
        url = f"http://127.0.0.1:{port}"
        window = webview.create_window(
            APP_TITLE,
            html=SPLASH_HTML,
            width=1320, height=840, min_size=(830, 600), background_color="#040818",
            text_select=True,
        )
        overlay_win = webview.create_window(
            OVERLAY_TITLE,
            html=OVERLAY_PLACEHOLDER_HTML,
            width=overlay_w,
            height=overlay_h,
            x=overlay_x,
            y=overlay_y,
            min_size=(520, 150),
            frameless=True,
            on_top=True,
            hidden=True,
            resizable=True,
            easy_drag=False,
            text_select=True,
            background_color="#0b1120",
        )
        if hasattr(overlay_win.events, "before_show"):
            overlay_win.events.before_show += lambda: _apply_overlay_toolwindow_styles(overlay_win, ensure_hidden=False)
        if hasattr(overlay_win.events, "shown"):
            overlay_win.events.shown += lambda: (
                overlay_win.hide() if not skydive_overlay_bridge.is_overlay_visible() else None,
                _apply_overlay_toolwindow_styles(
                    overlay_win,
                    ensure_hidden=not skydive_overlay_bridge.is_overlay_visible(),
                ),
            )
        if hasattr(overlay_win.events, "loaded"):
            overlay_win.events.loaded += lambda: (
                overlay_win.hide() if not skydive_overlay_bridge.is_overlay_visible() else None,
                _apply_overlay_toolwindow_styles(
                    overlay_win,
                    ensure_hidden=not skydive_overlay_bridge.is_overlay_visible(),
                ),
            )

        def _on_overlay_closing():
            if shutting_down.is_set():
                return True
            try:
                skydive_overlay_bridge.hide_overlay_window(restore_focus=True)
            except Exception:
                try:
                    overlay_win.hide()
                except Exception:
                    pass
            return False

        def _on_main_closing():
            shutting_down.set()
            try:
                skydive_overlay_bridge.stop_global_hotkey()
            except Exception:
                pass
            try:
                skydive_overlay_bridge.unregister_desktop_overlay()
            except Exception:
                pass
            try:
                overlay_win.destroy()
            except Exception:
                pass
            return True

        overlay_win.events.closing += _on_overlay_closing
        window.events.closing += _on_main_closing

        overlay_loaded = threading.Event()

        def _ensure_overlay_loaded():
            if not overlay_loaded.is_set():
                overlay_loaded.set()
                try:
                    overlay_win.load_url(f"{url}/#overlay")
                except Exception:
                    pass

        def _show_overlay():
            _ensure_overlay_loaded()
            _apply_overlay_toolwindow_styles(overlay_win, ensure_hidden=False)
            overlay_win.show()
            if os.name == "nt":
                try:
                    _apply_overlay_toolwindow_styles(overlay_win, ensure_hidden=False)
                    user32 = ctypes.windll.user32
                    ov_hwnd = int(user32.FindWindowW(None, OVERLAY_TITLE) or 0)
                    if ov_hwnd:
                        skydive_win32.window_show_command("focus", ov_hwnd)
                        user32.SetForegroundWindow(ov_hwnd)
                except Exception:
                    pass
            try:
                overlay_win.evaluate_js("window.dispatchEvent(new Event('skydive:overlay-shown'))")
            except Exception:
                pass

        def _hide_overlay():
            try:
                overlay_win.hide()
            except Exception:
                pass
            _apply_overlay_toolwindow_styles(overlay_win, ensure_hidden=True)

        def _resize_overlay(w: int, h: int):
            try:
                overlay_win.resize(int(w), int(h))
            except Exception:
                pass

        server = uvicorn.Server(uvicorn.Config(
            "app.main:app", log_config=None, access_log=False,
            loop="asyncio", ws="websockets-sansio", http="h11",
        ))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)

        def start():
            _apply_overlay_toolwindow_styles(overlay_win, ensure_hidden=True)
            worker.start()
            while worker.is_alive() and not server.started:
                time.sleep(0.03)
            if server.started:
                startup_ms = int((time.perf_counter() - t_launch) * 1000)
                print(f"[Windows Skydive] Ready on {url} in {startup_ms}ms", flush=True)
                window.load_url(url)
                _ensure_overlay_loaded()
                try:
                    overlay_win.hide()
                except Exception:
                    pass
                _apply_overlay_toolwindow_styles(overlay_win, ensure_hidden=True)
                skydive_overlay_bridge.register_desktop_overlay(
                    show_cb=_show_overlay,
                    hide_cb=_hide_overlay,
                    resize_cb=_resize_overlay,
                )
                skydive_overlay_bridge.start_global_hotkey(settings.overlay_hotkey)
            else:
                window.load_html(
                    '<body style="color:#f5f8ff;background:#040818;font:16px Segoe UI;display:grid;'
                    'place-items:center;height:100vh;margin:0;text-align:center">'
                    '<div><h2>Could not start Windows Skydive</h2>'
                    '<p style="color:#9ab2e8">Check startup.log in the app folder and ensure WebView2 Runtime is installed.</p></div></body>'
                )

        app_folder = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
        storage_root = (
            Path(os.environ.get("APPDATA", str(app_folder))) / "pywebview"
            if os.name == "nt"
            else app_folder / "webview_profile"
        )
        try:
            webview.start(start, gui="edgechromium", private_mode=False, storage_path=str(storage_root))
        finally:
            shutting_down.set()
            try:
                skydive_overlay_bridge.stop_global_hotkey()
            except Exception:
                pass
            try:
                skydive_overlay_bridge.unregister_desktop_overlay()
            except Exception:
                pass
            try:
                overlay_win.destroy()
            except Exception:
                pass
            server.should_exit = True
            if worker.is_alive():
                worker.join(timeout=5)
            if os.name == "nt" and mutex not in (None, True):
                try:
                    ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(mutex))
                except Exception:
                    pass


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
            ctypes.windll.user32.MessageBoxW(
                0,
                "Could not start Windows Skydive. Check startup.log and "
                "ensure Microsoft Edge WebView2 Runtime is installed.",
                APP_TITLE,
                16,
            )
