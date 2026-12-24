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
# Pyro, and the jump points: from the game's own files (4.x). Like Stanton's
# planets they don't move.
PYRO = {
    "Pyro I": (1.720, -8.092), "Pyro II": (9.198, 5.311), "Pyro III": (-8.901, -15.417),
    "Pyro IV": (42.614, -7.273), "Pyro V": (42.285, -7.455), "Pyro VI": (-52.337, -43.918),
    "Pyro I L1": (1.675, -7.255), "Pyro I L2": (1.892, -8.901), "Pyro I L3": (-1.534, 8.431),
    "Pyro I L4": (7.868, -2.556), "Pyro I L5": (-6.148, -5.536),
    "Pyro II L1": (8.192, 4.923), "Pyro II L2": (10.118, 5.842), "Pyro II L3": (-10.460, -1.844),
    "Pyro II L4": (1.844, 10.460), "Pyro II L5": (8.137, -6.827),
    "Pyro III L1": (-7.768, -14.013), "Pyro III L2": (-9.791, -16.959), "Pyro III L3": (11.443, 13.637),
    "Pyro III L4": (8.901, -15.417), "Pyro III L5": (-11.443, 13.637),
    "Pyro V L1": (38.057, -6.710), "Pyro V L2": (46.514, -8.201), "Pyro V L3": (-37.185, 21.469),
    "Pyro V L4": (14.685, 40.348), "Pyro V L5": (3.742, -42.774),
    "Pyro VI L1": (-49.942, -43.415), "Pyro VI L2": (-54.297, -45.561), "Pyro VI L3": (48.311, 48.311),
    "Pyro VI L4": (23.368, -64.202), "Pyro VI L5": (-59.169, 34.161),
}
# (the system it's in, the system it leads to); None: not in the files
GATES = {
    ("Stanton", "Pyro"): (3.310, -27.979), ("Stanton", "Terra"): (51.118, -5.270), ("Stanton", "Nyx"): None,
    ("Pyro", "Stanton"): (-37.609, 37.436), ("Pyro", "Nyx"): (32.994, -38.152),
    ("Nyx", "Pyro"): (-12.0, 20.785), ("Nyx", "Stanton"): None,
}
_NUMERAL = {"1": "I", "2": "II", "3": "III", "4": "IV", "5": "V", "6": "VI"}
_LAGRANGE_CODE = {"HUR": "Hurston", "CRU": "Crusader", "ARC": "ArcCorp", "MIC": "microTech"}

