"""What a hotkey can do: the Stream Deck XL keys sc-deck had for the Xeneon
Edge and the in-game overlay.

- the XL's red left column: which page the Edge shows (four keys), and the
  Edge display on and off;
- the XL's HUD page: the overlay's route, server and scan panels on and off,
  swapping their sides, and stepping through your contracts' objectives;
- the XL's fleet keys beside MARKET: the cargo ship the market plans for,
  stepped through your fleet (bigger / smaller), or back to the ship last
  flown. The Edge's fleet buttons scroll to keep it in view.

Each Command has an id (kept in hotkeys.json), a label, a group for the
control window, its default hotkey ("" for none) and run(app). `app` is the
running app.App.

The Edge's pages have touch buttons beside them (edge.draw_rail) and the
display a switch in the control window, so those have no hotkey until you
give them one.

Defaults sit on Ctrl+Alt, which Star Citizen's default binds leave alone.
Edit them in the control window's Hotkeys tab (it warns when a combo steps
on a game bind), or in hotkeys.json.
"""
import logging
from dataclasses import dataclass, field
from typing import Callable

from . import edgectl, scanhud, serverhud

log = logging.getLogger(__name__)


@dataclass
class Command:
    id: str
    label: str
    group: str
    default: str
    run: Callable = field(repr=False)
    help: str = ""


COMMANDS = []
BY_ID = {}


def command(id, label, group, default="", help=""):
    def wrap(fn):
        c = Command(id, label, group, default, fn, help or (fn.__doc__ or "").strip())
        COMMANDS.append(c)
        BY_ID[id] = c
        return fn
    return wrap


# ---- the overlay over the game (the XL's HUD page) -------------------------
def _overlay_off():
    if not serverhud.enabled:
        edgectl.flash("OVERLAY IS OFF", "turn it on in StarEdge's options", "warn")
        return True
    return False


@command("hud.server", "Server health panel on / off", "Overlay (HUD)", "ctrl+alt+1")
def hud_server(app):
    """The server panel over the game: server FPS, ping, packet loss, your FPS."""
    if _overlay_off():
        return
    on = serverhud.toggle()
    edgectl.flash("SERVER PANEL " + ("ON" if on else "OFF"), "", "on" if on else "off")


@command("hud.route", "Contract route panel on / off", "Overlay (HUD)", "ctrl+alt+2")
def hud_route(app):
    """The contract route over the game."""
    if _overlay_off():
        return
    on = serverhud.toggle_route()
    edgectl.flash("ROUTE PANEL " + ("ON" if on else "OFF"), "", "on" if on else "off")


@command("hud.scan", "Scan signature panel on / off", "Overlay (HUD)", "ctrl+alt+5")
def hud_scan(app):
    """What the signature you aim at in scan mode is; needs OCR."""
    if _overlay_off():
        return
    if not scanhud.enabled:
        edgectl.flash("SCAN PANEL NEEDS OCR", "turn it on in StarEdge's options", "warn")
        return
    on = scanhud.toggle()
    edgectl.flash("SCAN PANEL " + ("ON" if on else "OFF"), "", "on" if on else "off")


@command("hud.swap", "Swap the panels' sides", "Overlay (HUD)", "ctrl+alt+3")
def hud_swap(app):
    """The route and server panels trade sides."""
    if _overlay_off():
        return
    serverhud.swap()
    edgectl.flash("PANELS SWAPPED", f"route {serverhud.side()}, server {serverhud.side(server=True)}")


def _title(t):
    from .contractinfo import clean_title
    return clean_title(t)[0] or "contract"


def _focus_step(app, d):
    if _overlay_off():
        return
    ex = app.extras
    cs = ex.contract_list() if ex is not None else []
    if not cs:
        serverhud.set_focus(None)
        edgectl.flash("NO CONTRACTS", "none in Game.log yet", "off")
        return
    ids = [c[0] for c in cs]
    cur = ids.index(serverhud.focus) if serverhud.focus in ids else len(cs)
    j = (cur + d) % (len(cs) + 1)             # the contracts, then "all"
    if j == len(cs):
        serverhud.set_focus(None)
        edgectl.flash("OBJECTIVES: ALL CONTRACTS", f"{len(cs)} contracts")
    else:
        serverhud.set_focus(cs[j][0])
        edgectl.flash(f"OBJECTIVES {j + 1}/{len(cs)}", _title(cs[j][1]))


