"""Windows 11 (and 10) backend, on ctypes only (no pywin32).

- Hotkeys: RegisterHotKey on a thread of its own with a message loop.
  Windows hands a registered combo to StarEdge and not to the game
  (HOTKEYS_PASS_THROUGH False); a combo another program holds can't be
  registered and is reported (errors). Keys are taken by position on the
  keyboard (US scancodes, turned into the current layout's virtual keys),
  as Star Citizen binds them.
- The game window: found by title ("Star Citizen") with EnumWindows; its
  client area on screen for the overlay, the foreground window for focus,
  ImageGrab for OCR. StarEdge is per-monitor DPI aware (Qt makes it so), so
  these are physical pixels.
- The overlay: a topmost, layered, click-through Qt window, put in place
  with SetWindowPos (physical pixels, whatever the display scaling).
- Starting the game: the RSI Launcher with the telemetry variables in its
  environment; or set them once for your Windows user (setup_actions).
"""
import ctypes
import logging
import os
import re
import struct
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path

from .. import keynames

log = logging.getLogger(__name__)

NAME = "windows"
HOTKEYS_PASS_THROUGH = False

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


# ---- folders -----------------------------------------------------------------
def dirs(app):
    roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return roaming / app, local / app / "state", local / app / "cache"


# ---- the game ------------------------------------------------------------------
RSI = Path("Roberts Space Industries") / "StarCitizen"


def default_game_roots():
    """The default install, then the RSI folder at the top of each drive,
    under Program Files and under Games."""
    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    out = [pf / RSI]
    drives = ctypes.windll.kernel32.GetLogicalDrives()
    for i in range(26):
        if drives & (1 << i):
            d = Path(f"{chr(65 + i)}:\\")
            out += [d / RSI, d / "Program Files" / RSI, d / "Games" / RSI]
    seen, uniq = set(), []
    for p in out:
        if str(p).lower() not in seen:
            seen.add(str(p).lower())
            uniq.append(p)
    return uniq


TH32CS_SNAPPROCESS = 0x2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.OpenProcess.restype = wintypes.HANDLE


def _image_path(pid):
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def find_processes(exe):
    """[(pid, full exe path)] of running processes called exe. For the
    launcher (an Electron app) only the first one started counts as main;
    paths.py picks the lowest pid."""
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap in (None, wintypes.HANDLE(-1).value):
        return []
    out = []
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() == exe.lower():
                out.append((e.th32ProcessID, _image_path(e.th32ProcessID) or e.szExeFile))
            ok = kernel32.Process32NextW(snap, ctypes.byref(e))
    finally:
        kernel32.CloseHandle(snap)
    if exe.lower() == "rsi launcher.exe" and out:
        out = [min(out)]               # Electron helpers share the name
    return out


def process_env(pid):
    """Another process's environment can't be read simply on Windows."""
    return None


# ---- keys ------------------------------------------------------------------------
# By position: US scancodes (set 1), turned into this layout's virtual keys.
_SCAN = {
    **{c: s for c, s in zip("qwertyuiop", range(0x10, 0x1A))},
    **{c: s for c, s in zip("asdfghjkl", range(0x1E, 0x27))},
    **{c: s for c, s in zip("zxcvbnm", range(0x2C, 0x33))},
    **{str(d): 0x02 + (d - 1) % 10 for d in range(1, 10)}, "0": 0x0B,
    "minus": 0x0C, "equal": 0x0D, "lbracket": 0x1A, "rbracket": 0x1B, "semicolon": 0x27,
    "apostrophe": 0x28, "grave": 0x29, "backslash": 0x2B, "comma": 0x33, "period": 0x34,
    "slash": 0x35,
}
_VK = {
    **{f"f{n}": 0x6F + n for n in range(1, 25)},
    **{f"kp{d}": 0x60 + d for d in range(10)},
    "kpplus": 0x6B, "kpminus": 0x6D, "kpmultiply": 0x6A, "kpdivide": 0x6F, "kpdecimal": 0x6E,
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "esc": 0x1B, "backspace": 0x08,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "pgup": 0x21, "pgdn": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "capslock": 0x14,
    "numlock": 0x90, "scrolllock": 0x91, "pause": 0x13, "printscreen": 0x2C, "menu": 0x5D,
}
NOT_ON_WINDOWS = {"kpenter": "Windows gives Num Enter the same key code as Enter"}
MAPVK_VSC_TO_VK = 1


def vk_of(key):
    """The virtual key for a key name on this keyboard layout, or None."""
    if key in _VK:
        return _VK[key]
    sc = _SCAN.get(key)
    if sc is None:
        return None
    return user32.MapVirtualKeyW(sc, MAPVK_VSC_TO_VK) or None


