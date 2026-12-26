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
in a Vulture, else FLIGHT), the market on foot. HUD (the overlay's switches and
your cargo ship) is there everywhere. Getting into a different
ship forgets the seated choice. Without the game you flip between the two sets to
look at: prices work, the instruments are blank.

Also here: the ship to plan cargo runs for (MissionPrefs.intent), the
market the Edge built last (`market`), and the toast: a line across the
bottom of the Edge saying what a hotkey just did (flash()).
"""
import threading
import time

EXTRA_MODES = ("hud",)        # the overlay's switches and the cargo ship: always there
SEAT_MODES = ("flight", "mining", "salvage", "market")
FOOT_MODES = ("loadout", "place", "vitals", "market")
off_side = "seat"             # without the game: whose pages the buttons show (flip_side)
MODE_NAMES = {"flight": "FLIGHT", "mining": "MINING", "salvage": "SALVAGE",
              "market": "MARKET", "loadout": "LOADOUT", "place": "PLACE",
              "vitals": "VITALS", "hud": "HUD"}
MODE_ICONS = {"flight": "airplane", "mining": "pickaxe", "salvage": "magnet",
              "market": "chart_line", "loadout": "pistol", "place": "map_marker_radius",
              "vitals": "heart_pulse", "hud": "monitor_eye"}
MODE_SUBS = {"flight": "speed · alt", "mining": "ore prices", "salvage": "RMC · CMAT",
             "market": "cargo runs", "loadout": "guns · ammo", "place": "where am I",
             "vitals": "food · O₂ · aUEC", "hud": "panels · cargo"}

_lock = threading.Lock()
active = False          # an Edge window is open
market = None           # edge.Market the Edge built last (None: not showing one)
uex = None              # the Edge's uex.UexTrade (the deck's REFRESH key asks it again)
extras = None           # gamelog.LogExtras (app.py)
_route = {"at": -1e9, "model": None}
run_command = lambda cid: None      # runs a hotkey's command by id (app.py)
chosen = {"seat": None, "foot": None, "off": None}     # None: let the Edge choose
_seat_ship = None       # the ship the seated choice was made in


def side(s):
    """'seat' when sitting in a vehicle, else 'foot'; 'off' without the game
    (not running, or in its menus)."""
    if s is None or not s.live or s.menu_open:
        return "off"
    return "seat" if s.seated and s.in_vehicle else "foot"


def modes(s):
    """The four pages the buttons and page hotkeys pick from."""
    sd = side(s)
    return FOOT_MODES if (off_side if sd == "off" else sd) == "foot" else SEAT_MODES


def flip_side(s):
    """Without the game: the other four pages (in a ship / on foot)."""
    global off_side
    off_side = "foot" if off_side == "seat" else "seat"
    if mode(s) not in modes(s) + EXTRA_MODES:
        show(s, modes(s)[0])




def auto_mode(s):
    sd = side(s)
    if sd == "off":
        return None                 # the waiting screen, until you touch a page
    if sd == "foot":
        return "market"
    from .situation import ship_role           # mining / salvage ships by class name
    role = ship_role(s)
    return role if role in ("mining", "salvage") else "flight"


def mode(s):
    """The page the Edge shows now (None: the waiting screen)."""
    global _seat_ship
    sd = side(s)
    with _lock:
        if sd == "seat" and s.ship_class != _seat_ship:
            _seat_ship, chosen["seat"] = s.ship_class, None    # another ship
        pick = chosen[sd]
    return pick or auto_mode(s)


def choose(s, slot):
    """Button or key `slot`, as edgectl.modes orders them: show that page."""
    return show(s, modes(s)[slot])


def show(s, m):
    """Show page m."""
    global _seat_ship
    sd = side(s)
    with _lock:
        chosen[sd] = m
        if sd == "seat":
            _seat_ship = s.ship_class
    return m


def route_model():
    """The cargo route and contracts, as the overlay's route panel has them
    (overlay.build), worked out at most twice a second. None without Game.log."""
    if extras is None:
        return None
    now = time.monotonic()
    if now - _route["at"] > 0.5:
        from . import serverhud
        from .overlay import build
        _route.update(at=now, model=build(extras, True, serverhud.focus))
    return _route["model"]


def haul_step(prefs, d, hold=lambda ship: None):
    """The next (d=1, smaller) or previous ship of your cargo fleet, for the
    market and the route; hold(ship): its SCU, kept for the route's plan."""
    ship = step_ship(prefs, d)
    learn_hold(prefs, ship, hold(ship) if ship else None)
    _route["at"] = -1e9
    return ship


def learn_hold(prefs, ship, scu):
    if ship and scu and prefs.cargo.get(ship) != scu:
        prefs.cargo[ship] = scu
        prefs.save()


TOAST_S = 1.8           # a toast stays this long
toast = None            # (title, detail, level, monotonic time shown, seconds) or None


def flash(title, detail="", level="info", seconds=TOAST_S):
    """Show what a hotkey did across the bottom of the Edge for a moment.
    level: info (blue), on (green), off (grey), warn (amber), alert (red)."""
    global toast
    toast = (title, detail, level, time.monotonic(), seconds)
    if not active:
        import logging
        logging.getLogger(__name__).info("(no Edge display) %s %s", title, detail)


def current_toast(now=None):
    """(title, detail, level, 0..1 left) or None."""
    t = toast
    if t is None:
        return None
    age = (time.monotonic() if now is None else now) - t[3]
    if age > t[4]:
        return None
    return t[0], t[1], t[2], 1 - age / t[4]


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
fleet_scroll = 0.0      # how many ships are off to the left (part of one while dragged)
_fleet_sel = None       # the selected ship the row was last moved for


def fleet_window(n, sel):
    """How many of the n fleet buttons are off to the left. When another ship
    (index sel, or None) gets selected the row moves just enough to show it;
    otherwise it stays where you dragged it."""
    global fleet_scroll, _fleet_sel
    k = min(FLEET_SHOWN, n)
    if sel != _fleet_sel:
        _fleet_sel = sel
        if sel is not None:
            fleet_scroll = min(max(fleet_scroll, sel - k + 1), sel)
    fleet_scroll = min(max(0.0, fleet_scroll), float(n - k))
    return fleet_scroll


def scroll_fleet(d):
    """The arrow at the row's end: half a row that way (fleet_window keeps it
    inside)."""
    global fleet_scroll
    fleet_scroll = float(round(fleet_scroll) + d * (FLEET_SHOWN // 2))


def fleet_order(prefs):
    """Your cargo ships in the Edge's order (biggest hold first)."""
    m = market
    if m is not None and m.fleet:
        return [f.ship for f in m.fleet]
    return sorted(prefs.fleet, key=lambda f: -(prefs.cargo.get(f) or 0))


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
