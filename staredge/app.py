"""StarEdge: Star Citizen telemetry on the Corsair Xeneon Edge and Stream Decks.

    staredge                      # live: telemetry, the Edge, the overlay, hotkeys
    staredge --demo               # synthetic telemetry, no game needed
    staredge --edge-window        # no Edge? its pages in an ordinary window
    staredge overlay ...          # the overlay alone (StarEdge starts it itself)

One process: the telemetry and Game.log readers on threads, the Edge window,
the control window and the tray icon on Qt's main thread, hotkeys from the
platform backend's listener, the Stream Decks on a thread of their own. The overlay over the game is a second process
(on Linux it must be an X11 window), fed through serverhud.py's file.
"""
import argparse
import collections
import faulthandler
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
from pathlib import Path

from . import paths, settings as settings_mod
from . import platform as plat

log = logging.getLogger("staredge")
PACKAGE_DIR = Path(__file__).resolve().parent


# ---- logging -----------------------------------------------------------------
class RingHandler(logging.Handler):
    """Keeps the last lines for the control window's Log tab."""

    def __init__(self, n=4000):
        super().__init__()
        self.lines = collections.deque(maxlen=n)
        self.listeners = []
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s",
                                            "%H:%M:%S"))

    def emit(self, record):
        try:
            item = (record.levelno, self.format(record))
        except Exception:
            return
        self.lines.append(item)
        for fn in list(self.listeners):
            try:
                fn(*item)
            except Exception:
                pass


RING = RingHandler()


