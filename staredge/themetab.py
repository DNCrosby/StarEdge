"""The control window's Themes tab: how the Edge's instruments look.
"""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QRadioButton,
                               QVBoxLayout, QWidget)

from . import theme


def preview(key):
    """Both altimeters as they look in this theme: the wheels with nothing to
    measure, the gauges at 12,840 and 1,370."""
    from . import edge
    w, h = 620, 560
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(edge.PANEL)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    if key == theme.GAUGES:
        from . import gauges
        gauges.draw_altimeter(p, 160, 165, 128, 12840, "ALTITUDE")
        gauges.draw_altimeter(p, 460, 165, 128, 1370, "RADAR ALT")
        gauges.draw_g_meter(p, 110, 435, 84, 1.0)
        gauges.draw_heading(p, 310, 435, 84, 251.0)
        edge.draw_vsi_dial(p, 510, 435, 84, 12.0)
        p.end()
        return img
    striped = key == theme.TAPES
    for x, label, span, limits, flag in ((70, "ALTITUDE  ASL", edge.BARO_SPAN, edge.BARO_LIMITS, "ALT"),
                                         (370, "RADAR ALTITUDE", edge.RADAR_SPAN, edge.ALT_LIMITS, "RA")):
        r = QRectF(x, 80, edge.ALT_TAPE_W, h - 110)
        edge.text(p, r.center().x(), 36, label, 26, edge.MUTED)
        edge.draw_vtape(p, r, edge.wheel_end(limits, span, striped), span, "l", limits=limits, gyro=True,
                        flag=flag, swing=0.0 if striped else 1.0, striped=striped)
    p.end()
    return img


class ThemeTab(QWidget):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        self.group = QButtonGroup(self)
        row = QHBoxLayout()
        now = theme.current()
        for i, (key, name, what) in enumerate(theme.THEMES):
            box = QGroupBox()
            v = QVBoxLayout(box)
            pick = QRadioButton(name)
            pick.setStyleSheet("font-weight: 600;")
            pick.setChecked(key == now)
            self.group.addButton(pick, i)
            pic = QLabel()
            pic.setPixmap(QPixmap.fromImage(preview(key).scaledToWidth(285, Qt.SmoothTransformation)))
            pic.mousePressEvent = lambda _ev, b=pick: b.click()
            text = QLabel(what)
            text.setWordWrap(True)
            for w in (pick, pic, text):
                v.addWidget(w)
            v.addStretch(1)
            row.addWidget(box, 1)
        self.group.idClicked.connect(self._pick)
        lay.addWidget(QLabel("How the instruments on the Edge look. A pick shows at once."))
        lay.addLayout(row)
        lay.addStretch(1)

    def _pick(self, i):
        try:
            theme.save(theme.KEYS[i])
        except OSError as e:
            QMessageBox.warning(self, "Themes", f"Couldn't save: {e}")
            self.group.button(theme.KEYS.index(theme.current())).setChecked(True)
