"""Where places are, roughly, and how long it takes to fly between them.

Neither Game.log nor LIVE telemetry gives positions, so places are located
from their names (the names contracts and quantum targets use):

- Stanton's planets sit still in the game: their positions (Gm, in the star's
  plane) are below. Stations, moons and surface sites of a planet are taken
  as being at the planet: they are all within ~1 Gm of it, far less than the
  10-50 Gm between planets.
- Lagrange stations ("ARC-L1 Wide Forest Station") are placed at their
  Lagrange point: L1 at 0.85 of the planet's distance from the star, L2 at
  1.15, L3 opposite the star, L4 and L5 60 degrees ahead of and behind it
  (APPROXIMATE: which of L4 / L5 leads isn't verified).
- Pyro and Nyx places are known only by body ("Pyro V", "Levski" -> Nyx):
  no positions, so trips between bodies there use a typical leg.

travel(a, b) gives (minutes, Gm or None). The minutes are a planning
estimate, not a promise: quantum at QT_GM_PER_MIN plus a fixed overhead per
jump (spool, align, slow down, approach and land).
"""
import math
import re
from dataclasses import dataclass

# Planet positions in Gm (x, y); the star is at (0, 0).
PLANETS = {
    "Hurston": (12.850457, 0.0),
    "Crusader": (-18.962176, -2.664960),
    "ArcCorp": (18.587665, -22.151917),
    "microTech": (22.462016, 37.185626),
}
_LAGRANGE_CODE = {"HUR": "Hurston", "CRU": "Crusader", "ARC": "ArcCorp", "MIC": "microTech"}

# Name pattern -> (system, body). First match wins; Lagrange names are
# handled before these. "Pyro V L5" style names work through the Pyro rule.
BODY_RULES = [
    # Shubin facility codes start with the planet: SAL-2 (ArcCorp: Lyria),
    # SCD-1 (Crusader: Daymar), SMO-10 / SMCa-6 (microTech); before "Shubin"
    (r"\bS[Aa][A-Za-z]{1,2}-\d", "Stanton", "ArcCorp"),
    (r"\bS[Cc][A-Za-z]{1,2}-\d", "Stanton", "Crusader"),
    (r"\bS[Mm][A-Za-z]{1,2}-\d", "Stanton", "microTech"),
    (r"\bS[Hh][A-Za-z]{1,2}-\d", "Stanton", "Hurston"),
    (r"\bArcCorp|\bArea ?18|\bRiker|\bBaijini|\bLyria|\bWala|\bShubin|\bArcCorp Mining",
     "Stanton", "ArcCorp"),
    (r"\bCrusader|\bOrison|\bAugust Dunlow|\bSeraphim|\bCellin|\bDaymar|\bYela|\bGrim ?HEX"
     r"|\bKareah|\bComm Array ST2", "Stanton", "Crusader"),
    (r"\bHurston|\bLorville|\bTeasa|\bEverus|\bArial|\bAberdeen|\bMagda|\bIta\b|\bHDPC|\bHDMS"
     r"|\bHDES|\bComm Array ST1", "Stanton", "Hurston"),
    (r"\bmicroTech|\bNew Babbage|\bTressler|\bCalliope|\bClio|\bEuterpe|\bRayari"
     r"|\bComm Array ST4", "Stanton", "microTech"),
    (r"\bPyro (?:Gateway|Jump)", "Stanton", None),     # in Stanton, by the jump point
    (r"\bNyx (?:Gateway|Jump)", "Stanton", None),
    (r"\bStanton (?:Gateway|Jump)", "Pyro", None),
    (r"\bPyro ?(VI|IV|V|III|II|I)\b", "Pyro", None),   # body filled in from the numeral
    (r"\bRuin Station", "Pyro", "Pyro VI"),              # its contracts say so
    (r"\bEndgame|\bRat'?s Nest|\bMegumi|\bDudley|\bSlowburn|\bWindfall",
     "Pyro", "Pyro V"),
    (r"\bCheckmate|\bStarlight|\bPatch City|\bGaslight|\bOrbituary|\bTerminus|\bPyro\b",
     "Pyro", None),
    (r"\bLevski|\bDelamar|\bGlaciem|\bKeeger|\bNyx\b", "Nyx", None),
]
_BODY_RX = [(re.compile(rx, re.I), system, body) for rx, system, body in BODY_RULES]
_LAGRANGE = re.compile(r"\b(ARC|CRU|HUR|MIC)[- ]?L([1-5])\b", re.I)

