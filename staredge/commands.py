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

Defaults are Ctrl with keys no Star Citizen bind uses in any combination
(; ' \\ . 8 - =). Not Ctrl+Alt with the numbers: the game can read those as Alt+1 to 3,
its mining consumables and target pins. Hold the right Ctrl: the left one is
strafe down. The cargo ships are picked by touch, so those have none.
Edit them in the control window's Hotkeys tab (it warns when a combo steps
on a game bind), or in hotkeys.json.
"""
import logging
from dataclasses import dataclass, field
from typing import Callable

from . import edgectl, hudstate, players, scanhud, serverhud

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


@command("hud.server", "Server health panel on / off", "Overlay (HUD)", "ctrl+semicolon")
def hud_server(app):
    """The server panel over the game: server FPS, ping, packet loss, your FPS."""
    if _overlay_off():
        return
    on = serverhud.toggle()
    edgectl.flash("SERVER PANEL " + ("ON" if on else "OFF"), "", "on" if on else "off")


@command("hud.route", "Contract route panel on / off", "Overlay (HUD)", "ctrl+apostrophe")
def hud_route(app):
    """The contract route over the game."""
    if _overlay_off():
        return
    on = serverhud.toggle_route()
    edgectl.flash("ROUTE PANEL " + ("ON" if on else "OFF"), "", "on" if on else "off")


@command("hud.scan", "Scan signature panel on / off", "Overlay (HUD)", "ctrl+backslash")
def hud_scan(app):
    """What the signature you aim at in scan mode is; needs OCR."""
    if _overlay_off():
        return
    if not scanhud.enabled:
        edgectl.flash("SCAN PANEL NEEDS OCR", "this download doesn't have it" if app.settings["ocr"] else
                      "turn it on in StarEdge's options", "warn")
        return
    on = scanhud.toggle()
    edgectl.flash("SCAN PANEL " + ("ON" if on else "OFF"), "", "on" if on else "off")


@command("hud.swap", "Swap the panels' sides", "Overlay (HUD)", "ctrl+8")
def hud_swap(app):
    """The route and server panels trade sides."""
    if _overlay_off():
        return
    serverhud.swap()
    edgectl.flash("PANELS SWAPPED", f"route {serverhud.side()}, server {serverhud.side(server=True)}")


@command("hud.players", "Read the player counts", "Overlay (HUD)", "ctrl+minus")
def hud_players(app):
    """Players on your shard and server. Types r_displayinfo 3 into the game's
    console, reads it and turns it off again (about 2 s); needs OCR."""
    def done(got):
        app.bridge.call.emit(lambda: edgectl.flash(f"{got['shard']} PLAYERS ON THE SHARD", f"{got['server']} on your server", "on")
                 if got else edgectl.flash("NO PLAYER COUNT", players.error or "", "warn"))
    if players.busy:
        return
    if players.request(app, done) and not app.args.demo:
        edgectl.flash("READING THE PLAYER COUNTS", "the console opens for a moment")


@command("hud.store", "Store which panels are on", "Overlay (HUD)")
def hud_store(app):
    """Keep the panels as they are now, to recall later."""
    edgectl.flash("PANELS STORED", hudstate.names(hudstate.store()), "on")


@command("hud.recall", "Recall the stored panels", "Overlay (HUD)", "ctrl+equal")
def hud_recall(app):
    """Put the panels back as you stored them."""
    if _overlay_off():
        return
    d = hudstate.recall()
    if d is None:
        edgectl.flash("NO PANELS STORED", "store them on StarEdge's Status tab", "warn")
    else:
        edgectl.flash("PANELS RECALLED", hudstate.names(d), "on")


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


@command("hud.objectives_next", "Objectives: next contract", "Overlay (HUD)", "ctrl+period")
def hud_obj_next(app):
    """The route panel shows one contract's objectives: all, 1, 2, ..., all."""
    _focus_step(app, 1)


@command("hud.objectives_prev", "Objectives: previous contract", "Overlay (HUD)")
def hud_obj_prev(app):
    _focus_step(app, -1)


# ---- the Xeneon Edge (the XL's red left column) ----------------------------
def _page(app, slot):
    m = edgectl.choose(app.state.snapshot(), slot)
    edgectl.flash(f"EDGE: {edgectl.MODE_NAMES[m]}", edgectl.MODE_SUBS.get(m, ""))
    log.info("edge: %s (hotkey)", m)


@command("edge.power", "Secondary monitor on / off", "Xeneon Edge")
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


@command("edge.hud", "Edge: HUD switches", "Xeneon Edge")
def edge_hud(app):
    """The overlay's switches, the server's numbers and the scan."""
    edgectl.show(app.state.snapshot(), "hud")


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
    ship = edgectl.haul_step(ex.prefs, d, lambda x: app.catalog.scu(x) if app.catalog else None)
    if ship is None:
        edgectl.flash("NO CARGO FLEET", "pick your ships in StarEdge's options", "warn")
        return
    order = edgectl.fleet_order(ex.prefs)
    edgectl.flash(f"HAUL WITH {_ship_name(ship).upper()}",
                  f"{order.index(ship) + 1} of {len(order)}" if ship in order else "")
    log.info("edge: hauling with %s (hotkey)", ship)


@command("fleet.bigger", "Cargo fleet: previous ship (bigger hold)", "Cargo fleet")
def fleet_bigger(app):
    """The market plans for the next bigger ship of your cargo fleet (round
    and round), like the XL's left arrow."""
    _fleet_step(app, -1)


@command("fleet.smaller", "Cargo fleet: next ship (smaller hold)", "Cargo fleet")
def fleet_smaller(app):
    """Like the XL's right arrow."""
    _fleet_step(app, 1)


@command("fleet.flown", "Cargo fleet: back to the ship last flown", "Cargo fleet")
def fleet_flown(app):
    """Like pressing HAUL WITH between the arrows."""
    ex = app.extras
    if ex is None:
        return
    ex.prefs.set_intent(None)
    edgectl.flash("HAUL WITH THE SHIP LAST FLOWN", _ship_name(ex.prefs.ship))


def defaults():
    return {c.id: c.default for c in COMMANDS}
