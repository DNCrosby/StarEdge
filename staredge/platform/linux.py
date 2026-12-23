"""Linux backend (Nobara, Bazzite, Fedora, ... on KDE Plasma or GNOME).

- Hotkeys: read straight from the keyboards (/dev/input/event*, evdev),
  beside the game: they work on Wayland and X11, whatever has focus, and
  the game gets the keys too (HOTKEYS_PASS_THROUGH). Your user needs read
  access to the keyboards: the `input` group (README) or an ACL.
- The game window: Star Citizen runs under Wine as an X11 window (XWayland
  on a Wayland desktop), read with python-xlib: its place for the overlay,
  focus, and pixels for OCR.
- Starting the game: the LUG launch script with the telemetry settings in
  its environment.
"""
import logging
import os
import select
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .. import keynames

log = logging.getLogger(__name__)

NAME = "linux"
HOTKEYS_PASS_THROUGH = True


# ---- folders -----------------------------------------------------------------
def dirs(app):
    name = app.lower()
    home = Path.home()
    return (Path(os.environ.get("XDG_CONFIG_HOME", home / ".config")) / name,
            Path(os.environ.get("XDG_STATE_HOME", home / ".local/state")) / name,
            Path(os.environ.get("XDG_CACHE_HOME", home / ".cache")) / name)


LEGACY = "sc-deck"          # sc-deck's folders: settings worth bringing over once


def migrate(config_dir, cache_dir):
    """On the first run, copy sc-deck's settings (fleet and removed contracts,
    night lighting, maps, OCR regions) and caches, so nothing has to be set
    up twice. Returns what was copied."""
    if config_dir.exists():
        return []
    home = Path.home()
    old_cfg = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config")) / LEGACY
    old_cache = Path(os.environ.get("XDG_CACHE_HOME", home / ".cache")) / LEGACY
    copied = []
    for src, dst in ((old_cfg, config_dir), (old_cache, cache_dir)):
        if not src.is_dir():
            continue
        for item in src.iterdir():
            if item.name in ("night.json", "missions.json", "ocr_regions.json", "maps") \
                    or src == old_cache:
                dst.mkdir(parents=True, exist_ok=True)
                try:
                    if item.is_dir():
                        shutil.copytree(item, dst / item.name, dirs_exist_ok=True)
                    else:
                        shutil.copy2(item, dst / item.name)
                    copied.append(str(item))
                except OSError as e:
                    log.warning("migrate: can't copy %s: %s", item, e)
    return copied


# ---- the game ------------------------------------------------------------------
def default_game_roots():
    """LUG's default prefix first, then other usual Wine prefixes."""
    home = Path.home()
    rsi = Path("drive_c/Program Files/Roberts Space Industries/StarCitizen")
    return [home / "Games/star-citizen" / rsi,
            home / "Games/star-citizen-lug" / rsi,
            home / ".wine" / rsi,
            home / "Games/lutris/star-citizen" / rsi]


def _cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read().replace(b"\0", b" ").decode(errors="replace").strip()
    except OSError:
        return ""


def find_processes(exe):
    """[(pid, cmdline)] of running processes of a Windows program, main
    processes only (Electron helpers carry --type=)."""
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        cmd = _cmdline(d)
        if exe.lower() in cmd.lower() and "--type=" not in cmd and "StarCitizen_Launcher" not in cmd:
            out.append((int(d), cmd))
    return out


def process_env(pid):
    try:
        with open(f"/proc/{pid}/environ", "rb") as f:
            raw = f.read()
    except OSError:
        return None
    env = {}
    for item in raw.split(b"\0"):
        k, sep, v = item.partition(b"=")
        if sep:
            env[k.decode(errors="replace")] = v.decode(errors="replace")
    return env


