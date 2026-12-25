"""Windows OS App Catalog, PerMonitorV2 Window Enumeration, and Bounded UIA Perception for Skydive v2.0."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
from difflib import SequenceMatcher
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import threading
import time
from typing import Any
import uuid

logger = logging.getLogger(__name__)

_CATALOG_TTL_SEC = 300.0
_START_APPS_TIMEOUT_SEC = 9.0

_catalog_lock = threading.Lock()
_catalog_cache: dict[str, Any] | None = None
_catalog_cached_at_mono: float = 0.0
_quick_catalog_cache: dict[str, Any] | None = None
_quick_catalog_cached_at_mono: float = 0.0
_catalog_inflight_event: threading.Event | None = None

_EXCLUDED_POWER_NAMES: set[str] = {
    "shutdown",
    "shut down",
    "restart",
    "reboot",
    "sleep",
    "hibernate",
    "logoff",
    "log off",
    "sign out",
    "lock",
}

_EXCLUDED_WINDOW_TITLES: set[str] = {
    "program manager",
    "windows input experience",
    "microsoft text input application",
    "nvidia geforce overlay",
    "popuphost",
}

_EXCLUDED_WINDOW_PROCS: set[str] = {
    "textinputhost.exe",
    "shellexperiencehost.exe",
}

_LEADING_VERBS_RE = re.compile(
    r"^(?:please\s+)?(?:can you\s+|could you\s+)?(?:open|launch|start|run|show|switch to|go to|bring up|focus)\s+(?:the\s+|my\s+)?",
    re.IGNORECASE,
)
_TRAILING_NOISE_RE = re.compile(
    r"\s+(?:app|application|program|software|window|folder|directory)$",
    re.IGNORECASE,
)

# COM GUID helpers
class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _VARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("wReserved1", ctypes.c_ushort),
        ("wReserved2", ctypes.c_ushort),
        ("wReserved3", ctypes.c_ushort),
        ("val", ctypes.c_longlong),
        ("pad", ctypes.c_longlong),
    ]


def _guid_from_str(guid_str: str) -> _GUID:
    g = _GUID()
    ctypes.memmove(ctypes.byref(g), uuid.UUID(guid_str).bytes_le, 16)
    return g


_CLSID_SHELL_LINK = _guid_from_str("{00021401-0000-0000-C000-000000000046}")
_IID_ISHELL_LINK_W = _guid_from_str("{000214F9-0000-0000-C000-000000000046}")
_IID_IPERSIST_FILE = _guid_from_str("{0000010b-0000-0000-C000-000000000046}")

_CLSID_CUI_AUTOMATION = _guid_from_str("{FF48DBA4-60EF-4201-AA87-54103EEF594E}")
_IID_IUI_AUTOMATION = _guid_from_str("{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}")

_KNOWN_FOLDER_IDS: dict[str, str] = {
    "Desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "Documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "Pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "Videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
    "Music": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
}

# UIA ControlType IDs -> compact labels
_UIA_CONTROL_TYPES: dict[int, tuple[str, bool]] = {
    50000: ("button", False),
    50002: ("checkbox", False),
    50003: ("combobox", True),
    50004: ("edit", True),
    50005: ("hyperlink", False),
    50007: ("listitem", False),
    50011: ("menuitem", False),
    50013: ("radio", False),
    50019: ("tab", False),
    50023: ("splitbutton", False),
    50029: ("dataitem", False),
    50030: ("document", True),
}

_UIA_PROP_BOUNDING_RECT = 30001
_UIA_PROP_CONTROL_TYPE = 30003
_UIA_PROP_NAME = 30005
_UIA_PROP_HAS_FOCUS = 30008
_UIA_PROP_IS_ENABLED = 30010
_UIA_PROP_AUTOMATION_ID = 30011
_UIA_PROP_IS_PASSWORD = 30019
_UIA_PROP_IS_OFFSCREEN = 30022


def _ensure_dpi_awareness() -> None:
    """Enable PerMonitorV2 DPI awareness on the calling thread for physical pixel coordinates."""
    if os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        if hasattr(user32, "SetThreadDpiAwarenessContext"):
            user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _get_screen_metrics() -> tuple[int, int]:
    _ensure_dpi_awareness()
    if os.name == "nt":
        try:
            user32 = ctypes.windll.user32
            w = int(user32.GetSystemMetrics(0))
            h = int(user32.GetSystemMetrics(1))
            if w > 0 and h > 0:
                return w, h
        except Exception:
            pass
    return 1920, 1080


def _norm_coord(val: float, span: int) -> int:
    if span <= 0:
        return 0
    return max(0, min(999, int(round((val / float(span)) * 999.0))))


@contextmanager
def _com_context():
    """Initialize MTA COM for the current thread and release only if this call initialized it."""
    if os.name != "nt":
        yield
        return
    ole32 = ctypes.windll.ole32
    hr = ole32.CoInitializeEx(None, 0)
    should_uninit = hr in (0, 1)
    try:
        yield
    finally:
        if should_uninit:
            try:
                ole32.CoUninitialize()
            except Exception:
                pass


def _vtbl(ptr: int | ctypes.c_void_p) -> Any:
    raw = ptr.value if isinstance(ptr, ctypes.c_void_p) else int(ptr)
    return ctypes.cast(
        ctypes.cast(raw, ctypes.POINTER(ctypes.c_void_p)).contents,
        ctypes.POINTER(ctypes.c_void_p),
    )


def _com_release(ptr: int | ctypes.c_void_p | None) -> None:
    if not ptr:
        return
    raw = ptr.value if isinstance(ptr, ctypes.c_void_p) else int(ptr)
    if not raw:
        return
    try:
        v = _vtbl(raw)
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(v[2])(ctypes.c_void_p(raw))
    except Exception:
        pass


def _read_and_free_bstr(bstr_val: int | None) -> str:
    if not bstr_val:
        return ""
    oleaut32 = ctypes.windll.oleaut32
    oleaut32.SysStringLen.argtypes = [ctypes.c_void_p]
    oleaut32.SysStringLen.restype = ctypes.c_uint
    oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
    oleaut32.SysFreeString.restype = None
    p = ctypes.c_void_p(bstr_val)
    try:
        length = oleaut32.SysStringLen(p)
        if not length:
            return ""
        return ctypes.wstring_at(p, length)
    finally:
        oleaut32.SysFreeString(p)


def _get_known_folder_path(name: str) -> str:
    fallback = str(Path.home() / name)
    guid_str = _KNOWN_FOLDER_IDS.get(name)
    if os.name != "nt" or not guid_str:
        return fallback
    try:
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        folder_id = _guid_from_str(guid_str)
        out_ptr = ctypes.c_wchar_p()
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(out_ptr))
        if hr == 0 and out_ptr.value:
            resolved = str(out_ptr.value)
            ole32.CoTaskMemFree(out_ptr)
            if resolved:
                return resolved
    except Exception:
        pass
    return fallback


def _is_power_shortcut(name: str, target_path: str = "") -> bool:
    low_name = " ".join(name.lower().strip().split())
    if low_name in _EXCLUDED_POWER_NAMES:
        return True
    if target_path and Path(target_path).name.lower() == "shutdown.exe":
        return True
    return False


def _resolve_lnk_batch(paths: list[Path]) -> dict[str, tuple[str, str]]:
    """Resolve `.lnk` target path and arguments in bulk via COM IShellLinkW."""
    results: dict[str, tuple[str, str]] = {}
    if os.name != "nt" or not paths:
        return results

    with _com_context():
        ole32 = ctypes.windll.ole32
        sl = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(
            ctypes.byref(_CLSID_SHELL_LINK),
            None,
            1,
            ctypes.byref(_IID_ISHELL_LINK_W),
            ctypes.byref(sl),
        )
        if hr != 0 or not sl.value:
            return results
        pf = ctypes.c_void_p()
        try:
            sl_vtbl = _vtbl(sl.value)
            qi = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.POINTER(_GUID),
                ctypes.POINTER(ctypes.c_void_p),
            )(sl_vtbl[0])
            if qi(sl, ctypes.byref(_IID_IPERSIST_FILE), ctypes.byref(pf)) != 0 or not pf.value:
                return results
            pf_vtbl = _vtbl(pf.value)
            load_fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p, wintypes.DWORD)(pf_vtbl[5])
            get_path = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
            )(sl_vtbl[3])
            get_args = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int)(sl_vtbl[10])

            t_buf = ctypes.create_unicode_buffer(1024)
            a_buf = ctypes.create_unicode_buffer(1024)
            for p in paths:
                key = str(p)
                try:
                    if load_fn(pf, key, 0) != 0:
                        continue
                    t_buf[0] = "\0"
                    a_buf[0] = "\0"
                    get_path(sl, t_buf, 1024, None, 0)
                    get_args(sl, a_buf, 1024)
                    target = os.path.expandvars(t_buf.value.strip())
                    args = a_buf.value.strip()
                    results[key] = (target, args)
                except Exception:
                    continue
        finally:
            _com_release(pf.value)
            _com_release(sl.value)
    return results


def _build_aliases(name: str, extra: list[str] | None = None, target: str = "") -> list[str]:
    seen: set[str] = set()
    aliases: list[str] = []

    def _add(val: str) -> None:
        cleaned = " ".join(val.lower().strip().split())
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            aliases.append(cleaned)

    _add(name)
    _add(name.replace(" ", ""))
    if extra:
        for item in extra:
            _add(item)
    if target:
        stem = Path(target).stem.lower()
        if stem and stem not in {"msedge_proxy", "chrome_proxy", "explorer", "applicationframehost"}:
            _add(stem)
    return aliases


def _collect_builtin_entries() -> list[dict[str, Any]]:
    downloads_dir = _get_known_folder_path("Downloads")
    documents_dir = _get_known_folder_path("Documents")
    desktop_dir = _get_known_folder_path("Desktop")
    pictures_dir = _get_known_folder_path("Pictures")
    videos_dir = _get_known_folder_path("Videos")
    music_dir = _get_known_folder_path("Music")

    specs: list[tuple[str, str, list[str]]] = [
        ("Calculator", "calc.exe", ["calc", "calculator", "win calc", "windows calculator"]),
        ("Notepad", "notepad.exe", ["notepad", "text editor", "note pad"]),
        ("File Explorer", "explorer.exe", ["explorer", "file explorer", "file manager", "windows explorer", "files", "my files", "this pc", "my computer"]),
        ("Display Settings", "ms-settings:display", ["display settings", "display", "screen resolution", "monitor settings"]),
        ("Settings", "ms-settings:", ["settings", "windows settings", "system settings"]),
        ("Task Manager", "taskmgr.exe", ["task manager", "taskmgr", "processes"]),
        ("Terminal", "wt.exe", ["terminal", "windows terminal", "wt"]),
        ("Command Prompt", "cmd.exe", ["cmd", "command prompt"]),
        ("PowerShell", "powershell.exe", ["powershell", "windows powershell"]),
        ("Google Chrome", "chrome", ["chrome", "google chrome", "chrome browser"]),
        ("Microsoft Edge", "msedge", ["edge", "microsoft edge", "msedge"]),
        ("Paint", "mspaint.exe", ["paint", "mspaint", "ms paint"]),
        ("Snipping Tool", "ms-screenclip:", ["snipping tool", "screen snip", "snip"]),
        ("Sound Settings", "ms-settings:sound", ["sound settings", "audio settings"]),
        ("Bluetooth Settings", "ms-settings:bluetooth", ["bluetooth", "bluetooth settings"]),
        ("Network Settings", "ms-settings:network", ["network settings", "wifi settings", "wi-fi settings"]),
        ("Control Panel", "control.exe", ["control panel", "control"]),
        ("WhatsApp", "whatsapp:", ["whatsapp", "whatsapp desktop", "wa"]),
        ("Downloads", downloads_dir, ["downloads", "downloads folder", "download", "my downloads"]),
        ("Documents", documents_dir, ["documents", "documents folder", "my documents"]),
        ("Desktop", desktop_dir, ["desktop", "desktop folder"]),
        ("Pictures", pictures_dir, ["pictures", "pictures folder", "photos"]),
        ("Videos", videos_dir, ["videos", "videos folder"]),
        ("Music", music_dir, ["music", "music folder"]),
    ]
    return [
        {
            "name": name,
            "aliases": _build_aliases(name, extra),
            "launch": launch,
            "kind": "builtin",
            "shortcut_path": "",
        }
        for name, launch, extra in specs
    ]


def _collect_taskbar_pins() -> list[dict[str, Any]]:
    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        return []
    tb_dir = Path(appdata) / "Microsoft" / "Internet Explorer" / "Quick Launch" / "User Pinned" / "TaskBar"
    if not tb_dir.is_dir():
        return []

    lnks = sorted(p for p in tb_dir.iterdir() if p.is_file() and p.suffix.lower() == ".lnk")
    resolved = _resolve_lnk_batch(lnks)
    items: list[dict[str, Any]] = []
    for p in lnks:
        name = p.stem.strip()
        target, _args = resolved.get(str(p), ("", ""))
        if not name or _is_power_shortcut(name, target):
            continue
        extra: list[str] = []
        low = name.lower()
        if low == "gemini":
            extra.extend(["google gemini", "gemini app"])
        elif low == "youtube":
            extra.extend(["yt", "youtube app"])
        elif low == "microsoft edge":
            extra.extend(["edge", "msedge"])
        elif low == "file explorer":
            extra.extend(["explorer", "files"])
        items.append(
            {
                "name": name,
                "aliases": _build_aliases(name, extra, target),
                "launch": str(p),
                "kind": "taskbar",
                "shortcut_path": str(p),
            }
        )
    return items


def _collect_desktop_items() -> list[dict[str, Any]]:
    candidate_dirs: list[Path] = []
    seen_dirs: set[str] = set()
    for p in (Path(_get_known_folder_path("Desktop")), Path.home() / "Desktop"):
        try:
            if p.is_dir():
                key = str(p.resolve()).lower()
                if key not in seen_dirs:
                    seen_dirs.add(key)
                    candidate_dirs.append(p)
        except Exception:
            continue

    raw_entries: list[Path] = []
    lnk_paths: list[Path] = []
    for d in candidate_dirs:
        try:
            for child in sorted(d.iterdir(), key=lambda x: x.name.lower()):
                if child.name.lower() == "desktop.ini" or child.name.startswith("."):
                    continue
                if child.is_dir():
                    raw_entries.append(child)
                elif child.is_file():
                    ext = child.suffix.lower()
                    if ext in {".lnk", ".url", ".exe"}:
                        raw_entries.append(child)
                        if ext == ".lnk":
                            lnk_paths.append(child)
        except Exception:
            continue

    resolved = _resolve_lnk_batch(lnk_paths)
    items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for p in raw_entries:
        is_dir = p.is_dir()
        ext = "" if is_dir else p.suffix.lower()
        name = p.name if is_dir else p.stem
        name = name.strip()
        target, _ = resolved.get(str(p), ("", ""))
        if not name or _is_power_shortcut(name, target):
            continue
        dedup_key = f"{name.lower()}|{is_dir}"
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        extra: list[str] = []
        if is_dir:
            extra.append(f"{name.lower()} folder")
        shortcut_path = str(p) if ext in {".lnk", ".url"} else ""
        items.append(
            {
                "name": name,
                "aliases": _build_aliases(name, extra, target),
                "launch": str(p),
                "kind": "desktop",
                "shortcut_path": shortcut_path,
            }
        )
    return items


def _fetch_start_apps_bounded(timeout_sec: float = _START_APPS_TIMEOUT_SEC) -> list[dict[str, Any]]:
    if os.name != "nt":
        return []
    ps_cmd = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
        "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw_out = (proc.stdout or "").strip()
        if proc.returncode != 0 or not raw_out:
            return []
        parsed = json.loads(raw_out)
    except Exception as exc:
        logger.debug("Bounded Get-StartApps query skipped/timed out: %s", exc)
        return []

    rows = [parsed] if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
    items: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("Name") or "").strip()
        app_id = str(row.get("AppID") or "").strip()
        if not name or not app_id or _is_power_shortcut(name, app_id):
            continue
        low = name.lower()
        if low.startswith("uninstall "):
            continue
        items.append(
            {
                "name": name,
                "aliases": _build_aliases(name),
                "launch": f"shell:AppsFolder\\{app_id}",
                "kind": "start_app",
                "shortcut_path": "",
            }
        )
    return items


def _collect_start_menu_lnk_fallback() -> list[dict[str, Any]]:
    """Fast local Start Menu shortcut fallback when Get-StartApps times out."""
    roots: list[Path] = []
    for env_key in ("APPDATA", "PROGRAMDATA"):
        base = os.environ.get(env_key, "")
        if base:
            p = Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            if p.is_dir():
                roots.append(p)
    lnks: list[Path] = []
    for r in roots:
        try:
            for p in r.rglob("*.lnk"):
                if len(lnks) >= 120:
                    break
                lnks.append(p)
        except Exception:
            continue
    resolved = _resolve_lnk_batch(lnks)
    items: list[dict[str, Any]] = []
    for p in lnks:
        name = p.stem.strip()
        target, _ = resolved.get(str(p), ("", ""))
        if not name or _is_power_shortcut(name, target) or "uninstall" in name.lower():
            continue
        items.append(
            {
                "name": name,
                "aliases": _build_aliases(name, target=target),
                "launch": str(p),
                "kind": "start_app",
                "shortcut_path": str(p),
            }
        )
    return items


def _collect_registry_uwp_entries() -> list[dict[str, Any]]:
    """Fast (<3ms) Win32 registry enumeration of installed Microsoft Store / MSIX UWP apps."""
    if os.name != "nt":
        return []
    try:
        import winreg
    except Exception:
        return []

    known_uwp_names: dict[str, tuple[str, list[str]]] = {
        "5319275a.51895fa4ea97f": ("WhatsApp Beta", ["whatsapp beta", "whatsappbeta", "wa beta"]),
        "5319275a.whatsappdesktop": ("WhatsApp", ["whatsapp", "whatsapp desktop", "wa"]),
        "telegrammessengerllp.telegramdesktop": ("Telegram Desktop", ["telegram", "telegram desktop"]),
        "spotifyab.spotify": ("Spotify", ["spotify", "spotify music"]),
        "microsoft.windowscalculator": ("Calculator", ["calculator", "calc"]),
        "microsoft.windowsterminal": ("Terminal", ["terminal", "windows terminal", "wt"]),
    }
    skip_prefixes = (
        "microsoft.vclibs",
        "microsoft.ui.",
        "microsoft.net.",
        "microsoft.services.",
        "microsoft.windowsappruntime",
        "microsoft.directx",
        "microsoft.gamingservices",
        "microsoft.storepurchaseapp",
        "microsoft.desktopappinstaller",
        "microsoft.heifimageextension",
        "microsoft.vp9videoextensions",
        "microsoft.webmediaextensions",
        "microsoft.webpimageextension",
    )
    items: list[dict[str, Any]] = []
    seen_families: set[str] = set()
    reg_path = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path) as key:
            count = winreg.QueryInfoKey(key)[0]
            for idx in range(count):
                pkg_full = winreg.EnumKey(key, idx)
                parts = pkg_full.split("_")
                if len(parts) < 2:
                    continue
                pkg_id = parts[0]
                pub_id = parts[-1]
                if not pkg_id or not pub_id:
                    continue
                pkg_low = pkg_id.lower()
                if any(pkg_low.startswith(pref) for pref in skip_prefixes):
                    continue
                family = f"{pkg_id}_{pub_id}"
                fam_low = family.lower()
                if fam_low in seen_families:
                    continue
                seen_families.add(fam_low)

                if pkg_low in known_uwp_names:
                    disp_name, extra_aliases = known_uwp_names[pkg_low]
                else:
                    raw_tail = pkg_id.split(".")[-1]
                    if len(raw_tail) < 3 or raw_tail.isupper() and len(raw_tail) > 8:
                        continue
                    disp_name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", raw_tail).strip()
                    extra_aliases = [raw_tail.lower()]
                if not disp_name:
                    continue
                items.append(
                    {
                        "name": disp_name,
                        "aliases": _build_aliases(disp_name, extra_aliases),
                        "launch": f"shell:AppsFolder\\{family}!App",
                        "kind": "start_app",
                        "shortcut_path": "",
                    }
                )
    except Exception as exc:
        logger.debug("Registry UWP enumeration skipped: %s", exc)
    return items


def _assemble_catalog(
    builtins: list[dict[str, Any]],
    taskbar_pins: list[dict[str, Any]],
    desktop_items: list[dict[str, Any]],
    start_apps: list[dict[str, Any]],
) -> dict[str, Any]:
    # Priority order when unifying by normalized name:
    # taskbar > builtin > desktop > start_app (merge aliases into winning entry)
    unified: dict[str, dict[str, Any]] = {}
    ordered_sources = [*taskbar_pins, *builtins, *desktop_items, *start_apps]
    for entry in ordered_sources:
        key = " ".join(entry["name"].lower().split())
        if not key:
            continue
        existing = unified.get(key)
        if existing is None:
            unified[key] = {
                "name": entry["name"],
                "aliases": list(entry["aliases"]),
                "launch": entry["launch"],
                "kind": entry["kind"],
                "shortcut_path": entry["shortcut_path"],
            }
        else:
            seen_a = set(existing["aliases"])
            for al in entry["aliases"]:
                if al not in seen_a:
                    seen_a.add(al)
                    existing["aliases"].append(al)

    apps = sorted(
        unified.values(),
        key=lambda x: (
            {"taskbar": 0, "builtin": 1, "desktop": 2, "start_app": 3}.get(x["kind"], 9),
            x["name"].lower(),
        ),
    )
    return {
        "apps": apps,
        "taskbar_pins": taskbar_pins,
        "desktop_items": desktop_items,
        "count": len(apps),
        "cached_at": datetime.now(timezone.utc).isoformat(),
    }


def _build_quick_catalog() -> dict[str, Any]:
    global _quick_catalog_cache, _quick_catalog_cached_at_mono
    now = time.monotonic()
    with _catalog_lock:
        if _quick_catalog_cache is not None and (now - _quick_catalog_cached_at_mono) < _CATALOG_TTL_SEC:
            return _quick_catalog_cache
    builtins = _collect_builtin_entries()
    uwp_apps = _collect_registry_uwp_entries()
    taskbar_pins = _collect_taskbar_pins()
    desktop_items = _collect_desktop_items()
    snap = _assemble_catalog(builtins, taskbar_pins, desktop_items, uwp_apps)
    with _catalog_lock:
        _quick_catalog_cache = snap
        _quick_catalog_cached_at_mono = time.monotonic()
    return snap


_CATALOG_DISK_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "app_catalog_cache.json"
_DISK_CATALOG_MAX_AGE_SEC = 3600.0


def _load_catalog_from_disk() -> tuple[dict[str, Any] | None, bool]:
    """Load persisted app catalog (<5ms instead of ~7s Get-StartApps). Returns (catalog, is_fresh)."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None, False
    try:
        if not _CATALOG_DISK_FILE.exists():
            return None, False
        age = time.time() - _CATALOG_DISK_FILE.stat().st_mtime
        data = json.loads(_CATALOG_DISK_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("apps"), list) and data.get("count", 0) > 10:
            return data, age < _DISK_CATALOG_MAX_AGE_SEC
    except Exception:
        pass
    return None, False


