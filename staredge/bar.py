"""Where the Edge's pages go: the Xeneon Edge, or a bar on any monitor.

Settings (settings.py):

    display         auto     the Xeneon Edge when it's connected, else nothing
                             (the overlay and hotkeys still work)
                    <name>   a bar on that monitor (QScreen name, e.g. DP-2 or
                             \\\\.\\DISPLAY2)
                    window   an ordinary window (no Edge, or to try it)
                    off      nothing
    bar_rotation    auto (0 on a landscape screen, 90 on a portrait one), 0,
                    90, 180, 270: degrees clockwise
    bar_dock        top, bottom or center for a level bar; left, right or
                    center for a standing one (90 / 270); either in a corner:
                    top-left, top-right, bottom-left, bottom-right
    bar_size        how much of the monitor's width (height, standing) it
                    takes: 100, 75, 50, 33 or 25 (%); auto: all of it, or half
                    where all of it would leave no room (a 32:9 monitor)
    bar_background  black    the rest of that monitor blacked out
                    desktop  only the bar; the rest stays for other windows
                             (on Windows the bar reserves its strip, like the
                             taskbar)

The bar keeps the Edge's shape (2560 x 720, 32:9). On the Edge itself it
fills the screen. Only a bar along a whole side reserves its strip; a smaller
one lies on top of what's there.
"""
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRect, QRectF
from PySide6.QtGui import QTransform

W, H = 2560, 720
DOCKS = ("bottom", "top", "center", "left", "right",
         "top-left", "top-right", "bottom-left", "bottom-right")
SIZES = ("auto", "100", "75", "50", "33", "25")
ROTATIONS = ("auto", "0", "90", "180", "270")
BACKGROUNDS = ("black", "desktop")


@dataclass
class Placement:
    screen: object          # QScreen
    window: QRect           # the window, in screen coordinates (logical px)
    bar: QRectF             # the bar within the window, unturned size (L x T) at its place
    rotation: int           # 0 / 90 / 180 / 270
    background: str         # black / desktop
    edge: bool              # the Xeneon Edge itself
    dock: str               # where it actually went
    whole: bool = True      # it runs along that whole side

    @property
    def reserves(self):
        """Whether it keeps other windows out of its strip."""
        return self.whole and self.dock in ("top", "bottom", "left", "right")

    @property
    def length(self):
        return self.bar.width() if self.rotation in (0, 180) else self.bar.height()

    @property
    def thickness(self):
        return self.bar.height() if self.rotation in (0, 180) else self.bar.width()

    def transform(self):
        """Window coordinates <- the bar's own (0..length, 0..thickness)."""
        t = QTransform()
        c = self.bar.center()
        t.translate(c.x(), c.y())
        t.rotate(self.rotation)
        t.translate(-self.length / 2, -self.thickness / 2)
        return t

    def to_bar(self, x, y):
        """A window point (a touch) in the bar's own coordinates."""
        inv, ok = self.transform().inverted()
        p = inv.map(QPointF(x, y))
        return p.x(), p.y()


def rotation_for(screen, setting):
    if setting in (None, "", "auto"):
        g = screen.geometry()
        return 0 if g.width() >= g.height() else 90
    return int(setting) % 360


