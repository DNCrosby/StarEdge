"""The control window's Stream Decks tab."""
from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QSlider, QVBoxLayout, QWidget)

from .. import platform as plat

GAP = 10                # between keys in the picture


def _qimage(pic):
    pic = pic.convert("RGB")
    return QImage(pic.tobytes(), pic.width, pic.height, 3 * pic.width, QImage.Format_RGB888).copy()


class Picture(QWidget):
    """What the decks show now: the XL, and the + with its touch strip."""

    def __init__(self, decks):
        super().__init__()
        self.decks, self.seen, self.scaled = decks, {}, {}
        self.setMinimumHeight(60)

    def sizeHint(self):
        return QSize(900, 360)

    def look(self):
        c = self.decks.controller
        now = dict(c.images) if c is not None else {}
        if any(self.seen.get(k) is not v for k, v in now.items()) or len(now) != len(self.seen):
            self.scaled = {k: self.scaled[k] if self.seen.get(k) is v else _qimage(v)
                           for k, v in now.items()}
            self.seen = now
            self.setMinimumHeight(300 if now else 60)
            self.update()

    def _grid(self, p, kind, cols, x, y, size):
        for (_, i), img in [(k, v) for k, v in self.scaled.items() if k[0] == kind]:
            p.drawImage(self._at(x + (i % cols) * (size + GAP), y + (i // cols) * (size + GAP),
                                 size, size), img)

    @staticmethod
    def _at(x, y, w, h):
        return QRectF(x, y, w, h)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if not self.scaled:
            p.setPen(self.palette().placeholderText().color())
            p.drawText(self.rect(), Qt.AlignCenter, "Nothing on the decks now")
            return
        kinds = {k[0] for k in self.scaled if k != "strip"}
        cols = 8 * ("xl" in kinds) + 4 * ("plus" in kinds)
        size = min(96.0, (self.width() - GAP * (cols + 3)) / cols, (self.height() - 5 * GAP) / 4)
        x = float(GAP)
        if "xl" in kinds:
            self._grid(p, "xl", 8, x, GAP, size)
            x += 8 * (size + GAP) + 2 * GAP
        if "plus" in kinds:
            self._grid(p, "plus", 4, x, GAP, size)
            strip = self.scaled.get("strip")
            if strip is not None:
                w = 4 * size + 3 * GAP
                p.drawImage(self._at(x, 2 * (size + GAP) + GAP, w, w * strip.height() / strip.width()), strip)


class DeckTab(QWidget):
    """keep(key, value) saves one setting; everything here works at once."""

    def __init__(self, app, keep):
        super().__init__()
        self.app, self.keep = app, keep
        s = app.settings
        lay = QVBoxLayout(self)

        box = QGroupBox("Stream Decks")
        form = QFormLayout(box)
        self.on = QCheckBox("Use the Stream Decks")
        self.on.setToolTip("A Stream Deck XL and a Stream Deck +, or one of them. Their pages follow the game.")
        self.on.setChecked(s["decks"])
        self.on.clicked.connect(self._switch)
        form.addRow(self.on)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow("Now", self.status)
        row = QHBoxLayout()
        self.brightness = QSlider(Qt.Horizontal)
        self.brightness.setRange(5, 100)
        self.brightness.setPageStep(10)
        self.brightness.setMinimumWidth(260)
        self.brightness.setValue(s["deck_brightness"])
        self.percent = QLabel(f"{self.brightness.value()}%")
        self.percent.setMinimumWidth(48)
        self.rest = QTimer(self)                 # saved once the slider rests
        self.rest.setSingleShot(True)
        self.rest.setInterval(300)
        self.rest.timeout.connect(self._save_brightness)
        self.brightness.valueChanged.connect(self._bright)
        row.addWidget(self.brightness, 1)
        row.addWidget(self.percent)
        form.addRow("Brightness", row)
        self.side = QComboBox()
        self.side.addItem("On the left", "left")
        self.side.addItem("On the right", "right")
        self.side.setToolTip("The Stream Deck XL's four red keys, which pick what the Edge shows")
        self.side.setCurrentIndex(self.side.findData(s["deck_side"]))
        self.side.activated.connect(
            lambda _i: self._set("deck_side", self.side.currentData(), app.decks.set_side))
        form.addRow("Edge page keys on the XL", self.side)
        lay.addWidget(box)

        box = QGroupBox("Keys to the game")
        inner = QVBoxLayout(box)
        self.keys = QCheckBox("Send the decks' keys to the game")
        self.keys.setToolTip("Off: the decks show everything, and the keys that press something in the "
                             "game do nothing. Pages, panels and the Edge still work.")
        self.keys.setChecked(s["deck_keys"])
        self.keys.clicked.connect(lambda on: self._set("deck_keys", on, app.decks.set_keys))
        self.accept = QCheckBox("Accept contracts your party shares, by itself")
        self.accept.setToolTip("When Game.log shows a contract shared with you, StarEdge presses [ until "
                               "it's accepted, for at most 10 seconds.")
        self.accept.setChecked(s["deck_autoaccept"])
        self.accept.clicked.connect(
            lambda on: self._set("deck_autoaccept", on, app.decks.running and app.decks.set_autoaccept))
        inner.addWidget(self.keys)
        inner.addWidget(self.accept)
        note = QLabel("The game takes some actions straight from StarEdge; the rest are key presses, which "
                      "go to whatever window has the keyboard, as if you typed them. Accepting shared "
                      "contracts is the only thing pressed without you touching a deck, apart from the "
                      "auto ping you switch on yourself.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #8b949e;")
        inner.addWidget(note)
        row = QHBoxLayout()
        binds = QPushButton("Bind the shield faces in Star Citizen…")
        binds.setToolTip("The game has no keys for its shield faces; the decks' SHIELDS page needs them.")
        binds.clicked.connect(self._bind)
        ships = QPushButton("Open the ship pictures")
        ships.setToolTip("The pictures behind the keys, one per ship; put your own there to use it.")
        ships.clicked.connect(self._ships)
        row.addWidget(binds)
        row.addWidget(ships)
        row.addStretch(1)
        inner.addLayout(row)
        lay.addWidget(box)

        box = QGroupBox("What they show")
        inner = QVBoxLayout(box)
        self.picture = Picture(app.decks)
        inner.addWidget(self.picture)
        lay.addWidget(box, 1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.timer.start(500)
        self._refresh()

    def _set(self, key, value, then):
        self.keep(key, value)
        if then:
            then()
        self._refresh()

    def _switch(self, on):
        self._set("decks", on, self.app.decks.start if on else self.app.decks.stop)

    def _bright(self, pct):
        self.percent.setText(f"{pct}%")
        self.app.settings["deck_brightness"] = pct
        self.app.decks.set_brightness()
        self.rest.start()

    def _save_brightness(self):
        self.keep("deck_brightness", self.brightness.value())

    def flush(self):
        """Save a change that was only just made, without waiting for the timer."""
        if self.rest.isActive():
            self.rest.stop()
            self._save_brightness()

    def _refresh(self):
        d = self.app.decks
        text = d.status
        if d.problem:
            text += f". Keys can't be sent: {d.problem}"
        elif d.running and self.app.args.demo:
            text += ". Demo: keys aren't sent"
        self.status.setText(text)
        self.accept.setEnabled(self.keys.isChecked())
        if self.isVisible():
            self.picture.look()

    def _ships(self):
        from .backdrop import SHIPS_DIR
        SHIPS_DIR.mkdir(parents=True, exist_ok=True)
        plat.open_path(SHIPS_DIR)

    def _bind(self):
        from . import shieldbinds
        title, ch = "Shield faces", self.app.channel()
        try:
            want = shieldbinds.missing(ch)
            if not want:
                QMessageBox.information(self, title, f"They're bound already in {ch}.")
                return
            text = "\n".join(f"{action}: {(old or 'no key').removeprefix('kb1_')} → {new.removeprefix('kb1_')}"
                             for action, old, new in want)
            if QMessageBox.question(self, title, f"Bind these in {ch}? A copy of your keybindings is kept, "
                                    f"and the game must be closed.\n\n{text}") != QMessageBox.Yes:
                return
            backup = shieldbinds.bind(ch)
        except Exception as e:
            QMessageBox.warning(self, title, str(e))
            return
        QMessageBox.information(self, title, f"Done. The old keybindings are in {backup}.")
