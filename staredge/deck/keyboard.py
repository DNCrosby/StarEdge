"""Key combos from the decks, sent to the focused window.

Combos are written like "n", "lalt+n", "f1", "wheelup", "mouse1". The
platform backend's KeySender presses them (Linux: a virtual keyboard);
presses run on a worker thread so deck callbacks never block.
"""
import logging
import queue
import threading

from .. import platform as plat

log = logging.getLogger(__name__)


class Keyboard:
    """enabled off: presses are only logged. problem: why keys can't be sent
    at all (no access, or not made for this system yet), or None."""

    def __init__(self, enabled=True):
        self.enabled = enabled
        self.problem = None
        self.sender = None
        self.q = queue.Queue()
        self._open()
        threading.Thread(target=self._worker, daemon=True, name="deck-keys").start()

    def _open(self):
        if not self.enabled or self.sender is not None or self.problem:
            return
        if not hasattr(plat, "KeySender"):
            self.problem = "sending keys isn't made for this system yet"
        else:
            try:
                self.sender = plat.KeySender()
            except Exception as e:
                self.problem = str(e)
        if self.problem:
            log.warning("decks: %s", self.problem)

    def enable(self, on):
        self.enabled = on
        if on:
            self.problem = None         # try again: access may have been given
        self._open()

    def send(self, combo, hold=0.08, gap=0.01):
        """Queue a press of `combo`, held for `hold` seconds, then `gap` s idle."""
        self.q.put((combo, hold, gap))

    def _worker(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            combo, hold, gap = item
            if not self.enabled or self.sender is None:
                log.info("(keys off) would press %s for %.2fs", combo, hold)
                continue
            try:
                self.sender.press(combo, hold, gap)
            except Exception:
                log.exception("sending %s failed", combo)

    def close(self):
        """After the presses still waiting: a key is never left held down."""
        def end():
            sender, self.sender = self.sender, None
            if sender is not None:
                sender.close()
        self.enabled = False
        self.q.put(None)
        for t in threading.enumerate():
            if t.name == "deck-keys":
                t.join(timeout=2)
        end()
