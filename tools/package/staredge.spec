# PyInstaller spec for both platforms; run it through build.py.
# A folder build: starts faster than one file, and Qt stays replaceable (LGPL).
import importlib.util
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve().parent.parent
WINDOWS = sys.platform == "win32"
datas = [(str(ROOT / "staredge" / "icon.png"), "staredge"),
         (str(ROOT / "staredge" / "ocr_regions.json"), "staredge"),
         (str(ROOT / "staredge" / "fonts"), "staredge/fonts")]
binaries = []
hidden = ["staredge.platform." + ("windows" if WINDOWS else "linux"), "staredge.overlay",
          "staredge.control", "staredge.edge_pages", "staredge.selftest", "fontTools.ttLib",
          "miniaudio", "_miniaudio", "_cffi_backend", "StreamDeck.DeviceManager",
          "StreamDeck.ImageHelpers.PILHelper", "staredge.deck.layout", "staredge.deck.controller",
          "staredge.deck.pictures"]
excludes = ["tkinter"] + (["evdev", "Xlib"] if WINDOWS else [])
if os.environ.get("STAREDGE_OCR") == "1":
    d, b, h = collect_all("rapidocr")           # its models and settings files
    datas += d
    binaries += b
    hidden += h + ["onnxruntime"]
else:
    excludes += ["rapidocr", "onnxruntime", "cv2", "numpy"]
if not WINDOWS:
    hidden += ["evdev", "Xlib.display", "Xlib.support.unix_connect"]

a = Analysis([str(ROOT / "tools" / "package" / "main.py")], pathex=[str(ROOT)], datas=datas,
             binaries=binaries, hiddenimports=hidden, excludes=excludes)

# Qt parts a widgets app doesn't use, and on Linux the libraries every desktop
# has: an older copy of those breaks the system's graphics drivers and fonts.
DROP = ("Qt6Qml", "Qt6Quick", "Qt6VirtualKeyboard", "Qt6Pdf", "qtvirtualkeyboard",
        "opengl32sw", "libqgtk3", "qpdf")
SYSTEM = ("libstdc++.so", "libgcc_s.so", "libfontconfig.so", "libfreetype.so", "libexpat.so",
          "libz.so", "libX11.so", "libX11-xcb.so", "libxcb.so", "libwayland-client.so",
          "libgtk-3", "libgdk-3")


def keep(entry):
    dest = entry[0].replace("\\", "/")
    name = dest.rsplit("/", 1)[-1]
    if any(d in name for d in DROP) or "/translations/" in dest:
        return False
    return WINDOWS or not name.startswith(SYSTEM)


a.binaries = [e for e in a.binaries if keep(e)]
a.datas = [e for e in a.datas if keep(e)]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="StarEdge", console=False,
          icon=str(ROOT / "build" / "staredge.ico") if WINDOWS else None)
coll = COLLECT(exe, a.binaries, a.datas, name="StarEdge")