def setup_logging(verbose, log_file):
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    if sys.stdout is not None:                 # none in a windowed Windows build
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(fmt)
        root.addHandler(console)
    root.addHandler(RING)
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3,
                                                  encoding="utf-8")
        fh.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
        root.addHandler(fh)
        faulthandler.enable(open(log_file, "a", buffering=1, encoding="utf-8"))
    sys.excepthook = lambda *exc: log.critical("uncaught exception", exc_info=exc)
    threading.excepthook = lambda a: log.critical(
        "uncaught exception in thread %s", a.thread.name if a.thread else "?",
        exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


# ---- arguments -----------------------------------------------------------------
def parse_args(argv):
    ap = argparse.ArgumentParser(prog="staredge", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo", action="store_true", help="synthetic telemetry, no game needed")
    ap.add_argument("--ship", default="DRAK_Cutlass_Black", help="ship class used by --demo")
    ap.add_argument("--channel", help="game channel: auto, LIVE, PTU, ...")
    ap.add_argument("--game-root", help="Star Citizen's folder (the one holding LIVE, PTU)")
    ap.add_argument("--address", help="telemetry host:port")
    ap.add_argument("--display", help="where the Edge's pages go: auto (the Xeneon Edge), "
                                      "a monitor's name (a bar on it), window, off")
    ap.add_argument("--edge-screen", dest="display", help=argparse.SUPPRESS)
    ap.add_argument("--edge-window", action="store_const", const="window", dest="display",
                    help="its pages in an ordinary window (same as --display window)")
    ap.add_argument("--no-edge", action="store_const", const="off", dest="display",
                    help="no Edge display (same as --display off)")
    ap.add_argument("--rotation", choices=("auto", "0", "90", "180", "270"), help="bar rotation")
    ap.add_argument("--dock", choices=("top", "bottom", "center", "left", "right", "top-left",
                                           "top-right", "bottom-left", "bottom-right"),
                    help="bar position on its monitor")
    ap.add_argument("--size", choices=("auto", "100", "75", "50", "33", "25"),
                    help="how much of the monitor's width the bar takes, %%")
    ap.add_argument("--background", choices=("black", "desktop"),
                    help="the rest of the bar's monitor: black, or the desktop")
    ap.add_argument("--no-uex", action="store_true", help="no UEX cargo market")
    ap.add_argument("--no-download", action="store_true", help="nothing from the Star Citizen wiki")
    ap.add_argument("--no-log", action="store_true", help="don't read Game.log extras")
    ap.add_argument("--ocr", action="store_true", help="read the game screen with OCR")
    ap.add_argument("--overlay", choices=settings_mod.CORNERS, help="overlay corner")
    ap.add_argument("--no-overlay", action="store_true", help="no overlay over the game")
    ap.add_argument("--no-hotkeys", action="store_true", help="don't listen for hotkeys")
    ap.add_argument("--decks", action=argparse.BooleanOptionalAction, default=None,
                    help="use the Stream Decks, or not, this run")
    ap.add_argument("--hidden", action="store_true", help="start in the tray")
    ap.add_argument("--log-file", default=str(paths.LOG_FILE), help="'' for none")
    ap.add_argument("-v", "--verbose", action="store_true")
    return ap.parse_args(argv)


def effective(args):
    """The settings with this run's flags on top."""
    s = settings_mod.load()
    if args.channel:
        s["channel"] = args.channel
    if args.game_root:
        s["game_root"] = args.game_root
    if args.address:
        s["address"] = args.address
    if args.display:
        s["display"], s["edge_on"] = args.display, True      # asked for: on, this run
    if args.rotation:
        s["bar_rotation"] = args.rotation
    if args.dock:
        s["bar_dock"] = args.dock
    if args.size:
        s["bar_size"] = args.size
    if args.background:
        s["bar_background"] = args.background
    if args.no_uex:
        s["uex"] = False
    if args.no_download:
        s["download"] = False
    if args.no_log:
        s["game_log"] = False
    if args.ocr:
        s["ocr"] = True
    if args.overlay:
        s["overlay"], s["overlay_corner"] = True, args.overlay
    if args.no_overlay:
        s["overlay"] = False
    if args.no_hotkeys:
        s["hotkeys"] = False
    if args.decks is not None:
        s["decks"] = args.decks
    if args.verbose:
        s["verbose"] = True
    return s


def self_command(*more):
    """How to start StarEdge again (the overlay, a restart), frozen or not."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *more]
    return [sys.executable, "-m", "staredge", *more]


TOUCH_OFFER_MS = 4000           # the pages are up by then
SCREENS_SETTLE_MS = 1500        # monitors come and go in several steps


# ---- the app ---------------------------------------------------------------------
class App:
    def __init__(self, args, qapp):
        from PySide6.QtCore import QObject, QTimer, Signal

        self.args, self.qapp = args, qapp
        self.settings = s = effective(args)
        paths.set_game_root(s["game_root"] or None)
        self.channel = paths.AutoChannel(s["channel"])
        self.edge = self.uex = self.catalog = self.items = None
        self.overlay_proc = None
        self.edge_note = ""
        self.reminded = set()            # contracts whose reminder was shown (plan.just_taken)
        self.edge_at = self.edge_shown = None      # where the pages are; called when they come up
        log.info("StarEdge starting on %s (game folder %s, channel %s)", plat.NAME,
                 paths.game_root(), self.channel())

        # hotkey presses arrive on the listener's thread: run them on Qt's
        class Bridge(QObject):
            call = Signal(object)
        self.bridge = Bridge()
        self.bridge.call.connect(lambda fn: fn())

        from . import sound, units
        sound.configure(self.settings)
        units.use(self.settings["units"])
        self._start_data()
        self._watch_screens()
        self._start_edge()
        self._start_overlay()
        self._start_scan()
        self._start_hotkeys()
        from .deck.manager import Decks
        self.decks = Decks(self)
        if s["decks"]:
            self.decks.start()

        self.timer = QTimer()
        self.timer.timeout.connect(self.tick)
        self.timer.start(500)

    # -- game data --
    def _start_data(self):
        from .state import GameState
        from .telemetry import Schema, TelemetryClient, ensure_schema, game_log
        s = self.settings
        self.extras = None
        if s["game_log"] and not self.args.demo:
            from .gamelog import LogExtras, LogFollower
            self.extras = LogExtras(lookup_cargo=s["download"])
            self.extras.remember()
            LogFollower(lambda: game_log(self.channel()), self.extras).start()
        screen = self.screen = None
        if s["ocr"] and not self.args.demo:
            from importlib.util import find_spec
            if find_spec("rapidocr"):          # on by default, but not in every download
                from .ocr import ScreenExtras
                screen = self.screen = ScreenExtras()
            else:
                log.info("ocr: not installed (the -ocr download, or requirements-ocr.txt)")
        jumps = None
        if self.args.demo:
            from .demo import DemoScreen, demo_extras
            self.extras = demo_extras(fresh=True)
            screen = self.screen = DemoScreen()
        if not self.args.demo:
            from .qtlog import Recorder
            jumps = Recorder()
        self.state = GameState(self.extras, screen, jumps)
        if screen is not None and not self.args.demo:
            from .ocr import ScreenReader
            ScreenReader(self.state, screen).start()
            if self.extras is not None:        # payouts and pickups off the contract page
                from .contractshot import ContractShot
                self.extras.hooks.append(ContractShot().feed)
        from . import commands, edgectl, hudstate
        edgectl.extras = self.extras
        hudstate.begin(s["hud_start"], self.args.demo)

        def run_command(cid):
            """From a touch: the page shows the result, so only warnings toast."""
            commands.BY_ID[cid].run(self)
            if edgectl.toast is not None and edgectl.toast[2] != "warn":
                edgectl.toast = None
        edgectl.run_command = run_command

        def on_status(st):
            self.state.set_status(st)
            log.info("telemetry: %s", st)

        if self.args.demo:
            from .demo import DemoFeed
            ch = "LIVE" if s["channel"] == "auto" else s["channel"]
            try:
                schema = Schema(ensure_schema(ch))
            except FileNotFoundError as e:
                log.error("demo: %s", e)
                self.feed = None
                return
            self.feed = DemoFeed(schema, self.state.apply, on_status, ship=self.args.ship)
        else:
            self.feed = TelemetryClient(self.state.apply, on_status, self.channel,
                                        s["address"] or None, None)
        self.feed.start()
        if self.extras is not None and not self.args.demo:
            from . import whereabouts
            whereabouts.Feeder(self.state).start()

    def _uex(self):
        """The UEX prices the Edge and the scan panel share, or None (off)."""
        if self.uex is None and self.settings["uex"]:
            from .uex import UexTrade
            self.uex = UexTrade()
        return self.uex

    def _page_data(self):
        """What the pages show besides telemetry; returns the prices."""
        s = self.settings
        uex = self._uex()
        if uex is not None and self.catalog is None:
            from .fleet import Catalog
            self.catalog = Catalog(fetch=s["download"])
        if self.items is None:
            from .items import Items
            self.items = Items(enabled=s["download"])
        return uex

    def make_view(self):
        """The Edge's pages for the control window (edgetab.py)."""
        from .edge import View
        return View(self._page_data(), self.catalog, self.items)

    # -- the Edge --
    def _start_edge(self):
        """The Edge's pages: on the Edge, as a bar on another monitor, in a
        window, or nowhere (bar.py); the overlay and hotkeys work either way."""
        s = self.settings
        from . import bar
        if not s["edge_on"]:
            self.edge_note = "switched off: the overlay and hotkeys only"
            log.info("edge: %s", self.edge_note)
            return
        placement, windowed, self.edge_note = bar.resolve(self.qapp, s)
        log.info("edge: %s", self.edge_note)
        if placement is None and not windowed:
            return
        from . import edge as edgemod, winplace
        uex = self._page_data()
        self.edge = edgemod.EdgeWindow(self.state, placement, uex, self.catalog, self.items,
                                       windowed=bool(windowed), rail=self._rail(),
                                       screen=self.qapp.primaryScreen())
        self.edge_at = self._place_key(placement)
        winplace.pages = placement and (placement.screen.name(), placement.window)
        self.edge.touched = self._edge_shown
        self._edge_shown()

    def _rail(self):
        """Where the pages' touch buttons go: nowhere while a Stream Deck XL is
        on, whose red column does the same."""
        decks = getattr(self, "decks", None)         # made after the Edge
        c = decks.controller if decks is not None else None
        return "off" if c is not None and c.xl is not None else self.settings["touch_buttons"]

    @staticmethod
    def _place_key(pl):
        """What tells one place for the pages from another."""
        return pl and (pl.screen.name(), pl.window.getRect(), pl.bar.getRect(), pl.rotation)

    def _edge_shown(self):
        if self.edge_shown is not None:
            self.edge_shown()

    def _watch_screens(self):
        """The Edge may be plugged in, or wake up, after StarEdge starts, and
        go to sleep or change its size while it runs."""
        from PySide6.QtCore import QTimer
        self.screens_timer = QTimer()
        self.screens_timer.setSingleShot(True)
        self.screens_timer.setInterval(SCREENS_SETTLE_MS)
        self.screens_timer.timeout.connect(self._screens_settled)

        def watch(sc):
            sc.geometryChanged.connect(lambda _g: self.screens_timer.start())
        for sc in self.qapp.screens():
            watch(sc)
        self.qapp.screenAdded.connect(lambda sc: (watch(sc), self.screens_timer.start()))
        self.qapp.screenRemoved.connect(self._screen_gone)

    def _screen_gone(self, sc):
        """The pages' screen went: close them, or they'd land on another one."""
        if self.edge is not None and self.edge.pl is not None and self.edge.pl.screen is sc:
            log.info("edge: its screen (%s) is gone", sc.name())
            self._close_edge()
        self.screens_timer.start()

    def _screens_settled(self):
        """The monitors changed: put the pages where they belong now."""
        if getattr(self, "_down", False) or not self.settings["edge_on"]:
            return
        from . import bar
        placement, windowed, note = bar.resolve(self.qapp, self.settings)
        if windowed or (self.edge is None) == (placement is None) and (
                placement is None or self._place_key(placement) == self.edge_at):
            self.edge_note = note
            return
        self._close_edge()
        self._start_edge()

    def _close_edge(self):
        if self.edge is None:
            return
        import shiboken6
        from . import edgectl
        from . import winplace
        winplace.pages = None
        self.edge.close()                # gives a docked bar's strip back
        shiboken6.delete(self.edge)
        self.edge = None
        edgectl.active, edgectl.market = False, None

    def set_edge(self, on):
        """The Edge display on or off, at once and for next time; off leaves
        the overlay and the hotkeys. True when it's showing afterwards."""
        self.settings["edge_on"] = on
        saved = settings_mod.load()
        saved["edge_on"] = on
        try:
            settings_mod.save(saved)
        except OSError as e:
            log.warning("settings: can't save: %s", e)
        self._close_edge()
        self._start_edge()
        return self.edge is not None

    # -- the overlay --
    def _start_overlay(self):
        from . import serverhud
        s = self.settings
        if not s["overlay"]:
            return
        serverhud.enabled = True
        serverhud.corner = s["overlay_corner"]
        serverhud.scale = s["hud_scale"]
        serverhud.moved = [s["hud_out"], s["hud_up"]]
        serverhud.write()
        cmd = self_command("overlay", "--channel", s["channel"], "--corner", s["overlay_corner"],
                           "--follow-app")
        if self.args.demo:
            cmd.append("--demo")
        if s["game_root"]:
            cmd += ["--game-root", s["game_root"]]
        if not s["download"]:
            cmd.append("--no-download")
        kw = {}
        if sys.platform == "win32":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self.overlay_proc = subprocess.Popen(cmd, cwd=str(PACKAGE_DIR.parent), **kw)
            log.info("overlay: started (PID %d, %s)", self.overlay_proc.pid, s["overlay_corner"])
        except OSError as e:
            log.warning("overlay: can't start: %s", e)

    def _start_scan(self):
        """What a scan signature is, on the overlay: read by OCR."""
        if self.overlay_proc is None or self.screen is None:
            return
        from . import scanhud
        scanhud.Feeder(self.state, self._uex()).start()
        scanhud.enabled = True

    def overlay_state(self):
        if not self.settings["overlay"]:
            return "off"
        if self.overlay_proc is None:
            return "didn't start"
        code = self.overlay_proc.poll()
        return "running" if code is None else f"stopped (exit {code})"

    # -- hotkeys --
    def _start_hotkeys(self):
        from .hotkeys import Dispatcher
        self.listener = plat.HotkeyListener(lambda combo: self.dispatcher.fire(combo))
        self.dispatcher = Dispatcher(self, self.listener, self.bridge.call.emit)
        if self.settings["hotkeys"]:
            self.dispatcher.start()
        else:
            self.listener.status = "off in the options"

    def tick(self):
        from . import edgectl, hudstate, serverhud
        from .plan import just_taken
        snap = self.state.snapshot()
        serverhud.sample(snap)          # writes the overlay's file while it runs
        hudstate.track()
        if self.edge is not None:
            self.edge.view.rail = self._rail()
        # one at a time: of several contracts taken together, the one that can't be done
        new = just_taken(snap.route, self.reminded)
        if new:
            r = max(new, key=lambda r: (r.bad, not r.ok))
            edgectl.flash(r.title, r.text, "on" if r.ok else "alert" if r.bad else "warn", seconds=20 if r.bad else 12)
        if self.settings["hotkeys"]:
            self.dispatcher.reload_if_changed()

    def shutdown(self, restart=False):
        if getattr(self, "_down", False):
            return
        self._down = True
        log.info("StarEdge stopping")
        from . import hudstate
        hudstate.end(restart)
        self.timer.stop()
        from . import sound
        sound.stop()
        if self.edge is not None:        # first: it's what you see
            self._close_edge()
        self.decks.stop()                # before the telemetry they show
        try:
            self.dispatcher.stop()
        except Exception:
            pass
        if self.feed is not None:
            self.feed.stop()
        if self.overlay_proc is not None and self.overlay_proc.poll() is None:
            self.overlay_proc.terminate()
            try:
                self.overlay_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.overlay_proc.kill()

    def quit(self):
        """Stop, then leave Qt's loop. In this order: qapp.quit() closes the
        windows first, and the Edge drawing its next frame after that crashes
        in Qt's Wayland code."""
        self.shutdown()
        self.qapp.quit()

    def restart(self, demo=None):
        """Start again with the saved settings (same flags); demo: into the
        demo (True) or out of it (False)."""
        self.shutdown(restart=True)
        argv = sys.argv[1:]
        if demo is not None:
            argv = [a for a in argv if a != "--demo"] + ["--demo"] * demo
        env = dict(os.environ)
        if getattr(self.args, "qpa_set", False):             # ours, for the display it had (app_qpa)
            env.pop("QT_QPA_PLATFORM", None)
        subprocess.Popen(self_command(*argv), cwd=str(PACKAGE_DIR.parent), env=env)
        self.qapp.quit()


def load_fonts():
    """Fonts shipped with StarEdge (staredge/fonts/*.ttf: DejaVu on Windows,
    which the Edge is drawn in and Windows doesn't have)."""
    from PySide6.QtGui import QFontDatabase
    for f in sorted((PACKAGE_DIR / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    paths.find_certificates()
    if argv and argv[0] == "overlay":
        from . import overlay
        return overlay.main(argv[1:])
    if argv and argv[0] == "item-art":          # pictures from the game's models
        from . import gamemodels
        return gamemodels.main(argv[1:])
    if argv and argv[0] == "pair-touch" and hasattr(plat, "pair_touch"):    # as administrator
        return plat.pair_touch(argv[1:])
    if argv and argv[0] == "self-test":
        from . import selftest
        return selftest.main(argv[1:])
    if argv[:2] == ["set", "ocr"]:             # the Windows installer: OCR was ticked
        values = settings_mod.load()
        values["ocr"] = argv[2:] != ["off"]
        settings_mod.save(values)
        return 0
    args = parse_args(argv)
    s = effective(args)
    setup_logging(s["verbose"], Path(args.log_file) if args.log_file else None)
    if hasattr(plat, "migrate"):
        copied = plat.migrate(paths.CONFIG_DIR, paths.CACHE_DIR)
        if copied:
            log.info("brought over sc-deck's settings: %s", ", ".join(copied))

    args.qpa_set = False
    if hasattr(plat, "app_qpa") and plat.app_qpa(s) and "QT_QPA_PLATFORM" not in os.environ:
        os.environ["QT_QPA_PLATFORM"] = plat.app_qpa(s)
        args.qpa_set = True
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    qapp = QApplication(["StarEdge"])
    qapp.setApplicationName("StarEdge")
    qapp.setDesktopFileName("staredge")
    qapp.setQuitOnLastWindowClosed(False)
    qapp.setWindowIcon(QIcon(str(PACKAGE_DIR / "icon.png")))
    load_fonts()

    from . import bar
    bar.touch_from = s["touch_from"]
    app = App(args, qapp)
    if hasattr(plat, "claim_touch"):        # after the pages: they may be on a screen picked by hand
        plat.claim_touch()
    from .control import ControlWindow
    win = ControlWindow(app)
    from .stacking import Above
    win.above = Above(win, app)
    if not (args.hidden or s["start_hidden"]):
        win.show()
        if hasattr(plat, "touch_offer"):
            from PySide6.QtCore import QTimer
            QTimer.singleShot(TOUCH_OFFER_MS, win.offer_touch)

    import signal
    from PySide6.QtCore import QTimer
    # Not straight from the handler: it can interrupt the Edge halfway through
    # a frame, and the window would be gone when it goes on.
    signal.signal(signal.SIGINT, lambda *_: QTimer.singleShot(0, app.quit))
    signal.signal(signal.SIGTERM, lambda *_: QTimer.singleShot(0, app.quit))
    pulse = QTimer()                 # let Python see signals while Qt runs
    pulse.timeout.connect(lambda: None)
    pulse.start(250)
    try:
        return qapp.exec()
    finally:
        app.shutdown()
        if win.tray is not None:
            win.tray.hide()              # else Windows keeps the icon until hovered
