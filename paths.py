"""Where things live, both from source and as a packaged exe (PyInstaller).

- RES_DIR:  read-only resources (the web UI) — the source folder, or the exe's unpack dir
- DATA_DIR: settings, presets, log, generated icon — the source folder, or %APPDATA%\\ScarlettReMix for the exe
  (a portable exe: put an empty file "portable" next to it and data stays beside the exe)
"""
import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
RES_DIR = getattr(sys, "_MEIPASS", APP_DIR)
if FROZEN and not os.path.exists(os.path.join(APP_DIR, "portable")):
    DATA_DIR = os.path.join(os.environ.get("APPDATA") or APP_DIR, "ScarlettReMix")
else:
    DATA_DIR = APP_DIR
os.makedirs(DATA_DIR, exist_ok=True)


def data(name):
    return os.path.join(DATA_DIR, name)


def res(*parts):
    return os.path.join(RES_DIR, *parts)
