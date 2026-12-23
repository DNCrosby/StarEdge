"""The control window's Sounds tab: the click for touches and hotkeys."""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSlider, QVBoxLayout, QWidget)

from . import sound


class SoundTab(QWidget):
    """keep(key, value) saves one setting; everything here works at once."""

    def __init__(self, settings, keep):
        super().__init__()
        self.values, self.keep = settings, keep
        lay = QVBoxLayout(self)

        box = QGroupBox("Play a click")
        inner = QVBoxLayout(box)
        self.touch = QCheckBox("When you touch a button on the secondary monitor")
        self.hotkeys = QCheckBox("When StarEdge recognizes one of its hotkeys")
        for cb, key in ((self.touch, "sound_touch"), (self.hotkeys, "sound_hotkeys")):
            cb.setChecked(settings[key])
            cb.clicked.connect(lambda on, key=key: self._set(key, on))
            inner.addWidget(cb)
        lay.addWidget(box)

        box = QGroupBox("Volume")
        row = QHBoxLayout(box)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setPageStep(10)
        self.volume.setMinimumWidth(260)
        self.volume.setValue(settings["sound_volume"])
        self.percent = QLabel(f"{self.volume.value()}%")
        self.percent.setMinimumWidth(48)
        self.volume.valueChanged.connect(self._volume)
        test = QPushButton("Test")
        test.clicked.connect(lambda: self._play())
        row.addWidget(self.volume, 1)
        row.addWidget(self.percent)
        row.addWidget(test)
        lay.addWidget(box)

        box = QGroupBox("Sound")
        inner = QVBoxLayout(box)
        row = QHBoxLayout()
        self.file = QLineEdit()
        self.file.setReadOnly(True)
        self.file.setPlaceholderText("StarEdge's own click")
        self.file.setText(settings["sound_file"])
        pick = QPushButton("Choose a file…")
        pick.clicked.connect(self._pick)
        self.default = QPushButton("Default sound")
        self.default.clicked.connect(lambda: self._use(""))
        row.addWidget(self.file, 1)
        row.addWidget(pick)
        row.addWidget(self.default)
        inner.addLayout(row)
        note = QLabel(f"WAV, MP3, OGG or FLAC. Short sounds work best: only the first {sound.MAX_S} seconds "
                      "play. The file is used where it is, so keep it there.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        inner.addWidget(note)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.problem.setTextFormat(Qt.PlainText)
        self.problem.setStyleSheet("color: #d29922;")
        inner.addWidget(self.problem)
        lay.addWidget(box)
        lay.addStretch(1)

        self.rest = QTimer(self)                 # saved, and heard, once the slider rests
        self.rest.setSingleShot(True)
        self.rest.setInterval(300)
        self.rest.timeout.connect(self._volume_set)
        self.look = QTimer(self)
        self.look.timeout.connect(self.refresh)
        self.look.start(500)
        self.refresh()

    def _set(self, key, value):
        self.keep(key, value)                    # into self.values too
        sound.configure(self.values)

    def _play(self):
        self.flush()
        sound.play()

    def _volume(self, pct):
        self.percent.setText(f"{pct}%")
        self.rest.start()

    def _volume_set(self):
        self._set("sound_volume", self.volume.value())
        sound.play()

    def flush(self):
        """Save a volume that was only just set, without waiting for the timer."""
        if self.rest.isActive():
            self.rest.stop()
            self._set("sound_volume", self.volume.value())

    def _pick(self):
        at = self.values["sound_file"]
        name, _ = QFileDialog.getOpenFileName(self, "The sound to play", str(Path(at).parent) if at
                                              else str(Path.home()), f"Sounds ({sound.TYPES})")
        if name:
            self._use(name)

    def _use(self, name):
        self.file.setText(name)
        self._set("sound_file", name)
        sound.play()
        self.refresh()

    def refresh(self):
        self.default.setEnabled(bool(self.values["sound_file"]))
        self.problem.setText(f"⚠ {sound.error[0].upper()}{sound.error[1:]}." if sound.error else "")
        self.problem.setVisible(bool(sound.error))