def _vk_names():
    out = {}
    for n in keynames.KEYS:
        vk = vk_of(n)
        if vk and vk not in out:
            out[vk] = n
    return out


MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
_MODBITS = {"ctrl": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "meta": MOD_WIN}
WM_HOTKEY, WM_QUIT, WM_APP = 0x0312, 0x0012, 0x8000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409


class HotkeyListener:
    """Registers the bound combos with Windows and reports their presses.

    RegisterHotKey works from any thread that has a message queue, and the
    messages come to that thread: so one thread owns the registrations and
    runs the loop; set_bindings and stop post it a message."""

    def __init__(self, on_combo):
        self.on_combo = on_combo
        self.combos = set()
        self.status = "not started"
        self.errors = {}
        self._paused = False
        self._ids = {}
        self._tid = None
        self._ready = threading.Event()
        self._thread = None

    def set_bindings(self, combos):
        self.combos = set(combos)
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_APP, 0, 0)

    def pause(self, on):
        self._paused = on

    def start(self):
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(2)

    def stop(self):
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        if self._thread:
            self._thread.join(timeout=2)

    def _register(self):
        for hid in list(self._ids):
            user32.UnregisterHotKey(None, hid)
        self._ids.clear()
        self.errors = {}
        hid = 1
        for combo in sorted(self.combos):
            try:
                mods, key = keynames.parse(combo)
            except keynames.ComboError as e:
                self.errors[combo] = str(e)
                continue
            if key in NOT_ON_WINDOWS:
                self.errors[combo] = NOT_ON_WINDOWS[key]
                continue
            vk = vk_of(key)
            if vk is None:
                self.errors[combo] = "no such key on this keyboard layout"
                continue
            bits = MOD_NOREPEAT
            for m in keynames.generic(mods):
                bits |= _MODBITS[m]
            if user32.RegisterHotKey(None, hid, bits, vk):
                self._ids[hid] = combo
            else:
                err = ctypes.get_last_error()
                self.errors[combo] = ("another program already uses this combo"
                                      if err == ERROR_HOTKEY_ALREADY_REGISTERED
                                      else f"Windows refused it (error {err})")
            hid += 1
        for combo, why in self.errors.items():
            log.warning("hotkey %s: %s", keynames.display(combo), why)
        self.status = (f"{len(self._ids)} hotkey(s) registered with Windows"
                       + (f", {len(self.errors)} not (see the Hotkeys tab)" if self.errors else ""))
        log.info("hotkeys: %s", self.status)

    def _run(self):
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)    # makes the queue
        self._tid = kernel32.GetCurrentThreadId()
        self._register()
        self._ready.set()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                combo = self._ids.get(msg.wParam)
                if combo and not self._paused:
                    try:
                        self.on_combo(combo)
                    except Exception:
                        log.exception("hotkey %s", combo)
            elif msg.message == WM_APP:
                self._register()
        for hid in list(self._ids):
            user32.UnregisterHotKey(None, hid)
        self._ids.clear()


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("size", ctypes.c_byte * 32)]     # as big as MOUSEINPUT
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


class Typist:
    """Types into the window that has the keyboard (SendInput, by key
    position as the game reads them). Only players.py uses it."""
    HOLD_S, GAP_S = 0.02, 0.015
    SCAN = dict({c: 0x10 + i for i, c in enumerate("qwertyuiop")},
                **{c: 0x1E + i for i, c in enumerate("asdfghjkl")},
                **{c: 0x2C + i for i, c in enumerate("zxcvbnm")},
                **{c: 0x02 + i for i, c in enumerate("1234567890")},
                minus=0x0C, space=0x39, enter=0x1C, grave=0x29, shift=0x2A)

    def mods_held(self):
        """Ctrl, Alt, Shift or Win is down."""
        return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x10, 0x11, 0x12, 0x5B, 0x5C))

    def _send(self, name, up):
        i = _INPUT(1)                                    # INPUT_KEYBOARD
        i.u.ki = _KEYBDINPUT(0, self.SCAN[name], 0x8 | (0x2 if up else 0), 0, 0)   # SCANCODE, KEYUP
        if user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(i)) != 1:
            raise OSError("Windows didn't take the key")

    def key(self, name, shift=False):
        import time
        keys = ["shift"] * shift + [name]
        for k in keys:
            self._send(k, False)
            time.sleep(self.HOLD_S)
        for k in reversed(keys):
            self._send(k, True)
            time.sleep(self.GAP_S)

    def text(self, s):
        for ch in s:
            self.key({"_": "minus", " ": "space"}.get(ch, ch), shift=ch == "_")


