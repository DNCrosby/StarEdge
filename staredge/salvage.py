"""Salvage: what the HUD says about it, the wreck you took a contract for, and
what's still to be printed into boxes.

Telemetry has nothing about salvage but that the mode is on, so the readings
come off the screen (ocr.py, region "salvage"), by the words the game's own
text file gives them (salvage_HUD_...): Depot (what the ship has collected and
not yet put into boxes), Target Yield, Volume, Efficiency, the state of the
target, SCU/s, and the contract's Remaining Salvage. Where they are on the
screen differs by cockpit: a value is looked for beside its label, then under
it, then over it.

The wreck's name comes from the contract (Game.log), and so do the time spent
on it and its end (Jobs); its facts come from the Star Citizen wiki. How many SCU a whole wreck gives isn't published, so it isn't
shown; the HUD's yield is.

The same file is in StarEdge and SC_StreamDeckTelemetry: change both.
"""
import json
import logging
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass

from . import files, fleet

log = logging.getLogger(__name__)
FACTS_FILE = fleet.CATALOG_FILE.with_name("wrecks.json")
FACTS_TTL_S = 14 * 86400
RETRY_S = 600


# ---- the salvage ships ----------------------------------------------------------
@dataclass(frozen=True)
class Rig:
    """From the game's data (SCItemSalvageControllerParams, LIVE 5.0)."""
    box: int                 # SCU of the box it prints (the biggest)
    seconds: float           # to fill one SCU
    per_m3: float | None     # SCU of construction material from a cubic metre of hull
    scm: int                 # m/s, the SCM speed and the top (NAV) one: the wiki's, for when
    top: int                 # it can't be asked (speeds())


RIGS = (("DRAK_Vulture", Rig(1, 3.0, 0.0027, 200, 1100)), ("AEGS_Reclaimer", Rig(16, 1.0, 0.00525, 110, 870)),
        ("MISC_Fortune", Rig(1, 3.0, 0.0039, 143, 975)), ("ARGO_MOTH", Rig(8, 3.0, 0.0055, 140, 960)),
        ("RSI_Salvation", Rig(1, 3.0, 0.00175, 205, 1150)), ("GAMA_Hyun", Rig(8, 1.2, 0.00385, 160, 965)))


def rig(ship):
    ship = (ship or "").lower()
    return next((r for cls, r in RIGS if ship.startswith(cls.lower())), None)


def to_print(scu, r):
    """(boxes, SCU left over, seconds) for what's in the depot."""
    boxes = int((scu + 1e-6) // r.box)
    return boxes, max(0.0, scu - boxes * r.box), boxes * r.box * r.seconds


# ---- the HUD ----------------------------------------------------------------------
STATES = (("FRACTURING", "fracturing", True),
          ("OUT OF RANGE", "out of range", False), ("SHIELDED", "target shielded", False),
          ("TOO BIG", "size exceeded", False), ("TOO SMALL", "size insufficient", False),
          ("NO MATERIAL", "no material", False), ("NO SURFACE", "surface invalid", False),
          ("IN TOW", "target in tow", True), ("LOCKED", "target locked", True),
          ("TARGET VALID", "target valid", True), ("SURFACE VALID", "surface valid", True),
          ("NO TARGET", "no target", False))         # last: the other head may have one
_HEADS = ("NO TARGET", "NO MATERIAL", "NO SURFACE", "SURFACE VALID", "SHIELDED")     # a scraper head's
GOOD = {name: ok for name, _w, ok in STATES}
_BUSY = (("PRINTING", "fabricating cargo box"), ("PRINTING", "filling box in progress"),
         ("EJECTING", "ejecting"), ("BLOCKED", "blocked"), ("FULL", "filler station full"),
         ("READY", "filler station ready"))
_N = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)"
_UNIT = r"\s*(K?)\s*([µμumc]?)SCU"          # "940 cSCU", "2K µSCU": the game shows small amounts so
_PAIR = re.compile(_N + rf"(?:{_UNIT})?\s*/\s*" + _N + rf"(?:{_UNIT})?", re.I)
_ONE = re.compile(_N + rf"(?:{_UNIT})?", re.I)
_PCT = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]\d+)?)\s*%")
_RATE = re.compile(_N + _UNIT + r"\s*/\s*[S5]", re.I)
_DIST = re.compile(r"^\D{0,2}?" + _N + r"\s*(km|m)$", re.I)


def _num(s):
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", s):
        return float(s.replace(",", ""))
    return float(s.replace(",", "."))


