"""The control window's About tab: the version, links, and getting a newer one."""
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QGroupBox, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QTextBrowser, QVBoxLayout, QWidget)

from . import __version__, update
from .paths import child_env

HERE = Path(__file__).resolve().parent
GET = {"setup": "Download and install", "zip": "Download", "git": "Update (git pull)",
       "source": "Open the release page"}


class AboutTab(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.up = update.Updater()
        self._notes = None
        lay = QVBoxLayout(self)

        row = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(QPixmap(str(HERE / "icon.png")).scaled(
            72, 72, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        row.addWidget(icon)
        about = QLabel(
            f"<p style='font-size:18pt; margin:0'><b>StarEdge</b> {__version__}</p>"
            "<p style='margin:4px 0'>Star Citizen telemetry on the Corsair Xeneon Edge or any monitor, "
            "with panels over the game.</p>"
            f"<p style='margin:0'><a href='{update.PAGE}'>Project page</a> &nbsp;·&nbsp; "
            f"<a href='{update.PAGE}/releases'>All versions</a> &nbsp;·&nbsp; "
            f"<a href='{update.PAGE}/issues'>Report a problem</a></p>")
        about.setWordWrap(True)
        about.linkActivated.connect(self._open)
        row.addWidget(about, 1)
        lay.addLayout(row)

        box = QGroupBox("Latest version")
        inner = QVBoxLayout(box)
        how = QLabel(f"Installed: {update.installed()}")
        how.setTextInteractionFlags(Qt.TextSelectableByMouse)
        inner.addWidget(how)
        row = QHBoxLayout()
        self.check_btn = QPushButton("Check for a new version")
        self.check_btn.clicked.connect(self._check)
        self.get_btn = QPushButton(GET[self.up.how])
        self.get_btn.clicked.connect(self._get)
        self.text = QLabel("StarEdge only looks when you press this.")
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.PlainText)
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(self.check_btn)
        row.addWidget(self.get_btn)
        row.addWidget(self.text, 1)
        inner.addLayout(row)
        self.bar = QProgressBar()
        inner.addWidget(self.bar)
        self.notes = QTextBrowser()
        self.notes.setOpenLinks(False)
        self.notes.anchorClicked.connect(lambda url: self._open(url.toString()))
        self.notes.setMinimumHeight(160)
        inner.addWidget(self.notes, 1)
        inner.addStretch(0)                  # keeps the rest at the top without the notes
        lay.addWidget(box, 1)

        fan = QLabel("A fan-made tool, not affiliated with Cloud Imperium Games or Corsair. "
                     "Prices come from UEX, cargo sizes and payouts from the Star Citizen Wiki.")
        fan.setWordWrap(True)
        fan.setStyleSheet("color: gray;")
        lay.addWidget(fan)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def _open(self, url):
        if url.startswith("https://"):
            from .platform import open_path
            open_path(url)

    def _check(self):
        self.up.check()
        self.timer.start(150)
        self.refresh()

    def _get(self):
        up = self.up
        if up.state == "pulled":
            self.app.restart()
        elif up.state == "setup":
            self._install()
        elif up.state == "saved":
            from .platform import open_path
            open_path(up.file.parent)
        elif up.how == "source":
            self._open(up.release["url"])
        else:
            up.get()
            self.timer.start(150)
            self.refresh()

    def _install(self):
        """Run the new installer; StarEdge closes so it can replace the files."""
        try:
            subprocess.Popen([str(self.up.file)],         # it starts the new StarEdge: afresh
                             env=child_env(PYINSTALLER_RESET_ENVIRONMENT="1"))
        except OSError as e:
            QMessageBox.warning(self, "Update", f"The installer didn't start: {e}")
            return
        self.app.quit()

    def refresh(self):
        up = self.up
        state = up.state
        busy = state == "busy"
        if not busy:
            self.timer.stop()
        self.check_btn.setEnabled(not busy)
        self.get_btn.setVisible(state in ("new", "setup", "saved", "pulled"))
        self.get_btn.setText({"setup": "Install now", "saved": "Open the folder",
                              "pulled": "Restart StarEdge"}.get(state, GET[up.how]))
        if up.text:
            self.text.setText(up.text)
        self.bar.setVisible(busy)
        part = up.part
        self.bar.setRange(0, 0 if part is None else 100)       # 0, 0: moving, no number
        if part is not None:
            self.bar.setValue(round(part * 100))
        rel = up.release
        self.notes.setVisible(rel is not None)
        if rel is not None and rel is not self._notes:
            self._notes = rel
            self.notes.setMarkdown(f"### Version {rel['version']}, {rel['date']}\n\n{rel['notes']}")
