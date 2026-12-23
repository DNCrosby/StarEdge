"""The latest StarEdge from GitHub, for the About tab. Nothing here runs by
itself: check() and get() start from its buttons.

What "get it" does depends on how this StarEdge was installed (kind()):
  setup   the Windows installer: downloads the new Setup.exe and runs it
  zip     an unpacked download: saves the new one to the Downloads folder
  git     a git checkout: git pull, only when that's a plain fast-forward
  source  a copy of the source without git: opens the release's page

A download counts only when its SHA-256 is the one GitHub gives for it.
"""
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from . import __version__
from .paths import CACHE_DIR, child_env

log = logging.getLogger(__name__)

REPO = "DNCrosby/StarEdge"
PAGE = f"https://github.com/{REPO}"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
FILES = f"{PAGE}/releases/download/"
USER_AGENT = f"StarEdge/{__version__}"
TIMEOUT = 20
ROOT = Path(__file__).resolve().parent.parent
WINDOWS = sys.platform == "win32"


class UpdateError(Exception):
    """Its text is for the user."""


def kind():
    if getattr(sys, "frozen", False):
        return "setup" if (Path(sys.executable).parent / "unins000.exe").exists() else "zip"
    return "git" if (ROOT / ".git").exists() and shutil.which("git") else "source"


def version_key(text):
    """'v0.10.2' -> (0, 10, 2), to compare."""
    return tuple(int(n) for n in re.findall(r"\d+", text or "")[:3])


def has_ocr():
    import importlib.util
    return importlib.util.find_spec("rapidocr") is not None


def asset_name(version, how):
    if how == "setup":
        return f"StarEdge-{version}-windows-x64-setup.exe"
    return (f"StarEdge-{version}-{'windows' if WINDOWS else 'linux'}-x64{'-ocr' if has_ocr() else ''}"
            + (".zip" if WINDOWS else ".tar.gz"))


