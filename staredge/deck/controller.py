"""Drives the Stream Deck XL (paged) and Stream Deck + (fixed keys, dials,
touch strip) from the game state and layout.py."""
import logging
import threading
import time

from StreamDeck.DeviceManager import DeviceManager
from StreamDeck.Devices.StreamDeck import DialEventType, TouchscreenEventType
from StreamDeck.ImageHelpers import PILHelper
from StreamDeck.Transport.Transport import TransportError

from .. import edgectl, night
from . import backdrop
from .notices import NoticeBoard
from .render import BLANK, Face, draw_face, draw_notice, draw_strip

log = logging.getLogger(__name__)
PRESS_FLASH_S = 0.15


class NoDeck(Exception):
    """Nothing to drive: none connected, or none that can be opened."""


class Controller:
    """call(fn): run fn on the app's thread, where the panels, the Edge and the
    settings are changed; the decks' own threads only press keys and draw."""

    def __init__(self, layout, state, keyboard, brightness=60, fetcher=None,
                 call=lambda fn: fn(), side="left"):
        self.side = side            # where the XL's Edge mode keys are: left / right
        self.call = call
        self.fetcher = fetcher      # pictures.AutoFetcher or None
        self.layout = layout
        self.state = state
        self.keyboard = keyboard
        self.brightness = brightness
        self.manual_page = None
        self.page_name = "offline"
        self._last_auto = None
        self._pressed = {}           # (deck id, key) -> time
        self._last_input = 0.0       # last key press / dial turn, for sub-page timeout
        self._shown = {}             # (deck id, key) -> Face
        self._lock = threading.Lock()
        self._snap = None
        self.tint = None             # night lighting colour, or None
        self.images = {}             # ("xl" / "plus", key) or "strip" -> the picture drawn last
        self.xl = self.plus = None
        denied = None
        for d in DeviceManager().enumerate():
            try:
                d.open()
            except TransportError as e:
                denied = e
                continue
            try:
                if d.dial_count() and self.plus is None:
                    self.plus = d
                elif not d.dial_count() and d.is_visual() and d.key_count() >= 15 and self.xl is None:
                    self.xl = d
                else:
                    d.close()
                    continue
                d.reset()
            except TransportError as e:
                denied = e
                self.xl, self.plus = (None if x is d else x for x in (self.xl, self.plus))
        if not self.decks:
            raise NoDeck(f"a Stream Deck is connected but can't be opened ({denied}): see "
                         "docs/STREAMDECK.md" if denied else "none connected")
        try:
            self.set_brightness(self.brightness)
        except TransportError:
            self.close()
            raise
        for d in self.decks:
            d.set_key_callback(self._on_key)
        # pilot notices across the + touch strip (layout.NOTICES = False: off)
        self.notices = NoticeBoard() if self.plus and getattr(layout, "NOTICES", True) else None
        if self.plus:
            self.plus.set_dial_callback(self._on_dial)
            self.plus.set_touchscreen_callback(self._on_touch)

    def do(self, fn):
        def safely():
            try:
                fn()
            except Exception:
                log.exception("deck key failed")
        self.call(safely)

    def command(self, cid):
        """Run one of commands.py's (the hotkeys' commands)."""
        self.do(lambda: edgectl.run_command(cid))

    def names(self):
        return [f"{d.deck_type()} ({d.key_count()} keys)" for d in self.decks]

    @property
    def decks(self):
        return [d for d in (self.xl, self.plus) if d]

    # ---- pages -------------------------------------------------------------
    def set_manual(self, page):
        with self._lock:
            self.manual_page = page
            self._last_input = time.monotonic()

    def set_auto(self):
        with self._lock:
            self.manual_page = None

    def pages(self):
        """Pages that fit the current situation (for manual cycling)."""
        if self._snap is None:
            return list(self.layout.PAGE_ORDER)
        return self.layout.relevant_pages(self._snap) or [self.page_name]

    @property
    def dials(self):
        return self.layout.dials_for(self.page_name)

    def next_page(self, step=1):
        order = self.pages()
        with self._lock:
            cur = self.manual_page or self.page_name
            i = order.index(cur) if cur in order else -1
            j = i + step
            # stepping past either end goes back to automatic switching
            self.manual_page = None if not 0 <= j < len(order) else order[j]

    def set_brightness(self, pct):
        self.brightness = max(5, min(100, int(pct)))
        for d in self.decks:
            with d:
                d.set_brightness(self.brightness)

    # ---- input -------------------------------------------------------------
    def _key_obj(self, deck, key):
        if deck is self.plus:
            keys = self.layout.plus_keys_for(self.page_name)
        else:
            keys = self.layout.xl_keys(self.page_name, self.side)
        return keys[key] if key < len(keys) else None

    def _on_key(self, deck, key, down):
        if not down:
            return
        k = self._key_obj(deck, key)
        if k is None:
            return
        self._pressed[(id(deck), key)] = self._last_input = time.monotonic()
        try:
            k.press(self)
        except Exception:
            log.exception("key %d press failed", key)

    def _on_dial(self, deck, dial, event, value):
        dials = self.dials
        if dial >= len(dials):
            return
        self._last_input = time.monotonic()
        try:
            if event == DialEventType.TURN:
                dials[dial].turn(self, value)
            elif event == DialEventType.PUSH and value:
                dials[dial].push(self)
        except Exception:
            log.exception("dial %d failed", dial)

    def _on_touch(self, deck, event, value):
        if self.notices and self.notices.current(self._snap):
            # a notice is up: a touch dismisses it rather than pushing a dial
            if event in (TouchscreenEventType.SHORT, TouchscreenEventType.LONG):
                self.notices.dismiss()
            return
        if event == TouchscreenEventType.SHORT and self.dials:
            w = deck.touchscreen_image_format()["size"][0]
            zone = int(value["x"] * len(self.dials) / w)
            self._on_dial(deck, zone, DialEventType.PUSH, True)

    # ---- output ------------------------------------------------------------
    def _face(self, deck, idx, key, s):
        if key is None:
            return BLANK
        try:
            f = key.face(s, self)
        except Exception:
            log.exception("face for key %d failed", idx)
            f = Face(label="ERR", bg="#5a1e1e")
        t = self._pressed.get((id(deck), idx))
        if t and time.monotonic() - t < PRESS_FLASH_S:
            f = Face(**{**f.__dict__, "border": "#ffffff"})
        return f

    def _draw_keys(self, deck, keys, s, back=(None, None)):
        w, h = deck.key_image_format()["size"]
        path, tiles = back
        for i in range(deck.key_count()):
            k = keys[i] if i < len(keys) else None
            f = self._face(deck, i, k, s)
            if self._shown.get((id(deck), i)) == (f, path, self.tint):
                continue
            tile = tiles[i] if tiles else None
            face = night.apply_pil(draw_face(f, w, h, tile), self.tint)
            self.images["plus" if deck is self.plus else "xl", i] = face
            img = PILHelper.to_native_key_format(deck, face)
            with deck:
                deck.set_key_image(i, img)
            self._shown[(id(deck), i)] = (f, path, self.tint)

    def _backdrop(self, deck, s):
        if self.fetcher and s.ship_class:
            self.fetcher.want(s.ship_class)
        if not self.layout.show_backdrop(s, self.page_name):
            return None, None
        rows, cols = deck.key_layout()
        w, h = deck.key_image_format()["size"]
        return backdrop.for_ship(s.ship_class, cols, rows, w, h)

    def _plus_backdrop(self, s):
        if not self.layout.show_backdrop(s, self.page_name):
            return None, None, None
        kw, _kh = self.plus.key_image_format()["size"]
        sw, sh = self.plus.touchscreen_image_format()["size"]
        return backdrop.for_plus(s.ship_class, kw, sw, sh)

    def _draw_strip(self, s, path=None, back=None):
        n = self.notices.current(s) if self.notices else None
        if n is not None:
            phase = int(time.monotonic() * 2.5) % 2 if n.level == "critical" else 0
            key = ("notice", n.text, n.sub, n.level, n.icon, phase, self.notices.waiting(),
                   self.tint)
            if self._shown.get("strip") == key:
                return
            w, h = self.plus.touchscreen_image_format()["size"]
            img = night.apply_pil(draw_notice(n.text, n.sub, n.level, n.icon, w, h, phase,
                                              self.notices.waiting()), self.tint)
            self.images["strip"] = img
            with self.plus:
                self.plus.set_touchscreen_image(PILHelper.to_native_touchscreen_format(
                    self.plus, img), 0, 0, w, h)
            self._shown["strip"] = key
            return
        faces = []
        for i, dial in enumerate(self.dials):
            try:
                faces.append(dial.face(s, self))
            except Exception:
                log.exception("dial %d face failed", i)
                faces.append(Face(label="ERR"))
        faces = tuple(faces)
        if not faces or self._shown.get("strip") == (faces, path, self.tint):
            return
        fmt = self.plus.touchscreen_image_format()
        w, h = fmt["size"]
        img = self.images["strip"] = night.apply_pil(draw_strip(faces, w, h, back), self.tint)
        img = PILHelper.to_native_touchscreen_format(self.plus, img)
        with self.plus:
            self.plus.set_touchscreen_image(img, 0, 0, w, h)
        self._shown["strip"] = (faces, path, self.tint)

    def refresh(self):
        s = self.state.snapshot()
        self._snap = s
        try:
            self.tint = night.current()     # night lighting: everything in one colour
        except Exception:
            log.exception("night lighting failed")
            self.tint = None
        if self.notices:
            try:
                self.notices.update(s)
            except Exception:
                log.exception("notices failed")
        tick = getattr(self.layout, "tick", None)
        if tick:
            try:
                tick(s, self)       # timed actions (auto ping), whatever page shows
            except Exception:
                log.exception("layout tick failed")
        auto = self.layout.auto_page(s)
        with self._lock:
            if auto != self._last_auto:
                # a change of game state ends a manual override
                self.manual_page = None
                self._last_auto = auto
            sub = getattr(self.layout, "SUBPAGES", ())
            if (self.manual_page in sub and time.monotonic() - self._last_input
                    > getattr(self.layout, "SUBPAGE_TIMEOUT", 20.0)):
                self.manual_page = None      # left open: back to automatic
            self.page_name = self.manual_page or auto
        if self.xl:
            self._draw_keys(self.xl, self.layout.xl_keys(self.page_name, self.side), s,
                            self._backdrop(self.xl, s))
        if self.plus:
            ppath, pkeys, pstrip = self._plus_backdrop(s)
            self._draw_keys(self.plus, self.layout.plus_keys_for(self.page_name), s,
                            (ppath, pkeys))
            self._draw_strip(s, ppath, pstrip)

    def run(self, stop, hz=10):
        """Until `stop` is set; raises TransportError when a deck goes away."""
        period = 1.0 / hz
        while not stop.is_set():
            t0 = time.monotonic()
            for d in self.decks:
                if not d.is_open():             # its reader thread noticed first
                    raise TransportError(f"{d.deck_type()} is gone")
            self.refresh()
            stop.wait(max(0.0, period - (time.monotonic() - t0)))

    def close(self):
        for d in self.decks:
            try:
                with d:
                    d.reset()
                    d.close()
            except Exception:
                pass