# ---- hotkeys -------------------------------------------------------------------
_MOD_CODES = {"KEY_LEFTCTRL": "ctrl", "KEY_RIGHTCTRL": "ctrl", "KEY_LEFTALT": "alt",
              "KEY_RIGHTALT": "alt", "KEY_LEFTSHIFT": "shift", "KEY_RIGHTSHIFT": "shift",
              "KEY_LEFTMETA": "meta", "KEY_RIGHTMETA": "meta"}
_SPECIAL = {
    "kpplus": "KEY_KPPLUS", "kpminus": "KEY_KPMINUS", "kpmultiply": "KEY_KPASTERISK",
    "kpdivide": "KEY_KPSLASH", "kpenter": "KEY_KPENTER", "kpdecimal": "KEY_KPDOT",
    "pgup": "KEY_PAGEUP", "pgdn": "KEY_PAGEDOWN", "lbracket": "KEY_LEFTBRACE",
    "rbracket": "KEY_RIGHTBRACE", "period": "KEY_DOT", "printscreen": "KEY_SYSRQ",
    "menu": "KEY_COMPOSE",
}


def _evdev_names():
    """{evdev key code: canonical name}, {code: modifier}."""
    from evdev import ecodes
    keys, mods = {}, {}
    for n in keynames.KEYS:
        code = ecodes.ecodes.get(_SPECIAL.get(n, "KEY_" + n.upper()))
        if code is not None:
            keys[code] = n
    for ev, m in _MOD_CODES.items():
        mods[ecodes.ecodes[ev]] = m
    return keys, mods


def _is_keyboard(dev):
    from evdev import ecodes as e
    keys = dev.capabilities().get(e.EV_KEY, [])
    return e.KEY_A in keys and e.KEY_Z in keys and e.KEY_LEFTCTRL in keys


class HotkeyListener:
    """Watches every keyboard (plugged in later too) for the bound combos.

    A combo fires on the key's press, with exactly its modifiers held
    (either side), across keyboards: Ctrl on one and 1 on another counts.
    Key repeats don't fire again."""

    RESCAN_S = 3.0

    def __init__(self, on_combo):
        self.on_combo = on_combo
        self.combos = set()
        self.status = "not started"
        self.errors = {}
        self._paused = False
        self._stop = threading.Event()
        self._devs = {}            # path -> InputDevice
        self._held = {}            # path -> {code}
        self._thread = None

    def set_bindings(self, combos):
        self.combos = set(combos)

    def pause(self, on):
        """While a hotkey is being recorded, nothing fires."""
        self._paused = on

    def start(self):
        try:
            import evdev  # noqa: F401
        except ImportError:
            self.status = "python-evdev is missing: no hotkeys (pip install evdev)"
            log.error("hotkeys: %s", self.status)
            return
        self._keys, self._mods = _evdev_names()
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        for d in self._devs.values():
            try:
                d.close()
            except OSError:
                pass
        self._devs.clear()

    def _scan(self):
        import evdev
        paths = sorted(str(p) for p in Path("/dev/input").glob("event*"))
        denied = 0
        for p in paths:
            if p in self._devs:
                continue
            try:
                d = evdev.InputDevice(p)
            except PermissionError:
                denied += 1
                continue
            except OSError:
                continue
            if _is_keyboard(d):
                self._devs[p] = d
                self._held[p] = set()
                log.info("hotkeys: reading %s (%s)", d.name, p)
            else:
                d.close()
        names = sorted({d.name.strip() for d in self._devs.values()})
        if self._devs:
            self.status = f"listening on {len(self._devs)} keyboard device(s): " + ", ".join(names)
        elif denied:
            self.status = ("can't read the keyboards (permission denied): add yourself to the "
                           "'input' group and log in again (see README)")
        else:
            self.status = "no keyboard found"

    def _run(self):
        last_scan, warned = 0.0, None
        while not self._stop.is_set():
            now = time.monotonic()
            if now - last_scan > self.RESCAN_S:
                self._scan()
                last_scan = now
                if self.status != warned:
                    (log.info if self._devs else log.warning)("hotkeys: %s", self.status)
                    warned = self.status
            if not self._devs:
                self._stop.wait(1.0)
                continue
            fds = {d.fd: p for p, d in self._devs.items()}
            try:
                ready, _, _ = select.select(list(fds), [], [], 0.5)
            except (OSError, ValueError):
                ready = []
                self._drop_dead(fds)
            for fd in ready:
                p = fds[fd]
                d = self._devs.get(p)
                if d is None:
                    continue
                try:
                    for ev in d.read():
                        self._event(p, ev)
                except OSError:            # unplugged
                    log.info("hotkeys: %s went away", d.name)
                    self._close(p)

    def _drop_dead(self, fds):
        for fd, p in fds.items():
            try:
                os.fstat(fd)
            except OSError:
                self._close(p)

    def _close(self, p):
        d = self._devs.pop(p, None)
        self._held.pop(p, None)
        if d is not None:
            try:
                d.close()
            except OSError:
                pass

    def _event(self, p, ev):
        if ev.type != 1:                 # EV_KEY
            return
        if ev.code in self._mods:
            (self._held[p].add if ev.value else self._held[p].discard)(ev.code)
            return
        if ev.value != 1:                # 0 release, 2 repeat
            return
        key = self._keys.get(ev.code)
        if key is None or self._paused:
            return
        held = set()
        for codes in self._held.values():
            held |= {self._mods[c] for c in codes}
        combo = "+".join([m for m in keynames.MODS if m in held] + [key])
        if combo in self.combos:
            try:
                self.on_combo(combo)
            except Exception:
                log.exception("hotkey %s", combo)