def combo_from_qt(event):
    """The hotkey a Qt key press means (the control window's recorder), by
    its virtual key, as RegisterHotKey will see it."""
    from PySide6.QtCore import Qt
    name = _vk_names().get(event.nativeVirtualKey())
    if name is None:
        return None
    m = event.modifiers()
    held = [n for n, flag in (("ctrl", Qt.ControlModifier), ("alt", Qt.AltModifier),
                               ("shift", Qt.ShiftModifier), ("meta", Qt.MetaModifier))
            if m & flag]
    return "+".join(held + [name])


def reserved_combos():
    """What Windows and common gaming software take for themselves (the
    GPU overlays only when installed)."""
    return {
        "alt+tab": "Windows: switch windows", "alt+shift+tab": "Windows: switch windows",
        "alt+f4": "Windows: close the window (the game!)", "alt+esc": "Windows: next window",
        "ctrl+esc": "Windows: Start menu", "ctrl+alt+delete": "Windows: security screen",
        "ctrl+shift+esc": "Windows: Task Manager", "printscreen": "Windows 11: Snipping Tool",
        "alt+printscreen": "Windows: screenshot of the window",
        "alt+z": "NVIDIA app overlay (if installed)",
        "alt+f1": "NVIDIA: screenshot (if installed)",
        "alt+f9": "NVIDIA: start / stop recording (if installed)",
        "alt+f10": "NVIDIA: save instant replay (if installed)",
        "alt+r": "NVIDIA performance overlay / AMD Adrenalin overlay (if installed)",
        "ctrl+shift+o": "AMD: metrics overlay (if installed)",
        "ctrl+shift+s": "AMD: screenshot (if installed)",
        "shift+grave": "Discord: overlay lock (if installed)",
        "ctrl+alt+up": "Intel graphics: rotate the screen (older drivers)",
        "ctrl+alt+down": "Intel graphics: rotate the screen (older drivers)",
        "ctrl+alt+left": "Intel graphics: rotate the screen (older drivers)",
        "ctrl+alt+right": "Intel graphics: rotate the screen (older drivers)",
    }


# ---- the game window ---------------------------------------------------------------
class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
TITLE = "Star Citizen"
FIND_EVERY_S = 5.0


class GameWindow:
    def __init__(self, title=TITLE):
        self.title = title
        self._hwnd = None
        self._found_at = -1e9

    def _search(self):
        found = []

        def cb(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value.strip() == self.title:
                    found.append(hwnd)
                    return False
            return True

        user32.EnumWindows(WNDENUMPROC(cb), 0)
        return found[0] if found else None

    def window(self):
        import time
        now = time.monotonic()
        if self._hwnd and not user32.IsWindow(self._hwnd):
            self._hwnd = None
        if self._hwnd is None or now - self._found_at > FIND_EVERY_S:
            self._hwnd = self._search()
            self._found_at = now
        return self._hwnd

    def rect(self):
        """(x, y, w, h) of the game's client area on screen, physical pixels;
        None when it isn't there or is minimised."""
        h = self.window()
        if not h or user32.IsIconic(h):
            return None
        r, p = RECT(), POINT(0, 0)
        if not user32.GetClientRect(h, ctypes.byref(r)) or not user32.ClientToScreen(h, ctypes.byref(p)):
            return None
        w, hh = r.right - r.left, r.bottom - r.top
        return (p.x, p.y, w, hh) if w > 0 and hh > 0 else None

    def size(self):
        r = self.rect()
        return None if r is None else (r[2], r[3])

    def focused(self):
        h = self.window()
        return bool(h) and user32.GetForegroundWindow() == h

    def grab(self, box=None):
        """RGB image of the game's client area, or of `box` (fractions of
        it). Exclusive fullscreen may come back black: use borderless."""
        r = self.rect()
        if r is None:
            return None
        x, y, w, h = r
        x0, y0, x1, y1 = box or (0, 0, 1, 1)
        bbox = (x + int(x0 * w), y + int(y0 * h), x + max(int(x1 * w), int(x0 * w) + 1),
                y + max(int(y1 * h), int(y0 * h) + 1))
        try:
            from PIL import ImageGrab
            return ImageGrab.grab(bbox=bbox, all_screens=True).convert("RGB")
        except Exception as e:
            log.debug("grab failed: %s", e)
            return None


# ---- windows and files ---------------------------------------------------------------
def overlay_qpa():
    return None          # Qt's own Windows plugin


HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x10, 0x40
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]