def git(*args, timeout=60):
    """git's output; never asks for a password (there's nowhere to type it)."""
    env = child_env() or dict(os.environ)
    env.update(GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    env.setdefault("GIT_SSH_COMMAND", "ssh -oBatchMode=yes")
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
    try:
        r = subprocess.run(["git", *args], cwd=str(ROOT), env=env, timeout=timeout, text=True,
                           stdin=subprocess.DEVNULL, capture_output=True, **kw)
    except subprocess.TimeoutExpired:
        raise UpdateError("git took too long: is GitHub reachable?") from None
    except OSError as e:
        raise UpdateError(f"can't run git: {e}") from None
    if r.returncode:
        log.warning("update: git %s: %s", args[0], r.stderr.strip())
        raise UpdateError(f"git {args[0]}: " + ((r.stderr.strip().splitlines() or ["failed"])[-1]))
    return r.stdout.rstrip()


def installed():
    """One line for the tab: how this StarEdge was installed."""
    how = kind()
    if how == "git":
        try:
            return f"git, branch {git('rev-parse', '--abbrev-ref', 'HEAD')}, commit " \
                   f"{git('log', '-1', '--format=%h of %cs')}"
        except UpdateError:
            return "git"
    return {"setup": "with the Windows installer", "zip": "an unpacked download",
            "source": "from source"}[how]


def _open(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/vnd.github+json, */*"})
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def latest():
    """The newest release: {"version", "notes", "url", "date", "assets": {name: ...}}."""
    try:
        with _open(API) as r:
            d = json.loads(r.read(4_000_000))
        return {"version": d["tag_name"].lstrip("v"), "notes": d.get("body") or "",
                "url": d["html_url"], "date": (d.get("published_at") or "")[:10],
                "assets": {a["name"]: {"url": a["browser_download_url"], "size": a["size"],
                                       "digest": a.get("digest") or ""} for a in d["assets"]}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        log.warning("update: %s: %s", API, e)
        raise UpdateError("Couldn't reach GitHub. Try again in a while.") from None


def behind():
    """A checkout's (commits it's behind GitHub, commits it's ahead)."""
    try:
        git("rev-parse", "--abbrev-ref", "@{u}")
    except UpdateError:
        raise UpdateError("This git branch isn't connected to one on GitHub.") from None
    git("fetch", "--quiet")
    ahead, back = git("rev-list", "--left-right", "--count", "HEAD...@{u}").split()
    return int(back), int(ahead)


def pull():
    """Fast-forward the checkout; text for the user."""
    if git("status", "--porcelain", "--untracked-files=no"):
        raise UpdateError("Files here have changes that aren't committed. Commit or undo them first; "
                          "nothing was updated.")
    back, ahead = behind()
    if back and ahead:
        raise UpdateError(f"This copy has {ahead} commit(s) of its own, so it can't simply move forward. "
                          "Merge by hand; nothing was updated.")
    if not back:
        return "Already the latest."
    old = git("rev-parse", "HEAD")
    git("merge", "--ff-only", "@{u}")
    needs = git("diff", "--name-only", old, "HEAD", "--", "requirements*.txt").split()
    return "Updated." + (f" It needs other packages now: install {', '.join(needs)} with pip, "
                         "then restart." if needs else " Restart StarEdge to use it.")


def download(asset, name, folder, progress=lambda part: None):
    """Fetch a release's file into `folder`, checked; its path."""
    if not asset["url"].startswith(FILES):
        raise UpdateError("The download isn't on StarEdge's GitHub page: not fetched.")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", asset["digest"]):
        raise UpdateError("GitHub gives no checksum for this file: not fetched.")
    folder.mkdir(parents=True, exist_ok=True)
    out, part = folder / name, folder / (name + ".part")
    sha, done = hashlib.sha256(), 0
    try:
        with _open(asset["url"]) as r, open(part, "wb") as f:
            while block := r.read(1 << 18):
                f.write(block)
                sha.update(block)
                done += len(block)
                progress(done / max(1, asset["size"]))
                if done > asset["size"]:
                    break
        if "sha256:" + sha.hexdigest() != asset["digest"]:
            raise UpdateError("The download arrived damaged and was thrown away. Try again.")
        os.replace(part, out)
    except OSError as e:
        log.warning("update: %s: %s", name, e)
        raise UpdateError(f"The download failed: {e}") from None
    finally:
        part.unlink(missing_ok=True)
    return out


def downloads_folder():
    from PySide6.QtCore import QStandardPaths
    return Path(QStandardPaths.writableLocation(QStandardPaths.DownloadLocation) or Path.home())


class Updater:
    """check() and get() work in a thread; the tab looks at the rest.

    state: idle, busy, current (nothing newer), new (get() can fetch it),
    setup (`file` is ready to run), saved (`file` is in Downloads), pulled
    (restart), error."""

    def __init__(self):
        self.how = kind()
        self.state, self.text, self.part = "idle", "", None
        self.release = self.file = None

    def _run(self, job):
        if self.state == "busy":
            return

        def work():
            try:
                state, text = job()
            except UpdateError as e:
                state, text = "error", str(e)
            except Exception as e:
                log.exception("update failed")
                state, text = "error", f"Didn't work: {e}"
            self.part, self.text = None, text
            self.state = state
            log.info("update: %s: %s", state, text)
        self.state = "busy"
        threading.Thread(target=work, name="update", daemon=True).start()

    def check(self):
        def job():
            self.text = "Asking GitHub…"
            self.release = rel = latest()
            newer = version_key(rel["version"]) > version_key(__version__)
            if self.how == "git":
                back, _ahead = behind()
                if back:
                    return "new", f"{back} new commit{'s' * (back > 1)} on GitHub."
                return "current", ("This branch has everything that's on GitHub." if not newer else
                                   f"{rel['version']} is out, but not on this git branch yet.")
            if newer:
                return "new", f"StarEdge {rel['version']} is out ({rel['date']})."
            return "current", "You have the latest version."
        self._run(job)

    def get(self):
        def job():
            if self.how == "git":
                self.text = "Updating…"
                text = pull()
                return ("current" if text.startswith("Already") else "pulled"), text
            rel = self.release or latest()
            name = asset_name(rel["version"], self.how)
            asset = rel["assets"].get(name)
            if asset is None:
                raise UpdateError(f"The release has no {name}. See its page.")
            self.text, self.part = f"Downloading {name} ({asset['size'] / 1e6:.0f} MB)…", 0.0

            def progress(part):
                self.part = min(1.0, part)
            if self.how == "setup":
                folder = CACHE_DIR / "update"
                for old in folder.glob("StarEdge-*-setup.exe"):       # the last update's
                    old.unlink(missing_ok=True)
                self.file = download(asset, name, folder, progress)
                return "setup", "Ready. StarEdge closes and its installer opens."
            self.file = download(asset, name, downloads_folder(), progress)
            return "saved", (f"Saved as {self.file}. Quit StarEdge, then unpack it and put it "
                             "where the old StarEdge folder was. Your settings are kept elsewhere and stay.")
        self._run(job)
