"""The control window's Edge tab: the Edge's pages, live, to click.

The page the Edge shows, with its buttons; what you click here shows on the Edge
and the other way round. It works with the Edge switched off or without one.
"""
from PySide6.QtCore import QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from . import edge as edgemod

FPS = 12


class Canvas(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.own = app.make_view()
        self.hits, self.row = [], None
        self.view = None
        pol = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setSizePolicy(pol)
        self.setMinimumSize(480, 135)

    def current(self):
        """The Edge's own view while it's up, else ours."""
        if self.app.edge is not None:
            return self.app.edge.view
        return self.own

    def tick(self):
        v = self.current()
        if v is self.own:
            v.update(self.app.state.snapshot())
        self.update()

    def paintEvent(self, _ev):
        v = self.view = self.current()
        if v.s is None:
            return
        kept = v.hits, v.fleet_row, v.screens, v.rail       # the Edge's own, if it's its view
        v.rail = "left"
        p = QPainter(self)
        try:
            edgemod.paint(p, self.width(), self.height(), v)
            self.hits, self.row = v.hits, v.fleet_row
        finally:
            p.end()
            v.hits, v.fleet_row, v.screens, v.rail = kept

    def _with_hits(self, fn):
        v = self.view
        if v is None:
            return
        kept = v.hits, v.fleet_row
        v.hits, v.fleet_row = self.hits, self.row
        try:
            fn(v)
        finally:
            v.hits, v.fleet_row = kept
        self.tick()

    def _at(self, ev):
        return edgemod.to_design(self.width(), self.height(), ev.position().x(), ev.position().y())

    def mousePressEvent(self, ev):
        x, y = self._at(ev)
        self._with_hits(lambda v: v.press(x, y))

    def mouseMoveEvent(self, ev):
        x = self._at(ev)[0]
        self._with_hits(lambda v: v.drag(x))

    def mouseReleaseEvent(self, _ev):
        self._with_hits(lambda v: v.release())


class EdgeTab(QWidget):
    def __init__(self, app):
        super().__init__()
        lay = QVBoxLayout(self)
        self.page = Canvas(app)
        lay.addWidget(self.page, 1)
        note = QLabel("The Edge's pages, live: click them here or touch them there.")
        note.setEnabled(False)
        lay.addWidget(note)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000 // FPS)

    def tick(self):
        if self.isVisible() and not self.window().isMinimized():
            self.page.tick()