def place_window(widget, x, y):
    """Top-left at screen pixel (x, y), above everything (the game in
    borderless windowed included), without taking focus."""
    hwnd = int(widget.winId())
    user32.SetWindowPos(hwnd, HWND_TOPMOST, int(x), int(y), 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)


# ---- a bar that keeps the desktop: an AppBar, like the taskbar ------------------------
class APPBARDATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
                ("uCallbackMessage", wintypes.UINT), ("uEdge", wintypes.UINT),
                ("rc", RECT), ("lParam", wintypes.LPARAM)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT),
                ("dwFlags", wintypes.DWORD)]


shell32 = ctypes.WinDLL("shell32", use_last_error=True)
shell32.SHAppBarMessage.argtypes = [wintypes.DWORD, ctypes.POINTER(APPBARDATA)]
shell32.SHAppBarMessage.restype = ctypes.c_size_t
user32.MonitorFromPoint.restype = wintypes.HANDLE
user32.MonitorFromPoint.argtypes = [POINT, wintypes.DWORD]
ABM_NEW, ABM_REMOVE, ABM_QUERYPOS, ABM_SETPOS = 0, 1, 2, 3
ABE = {"left": 0, "top": 1, "right": 2, "bottom": 3}
WM_USER = 0x400


def _monitor_rect(screen):
    """The monitor's rectangle in physical pixels (Win32), found from a
    point inside it."""
    g = screen.geometry()
    k = screen.devicePixelRatio()
    # Qt keeps a screen's top-left in native pixels on Windows; the centre is
    # inside the monitor either way
    pt = POINT(int(g.x() + g.width() * k / 2), int(g.y() + g.height() * k / 2))
    mon = user32.MonitorFromPoint(pt, 2)          # MONITOR_DEFAULTTONEAREST
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    user32.GetMonitorInfoW(mon, ctypes.byref(mi))
    return mi.rcMonitor


def reserve_bar(widget, dock):
    """Register the bar as an AppBar on its side of its monitor: Windows
    keeps maximized windows out of its strip, as for the taskbar."""
    pl = widget.pl
    if pl is None or dock not in ABE:
        return False
    hwnd = int(widget.winId())
    mon = _monitor_rect(pl.screen)
    sg = pl.screen.geometry()
    fx0 = (pl.window.x() - sg.x()) / sg.width()
    fy0 = (pl.window.y() - sg.y()) / sg.height()
    fx1 = fx0 + pl.window.width() / sg.width()
    fy1 = fy0 + pl.window.height() / sg.height()
    mw, mh = mon.right - mon.left, mon.bottom - mon.top
    want = RECT(mon.left + round(fx0 * mw), mon.top + round(fy0 * mh),
                mon.left + round(fx1 * mw), mon.top + round(fy1 * mh))
    abd = APPBARDATA()
    abd.cbSize = ctypes.sizeof(abd)
    abd.hWnd = hwnd
    abd.uCallbackMessage = WM_USER + 0x51
    if not shell32.SHAppBarMessage(ABM_NEW, ctypes.byref(abd)):
        return False
    abd.uEdge = ABE[dock]
    abd.rc = RECT(want.left, want.top, want.right, want.bottom)
    shell32.SHAppBarMessage(ABM_QUERYPOS, ctypes.byref(abd))
    # keep the bar's thickness on its side (the taskbar may have moved it in)
    th_w, th_h = want.right - want.left, want.bottom - want.top
    if dock == "top":
        abd.rc.bottom = abd.rc.top + th_h
    elif dock == "bottom":
        abd.rc.top = abd.rc.bottom - th_h
    elif dock == "left":
        abd.rc.right = abd.rc.left + th_w
    else:
        abd.rc.left = abd.rc.right - th_w
    shell32.SHAppBarMessage(ABM_SETPOS, ctypes.byref(abd))
    r = abd.rc

    def put():
        user32.SetWindowPos(hwnd, HWND_TOPMOST, r.left, r.top, r.right - r.left,
                            r.bottom - r.top, SWP_NOACTIVATE)
    from PySide6.QtCore import QTimer
    QTimer.singleShot(0, put)              # after Qt has shown it
    widget._appbar = abd
    log.info("bar: holds the %s strip of the monitor (%dx%d px)", dock,
             r.right - r.left, r.bottom - r.top)
    return True


def release_bar(widget):
    abd = getattr(widget, "_appbar", None)
    if abd is not None:
        shell32.SHAppBarMessage(ABM_REMOVE, ctypes.byref(abd))
        widget._appbar = None