# Planning numbers (minutes)
QT_GM_PER_MIN = 12.0       # ~0.2 Gm/s: a mid-size quantum drive, cruise speed
JUMP_MIN = 2.0             # spool, align, accelerate and slow down, per jump
LOCAL_HOP_MIN = 3.0        # planet <-> its station / moon / surface
UNKNOWN_LEG_MIN = 8.0      # two places we can't place in the same system
SYSTEM_JUMP_MIN = 20.0     # through a jump point to another system
STOP_MIN = 5.0             # land, walk to the freight elevator, take off
SCU_MIN = 0.03             # per SCU moved by freight elevator


@dataclass(frozen=True)
class Place:
    name: str
    system: str | None
    body: str | None          # planet (or Lagrange point) it belongs to
    pos: tuple | None         # (x, y) Gm in Stanton, else None


def _rotate(p, deg):
    a = math.radians(deg)
    return (p[0] * math.cos(a) - p[1] * math.sin(a), p[0] * math.sin(a) + p[1] * math.cos(a))


def _lagrange(planet, n):
    x, y = PLANETS[planet]
    return {1: (x * 0.85, y * 0.85), 2: (x * 1.15, y * 1.15), 3: (-x, -y),
            4: _rotate((x, y), 60), 5: _rotate((x, y), -60)}[n]


_cache = {}


def locate(name):
    """Place for a name (system / body / position may be None)."""
    if not name:
        return Place("", None, None, None)
    hit = _cache.get(name)
    if hit:
        return hit
    m = _LAGRANGE.search(name)
    if m:
        planet = _LAGRANGE_CODE[m[1].upper()]
        n = int(m[2])
        place = Place(name, "Stanton", f"{m[1].upper()}-L{n}", _lagrange(planet, n))
    else:
        place = Place(name, None, None, None)
        for rx, system, body in _BODY_RX:
            mm = rx.search(name)
            if mm:
                if system == "Pyro" and body is None and mm.groups():
                    body = f"Pyro {mm[1].upper()}"
                pos = PLANETS.get(body) if system == "Stanton" else None
                place = Place(name, system, body, pos)
                break
        else:
            # "ARC" / "CRU" / ... alone at the start (e.g. "ARC-L1" read off a screen)
            m2 = re.match(r"(ARC|CRU|HUR|MIC)\b", name, re.I)
            if m2:
                planet = _LAGRANGE_CODE[m2[1].upper()]
                place = Place(name, "Stanton", planet, PLANETS[planet])
    if len(_cache) > 500:
        _cache.clear()
    _cache[name] = place
    return place


def body_of(name):
    """The planet (or Lagrange point, or Pyro body) of a place, or None."""
    return locate(name).body


def same_place(a, b):
    a, b = (a or "").lower(), (b or "").lower()
    return bool(a and b) and (a in b or b in a)


_SYSTEM_ONLY = re.compile(r"^(?:Stanton|Pyro|Nyx)(?: System)?$", re.I)


def only_system(name):
    """The name says no more than a system: "Pyro System"."""
    return bool(_SYSTEM_ONLY.match((name or "").strip()))


def jump_to(a, b):
    """The system `b` is in when it's another one than `a`'s, else None."""
    sa, sb = locate(a).system, locate(b).system
    return sb if sa and sb and sa != sb else None


def distance(a, b):
    """Gm between two place names, or None when either can't be placed."""
    pa, pb = locate(a), locate(b)
    if pa.pos is None or pb.pos is None:
        return None
    return math.dist(pa.pos, pb.pos)


def travel(a, b):
    """(minutes, Gm or None) to fly from place `a` to place `b` (names).
    `a` None (where you are isn't known): a typical leg."""
    if a and b and same_place(a, b):
        return 0.0, 0.0
    pa, pb = locate(a), locate(b)
    if not a or pa.system is None or pb.system is None:
        return UNKNOWN_LEG_MIN, None
    if pa.system != pb.system:
        return SYSTEM_JUMP_MIN + 2 * UNKNOWN_LEG_MIN, None
    if pa.body and pa.body == pb.body:
        return LOCAL_HOP_MIN, None
    gm = distance(a, b)
    if gm is None:
        return UNKNOWN_LEG_MIN, None
    return JUMP_MIN + gm / QT_GM_PER_MIN + LOCAL_HOP_MIN / 2, gm