# Name pattern -> (system, body). First match wins; Lagrange names are
# handled before these. "Pyro V L5" style names work through the Pyro rule.
BODY_RULES = [
    # Pyro's stations, before "... of Pyro VI" in the same text
    (r"\bCheckmate", "Pyro", "Pyro II L4"), (r"\bStarlight", "Pyro", "Pyro III L1"),
    (r"\bPatch City", "Pyro", "Pyro III L3"), (r"\bGaslight", "Pyro", "Pyro V L2"),
    (r"\bRod'?s Fuel", "Pyro", "Pyro V L4"), (r"\bRat'?s Nest", "Pyro", "Pyro V L5"),
    (r"\bEndgame", "Pyro", "Pyro VI L3"), (r"\bDudley", "Pyro", "Pyro VI L4"),
    (r"\bMegumi", "Pyro", "Pyro VI L5"),
    (r"\bOrbituary|\bBueno Ravine|\bShepherd'?s Rest|\bGolden Riviera|\bProspect Depot|\bBloom\b",
     "Pyro", "Pyro III"),
    (r"\bRuin Station|\bTerminus|\bLast Landings|\bCanard View|\bWatcher'?s Depot", "Pyro", "Pyro VI"),
    (r"\bJackson'?s Swap|\bSunset Mesa|\bSlowburn|\bMonox", "Pyro", "Pyro II"),
    (r"\bRustville|\bGray Gardens", "Pyro", "Pyro I"), (r"\bDinger'?s Depot", "Pyro", "Pyro IV"),
    (r"\bAshland|\bChawla'?s Beach|\bSeer'?s Canyon|\bFallow Field|\bFeo Canyon|\bSacren'?s Plot",
     "Pyro", "Pyro V"),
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
    (r"\bWindfall", "Pyro", "Pyro V"),
    (r"\bPyro\b", "Pyro", None),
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
    pos: tuple | None         # (x, y) Gm in its system, or None


def _rotate(p, deg):
    a = math.radians(deg)
    return (p[0] * math.cos(a) - p[1] * math.sin(a), p[0] * math.sin(a) + p[1] * math.cos(a))


def _lagrange(planet, n):
    x, y = PLANETS[planet]
    return {1: (x * 0.9, y * 0.9), 2: (x * 1.1, y * 1.1), 3: (-x, -y),
            4: _rotate((x, y), 60), 5: _rotate((x, y), -60)}[n]


_PYRO_L = re.compile(r"\b(?:Pyro |PYR|P)(VI|IV|V|III|II|I|[1-6])[-_ ]?L([1-5])\b", re.I)
_GATE = re.compile(r"\b(Stanton|Pyro|Nyx|Terra) (?:Gateway|Jump ?Point)(?: \((Stanton|Pyro|Nyx)\b)?", re.I)


def gateway(name, systems):
    """"Nyx Gateway" is a station in Stanton and another one in Pyro: the name
    with its system, "Nyx Gateway (Pyro)", from the first of `systems` that has
    one. Any other name as it is."""
    m = _GATE.search(name or "")
    if m and not m[2]:
        for system in systems:
            if (system, m[1].capitalize()) in GATES:
                return f"{name[:m.end()]} ({system}){name[m.end():]}"
    return name


_cache = {}


def locate(name):
    """Place for a name (system / body / position may be None)."""
    if not name:
        return Place("", None, None, None)
    hit = _cache.get(name)
    if hit:
        return hit
    m, p, g = _LAGRANGE.search(name), _PYRO_L.search(name), _GATE.search(name)
    if g and g[2] and (g[2].capitalize(), g[1].capitalize()) in GATES:
        system = g[2].capitalize()
        place = Place(name, system, None, GATES[system, g[1].capitalize()])
    elif p:
        body = f"Pyro {_NUMERAL.get(p[1], p[1].upper())} L{p[2]}"
        place = Place(name, "Pyro", body, PYRO.get(body))
    elif m:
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
                pos = (PLANETS if system == "Stanton" else PYRO).get(body)
                if pos is None and g:            # a gateway that doesn't say where: the rule's guess
                    pos = GATES.get((system, g[1].capitalize()))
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
    if a != b and (only_system(a) or only_system(b)):      # "Pyro" isn't "Ruin Station above Pyro VI"
        return False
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
    if pa.pos is None or pb.pos is None or pa.system != pb.system:
        return None
    return math.dist(pa.pos, pb.pos)


def _leg(p, q):
    """Minutes between two positions in one system (a typical leg when unknown)."""
    if p is None or q is None:
        return UNKNOWN_LEG_MIN
    gm = math.dist(p, q)
    return JUMP_MIN + gm / QT_GM_PER_MIN + LOCAL_HOP_MIN / 2 if gm else 0.0


def gm_text(gm):
    """A trip's length as the game writes it: '26 Gm', '4.5 Gm', '450 Mm', '80 km'."""
    if gm >= 0.9995:
        return f"{gm:.0f} Gm" if gm >= 9.95 else f"{gm:.1f} Gm"
    return f"{gm * 1e3:.0f} Mm" if gm >= 0.0009995 else f"{gm * 1e6:.0f} km"


def travel(a, b):
    """(minutes, Gm or None) to fly from place `a` to place `b` (names).
    `a` None (where you are isn't known): a typical leg."""
    if a and b and same_place(a, b):
        return 0.0, 0.0
    pa, pb = locate(a), locate(b)
    if not a or pa.system is None or pb.system is None:
        return UNKNOWN_LEG_MIN, None
    if pa.system != pb.system:
        return (_leg(pa.pos, GATES.get((pa.system, pb.system))) + SYSTEM_JUMP_MIN
                + _leg(GATES.get((pb.system, pa.system)), pb.pos)), None
    if pa.body and pa.body == pb.body:
        return LOCAL_HOP_MIN, None
    gm = distance(a, b)
    if gm is None:
        return UNKNOWN_LEG_MIN, None
    return _leg(pa.pos, pb.pos), gm
