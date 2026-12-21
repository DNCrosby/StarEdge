"""Quantum jump log: how long each jump takes, per ship, to estimate the next.

Every quantum jump made in a real game (not the demo) is written as one JSON
line to StarEdge's state folder: quantum_jumps.jsonl:

    {"at": "2026-12-19T23:35:40Z", "ship": "ORIG_m60", "dest": "Everus Harbor",
     "dest_id": "991536367468", "distance_m": 4.1e9, "travel_s": 41.3,
     "spool_s": 6.2, "calibration_s": 3.9, "game_eta_s": 39.0,
     "arrived": true, "source": "telemetry", "samples": [[0.0, 4.1e9], ...]}

travel_s runs from the drive going TRAVELING to it stopping; distance_m is
the distance to the target as the jump began. samples are (seconds into the
jump, metres left), about one a second, kept for working out a better model
later (the speed curve). Jumps cut short (no arrival) are kept with
"arrived": false and left out of the estimates.

The game says nothing about which quantum drive is fitted, so jumps are
grouped by ship class: swap a drive and that ship's older jumps mislead
until they're outnumbered (or delete its lines from the file).

Estimates (Model): for each ship with MIN_JUMPS arrived jumps over distances
at least SPREAD apart, a straight-line fit travel_s = a + distance / v (a:
the time lost speeding up and slowing down, v: the cruise speed). Before a
jump it gives the trip time to the target; in a jump, the time left (the
trip time less the time so far). The game's own ETA is used instead where
it has been closer on that ship's past jumps.
"""
import json
import logging
import threading
import time
from datetime import datetime, timezone

from .paths import STATE_DIR
from .state import UNNAMED_DEST

log = logging.getLogger(__name__)

FILE = STATE_DIR / "quantum_jumps.jsonl"
MIN_JUMPS = 3             # arrived jumps a ship needs before it gets estimates
SPREAD = 2.0              # ... over distances at least this many times apart
MIN_TRAVEL_S = 2.0        # shorter: a misread, not a jump
END_AFTER_S = 2.0         # out of TRAVELING this long ends the jump (rides out flicker)
ARRIVED_LEFT = 0.05       # arrived when under this much of the distance was left
SAMPLE_S = 1.0            # one sample a second ...
SLOW_SAMPLE_S = 5.0       # ... then one every 5 s after the first SLOW_AFTER
SLOW_AFTER = 180
PRE_PHASES = ("SPOOLING", "CALIBRATING", "READY")


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Fit:
    """travel_s = a + b * distance_m for one ship, and how good it is."""

    def __init__(self, a, b, n, err_s, game_err_s):
        self.a, self.b, self.n = a, b, n
        self.err_s = err_s              # median miss of the fit on its own jumps, s
        self.game_err_s = game_err_s    # median miss of the game's ETA at the start, s

    def trip_s(self, d):
        return self.a + self.b * d

    @property
    def speed(self):                    # m/s the fit implies at cruise
        return 1 / self.b if self.b > 0 else None

    @property
    def beats_game(self):
        return self.game_err_s is None or self.err_s < self.game_err_s


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def fit(jumps):
    """Fit for one ship's jumps (dicts as logged), or None without enough."""
    pts = [(j["distance_m"], j["travel_s"], j.get("game_eta_s")) for j in jumps
           if j.get("arrived") and j.get("distance_m") and j.get("travel_s")]
    if len(pts) < MIN_JUMPS:
        return None
    ds = [d for d, _, _ in pts]
    if max(ds) < SPREAD * min(ds):
        return None
    n = len(pts)
    md = sum(ds) / n
    mt = sum(t for _, t, _ in pts) / n
    sxx = sum((d - md) ** 2 for d in ds)
    b = sum((d - md) * (t - mt) for d, t, _ in pts) / sxx if sxx else 0
    a = mt - b * md
    if b <= 0:
        return None
    if a < 0:                           # no negative overhead: through the origin
        a, b = 0.0, sum(d * t for d, t, _ in pts) / sum(d * d for d in ds)
    err = _median([abs(a + b * d - t) for d, t, _ in pts])
    game = [abs(g - t) for _, t, g in pts if g]
    return Fit(a, b, n, err, _median(game))


class Model:
    """Fits per ship from the log, refitted as jumps are added."""

    def __init__(self, jumps=()):
        self.lock = threading.Lock()
        self.by_ship = {}
        for j in jumps:
            self.by_ship.setdefault(j.get("ship"), []).append(j)
        self.fits = {ship: fit(js) for ship, js in self.by_ship.items()}

    def add(self, j):
        with self.lock:
            js = self.by_ship.setdefault(j.get("ship"), [])
            js.append(j)
            self.fits[j.get("ship")] = fit(js)

    def get(self, ship):
        """Fit for ship, or None (not enough data yet)."""
        return self.fits.get(ship)

    def count(self, ship):
        """Arrived jumps logged for ship."""
        return sum(1 for j in self.by_ship.get(ship, ()) if j.get("arrived"))