def _scu(number, kilo, prefix):
    """SCU, from a number and what stands before its "SCU"."""
    return (_num(number) * (1000 if kilo else 1)
            * {"c": 1e-2, "m": 1e-3, "": 1.0}.get((prefix or "").lower(), 1e-6))


def _letters(s):
    return re.sub(r"[^a-z]", "", s.lower())


def _is(text, *names):
    """The text is one of these labels, a letter or so misread; a value may
    follow it."""
    from difflib import SequenceMatcher
    got = _letters(re.sub(r"\d.*", "", text))
    for n in names:
        want = _letters(n)
        if got and abs(len(got) - len(want)) <= 2 and SequenceMatcher(None, got, want).ratio() >= 0.86:
            return True
    return False


def _pair(t):
    m = _PAIR.search(t)
    if m:
        # "9.4 / 12 SCU": the unit at the end is both's
        a = _scu(m[1], *((m[2], m[3]) if m[3] is not None else (m[5], m[6])))
        b = _scu(m[4], m[5], m[6])
        return (a, b) if b > 0 and a <= b * 1.02 else None
    m = _ONE.search(t)
    if not m or "%" in t or re.search(r"/\s*s", t, re.I):
        return None
    return (_scu(*m.groups()), None)


def _amount(t):
    if "%" in t or re.search(r"/\s*s", t, re.I):
        return None
    m = _ONE.search(re.sub(r"m\s*[3³]\s*$", "", t.strip(), flags=re.I))
    return _scu(*m.groups()) if m else None


def _percent(t):
    m = _PCT.search(t)
    v = _num(m[1]) / 100 if m else None
    return v if v is not None and v <= 1.0 else None


def _ratio(t):
    """0..1, from "0.77" (the Vulture's scraper heads) or "77%"."""
    if "%" in t:
        return _percent(t)
    m = re.fullmatch(r"\D{0,2}([018])([.,]\d{1,2})", t.strip())
    v = _num(m[1].replace("8", "0") + m[2]) if m else None      # the HUD's slashed 0 reads as 8
    return v if v is not None and v <= 1.0 else None


def _beside(found, i, value):
    """The value of label `i`: in its own text, right of it on its row, else
    the nearest one under it, else over it."""
    text, _s, (x0, y0, x1, y1) = found[i]
    cx, cy, h = (x0 + x1) / 2, (y0 + y1) / 2, y1 - y0
    own = re.search(r"\d", text)
    if own:
        v = value(text[own.start():])
        if v is not None:
            return v
    row, under, over = [], [], []
    for j, (t, _s, (a, b, c, d)) in enumerate(found):
        if j == i or not re.search(r"\d", t):
            continue
        if re.match(r"[^\W\d]{4,}", t.strip()) and not re.match(r"scu", t.strip(), re.I):
            continue                    # another label with its own value
        my, mx = (b + d) / 2, (a + c) / 2
        if abs(my - cy) < 0.95 * h and 0 <= a - x1 < 8 * h * RATIO:    # rows tilt with the cockpit
            row.append((abs(my - cy) / h + (a - x1) / (8 * h * RATIO), t))
        elif abs(mx - cx) < max((x1 - x0) * 0.8, 2 * h * RATIO):
            if 0 < my - cy < 3.2 * h:
                under.append((my, t))
            elif 0 < cy - my < 3.2 * h:
                over.append((-my, t))
    for near in (row, under, over):
        for _k, t in sorted(near):
            v = value(t)
            if v is not None:
                return v
    return None


RATIO = 9 / 16           # a text's height counts more sideways: boxes are fractions of a wide picture


LABELS = (("salvage_depot", ("depot", "total internal storage"), _pair),
          ("salvage_yield", ("target yield",), _amount),
          ("salvage_volume", ("volume",), _amount))
_MARKER = ("salvage", "salvage claim", "wreckage", "debris", "target")
KEYS = tuple(k for k, _w, _v in LABELS) + ("salvage_left", "salvage_efficiency", "salvage_heads", "salvage_rate", "salvage_distance", "salvage_state",
                                           "salvage_printer", "salvage_structural", "salvage_mass")


