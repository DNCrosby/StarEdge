"""StarEdge's own window over the Edge's pages.

The pages stay on top of everything on their screen, so the control window
would open behind them there. While it's on that screen it stays on top too,
above them; on any other screen it's an ordinary window, so it never lies over
the game. On Wayland a window can't ask for that itself: the platform backend
asks the desktop (keep_above, KDE); elsewhere the window you use comes forward.
"""
import logging
import threading

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication

from . import platform as plat

log = logging.getLogger(__name__)
WAYLAND_MS = 250


class Above(QObject):
    """Keeps `win` above app.edge. Follows it from screen to screen."""

    def __init__(self, win, app):
        super().__init__(win)
        self.win, self.app, self.on = win, app, False
        self.seen = None                     # the window handle whose screen we follow
        self.asker = QTimer(self)            # once per touch, and after the pages are up
        self.asker.setSingleShot(True)
        self.asker.setInterval(WAYLAND_MS)
        self.asker.timeout.connect(lambda: threading.Thread(
            target=self._ask, args=(win.windowTitle(), self.on), daemon=True).start())
        win.installEventFilter(self)
        app.edge_shown = self.lift
        self.check()

    def eventFilter(self, obj, ev):
        if obj is self.win and ev.type() in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.WindowStateChange):
            QTimer.singleShot(0, self.check)
        return False

    def over(self):
        """Whether the window is on the pages' screen."""
        edge, win = self.app.edge, self.win
        if edge is None or edge.windowed or not win.isVisible() or win.isMinimized():
            return False
        if _wayland():                       # it can't know its place
            return win.screen() is not None and win.screen() == edge.screen()
        return win.frameGeometry().intersects(edge.geometry())

    def lift(self):
        """The pages came up or were touched. Again a little later: the system
        may bring them to the front only then."""
        if _wayland():
            self.check(lift=True)
            return
        for ms in (0, 300, 1200):
            QTimer.singleShot(ms, self, lambda: self.check(lift=True))

    def check(self, lift=False):
        """lift: the pages may have just come to the front."""
        handle, on = self.win.windowHandle(), self.over()
        if handle is None:
            return
        if handle is not self.seen:
            self.seen = handle
            handle.screenChanged.connect(lambda _s: self.check())
        if _wayland():
            if on != self.on or (on and lift):
                self.on = on
                if hasattr(plat, "keep_above"):
                    self.asker.start()
            return
        if on != self.on:
            self.on = on
            handle.setFlag(Qt.WindowStaysOnTopHint, on)
            lift = on
        if on and lift and QApplication.activePopupWidget() is None:
            dialog = QApplication.activeModalWidget()
            self.win.raise_()
            if dialog is not None and dialog is not self.win:
                dialog.raise_()

    @staticmethod
    def _ask(title, on):
        try:
            plat.keep_above(title, on)
        except Exception as e:
            log.info("windows: the desktop won't keep StarEdge above the pages: %s", e)


def _wayland():
    return QApplication.platformName().startswith("wayland")