def _save_catalog_to_disk(catalog: dict[str, Any]) -> None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        _CATALOG_DISK_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _CATALOG_DISK_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(catalog), encoding="utf-8")
        tmp.replace(_CATALOG_DISK_FILE)
    except Exception:
        pass


def get_installed_app_catalog(force_refresh: bool = False) -> dict[str, Any]:
    """Return cached Windows app catalog (instant disk cache <5ms; async refresh when stale)."""
    global _catalog_cache, _catalog_cached_at_mono, _catalog_inflight_event

    if not force_refresh:
        with _catalog_lock:
            now = time.monotonic()
            if _catalog_cache is not None and (now - _catalog_cached_at_mono) < _CATALOG_TTL_SEC:
                return _catalog_cache
        disk_cat, disk_fresh = _load_catalog_from_disk()
        if disk_cat is not None:
            with _catalog_lock:
                _catalog_cache = disk_cat
                _catalog_cached_at_mono = time.monotonic()
            if not disk_fresh:
                threading.Thread(
                    target=lambda: get_installed_app_catalog(force_refresh=True),
                    name="skydive-catalog-bg-refresh",
                    daemon=True,
                ).start()
            return disk_cat

    while True:
        inflight_to_wait: threading.Event | None = None
        is_builder = False
        with _catalog_lock:
            now = time.monotonic()
            if (
                not force_refresh
                and _catalog_cache is not None
                and (now - _catalog_cached_at_mono) < _CATALOG_TTL_SEC
            ):
                return _catalog_cache
            if _catalog_inflight_event is not None:
                inflight_to_wait = _catalog_inflight_event
            else:
                _catalog_inflight_event = threading.Event()
                is_builder = True

        if inflight_to_wait is not None and not is_builder:
            inflight_to_wait.wait(timeout=_START_APPS_TIMEOUT_SEC + 1.5)
            with _catalog_lock:
                if _catalog_cache is not None:
                    return _catalog_cache
            force_refresh = False
            continue

        try:
            builtins = _collect_builtin_entries()
            uwp_apps = _collect_registry_uwp_entries()
            taskbar_pins = _collect_taskbar_pins()
            desktop_items = _collect_desktop_items()
            start_apps = _fetch_start_apps_bounded(_START_APPS_TIMEOUT_SEC)
            if not start_apps:
                start_apps = _collect_start_menu_lnk_fallback()
            built = _assemble_catalog(builtins, taskbar_pins, desktop_items, [*uwp_apps, *start_apps])
            with _catalog_lock:
                _catalog_cache = built
                _catalog_cached_at_mono = time.monotonic()
            _save_catalog_to_disk(built)
            return built
        finally:
            with _catalog_lock:
                if _catalog_inflight_event is not None:
                    _catalog_inflight_event.set()
                    _catalog_inflight_event = None


