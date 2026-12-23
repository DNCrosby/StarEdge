"""What hotkeys can change on the Xeneon Edge, shared in-process.

Star Citizen doesn't take kindly to touches on another screen (the cursor
shows up in game, and alt-tabbing out risks a crash), so the Edge's window
never takes focus. Its pages are picked with four touch buttons beside them
(edge.draw_rail), or hotkeys if you give them some (commands.py), as they
were with the four red keys down the Stream Deck XL's left column. Which
four depends on where you are:

    seated in a ship    on foot
    FLIGHT              LOADOUT   weapons, magazines, medpens, armour
    MINING              PLACE     where you are, its services, your map of it
    SALVAGE             VITALS    health, O2, food, water, money
    MARKET              MARKET    the UEX cargo market

Each choice is kept for its side: pick MARKET on foot and VITALS seated
and each comes back when you sit down or get up again. Until you pick,
the Edge chooses: the ship's job seated (MINING in a Prospector, SALVAGE
in a Vulture, else FLIGHT), the market on foot. Getting into a different
ship forgets the seated choice.

Also here: the ship to plan cargo runs for (MissionPrefs.intent), the
market the Edge built last (`market`), and the toast: a line across the
bottom of the Edge saying what a hotkey just did (flash()).
"""
import threading
import time

SEAT_MODES = ("flight", "mining", "salvage", "market")
FOOT_MODES = ("loadout", "place", "vitals", "market")
MODE_NAMES = {"flight": "FLIGHT", "mining": "MINING", "salvage": "SALVAGE",
              "market": "MARKET", "loadout": "LOADOUT", "place": "PLACE",
              "vitals": "VITALS"}
MODE_ICONS = {"flight": "airplane", "mining": "pickaxe", "salvage": "magnet",
              "market": "chart_line", "loadout": "pistol", "place": "map_marker_radius",
              "vitals": "heart_pulse"}
MODE_SUBS = {"flight": "speed · alt", "mining": "ore prices", "salvage": "RMC · CMAT",
             "market": "cargo runs", "loadout": "guns · ammo", "place": "where am I",
             "vitals": "food · O₂ · aUEC"}

_lock = threading.Lock()
active = False          # an Edge window is open
market = None           # edge.Market the Edge built last (None: not showing one)
uex = None              # the Edge's uex.UexTrade (the deck's REFRESH key asks it again)
chosen = {"seat": None, "foot": None}     # None: let the Edge choose
_seat_ship = None       # the ship the seated choice was made in


def side(s):
    """'seat' when sitting in a vehicle, else 'foot'."""
    return "seat" if s is not None and s.live and s.seated and s.in_vehicle else "foot"


def modes(s):
    return SEAT_MODES if side(s) == "seat" else FOOT_MODES


def auto_mode(s):
    if side(s) == "foot":
        return "market"
    from .situation import ship_role           # mining / salvage ships by class name
    role = ship_role(s)
    return role if role in ("mining", "salvage") else "flight"


def mode(s):
    """The page the Edge shows now."""
    global _seat_ship
    sd = side(s)
    with _lock:
        if sd == "seat" and s.ship_class != _seat_ship:
            _seat_ship, chosen["seat"] = s.ship_class, None    # another ship
        pick = chosen[sd]
    return pick or auto_mode(s)


def choose(s, slot):
    """Key `slot` (0..3), as the page hotkeys number them: show that page."""
    global _seat_ship
    sd = side(s)
    m = modes(s)[slot]
    with _lock:
        chosen[sd] = m
        if sd == "seat":
            _seat_ship = s.ship_class
    return m


TOAST_S = 1.8           # a toast stays this long
toast = None            # (title, detail, level, monotonic time shown) or None


def flash(title, detail="", level="info"):
    """Show what a hotkey did across the bottom of the Edge for a moment.
    level: info (blue), on (green), off (grey), warn (amber)."""
    global toast
    toast = (title, detail, level, time.monotonic())
    if not active:
        import logging
        logging.getLogger(__name__).info("(no Edge display) %s %s", title, detail)


def current_toast(now=None):
    """(title, detail, level, 0..1 left) or None."""
    t = toast
    if t is None:
        return None
    age = (time.monotonic() if now is None else now) - t[3]
    if age > TOAST_S:
        return None
    return t[0], t[1], t[2], 1 - age / TOAST_S


def next_ship(prefs):
    """Plan for the next ship of the fleet (biggest hold first, as the Edge
    shows them); after the last, back to the ship last flown (None)."""
    prefs.refresh()
    order = fleet_order(prefs)
    if not order:
        return None
    cur = prefs.intent
    nxt = order[0] if cur not in order else (
        None if order.index(cur) == len(order) - 1 else order[order.index(cur) + 1])
    prefs.set_intent(nxt)
    return nxt


FLEET_SHOWN = 6         # fleet buttons across the Edge's market header at once
fleet_first = 0         # index of the first one showing


def fleet_window(n, sel):
    """(first, last+1) of the fleet buttons showing: FLEET_SHOWN of the n,
    moved just enough to keep the selected one (index sel, or None) in view."""
    global fleet_first
    k = min(FLEET_SHOWN, n)
    first = min(max(0, fleet_first), n - k)
    if sel is not None:
        if sel < first:
            first = sel
        elif sel >= first + k:
            first = sel - k + 1
    fleet_first = first
    return first, first + k


def fleet_order(prefs):
    """Your cargo ships in the Edge's order (biggest hold first)."""
    m = market
    if m is not None and m.fleet:
        return [f.ship for f in m.fleet]
    return list(prefs.fleet)


def step_ship(prefs, d):
    """Plan for the ship d places on in the fleet (biggest hold first, round
    and round), from the one planned for now (or the one last flown)."""
    prefs.refresh()
    order = fleet_order(prefs)
    if not order:
        return None
    cur = prefs.intent or prefs.ship
    if cur in order:
        nxt = order[(order.index(cur) + d) % len(order)]
    else:
        nxt = order[0] if d > 0 else order[-1]
    prefs.set_intent(nxt)
    return nxt