def read(found, aim=(0.5, 0.5)):
    """{key: value} of what the salvage HUD shows, from OCR `found` [(text,
    score, box)], boxes in fractions; aim: where the crosshair is."""
    out = {}
    for key, names, value in LABELS:
        for i, (text, _s, _b) in enumerate(found):
            if _is(text, *names):
                v = _beside(found, i, value)
                if v is not None:
                    out[key] = v
                    break
    heads = [(b[0], _beside(found, i, _ratio)) for i, (t, _s, b) in enumerate(found) if _is(t, "efficiency")]
    heads = [v for _x, v in sorted(heads) if v is not None]
    if heads:                           # one per scraper head, left to right
        out["salvage_efficiency"] = sum(heads) / len(heads)
        if len(heads) == 2:
            out["salvage_heads"] = tuple(heads)
    low = [re.sub(r"[^a-z ]", "", t.lower()) for t, _, _ in found]
    squeezed = [t.replace(" ", "") for t in low]
    states = [(not ok, i, name) for i, (name, words, ok) in enumerate(STATES)
              if any(words.replace(" ", "") in t for t in squeezed)]
    if states:                          # each head has one: one that can work comes first
        out["salvage_state"] = min(states)[2]
    for name, words in _BUSY:
        if any(words.replace(" ", "") in t for t in squeezed):
            out["salvage_printer"] = name
            break
    if any(w in t for t in squeezed for w in ("disintegrationfield", "fracturefield", "structuralsalvage")):
        out["salvage_structural"] = True
        if "salvage_yield" not in out:
            y = _field_yield(found)
            if y is not None:
                out["salvage_yield"] = y
    mass = _mass(found)
    if mass is not None:
        out["salvage_mass"] = mass
    rate = _rate(found)
    if rate is not None:
        # the marks around the number can read as digits ("10.07" for 0.07): a ship
        # with a small depot (Vulture: up to 3 cSCU/s seen) doesn't reach 10
        cap = (out.get("salvage_depot") or (0, None))[1]
        if cap and cap <= 20 and 0.1 <= rate < 0.2:
            rate -= 0.1
        out["salvage_rate"] = 0.0 if out.get("salvage_state") == "NO TARGET" else rate
    if out.get("salvage_structural") and out.get("salvage_state") in _HEADS:
        del out["salvage_state"]        # the heads are greyed out: it's not about the field
    d = _distance(found, aim)
    if d is not None:
        out["salvage_distance"] = d
    return out


def _field_yield(found):
    """SCU the fracture field's target gives: "1.5SCU" under its name, in the
    middle of the screen (Vulture)."""
    for text, _s, (x0, y0, x1, y1) in found:
        m = re.fullmatch(_N + _UNIT, text.strip(), re.I)
        if m and 0.3 < (x0 + x1) / 2 < 0.7 and 0.25 < (y0 + y1) / 2 < 0.8:
            return _scu(*m.groups())
    return None


_TONNES = re.compile(r"(?:^|[%\s])" + _N + r"\s*t(?=\s|OFF|ON|$)")


def _mass(found):
    """Tonnes of what's aimed at, under the salvage tool's name at the top middle."""
    for text, _s, (x0, y0, x1, y1) in found:
        m = _TONNES.search(text.strip())
        if m and 0.4 < (x0 + x1) / 2 < 0.6 and (y0 + y1) / 2 < 0.4:
            return _num(m[1])
    return None


_LEFT = re.compile(r"^\W*(salvage the\b|remaining (salvage|hull))", re.I)


def left(found):
    """0..1 of the wreck that's left: the percentage beside the contract's
    "Salvage the ..." in the mission panel (top right), or None."""
    for text, _s, (x0, y0, _x1, y1) in found:
        if _LEFT.match(text):
            h = y1 - y0
            near = [(abs((b + d) / 2 - (y0 + y1) / 2), v) for t, _s, (a, b, _c, d) in found
                    if a >= x0 and -h < (b + d) / 2 - (y0 + y1) / 2 < 2.5 * h
                    and (v := _percent(t)) is not None]
            if near:
                return min(near)[1]
    return None


def _rate(found):
    """SCU/s. Every scraper head shows the total of them all (Vulture: the depot
    fills at one head's number, not at the sum). The marks beside it can read as
    a digit before it ("10.63" for 0.63), so the lowest one counts."""
    rates = []
    for i, (text, _s, (x0, y0, x1, y1)) in enumerate(found):
        m = _RATE.search(text)
        if m:
            rates.append(_scu(*m.groups()))
            continue
        own = re.fullmatch(_UNIT + r"/[s5]", text.strip().replace(" ", ""), re.I)
        if own:                         # the number in its own box
            cy, h = (y0 + y1) / 2, y1 - y0
            near = [(abs((b + d) / 2 - cy) + abs((a + c) / 2 - (x0 + x1) / 2), n[1])
                    for j, (t, _s, (a, b, c, d)) in enumerate(found)
                    if j != i and (n := re.fullmatch(r"\D{0,2}" + _N + r"[^\d%]?", t.strip())) and abs((b + d) / 2 - cy) < 3 * h
                    and abs((a + c) / 2 - (x0 + x1) / 2) < 6 * h * RATIO]
            if near:
                rates.append(_scu(min(near)[1], *own.groups()))
    return min(rates) if rates else None