def warm_app_catalog_async() -> None:
    """Start a single non-blocking daemon thread to warm the full app catalog if stale/missing."""
    with _catalog_lock:
        now = time.monotonic()
        if _catalog_cache is not None and (now - _catalog_cached_at_mono) < _CATALOG_TTL_SEC:
            return
        if _catalog_inflight_event is not None:
            return

    def _runner() -> None:
        try:
            get_installed_app_catalog(force_refresh=False)
        except Exception as exc:
            logger.debug("Async Skydive catalog warmup failed: %s", exc)

    threading.Thread(target=_runner, name="skydive-catalog-warmup", daemon=True).start()


def get_indexed_apps_count_fast() -> int:
    """Return cached catalog count immediately or quick-catalog count while async warmup runs."""
    with _catalog_lock:
        now = time.monotonic()
        if _catalog_cache is not None and (now - _catalog_cached_at_mono) < _CATALOG_TTL_SEC:
            return int(_catalog_cache["count"])
    warm_app_catalog_async()
    return int(_build_quick_catalog()["count"])


def _normalize_query(raw: str) -> tuple[str, str, bool]:
    cleaned = " ".join((raw or "").strip().strip("\"'.,!?;:").split()).lower()
    wants_folder = any(tok in cleaned.split() for tok in ("folder", "directory"))
    stripped = _LEADING_VERBS_RE.sub("", cleaned).strip()
    stripped = _TRAILING_NOISE_RE.sub("", stripped).strip()
    return cleaned, stripped or cleaned, wants_folder