def find_nerd_font():
    dirs_ = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
             Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"]
    best = None
    for d in dirs_:
        try:
            for f in d.iterdir():
                n = f.name.lower()
                if f.suffix.lower() in (".ttf", ".otf") and "nerd" in n:
                    if "symbols" in n:
                        return str(f)
                    best = best or str(f)
        except OSError:
            continue
    return best


def open_path(path):
    os.startfile(str(path))       # noqa: S606 (a folder or the log file)


# ---- starting the game ---------------------------------------------------------------
DEFAULT_LAUNCHER = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / \
    "Roberts Space Industries" / "RSI Launcher" / "RSI Launcher.exe"


def _launcher(settings):
    return Path(settings.get("launcher_exe") or DEFAULT_LAUNCHER)


def launch_game(settings, env_add):
    """Start the RSI Launcher with the telemetry variables. A launcher that
    already runs would only come to the front, without them."""
    if find_processes("RSI Launcher.exe"):
        raise RuntimeError("The RSI Launcher is already running, without these settings. "
                           "Quit it completely (tray icon > Quit) and press Launch again, "
                           "or use 'Set telemetry variables for my Windows user' once.")
    exe = _launcher(settings)
    if not exe.exists():
        raise FileNotFoundError(f"RSI Launcher not found: {exe} (set it in the options)")
    from ..paths import child_env
    env = child_env(**env_add)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    return subprocess.Popen([str(exe)], cwd=str(exe.parent), env=env, creationflags=flags,
                            close_fds=True)


def _user_env():
    import winreg
    out = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            i = 0
            while True:
                try:
                    name, value, _t = winreg.EnumValue(k, i)
                except OSError:
                    break
                out[name.upper()] = str(value)
                i += 1
    except OSError:
        pass
    return out


def _telemetry_env():
    from ..gamesetup import TELEMETRY_ENV
    return TELEMETRY_ENV


def set_user_env():
    """Set the telemetry variables for this Windows user (HKCU\\Environment),
    so the RSI Launcher has them however it's started."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        for name, value in _telemetry_env().items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
    HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x1A, 0x2
    res = wintypes.DWORD()
    user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment",
                               SMTO_ABORTIFHUNG, 5000, ctypes.byref(res))
    return ("Set " + ", ".join(f"{k}={v}" for k, v in _telemetry_env().items())
            + " for your Windows user.\n\nQuit the RSI Launcher completely (tray icon > Quit) "
              "and start it again: it then always starts with telemetry on.")


def setup_actions():
    return [("Set telemetry variables for my Windows user", set_user_env)]


def launch_notes(settings):
    return [f"Launch Star Citizen starts {_launcher(settings)} with the telemetry variables. "
            "A launcher that already runs keeps its old settings: quit it from its tray icon "
            "first, or set the variables for your Windows user once (button above)."]


def setup_checks(settings):
    env = _user_env()
    want = _telemetry_env()
    ok = all(env.get(k, "").lower() == v.lower() for k, v in want.items())
    out = [(ok, "telemetry variables set for your Windows user" if ok else
            "telemetry variables not set for your Windows user (use Launch, or the button)")]
    out.append((find_nerd_font() is not None,
                "Nerd Font installed (overlay icons)" if find_nerd_font() else
                "no Nerd Font: the overlay shows text without icons (optional)"))
    try:
        ok = touch_screen()
    except OSError as e:
        log.debug("touch: can't tell: %s", e)
        ok = None
    if ok is not None:
        out.append((ok, "touches on the Edge go to the Edge" if ok else
                    "touches on the Edge may go to another monitor (set it under Options > Touch inputs from monitor)"))
    return out


# ---- whether the Edge's pages show where they should --------------------------------
SWP_NOMOVE = 0x2
GA_ROOT = 2
user32.WindowFromPoint.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [POINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]


def check_place(widget, screen, fix=True):
    """What's wrong with a window that should fill `screen` in front of
    everything ("" when nothing is), put right with `fix`."""
    hwnd = int(widget.winId())
    m, r = _monitor_rect(screen), RECT()
    if not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
        return ""
    if (r.left, r.top, r.right, r.bottom) != (m.left, m.top, m.right, m.bottom):
        if fix:
            user32.SetWindowPos(hwnd, HWND_TOPMOST, m.left, m.top, m.right - m.left,
                                m.bottom - m.top, SWP_NOACTIVATE)
        return (f"at {r.left}, {r.top}, {r.right - r.left}x{r.bottom - r.top} instead of "
                f"{m.left}, {m.top}, {m.right - m.left}x{m.bottom - m.top}")
    w, h = m.right - m.left, m.bottom - m.top
    for fx, fy in ((.5, .5), (.2, .5), (.8, .5)):
        top = user32.WindowFromPoint(POINT(m.left + int(w * fx), m.top + int(h * fy)))
        top = user32.GetAncestor(top, GA_ROOT) if top else None
        if not top or top == hwnd:
            continue
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(top), ctypes.byref(pid))
        if pid.value == os.getpid():            # StarEdge's own window
            continue
        if fix:
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        return f"covered by {Path(_image_path(pid.value)).name or 'another program'}"
    return ""


# ---- touches taken by the Edge's window --------------------------------------------------
# A touch that a window leaves to Windows becomes mouse input: the pointer jumps
# to the finger, and Star Citizen, which keeps the focus, turns the view by it.
# One the window takes itself doesn't, as long as it takes all of its messages.
_POINTER = {0x0245: "move", 0x0246: "down", 0x0247: "up",        # WM_POINTERUPDATE, DOWN, UP
            0x0249: "", 0x024a: "", 0x024c: "up"}                # ENTER, LEAVE, CAPTURECHANGED
user32.GetPointerType.argtypes = [wintypes.UINT, ctypes.POINTER(wintypes.DWORD)]
user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
_finger = None                       # the first finger's id: the others do nothing


def touch_event(message):
    """(what, x, y) for a window message (nativeEvent) that is a touch: down,
    move, up or "", in the window's pixels. None for any other message."""
    global _finger
    msg = wintypes.MSG.from_address(int(message))
    what = _POINTER.get(msg.message)
    if what is None:
        return None
    pointer, kind = msg.wParam & 0xffff, wintypes.DWORD()
    if not user32.GetPointerType(pointer, ctypes.byref(kind)) or kind.value != 2:     # PT_TOUCH
        return None
    if what == "down" and msg.wParam & 0x20000000:                                   # the first finger
        _finger = pointer
    elif pointer != _finger or (what == "move" and not msg.wParam & 0x40000):        # not touching
        return "", 0, 0
    elif what == "up":
        _finger = None
    at = POINT(ctypes.c_short(msg.lParam & 0xffff).value, ctypes.c_short(msg.lParam >> 16 & 0xffff).value)
    user32.ScreenToClient(msg.hWnd, ctypes.byref(at))
    return what, at.x, at.y