def load(path=FILE):
    out = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


class Recorder:
    """Watches snapshots (GameState.snapshot) and logs each jump as it ends."""

    def __init__(self, path=FILE, model=None):
        self.path = path
        self.model = model if model is not None else Model(load(path))
        self.lock = threading.Lock()
        self.jump = None            # the jump under way (dict), with private _keys
        self._phase = None          # last phase seen, and when it began
        self._phase_at = 0.0
        self._pre = {}              # phase -> seconds spent, before this jump
        self._last_d = None         # distance to the target before the jump
        self._out_since = None      # monotonic time the jump left TRAVELING

    # ---- the jump under way: what the snapshot shows (Snapshot.qt_eta) -----
    def current(self):
        """(started at monotonic, distance at the start) of the jump under way."""
        j = self.jump
        return (j["_t0"], j["distance_m"]) if j is not None and j["distance_m"] else None

    def observe(self, s, now=None):
        if s.status == "demo" or not s.live:
            return
        now = time.monotonic() if now is None else now
        with self.lock:
            self._observe(s, now)

    def _observe(self, s, now):
        ship = s.ship_class
        phase = s.qt_phase if s.in_vehicle else None
        d = s.qt_distance
        if phase != self._phase:
            if self._phase in PRE_PHASES:
                self._pre[self._phase] = self._pre.get(self._phase, 0) + now - self._phase_at
            elif self._phase not in ("TRAVELING", "OBSTRUCTED"):
                self._pre = {}
            self._phase, self._phase_at = phase, now
        j = self.jump
        if j is not None and ship != j["ship"]:
            log.info("quantum jump dropped: changed ship mid-jump")
            self.jump = None
            j = None
        if phase == "TRAVELING":
            self._out_since = None
            if j is None:
                j = self.jump = self._start(s, ship, now, d)
            self._sample(j, s, now, d)
        else:
            if phase in PRE_PHASES and d:
                self._last_d = d
            if j is not None:
                if self._out_since is None:
                    self._out_since = now
                if now - self._out_since >= END_AFTER_S:
                    self._end(j, s, phase)
                    self.jump = None
                    self._last_d = None

    def _start(self, s, ship, now, d):
        total = self._last_d if self._last_d and (not d or self._last_d >= d) else d
        log.info("quantum jump: %s to %s, %s", ship, s.qt_destination,
                 f"{total / 1e9:.2f} Gm" if total else "distance unknown")
        eta = s.qt_eta_game
        return {"at": _now_iso(), "ship": ship, "dest": s.qt_destination,
                "dest_id": s.qt_dest_id, "distance_m": total,
                "travel_s": None, "spool_s": _r(self._pre.get("SPOOLING")),
                "calibration_s": _r(self._pre.get("CALIBRATING")),
                "game_eta_s": _r(eta) if eta and eta > 0 else None, "arrived": False,
                "source": "telemetry" if s.raw("vehicle", "state.quantum_travel") is not None
                else "ocr",
                "samples": [], "_t0": now, "_last": None, "_last_t": None}

    def _sample(self, j, s, now, d):
        j["_last_t"] = now
        if not d:
            return
        if not j["distance_m"] or d > j["distance_m"]:
            j["distance_m"] = d
        if j["game_eta_s"] is None:
            eta = s.qt_eta_game
            if eta and eta > 0:      # the game's first ETA, a bit into the jump
                j["game_eta_s"] = _r(eta + now - j["_t0"])
        j["_last"] = d
        gap = SAMPLE_S if len(j["samples"]) < SLOW_AFTER else SLOW_SAMPLE_S
        if not j["samples"] or now - j["_t0"] - j["samples"][-1][0] >= gap:
            j["samples"].append([_r(now - j["_t0"]), round(d)])
        name = s.qt_destination
        if name and name != UNNAMED_DEST:
            j["dest"] = name                    # the HUD's name, once it's read

    def _end(self, j, s, phase):
        t = j["_last_t"] - j["_t0"]
        last, total = j["_last"], j["distance_m"]
        arrived_log = (s.log_world or {}).get("qt_arrived_at") or 0
        arrived = (phase == "COOLDOWN"
                   or (arrived_log and time.time() - arrived_log < 15 + END_AFTER_S)
                   or (bool(last) and bool(total) and last < ARRIVED_LEFT * total))
        if t < MIN_TRAVEL_S:
            log.info("quantum jump ignored: %.1f s", t)
            return
        j["travel_s"], j["arrived"] = _r(t), bool(arrived)
        rec = {k: v for k, v in j.items() if not k.startswith("_")}
        log.info("quantum jump %s: %s, %s in %.1f s (game ETA %s)",
                 "done" if arrived else "cut short", j["ship"], j["dest"], t,
                 j["game_eta_s"])
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError as e:
            log.warning("can't write %s: %s", self.path, e)
        self.model.add(rec)


def _r(x):
    return None if x is None else round(x, 1)
