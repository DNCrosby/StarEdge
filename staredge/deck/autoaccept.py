"""Accept contracts your party shares, by pressing the accept key ([ by
default) until Game.log says the contract was accepted, or 10 s pass.

Game.log, when someone shares a contract with you:
  <MissionShared> Received share push message: ownerId[..] - missionId[<id>]
and once you've accepted it:
  <SHUDEvent_OnNotification> Added notification "Contract Accepted: ..." ... MissionId: [<id>]

The presses go to the focused window, like every key the decks send: if the
game isn't focused when a share arrives, they land in whatever is.
"""
import logging
import re
import threading
import time

from ..gamelog import line_time

log = logging.getLogger(__name__)

KEY = "["            # the game's default "accept shared contract" bind
TIMEOUT_S = 10.0
INTERVAL_S = 0.4     # between presses
FRESH_S = 15.0       # older shares are the log being read from the start

_SHARED = re.compile(r"<MissionShared> Received share push message:.*missionId\[([0-9a-f-]+)\]")
_ACCEPTED = re.compile(r'Added notification "Contract Accepted:.*MissionId: \[([0-9a-f-]+)\]')


class AutoAccept:
    def __init__(self, keyboard, key=KEY, timeout=TIMEOUT_S, interval=INTERVAL_S):
        """`keyboard`: keyboard.Keyboard (presses go to the focused window)."""
        self.keyboard, self.key = keyboard, key
        self.timeout, self.interval = timeout, interval
        self.lock = threading.Lock()
        self.pending = {}            # mission id -> time.monotonic() deadline
        self.accepted = set()
        self._wake = threading.Event()
        self._stop = False
        threading.Thread(target=self._run, daemon=True, name="autoaccept").start()

    def feed(self, line):
        """A Game.log line (called by gamelog.LogExtras)."""
        if "MissionShared" in line:
            m = _SHARED.search(line)
            if not m:
                return
            t = line_time(line)
            if t is not None and time.time() - t > FRESH_S:
                return                    # replaying an old part of the log
            mid = m[1]
            with self.lock:
                if mid in self.accepted or mid in self.pending:
                    return
                self.pending[mid] = time.monotonic() + self.timeout
            log.info("contract shared (%s): pressing %s to accept", mid, self.key)
            self._wake.set()
        elif "Contract Accepted" in line:
            m = _ACCEPTED.search(line)
            if not m:
                return
            with self.lock:
                self.accepted.add(m[1])
                if self.pending.pop(m[1], None) is not None:
                    log.info("shared contract accepted (%s): stopped pressing", m[1])

    def stop(self):
        self._stop = True
        self._wake.set()

    def _run(self):
        while True:
            self._wake.wait()
            if self._stop:
                return
            now = time.monotonic()
            with self.lock:
                for mid, deadline in list(self.pending.items()):
                    if now >= deadline:
                        del self.pending[mid]
                        log.info("shared contract (%s) not accepted after %.0f s: "
                                 "stopped pressing", mid, self.timeout)
                busy = bool(self.pending)
                if not busy:
                    self._wake.clear()
            if busy:
                self.keyboard.send(self.key)
                time.sleep(self.interval)
