"""Make the Windows installer from the two Windows zips build.py made.

    python tools/package/installer.py [--test] ZIP ZIP-ocr

Needs Inno Setup 6 (https://jrsoftware.org/isinfo.php; ISCC says where it is).
Writes dist/StarEdge-<version>-windows-x64-setup.exe: files that are the same
in both builds go in once, the rest depends on whether OCR is ticked. --test
installs it both ways into a scratch folder, compares every file with the
zips, runs each one's self-test and uninstalls. It takes StarEdge's place in
this Windows user's installed programs while it does, so it's for a machine
without StarEdge installed. STAREDGE_WINE (e.g. "wine") runs the Windows
programs through that, to try this on Linux.
"""
import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
WINE = shlex.split(os.environ.get("STAREDGE_WINE", ""))
ISCC = [os.environ.get("ISCC") or "", r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe"]


def win(path):
    """The path as the Windows programs see it."""
    p = str(Path(path).resolve())
    return "Z:" + p.replace("/", "\\") if WINE else p


def run(exe, *args, timeout=600):
    return subprocess.run([*WINE, str(exe), *args], timeout=timeout).returncode


def tree(folder):
    """{relative path: sha256} of a folder's files."""
    return {f.relative_to(folder).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(folder.rglob("*")) if f.is_file()}


def file_entries(folders):
    """The [Files] lines: same in both, only without OCR, only with it."""
    plain, ocr = (tree(f) for f in folders)
    lines = ["[Files]"]
    for part, folder, names in (
            ("main", folders[0], [n for n in plain if ocr.get(n) == plain[n]]),
            ("not ocr", folders[0], [n for n in plain if ocr.get(n) != plain[n]]),
            ("ocr", folders[1], [n for n in ocr if plain.get(n) != ocr[n]])):
        for n in names:
            sub = str(Path(n).parent).replace("/", "\\")
            dest = "{app}" + ("" if sub == "." else "\\" + sub.replace("{", "{{"))
            lines.append(f'Source: "{win(folder / n)}"; DestDir: "{dest}"; '
                         f'Components: {part}; Flags: ignoreversion')
        print(f"{part}: {len(names)} files, "
              f"{sum((folder / n).stat().st_size for n in names) / 1e6:.0f} MB")
    return "\n".join(lines) + "\n"


def test(setup, folders, tmp):
    """Install, compare, self-test: without OCR, with it, without it again."""
    app = tmp / "installed"
    for components, folder in (("main", folders[0]), ("main,ocr", folders[1]), ("main", folders[0])):
        if code := run(setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/DIR={win(app)}",
                       f"/COMPONENTS={components}", f"/LOG={win(tmp / 'setup.log')}"):
            raise SystemExit(f"the installer failed ({components}): exit {code}")
        found = {n: h for n, h in tree(app).items() if not n.startswith("unins")}
        want = tree(folder)
        if found != want:
            off = sorted(n for n in found.keys() | want.keys() if found.get(n) != want.get(n))
            raise SystemExit(f"installed files differ ({components}): {off[:10]}")
        report = tmp / "selftest.txt"
        report.unlink(missing_ok=True)
        code = run(app / "StarEdge.exe", "self-test", win(report),
                   *(["--ocr"] if "ocr" in components else []), timeout=180)
        text = report.read_text(encoding="utf-8") if report.exists() else "no report"
        print(f"installed with {components}: {len(found)} files as built\n{text}")
        if code:
            raise SystemExit(f"the installed app fails its self-test (exit {code})")
        if "ocr" in components and not WINE:       # ticking OCR also turns it on
            f = Path(os.environ["APPDATA"]) / "StarEdge" / "settings.json"
            if not f.exists() or not json.loads(f.read_text())["ocr"]:
                raise SystemExit(f"OCR wasn't switched on in {f}")
    if code := run(app / "unins000.exe", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"):
        raise SystemExit(f"the uninstaller failed: exit {code}")
    end = time.monotonic() + 30            # it finishes from a copy of itself
    while app.exists() and time.monotonic() < end:
        time.sleep(0.5)
    if app.exists():
        raise SystemExit(f"left after uninstalling: {[str(p) for p in app.rglob('*')][:10]}")
    print("uninstalled: nothing left")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zips", nargs=2, type=Path, metavar="ZIP")
    ap.add_argument("--test", action="store_true", help="install, check and uninstall it")
    args = ap.parse_args()
    plain, ocr = args.zips
    m = re.fullmatch(r"StarEdge-(\d[\d.]*)-windows-x64\.zip", plain.name)
    if not m or ocr.name != f"StarEdge-{m[1]}-windows-x64-ocr.zip":
        raise SystemExit("give StarEdge-<version>-windows-x64.zip, then the same version's -ocr.zip")
    iscc = next((p for p in ISCC if p and Path(p).exists()), None)
    if iscc is None:
        raise SystemExit("Inno Setup 6 isn't installed (or set ISCC to its ISCC.exe)")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="staredge-setup-"))
    try:
        folders = []
        for z in (plain, ocr):
            with zipfile.ZipFile(z) as f:
                f.extractall(tmp / z.stem)
            folders.append(tmp / z.stem / "StarEdge")
        (tmp / "files.iss").write_text(file_entries(folders), encoding="utf-8-sig")
        icon = tmp / "staredge.ico"
        from PIL import Image
        Image.open(ROOT / "staredge" / "icon.png").save(
            icon, sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
        name = f"StarEdge-{m[1]}-windows-x64-setup"
        if run(iscc, "/Q", f"/DVersion={m[1]}", f"/DName={name}", f"/DOut={win(dist)}",
               f"/DIcon={win(icon)}", f"/DFiles={win(tmp / 'files.iss')}",
               win(ROOT / "tools" / "package" / "installer.iss")):
            raise SystemExit("Inno Setup couldn't make the installer")
        setup = dist / f"{name}.exe"
        print(f"{setup} ({setup.stat().st_size / 1e6:.0f} MB)", flush=True)
        if args.test:
            test(setup, folders, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
