"""Joining the game's world: how far it is, and what to do when it hangs.

Game.log says when a join starts (<Join PU>, with the shard) and which step it's
at (state=eCVS_UnstowPlayer(14), of 17). In 138 joins of one PC all but one got
in (that one was tried again), most in 40 s and the slowest in 131 s. A join
that hangs far longer is often a "shard lock": the character is still held by
the shard it was last on. The game doesn't say so, so this only says "may".

The advice is players' (Spectrum: "Shard Locking and Workarounds"), not CIG's.
The same file is in StarEdge and SC_StreamDeckTelemetry: change both.
"""
import re
import time

SLOW_S = 150             # longer than any normal join
LOCK_S = 300             # it may be a shard lock
STEPS = 17               # eCVS_InGame
ERROR_S = 15 * 60        # an error's advice stays this long

STAGES = {5: "loading the map", 6: "loading the map", 7: "loading the world", 14: "placing your character",
          16: "loading what's around you", 17: "almost in"}
LOCK = ("Quit to the desktop, close the launcher too, and try once more.",
        "Still stuck? Stay out for 20 to 45 minutes: the shard may let go by itself.",
        "Or join a friend on another shard. Picking a region often sends you back to the locked one.",
        "Last: Character Repair on the RSI website, then stay out a full hour. Lost items don't come back.",
        "If that fails only CIG can free you: report it to RSI support.")
SLOW = ("Give it until 5 minutes. Joins usually take under 2.",)
ERRORS = {               # code: (what happened, what to do)
    30000: ("the connection timed out", ("Join again; restart the game if that fails.",)),
    30013: ("the server dropped you", ("It may have crashed. Wait a few minutes, then join again.",)),
    30028: ("dropped for inactivity", ("Join again.",)),
    41013: ("your character is stuck on a shard", LOCK),
    41070: ("your character is stuck on a shard", LOCK),
    60029: ("your character is locked to a shard", LOCK),
}

_JOIN = re.compile(r"<Join PU> .*?shard\[([^\]]*)\]")
_STATE = re.compile(r"state=eCVS_\w+\((\d+)\)")
_POPUP = re.compile(r"<Error Popup Opened> errorCode=(\d+)")


class JoinWatch:
    def __init__(self):
        self.reset()

    def reset(self):
        self.since = None        # when the join under way started
        self.shard = None
        self.step = 0
        self.error = None        # (code, when)
        self.tries = {}          # shard -> joins in a row that didn't get in

    def feed(self, line):
        """Every line of Game.log."""
        if "<Join PU>" in line:
            m = _JOIN.search(line)
            if m:
                self._failed()
                self.since, self.shard, self.step, self.error = _time(line), m[1], 0, None
        elif "<Error Popup Opened>" in line:
            m = _POPUP.search(line)
            if m:
                self.error = (int(m[1]), _time(line))
                self._failed()
        elif self.since is None:
            return
        elif "Establisher" in line:
            if 'establisher="CReplicationModel"' not in line:
                return
            m = _STATE.search(line)
            if m:
                self.step = max(self.step, int(m[1]))
            if "<Context Establisher Done>" in line and 'gamerules="SC_Default"' in line:
                self.since, self.error = None, None
                self.tries = {}
        elif "<SystemQuit>" in line or ("<Channel Disconnected>" in line and 'gamerules="SC_Default"' in line):
            self._failed()

    def _failed(self):
        if self.since is not None:
            self.tries[self.shard] = self.tries.get(self.shard, 0) + 1
            self.since = None

    def model(self, now=None):
        """What to show, or None: {"level": joining / slow / lock / error,
        "title", "detail", "steps", "secs", "shard"}, and "progress" (0-1)
        while joining."""
        now = time.time() if now is None else now
        if self.since is not None:
            secs = max(0, int(now - self.since))
            before = self.tries.get(self.shard, 0)
            level = "lock" if secs >= LOCK_S or (before and secs >= SLOW_S) else (
                "slow" if secs >= SLOW_S else "joining")
            stage = next((STAGES[k] for k in sorted(STAGES, reverse=True) if self.step >= k), "connecting")
            detail = f"{stage} (step {self.step} of {STEPS})"
            if before:
                detail += f" · try {before + 1} on this shard"
            return {"level": level, "progress": min(1.0, self.step / STEPS), "secs": secs, "shard": self.shard, "detail": detail,
                    "title": {"joining": "Joining", "slow": "Slow to join",
                              "lock": "May be shard locked"}[level],
                    "steps": list({"lock": LOCK, "slow": SLOW}.get(level, ()))}
        if self.error and now - self.error[1] < ERROR_S:
            code, at = self.error
            what, steps = ERRORS.get(code, ("the game showed an error", ()))
            return {"level": "error", "secs": int(now - at), "shard": self.shard,
                    "title": f"Error {code}", "detail": what, "steps": list(steps)}
        return None


def _time(line):
    from .gamelog import line_time
    return line_time(line) or time.time()


def clock(secs):
    return f"{secs // 60}:{secs % 60:02d}"


current = JoinWatch()            # fed by gamelog.LogExtras