def _score_catalog_match(entry: dict[str, Any], raw_q: str, stripped_q: str, wants_folder: bool) -> float:
    name_low = " ".join(entry["name"].lower().split())
    aliases: list[str] = entry.get("aliases") or [name_low]
    launch_val = str(entry.get("launch") or "")
    is_folder = os.path.isdir(launch_val) if launch_val else False

    best = 0.0
    compact_q = stripped_q.replace(" ", "")
    q_tokens = [t for t in re.split(r"[\s\-_]+", stripped_q) if len(t) >= 2]

    candidates = [name_low, *aliases]
    for cand in candidates:
        if cand == stripped_q or cand == raw_q:
            best = max(best, 100.0)
        elif cand.replace(" ", "") == compact_q and len(compact_q) >= 3:
            best = max(best, 96.0)
        elif cand.startswith(stripped_q + " ") or cand.endswith(" " + stripped_q):
            best = max(best, 86.0)
        elif stripped_q in cand.split():
            best = max(best, 84.0)
        elif len(q_tokens) >= 1:
            cand_words = set(re.split(r"[\s\-_]+", cand))
            if all(t in cand_words for t in q_tokens):
                coverage = len(q_tokens) / max(1, len(cand_words))
                best = max(best, 72.0 + 12.0 * coverage)
            elif len(stripped_q) >= 4 and len(cand) >= 4:
                ratio = SequenceMatcher(None, stripped_q, cand).ratio()
                if ratio >= 0.86:
                    best = max(best, 60.0 + 25.0 * ratio)

    if best <= 0.0:
        return 0.0

    # Kind priority tie-breaker
    kind_bonus = {"builtin": 2.5, "taskbar": 2.2, "desktop": 1.6, "start_app": 0.4}.get(
        str(entry.get("kind") or ""), 0.0
    )
    folder_bonus = 2.0 if (wants_folder and is_folder) else 0.0
    return best + kind_bonus + folder_bonus


def _search_catalog_entries(
    entries: list[dict[str, Any]],
    raw_q: str,
    stripped_q: str,
    wants_folder: bool,
) -> dict[str, Any] | None:
    best_entry: dict[str, Any] | None = None
    best_score = 0.0
    for entry in entries:
        sc = _score_catalog_match(entry, raw_q, stripped_q, wants_folder)
        if sc > best_score:
            best_score = sc
            best_entry = entry
    if best_entry is None or best_score < 68.0:
        return None
    launch_val = str(best_entry.get("launch") or "")
    return {
        **best_entry,
        "score": round(best_score, 2),
        "is_folder": bool(launch_val and os.path.isdir(launch_val)),
    }


def resolve_app_or_folder_target(query: str) -> dict[str, Any] | None:
    """Resolve an app or folder name cleanly against cached Windows built-ins, taskbar, desktop, and StartApps."""
    raw_q, stripped_q, wants_folder = _normalize_query(query)
    if not stripped_q or len(stripped_q) < 2:
        return None

    with _catalog_lock:
        now = time.monotonic()
        cached = _catalog_cache if (_catalog_cache is not None and (now - _catalog_cached_at_mono) < _CATALOG_TTL_SEC) else None

    if cached is not None:
        return _search_catalog_entries(cached["apps"], raw_q, stripped_q, wants_folder)

    # Fast path (<30ms): check builtins + taskbar + desktop first before hitting StartApps subprocess
    quick = _build_quick_catalog()
    quick_hit = _search_catalog_entries(quick["apps"], raw_q, stripped_q, wants_folder)
    if quick_hit is not None and quick_hit["score"] >= 84.0:
        warm_app_catalog_async()
        return quick_hit

    full = get_installed_app_catalog(force_refresh=False)
    return _search_catalog_entries(full["apps"], raw_q, stripped_q, wants_folder)


def _get_hwnd_process_name(hwnd: int) -> str:
    try:
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = ctypes.c_ulong(512)
            if ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name.lower()
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass
    return ""


def list_open_windows_sync(limit: int = 12) -> list[dict[str, Any]]:
    """Enumerate visible non-cloaked top-level Windows apps with PerMonitorV2 normalized 0-999 rects."""
    if os.name != "nt" or limit <= 0:
        return []
    _ensure_dpi_awareness()
    screen_w, screen_h = _get_screen_metrics()

    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
    fg_hwnd = int(user32.GetForegroundWindow() or 0)

    visible_rows: list[dict[str, Any]] = []
    minimized_rows: list[dict[str, Any]] = []
    wnd_enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd_ptr: int, _lparam: int) -> bool:
        hwnd = int(hwnd_ptr or 0)
        if not hwnd or not user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            return True
        cloaked = ctypes.c_int(0)
        try:
            dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if cloaked.value:
                return True
        except Exception:
            pass

        ex_style = int(user32.GetWindowLongW(ctypes.c_void_p(hwnd), -20) or 0)
        is_tool = bool(ex_style & 0x00000080)
        is_app = bool(ex_style & 0x00040000)
        if is_tool and not is_app:
            return True

        length = int(user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd)) or 0)
        if length <= 0:
            return True
        t_buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(ctypes.c_void_p(hwnd), t_buf, length + 1)
        title = " ".join(t_buf.value.split()).strip()
        if not title or title.lower() in _EXCLUDED_WINDOW_TITLES:
            return True

        is_iconic = bool(user32.IsIconic(ctypes.c_void_p(hwnd)))
        rect = _RECT()
        if not user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
            return True
        if not is_iconic and (rect.right - rect.left <= 2 or rect.bottom - rect.top <= 2):
            return True

        proc_name = _get_hwnd_process_name(hwnd)
        if proc_name in _EXCLUDED_WINDOW_PROCS:
            return True

        if is_iconic:
            norm_bounds = [0, 0, 0, 0]
        else:
            x1 = _norm_coord(rect.left, screen_w)
            y1 = _norm_coord(rect.top, screen_h)
            x2 = max(x1, _norm_coord(rect.right, screen_w))
            y2 = max(y1, _norm_coord(rect.bottom, screen_h))
            norm_bounds = [x1, y1, x2, y2]

        entry = {
            "hwnd": hwnd,
            "title": title[:120],
            "process": proc_name,
            "norm_bounds": norm_bounds,
            "foreground": hwnd == fg_hwnd,
            "minimized": is_iconic,
        }
        if hwnd == fg_hwnd:
            visible_rows.insert(0, entry)
        elif is_iconic:
            minimized_rows.append(entry)
        else:
            visible_rows.append(entry)
        return True

    try:
        user32.EnumWindows(wnd_enum_proc(_cb), 0)
    except Exception as exc:
        logger.debug("EnumWindows failed: %s", exc)
        return []

    combined = visible_rows + minimized_rows
    return combined[:limit]


