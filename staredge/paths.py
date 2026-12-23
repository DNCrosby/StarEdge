"""Where StarEdge keeps its files, and where Star Citizen is.

The folders come from the platform backend (XDG folders on Linux, %APPDATA% /
%LOCALAPPDATA% on Windows). The game folder (the one holding LIVE, PTU, ...)
is found among the backend's usual places, or set in the settings
("game_root"), which wins.
"""
import json
import os
import sys
import time
from pathlib import Path

from . import platform as plat

CONFIG_DIR, STATE_DIR, CACHE_DIR = plat.dirs("StarEdge")
LOG_FILE = STATE_DIR / "staredge.log"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
HOTKEYS_FILE = CONFIG_DIR / "hotkeys.json"
SCHEMA_DIR = STATE_DIR / "schema"     # extracted from StarCitizen.exe (CIG's, kept local)

CHANNEL_ORDER = ["LIVE", "PTU", "EPTU", "TECH-PREVIEW", "HOTFIX"]
LAUNCHER_EXE = "RSI Launcher.exe"
GAME_EXE = "StarCitizen.exe"

_game_root = None          # set from the settings (set_game_root), else found


def _is_root(p):
    try:
        return p.is_dir() and any((p / ch / "Bin64" / GAME_EXE).exists() or (p / ch / "Game.log").exists()
                                  for ch in CHANNEL_ORDER)
    except OSError:
        return False


def set_game_root(path):
    """Use this game folder (the one holding LIVE, PTU...); None: find it."""
    global _game_root
    _game_root = Path(path).expanduser() if path else None


def game_root():
    """The game folder: the one set, else the first usual place that has a
    channel, else the first usual place (so error messages name a path)."""
    if _game_root is not None:
        return _game_root
    cands = plat.default_game_roots()
    for p in cands:
        if _is_root(p):
            return p
    return cands[0]


def channels(root=None):
    """Installed game channels (LIVE, PTU, ...), LIVE first."""
    root = root or game_root()
    try:
        found = [d.name for d in root.iterdir()
                 if (d / "Bin64" / GAME_EXE).exists() or (d / "Game.log").exists()]
    except OSError:
        found = []
    rank = {c: i for i, c in enumerate(CHANNEL_ORDER)}
    return sorted(found, key=lambda c: (rank.get(c, len(rank)), c)) or ["LIVE"]


def game_log(channel):
    return game_root() / channel / "Game.log"


def user_cfg(channel):
    return game_root() / channel / "user.cfg"


def actionmaps(channel):
    """The player's keybindings (written by the game when you change one)."""
    return game_root() / channel / "user" / "client" / "0" / "Profiles" / "default" / "actionmaps.xml"


def build_version(channel):
    """The installed build's version from build_manifest.id, or None."""
    try:
        return json.loads((game_root() / channel / "build_manifest.id").read_text())["Data"]["Version"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


# ---- what's running ---------------------------------------------------------
def running_game_channel():
    """(pid, channel) of a running StarCitizen.exe, channel None if unknown."""
    for pid, cmd in plat.find_processes(GAME_EXE):
        low = cmd.lower().replace("/", "\\")
        for ch in channels() + CHANNEL_ORDER:
            if f"\\{ch}\\".lower() in low:
                return pid, ch
        return pid, None
    return None


def latest_channel():
    """The channel whose Game.log was written most recently."""
    best, when = "LIVE", -1.0
    for ch in channels():
        try:
            t = game_log(ch).stat().st_mtime
        except OSError:
            continue
        if t > when:
            best, when = ch, t
    return best


class AutoChannel:
    """Which channel to follow: the running game's, else the most recently
    played. Cached for a few seconds (finding processes isn't free)."""

    def __init__(self, fixed=None, ttl=3.0):
        self.fixed, self.ttl = (None if fixed in (None, "auto") else fixed), ttl
        self._at, self._value = -1e9, None

    def __call__(self):
        if self.fixed:
            return self.fixed
        now = time.monotonic()
        if now - self._at > self.ttl:
            game = running_game_channel()
            self._value = (game[1] if game and game[1] else None) or latest_channel()
            self._at = now
        return self._value


# Where Linux distributions keep the CA certificates (HTTPS). A packaged build
# brings its own OpenSSL, which only knows the place of the system it was built on.
CA_FILES = ("/etc/ssl/certs/ca-certificates.crt",            # Debian, Ubuntu, Arch
            "/etc/pki/tls/certs/ca-bundle.crt",              # Fedora, Nobara, Bazzite
            "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",
            "/etc/ssl/ca-bundle.pem", "/etc/ssl/cert.pem")   # openSUSE, Alpine


def find_certificates():
    """Point a packaged Linux build's OpenSSL at this system's certificates."""
    if not hasattr(sys, "_MEIPASS") or not sys.platform.startswith("linux") \
            or os.environ.get("SSL_CERT_FILE"):
        return
    found = next((f for f in CA_FILES if os.path.exists(f)), None)
    if found:
        os.environ["SSL_CERT_FILE"] = found


def child_env(**add):
    """The environment for another program we start (the game's launcher, the
    file manager): without the library folders a packaged build puts in its
    own, which would make that program load our libraries."""
    env = dict(os.environ)
    base = getattr(sys, "_MEIPASS", None)
    if base:
        for k in ("LD_LIBRARY_PATH", "LIBPATH"):
            was = env.pop(k + "_ORIG", None)
            env.pop(k, None)
            if was:
                env[k] = was
        if env.get("SSL_CERT_FILE") in CA_FILES:         # find_certificates
            del env["SSL_CERT_FILE"]
        for k in [k for k, v in env.items() if k.startswith(("QT", "QML")) and base in v]:
            del env[k]
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                      if not p.startswith(base))
    env.update(add)
    return env