@command("hud.objectives_next", "Objectives: next contract", "Overlay (HUD)", "ctrl+alt+4")
def hud_obj_next(app):
    """The route panel shows one contract's objectives: all, 1, 2, ..., all."""
    _focus_step(app, 1)


@command("hud.objectives_prev", "Objectives: previous contract", "Overlay (HUD)", "ctrl+alt+shift+4")
def hud_obj_prev(app):
    _focus_step(app, -1)


# ---- the Xeneon Edge (the XL's red left column) ----------------------------
def _page(app, slot):
    m = edgectl.choose(app.state.snapshot(), slot)
    edgectl.flash(f"EDGE: {edgectl.MODE_NAMES[m]}", edgectl.MODE_SUBS.get(m, ""))
    log.info("edge: %s (hotkey)", m)


@command("edge.power", "Edge display on / off", "Xeneon Edge")
def edge_power(app):
    """Off: only the overlay over the game and the hotkeys. It stays that way
    until you turn it on again, also after a restart."""
    if app.set_edge(app.edge is None):
        edgectl.flash("EDGE DISPLAY ON", "", "on")


@command("edge.page1", "Edge: FLIGHT (seated) / LOADOUT (on foot)", "Xeneon Edge")
def edge_p1(app):
    _page(app, 0)


@command("edge.page2", "Edge: MINING (seated) / PLACE (on foot)", "Xeneon Edge")
def edge_p2(app):
    _page(app, 1)


@command("edge.page3", "Edge: SALVAGE (seated) / VITALS (on foot)", "Xeneon Edge")
def edge_p3(app):
    _page(app, 2)


@command("edge.page4", "Edge: MARKET", "Xeneon Edge")
def edge_p4(app):
    _page(app, 3)


# ---- cargo fleet (the XL's arrows and HAUL WITH beside MARKET) -------------
def _ship_name(ship):
    m = edgectl.market
    if m is not None:
        for f in m.fleet:
            if f.ship == ship:
                return f.name
    return (ship or "?").replace("_", " ")


def _fleet_step(app, d):
    ex = app.extras
    if ex is None:
        edgectl.flash("FLEET NEEDS GAME.LOG EXTRAS", "turn them on in StarEdge's options", "warn")
        return
    ship = edgectl.step_ship(ex.prefs, d)
    if ship is None:
        edgectl.flash("NO CARGO FLEET", "pick your ships in StarEdge's options", "warn")
        return
    order = edgectl.fleet_order(ex.prefs)
    edgectl.flash(f"HAUL WITH {_ship_name(ship).upper()}",
                  f"{order.index(ship) + 1} of {len(order)}" if ship in order else "")
    log.info("edge: hauling with %s (hotkey)", ship)


@command("fleet.bigger", "Cargo fleet: previous ship (bigger hold)", "Cargo fleet", "ctrl+alt+comma")
def fleet_bigger(app):
    """The market plans for the next bigger ship of your cargo fleet (round
    and round), like the XL's left arrow."""
    _fleet_step(app, -1)


@command("fleet.smaller", "Cargo fleet: next ship (smaller hold)", "Cargo fleet", "ctrl+alt+period")
def fleet_smaller(app):
    """Like the XL's right arrow."""
    _fleet_step(app, 1)


@command("fleet.flown", "Cargo fleet: back to the ship last flown", "Cargo fleet", "ctrl+alt+slash")
def fleet_flown(app):
    """Like pressing HAUL WITH between the arrows."""
    ex = app.extras
    if ex is None:
        return
    ex.prefs.set_intent(None)
    edgectl.flash("HAUL WITH THE SHIP LAST FLOWN", _ship_name(ex.prefs.ship))


def defaults():
    return {c.id: c.default for c in COMMANDS}