def place(screen, rotation, dock, background, edge=False, size="100"):
    """The Placement of a bar on `screen`."""
    g = screen.geometry()
    sw, sh = g.width(), g.height()
    vertical = rotation in (90, 270)
    room_l, room_t = (sh, sw) if vertical else (sw, sh)
    length = room_l
    thick = length * H / W
    if thick > room_t:                  # a very wide screen: the bar fits its height
        thick = room_t
        length = thick * W / H
    full = length
    if edge:
        dock = "center"
    else:
        if size == "auto":
            size = "50" if thick > room_t * 0.6 else "100"
        length, thick = length * int(size) / 100, thick * int(size) / 100
    if "-" in dock:                     # a corner, level or standing
        bw, bh = (thick, length) if vertical else (length, thick)
        x = 0 if dock.endswith("left") else sw - bw
        y = 0 if dock.startswith("top") else sh - bh
    elif vertical:
        dock = dock if dock in ("left", "right", "center") else "center"
        bw, bh = thick, length
        x = {"left": 0, "right": sw - bw}.get(dock, (sw - bw) / 2)
        y = (sh - bh) / 2
    else:
        dock = dock if dock in ("top", "bottom", "center") else "center"
        bw, bh = length, thick
        x = (sw - bw) / 2
        y = {"top": 0, "bottom": sh - bh}.get(dock, (sh - bh) / 2)
    if background == "desktop" and not edge:
        win = QRect(g.x() + int(round(x)), g.y() + int(round(y)), int(round(bw)), int(round(bh)))
        bar = QRectF(0, 0, win.width(), win.height())
    else:
        win = QRect(g)
        bar = QRectF(x, y, bw, bh)
    return Placement(screen, win, bar, rotation, background, edge, dock,
                     length >= room_l - 1 and full == length)


def find_edge(app):
    from .edge import find_screen
    return find_screen(app)


touch_from = "auto"          # settings' "touch_from" (app.py, control.py)


def touch_edge(app):
    """The screen the touch panel belongs to: the one picked under Options, else
    the Edge, else the one its pages were put on by hand."""
    from . import winplace
    if touch_from != "auto":
        return screen_named(app, touch_from)
    sc = find_edge(app)
    if sc is None and winplace.pages:
        sc = next((s for s in app.screens() if s.name() == winplace.pages[0]), None)
    return sc


def is_edge(app, sc, size="auto"):
    """The Edge itself, picked by hand: filled as when it's found, unless a
    size was chosen for it."""
    return size == "auto" and sc is not None and sc == find_edge(app)


def screen_named(app, name):
    for sc in app.screens():
        if sc.name() == name:
            return sc
    lname = name.lower()
    for sc in app.screens():
        if lname in f"{sc.manufacturer()} {sc.model()}".lower():
            return sc
    return None


def resolve(app, settings):
    """(Placement or None, 'window' for a plain window, note for the log and
    the Status tab)."""
    d = (settings.get("display") or "auto").strip()
    rot_setting = settings.get("bar_rotation", "auto")
    if d == "off":
        return None, None, "off: the overlay and hotkeys only"
    if d == "window":
        return None, "window", "in a window"
    if d == "auto":
        sc = find_edge(app)
        if sc is None:
            from .monitors import describe
            return None, None, (f"no Xeneon Edge among the monitors ({describe(app.screens())}): the "
                                "overlay and hotkeys only. It shows by itself once the Edge is "
                                "connected; or pick a monitor under Options to use one as a bar")
        p = place(sc, rotation_for(sc, rot_setting), "center", "black", edge=True)
        return p, None, f"Xeneon Edge on {sc.name()} ({sc.model() or '?'}), turned {p.rotation}°"
    sc = screen_named(app, d)
    if sc is None:
        return None, None, (f"monitor {d} isn't connected: the overlay and hotkeys only")
    if is_edge(app, sc, settings.get("bar_size", "auto")):
        p = place(sc, rotation_for(sc, rot_setting), "center", "black", edge=True)
        return p, None, f"Xeneon Edge on {sc.name()} ({sc.model() or '?'}), picked by hand, turned {p.rotation}°"
    p = place(sc, rotation_for(sc, rot_setting), settings.get("bar_dock", "bottom"),
              settings.get("bar_background", "black"), size=settings.get("bar_size", "auto"))
    return p, None, (f"bar on {sc.name()} ({sc.model() or '?'}): {int(p.length)}x"
                     f"{int(p.thickness)}, {p.dock}, turned {p.rotation}°, "
                     f"{'rest blacked out' if p.background == 'black' else 'desktop kept'}")
