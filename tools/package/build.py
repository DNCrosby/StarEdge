"""Build StarEdge as a folder that runs without Python, and pack it.

    pip install -r tools/package/requirements.txt [-r requirements-ocr.txt]
    python tools/package/build.py [--ocr]

Run it on the system it's for (branch linux on Linux, windows11 on Windows).
It makes dist/StarEdge/, tests it (staredge/selftest.py), and packs it as
dist/StarEdge-<version>-<system>-x64[-ocr].tar.gz or .zip. The release
workflow (.github/workflows/release.yml) runs this for every download.
"""
import argparse
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
WINDOWS = sys.platform == "win32"
DEJAVU = ("https://github.com/dejavu-fonts/dejavu-fonts/releases/download/version_2_37/"
          "dejavu-fonts-ttf-2.37.zip")
DEJAVU_SHA256 = "7576310b219e04159d35ff61dd4a4ec4cdba4f35c00e002a136f00e96a908b0a"
FONTS = ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSansMono.ttf",
         "DejaVuSansMono-Bold.ttf", "LICENSE")


def fonts():
    """DejaVu, which the Edge is drawn in (free licence; not in git)."""
    out = ROOT / "staredge" / "fonts"
    if all((out / f).exists() for f in FONTS):
        return
    data = urllib.request.urlopen(DEJAVU, timeout=60).read()
    if hashlib.sha256(data).hexdigest() != DEJAVU_SHA256:
        raise SystemExit("the DejaVu download isn't the expected file")
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            if n.rsplit("/", 1)[-1] in FONTS:
                (out / n.rsplit("/", 1)[-1]).write_bytes(z.read(n))


def licences(dest):
    """The licence files of the packages inside, and where Qt's source is."""
    dest.mkdir(parents=True, exist_ok=True)
    listed = []
    for d in sorted(metadata.distributions(), key=lambda d: (d.metadata["Name"] or "").lower()):
        name = d.metadata["Name"]
        listed.append(f"{name} {d.version}: "
                      f"{d.metadata.get('License-Expression') or d.metadata.get('Home-page') or ''}")
        for f in d.files or []:
            if ".dist-info" in str(f) and re.search(r"licen[cs]e|copying|notice", f.name, re.I):
                src = Path(d.locate_file(f))
                if src.is_file():
                    shutil.copyfile(src, dest / f"{name}-{f.name}")
    (dest / "README.txt").write_text(
        "StarEdge includes Python and the packages below, under their own licences.\n"
        "Qt and PySide6 are used under the LGPL v3 (https://www.gnu.org/licenses/lgpl-3.0.html):\n"
        "they are separate library files in _internal, which you may replace. Source:\n"
        "https://download.qt.io/official_releases/QtForPython/\n\n" + "\n".join(listed) + "\n",
        encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ocr", action="store_true", help="include OCR (the scan panel needs it)")
    args = ap.parse_args()
    version = re.search(r'__version__ = "(.+?)"',
                        (ROOT / "staredge" / "__init__.py").read_text())[1]
    build, dist = ROOT / "build", ROOT / "dist"
    build.mkdir(exist_ok=True)
    fonts()
    if WINDOWS:
        from PIL import Image
        Image.open(ROOT / "staredge" / "icon.png").save(
            build / "staredge.ico", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
                    "--distpath", str(dist), "--workpath", str(build / "pyinstaller"),
                    str(ROOT / "tools" / "package" / "staredge.spec")], check=True, cwd=ROOT,
                   env=dict(os.environ, STAREDGE_OCR="1" if args.ocr else "0"))
    app = dist / "StarEdge"
    licences(app / "licenses")
    extras = ["README.md", "docs/WINDOWS.md"] if WINDOWS else [
        "README.md", "docs/LINUX.md", "tools/linux/install-desktop.sh",
        "tools/linux/70-staredge-keyboards.rules"]
    for f in extras:
        shutil.copy2(ROOT / f, app)

    report = build / "selftest.txt"
    report.unlink(missing_ok=True)
    r = subprocess.run([str(app / ("StarEdge.exe" if WINDOWS else "StarEdge")), "self-test",
                        str(report)] + (["--ocr"] if args.ocr else []), timeout=180)
    print(report.read_text(encoding="utf-8") if report.exists() else "no self-test report")
    if r.returncode:
        raise SystemExit(f"the built app fails its self-test (exit {r.returncode})")

    name = f"StarEdge-{version}-{'windows' if WINDOWS else 'linux'}-x64{'-ocr' if args.ocr else ''}"
    if WINDOWS:
        pack = dist / f"{name}.zip"
        with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for f in sorted(app.rglob("*")):
                if f.is_file():
                    z.write(f, Path("StarEdge") / f.relative_to(app))
    else:
        pack = dist / f"{name}.tar.gz"
        with tarfile.open(pack, "w:gz") as t:
            t.add(app, "StarEdge")
    size = sum(f.stat().st_size for f in app.rglob("*") if f.is_file() and not f.is_symlink())
    print(f"{pack} ({pack.stat().st_size / 1e6:.0f} MB, {size / 1e6:.0f} MB unpacked)")


if __name__ == "__main__":
    main()