def combo_from_qt(event):
    """Canonical hotkey text for a Qt key press (the control window's
    recorder), or None for a modifier alone / an unknown key. Uses the
    scancode, as the listener does: on Linux it's the evdev code + 8."""
    from PySide6.QtCore import Qt
    try:
        keys, mods = _evdev_names()
    except ImportError:
        return None
    code = event.nativeScanCode() - 8
    if code in mods or code not in keys:
        return None
    m = event.modifiers()
    held = [n for n, flag in (("ctrl", Qt.ControlModifier), ("alt", Qt.AltModifier),
                               ("shift", Qt.ShiftModifier), ("meta", Qt.MetaModifier))
            if m & flag]
    return "+".join(held + [keys[code]])


def reserved_combos():
    """Shortcuts KDE Plasma / GNOME (and the kernel) keep for themselves.
    The listener reads keys beside them, so both would act."""
    out = {f"ctrl+alt+f{n}": f"Linux switches to virtual terminal {n} (your desktop goes away)"
           for n in range(1, 13)}
    out.update({f"ctrl+f{n}": f"KDE Plasma: switch to desktop {n}" for n in range(1, 5)})
    out.update({
        "ctrl+alt+delete": "KDE Plasma / GNOME: log out dialog",
        "ctrl+alt+backspace": "can restart the display server on some setups",
        "ctrl+alt+esc": "KDE Plasma: kill a window (cursor turns to a skull)",
        "ctrl+alt+l": "KDE Plasma: lock the screen",
        "ctrl+alt+t": "opens a terminal on many desktops",
        "ctrl+esc": "KDE Plasma: System Monitor",
        "alt+tab": "switch windows", "alt+shift+tab": "switch windows",
        "alt+f4": "close the window (the game!)", "alt+f2": "KDE Plasma: KRunner",
        "alt+space": "KDE Plasma: KRunner", "alt+f3": "KDE Plasma: window menu",
        "printscreen": "screenshot (Spectacle)", "shift+printscreen": "screenshot",
        "meta+l": "lock the screen",
    })
    return out


# ---- the game window (X11) ---------------------------------------------------------
WM_CLASS_MATCH = "starcitizen"      # Wine sets WM_CLASS to "starcitizen.exe"
FIND_EVERY_S = 5.0