def metres(text):
    m = _DIST.match(text.strip().replace(" ", ""))
    if not m:
        return None
    return _num(m[1]) * (1000 if m[2].lower() == "km" else 1)


def _distance(found, aim):
    """Metres to the wreck: the nearest one under a head's target state, else
    under a marker that says salvage, else the distance nearest the crosshair."""
    dists = [(metres(t), (b[0] + b[2]) / 2, (b[1] + b[3]) / 2, b[3] - b[1]) for t, _s, b in found]
    dists = [d for d in dists if d[0] is not None]
    states = [w for _n, w, _ok in STATES]
    for names in (states, _MARKER):
        got = []
        for text, _s, (x0, y0, x1, y1) in found:
            if not _is(text, *names):
                continue
            under = [(abs(y - y1), d) for d, x, y, h in dists
                     if abs(x - (x0 + x1) / 2) < 0.06 and -h < y - y1 < 0.12]
            if under:
                got.append(min(under)[1])
        if got:
            return min(got)
    near = [((x - aim[0]) ** 2 + (y - aim[1]) ** 2, d) for d, x, y, _h in dists
            if abs(x - aim[0]) < 0.16 and abs(y - aim[1]) < 0.16]
    return min(near)[1] if near else None


# ---- what was read last ------------------------------------------------------------
class Depot:
    """What the ship's depot held, as last read: the HUD shows it only in
    salvage mode, and the boxes are printed after."""

    def __init__(self):
        self.ship, self.scu, self.cap, self.at = None, None, None, 0.0
        self._kinds = set()          # what went in since it was empty: True structural, False scraped

    @property
    def structural(self):
        """True: construction material, False: scraped (RMC), None: both, or not known."""
        return next(iter(self._kinds)) if len(self._kinds) == 1 else None

    def update(self, ship, sc, now=None):
        if ship and ship != self.ship:
            self.__init__()
            self.ship = ship
        got = sc.get("salvage_depot")
        if got is not None:
            # the tool in use says what goes in, but only while it's filling:
            # picking the fracture field doesn't change what's there already
            kind = (True if sc.get("salvage_structural") else
                    False if sc.get("salvage_efficiency") is not None else None)
            if got[0] < 0.05:
                self._kinds = set()
            elif kind is not None and self.scu is None:
                self._kinds = {True, False} if kind else {False}
            elif kind is not None and got[0] > self.scu + 0.04:
                self._kinds.add(kind)
            self.scu, self.at = got[0], time.time() if now is None else now
            self.cap = got[1] or self.cap


DEPOT = Depot()


# ---- the wreck --------------------------------------------------------------------
_SHIP = r"(?P<ship>[A-Z][\w'’.\- ]+?)"
_TITLES = tuple(re.compile(x) for x in (
    r"^Claim #?\w+: " + _SHIP + r" Salvage Rights\b",
    r"^(?:Salvage Rights Available|Serious Salvage Offer|New Salvage Buy-In): " + _SHIP + r"$",
    r"^(?:Swiftly Salvage|Claim|Kill and Salvage)(?: XenoThreat)? " + _SHIP + r"$",
    r"^(?:High-Risk|Easy|Risky) " + _SHIP + r" Salvage\b",
    "^" + _SHIP + r" (?:Available to Salvage|Ready to Dismantle|Clean Up)$"))
_TASK = re.compile(r"^Salvage the " + _SHIP + r"(?: at (?P<place>.+?))?(?: before security arrives)?\.?$")
_CLAIM = re.compile(r"Claim #(\w+)")


@dataclass(frozen=True)
class Wreck:
    ship: str
    place: str | None
    claim: str | None
    mission: str
    found: bool              # you're at it: its "Locate" part is done