def _build_uia_condition_and_cache(uia: ctypes.c_void_p, browser_links: bool = False) -> tuple[ctypes.c_void_p | None, ctypes.c_void_p | None]:
    uv = _vtbl(uia.value)
    create_prop = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.c_int, _VARIANT, ctypes.POINTER(ctypes.c_void_p)
    )(uv[23])
    create_and = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
    )(uv[25])
    create_or = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
    )(uv[28])

    type_conds: list[int] = []
    # Limit ValueProperty collection to link scans. Never cache text input values.
    for ct_id in ((50005, 50030) if browser_links else _UIA_CONTROL_TYPES):
        v = _VARIANT()
        v.vt = 3  # VT_I4
        v.val = ct_id
        c = ctypes.c_void_p()
        if create_prop(uia, _UIA_PROP_CONTROL_TYPE, v, ctypes.byref(c)) == 0 and c.value:
            type_conds.append(c.value)

    if not type_conds:
        return None, None

    merged_type = type_conds[0]
    for nxt in type_conds[1:]:
        m = ctypes.c_void_p()
        if create_or(uia, ctypes.c_void_p(merged_type), ctypes.c_void_p(nxt), ctypes.byref(m)) == 0 and m.value:
            _com_release(merged_type)
            _com_release(nxt)
            merged_type = m.value
        else:
            _com_release(nxt)

    # Filter out offscreen controls cleanly at the COM provider boundary
    v_off = _VARIANT()
    v_off.vt = 11  # VT_BOOL
    v_off.val = 0
    c_off = ctypes.c_void_p()
    final_cond = merged_type
    if create_prop(uia, _UIA_PROP_IS_OFFSCREEN, v_off, ctypes.byref(c_off)) == 0 and c_off.value:
        both = ctypes.c_void_p()
        if create_and(uia, ctypes.c_void_p(merged_type), c_off, ctypes.byref(both)) == 0 and both.value:
            _com_release(merged_type)
            final_cond = both.value
        _com_release(c_off.value)

    cr = ctypes.c_void_p()
    if ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(uv[20])(
        uia, ctypes.byref(cr)
    ) != 0 or not cr.value:
        _com_release(final_cond)
        return None, None

    crv = _vtbl(cr.value)
    add_prop = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int)(crv[3])
    for pid in (
        _UIA_PROP_BOUNDING_RECT,
        _UIA_PROP_CONTROL_TYPE,
        _UIA_PROP_NAME,
        _UIA_PROP_HAS_FOCUS,
        _UIA_PROP_IS_ENABLED,
        _UIA_PROP_AUTOMATION_ID,
        _UIA_PROP_IS_PASSWORD,
        _UIA_PROP_IS_OFFSCREEN,
    ):
        add_prop(cr, pid)

    if browser_links:
        add_prop(cr, 30045)  # UIA_ValueValuePropertyId
    return ctypes.c_void_p(final_cond), cr


def _cached_link_destination(el_ptr: int) -> str:
    value = _VARIANT()
    get_cached = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(_VARIANT)
    )(_vtbl(el_ptr)[12])
    try:
        if get_cached(ctypes.c_void_p(el_ptr), 30045, ctypes.byref(value)) == 0 and value.vt == 8 and value.val:
            return ctypes.wstring_at(value.val)
        return ""
    finally:
        ctypes.windll.oleaut32.VariantClear(ctypes.byref(value))


def _editor_text(el_ptr: int) -> str | None:
    """Read a specific compose field using ValuePattern or TextPattern, never the clipboard."""
    el = ctypes.c_void_p(el_ptr)
    value = _VARIANT()
    current = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int,
                                 ctypes.POINTER(_VARIANT))(_vtbl(el)[10])
    try:
        if current(el, 30045, ctypes.byref(value)) == 0 and value.vt == 8:
            content = ctypes.wstring_at(value.val) if value.val else ""
            return content if content.strip() else ""
    finally:
        ctypes.windll.oleaut32.VariantClear(ctypes.byref(value))
    pattern, document, text = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    get_ptr = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
    get_arg = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
    try:
        if get_arg(_vtbl(el)[16])(el, 10014, ctypes.byref(pattern)) or not pattern.value:
            return None
        if get_ptr(_vtbl(pattern)[7])(pattern, ctypes.byref(document)) or not document.value:
            return None
        if not get_arg(_vtbl(document)[12])(document, 2048, ctypes.byref(text)):
            content = _read_and_free_bstr(text.value).rstrip("\r\n")
            return content if content.strip() else ""
        return None
    finally:
        _com_release(document.value)
        _com_release(pattern.value)


def _extract_cached_element(
    el_ptr: int,
    source: str,
    screen_w: int,
    screen_h: int,
    force_focused: bool = False,
    action_fields: bool = False,
    allow_text: bool = False,
) -> dict[str, Any] | None:
    ev = _vtbl(el_ptr)
    ct = ctypes.c_int(0)
    nm = ctypes.c_void_p()
    kf = ctypes.c_int(0)
    en = ctypes.c_int(1)
    aid = ctypes.c_void_p()
    rc = _RECT()

    el = ctypes.c_void_p(el_ptr)
    if ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int))(ev[53])(el, ctypes.byref(ct)) != 0:
        return None
    type_info = _UIA_CONTROL_TYPES.get(ct.value)
    if type_info is None and allow_text:
        type_info = {50020: ("text", False), 50026: ("group", False)}.get(ct.value)
    if type_info is None:
        return None
    ctrl_label, is_editable = type_info

    ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int))(ev[60])(el, ctypes.byref(en))
    if not en.value:
        return None

    if ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_RECT))(ev[75])(el, ctypes.byref(rc)) != 0:
        return None
    width = rc.right - rc.left
    height = rc.bottom - rc.top
    if width <= 2 or height <= 2:
        return None
    if rc.right <= 0 or rc.bottom <= 0 or rc.left >= screen_w or rc.top >= screen_h:
        return None

    ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(ev[55])(el, ctypes.byref(nm))
    ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int))(ev[58])(el, ctypes.byref(kf))
    ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(ev[61])(el, ctypes.byref(aid))

    name = " ".join(_read_and_free_bstr(nm.value).split()).strip()
    if not allow_text:
        name = name[:80]
    auto_id = " ".join(_read_and_free_bstr(aid.value).split()).strip()[:48]
    if ctrl_label == "document" and (auto_id.lower() == "rootwebarea" or name.lower() == "rootwebarea"):
        return None
    if not name and not is_editable:
        return None
    if _is_power_shortcut(name.replace(" pinned", "").strip()):
        return None

    cx = (rc.left + rc.right) / 2.0
    cy = (rc.top + rc.bottom) / 2.0
    x1 = _norm_coord(rc.left, screen_w)
    y1 = _norm_coord(rc.top, screen_h)
    x2 = max(x1, _norm_coord(rc.right, screen_w))
    y2 = max(y1, _norm_coord(rc.bottom, screen_h))

    is_password = False
    password = _VARIANT()
    get_cached = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(_VARIANT))(ev[12])
    try:
        if get_cached(el, _UIA_PROP_IS_PASSWORD, ctypes.byref(password)) == 0 and password.vt == 11:
            is_password = bool(password.val)
        else:
            ctypes.windll.oleaut32.VariantClear(ctypes.byref(password))
            get_current = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(_VARIANT))(ev[10])
            if get_current(el, _UIA_PROP_IS_PASSWORD, ctypes.byref(password)) == 0 and password.vt == 11:
                is_password = bool(password.val)
    except Exception:
        is_password = False
    finally:
        ctypes.windll.oleaut32.VariantClear(ctypes.byref(password))

    extra = {}
    if not is_password and action_fields and ctrl_label in ("edit", "combobox") and re.match(
        r"^(?:type a message\b|message$|add a (?:public )?comment|comment$|contenteditable-root$|address (?:bar|and search bar))",
        name or auto_id, re.I
    ):
        # UIA_CurrentIsPassword must explicitly be false before reading a field.
        password_chk = _VARIANT()
        current = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int,
                                     ctypes.POINTER(_VARIANT))(ev[10])
        try:
            if current(el, _UIA_PROP_IS_PASSWORD, ctypes.byref(password_chk)) == 0 and password_chk.vt == 11 and not password_chk.val:
                extra["value"] = _editor_text(el_ptr)
        finally:
            ctypes.windll.oleaut32.VariantClear(ctypes.byref(password_chk))
    return {
        **extra,
        "name": name or (auto_id or "Text input"),
        "control_type": ctrl_label,
        "source": source,
        "norm_x": _norm_coord(cx, screen_w),
        "norm_y": _norm_coord(cy, screen_h),
        "norm_bounds": [x1, y1, x2, y2],
        "focused": bool(force_focused or kf.value),
        "enabled": True,
        "editable": is_editable,
        "is_password": is_password,
        "automation_id": auto_id,
    }


def _document_matches(scope, condition, cache, screen_w: int, screen_h: int, *,
                      read_fields: bool = False) -> list[dict] | None:
    """Read all matching buttons and editors from a single WebView snapshot."""
    matches = ctypes.c_void_p()
    try:
        find_all = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        )(_vtbl(scope.value)[8])
        if find_all(scope, 4, condition, cache, ctypes.byref(matches)) or not matches.value:
            return None
        count = ctypes.c_int()
        methods = _vtbl(matches.value)
        if ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int))(
                methods[3])(matches, ctypes.byref(count)) or count.value > 64:
            return None
        get_element = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
        )(methods[4])
        rows = []
        for i in range(count.value):
            element = ctypes.c_void_p()
            if get_element(matches, i, ctypes.byref(element)) or not element.value:
                return None
            try:
                item = _extract_cached_element(element.value, "foreground", screen_w, screen_h,
                                               action_fields=read_fields, allow_text=True)
                if item:
                    rows.append(dict(item, in_document=True))
            finally:
                _com_release(element.value)
        return rows
    finally:
        _com_release(matches.value)