class GameWindow:
    def __init__(self, match=WM_CLASS_MATCH):
        self.match = match.lower()
        self._d = None
        self._win = None
        self._found_at = -1e9

    def _display(self):
        if self._d is None:
            from Xlib import display
            self._d = display.Display()
        return self._d

    def _search(self):
        from Xlib import X
        d = self._display()
        root = d.screen().root
        prop = root.get_full_property(d.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType)
        for wid in (prop.value if prop else []):
            w = d.create_resource_object("window", wid)
            try:
                cls = w.get_wm_class() or ()
                name = w.get_wm_name() or ""
            except Exception:
                continue
            if isinstance(name, bytes):
                name = name.decode(errors="replace")
            if any(self.match in c.lower() for c in cls) or name.strip() == "Star Citizen":
                return w
        return None

    def window(self):
        """The game's X window, or None. Searched again every few seconds."""
        now = time.monotonic()
        if self._win is None or now - self._found_at > FIND_EVERY_S:
            try:
                self._win = self._search()
            except Exception as e:
                log.debug("window search failed: %s", e)
                self._d, self._win = None, None
            self._found_at = now
        return self._win

    def size(self):
        r = self.rect()
        return None if r is None else (r[2], r[3])

    def rect(self):
        """(x, y, w, h) of the game window on the screen, or None."""
        w = self.window()
        if w is None:
            return None
        try:
            g = w.get_geometry()
            pos = w.translate_coords(self._display().screen().root, 0, 0)
            return -pos.x, -pos.y, g.width, g.height
        except Exception:
            self._win = None
            return None

    def focused(self):
        """The game window has keyboard focus (_NET_ACTIVE_WINDOW); None when
        that can't be told."""
        try:
            w = self.window()
            d = self._display()
            prop = d.screen().root.get_full_property(d.intern_atom("_NET_ACTIVE_WINDOW"), 0)
            active = prop.value[0] if prop and len(prop.value) else 0
            return w is not None and active == w.id
        except Exception:
            return None

    def grab(self, box=None):
        """RGB image of the game window, or of `box` (x0, y0, x1, y1 as
        fractions of the window), or None."""
        from PIL import Image
        from Xlib import X
        w = self.window()
        if w is None:
            return None
        try:
            g = w.get_geometry()
            W, H = g.width, g.height
            x0, y0, x1, y1 = box or (0, 0, 1, 1)
            px, py = int(x0 * W), int(y0 * H)
            pw, ph = max(1, int(x1 * W) - px), max(1, int(y1 * H) - py)
            raw = w.get_image(px, py, pw, ph, X.ZPixmap, 0xFFFFFFFF)
        except Exception as e:
            log.debug("grab failed: %s", e)
            self._win = None
            return None
        mode = "BGRX" if len(raw.data) >= pw * ph * 4 else "BGR"
        return Image.frombytes("RGB", (pw, ph), raw.data, "raw", mode)


# ---- windows and files ------------------------------------------------------------
def overlay_qpa():
    """The overlay is an X11 window even on Wayland: only there can it be
    placed over the game (itself an X11 window) and kept above it."""
    return "xcb"


def place_window(widget, x, y):
    widget.move(int(x), int(y))


def app_qpa(settings):
    """A bar that keeps the desktop round it must sit at an exact place on
    its monitor and hold that strip; Wayland doesn't let a window place
    itself, so the app runs on XWayland then (as the overlay always does)."""
    d = settings.get("display", "auto")
    if (d not in ("auto", "window", "off") and settings.get("bar_background") == "desktop"
            and os.environ.get("WAYLAND_DISPLAY") and os.environ.get("DISPLAY")):
        return "xcb"
    return None


def _xwin(widget):
    from Xlib import display
    d = display.Display()
    return d, d.create_resource_object("window", int(widget.winId()))