# ---- touches on the Edge ---------------------------------------------------------------
# Windows sends a USB touch panel's touches to the main monitor until it's told
# which one the panel belongs to. It keeps that here, a value per panel, named
# "20-" and the panel's device path, holding the monitor's; its own wizard
# (MultiDigiMon.exe -touch) writes the same. Reading it is free, writing takes an
# administrator, and it counts from when the panel connects: so it's restarted.
PAIRS = r"SOFTWARE\Microsoft\Wisp\Pen\Digimon"
TOUCH_PANEL = "VID_27C0&PID_0859"          # USB id of the Edge's touch panel
SETUP_COMMAND = "pair-touch"               # StarEdge.exe pair-touch <monitor> <panel>...
_PANEL_PATH = re.compile(r"\\\\\?\\HID#" + TOUCH_PANEL + r"[^\s\"\\/]*#\{[0-9a-f-]+\}(\\\w+)?", re.I)
_MONITOR_PATH = re.compile(r"\\\\\?\\DISPLAY#[^\s\"\\/]+#\{[0-9a-f-]+\}", re.I)


class RAWINPUTDEVICELIST(ctypes.Structure):
    _fields_ = [("hDevice", wintypes.HANDLE), ("dwType", wintypes.DWORD)]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32),
                ("DeviceString", wintypes.WCHAR * 128), ("StateFlags", wintypes.DWORD),
                ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT),
                ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


# its own copies of the libraries: argument types set here stay here
_user, _shell, _kernel = (ctypes.WinDLL(n, use_last_error=True) for n in ("user32", "shell32", "kernel32"))
_user.GetRawInputDeviceList.argtypes = [ctypes.POINTER(RAWINPUTDEVICELIST), ctypes.POINTER(wintypes.UINT),
                                        wintypes.UINT]
_user.GetRawInputDeviceList.restype = wintypes.UINT
_user.GetRawInputDeviceInfoW.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p,
                                         ctypes.POINTER(wintypes.UINT)]
_user.GetRawInputDeviceInfoW.restype = wintypes.UINT
_user.MonitorFromPoint.argtypes, _user.MonitorFromPoint.restype = [POINT, wintypes.DWORD], wintypes.HANDLE
_user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFOEXW)]
_user.EnumDisplayDevicesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DISPLAY_DEVICEW),
                                      wintypes.DWORD]
