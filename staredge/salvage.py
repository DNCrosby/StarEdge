"""Salvage: what the HUD says about it, the wreck you took a contract for, and
what's still to be printed into boxes.

Telemetry has nothing about salvage but that the mode is on, so the readings
come off the screen (ocr.py, region "salvage"), by the words the game's own
text file gives them (salvage_HUD_...): Depot (what the ship has collected and
not yet put into boxes), Target Yield, Volume, Efficiency, the state of the
target, SCU/s, and the contract's Remaining Salvage. Where they are on the
screen differs by cockpit: a value is looked for beside its label, then under
it, then over it.

The wreck's name comes from the contract (Game.log), its facts from the Star
Citizen wiki. How many SCU a whole wreck gives isn't published, so it isn't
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
STATES = (("OUT OF RANGE", "out of range", False), ("SHIELDED", "target shielded", False),
          ("TOO BIG", "size exceeded", False), ("TOO SMALL", "size insufficient", False),
          ("NO MATERIAL", "no material", False), ("NO SURFACE", "surface invalid", False),
          ("IN TOW", "target in tow", True), ("LOCKED", "target locked", True),
          ("TARGET VALID", "target valid", True), ("SURFACE VALID", "surface valid", True),
          ("NO TARGET", "no target", False))         # last: the other head may have one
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
          ("salvage_volume", ("volume",), _amount),
          ("salvage_left", ("remaining salvage", "remaining hull"), _percent))
_MARKER = ("salvage", "salvage claim", "wreckage", "debris", "target")
KEYS = tuple(k for k, _w, _v in LABELS) + ("salvage_efficiency", "salvage_heads", "salvage_rate", "salvage_distance", "salvage_state",
                                           "salvage_printer", "salvage_structural")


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
    for name, words, _ok in STATES:
        if any(words.replace(" ", "") in t for t in squeezed):
            out["salvage_state"] = name
            break
    for name, words in _BUSY:
        if any(words.replace(" ", "") in t for t in squeezed):
            out["salvage_printer"] = name
            break
    if any(w in t for t in squeezed for w in ("disintegrationfield", "fracturefield", "structuralsalvage")):
        out["salvage_structural"] = True
    rate = _rate(found)
    if rate is not None:
        # the marks around the number can read as digits ("10.00=" for 0.00)
        out["salvage_rate"] = 0.0 if out.get("salvage_state") == "NO TARGET" else rate
    d = _distance(found, aim)
    if d is not None:
        out["salvage_distance"] = d
    return out


def _rate(found):
    """SCU/s, of all the scraper heads together."""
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
    return sum(rates) if rates else None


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
        self.ship, self.scu, self.cap, self.at, self.structural = None, None, None, 0.0, None

    def update(self, ship, sc, now=None):
        if ship and ship != self.ship:
            self.__init__()
            self.ship = ship
        got = sc.get("salvage_depot")
        if got is not None:
            self.scu, self.at = got[0], time.time() if now is None else now
            self.cap = got[1] or self.cap
        if sc.get("salvage_structural"):
            self.structural = True
        elif sc.get("salvage_efficiency") is not None:
            self.structural = False              # the scraper's reading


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