def reserve_bar(widget, dock):
    """Mark the bar a dock panel with a strut on its side (EWMH), so the
    window manager keeps other windows out of its strip and above them it
    stays. X11 / XWayland only (app_qpa); on Wayland it just stays on top."""
    if os.environ.get("QT_QPA_PLATFORM", "") != "xcb" and os.environ.get("WAYLAND_DISPLAY"):
        log.info("bar: on Wayland other windows may go under the bar")
        return False
    from Xlib import X, Xatom
    d, w = _xwin(widget)
    k = widget.devicePixelRatioF()
    g = widget.geometry()
    x, y = round(g.x() * k), round(g.y() * k)
    ww, hh = round(g.width() * k), round(g.height() * k)
    root = d.screen().root.get_geometry()
    rw, rh = root.width, root.height
    strut = [0] * 12
    if dock == "top":
        strut[2], strut[8], strut[9] = y + hh, x, x + ww - 1
    elif dock == "bottom":
        strut[3], strut[10], strut[11] = rh - y, x, x + ww - 1
    elif dock == "left":
        strut[0], strut[4], strut[5] = x + ww, y, y + hh - 1
    elif dock == "right":
        strut[1], strut[6], strut[7] = rw - x, y, y + hh - 1
    else:
        return False
    w.change_property(d.intern_atom("_NET_WM_WINDOW_TYPE"), Xatom.ATOM, 32,
                      [d.intern_atom("_NET_WM_WINDOW_TYPE_DOCK")])
    w.change_property(d.intern_atom("_NET_WM_STRUT_PARTIAL"), Xatom.CARDINAL, 32, strut)
    w.change_property(d.intern_atom("_NET_WM_STRUT"), Xatom.CARDINAL, 32, strut[:4])
    d.flush()
    log.info("bar: holds the %s strip (%d px)", dock, max(strut[:4]))
    return True


def release_bar(widget):
    """The window manager drops the strut with the window."""
    return None


def find_nerd_font():
    from ..paths import child_env
    for q in ("Symbols Nerd Font", "JetBrainsMono Nerd Font Propo", "Nerd Font"):
        try:
            out = subprocess.run(["fc-match", "-f", "%{file}\n%{family}", q],
                                 capture_output=True, text=True, timeout=5,
                                 env=child_env()).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        path, _, family = out.partition("\n")
        if "Nerd" in family or "Nerd" in path:
            return path
    return None


def open_path(path):
    from ..paths import child_env
    subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, env=child_env())


# ---- starting the game ----------------------------------------------------------------
DEFAULT_SCRIPT = Path.home() / "Games" / "star-citizen" / "sc-launch.sh"


def launch_game(settings, env_add):
    """Run the LUG launch script with the telemetry settings added. The
    script stops running Wine programs first (wineserver -k), so the caller
    checks the game isn't running."""
    script = Path(settings.get("launch_script") or DEFAULT_SCRIPT).expanduser()
    if not script.exists():
        raise FileNotFoundError(f"launch script not found: {script} (set it in the options)")
    from ..paths import child_env
    env = child_env(**env_add)
    return subprocess.Popen(["bash", str(script)], cwd=script.parent, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)


def launch_notes(settings):
    script = Path(settings.get("launch_script") or DEFAULT_SCRIPT).expanduser()
    return [f"Launch Star Citizen runs {script} (LUG) with the telemetry settings added. "
            "It closes every Wine program first, so it's off while the game runs."]


def setup_checks(settings):
    """[(ok, text)] for the control window."""
    out = []
    try:
        import evdev  # noqa: F401
        ok = any(os.access(p, os.R_OK) for p in Path("/dev/input").glob("event*"))
        out.append((ok, "keyboards readable for hotkeys" if ok else
                    "can't read /dev/input: no hotkeys (join the 'input' group, see README)"))
    except ImportError:
        out.append((False, "python-evdev missing: no hotkeys"))
    x11 = bool(os.environ.get("DISPLAY"))
    out.append((x11, "X11 / XWayland available for the overlay" if x11
                else "no X11 display: the overlay can't follow the game window"))
    try:
        import Xlib  # noqa: F401
    except ImportError:
        out.append((False, "python-xlib missing: the overlay can't find the game window"))
    return out
