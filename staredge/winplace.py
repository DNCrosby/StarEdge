"""Where StarEdge's ordinary windows were, kept for the next start.

Saved whenever a window has moved (track(), once a second), not only on
closing, so a crash loses nothing. On Wayland a program can't see or choose
where its windows are: there the size is kept here, and the platform backend
asks the desktop to remember the place (remember_window before it's shown,
save_window while it's open).

A window never comes back under the Edge's own pages, on the Edge or on another
monitor, when there's another one to put it on.
"""
import base64
import json
import logging
import os
import time

from . import platform as plat
from .paths import STATE_DIR

log = logging.getLogger(__name__)
FILE = STATE_DIR / "windows.json"
pages = None            # (screen name, rectangle) of the Edge's pages while they show (app.py)
ASK_S = 30              # Wayland: ask the desktop where a window is this often, and on closing


def _load():
    try:
        data = json.loads(FILE.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def home(app, size):
    """(x, y) that centres a window of this size on the main monitor (not the
    one with the pages), and the rectangle to keep clear of, or None."""
    from .bar import find_edge
    edge = find_edge(app)
    taken = edge.geometry() if edge is not None else None
    if pages is not None:
        edge = next((s for s in app.screens() if s.name() == pages[0]), edge)
        taken = pages[1]
    screens = [s for s in app.screens() if s is not edge] or app.screens()
    main = app.primaryScreen()
    if main not in screens:
        main = max(screens, key=lambda s: s.geometry().width() * s.geometry().height())
    g = main.availableGeometry()
    at = (g.x() + max(0, (g.width() - size.width()) // 2),
          g.y() + max(0, (g.height() - size.height()) // 2))
    return at, taken if len(app.screens()) > 1 else None


def restore(win, name, app):
    """Put the window where it was. Call it before show()."""
    known = False
    try:
        known = win.restoreGeometry(base64.b64decode(_load().get(name, "")))
    except (TypeError, ValueError):
        pass
    at, edge = home(app, win.size())
    if edge is not None and (not known or edge.contains(win.geometry().center())):
        win.move(*at)
    if hasattr(plat, "remember_window"):
        try:
            plat.remember_window(win.windowTitle(), win.size(), at, edge)
        except Exception as e:
            log.warning("windows: the desktop won't remember where they are: %s", e)
    win._placed, win._asked = bytes(win.saveGeometry()), time.monotonic()


def track(win, name, closing=False):
    """Save where the window is, if that changed."""
    if not win.isVisible() or win.isMinimized():
        return
    if hasattr(plat, "save_window") and (closing or time.monotonic() - win._asked > ASK_S):
        win._asked = time.monotonic()
        try:
            plat.save_window(win.windowTitle())
        except Exception as e:
            log.warning("windows: can't ask the desktop where they are: %s", e)
    now = bytes(win.saveGeometry())
    if now == getattr(win, "_placed", None):
        return
    win._placed = now
    data = _load()
    data[name] = base64.b64encode(now).decode()
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        os.replace(tmp, FILE)
    except OSError as e:
        log.warning("windows: can't save where they are: %s", e)
