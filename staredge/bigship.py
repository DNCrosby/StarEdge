"""Where a ship that can't use a hangar (Hull C, D, E) can load and unload.

They need a loading dock: the box outside a station that they fly into. A
docking port or a freight elevator isn't enough: Starlight has both and no
loading dock. Which places have one comes from UEX's terminal list
(has_loading_dock), as uex.py keeps it on disk; before that is there, from the
list below. Without a clear answer it's None, never a guess.
"""
import json
import re

from . import fleet, uex

# with a loading dock (UEX, December 2026)
KNOWN = ("Baijini Point", "Everus Harbor", "Port Tressler", "Seraphim Station", "Pyro Gateway (Stanton)",
         "Terra Gateway (Stanton)", "Nyx Gateway (Stanton)", "Stanton Gateway (Pyro)", "Nyx Gateway (Pyro)",
         "Stanton Gateway (Nyx)", "Checkmate", "Orbituary", "Ruin Station", "Megumi Refueling", "Gaslight",
         "Levski")
WITHOUT = ("Starlight Service Station", "Endgame", "Patch City", "Rat's Nest", "Dudley & Daughters",
           "Rod's Fuel 'N Supplies", "Grim HEX")

_terminals, _mtime = [], None


def refresh():
    """Read the terminal list again when it changed; returns its version."""
    global _terminals, _mtime
    try:
        m = uex.CACHE_FILE.stat().st_mtime
        if m != _mtime:
            _mtime, _terminals = m, json.loads(uex.CACHE_FILE.read_text())["terminals"]
    except (OSError, ValueError, KeyError):
        pass
    return _mtime


def dock(place):
    """Whether `place` has a loading dock; None when that isn't known."""
    if not place:
        return None
    _, at = uex.match_terminals([place], _terminals)
    if any(t.get("has_loading_dock") for t in at):
        return True
    # a station without even a freight elevator: nobody has filled its data in
    if at and not all(t.get("space_station_name") and not t.get("has_freight_elevator") for t in at):
        return False
    n = _plain(place)
    # "Nyx Gateway" without its system: there's one in each system with a jump there
    if not at and re.fullmatch(r"\w+ gateway", place.strip(), re.I):
        docks = {}
        for t in _terminals:
            name = t.get("space_station_name") or ""
            if _plain(name).startswith(n):
                docks[name] = docks.get(name, False) or bool(t.get("has_loading_dock"))
        if docks and len(set(docks.values())) == 1:       # else it depends which one
            return next(iter(docks.values()))
    return True if any(_plain(k) in n for k in KNOWN) else False if any(_plain(k) in n for k in WITHOUT) else None


def _plain(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def ship(prefs, flying=None):
    """(name, in use) of the ship this is about: the one you fly, or the one
    picked to haul with (else last flown); or (False) one that's only in your fleet. None: no such ship."""
    for cls in (flying, prefs.intent or prefs.ship):
        if fleet.dock_only(cls):
            return _name(cls), True
    return next(((_name(c), False) for c in prefs.fleet if fleet.dock_only(c)), None)


def _name(cls):
    return " ".join(cls.split("_")[1:3])


def short(place):
    """'Ruin Station above Pyro VI' -> 'Ruin Station', 'Checkmate Station' stays."""
    return re.split(r"\s+(?:above|at|on|near|within)\s+", place)[0].replace(" Service Station", "")