_shell.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
_kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_kernel.CloseHandle.argtypes = [wintypes.HANDLE]
_ERROR = 0xffffffff


def _raw_devices():
    """[(device path, usage page, usage)] of the input devices that aren't a
    mouse or keyboard."""
    n, size = wintypes.UINT(), ctypes.sizeof(RAWINPUTDEVICELIST)
    _user.GetRawInputDeviceList(None, ctypes.byref(n), size)
    if not n.value:
        return []
    n.value += 8                                 # some more may have come since
    devices = (RAWINPUTDEVICELIST * n.value)()
    got = _user.GetRawInputDeviceList(devices, ctypes.byref(n), size)
    out = []
    for d in devices[:0 if got == _ERROR else got]:
        if d.dwType != 2:                        # RIM_TYPEHID
            continue
        name, n = ctypes.create_unicode_buffer(1024), wintypes.UINT(1024)
        if _user.GetRawInputDeviceInfoW(d.hDevice, 0x20000007, name, ctypes.byref(n)) in (0, _ERROR):
            continue
        # RID_DEVICE_INFO: size, type, then vendor, product, version, usage page and usage
        info, n = (ctypes.c_ubyte * 32)(), wintypes.UINT(32)
        ctypes.cast(info, ctypes.POINTER(wintypes.DWORD))[0] = 32
        page = usage = None
        if _user.GetRawInputDeviceInfoW(d.hDevice, 0x2000000b, info, ctypes.byref(n)) not in (0, _ERROR):
            page, usage = struct.unpack_from("<HH", bytes(info), 20)
        out.append((name.value, page, usage))
    return out


def _touch_panels():
    """The device paths of the Edge's touch panel, as Windows spells them."""
    mine = [d for d in _raw_devices() if TOUCH_PANEL in d[0].upper()]
    touch = [d[0] for d in mine if d[1:] == (0x0d, 0x04)]      # digitizer: touch screen
    return touch or [d[0] for d in mine if d[1] == 0x0d]


def _other_touch():
    """Whether some other touch screen is connected."""
    return any(d[1:] == (0x0d, 0x04) for d in _raw_devices())


def _monitor_path(screen):
    r"""The device path (\\?\DISPLAY#CRXED00#...) of the monitor a Qt screen is."""
    g, k = screen.geometry(), screen.devicePixelRatio()      # (as _monitor_rect)
    info = MONITORINFOEXW(cbSize=ctypes.sizeof(MONITORINFOEXW))
    at = POINT(int(g.x() + g.width() * k / 2), int(g.y() + g.height() * k / 2))
    if not _user.GetMonitorInfoW(_user.MonitorFromPoint(at, 2), ctypes.byref(info)):
        return None
    for n in range(16):
        dev = DISPLAY_DEVICEW(cb=ctypes.sizeof(DISPLAY_DEVICEW))
        if not _user.EnumDisplayDevicesW(info.szDevice, n, ctypes.byref(dev), 1):    # interface names
            break
        if dev.StateFlags & 1 and dev.DeviceID.startswith("\\\\?\\"):
            return dev.DeviceID
    return None


def _edge_monitor():
    from PySide6.QtGui import QGuiApplication
    from ..bar import touch_edge
    app = QGuiApplication.instance()
    screen = touch_edge(app) if app else None
    return _monitor_path(screen) if screen else None


def _paired_with(panel):
    """The monitor Windows has for a touch panel, or None."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, PAIRS) as key:
            value = winreg.QueryValueEx(key, "20-" + panel)[0]
            return value if isinstance(value, str) else None
    except OSError:
        return None


def can_set_touch():
    return True


def touch_screen():
    """Whether the Edge's touches go to the Edge; None: no Edge, or its touch
    panel isn't connected (its USB cable)."""
    monitor, panels = _edge_monitor(), _touch_panels()
    if not monitor or not panels:
        return None
    return all((_paired_with(p) or "").lower() == monitor.lower() for p in panels)


def touch_offer():
    """The Edge's panel when Windows has no screen set for it, for asking
    once; None when one is set, whichever it is (that may be your choice)."""
    if touch_screen() is not False:
        return None
    return " ".join(p for p in _touch_panels() if not _paired_with(p)).lower() or None


