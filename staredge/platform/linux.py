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
import json
import logging
import os
import re
import select
import shutil
import subprocess
import tempfile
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
            if d.name not in (TYPIST, DECK_KEYS) and _is_keyboard(d):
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


TYPIST = "StarEdge keyboard"
DECK_KEYS = "StarEdge deck keys"        # not read for hotkeys: the decks press what they mean


class Typist:
    """Types into the window that has the keyboard, through a virtual one
    (/dev/uinput). Only players.py uses it (the decks: KeySender). US key positions, as the game's."""
    HOLD_S, GAP_S = 0.02, 0.015

    def __init__(self):
        from evdev import UInput, ecodes
        self.e = ecodes
        try:
            self.ui = UInput({ecodes.EV_KEY: list(range(1, 128))}, name=TYPIST)
        except Exception as e:
            raise RuntimeError(f"no access to /dev/uinput (see docs/LINUX.md): {e}") from e
        time.sleep(0.8)                      # until the desktop has noticed the new keyboard

    def mods_held(self):
        """Ctrl, Alt, Shift or Meta is down on a real keyboard."""
        import evdev
        _, mods = _evdev_names()
        for p in sorted(Path("/dev/input").glob("event*")):
            try:
                d = evdev.InputDevice(str(p))
            except OSError:
                continue
            try:
                if d.name != TYPIST and set(d.active_keys()) & set(mods):
                    return True
            except OSError:
                pass
            finally:
                d.close()
        return False

    def key(self, name, shift=False):
        codes = [self.e.KEY_LEFTSHIFT] * shift + [self.e.ecodes["KEY_" + name.upper()]]
        for c in codes:
            self.ui.write(self.e.EV_KEY, c, 1)
            self.ui.syn()
            time.sleep(self.HOLD_S)
        for c in reversed(codes):
            self.ui.write(self.e.EV_KEY, c, 0)
            self.ui.syn()
            time.sleep(self.GAP_S)

    def text(self, s):
        for ch in s:
            self.key({"_": "minus", " ": "space"}.get(ch, ch), shift=ch == "_")


class KeySender:
    """The Stream Decks' presses (deck/keyboard.py): keys, mouse buttons and the
    wheel, through a virtual device of their own (/dev/uinput)."""
    NAMES = {
        "lalt": "KEY_LEFTALT", "ralt": "KEY_RIGHTALT", "lctrl": "KEY_LEFTCTRL",
        "rctrl": "KEY_RIGHTCTRL", "lshift": "KEY_LEFTSHIFT", "rshift": "KEY_RIGHTSHIFT",
        "pgup": "KEY_PAGEUP", "pgdn": "KEY_PAGEDOWN", "kpplus": "KEY_KPPLUS",
        "kpminus": "KEY_KPMINUS", "[": "KEY_LEFTBRACE", "]": "KEY_RIGHTBRACE",
        "mouse1": "BTN_LEFT", "mouse2": "BTN_RIGHT", "mouse3": "BTN_MIDDLE",
    }
    WHEEL = {"wheelup": 1, "wheeldown": -1}

    def __init__(self):
        from evdev import UInput, ecodes as e
        self.e = e
        caps = {e.EV_KEY: [c for n, c in e.ecodes.items() if n.startswith("KEY_") and c < 0x2ff]
                + [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE],
                e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL]}
        try:
            self.ui = UInput(caps, name=DECK_KEYS)
        except Exception as err:
            raise RuntimeError(f"no access to /dev/uinput (see docs/LINUX.md): {err}") from err

    def parse(self, combo):
        """[("key", code) or ("wheel", +-1)]; ValueError for an unknown key."""
        keys = []
        for part in combo.lower().split("+"):
            part = part.strip()
            if part in self.WHEEL:
                keys.append(("wheel", self.WHEEL[part]))
                continue
            code = self.e.ecodes.get(self.NAMES.get(part, "KEY_" + part.upper()))
            if code is None:
                raise ValueError(f"unknown key {part!r} in {combo!r}")
            keys.append(("key", code))
        return keys

    def press(self, combo, hold, gap=0.01):
        e, ui, keys = self.e, self.ui, self.parse(combo)
        for kind, code in keys:
            if kind == "key":
                ui.write(e.EV_KEY, code, 1)
                ui.syn()
                if len(keys) > 1:
                    time.sleep(0.02)            # let modifiers register first
        for kind, code in keys:
            if kind == "wheel":
                ui.write(e.EV_REL, e.REL_WHEEL, code)
                ui.syn()
        time.sleep(hold)
        for kind, code in reversed(keys):
            if kind == "key":
                ui.write(e.EV_KEY, code, 0)
                ui.syn()
                time.sleep(gap)

    def close(self):
        self.ui.close()


