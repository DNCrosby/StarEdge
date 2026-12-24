"""Where you are on the way round your stops: on the way to a place, on
approach to it, there, or leaving it.

Telemetry names a station only once you're inside its zone, and Game.log only
when you plot the next jump from it. Until then it's known from the jump: its
destination while you travel, and that place once you arrive. A jump to
"PYR6 L5" is one to the station there, and one to "PYRO - NYX JUMP POINT" to
the gateway station.

Feeder keeps LogExtras.where up to date (for the route, the pages and the
market) and writes where.json for the overlay, a separate process.

The same file is in StarEdge and SC_StreamDeckTelemetry: change both.
"""
import json
import logging
import os
import re
import threading
import time

from . import starmap
from .paths import STATE_DIR

log = logging.getLogger(__name__)
FILE = STATE_DIR / "where.json"
EVERY_S = 0.5
STALE_S = 10              # older than this it's not used
ARRIVED_M = 1.5e8         # a jump that ends this close to its target got there
RESUME_S = 900            # the app restarted: where you were this long ago still counts
LOST_S = 30.0             # no telemetry this long: forget where you were
GONE_S = 3.0              # out of the station's zone this long: you've left

EN_ROUTE, APPROACH, NEAR, AT, LEFT = "en_route", "approach", "near", "at", "left"

# planets, moons and stars: being "at" one says nothing about which stop
BODIES = {"stanton", "pyro", "nyx", "hurston", "crusader", "arccorp", "microtech", "arial", "aberdeen",
          "magda", "ita", "cellin", "daymar", "yela", "lyria", "wala", "calliope", "clio", "euterpe",
          "monox", "bloom", "terminus", "ignis", "vatra", "adir", "fairo", "fuego", "vuur", "delamar"}
_NUMBERED = re.compile(r"(?:pyro|nyx|stanton) (?:[1-6]|[ivx]+)[a-f]?", re.I)
_NO_NAME = {"error", "nav marker", "quantum target", "point", "unknown"}
_JUMP_POINT = re.compile(r"\b(Stanton|Pyro|Nyx|Terra)\s*-\s*(Stanton|Pyro|Nyx|Terra)\s+JUMP POINT", re.I)
_L_POINT = re.compile(r"\bL[1-5]$")
# the station at each of Pyro's Lagrange points that has one
STATIONS = {"Pyro II L4": "Checkmate", "Pyro III L1": "Starlight Service Station", "Pyro III L3": "Patch City",
            "Pyro V L2": "Gaslight", "Pyro V L4": "Rod's Fuel 'N Supplies", "Pyro V L5": "Rat's Nest",
            "Pyro VI L3": "Endgame", "Pyro VI L4": "Dudley & Daughters", "Pyro VI L5": "Megumi Refueling"}


def named(name):
    """Whether it's a name at all, not a number or a stand-in."""
    n = (name or "").strip().lower()
    return bool(n) and not n.isdigit() and n not in _NO_NAME


def specific(name):
    """Whether a name says which stop it is, not just which planet or system."""
    n = (name or "").strip()
    return named(n) and not starmap.only_system(n) and n.lower() not in BODIES and not _NUMBERED.fullmatch(n)


def resolve(name, stops=(), system=None, sure=True):
    """The place a name stands for: as your contract writes it when it's one of
    `stops`. `sure` False (read off the screen): None unless it's a known place."""
    if not named(name):
        return None
    name = name.strip()
    m = _JUMP_POINT.search(name)
    if m:
        name = f"{_case(m[2])} Gateway ({_case(m[1])})"
    elif system:
        name = starmap.gateway(name, [system])
    if not specific(name):
        return name.title() if name.isupper() and not _NUMBERED.fullmatch(name) else name
    spot = starmap.locate(name)
    lagrange = spot.body if spot.body and _L_POINT.search(spot.body) else None
    for st in stops:
        if starmap.same_place(st, name) or (lagrange and starmap.locate(st).body == lagrange):
            return st
    if lagrange in STATIONS:
        return STATIONS[lagrange]
    return name if sure or spot.system else None


def _case(s):
    return s.capitalize()


