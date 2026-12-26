"""StarEdge's control window and tray icon.

Tabs:
- Status: telemetry, the Edge, the overlay, the hotkey listener; setup
  checks with buttons that fix them (user.cfg lines, starting the game).
- Hotkeys: every command, its combo and how it fares against Star Citizen's
  binds, the desktop's shortcuts and the other hotkeys (hotkeys.check).
  Set... records a combo; changes apply at once.
- Stream Decks: the decks on and off, their keys, brightness and a picture of
  what they show (deck/decktab.py); all of it works at once.
- Options: saved to settings.json, applied on Restart; cargo fleet and
  night lighting apply at once.
- Log: the live log.

Closing the window quits StarEdge, like Quit on the Status tab and in the
tray menu: the Edge, the overlay and the hotkeys go too (App.shutdown).
Minimise it to keep StarEdge running, or start it in the tray.
"""
import logging
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTime, QTimer
from PySide6.QtGui import QAction, QBrush, QColor, QIcon
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
                               QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSlider, QSpinBox,
                               QSystemTrayIcon,
                               QTabWidget, QTimeEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from . import monitors, winplace
from . import gamesetup, hotkeys, keynames, night, paths, settings as settings_mod
from . import platform as plat
from .commands import BY_ID, COMMANDS, defaults

log = logging.getLogger(__name__)

LEVEL_COLORS = {"conflict": "#e5534b", "caution": "#d29922", "note": "#7d8a99", None: "#3fb950"}
LEVEL_TEXT = {"conflict": "CONFLICT", "caution": "caution", "note": "note", None: "OK"}


def _label(text, wrap=True, muted=False):
    lab = QLabel(text)
    lab.setWordWrap(wrap)
    lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    if muted:
        lab.setStyleSheet("color: #8b949e;")
    return lab


class _WheelGuard(QObject):
    """The wheel scrolls the tab; it changes a slider, number or list only once
    that was clicked."""
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Wheel and not obj.hasFocus():
            ev.ignore()                      # on to the tab
            return True
        return False


