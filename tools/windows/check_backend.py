"""Try the Windows backend for real: python tools\\windows\\check_backend.py

A stand-in window called "Star Citizen" is found, measured and captured, the
overlay's kind of window is put over it, and hotkeys are registered and
pressed (with made-up key presses). Exit code 1 when something is wrong.
"""
import ctypes
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from PySide6.QtCore import Qt                                  # noqa: E402
from PySide6.QtGui import QColor, QPalette                     # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget            # noqa: E402

from staredge.platform import windows as w                     # noqa: E402

qapp = QApplication([])
user32 = ctypes.windll.user32
bad = []


def pump(s):
    end = time.time() + s
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)


def check(name, got, ok):
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {got}", flush=True)
    if not ok:
        bad.append(name)


def press(*vks):
    for v in vks:
        user32.keybd_event(v, user32.MapVirtualKeyW(v, 0), 0, 0)
    for v in reversed(vks):
        user32.keybd_event(v, user32.MapVirtualKeyW(v, 0), 2, 0)
    pump(0.4)


print(sys.getwindowsversion(), "screen", qapp.primaryScreen().geometry(),
      "scale", qapp.primaryScreen().devicePixelRatio())
game = QWidget()
game.setWindowTitle("Star Citizen")
game.setGeometry(100, 100, 600, 400)
pal = QPalette()
pal.setColor(QPalette.Window, QColor(200, 30, 60))
game.setPalette(pal)
game.show()
game.activateWindow()
pump(1.5)
gw = w.GameWindow()
k = game.devicePixelRatio()
rect = gw.rect()
check("game window", rect, rect is not None and rect[2:] == (round(600 * k), round(400 * k)))
img = gw.grab()
px = img and img.getpixel((img.width // 2, img.height // 2))
check("screen capture", px, px == (200, 30, 60))

over = QWidget(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
               | Qt.WindowTransparentForInput)
over.setAttribute(Qt.WA_TranslucentBackground)
over.setAttribute(Qt.WA_ShowWithoutActivating)
over.resize(200, 100)
over.show()
w.place_window(over, 320, 160)
pump(0.5)
r = w.RECT()
user32.GetWindowRect(int(over.winId()), ctypes.byref(r))
style = user32.GetWindowLongW(int(over.winId()), -20)
check("overlay place", (r.left, r.top), (r.left, r.top) == (320, 160))
check("overlay layered, click-through, topmost", hex(style & 0xFFFFFFFF),
      all(style & bit for bit in (0x80000, 0x20, 0x8)))

fired = []
keys = w.HotkeyListener(fired.append)
keys.set_bindings({"ctrl+alt+6", "ctrl+alt+f8"})
keys.start()
pump(0.3)
check("hotkeys registered", keys.status, not keys.errors)
press(0x11, 0x12, 0x36)
press(0x11, 0x12, 0x77)
check("hotkeys fire", fired, fired == ["ctrl+alt+6", "ctrl+alt+f8"])
other = w.HotkeyListener(fired.append)
other.set_bindings({"ctrl+alt+6"})
other.start()
pump(0.3)
check("a taken hotkey is reported", other.errors, bool(other.errors))
other.stop()
keys.stop()

# pairing a made-up touch panel (needs an administrator, as GitHub's runners are)
import winreg                                                  # noqa: E402
panel = r"\\?\HID#VID_27C0&PID_0859#7&0&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"
monitor = w._monitor_path(qapp.primaryScreen())
check("raw input devices", len(w._raw_devices()), True)
check("monitor path", monitor, bool(monitor) and bool(w._MONITOR_PATH.fullmatch(monitor)))
if monitor and ctypes.windll.shell32.IsUserAnAdmin():
    code = w.pair_touch([monitor, panel])
    check("touch panel paired", (code, w._paired_with(panel)), code == 3 and w._paired_with(panel) == monitor)
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, w.PAIRS, 0, winreg.KEY_SET_VALUE) as key:
        winreg.DeleteValue(key, "20-" + panel)

print("all good" if not bad else f"wrong: {', '.join(bad)}")
sys.exit(1 if bad else 0)