def pair_touch(args):
    """StarEdge.exe pair-touch <monitor> <panel>..., as administrator: exit code
    0 done, 3 written but the panel couldn't be restarted, else not done."""
    import winreg
    if len(args) < 2 or not _MONITOR_PATH.fullmatch(args[0]) or not all(_PANEL_PATH.fullmatch(a) for a in args[1:]):
        return 2
    try:
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, PAIRS, 0, winreg.KEY_SET_VALUE) as key:
            for panel in args[1:]:
                winreg.SetValueEx(key, "20-" + panel, 0, winreg.REG_SZ, args[0])
    except OSError:
        return 4
    ok = True
    tool = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "pnputil.exe"
    for panel in args[1:]:
        device = panel[4:panel.rindex("#{")].replace("#", "\\")     # HID\VID_...\7&...&0000
        try:
            done = subprocess.run([str(tool), "/restart-device", device], capture_output=True, timeout=20,
                                  creationflags=0x08000000)         # no console window
            ok = ok and done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
    return 0 if ok else 3


def _as_admin(exe, args, wait_s=90):
    """Run a program as administrator (Windows asks) and wait for it: its exit
    code, or None when you said no."""
    info = SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(SHELLEXECUTEINFOW), fMask=0x40, lpVerb="runas",
                             lpFile=str(exe), lpParameters=subprocess.list2cmdline(args), nShow=1)
    if not _shell.ShellExecuteExW(ctypes.byref(info)):
        e = ctypes.get_last_error()
        if e == 1223:                            # ERROR_CANCELLED
            return None
        raise OSError(e, f"Windows couldn't start {Path(exe).name} (error {e})")
    try:
        end = time.monotonic() + wait_s
        while _kernel.WaitForSingleObject(info.hProcess, 30) == 0x102:      # WAIT_TIMEOUT
            _keep_drawing()
            if time.monotonic() > end:
                raise OSError(f"{Path(exe).name} didn't finish")
        code = wintypes.DWORD()
        _kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return code.value
    finally:
        _kernel.CloseHandle(info.hProcess)


def _keep_drawing():
    try:
        from PySide6.QtCore import QEventLoop
        from PySide6.QtGui import QGuiApplication
    except ImportError:
        return
    if QGuiApplication.instance():
        QGuiApplication.processEvents(QEventLoop.ExcludeUserInputEvents)


_WIZARD = ("StarEdge has nothing left to set for this monitor, so Windows' own touch setup comes next. "
           "It asks on each monitor in turn: press Enter until its text is on the Edge, then tap the "
           "Edge.")


def _wizard():
    """Windows' own touch setup, for a panel StarEdge doesn't know."""
    from PySide6.QtWidgets import QApplication, QMessageBox
    if QMessageBox.information(QApplication.activeWindow(), "Touch inputs", _WIZARD,
                               QMessageBox.Ok | QMessageBox.Cancel) != QMessageBox.Ok:
        return None
    tool = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "MultiDigiMon.exe"
    if _as_admin(tool, ["-touch"], wait_s=600) is None:
        return "Nothing was changed."
    return "Windows' touch setup has finished. Tap the Edge to try it."


def set_touch_screen(again=False):
    """Pair the Edge's touch panel with its monitor (Options, or the question at
    the first start). When that's done already and it's picked `again`, or
    its panel isn't found, Windows' own setup."""
    monitor, panels = _edge_monitor(), _touch_panels()
    if not monitor:
        raise RuntimeError("StarEdge doesn't see that monitor. Pick the Edge's under Options > "
                           "Touch inputs from monitor.")
    if not panels:
        if _other_touch():                       # an Edge with another USB id?
            return _wizard()
        raise RuntimeError("The Edge's touch panel isn't connected. Touch needs its USB connection as well "
                           "as the picture: check the USB cable.")
    if touch_screen():
        if not again:
            return "Touches on the Edge go to that monitor already."
        log.info("touch: paired already, starting Windows' own setup")
        return _wizard()
    from ..app import self_command
    exe, *more = self_command(SETUP_COMMAND, monitor, *panels)
    code = _as_admin(exe, more)
    log.info("touch: pairing %s with %s: %s", panels, monitor, code)
    if code is None:
        return "Nothing was changed: Windows needs your OK to pair the Edge's touch panel with its screen."
    if code not in (0, 3) or not touch_screen():
        raise RuntimeError(f"Windows didn't take it (code {code}).")
    if code == 3:
        return ("The Edge's touch panel is paired with the Edge. Unplug the Edge's USB cable and plug it in "
                "again (or restart Windows) for it to count.")
    # (pnputil can say it restarted a panel that it didn't)
    return ("Touches on the Edge now go to that monitor.\n\nIf they still don't, unplug the Edge's USB cable "
            "and plug it in again, or restart Windows. If that doesn't help, pick the monitor again under "
            "Options > Touch inputs from monitor: that starts Windows' own touch setup.")