def deck_rival():
    """What else is driving the Stream Decks (sc-deck), or None: two programs
    would draw over each other and both press keys."""
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            args = _cmdline(d.name).split()
            if "-m" in args and args[args.index("-m") + 1:][:1] == ["scdeck"] and "--no-decks" not in args:
                return "sc-deck is using them: stop it in SC Deck Control and quit that"
    return None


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


# ---- touches and the game's focus -------------------------------------------------
# Wayland has no way for a window to say it doesn't want focus, so the desktop
# takes the game's focus away when you touch the Edge. KDE can be told not to,
# with a window rule. (An X11 window outside its control keeps the focus where
# it is too, but there a touch moves the game's mouse pointer.)
RULE = "staredge-edge"
RULE_KEYS = (("Description", "StarEdge: touching the Edge leaves the game focused"),
             ("title", "StarEdge: Xeneon Edge"), ("titlematch", "1"),       # exactly
             ("acceptfocus", "false"), ("acceptfocusrule", "2"))            # force


def _run(*cmd):
    from ..paths import child_env
    return subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=True,
                          env=child_env()).stdout.strip()


def _rule_read(group, key):
    return _run("kreadconfig6", "--file", "kwinrulesrc", "--group", group, "--key", key)


def _wayland():
    """The Edge's window is a Wayland one (not on XWayland: app_qpa)."""
    return bool(os.environ.get("WAYLAND_DISPLAY")) and os.environ.get("QT_QPA_PLATFORM") != "xcb"


def _kde_wayland():
    return bool(_wayland()
                and "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
                and shutil.which("kwriteconfig6") and shutil.which("kreadconfig6"))


def touch_rule():
    """Whether KDE's rule for the Edge's window is there."""
    try:
        listed = f"{_rule_read('General', 'Order')},{_rule_read('General', 'rules')}".split(",")
        return RULE in listed and all(_rule_read(RULE, k) == v for k, v in RULE_KEYS)
    except (OSError, subprocess.SubprocessError):
        return False


def _write_rule(rule, keys):
    """Add a window rule next to yours and have KDE read it."""
    conf = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "kwinrulesrc"
    was = conf.with_name("kwinrulesrc.before-staredge")
    if conf.exists() and not was.exists():
        shutil.copy2(conf, was)
    for key, value in keys:
        _run("kwriteconfig6", "--file", "kwinrulesrc", "--group", rule, "--key", key, value)
    order = _rule_read("General", "Order")
    names = [n for n in (order or _rule_read("General", "rules")).split(",") if n]
    if rule not in names:
        names.append(rule)
    if order:
        _run("kwriteconfig6", "--file", "kwinrulesrc", "--group", "General", "--key", "Order",
             ",".join(names))
    else:                       # older Plasma's list; newer ones take it over
        for key, value in (("rules", ",".join(names)), ("count", str(len(names)))):
            _run("kwriteconfig6", "--file", "kwinrulesrc", "--group", "General", "--key", key, value)
    _run("dbus-send", "--session", "--print-reply", "--dest=org.kde.KWin", "/KWin",
         "org.kde.KWin.reconfigure")


def add_touch_rule():
    """For the open window too."""
    _write_rule(RULE, RULE_KEYS)
    log.info("touch: added a KDE window rule: touching the Edge leaves the game focused")
    return ("Touching the Edge now leaves the game focused.\n\nThis is a KDE window rule: remove it "
            "in System Settings > Window Management > Window Rules.")


def _place_rule(title):
    return "staredge-place-" + re.sub(r"\W+", "-", title.lower())


def _kde_places():
    return bool(_kde_touch() and shutil.which("kwriteconfig6") and shutil.which("kreadconfig6"))