def wreck(missions):
    """The wreck of the contract you took last, or None. missions: missions.Mission."""
    for m in reversed(list(missions)):
        title = re.sub(r"\s*\[.*?\]\s*$", "", (m.title or "").strip()).rstrip(" :")
        ship = place = None
        for rx in _TITLES:
            t = rx.match(title)
            if t:
                ship = t["ship"]
                break
        locate = False
        for o in m.objectives.values():
            text = o.text.strip().rstrip(" :")
            t = _TASK.match(text)
            if t and t["ship"].lower() != "scrap":
                ship, place = t["ship"], t["place"] or place
            locate = locate or (text.startswith("Locate") and not o.done)
        if ship:
            c = _CLAIM.search(title)
            return Wreck(ship.strip(), place, c and c[1], m.id, not locate)
    return None


# ---- the work on it ----------------------------------------------------------------
TICK_S = 15              # scraping, the game logs the objective about every second
PACE_S = 180             # the time left goes by this much of the latest work
KEEP_S = 30 * 60         # a finished wreck stays: it's broken up up to 16 min after (seen)
NEXT_S = 10 * 60         # ... with another contract waiting
_DESTROYED = re.compile(r"<Vehicle Destroyed> Vehicle '[^']*' \[(?P<id>\d+)\] class '(?P<cls>\w+?)_Unmanned_Salvage'"
                        r".*?reason \[(?P<why>\w+)\] level \[\d\] -> \[2\].*? killer '(?P<killer>[^']*)'")


class Job:
    """One wreck: how long it's been worked on, and how it ended. Times are the log's."""

    def __init__(self, w, mission=None):
        self.wreck, self.mission = w, mission       # mission: missions.Mission, for what it pays
        self.work = 0.0          # seconds of scraping
        self.last = None         # the latest sign of it
        self.done = None         # when the contract was completed
        self.broken = None       # when the hull came apart
        self.end = None          # "BROKEN UP", or "DESTROYED": it blew up
        self._seen = []          # [(work, 0..1 left)], one for each new percentage
        self._odd = None         # (0..1, when): a percentage that doesn't follow, until it's read again

    def tick(self, at):
        if self.last is not None and 0 <= at - self.last <= TICK_S:
            self.work += at - self.last
        self.last = at

    def sample(self, left, now=None):
        """What's left (0..1) as read off the screen."""
        if left is None or self.done:
            return
        now = time.time() if now is None else now
        if self._seen:
            before = self._seen[-1][1]
            if left == before:
                self._odd = None
                return
            if not 0 < before - left <= 0.15:       # it only goes down, bit by bit: a misread?
                if self._odd is None or abs(self._odd[0] - left) > 0.02:
                    self._odd = (left, now)
                if now - self._odd[1] < 7:          # (it's read every 3 s)
                    return
                self._seen = []
        self._odd = None
        self._seen.append((self.work, left))

    def scraping(self, now=None):
        """True while hull is coming off, False: it was, None: not begun."""
        if not self.work:
            return None
        return not self.done and (time.time() if now is None else now) - self.last <= TICK_S

    def seconds_left(self):
        """Seconds of scraping still to go at the latest pace, or None. The
        contract is completed at about 0 % (seen on a Scorpius Antares)."""
        if not self._seen or self.done:
            return None
        at, left = self._seen[-1]
        since = next(((w, v) for w, v in self._seen if at - w <= PACE_S), None)
        if since is None or at - since[0] < 45 or since[1] - left < 0.05:
            since = (0.0, 1.0)                      # too little of it read: since the start
        took, gone = at - since[0], since[1] - left
        if took < 20 or gone < 0.03:
            return None
        return max(0.0, left * took / gone - (self.work - at))


def _tokens(s):
    return {t for t in re.split(r"[^a-z0-9]+", s.lower()) if t and t != "gs"}