def find_uia_control_fast_sync(
    hwnd: int,
    *,
    name: str | tuple[str, ...] = "",
    contains: bool = False,
    in_document: bool = False,
    control_type_id: int | tuple[int, ...] | None = None,
    focused: bool | None = None,
    read_value: bool = False,
    within_panel: bool = False,
    include_editors: bool = False,
    all_matches: bool = False,
    partial_labels: tuple[str, ...] = (),
) -> dict[str, Any] | list[dict] | None:
    """Find a control or the named buttons and editors of a single document."""
    if os.name != "nt" or not hwnd or (not name and control_type_id is None):
        return None
    _ensure_dpi_awareness()
    screen_w, screen_h = _get_screen_metrics()
    with _com_context():
        ole32 = ctypes.windll.ole32
        oleaut32 = ctypes.windll.oleaut32
        oleaut32.SysAllocString.argtypes = [ctypes.c_wchar_p]
        oleaut32.SysAllocString.restype = ctypes.c_void_p
        uia, root, hit = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        document, doc_cond = ctypes.c_void_p(), ctypes.c_void_p()
        conds: list[ctypes.c_void_p] = []
        cache = None
        cache_cond = None
        try:
            if ole32.CoCreateInstance(
                ctypes.byref(_CLSID_CUI_AUTOMATION), None, 1,
                ctypes.byref(_IID_IUI_AUTOMATION), ctypes.byref(uia),
            ) != 0 or not uia.value:
                return None
            cache_cond, cache = _build_uia_condition_and_cache(uia)
            if not cache:
                return None
            uv = _vtbl(uia.value)
            create_prop = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_int, _VARIANT,
                ctypes.POINTER(ctypes.c_void_p),
            )(uv[23])
            create_prop_ex = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_int, _VARIANT, ctypes.c_int,
                ctypes.POINTER(ctypes.c_void_p),
            )(uv[24])
            create_and = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )(uv[25])
            create_or = type(create_and)(uv[28])

            def combine_last(operation):
                combined = ctypes.c_void_p()
                if operation(uia, *conds[-2:], ctypes.byref(combined)) or not combined.value:
                    return False
                for part in conds[-2:]:
                    _com_release(part.value)
                conds[-2:] = [combined]
                return True

            names = (name,) if isinstance(name, str) else name
            for label in (*names, *partial_labels):
                if not label:
                    continue
                value = _VARIANT()
                value.vt = 8
                value.val = oleaut32.SysAllocString(label)
                c = ctypes.c_void_p()
                try:
                    hr = create_prop_ex(
                        uia, _UIA_PROP_NAME, value, 3 if contains or label in partial_labels else 1, ctypes.byref(c)
                    )
                finally:
                    oleaut32.VariantClear(ctypes.byref(value))
                if hr != 0 or not c.value:
                    return None
                conds.append(c)
                if len(conds) == 2 and not combine_last(create_or):
                    return None
            if control_type_id is not None:
                roles = control_type_id if isinstance(control_type_id, tuple) else (control_type_id,)
                for index, role in enumerate(roles):
                    value = _VARIANT()
                    value.vt, value.val = 3, role
                    c = ctypes.c_void_p()
                    if create_prop(uia, _UIA_PROP_CONTROL_TYPE, value, ctypes.byref(c)) != 0 or not c.value:
                        return None
                    conds.append(c)
                    if index and not combine_last(create_or):
                        return None
            if include_editors:
                if not in_document or len(conds) != 2 or not combine_last(create_and):
                    return None
                edit = ctypes.c_void_p()
                value = _VARIANT()
                value.vt, value.val = 3, 50004
                if create_prop(uia, _UIA_PROP_CONTROL_TYPE, value, ctypes.byref(edit)) or not edit.value:
                    return None
                conds.append(edit)
                if not combine_last(create_or):
                    return None
            if focused is not None:
                value = _VARIANT()
                value.vt, value.val = 11, int(focused)
                c = ctypes.c_void_p()
                if create_prop(uia, _UIA_PROP_HAS_FOCUS, value, ctypes.byref(c)) != 0 or not c.value:
                    return None
                conds.append(c)
            value = _VARIANT()
            value.vt, value.val = 11, 0
            c = ctypes.c_void_p()
            if create_prop(uia, _UIA_PROP_IS_OFFSCREEN, value, ctypes.byref(c)) == 0 and c.value:
                conds.append(c)
            while len(conds) > 1:
                if not combine_last(create_and):
                    return None
            element_from_hwnd = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )(uv[6])
            # A Chromium renderer can itself be the document. A browser window
            # can also contain hidden documents ahead of the active WebView.
            surface = (_visible_renderer(hwnd) or hwnd) if in_document else hwnd
            if element_from_hwnd(uia, ctypes.c_void_p(surface), ctypes.byref(root)) != 0 or not root.value:
                return None
            find_first = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
            )(_vtbl(root.value)[7])
            scope = root
            if in_document:
                # Restrict generic Close/X buttons to the WebView, excluding the window caption.
                value = _VARIANT()
                value.vt, value.val = 3, 50030
                if create_prop(uia, _UIA_PROP_CONTROL_TYPE, value, ctypes.byref(doc_cond)) != 0 or not doc_cond.value:
                    return None
                visible = ctypes.c_void_p()
                visible_doc = ctypes.c_void_p()
                try:
                    value.vt, value.val = 11, 0
                    if (create_prop(uia, _UIA_PROP_IS_OFFSCREEN, value, ctypes.byref(visible)) or not visible.value
                            or create_and(uia, doc_cond, visible, ctypes.byref(visible_doc)) or not visible_doc.value
                            or find_first(root, 5, visible_doc, cache, ctypes.byref(document)) or not document.value):
                        return None
                finally:
                    _com_release(visible_doc.value)
                    _com_release(visible.value)
                scope = document
                find_first = type(find_first)(_vtbl(scope.value)[7])
            if include_editors or all_matches:
                return _document_matches(scope, conds[0], cache, screen_w, screen_h, read_fields=include_editors)
            if find_first(scope, 4, conds[0], cache, ctypes.byref(hit)) != 0 or not hit.value:
                return None
            item = _extract_cached_element(
                hit.value, "foreground", screen_w, screen_h, allow_text=True
            )
            if item and in_document:
                item["in_document"] = True
            if item and within_panel:
                window = _RECT()
                if not ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(window)):
                    return None
                window_width = window.right - window.left
                window_height = window.bottom - window.top
                walker = ctypes.c_void_p()
                ancestors: list[int] = []
                try:
                    get_walker = ctypes.WINFUNCTYPE(
                        ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                    )(uv[14])
                    if get_walker(uia, ctypes.byref(walker)) != 0 or not walker.value:
                        return None
                    get_parent = ctypes.WINFUNCTYPE(
                        ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.POINTER(ctypes.c_void_p),
                    )(_vtbl(walker.value)[9])
                    current, panel = hit, None
                    for _ in range(7):
                        parent = ctypes.c_void_p()
                        if get_parent(walker, current, cache, ctypes.byref(parent)) != 0 or not parent.value:
                            break
                        ancestors.append(parent.value)
                        rect = _RECT()
                        ctypes.WINFUNCTYPE(
                            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_RECT),
                        )(_vtbl(parent.value)[75])(parent, ctypes.byref(rect))
                        if (window.left - 8 <= rect.left < window.left + window_width * .5
                                and rect.right <= window.right + 8 and rect.bottom - rect.top > window_height * .5):
                            panel = parent
                            break
                        current = parent
                    if not panel:
                        return None
                    return _document_matches(panel, conds[0], cache, screen_w, screen_h)
                finally:
                    for ptr in reversed(ancestors):
                        _com_release(ptr)
                    if walker.value:
                        _com_release(walker.value)
            if item and read_value and item["editable"]:
                password = _VARIANT()
                get_current = ctypes.WINFUNCTYPE(
                    ctypes.c_long, ctypes.c_void_p, ctypes.c_int,
                    ctypes.POINTER(_VARIANT),
                )(_vtbl(hit.value)[10])
                try:
                    if get_current(hit, 30019, ctypes.byref(password)) == 0 and password.vt == 11 and not password.val:
                        item["value"] = _editor_text(hit.value)
                finally:
                    oleaut32.VariantClear(ctypes.byref(password))
            return item
        finally:
            for ptr in (hit, document, doc_cond, root, *conds, cache, cache_cond, uia):
                if ptr and ptr.value:
                    _com_release(ptr.value)