def _window_rect(title):
    """(x, y, width, height) of our window called title, from KWin, or None."""
    dbus = ("dbus-send", "--session", "--print-reply", "--dest=org.kde.KWin")
    found = _run(*dbus, "/WindowsRunner", "org.kde.krunner1.Match", f"string:{title}")
    for m in re.finditer(r'string "0_(\{[0-9a-f-]+\})"\s+string "' + re.escape(title) + '"', found):
        info = dict(re.findall(r'string "(\w+)"\s+variant\s+(?:\w+ )?(\S+)',
                               _run(*dbus, "/KWin", "org.kde.KWin.getWindowInfo", f"string:{m[1]}")))
        if info.get("resourceClass", "").strip('"').lower() == "staredge":
            return tuple(round(float(info[k])) for k in ("x", "y", "width", "height"))
    return None


def save_window(title):
    """Put where the window is into its rule. KDE does so itself while it
    runs, but keeps that in memory only."""
    if not _kde_places():
        return
    rect, rule = _window_rect(title), _place_rule(title)
    if rect is None or _rule_read(rule, "positionrule") != "4":
        return
    for key, value in (("position", f"{rect[0]},{rect[1]}"), ("size", f"{rect[2]},{rect[3]}")):
        if _rule_read(rule, key) != value:
            _run("kwriteconfig6", "--file", "kwinrulesrc", "--group", rule, "--key", key, value)


# Our window `title`, above the others (or an ordinary one again): KWin runs this
# once. Its own switch, so nothing is left in the desktop's settings.
ABOVE = """for (const w of workspace.stackingOrder) {
    if (w.caption === %s && String(w.resourceClass).toLowerCase() === "staredge") {
        w.keepAbove = %s;
        if (w.keepAbove) {
            workspace.raiseWindow(w);
            // a full screen window in use is above all: only ours gives up the focus, not the game
            const a = workspace.activeWindow;
            if (a && a.caption === "StarEdge: Xeneon Edge") workspace.activeWindow = w;
        }
    }
}
"""


def keep_above(title, on):
    if not _kde_touch():
        return
    dbus = ("dbus-send", "--session", "--print-reply=literal", "--dest=org.kde.KWin")
    name = f"staredge-above-{os.getpid()}"
    with tempfile.NamedTemporaryFile("w", suffix=".js") as f:
        f.write(ABOVE % (json.dumps(title), json.dumps(bool(on))))
        f.flush()
        n = _run(*dbus, "/Scripting", "org.kde.kwin.Scripting.loadScript",
                 f"string:{f.name}", f"string:{name}").split()[-1]
        try:
            _run(*dbus, f"/Scripting/Script{n}", "org.kde.kwin.Script.run")
        finally:
            _run(*dbus, "/Scripting", "org.kde.kwin.Scripting.unloadScript", f"string:{name}")


