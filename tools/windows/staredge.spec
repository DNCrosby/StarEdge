# PyInstaller spec: build with tools\windows\build.ps1 (it fetches the fonts first).
# A folder build (dist\StarEdge\StarEdge.exe): starts faster than one file.
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent.parent
datas = [(str(ROOT / "staredge" / "icon.png"), "staredge"),
         (str(ROOT / "staredge" / "ocr_regions.json"), "staredge")]
fonts = ROOT / "staredge" / "fonts"
if fonts.is_dir():
    datas.append((str(fonts), "staredge/fonts"))

a = Analysis([str(ROOT / "tools" / "windows" / "staredge_main.py")],
             pathex=[str(ROOT)], datas=datas,
             hiddenimports=["staredge.platform.windows", "staredge.overlay", "staredge.control",
                            "staredge.edge_pages", "fontTools.ttLib"],
             excludes=["evdev", "Xlib", "tkinter"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="StarEdge", console=False,
          icon=str(ROOT / "build" / "staredge.ico"))
coll = COLLECT(exe, a.binaries, a.datas, name="StarEdge")