_whatsapp_lookup_slots = threading.BoundedSemaphore(8)


def capture_whatsapp_controls_fast_sync(
    hwnd: int, stage: str, contact: str = "", call_kind: str = "", *, timeout_sec: float = 1.35
) -> list[dict[str, Any]]:
    """Query the small set of stage controls concurrently under one deadline."""
    queries: list[dict[str, Any]] = []
    def add(**lookup: Any) -> None:
        # WhatsApp Beta exposes its app controls inside a WebView document.
        # Starting there also avoids scanning unrelated window descendants on a miss.
        queries.append(dict(in_document=True, **lookup))
    if stage == "named" and contact:
        add(name=contact, contains=True, all_matches=True)
    if stage == "mic":
        add(name=("Voice message", "Voice note", "Microphone", "Mic", "Send", "Send message"),
            contains=True, control_type_id=(50000, 50023, 50011), all_matches=True)
    if stage in ("search", "new_chat", "new_row"):
        add(control_type_id=50004, read_value=True)
    if stage == "new_chat":
        add(name="Back", control_type_id=50000)
    if stage in ("viewer", "basic", "submit", "call", "editor", "recipient"):
        # One provider traversal also prevents mixing an old recipient and a new
        # Send button across separate snapshots when changing chats.
        labels = ("Close", "X", "×", "✕", "Close media", "Close media viewer",
                  "Close media preview", "Close photo", "Close image", "Close PDF",
                  "Close document", "Close attachment", "Close PDF viewer", "Close photo viewer")
        if stage == "basic":
            labels += ("New chat", "Back")
        elif stage == "viewer":
            labels += ("Zoom in", "Zoom out", "Rotate", "Download", "Next page", "Previous page")
        elif stage == "submit":
            labels += ("Send", "Send message")
        elif stage == "call":
            labels += ("Video call",) if call_kind == "video" else ("Voice call", "Audio call")
        add(name=labels, control_type_id=50000, include_editors=True,
            partial_labels=("contact info", "group info", "profile details", "view profile"))
    if stage == "new_row" and contact:
        # Keep all matching roles together so a duplicate in a slower role can't
        # be missed. contact_row checks the full name and rejects ambiguity.
        add(name=contact, contains=True, control_type_id=(50029, 50007, 50000), within_panel=True)
    results: list[dict[str, Any] | list[dict] | None] = [None] * len(queries)
    finished = [threading.Event() for _ in queries]
    deadline = time.monotonic() + max(0, timeout_sec)
    for index, lookup in enumerate(queries):
        if not _whatsapp_lookup_slots.acquire(blocking=False):
            finished[index].set()
            continue
        def run_query(i: int = index, args: dict[str, Any] = lookup) -> None:
            try:
                results[i] = find_uia_control_fast_sync(hwnd, **args)
            except Exception as exc:
                logger.debug("WhatsApp UIA lookup failed (%s)", type(exc).__name__)
            finally:
                _whatsapp_lookup_slots.release()
                finished[i].set()
        threading.Thread(target=run_query, name="skydive-wa-target", daemon=True).start()
    for event in finished:
        event.wait(max(0.0, deadline - time.monotonic()))

    out: list[dict[str, Any]] = []
    for item, event in zip(results, finished):
        if not event.is_set() or not item:
            continue
        out.extend(item if isinstance(item, list) else [item])
    return out


def _scan_hwnd_uia(
    hwnd: int,
    source: str,
    screen_w: int,
    screen_h: int,
    max_scan: int = 80,
    browser_links: bool = False,
    action_fields: bool = False,
    include_focused: bool = True,
) -> list[dict[str, Any]]:
    if not hwnd:
        return []
    out: list[dict[str, Any]] = []
    with _com_context():
        ole32 = ctypes.windll.ole32
        uia = ctypes.c_void_p()
        if ole32.CoCreateInstance(
            ctypes.byref(_CLSID_CUI_AUTOMATION),
            None,
            1,
            ctypes.byref(_IID_IUI_AUTOMATION),
            ctypes.byref(uia),
        ) != 0 or not uia.value:
            return []

        cond: ctypes.c_void_p | None = None
        cr: ctypes.c_void_p | None = None
        root_el = ctypes.c_void_p()
        arr = ctypes.c_void_p()
        try:
            cond, cr = _build_uia_condition_and_cache(uia, browser_links)
            if not cond or not cr:
                return []
            uv = _vtbl(uia.value)

            # Capture current focused element first if scanning foreground
            if source == "foreground" and not browser_links and include_focused:
                focused_el = ctypes.c_void_p()
                get_focused_bc = ctypes.WINFUNCTYPE(
                    ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
                )(uv[12])
                if get_focused_bc(uia, cr, ctypes.byref(focused_el)) == 0 and focused_el.value:
                    try:
                        item = _extract_cached_element(focused_el.value, "foreground", screen_w, screen_h, force_focused=True, action_fields=action_fields)
                        if item:
                            out.append(item)
                    finally:
                        _com_release(focused_el.value)

            el_from_hwnd = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
            )(uv[6])
            if el_from_hwnd(uia, ctypes.c_void_p(hwnd), ctypes.byref(root_el)) != 0 or not root_el.value:
                return out

            ev = _vtbl(root_el.value)
            find_all_bc = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )(ev[8])
            if find_all_bc(root_el, 4, cond, cr, ctypes.byref(arr)) != 0 or not arr.value:
                return out

            av = _vtbl(arr.value)
            n = ctypes.c_int(0)
            ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int))(av[3])(arr, ctypes.byref(n))
            get_el = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
            )(av[4])
            seen_keys: set[tuple[int, int, str, str]] = {
                (
                    item["norm_x"] // 4,
                    item["norm_y"] // 4,
                    item["control_type"],
                    item["name"][:24].lower(),
                )
                for item in out
            }
            unique_limit = 160 if source == "foreground" else 48
            for idx in range(min(n.value, max_scan)):
                ch = ctypes.c_void_p()
                if get_el(arr, idx, ctypes.byref(ch)) == 0 and ch.value:
                    try:
                        item = _extract_cached_element(ch.value, source, screen_w, screen_h, action_fields=action_fields)
                        if item:
                            key = (
                                item["norm_x"] // 4,
                                item["norm_y"] // 4,
                                item["control_type"],
                                item["name"][:24].lower(),
                            )
                            if key not in seen_keys:
                                seen_keys.add(key)
                                if browser_links and item["control_type"] == "hyperlink":
                                    item["href"] = _cached_link_destination(ch.value)
                                out.append(item)
                                if len(out) >= unique_limit:
                                    break
                    finally:
                        _com_release(ch.value)
        finally:
            _com_release(arr.value)
            _com_release(root_el.value)
            if cr:
                _com_release(cr.value)
            if cond:
                _com_release(cond.value)
            _com_release(uia.value)
    return out


def _visible_renderer(hwnd: int) -> int:
    """Resolve one visible Chromium content surface, excluding toolbar and hidden tabs."""
    if not hwnd:
        return 0
    user32 = ctypes.windll.user32
    matches = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(child, _):
        name = ctypes.create_unicode_buffer(100)
        user32.GetClassNameW(wintypes.HWND(child), name, len(name))
        if name.value == "Chrome_RenderWidgetHostHWND" and user32.IsWindowVisible(wintypes.HWND(child)):
            matches.append(child)
        return len(matches) < 2

    user32.EnumChildWindows(wintypes.HWND(hwnd), visit, 0)
    return matches[0] if len(matches) == 1 else 0