class Jobs:
    """The wrecks of this session, from Game.log. LogExtras holds the lock."""

    def __init__(self):
        self.open = {}           # mission id -> Job
        self.last = None         # the Job finished last

    def tick(self, m, oid, at):
        """An objective of the contract `m` was logged as in progress."""
        o = m.objectives.get(oid)
        if at is None or o is None or not _TASK.match(o.text.strip().rstrip(" :")):
            return
        job = self._job(m)
        if job:
            job.tick(at)

    def _job(self, m):
        w = wreck([m])
        if w is None:
            return None
        job = self.open.get(m.id)
        if job is None:
            job = self.open[m.id] = Job(w, m)
        job.wreck = w
        return job

    def ended(self, m, complete, at):
        """The contract `m` is over; before it's dropped from the list."""
        job = self._job(m)
        self.open.pop(m.id, None)
        if job and complete and at is not None:
            job.done = job.last = at
            self.last = job

    def destroyed(self, line, at, player):
        """A <Vehicle Destroyed> line: a wreck of yours came apart?"""
        d = _DESTROYED.search(line)
        if not d or at is None:
            return
        cls, mine = _tokens(d["cls"].split("_", 1)[-1]), bool(player) and d["killer"] == player
        jobs = [j for j in (self.last, *self.open.values()) if j and not j.broken and j.last is not None]
        job = next((j for j in sorted(jobs, key=lambda j: -j.last) if cls <= _tokens(j.wreck.ship)), None)
        if job is None:
            if not mine:
                return                  # someone else's
            job = self.last = Job(Wreck(d["cls"].split("_", 1)[-1].replace("_", " "), None, None, "", True))
        job.broken = job.last = at
        job.end = "BROKEN UP" if d["why"] == "GameRules" else "DESTROYED"

    def current(self, missions, now=None):
        """The Job to show, or None: the wreck you're scraping, else the one
        you've just finished, else the one of the contract taken last."""
        now = time.time() if now is None else now
        jobs = [j for m in missions if (j := self._job(m))]
        busy = [j for j in jobs if j.last is not None and now - j.last < 300]
        if busy:
            return max(busy, key=lambda j: j.last)
        up, old = jobs[-1] if jobs else None, self.last
        if old and now - old.last < (NEXT_S if up else KEEP_S) and not (up and (up.wreck.found or old.broken)):
            return old
        return up


_PARTS = (("power_plants", "power plant"), ("shield_generators", "shield"), ("coolers", "cooler"),
          ("quantum_drives", "quantum drive"))


def facts_of(d):
    """What the page shows of the wiki's answer for a ship."""
    parts = []
    for kind, name in _PARTS:
        by = {}
        for c in d.get("components") or ():
            if c.get("type") == kind and c.get("size"):
                by[str(c["size"])] = by.get(str(c["size"]), 0) + int(c.get("mounts") or 1)
        parts += [f"{n}× S{size} {name}" if n > 1 else f"S{size} {name}" for size, n in sorted(by.items())]
    size = d.get("size")
    dim = d.get("dimension") or {}
    lwh = [dim.get(k) for k in ("length", "width", "height")]
    return {"name": d.get("name"), "size": size.get("en_EN") if isinstance(size, dict) else size,
            "role": d.get("role"), "mass": d.get("mass_hull") or d.get("mass"),
            "lwh": lwh if all(isinstance(v, (int, float)) and v for v in lwh) else None,
            "cargo": d.get("cargo_capacity"), "parts": parts,
            "scm": (d.get("speed") or {}).get("scm"), "top": (d.get("speed") or {}).get("max")}


class Facts:
    """Ships' facts from the wiki, looked up once by name and kept. Never blocks."""

    def __init__(self, path=FACTS_FILE):
        self.path, self.enabled = path, True
        self._lock, self._busy, self._failed = threading.Lock(), set(), {}
        try:
            self._d = json.loads(files.read(path))
        except (OSError, ValueError):
            self._d = {}

    def get(self, ship):
        """The facts (facts_of), or None: not known (yet)."""
        key = ship.lower()
        e = self._d.get(key)
        with self._lock:
            old = e is None or time.time() - e.get("at", 0) > FACTS_TTL_S
            if (old and self.enabled and key not in self._busy
                    and time.time() - self._failed.get(key, 0) > RETRY_S):
                self._busy.add(key)
                threading.Thread(target=self._fetch, args=(ship, key), name="wreck", daemon=True).start()
        return e and e.get("facts")

    def _fetch(self, ship, key):
        from . import wiki
        try:
            d = json.loads(wiki._get(wiki.API + urllib.parse.quote(ship)))["data"]
            with self._lock:
                self._d[key] = {"at": time.time(), "facts": facts_of(d)}
                files.write(self.path, json.dumps(self._d))
        except Exception as e:           # network, an unknown ship: later again
            self._failed[key] = time.time()
            log.info("wreck: nothing on %s from the wiki: %s", ship, e)
        finally:
            self._busy.discard(key)


facts = Facts()


def speeds(ship):
    """(SCM, top) speed of a ship class in m/s: the wiki's, else the salvage
    ships' own table, else (None, None)."""
    f = (facts.get(ship) if ship else None) or {}
    if f.get("scm") and f.get("top"):
        return f["scm"], f["top"]
    r = rig(ship)
    return (r.scm, r.top) if r else (None, None)