def _scrolled(w):
    """A tab's page with scroll bars for when the window is too small for it."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setWidget(w)
    guard = _WheelGuard(area)
    for kind in (QSlider, QSpinBox, QTimeEdit, QComboBox):
        for box in w.findChildren(kind):
            box.setFocusPolicy(Qt.StrongFocus)      # not by the wheel
            box.installEventFilter(guard)
    return area


# ---- recording a hotkey ------------------------------------------------------------
class RecordDialog(QDialog):
    """Press the combo; it shows with its checks. OK keeps it."""

    def __init__(self, parent, cid, mapping, check):
        super().__init__(parent)
        self.cid, self.mapping, self.check = cid, mapping, check
        self.combo = mapping.get(cid, "")
        self.setWindowTitle("Set hotkey")
        self.resize(560, 300)
        self.shown = QLabel()
        self.shown.setAlignment(Qt.AlignCenter)
        self.shown.setStyleSheet("font-size: 26px; font-weight: bold; padding: 14px;")
        self.issues = _label("")
        self.issues.setTextFormat(Qt.RichText)
        typed = QLineEdit()
        typed.setPlaceholderText("…or type it, e.g. ctrl+alt+kp1, then Enter")
        typed.returnPressed.connect(lambda: self._typed(typed))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        for b in buttons.buttons():
            b.setFocusPolicy(Qt.NoFocus)     # Enter and Space are keys to record
        lay = QVBoxLayout(self)
        lay.addWidget(_label(f"<b>{BY_ID[cid].label}</b><br>Press the combo now. "
                             "Use modifiers (Ctrl+Alt+…) so it doesn't go off while you play "
                             "or type in chat."))
        lay.addWidget(self.shown)
        lay.addWidget(self.issues, 1)
        lay.addWidget(typed)
        lay.addWidget(buttons)
        self._show()

    def _typed(self, edit):
        try:
            self.combo = keynames.hotkey(edit.text())
        except keynames.ComboError as e:
            self.issues.setText(f"<span style='color:#e5534b'>{e}</span>")
            return
        self._show()

    def keyPressEvent(self, ev):
        combo = plat.combo_from_qt(ev)
        if combo:
            self.combo = combo
            self._show()
        ev.accept()

    def _show(self):
        self.shown.setText(keynames.display(self.combo) if self.combo else "(none)")
        m = dict(self.mapping, **{self.cid: self.combo})
        self.issues.setText(issues_html(self.check(m).get(self.cid, [])))


def issues_html(issues):
    if not issues:
        return "<span style='color:#3fb950'>No clash found with Star Citizen's binds, the " \
               "desktop's shortcuts or your other hotkeys.</span>"
    return "<br>".join(f"<span style='color:{LEVEL_COLORS[i.level]}'><b>{LEVEL_TEXT[i.level]}:</b>"
                       f"</span> {i.text}" for i in issues)


# ---- cargo fleet ---------------------------------------------------------------------
class FleetDialog(QDialog):
    """Tick the ships you own that haul cargo (the wiki's list of every
    ship with a hold, biggest first)."""

    def __init__(self, parent, fleet, flown=()):
        super().__init__(parent)
        from .fleet import Catalog, dock_only
        self.setWindowTitle("Cargo fleet")
        self.resize(560, 640)
        self.dock_only = dock_only
        self.fleet, self.flown = list(fleet), set(flown)
        self.catalog = Catalog()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter, e.g. hull, drake, raft")
        self.search.textChanged.connect(self._filter)
        self.list = QListWidget()
        self.note = _label("")
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(_label("The ships you own that haul cargo. On foot the Edge's market shows "
                             "what each one's best run pays; the cargo fleet hotkeys step "
                             "through them."))
        lay.addWidget(self.search)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.note)
        lay.addWidget(buttons)
        self._fill()
        if not self.catalog.ships:
            self._wait = QTimer(self)
            self._wait.timeout.connect(self._poll)
            self._wait.start(500)

    def _poll(self):
        if self.catalog.ships or self.catalog.error:
            self._wait.stop()
            self._fill()

    def _fill(self):
        ticked = set(self.checked()) if self.list.count() else set(self.fleet)
        self.list.clear()
        ships = dict(self.catalog.ships)
        for cls in ticked:
            ships.setdefault(cls, {"name": cls.replace("_", " "), "scu": 0})
        for cls, v in sorted(ships.items(), key=lambda kv: (-kv[1]["scu"], kv[1]["name"])):
            bits = [f"{v['scu']:,} SCU" if v["scu"] else "hold unknown"]
            if self.dock_only(cls):
                bits.append("can't land: docking ports only")
            if cls in self.flown:
                bits.append("flown")
            it = QListWidgetItem(f"{v['name']}  —  {', '.join(bits)}   ({cls})")
            it.setData(Qt.UserRole, cls)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if cls in ticked else Qt.Unchecked)
            self.list.addItem(it)
        if not self.catalog.ships:
            self.note.setText(f"Can't get the ship list from the wiki: {self.catalog.error}"
                              if self.catalog.error else "Getting the ship list from the "
                              "Star Citizen wiki…")
        else:
            self.note.setText(f"{len(self.catalog.ships)} ships with a cargo hold, from "
                              "api.star-citizen.wiki.")
        self._filter(self.search.text())

    def _filter(self, q):
        q = q.strip().lower()
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(bool(q) and q not in it.text().lower())

    def checked(self):
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked]

    def choose(self):
        return self.checked() if self.exec() == QDialog.Accepted else None


# ---- the window ----------------------------------------------------------------------
class ControlWindow(QMainWindow):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self._closing = False
        self._edge_was = app.settings["edge_on"]
        self.setWindowTitle("StarEdge")
        self.resize(980, 720)
        winplace.restore(self, "control", app.qapp)
        tabs = QTabWidget()
        tabs.addTab(_scrolled(self._status_tab()), "Status")
        from .edgetab import EdgeTab
        self.edge_tab = EdgeTab(self.app)
        tabs.addTab(_scrolled(self.edge_tab), "Edge")
        from .deck.decktab import DeckTab
        self.deck_tab = DeckTab(self.app, self._keep)
        tabs.addTab(_scrolled(self.deck_tab), "Stream Decks")
        tabs.addTab(_scrolled(self._hotkeys_tab()), "Hotkeys")
        tabs.addTab(_scrolled(self._options_tab()), "Options")
        from .themetab import ThemeTab
        self.theme_tab = ThemeTab()
        tabs.addTab(_scrolled(self.theme_tab), "Themes")
        from .soundtab import SoundTab
        self.sound_tab = SoundTab(self.app.settings, self._keep)
        tabs.addTab(_scrolled(self.sound_tab), "Sounds")
        tabs.addTab(_scrolled(self._log_tab()), "Log")
        from .abouttab import AboutTab
        self.about_tab = AboutTab(self.app)
        tabs.addTab(_scrolled(self.about_tab), "About")
        self.setCentralWidget(tabs)
        self._tray()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.timer.timeout.connect(lambda: winplace.track(self, "control"))
        self.timer.start(1000)
        self._refresh()

    # -- tray --
    def _tray(self):
        self.tray = self.tray_edge = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(self.windowIcon() or QIcon(), self)
        self.tray.setToolTip("StarEdge")
        menu = QMenu()
        show = QAction("Show StarEdge", menu)
        show.triggered.connect(self._show)
        restart = QAction("Restart", menu)
        restart.triggered.connect(lambda: self.app.restart())
        quit_ = QAction("Quit", menu)
        quit_.triggered.connect(self.app.quit)
        edge = QAction("Enable secondary monitor", menu)
        edge.setCheckable(True)
        edge.setChecked(self.app.settings["edge_on"])
        edge.triggered.connect(self._enable_edge)
        self.tray_edge = edge
        menu.addActions([show, edge, restart, quit_])
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda r: self._show() if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        self._tray_menu = menu

    def _show(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, ev):
        # always accepted: qapp.quit() closes the windows too, and one that
        # refuses can cancel it
        ev.accept()
        if not self._closing:
            self._closing = True
            self.timer.stop()
            self._keep_scale()
            winplace.track(self, "control", closing=True)
            QTimer.singleShot(0, self.app.quit)

    # -- status --
    def _status_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.st = {k: _label("") for k in ("telemetry", "game", "edge", "overlay", "decks", "hotkeys")}
        f = QFormLayout()
        f.addRow("Telemetry", self.st["telemetry"])
        f.addRow("Game", self.st["game"])
        self.edge_box = QCheckBox("Enable")
        self.edge_box.setToolTip("Off: only the HUD over the game and the hotkeys")
        self.edge_box.clicked.connect(self._enable_edge)       # by hand only, not setChecked
        erow = QHBoxLayout()
        erow.addWidget(self.st["edge"], 1)
        erow.addWidget(self.edge_box)
        f.addRow("Secondary Monitor", erow)
        f.addRow("Overlay", self.st["overlay"])
        f.addRow("Stream Decks", self.st["decks"])
        f.addRow("Hotkeys", self.st["hotkeys"])
        g = QGroupBox("Now")
        g.setLayout(f)
        lay.addWidget(g)

        lay.addWidget(self._hud_box())

        self.setup_box = QVBoxLayout()
        sg = QGroupBox("Setup")
        sg.setLayout(self.setup_box)
        lay.addWidget(sg)
        self.checks = _label("")
        self.checks.setTextFormat(Qt.RichText)
        self.setup_box.addWidget(self.checks)
        row = QHBoxLayout()
        self.cfg_btn = QPushButton("Add the telemetry lines to user.cfg")
        self.cfg_btn.clicked.connect(self._add_cfg)
        self.launch_btn = QPushButton("Launch Star Citizen")
        self.launch_btn.clicked.connect(self._launch)
        row.addWidget(self.cfg_btn)
        row.addWidget(self.launch_btn)
        for label, fn in getattr(plat, "setup_actions", lambda: [])():
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, fn=fn, label=label: self._run_action(label, fn))
            row.addWidget(b)
        row.addStretch(1)
        self.setup_box.addLayout(row)
        for note in plat.launch_notes(self.app.settings):
            self.setup_box.addWidget(_label(note, muted=True))

        row = QHBoxLayout()
        for text, fn in (("Open log file", lambda: plat.open_path(paths.LOG_FILE)),
                         ("Open config folder", lambda: plat.open_path(paths.CONFIG_DIR)),
                         ("Stop the demo" if self.app.args.demo else "Start the demo",
                          lambda: self.app.restart(demo=not self.app.args.demo)),
                         ("Restart", lambda: self.app.restart()), ("Quit", self.app.quit)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)
        return w

    def _hud_box(self):
        """The panels over the game: on / off, stored and recalled, and what
        StarEdge starts with (hudstate.py). All of it works at once."""
        from . import hudstate
        lay = QVBoxLayout()
        row = QHBoxLayout()
        self.hud_boxes = {}
        for key, text, cid in (("server", "Server", "hud.server"), ("route", "Contract route", "hud.route"),
                               ("scan", "Scan signature (OCR)", "hud.scan"), ("swap", "Sides swapped", "hud.swap")):
            cb = self.hud_boxes[key] = QCheckBox(text)
            cb.clicked.connect(lambda _=False, cid=cid: self._hud(cid))
            row.addWidget(cb)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        store, self.hud_recall = QPushButton("Store these panels"), QPushButton("Recall")
        store.clicked.connect(lambda: self._hud("hud.store"))
        self.hud_recall.clicked.connect(lambda: self._hud("hud.recall"))
        self.hud_stored = _label("", muted=True)
        row.addWidget(store)
        row.addWidget(self.hud_recall)
        row.addWidget(self.hud_stored, 1)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.hud_start = QComboBox()
        for key, text in hudstate.STARTS:
            self.hud_start.addItem(text, key)
        self.hud_start.setCurrentIndex(max(0, self.hud_start.findData(self.app.settings["hud_start"])))
        self.hud_start.activated.connect(self._hud_start_saved)
        row.addWidget(_label("When StarEdge starts:"))
        row.addWidget(self.hud_start)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        low, high = settings_mod.HUD_SCALES
        self.hud_scale = QSlider(Qt.Horizontal)
        self.hud_scale.setRange(low, high)
        self.hud_scale.setSingleStep(5)
        self.hud_scale.setPageStep(5)
        self.hud_scale.setMinimumWidth(260)
        self.hud_scale.setToolTip(f"{low}% to {high}% of the normal size; arrow keys: 5% at a time")
        self.hud_scale.setValue(self.app.settings["hud_scale"])
        self.hud_scale_text = QLabel(f"{self.hud_scale.value()}%")
        self.hud_scale_text.setMinimumWidth(48)
        normal = QPushButton("100%")
        normal.setToolTip("Back to the normal size")
        normal.clicked.connect(lambda: self.hud_scale.setValue(100))
        self._scale_timer = QTimer(self)             # saved once the slider rests
        self._scale_timer.setSingleShot(True)
        self._scale_timer.setInterval(400)
        self._scale_timer.timeout.connect(self._keep_look)
        self.hud_scale.valueChanged.connect(self._hud_scaled)
        row.addWidget(_label("Size:"))
        row.addWidget(self.hud_scale, 1)
        row.addWidget(self.hud_scale_text)
        row.addWidget(normal)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        from .overlay import MARGIN, TOP
        screens = [s.size() for s in QApplication.screens()]
        wide, high = max(s.width() for s in screens), max(s.height() for s in screens)
        top = self.app.settings["overlay_corner"].startswith("top")
        self.hud_out, self.hud_up = QSpinBox(), QSpinBox()       # no further than the window's edges
        self.hud_out.setRange(-wide // 2, MARGIN)
        self.hud_up.setRange(-high if top else -MARGIN, TOP if top else high)
        self.hud_out.setToolTip("Plus: out, to the sides of the screen. Minus: in, towards the middle.")
        self.hud_up.setToolTip("Plus: up. Minus: down.")
        for text, box, key in (("Move out (+) / in (−):", self.hud_out, "hud_out"),
                               ("up (+) / down (−):", self.hud_up, "hud_up")):
            box.setSingleStep(10)
            box.setSuffix(" px")
            box.setMinimumWidth(110)
            box.setValue(self.app.settings[key])
            box.valueChanged.connect(self._hud_moved)
            row.addWidget(_label(text))
            row.addWidget(box)
        back = QPushButton("Reset")
        back.setToolTip("Back into the corners")
        back.clicked.connect(lambda: (self.hud_out.setValue(0), self.hud_up.setValue(0)))
        row.addWidget(back)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.players_btn = QPushButton("Refresh the player counts")
        self.players_btn.setToolTip("Types r_displayinfo 3 into the game's console, reads it and turns it off "
                                    "again: about 2 seconds. Click the game right after pressing this.")
        self.players_btn.clicked.connect(lambda: self._hud("hud.players"))
        self.players_text = _label("", muted=True)
        row.addWidget(self.players_btn)
        row.addWidget(self.players_text, 1)
        lay.addLayout(row)
        g = QGroupBox("Panels over the game")
        g.setLayout(lay)
        return g

    def _hud(self, cid):
        BY_ID[cid].run(self.app)
        self._refresh_hud()

    def _hud_scaled(self, pct):
        """The slider moved: the panels follow at once."""
        from . import serverhud
        self.hud_scale_text.setText(f"{pct}%")
        serverhud.scale = pct
        serverhud.write()
        self._scale_timer.start()

    def _hud_moved(self, _px):
        from . import serverhud
        serverhud.moved = [self.hud_out.value(), self.hud_up.value()]
        serverhud.write()
        self._scale_timer.start()

    def _keep_look(self):
        """Save the panels' size and position."""
        for key, w in (("hud_scale", self.hud_scale), ("hud_out", self.hud_out), ("hud_up", self.hud_up)):
            if self.app.settings_saved.get(key) != w.value():
                self._keep(key, w.value())

    def _keep_scale(self):
        """Save a change that was only just made, without waiting for the timer."""
        self.sound_tab.flush()
        self.deck_tab.flush()
        if self._scale_timer.isActive():
            self._scale_timer.stop()
            self._keep_look()

    def _hud_start_saved(self):
        self._keep("hud_start", self.hud_start.currentData())

    def _keep(self, key, value):
        """Save one setting that applies at once."""
        for s in (self.app.settings, self.app.settings_saved):
            s[key] = value
        saved = settings_mod.load()
        saved[key] = value
        try:
            settings_mod.save(saved)
        except OSError as e:
            QMessageBox.warning(self, "Panels", f"Couldn't save: {e}")

    def _refresh_hud(self):
        from . import hudstate, players, scanhud, serverhud
        now = hudstate.current()
        for key, cb in self.hud_boxes.items():
            cb.setChecked(bool(now[key]))
            cb.setEnabled(serverhud.enabled and (key != "scan" or scanhud.enabled))
        st = hudstate.stored()
        self.hud_recall.setEnabled(st is not None and serverhud.enabled)
        self.hud_stored.setText("nothing stored yet" if st is None else f"stored: {hudstate.names(st)}")
        self.players_btn.setEnabled(not players.busy and players.can_read() and serverhud.connected())
        pl = serverhud.players
        self.players_text.setText(
            players.note() if pl is None or players.busy or players.error else
            f"{pl['shard']} on the shard, {pl['server']} on your server "
            f"({QTime.currentTime().addSecs(int(pl['at'] - time.time())).toString('HH:mm')})")

    def _fill_displays(self, choice):
        """The places for the pages: the monitors connected now, and the rest."""
        box = self.opt["display"]
        self.displays_for = self._screens_now()
        box.blockSignals(True)
        box.clear()
        found = monitors.find_edge(self.app.qapp.screens())
        box.addItem("Automatic: the Xeneon Edge when connected, else none"
                    + (f"  (now: {found.model() or found.name()})" if found else "  (now: not found)"), "auto")
        for name, text in self.displays_for:
            box.addItem(text, name)
        box.addItem("In a window (to try it)", "window")
        box.addItem("None: the overlay and hotkeys only", "off")
        if box.findData(choice) < 0:             # a monitor that isn't connected now
            box.addItem(f"Bar on {choice} (not connected)", choice)
        box.setCurrentIndex(box.findData(choice))
        box.blockSignals(False)

    def _fill_touch(self):
        """The monitors the touch panel can belong to. Applies at once, so it
        isn't one of self.opt."""
        box, choice = self.touch_from, self.app.settings["touch_from"]
        found = monitors.find_edge(self.app.qapp.screens())
        box.clear()
        box.addItem("Automatic: the Xeneon Edge, else the monitor with the pages"
                    + (f"  (now: {found.model() or found.name()})" if found else ""), "auto")
        for name, text in self._screens_now():
            box.addItem(text.removeprefix("Bar on "), name)
        if box.findData(choice) < 0:
            box.addItem(f"{choice} (not connected)", choice)
        box.setCurrentIndex(box.findData(choice))

    def _pick_touch(self):
        from . import bar
        again = bar.touch_from == self.touch_from.currentData()
        bar.touch_from = self.touch_from.currentData()
        self._keep("touch_from", bar.touch_from)
        self._run_action("Touch inputs", lambda: plat.set_touch_screen(again))

    def _screens_now(self):
        out = []
        edge = monitors.find_edge(self.app.qapp.screens())
        for sc in self.app.qapp.screens():
            long, short, _ = monitors.pixels(sc)
            wide = sc.geometry().width() >= sc.geometry().height()
            w, h = (long, short) if wide else (short, long)
            out.append((sc.name(), ("The Xeneon Edge: " if sc == edge else "Bar on ")
                        + f"{sc.name()}  {sc.manufacturer()} {sc.model()}  {w:.0f}x{h:.0f}"
                        + ("  (primary)" if sc == self.app.qapp.primaryScreen() else "")))
        return out

    def _refresh(self):
        if self._screens_now() != self.displays_for and not self.opt["display"].view().isVisible():
            self._fill_displays(self.opt["display"].currentData())
            if self.touch_from is not None:
                self._fill_touch()
        self._refresh_hud()
        a = self.app
        s = a.state.snapshot()
        self.st["telemetry"].setText(("made up: this is the demo" if a.args.demo else f"{s.status}") + (" · receiving" if s.live else ""))
        game = paths.running_game_channel()
        self.st["game"].setText(
            (f"running ({game[1] or '?'})" if game else "not running")
            + f" · following {a.channel()} · {paths.game_root()}")
        self.st["edge"].setText((a.edge_note or "—") + (a.edge.notice if a.edge is not None else ""))
        self.edge_box.setChecked(a.settings["edge_on"])
        if self.tray_edge is not None:
            self.tray_edge.setChecked(a.settings["edge_on"])
        if a.settings["edge_on"] != self._edge_was:      # switched elsewhere: the option follows
            self._edge_was = a.settings["edge_on"]
            self.opt["edge_on"].setChecked(self._edge_was)
        self.st["overlay"].setText(a.overlay_state())
        self.st["decks"].setText(a.decks.status)
        self.st["hotkeys"].setText(a.listener.status)
        self.launch_btn.setEnabled(game is None)
        # setup checks
        ch = a.channel()
        rows = list(plat.setup_checks(a.settings))
        miss = gamesetup.user_cfg_missing(ch)
        rows.append((not miss, f"{ch} user.cfg has the telemetry lines" if not miss else
                     f"{ch} user.cfg lacks: {', '.join(miss)}"))
        what, env_miss = gamesetup.launcher_missing()
        if what:
            if env_miss is None:
                rows.append((True, f"{what} is running (its telemetry settings can't be read "
                                   "here; if no telemetry comes, restart it with Launch)"))
            else:
                rows.append((not env_miss, f"{what} has the telemetry settings" if not env_miss
                             else f"{what} was started without {', '.join(env_miss)}: quit it "
                                  "completely and use Launch Star Citizen"))
        self.cfg_btn.setEnabled(bool(miss))
        self.checks.setText("<br>".join(
            f"<span style='color:{'#3fb950' if ok else '#d29922'}'>{'✔' if ok else '✖'}</span> {t}"
            for ok, t in rows))

    def _enable_edge(self, on):
        self.app.set_edge(on)
        self._refresh()

    def _add_cfg(self):
        ch = self.app.channel()
        try:
            got = gamesetup.add_user_cfg(ch)
        except OSError as e:
            QMessageBox.warning(self, "user.cfg", f"Couldn't write {paths.user_cfg(ch)}: {e}")
            return
        QMessageBox.information(self, "user.cfg", f"Added to {paths.user_cfg(ch)}:\n"
                                + "\n".join(got) + "\n\nThe game reads it when it starts.")
        self._refresh()

    def _launch(self):
        try:
            gamesetup.launch()
        except Exception as e:
            QMessageBox.warning(self, "Launch Star Citizen", str(e))

    def offer_touch(self):
        """Windows sends the Edge's touches to another monitor until the two are
        paired: offer it on the first start without that setting, then never again."""
        if self.app.args.demo or not self.isVisible() or self.app.edge is None:
            return
        try:
            key = plat.touch_offer()
        except Exception as e:
            log.warning("touch: can't tell where the touches go: %s", e)
            return
        if not key or self.app.settings["touch_asked"] == key:
            return
        self._keep("touch_asked", key)
        if QMessageBox.question(
                self, "Touch on the Edge",
                "Windows hasn't been told that the Edge's touch panel belongs to the Edge's screen, so "
                "touches can land on another monitor.\n\nPair them now? Windows asks for "
                "administrator rights. You can change this later under Options > Secondary Monitor > "
                "Touch inputs from monitor.") == QMessageBox.Yes:
            self._run_action("Touch inputs", plat.set_touch_screen)

    def _run_action(self, label, fn):
        try:
            msg = fn()
        except Exception as e:
            QMessageBox.warning(self, label, str(e))
            return
        if msg:
            QMessageBox.information(self, label, msg)
        self._refresh()

    # -- hotkeys --
    def _hotkeys_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        how = ("StarEdge reads the keyboard beside the game, so Star Citizen gets every key of a "
               "hotkey too." if plat.HOTKEYS_PASS_THROUGH else
               "Windows hands a hotkey to StarEdge before the game sees it; the modifier keys "
               "still reach the game while you hold them.")
        lay.addWidget(_label(how + " Holding Ctrl or Shift is also a game key (LCtrl: strafe "
                             "down, LShift: boost), so a ship may twitch: press a hotkey "
                             "with the right Ctrl, which the game leaves alone.", muted=True))
        self.binds_note = _label("", muted=True)
        lay.addWidget(self.binds_note)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Command", "Hotkey", "Check"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tree.itemSelectionChanged.connect(self._hk_details)
        self.tree.itemDoubleClicked.connect(lambda *_: self._hk_set())
        self.tree.setMinimumHeight(180)
        lay.addWidget(self.tree, 1)
        self.hk_detail = _label("")
        self.hk_detail.setTextFormat(Qt.RichText)
        self.hk_detail.setMinimumHeight(80)
        lay.addWidget(self.hk_detail)
        row = QHBoxLayout()
        for text, fn in (("Set…", self._hk_set), ("Clear", self._hk_clear),
                         ("Default", self._hk_default), ("Test", self._hk_test),
                         ("Reset all to defaults", self._hk_reset)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self._hk_fill()
        return w

    def _check(self, mapping):
        binds, _n = hotkeys.game_binds_for(self.app.channel())
        return hotkeys.check(mapping, binds, plat.reserved_combos(), plat.HOTKEYS_PASS_THROUGH)

    def _hk_fill(self):
        mapping = hotkeys.load(force=True)
        self.mapping = mapping
        self.results = self._check(mapping)
        ch = self.app.channel()
        _binds, n = hotkeys.game_binds_for(ch)
        self.binds_note.setText(
            f"Checked against Star Citizen's default keyboard binds and your {n} keyboard "
            f"rebind(s) in {paths.actionmaps(ch)}." if n else
            f"Checked against Star Citizen's default keyboard binds (no keyboard rebinds found in "
            f"{paths.actionmaps(ch)}).")
        sel = self._hk_selected()
        self.tree.clear()
        groups = {}
        for c in COMMANDS:
            g = groups.get(c.group)
            if g is None:
                g = groups[c.group] = QTreeWidgetItem([c.group])
                g.setFirstColumnSpanned(True)
                f = g.font(0)
                f.setBold(True)
                g.setFont(0, f)
                g.setFlags(g.flags() & ~Qt.ItemIsSelectable)
                self.tree.addTopLevelItem(g)
            combo = mapping.get(c.id, "")
            lvl = hotkeys.worst(self.results.get(c.id, []))
            err = self.app.listener.errors.get(combo) if combo else None
            it = QTreeWidgetItem([c.label, keynames.display(combo) if combo else "—",
                                  ("not registered" if err else
                                   LEVEL_TEXT[lvl] if combo else "")])
            it.setData(0, Qt.UserRole, c.id)
            it.setToolTip(0, c.help)
            color = LEVEL_COLORS["conflict"] if err else LEVEL_COLORS[lvl]
            if combo:
                it.setForeground(2, QBrush(QColor(color)))
            g.addChild(it)
            if c.id == sel:
                it.setSelected(True)
        self.tree.expandAll()
        self._hk_details()

    def _hk_selected(self):
        items = self.tree.selectedItems() if hasattr(self, "tree") else []
        return items[0].data(0, Qt.UserRole) if items else None

    def _hk_details(self):
        cid = self._hk_selected()
        if cid is None:
            self.hk_detail.setText("Pick a command to see its checks. Double-click to set its hotkey.")
            return
        combo = self.mapping.get(cid, "")
        c = BY_ID[cid]
        head = f"<b>{c.label}</b> — {keynames.display(combo) if combo else 'no hotkey'}"
        if c.help:
            head += f"<br><span style='color:#8b949e'>{c.help}</span>"
        err = self.app.listener.errors.get(combo) if combo else None
        body = (f"<span style='color:#e5534b'><b>not registered:</b></span> {err}<br>" if err else "")
        body += issues_html(self.results.get(cid, [])) if combo else ""
        self.hk_detail.setText(head + "<br>" + body)

    def _save_mapping(self, mapping):
        try:
            hotkeys.save(mapping)
        except OSError as e:
            QMessageBox.warning(self, "Hotkeys", f"Couldn't save: {e}")
        self.app.dispatcher.reload_if_changed()
        self._hk_fill()

    def _hk_set(self):
        cid = self._hk_selected()
        if cid is None:
            return
        self.app.listener.pause(True)
        try:
            dlg = RecordDialog(self, cid, self.mapping, self._check)
            ok = dlg.exec() == QDialog.Accepted
        finally:
            self.app.listener.pause(False)
        if ok:
            res = self._check(dict(self.mapping, **{cid: dlg.combo})).get(cid, [])
            if hotkeys.worst(res) == "conflict":
                if QMessageBox.question(self, "Hotkey conflict",
                                        issues_html([i for i in res if i.level == "conflict"])
                                        .replace("<br>", "\n").replace("<b>", "")
                                        .replace("</b>", "") + "\n\nUse it anyway?") \
                        != QMessageBox.Yes:
                    return
            self._save_mapping(dict(self.mapping, **{cid: dlg.combo}))

    def _hk_clear(self):
        cid = self._hk_selected()
        if cid:
            self._save_mapping(dict(self.mapping, **{cid: ""}))

    def _hk_default(self):
        cid = self._hk_selected()
        if cid:
            self._save_mapping(dict(self.mapping, **{cid: defaults()[cid]}))

    def _hk_test(self):
        """Run the command now, as if its hotkey had been pressed."""
        cid = self._hk_selected()
        if cid:
            self.app.dispatcher.run(cid)

    def _hk_reset(self):
        if QMessageBox.question(self, "Hotkeys", "Put every hotkey back to its default?") \
                == QMessageBox.Yes:
            self._save_mapping(defaults())

    # -- options --
    def _options_tab(self):
        s = self.app.settings_saved = settings_mod.load()
        w = QWidget()
        lay = QVBoxLayout(w)
        self.opt = {}

        def check(key, text, tip=""):
            cb = QCheckBox(text)
            cb.setChecked(bool(s[key]))
            cb.setToolTip(tip)
            self.opt[key] = cb
            return cb

        from . import units
        main = QFormLayout()
        self.opt["units"] = QComboBox()
        for v, text in units.UNITS:
            self.opt["units"].addItem(text, v)
        self.opt["units"].setCurrentIndex(max(0, self.opt["units"].findData(s["units"])))
        self.opt["units"].setToolTip("For altitude, vertical speed and the smaller speed reading. Ship speed stays "
                                     "in m/s and distances in space in km, Mm and Gm, as in the game.")
        main.addRow("Units of measure", self.opt["units"])
        g = QGroupBox("General")
        g.setLayout(main)
        lay.addWidget(g)

        game = QFormLayout()
        self.opt["channel"] = QComboBox()
        self.opt["channel"].addItem("Automatic (the running game, else the last played)", "auto")
        for ch in paths.channels():
            self.opt["channel"].addItem(ch, ch)
        self.opt["channel"].setCurrentIndex(max(0, self.opt["channel"].findData(s["channel"])))
        game.addRow("Channel", self.opt["channel"])
        root = QHBoxLayout()
        self.opt["game_root"] = QLineEdit(s["game_root"])
        self.opt["game_root"].setPlaceholderText(f"found: {paths.game_root()}")
        pick = QPushButton("…")
        pick.clicked.connect(lambda: self._pick_dir(self.opt["game_root"]))
        root.addWidget(self.opt["game_root"], 1)
        root.addWidget(pick)
        game.addRow("Game folder (holds LIVE, PTU)", root)
        launch_key = "launch_script" if plat.NAME == "linux" else "launcher_exe"
        self.opt[launch_key] = QLineEdit(s[launch_key])
        self.opt[launch_key].setPlaceholderText("its usual place")
        game.addRow("LUG launch script" if plat.NAME == "linux" else "RSI Launcher.exe",
                    self.opt[launch_key])
        self.opt["address"] = QLineEdit(s["address"])
        self.opt["address"].setPlaceholderText("from Game.log, else 127.0.0.1:2942")
        game.addRow("Telemetry address", self.opt["address"])
        game.addRow(check("game_log", "Read Game.log (contracts, location, loadout, fleet)"))
        game.addRow(check("ocr", "Read the game screen with OCR (quantum drive state on LIVE; "
                                 "needs OCR: "
                                 + ("tick it in the installer, or the -ocr download)" if plat.NAME == "windows"
                                    else "the -ocr download, or requirements-ocr.txt)")))
        game.addRow(check("download", "Cargo sizes and payouts from the Star Citizen wiki"))
        g = QGroupBox("Star Citizen")
        g.setLayout(game)
        lay.addWidget(g)

        edge = QFormLayout()
        edge.addRow(check("edge_on", "Enable (off: only the HUD over the game and the "
                                     "hotkeys)"))
        self.opt["display"] = QComboBox()
        self._fill_displays(s["display"])
        edge.addRow("Show it on", self.opt["display"])
        self.opt["bar_size"] = QComboBox()
        for v, text in (("auto", "Automatic (half of a very wide monitor, else all)"),
                        ("100", "Its whole width"), ("75", "Three quarters"), ("50", "Half"),
                        ("33", "A third"), ("25", "A quarter")):
            self.opt["bar_size"].addItem(text, v)
        self.opt["bar_size"].setCurrentIndex(max(0, self.opt["bar_size"].findData(s["bar_size"])))
        edge.addRow("Size on a monitor", self.opt["bar_size"])
        self.opt["bar_rotation"] = QComboBox()
        for v, text in (("auto", "Automatic (portrait monitor: 90°)"), ("0", "0°"),
                        ("90", "90° (clockwise)"), ("180", "180°"), ("270", "270°")):
            self.opt["bar_rotation"].addItem(text, v)
        self.opt["bar_rotation"].setCurrentIndex(max(0, self.opt["bar_rotation"].findData(s["bar_rotation"])))
        edge.addRow("Rotation", self.opt["bar_rotation"])
        self.opt["bar_dock"] = QComboBox()
        for v, text in (("bottom", "Bottom (level bar)"), ("top", "Top (level bar)"),
                        ("left", "Left (standing bar: 90° / 270°)"),
                        ("right", "Right (standing bar: 90° / 270°)"), ("center", "Centre"),
                        ("top-left", "Top left corner"), ("top-right", "Top right corner"),
                        ("bottom-left", "Bottom left corner"),
                        ("bottom-right", "Bottom right corner")):
            self.opt["bar_dock"].addItem(text, v)
        self.opt["bar_dock"].setCurrentIndex(max(0, self.opt["bar_dock"].findData(s["bar_dock"])))
        edge.addRow("Dock to", self.opt["bar_dock"])
        self.opt["bar_background"] = QComboBox()
        self.opt["bar_background"].addItem("Black out the rest of the monitor", "black")
        self.opt["bar_background"].addItem("Keep the desktop for other windows", "desktop")
        self.opt["bar_background"].setCurrentIndex(max(0, self.opt["bar_background"].findData(s["bar_background"])))
        edge.addRow("Rest of the monitor", self.opt["bar_background"])
        self.opt["touch_buttons"] = QComboBox()
        for v, text in (("left", "On the left"), ("right", "On the right"), ("off", "None (give the pages hotkeys)")):
            self.opt["touch_buttons"].addItem(text, v)
        self.opt["touch_buttons"].setCurrentIndex(
            max(0, self.opt["touch_buttons"].findData(s["touch_buttons"])))
        edge.addRow("Touch buttons for the pages", self.opt["touch_buttons"])
        self.touch_from = None
        if plat.can_set_touch():
            self.touch_from = QComboBox()
            self._fill_touch()
            self.touch_from.activated.connect(self._pick_touch)      # the same one again: try again
            edge.addRow("Touch inputs from monitor", self.touch_from)
        self.bar_note = _label("", muted=True)
        edge.addRow("", self.bar_note)
        for key in ("display", "bar_size", "bar_rotation", "bar_dock", "bar_background"):
            self.opt[key].currentIndexChanged.connect(self._bar_ui)
        self.opt["edge_on"].toggled.connect(self._bar_ui)
        self._bar_ui()
        edge.addRow(check("uex", "Cargo market from UEX (on foot, mining and salvage prices)"))
        fleet_btn = QPushButton()
        fleet_btn.clicked.connect(lambda: self._edit_fleet(fleet_btn))
        self._fleet_text(fleet_btn)
        edge.addRow("Cargo fleet", fleet_btn)
        g = QGroupBox("Secondary Monitor")
        g.setLayout(edge)
        lay.addWidget(g)

        ov = QFormLayout()
        ov.addRow(check("overlay", "Contract route and server panels over the game"))
        self.opt["overlay_corner"] = QComboBox()
        for c in settings_mod.CORNERS:
            self.opt["overlay_corner"].addItem(c, c)
        self.opt["overlay_corner"].setCurrentIndex(self.opt["overlay_corner"].findData(s["overlay_corner"]))
        ov.addRow("Route panel corner", self.opt["overlay_corner"])
        ov.addRow(_label("Over the game in borderless windowed mode (not exclusive fullscreen).",
                         muted=True))
        g = QGroupBox("Overlay")
        g.setLayout(ov)
        lay.addWidget(g)

        misc = QFormLayout()
        misc.addRow(check("hotkeys", "Listen for hotkeys"))
        misc.addRow(check("start_hidden", "Start in the tray (no window)"))
        misc.addRow(check("verbose", "Verbose log"))
        g = QGroupBox("App")
        g.setLayout(misc)
        lay.addWidget(g)
        lay.addWidget(self._night_box())

        row = QHBoxLayout()
        save = QPushButton("Save and restart")
        save.clicked.connect(lambda: self._save_options(restart=True))
        save_only = QPushButton("Save")
        save_only.clicked.connect(lambda: self._save_options(restart=False))
        row.addStretch(1)
        row.addWidget(save_only)
        row.addWidget(save)
        lay.addLayout(row)
        lay.addStretch(1)
        return w

    def _bar_ui(self):
        """Bar options only for a monitor; say what the bar will be."""
        from . import bar
        d = self.opt["display"].currentData()
        is_bar = d not in ("auto", "window", "off")
        on = self.opt["edge_on"].isChecked()
        self.opt["display"].setEnabled(on)
        for key in ("bar_size", "bar_dock", "bar_background"):
            self.opt[key].setEnabled(is_bar and on)
        self.opt["bar_rotation"].setEnabled(d not in ("window", "off") and on)
        sc = bar.screen_named(self.app.qapp, d) if is_bar else None
        fills = bar.is_edge(self.app.qapp, sc, self.opt["bar_size"].currentData())
        if sc is None or fills:
            self.bar_note.setText("The Edge fills its screen; turn it if it's mounted standing."
                                  if d == "auto" or fills else "")
            return
        p = bar.place(sc, bar.rotation_for(sc, self.opt["bar_rotation"].currentData()),
                      self.opt["bar_dock"].currentData(), self.opt["bar_background"].currentData(),
                      size=self.opt["bar_size"].currentData())
        k = sc.devicePixelRatio()
        self.bar_note.setText(
            f"A {round(p.length * k)}x{round(p.thickness * k)} bar (the Edge's 32:9), "
            f"{p.dock}, turned {p.rotation}°. "
            + ("" if p.dock == self.opt["bar_dock"].currentData() else
               f"({self.opt['bar_dock'].currentText()} doesn't suit this rotation: centred.) ")
            + ("Other windows keep the rest of the monitor"
               + (" and stay clear of the bar." if p.reserves and plat.NAME == "windows"
                  else ".") if p.background == "desktop" else ""))

    def _pick_dir(self, edit):
        d = QFileDialog.getExistingDirectory(self, "Star Citizen folder (holds LIVE, PTU)",
                                             edit.text() or str(paths.game_root()))
        if d:
            edit.setText(d)

    def _save_options(self, restart):
        self._keep_scale()
        s = dict(self.app.settings_saved)
        for k, w in self.opt.items():
            if isinstance(w, QCheckBox):
                s[k] = w.isChecked()
            elif isinstance(w, QComboBox):
                s[k] = w.currentData()
            elif isinstance(w, QLineEdit):
                s[k] = w.text().strip()
        try:
            settings_mod.save(s)
        except OSError as e:
            QMessageBox.warning(self, "Options", f"Couldn't save: {e}")
            return
        self.app.settings_saved = s
        from . import units
        units.use(s["units"])                                # at once, like the next
        if restart:
            self.app.restart()
        elif s["edge_on"] != (self.app.edge is not None):    # this one applies at once
            self.app.set_edge(s["edge_on"])
            self._refresh()

    def _fleet_text(self, btn):
        from .plan import MissionPrefs
        n = len(MissionPrefs().fleet)
        btn.setText(f"{n} ship{'s' if n != 1 else ''}…" if n else "Choose ships…")

    def _edit_fleet(self, btn):
        from .plan import MissionPrefs
        prefs = MissionPrefs()
        got = FleetDialog(self, prefs.fleet, set(prefs.cargo)).choose()
        if got is not None:
            prefs.set_fleet(got)
            self._fleet_text(btn)

    NIGHT_MODES = (("off", "Off"), ("on", "On"), ("schedule", "On a schedule"))

    def _night_box(self):
        st = night.load()
        self.night_mode = QComboBox()
        for key, name in self.NIGHT_MODES:
            self.night_mode.addItem(name, key)
        self.night_mode.setCurrentIndex(max(0, self.night_mode.findData(st["mode"])))
        self.night_color = QComboBox()
        for c in night.COLORS:
            self.night_color.addItem(c.title(), c)
        self.night_color.setCurrentIndex(max(0, self.night_color.findData(st["color"])))
        self.night_shades = dict(st["colors"])
        self.night_shade = QPushButton("Shade…")
        self.night_shade.clicked.connect(self._pick_shade)
        reset = QPushButton("Default")
        reset.clicked.connect(self._reset_shade)
        self.night_start, self.night_end = QTimeEdit(), QTimeEdit()
        for w, v in ((self.night_start, st["start"]), (self.night_end, st["end"])):
            w.setDisplayFormat("HH:mm")
            w.setTime(QTime.fromString(v, "HH:mm"))
            w.timeChanged.connect(self._save_night)
        self.night_mode.currentIndexChanged.connect(self._save_night)
        self.night_color.currentIndexChanged.connect(self._save_night)
        colour = QHBoxLayout()
        colour.addWidget(self.night_color, 1)
        colour.addWidget(self.night_shade)
        colour.addWidget(reset)
        hours = QHBoxLayout()
        hours.addWidget(self.night_start)
        hours.addWidget(QLabel("to"))
        hours.addWidget(self.night_end)
        hours.addStretch(1)
        self.night_now = QLabel()
        f = QFormLayout()
        f.addRow("Night lighting", self.night_mode)
        f.addRow("Colour", colour)
        f.addRow("On from", hours)
        f.addRow("", self.night_now)
        g = QGroupBox("Night lighting on the Edge (applied at once)")
        g.setLayout(f)
        self._night_ui()
        return g

    def _night_settings(self):
        return {"mode": self.night_mode.currentData(), "color": self.night_color.currentData(),
                "start": self.night_start.time().toString("HH:mm"),
                "end": self.night_end.time().toString("HH:mm"),
                "colors": dict(self.night_shades)}

    def _save_night(self):
        try:
            night.save(self._night_settings())
        except OSError as e:
            QMessageBox.warning(self, "Night lighting", f"Couldn't save: {e}")
        self._night_ui()

    def _pick_shade(self):
        c = self.night_color.currentData()
        got = QColorDialog.getColor(QColor(self.night_shades[c]), self, f"Night lighting: {c.title()}")
        if got.isValid():
            self.night_shades[c] = got.name()
            self._save_night()

    def _reset_shade(self):
        c = self.night_color.currentData()
        self.night_shades[c] = night.DEFAULT_COLORS[c]
        self._save_night()

    def _night_ui(self):
        st = self._night_settings()
        shade = st["colors"][st["color"]]
        self.night_shade.setStyleSheet(f"QPushButton {{ background: {shade}; color: #000; }}")
        sched = st["mode"] == "schedule"
        self.night_start.setEnabled(sched)
        self.night_end.setEnabled(sched)
        on = night.tint(settings=night._clean(st)) is not None
        self.night_now.setText("Night lighting now" if on else "Day lighting now")

    # -- log --
    def _log_tab(self):
        from .app import RING
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        self.log_filter = QComboBox()
        self.log_filter.addItem("Everything", logging.DEBUG)
        self.log_filter.addItem("Warnings and errors", logging.WARNING)
        self.log_filter.currentIndexChanged.connect(self._log_rerender)
        row.addWidget(QLabel("Show"))
        row.addWidget(self.log_filter)
        row.addStretch(1)
        row.addWidget(_label(str(paths.LOG_FILE), wrap=False, muted=True))
        lay.addLayout(row)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setStyleSheet("font-family: monospace;")
        self.log_view.setMinimumHeight(180)
        lay.addWidget(self.log_view, 1)
        self._pending = []
        RING.listeners.append(lambda lvl, text: self._pending.append((lvl, text)))
        t = QTimer(self)
        t.timeout.connect(self._log_flush)
        t.start(300)
        self._log_rerender()
        return w

    def _log_line(self, lvl, text):
        if lvl < self.log_filter.currentData():
            return
        color = "#e5534b" if lvl >= logging.ERROR else "#d29922" if lvl >= logging.WARNING \
            else "#8b949e" if lvl < logging.INFO else None
        esc = text.replace("&", "&amp;").replace("<", "&lt;")
        self.log_view.appendHtml(f"<span style='color:{color}'>{esc}</span>" if color else esc)

    def _log_flush(self):
        items, self._pending = self._pending, []
        for lvl, text in items:
            self._log_line(lvl, text)

    def _log_rerender(self):
        from .app import RING
        self.log_view.clear()
        self._pending = []
        for lvl, text in list(RING.lines):
            self._log_line(lvl, text)