def _collect_uia_controls_worker(max_items: int, outer_deadline: float, browser_links: bool = False,
                                 action_fields: bool = False, foreground_only: bool = False,
                                 target_hwnd: int = 0) -> list[dict[str, Any]]:
    _ensure_dpi_awareness()
    screen_w, screen_h = _get_screen_metrics()
    user32 = ctypes.windll.user32
    real_fg_hwnd = int(user32.GetForegroundWindow() or 0)
    fg_hwnd = int(target_hwnd or 0) or real_fg_hwnd
    include_focused = not target_hwnd or (fg_hwnd == real_fg_hwnd)
    if action_fields:
        return _scan_hwnd_uia(fg_hwnd, "foreground", screen_w, screen_h, max_scan=2400, action_fields=True, include_focused=include_focused)[:max_items]
    if browser_links or foreground_only:
        renderer = _visible_renderer(fg_hwnd)
        items = _scan_hwnd_uia(renderer or fg_hwnd, "foreground", screen_w, screen_h,
                               max_scan=2400, browser_links=browser_links, include_focused=include_focused)
        if renderer and not items and time.monotonic() < outer_deadline:
            items = _scan_hwnd_uia(fg_hwnd, "foreground", screen_w, screen_h,
                                   max_scan=2400, browser_links=browser_links, include_focused=include_focused)
        return items[:max_items]
    tray_hwnd = int(user32.FindWindowW("Shell_TrayWnd", None) or 0)

    fg_items: list[dict[str, Any]] = []
    tray_items: list[dict[str, Any]] = []
    fg_done = threading.Event()
    tray_done = threading.Event()

    def _run_fg() -> None:
        nonlocal fg_items
        try:
            fg_items = _scan_hwnd_uia(fg_hwnd, "foreground", screen_w, screen_h, max_scan=2400, include_focused=include_focused)
        except Exception:
            fg_items = []
        finally:
            fg_done.set()

    def _run_tray() -> None:
        nonlocal tray_items
        try:
            tray_items = _scan_hwnd_uia(tray_hwnd, "taskbar", screen_w, screen_h, max_scan=48)
        except Exception:
            tray_items = []
        finally:
            tray_done.set()

    if fg_hwnd:
        threading.Thread(target=_run_fg, name="skydive-uia-fg", daemon=True).start()
    else:
        fg_done.set()

    if tray_hwnd and tray_hwnd != fg_hwnd:
        threading.Thread(target=_run_tray, name="skydive-uia-tray", daemon=True).start()
    else:
        tray_done.set()

    inner_deadline = outer_deadline - 0.16
    rem_tray = inner_deadline - time.monotonic()
    if rem_tray > 0:
        tray_done.wait(timeout=rem_tray)
    rem_fg = inner_deadline - time.monotonic()
    if rem_fg > 0:
        fg_done.wait(timeout=rem_fg)

    # Prioritize focused & editable foreground controls, then other foreground controls, then app taskbar buttons
    tray_noise = ("widgets", "show hidden icons", "clock", "network", "volume", "power", "tray input", "show desktop", "restart to install")
    app_tray: list[dict[str, Any]] = []
    sys_tray: list[dict[str, Any]] = []
    for item in tray_items:
        low = item["name"].lower()
        if any(tok in low for tok in tray_noise):
            sys_tray.append(item)
        else:
            app_tray.append(item)

    prioritized = (
        [x for x in fg_items if x["focused"] and x["editable"]]
        + [x for x in fg_items if not x["focused"] and x["editable"]]
        + [x for x in fg_items if x["focused"] and not x["editable"]]
        + [x for x in fg_items if not x["focused"] and not x["editable"]]
        + app_tray
        + sys_tray
    )

    # Guarantee taskbar buttons get representation even when foreground app has many controls
    fg_cap = max(8, max_items - min(8, len(app_tray)))
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[int, int, str, str]] = set()
    fg_added = 0
    for item in prioritized:
        if item["source"] == "foreground" and fg_added >= fg_cap and app_tray:
            continue
        key = (
            item["norm_x"] // 4,
            item["norm_y"] // 4,
            item["control_type"],
            item["name"][:24].lower(),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
        if item["source"] == "foreground":
            fg_added += 1
        if len(deduped) >= max_items:
            break
    return deduped


def capture_uia_controls_sync(max_items: int = 24, timeout_sec: float = 1.3, *, browser_links: bool = False,
                              action_fields: bool = False, foreground_only: bool = False,
                              target_hwnd: int = 0) -> list[dict[str, Any]]:
    """Bounded UIA snapshot of foreground editable/clickable controls and Shell_TrayWnd taskbar buttons."""
    if os.name != "nt" or max_items <= 0 or timeout_sec <= 0:
        return []

    outer_deadline = time.monotonic() + float(timeout_sec)
    result_box: list[list[dict[str, Any]]] = []
    done = threading.Event()

    def _outer() -> None:
        try:
            res = _collect_uia_controls_worker(max_items=max_items, outer_deadline=outer_deadline,
                                               browser_links=browser_links, action_fields=action_fields,
                                               foreground_only=foreground_only, target_hwnd=target_hwnd)
            result_box.append(res)
        except Exception as exc:
            logger.debug("UIA snapshot worker failed: %s", exc)
            result_box.append([])
        finally:
            done.set()

    threading.Thread(target=_outer, name="skydive-uia-root", daemon=True).start()
    remaining = max(0.001, outer_deadline - time.monotonic())
    if not done.wait(timeout=remaining):
        logger.debug("UIA snapshot timed out after %.2fs; returning graceful [] fallback.", timeout_sec)
        return []
    return result_box[0] if result_box else []


def build_desktop_context_prompt(
    screen_w: int,
    screen_h: int,
    include_uia: bool = True,
) -> dict[str, Any]:
    """Build concise <=1400 char [WINDOWS OS KNOWLEDGE] prompt block + live OS metadata."""
    open_windows = list_open_windows_sync(limit=10)

    with _catalog_lock:
        now = time.monotonic()
        cached = _catalog_cache if (_catalog_cache is not None and (now - _catalog_cached_at_mono) < _CATALOG_TTL_SEC) else None

    if cached is not None:
        catalog = cached
    else:
        warm_app_catalog_async()
        catalog = _build_quick_catalog()

    uia_controls = capture_uia_controls_sync(max_items=20, timeout_sec=1.15) if include_uia else []

    taskbar_names: list[str] = []
    seen_tb: set[str] = set()
    for pin in catalog.get("taskbar_pins", []):
        nm = str(pin.get("name") or "").strip()
        if nm and nm.lower() not in seen_tb:
            seen_tb.add(nm.lower())
            taskbar_names.append(nm)
    for ctrl in uia_controls:
        if ctrl.get("source") == "taskbar":
            raw_nm = str(ctrl.get("name") or "").strip()
            clean_nm = re.sub(r"\s*-\s*\d+\s+running\s+windows?\s*(pinned)?$", "", raw_nm, flags=re.IGNORECASE)
            clean_nm = re.sub(r"\s+pinned$", "", clean_nm, flags=re.IGNORECASE).strip()
            if clean_nm and clean_nm.lower() not in seen_tb and len(taskbar_names) < 12:
                if not any(tok in clean_nm.lower() for tok in ("widgets", "clock", "network", "volume", "power", "hidden icons", "tray input", "show desktop", "restart to install")):
                    seen_tb.add(clean_nm.lower())
                    taskbar_names.append(clean_nm)

    lines: list[str] = [
        "[WINDOWS OS KNOWLEDGE]",
        f"Screen: {screen_w}x{screen_h} | Indexed Apps: {catalog['count']}",
    ]

    fg_win = next((w for w in open_windows if w.get("foreground")), None)
    if fg_win:
        lines.append(f"Foreground: {fg_win['title'][:58]} ({fg_win['process']}) {fg_win['norm_bounds']}")

    if open_windows:
        win_bits = []
        for w in open_windows[:6]:
            tag = "[FG] " if w.get("foreground") else ("[MIN] " if w.get("minimized") else "")
            win_bits.append(f"{tag}{w['title'][:34]} ({w['process']})")
        lines.append("Windows: " + "; ".join(win_bits))

    if taskbar_names:
        lines.append("Taskbar: " + ", ".join(taskbar_names[:10]))

    desktop_names = [d["name"] for d in catalog.get("desktop_items", [])[:8]]
    if desktop_names:
        lines.append("Desktop: " + ", ".join(desktop_names))

    downloads_path = _get_known_folder_path("Downloads")
    docs_path = _get_known_folder_path("Documents")
    lines.append(
        f"Quick Launch: Calculator=calc.exe, Notepad=notepad.exe, Settings=ms-settings:, Display=ms-settings:display, Downloads={downloads_path}, Documents={docs_path}"
    )

    if uia_controls:
        fg_ctrls = [c for c in uia_controls if c.get("source") != "taskbar"][:8]
        tb_ctrls = [c for c in uia_controls if c.get("source") == "taskbar"][:6]
        lines.append("UIA Controls (norm 0-999 centers):")
        for c in [*fg_ctrls, *tb_ctrls]:
            flags = []
            if c.get("focused"):
                flags.append("focused")
            if c.get("editable"):
                flags.append("editable")
            flag_str = (" " + ",".join(flags)) if flags else ""
            src_tag = "TB" if c["source"] == "taskbar" else c["control_type"].upper()[:4]
            lines.append(f"- [{src_tag}{flag_str}] {c['name'][:36]} @({c['norm_x']},{c['norm_y']})")

    # Assemble strictly <= 1400 chars on line boundaries
    assembled: list[str] = []
    cur_len = 0
    for ln in lines:
        add_len = len(ln) + (1 if assembled else 0)
        if cur_len + add_len > 1396:
            break
        assembled.append(ln)
        cur_len += add_len

    prompt_block = "\n".join(assembled)
    if len(prompt_block) > 1400:
        prompt_block = prompt_block[:1397] + "..."

    return {
        "prompt_block": prompt_block,
        "open_windows": open_windows,
        "uia_controls": uia_controls,
        "app_count": int(catalog["count"]),
        "taskbar_names": taskbar_names,
    }
