"""Install only the approved Mark-LVIII modules in this Windows user profile."""
import os
from pathlib import Path
import subprocess
import sys
from urllib.request import urlopen
import venv

from app.services.mark_lviii_worker import FILES, HOME, PYTHON, REVISION, SOURCE, verify


def install():
    if os.name != "nt" or not HOME.is_absolute():
        raise SystemExit("Run setup on Windows with LOCALAPPDATA available.")
    print(f"Installing FatihMakes/Mark-LVIII {REVISION[:8]} (CC BY-NC 4.0) in {HOME}")
    files = {}
    for name in FILES:
        url = f"https://raw.githubusercontent.com/FatihMakes/Mark-LVIII/{REVISION}/{name}"
        with urlopen(url, timeout=30) as response:
            data = response.read(1_000_000)
        verify(name, data)
        files[name] = data
    if not PYTHON.exists():
        venv.create(HOME / "venv", with_pip=True)
    subprocess.run([
        str(PYTHON), "-I", "-m", "pip", "install", "--only-binary=:all:",
        "psutil==7.2.2", "pycaw==20260927", "comtypes==1.5.1",
    ], check=True)
    for name, data in files.items():
        path = SOURCE / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    worker = Path(__file__).parent / "app" / "services" / "mark_lviii_worker.py"
    subprocess.run([str(PYTHON), "-I", "-B", str(worker)], input=b'{"action":"status"}', check=True)
    print("Open Mark LVIII in Windows Skydive to view this PC.")


if __name__ == "__main__":
    install()