class Tracker:
    """update() with every snapshot; .now is {"place", "phase", "names",
    "distance"} or None when nothing is known."""

    def __init__(self, last=None):
        """`last`: .now from before the app was restarted."""
        self.now = None
        self.last = last or {}
        self.live_at = 0.0
        self._set(None, None)

    def _set(self, place, phase):
        if (place, phase) != (getattr(self, "place", None), getattr(self, "phase", None)) and place:
            log.info("whereabouts: %s %s", phase, place)
        self.place, self.phase = place, phase
        self.gone = self.distance = None

    def update(self, s, stops=(), now=None):
        now = time.monotonic() if now is None else now
        if s.live and s.game_state not in ("FRONT_END", "LOADING"):
            self.live_at = now
        else:                                # a hiccup in the telemetry isn't leaving the game
            if s.live or now - self.live_at > LOST_S:
                self._set(None, None)
                self.now = None
            return self.now
        loc = s.a("state.location")
        names = [n.display_name or n.id for n in loc.hierarchy] if loc is not None else []
        names = [n for n in names if named(n)]
        system = next((x for x in (starmap.locate(n).system for n in names) if x), None)
        names = [starmap.gateway(n, [system]) if system else n for n in names]
        spots = [n for n in names if specific(n)]
        state = s.qt_state

        if state == "TRAVELING" or (state is None and self.phase == EN_ROUTE and not spots):
            if self.phase != EN_ROUTE:
                self._set(None, EN_ROUTE)
            to = resolve(s.qt_destination, stops, system, sure=s.qt_dest_id is None)
            if to and to != self.place:
                self._set(to, EN_ROUTE)
            self.distance = s.qt_distance or self.distance
        else:
            if self.phase == EN_ROUTE:
                got = self.distance is None or self.distance < ARRIVED_M
                if got and self.place:
                    # without a location in the telemetry (4.10) this is all there is
                    self._set(self.place, NEAR if not specific(self.place) else
                              APPROACH if loc is not None else AT)
                else:
                    self._set(None, None)            # cut short: somewhere in between
            if spots:
                here = [resolve(n, stops, system) for n in spots]
                self._set(next((h for h in reversed(here) if h in stops), here[-1]), AT) \
                    if self.phase != AT or self.place not in here else None
                self.gone = None
            elif self.phase == AT and loc is not None:
                self.gone = now if self.gone is None else self.gone
                if now - self.gone >= GONE_S:
                    self._set(self.place, LEFT)
            elif self.phase is None and loc is not None:      # started in open space: the log's
                before, self.last = self.last, {}
                last = resolve(before.get("place") or (s.log_world or {}).get("location"), stops, system)
                if last and specific(last) and starmap.locate(last).system == system:
                    self._set(last, APPROACH if before.get("phase") == APPROACH else LEFT)
        if self.place and self.phase != EN_ROUTE and system and \
                starmap.locate(self.place).system not in (None, system):
            self._set(None, None)                    # through a jump point since
        if self.phase is None and not names:
            self.now = None
        else:
            around = [n for n in names if not specific(n)] if self.phase != AT else names
            if self.phase == EN_ROUTE and self.place and starmap.locate(self.place).system != system:
                around = []
            self.now = {"place": self.place, "phase": self.phase, "distance": self.distance,
                        "names": around + [self.place] * (bool(self.place) and self.place not in around)}
        return self.now


def label(w):
    """A line for the top of the route: 'to Megumi Refueling · 12 Gm'."""
    if not w or not w.get("phase"):
        return None
    place, d = w.get("place"), w.get("distance")
    if w["phase"] == EN_ROUTE:
        return " · ".join(filter(None, (f"to {place}" if place else "in quantum",
                                        starmap.gm_text(d / 1e9) if d and d >= 1000 else None)))
    return {APPROACH: "approaching ", NEAR: "near ", LEFT: "left "}.get(w["phase"], "") + place


def tag(w, place):
    """What to call a stop you're on the way to: 'EN ROUTE', 'APPROACHING', or None."""
    if w and w.get("place") and starmap.same_place(w["place"], place):
        return {EN_ROUTE: "EN ROUTE", APPROACH: "APPROACHING"}.get(w["phase"])
    return None


class Feeder(threading.Thread):
    def __init__(self, state):
        super().__init__(daemon=True, name="whereabouts")
        at, last = read()
        self.state, self.tracker = state, Tracker(last if time.time() - at < RESUME_S else None)

    def run(self):
        last, at = None, 0.0
        while True:
            try:
                extras = self.state.extras
                stops = [o.place for _title, objs in extras.contracts() for o in objs if o.place]
                w = self.tracker.update(self.state.snapshot(), stops)
                now = time.time()
                extras.where = (now, w)
                if w != last or now - at > 2.0:
                    write(w, now)
                    last, at = w, now
            except Exception:
                log.exception("whereabouts failed")
                time.sleep(5)
            time.sleep(EVERY_S)


def write(w, now=None, path=FILE):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"at": now or time.time(), "where": w}))
        os.replace(tmp, path)
    except OSError as e:
        log.debug("whereabouts: can't write %s: %s", path, e)


def read(path=FILE):
    """(when it was written, whereabouts), as Feeder keeps in LogExtras.where."""
    try:
        d = json.loads(path.read_text())
        return d["at"], d["where"]
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0, None
