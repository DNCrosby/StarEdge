"""Runs the Stream Decks beside the rest of StarEdge.

On and off at once from the Stream Decks tab. The decks have their own
thread: it waits for them to be plugged in, draws them, and starts over when
they're pulled out. Without a deck, or with the option off, nothing of this
is loaded into the rest of the app.
"""
import logging
import threading

from .. import platform as plat

log = logging.getLogger(__name__)

RETRY_S = 5.0           # between looks for a deck


class Decks:
    def __init__(self, app):
        self.app = app
        self.controller = None       # controller.Controller while a deck is connected
        self.status = "off"
        self.keyboard = self.accept = self.fetcher = None
        self._thread = self._stop = None

    @property
    def running(self):
        return self._thread is not None

    # -- on and off --
    def start(self):
        if self.running:
            return
        from .actions import GameInput
        from .keyboard import Keyboard
        from .layout import GAME_ACTIONS
        from ..telemetry import TelemetryClient
        feed = self.app.feed
        self.keyboard = GameInput(Keyboard(self._send()),
                                  feed if isinstance(feed, TelemetryClient) else None, GAME_ACTIONS)
        self.set_autoaccept()
        if self.app.settings["download"] and self.fetcher is None:
            from .pictures import AutoFetcher
            self.fetcher = AutoFetcher()
            self.fetcher.start()
        self.status = "looking for a Stream Deck"
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), daemon=True,
                                        name="decks")
        self._thread.start()
        log.info("decks: on, keys %s", "sent to the focused window" if self._send() else "off")

    def stop(self):
        if not self.running:
            return
        self._stop.set()
        self._thread.join(timeout=4)
        if self._thread.is_alive():
            log.warning("decks: still busy, leaving them")
        self._thread = None
        self._drop_autoaccept()
        self.keyboard.close()
        self.keyboard, self.status = None, "off"
        log.info("decks: off")

    def _send(self):
        """Keys go to the game: never in the demo."""
        return self.app.settings["deck_keys"] and not self.app.args.demo

    # -- settings that apply at once --
    def set_keys(self):
        if self.running:
            self.keyboard.keyboard.enable(self._send())
            self.keyboard.enabled = self._send()
            self.set_autoaccept()

    def set_brightness(self):
        c = self.controller
        if c is not None:
            try:
                c.set_brightness(self.app.settings["deck_brightness"])
            except Exception as e:           # pulled out just now
                log.info("decks: brightness: %s", e)

    def set_side(self):
        c = self.controller
        if c is not None:
            c.side = self.app.settings["deck_side"]

    def set_autoaccept(self):
        self._drop_autoaccept()
        s, extras = self.app.settings, self.app.extras
        if s["deck_autoaccept"] and self._send() and extras is not None:
            from .autoaccept import AutoAccept
            self.accept = AutoAccept(self.keyboard.keyboard)
            extras.hooks.append(self.accept.feed)
            log.info("decks: shared contracts are accepted by themselves")

    def _drop_autoaccept(self):
        if self.accept is not None:
            hooks = self.app.extras.hooks
            self.app.extras.hooks = [h for h in hooks if h != self.accept.feed]
            self.accept.stop()
            self.accept = None

    @property
    def problem(self):
        """Why keys can't be sent, or None."""
        return self.keyboard.keyboard.problem if self.running else None

    # -- the thread --
    def _run(self, stop):
        said = None
        while not stop.is_set():
            why = self._session(stop)
            if stop.is_set():
                break
            self.status = why
            if why != said:                  # once, not every few seconds
                said = why
                log.info("decks: %s", why)
            stop.wait(RETRY_S)

    def _session(self, stop):
        """Drive the decks until they go or `stop`; returns why there are none."""
        rival = getattr(plat, "deck_rival", lambda: None)()
        if rival:
            return rival
        try:
            from StreamDeck.DeviceManager import ProbeError
            from StreamDeck.Transport.Transport import TransportError
        except ImportError:
            return "the streamdeck library isn't installed (pip install streamdeck)"
        from . import layout
        from .controller import Controller, NoDeck
        ctl = None
        try:
            ctl = Controller(layout, self.app.state, self.keyboard,
                             self.app.settings["deck_brightness"], self.fetcher,
                             self.app.bridge.call.emit, self.app.settings["deck_side"])
            self.controller, self.status = ctl, "connected: " + ", ".join(ctl.names())
            log.info("decks: %s", self.status)
            ctl.run(stop)
            return ""
        except NoDeck as e:
            return str(e)
        except ProbeError:
            return "the hidapi library isn't installed (see docs/STREAMDECK.md)"
        except (TransportError, OSError) as e:
            return f"lost the connection ({e})"
        except Exception:
            log.exception("decks: stopped")
            return "failed (see log); trying again"
        finally:
            self.controller = None
            if ctl is not None:
                ctl.close()