def remember_window(title, size, at, edge):
    """On Wayland only the desktop knows where a window is: KDE keeps it with a
    window rule (its "Remember"). `at`: where it goes the first time, and when
    it was last on the Edge (`edge`)."""
    if not _kde_places():
        return
    rule = _place_rule(title)
    if _rule_read(rule, "title") == title:
        try:
            x, y = (int(float(v)) for v in _rule_read(rule, "position").split(","))
            w, h = (int(float(v)) for v in _rule_read(rule, "size").split(","))
        except ValueError:
            return                  # changed by hand: yours
        if edge is None or not edge.contains(x + w // 2, y + h // 2):
            return
    _write_rule(rule, (("Description", f"{title}: remember where the window was"),
                       ("title", title), ("titlematch", "1"),               # exactly
                       ("wmclass", "staredge"), ("wmclassmatch", "2"),      # contains
                       ("position", f"{at[0]},{at[1]}"), ("positionrule", "4"),     # remember
                       ("size", f"{size.width()},{size.height()}"), ("sizerule", "4")))
    time.sleep(0.4)                 # KDE reads its rules 0.2 s later; then show the window


# KDE pairs a touch panel with the screen of the same physical size. The Edge's
# reports another size than its screen, so KDE takes the first screen: touches
# on the Edge land on another monitor until it's told which one they're for.
TOUCH_PANEL = ("27c0", "0859")       # USB id of the Edge's touch panel


def _panel_property(dev, name, value=None):
    """Read (or set, to a string) a property of a KWin input device."""
    head = ("dbus-send", "--session", "--print-reply=literal", "--dest=org.kde.KWin",
            f"/org/kde/KWin/InputDevice/{dev}")
    of = ("string:org.kde.KWin.InputDevice", f"string:{name}")
    if value is not None:
        return _run(*head, "org.freedesktop.DBus.Properties.Set", *of, f"variant:string:{value}")
    out = _run(*head, "org.freedesktop.DBus.Properties.Get", *of).split(None, 1)
    return out[1].strip() if len(out) > 1 else ""       # 'variant       DP-5'


def _touch_panels():
    """KWin's names (event25) for the Edge's touch panel."""
    out = []
    for d in sorted(Path("/sys/class/input").glob("event*")):
        try:
            usb = tuple((d / "device/id" / k).read_text().strip() for k in ("vendor", "product"))
            if usb == TOUCH_PANEL and _panel_property(d.name, "touch").endswith("true"):
                out.append(d.name)
        except (OSError, subprocess.SubprocessError):
            continue
    return out


def _edge_output():
    """The Edge's screen (DP-5), or None."""
    from PySide6.QtGui import QGuiApplication
    from ..bar import touch_edge
    app = QGuiApplication.instance()
    screen = touch_edge(app) if app else None
    return screen.name() if screen else None


def touch_screen():
    """Whether the Edge's touches go to the Edge; None without an Edge."""
    edge, panels = _edge_output(), _touch_panels()
    if not edge or not panels:
        return None
    try:
        return all(_panel_property(d, "outputName") == edge for d in panels)
    except (OSError, subprocess.SubprocessError):
        return None


def can_set_touch():
    """Whether Options can offer which monitor the touches come from."""
    return _kde_touch()


def set_touch_screen(_again=False):
    edge, panels = _edge_output(), _touch_panels()
    if not edge:
        raise RuntimeError("That monitor isn't connected.")
    if not panels:
        raise RuntimeError("The Edge's touch panel isn't connected: check its USB cable.")
    for d in panels:
        _panel_property(d, "outputName", edge)
    if not touch_screen():
        raise RuntimeError("KDE didn't take it: pick the Edge in System Settings > Touchscreen")
    log.info("touch: told KDE the Edge's touch panel belongs to %s", edge)
    return f"Touches on the Edge now go to {edge}."


def _kde_touch():
    """KWin has the touch panel, whichever way our own window is shown."""
    return bool(os.environ.get("WAYLAND_DISPLAY") and shutil.which("dbus-send")
                and "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper())


def claim_touch():
    """At start: touches on the Edge belong to the Edge, wherever StarEdge is
    shown. Only when no screen was set for its panel; one you set is kept."""
    if not _kde_touch() or not _edge_output():
        return
    try:
        if any(not _panel_property(d, "outputName") for d in _touch_panels()):
            set_touch_screen()
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        log.warning("touch: can't tell KDE which screen the Edge's panel is: %s", e)


def fix_touch():
    """Both KDE settings the Edge's touches need, whichever are missing."""
    done = []
    if _kde_touch() and touch_screen() is False:
        done.append(set_touch_screen())
    if _kde_wayland() and not touch_rule():
        done.append(add_touch_rule())
    return "\n\n".join(done) or "Touch is set up already."


def setup_actions():
    """[(button label, fn)] for the control window's Status tab."""
    if (_kde_touch() and touch_screen() is False) or (_kde_wayland() and not touch_rule()):
        return [("Set up touch on the Edge", fix_touch)]
    return []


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
    if _kde_touch():
        ok = touch_screen()
        if ok is not None:
            out.append((ok, "touches on the Edge go to the Edge" if ok else
                        "touches on the Edge go to another monitor (the button below fixes it)"))
    if _kde_wayland():
        ok = touch_rule()
        out.append((ok, "touching the Edge leaves the game focused" if ok else
                    "touching the Edge takes the focus from the game (the button below fixes it)"))
    elif _wayland():
        out.append((False, "touching the Edge may take the focus from the game on this desktop: "
                           "give the pages hotkeys instead"))
    try:
        import Xlib  # noqa: F401
    except ImportError:
        out.append((False, "python-xlib missing: the overlay can't find the game window"))
    return out
