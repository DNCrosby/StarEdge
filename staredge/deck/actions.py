"""Presses from the decks: a game action through telemetry when the game
allows it (5.0 TriggerGameAction), otherwise the keyboard bind.

Game actions don't depend on your keyboard binds or on the game window
having focus. The game only accepts actions from its own allowlist, which it
reports on connect (telemetry.TelemetryClient.actions); anything not on it,
and everything on 4.10, goes through the keyboard as before.
"""
import logging
import queue
import threading

log = logging.getLogger(__name__)

# Statuses where the keyboard might still work (the action isn't known, or
# the connection dropped). MAP_INACTIVE (not in that seat or mode) and
# RATE_LIMITED aren't retried with keys: the keys wouldn't help. Nor is
# FILTERED: the game refused the action on purpose (seen with the chat box
# open), and the key would go to whatever has focus there instead: ping's Tab
# switched the chat channel.
FALL_BACK = {"UNKNOWN_ACTION", "HOLD_NOT_ALLOWED", "NOT_CONNECTED",
             "UNAVAILABLE", "DEADLINE_EXCEEDED", "UNIMPLEMENTED", "FAILED"}


class GameInput:
    """Stands in for keyboard.Keyboard as ctx.keyboard."""

    def __init__(self, keyboard, client=None, game_actions=None):
        self.keyboard = keyboard
        self.client = client            # TelemetryClient or None (demo)
        self.game_actions = game_actions or {}
        self.enabled = keyboard.enabled
        self.q = queue.Queue()
        self._reported = set()
        threading.Thread(target=self._worker, daemon=True, name="game-actions").start()

    def send(self, combo, hold=0.08):
        """Plain keystroke (no game action)."""
        self.keyboard.send(combo, hold)

    def game_action(self, bind):
        """The game action this bind would use now, or None."""
        if self.client is None:
            return None
        names = self.game_actions.get(bind)
        for name in ([names] if isinstance(names, str) else names or []):
            if name in self.client.actions:
                return name
        return None

    def press(self, bind, combo, hold=0.08):
        """Press a named bind: game action if allowed, else `combo`."""
        action = self.game_action(bind)
        if action:
            self.q.put((bind, action, combo, hold))
        elif combo:
            self.keyboard.send(combo, hold)
        else:
            log.info("%s: no key bound and no game action available", bind)

    def _worker(self):
        while True:
            bind, action, combo, hold = self.q.get()
            if not self.enabled:
                log.info("(input off) would trigger %s (%s)", action, bind)
                continue
            try:
                ok, status, msg = self.client.trigger(
                    action, hold * 1000 if hold and hold > 0.3 else None)
            except Exception:
                log.exception("triggering %s failed", action)
                ok, status, msg = False, "FAILED", ""
            if ok:
                continue
            if (action, status) not in self._reported:      # say it once per action/status
                self._reported.add((action, status))
                log.warning("game action %s: %s %s", action, status, msg)
            if status in FALL_BACK and combo:
                self.keyboard.send(combo, hold)

    def close(self):
        self.keyboard.close()
