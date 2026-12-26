"""The Edge pages picked with the page hotkeys (edgectl.py), beside the
flight instruments and the market that live in edge.py:

seated   MINING   ship status, and where each mineral sells best in this system
         SALVAGE  the depot and the boxes still to print, the wreck, who buys it
on foot  LOADOUT  weapons and their magazines, spare magazines, medpens, armour
         PLACE    where you are, what UEX knows is here, and your own map of it
         VITALS   health, O2, food, water, body temperature, heart, money, outside

What the game doesn't send isn't shown: telemetry has no rock scan, nothing of
the salvage beam and no rounds left, so the mining and salvage pages read the
HUD (ocr.py, salvage.py), and the loadout counts magazines, not rounds.
Prices are UEX's (the same `commodities_prices_all` the market uses).
Maps are yours: put a picture in the config folder's maps/ (StarEdge > Open config folder) named after the
place (new_babbage.png, port_tressler.jpg, ...).
"""
import difflib
import math
import re
import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtCore import QPointF
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPen

from . import itemart, mininglaser, salvage, scanhud
from . import situation as layout
from .edge import (ACCENT, ALERT, BG, DIM, EDGE, H, INFO, MUTED, ON, PANEL, TEXT, W, WARN,
                   board_frame, chip, chip_width, drum_glass, drum_housing, draw_dial, draw_instrument, draw_roller, elide, fit, fmt_speed, low_zones, panel,
                   scroll_text, short_place, text, wheel_body, wheel_shade)
from .ledfont import led_elide, led_text, led_width
from .paths import CONFIG_DIR

M, GAP = 24, 18
MAPS_DIR = CONFIG_DIR / "maps"
OLD_PRICE_S = 7 * 86400       # prices older than this are marked
SLOT_NAMES = {"wep_stocked_2": "BACK", "wep_stocked_3": "BACK", "wep_stocked_1": "BACK",
              "wep_sidearm": "SIDEARM", "weapon_attach_hand_right": "IN HAND"}
ARMOUR_NAMES = (("Armor_Helmet", "Helmet"), ("Armor_Torso", "Core"), ("Armor_Arms", "Arms"),
                ("Armor_Legs", "Legs"), ("Armor_Undersuit", "Undersuit"),
                ("backpack", "Backpack"))
SERVICES = (("is_refinery", "Refinery"), ("is_medical", "Medical"), ("is_food", "Food"),
            ("is_shop_fps", "Armour & weapons"), ("is_shop_vehicle", "Ship shop"),
            ("is_refuel", "Refuel"), ("is_repair", "Repair"), ("is_habitation", "Hab"),
            ("is_cargo_center", "Cargo centre"), ("has_docking_port", "Docking port"),
            ("has_freight_elevator", "Freight elevator"))


def q(c):
    """A render colour (str) or None -> QColor (None stays None)."""
    return None if c is None else QColor(c)


def price(v):
    return f"{v:,.0f}"


def title(p, r, s, note=None):
    """A board's heading line and rule."""
    nw = text(p, r.right() - 28, r.top() + 34, note, 20, MUTED, "r", bold=False) if note else 0
    text(p, r.left() + 28, r.top() + 34, elide(p, s, 26, r.width() - 80 - nw, True), 26,
         ACCENT, "l")
    p.setPen(QPen(EDGE, 2))
    p.drawLine(r.left() + 24, r.top() + 64, r.right() - 24, r.top() + 64)


def nothing(p, r, msg, sub=None):
    text(p, r.center().x(), r.center().y() - (20 if sub else 0), msg, 34, MUTED)
    if sub:
        text(p, r.center().x(), r.center().y() + 30, sub, 24, DIM, bold=False)


def gauge(p, cx, cy, rad, frac, color, label, value, zones=(), value_color=None):
    """A dial with its label above and value below."""
    draw_dial(p, cx, cy, rad, frac, color, zones)
    text(p, cx, cy - rad - 26, label, 24, MUTED)
    text(p, cx, cy + rad * 0.78, value, max(26, int(rad * 0.42)),
         DIM if frac is None and value == "—" else value_color or TEXT)


# ---- seated: the ship, for mining and salvage ----------------------------------
def sales_note(at):
    if not at:
        return "UEX"
    return f"UEX · {max(0, (time.time() - at) / 60):.0f} min ago"


ORE = QColor("#d9a441")          # the ore in the hold gauge
QUALITY_MAX = 1000                # mineral quality scale (the game's 0..1000)
INSTABILITY_MAX = 1000            # instability dial's end (bigger readings pin it)
MINING_TOP_H = 240                # the sell strip across the top, as the compass in flight


def draw_mining(p, view):
    """Laid out like the flight page: a strip across the top (here: where
    minerals sell best), then panels of instruments: the ore hold, the
    laser and the rock (round cockpit dials), the ship.
    Laser power, the rock scan and the hold aren't in telemetry: they're
    read off the HUD by OCR (ocr_regions.json "mining") when it's set up."""
    s, uex = view.s, view.uex
    sc = getattr(s, "screen", None) or {}
    HOLD.update(getattr(s, "ship_class", None), sc)
    sell_strip(p, QRectF(M, M, W - 2 * M, MINING_TOP_H), uex)
    top = M + MINING_TOP_H + 20
    h = H - top - M
    hold_r = QRectF(M, top, 560, h)
    ship_r = QRectF(W - M - 600, top, 600, h)
    dials_r = QRectF(hold_r.right() + 20, top, ship_r.left() - 20 - hold_r.right() - 20, h)
    draw_hold(p, hold_r, sc.get("mining_hold"))
    draw_rock(p, dials_r, s, sc)
    draw_mining_ship(p, ship_r, s, sc)


class HoldMemory:
    """What's in the ore hold, as last read off the HUD (which shows it only
    with the mining head on): kept for when you fly off to sell it."""

    def __init__(self):
        self.ship, self.items, self.at, self.total = None, [], 0.0, None

    def update(self, ship, sc, now=None):
        now = time.time() if now is None else now
        if ship != self.ship:
            self.ship, self.items, self.at, self.total = ship, [], 0.0, None
        items, hold = sc.get("mining_items"), sc.get("mining_hold")
        if hold is None or (not items and hold[0] > 0.01):
            return                            # not read, or a list that didn't read
        self.items, self.at, self.total = hold_items(items or []), now, hold[0]


HOLD = HoldMemory()


def hold_items(rows):
    """{material: SCU}-like [(name, scu)], most first, from the HUD's rows: the
    same ore at two qualities is one, inert material is left out."""
    known = {n.upper(): n for n in scanhud.ORES}
    out = {}
    for name, scu in rows:
        bare = name.split("(")[0].strip()
        if "INERT" in bare or "MATERIAL" in bare:
            continue
        near = difflib.get_close_matches(bare, known, 1, 0.75)
        n = known[near[0]] if near else bare.capitalize()
        out[n] = out.get(n, 0.0) + scu
    return sorted(out.items(), key=lambda kv: -kv[1])


def sell_tile(p, tile, code, value, where, sub, value_color=ON):
    """One material: its code and price, then where it sells and a remark."""
    p.setPen(QPen(QColor("#1c2733"), 2))
    p.setBrush(QColor("#0b1016"))
    p.drawRoundedRect(tile, 12, 12)
    x, w = tile.left() + 18, tile.width() - 36
    led_text(p, x, tile.top() + 25, code, 28, ACCENT)
    led_text(p, x + w, tile.top() + 25, value, 28, value_color, "r")
    sw = text(p, x + w, tile.top() + 60, sub, 18, MUTED, "r", bold=False) if sub else 0
    scroll_text(p, x, tile.top() + 60, where, 20, w - sw - 12, TEXT)


def sell_strip(p, r, uex):
    """Two rows of tiles on a ticker board: what's in the ore hold and where it
    sells best, then the best-paying minerals in this system."""
    p.setPen(QPen(EDGE, 2))
    p.setBrush(QColor("#06090d"))
    p.drawRoundedRect(r, 18, 18)
    if uex is None:
        nothing(p, r, "Ore prices come from UEX", "switch the cargo market on in StarEdge's options")
        return
    system, sales, at = uex.sales("mining")
    led_text(p, r.left() + 28, r.top() + 28, f"SELL IN {(system or '?').upper()}", 26, ACCENT)
    text(p, r.right() - 28, r.top() + 28, sales_note(at) + " · best price / SCU, refined", 20,
         MUTED, "r", bold=False)
    n, gap, head = 6, 14, 118                 # tiles a row; the rows' names on the left
    tw = (r.width() - 48 - head - gap * (n - 1)) / n
    th, top = 80, r.top() + 54

    def tile(row, i):
        return QRectF(r.left() + 24 + head + i * (tw + gap), top + row * (th + 12), tw, th)
    for row, lab in enumerate(("IN HOLD", "BEST")):
        text(p, r.left() + 28, tile(row, 0).center().y() - (10 if row == 0 else 0), lab, 20,
             MUTED, "l")

    # row 1: the hold, worth most first
    by_name = {x.name: x for x in sales}
    mine = sorted(HOLD.items, key=lambda kv: -(by_name[kv[0]].price * kv[1]
                                               if kv[0] in by_name else 0))
    mid = tile(0, 0).center().y()
    if HOLD.at:
        age = time.time() - HOLD.at
        text(p, r.left() + 28, mid + 16, "now" if age < 60 else f"{age / 60:.0f} min ago"
             if age < 5400 else f"{age / 3600:.0f} h ago", 16, DIM, "l", bold=False)
    if not mine:
        text(p, tile(0, 0).left(), mid, "empty" if HOLD.at else
             "not read yet: it comes off the HUD while the mining head is on", 22, DIM, "l",
             bold=False)
    for i, (name, scu) in enumerate(mine[:n]):
        sale = by_name.get(name)
        amount = f"{scu:.1f} SCU"
        if sale:
            sell_tile(p, tile(0, i), sale.code, price(sale.price), short_place(sale.where),
                      amount, DIM if sale.age_s > OLD_PRICE_S else ON)
        else:
            sell_tile(p, tile(0, i), name[:4].upper(), "—", "no buyer known"
                      if sales else "no prices yet", amount, DIM)

    # row 2: what pays best here
    if not sales:
        text(p, tile(1, 0).left(), tile(1, 0).center().y(), "asking UEX for prices…" if system
             else "location unknown", 22, DIM, "l", bold=False)
    for i, sale in enumerate(sales[:n]):
        sell_tile(p, tile(1, i), sale.code, price(sale.price), short_place(sale.where), "",
                  DIM if sale.age_s > OLD_PRICE_S else ON)


def fill_tank(p, r, name, hold):
    """A panel with a tank at its left, filling up from the bottom with its
    scale. Returns (the tank, 0..1 or None)."""
    panel(p, r)
    tank = QRectF(r.left() + 30, r.top() + 70, 130, r.height() - 100)
    text(p, tank.center().x(), r.top() + 40, name, 28, MUTED)
    drum_housing(p, tank, 12)
    wheel_body(p, tank, True)
    frac = None
    if hold:
        cur, cap = hold
        frac = max(0.0, min(1.0, cur / cap)) if cap else None
    if frac:
        fill = QRectF(tank.left() + 4, tank.bottom() - (tank.height() - 8) * frac - 4,
                      tank.width() - 8, (tank.height() - 8) * frac)
        g = QLinearGradient(fill.topLeft(), fill.topRight())
        g.setColorAt(0, ORE.darker(170))
        g.setColorAt(0.45, ORE)
        g.setColorAt(1, ORE.darker(200))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawRoundedRect(fill, 6, 6)
    for i in range(11):                        # scale: every 10 %, labelled every 25
        y = tank.bottom() - 4 - (tank.height() - 8) * i / 10
        big = i % 5 == 0
        p.setPen(QPen(TEXT if big else MUTED, 3 if big else 2))
        p.drawLine(QPointF(tank.right() - (34 if big else 18), y), QPointF(tank.right() - 4, y))
        if big:
            text(p, tank.right() + 14, y, f"{i * 10}%", 22, MUTED, "l", bold=False)
    wheel_shade(p, tank, True)
    drum_glass(p, tank)
    return tank, frac


def draw_hold(p, r, hold):
    """The ore hold: its tank, and the SCU on a rolling counter."""
    tank, frac = fill_tank(p, r, "ORE HOLD", hold)
    x = tank.right() + 90
    text(p, x, r.top() + 110, "SCU", 24, MUTED, "l")
    if hold:
        cur, cap = hold
        draw_roller(p, r.right() - 30, r.top() + 170, cur, 48, ORE if frac and frac > 0.9
                    else TEXT, digits=4)
        text(p, r.right() - 30, r.top() + 236, f"of {cap:,.0f} SCU", 26, MUTED, "r",
             bold=False)
        led_text(p, r.right() - 30, r.top() + 320, f"{frac * 100:.0f}%" if frac is not None
                 else "", 56, ALERT if frac and frac > 0.97 else ORE, "r")
    else:
        text(p, r.right() - 30, r.top() + 170, "—", 70, DIM, "r")
        text(p, r.right() - 30, r.top() + 240, "not read yet", 22, DIM, "r", bold=False)


INSTABILITY_MARKS = (0, 50, 100, 250, 500, 1000)


def instability_frac(v):
    """0..1 on the instability dial, on a square-root scale: rocks seen on
    LIVE 5.0 read 2 to 333, published ores 40 to 600, none under 0."""
    return math.sqrt(min(1.0, max(0.0, v) / INSTABILITY_MAX))


def module_note(mod):
    """(text, colour) for what the laser and its modules do to a reading (-35%: less, good)."""
    if not mod:
        return None
    return f"{'+' if mod > 0 else '\u2212'}{abs(mod) * 100:.0f}%", ALERT if mod > 0 else ON


def resistance_frac(v):
    """0..1 on the resistance dial, which runs -100 to 100 %."""
    return min(1.0, max(0.0, (v + 1) / 2))


def laser_zones(sc):
    """What the fitted laser can do with the rock in view: (resistance dial
    sectors, laser power dial sectors, a line of text), empty without a laser
    or rock read. Green: cracks it with power to spare, amber: barely, red: not.
    On the laser dial: the throttle under which the rock doesn't charge (amber)."""
    watts = mininglaser.power(sc.get("mining_head"), sc.get("mining_modules"))
    mass, res = sc.get("rock_mass"), sc.get("rock_resistance")
    if not watts:
        return (), (), None
    line = f"{sc['mining_head'].upper()} · {watts:,.0f} power"
    if not mass:
        return (), (), line
    easy, most = (resistance_frac(mininglaser.resistance_limit(mass, watts, k))
                  for k in (mininglaser.EASY, 1.0))
    backs = ((0.0, easy, ON), (easy, most, WARN), (most, 1.0, ALERT))
    if res is None:
        return backs, (), line
    need = mininglaser.needed(mass, res)
    line += f" · rock needs {need:,.0f}" if need < 1e6 else " · can't crack it"
    share = need / watts
    if share > 1:
        return backs, ((0.0, 1.0, ALERT),), line + " · TOO HARD"
    return backs, ((0.0, share, WARN), (share, 1.0, ON)), line


def draw_rock(p, r, s, sc):
    """Round cockpit instruments: laser power, then the rock in your sights
    (resistance, instability, mineral quality)."""
    panel(p, r)
    laser = sc.get("mining_laser")
    res, inst, q = sc.get("rock_resistance"), sc.get("rock_instability"), sc.get("rock_quality")
    res_backs, laser_backs, line = laser_zones(sc)
    backs = {"RESISTANCE": res_backs, "LASER POWER": laser_backs}
    note = {"RESISTANCE": module_note(sc.get("rock_resistance_mod")),
            "INSTABILITY": module_note(sc.get("rock_instability_mod"))}
    if sc.get("rock_quality_of"):          # the rock's best material, and its share
        note["QUALITY"] = sc["rock_quality_of"], TEXT
    pct_labels = ((0, "0"), (0.25, "25"), (0.5, "50"), (0.75, "75"), (1, "100"))
    dials = (
        ("LASER POWER", laser, f"{laser * 100:.0f}" if laser is not None else None, "%",
         pct_labels, ()),
        ("RESISTANCE", None if res is None else resistance_frac(res),
         f"{res * 100:.0f}".replace("-", "\u2212") if res is not None else None, "%",
         ((0, "\u2212100"), (0.25, "\u221250"), (0.5, "0"), (0.75, "50"), (1, "100")), ()),
        ("INSTABILITY", None if inst is None else instability_frac(inst),
         None if inst is None else f"{inst:,.1f}".replace("-", "\u2212"), "",
         tuple((instability_frac(v), f"{v}") for v in INSTABILITY_MARKS),
         ((instability_frac(50), instability_frac(100), WARN),
          (instability_frac(100), 1.0, ALERT))),
        ("QUALITY", None if q is None else q / QUALITY_MAX,
         None if q is None else f"{q:,.0f}", "of 1000",
         tuple((k / 4, f"{QUALITY_MAX * k // 4}") for k in range(5)),
         ((0.0, 0.25, ALERT), (0.25, 0.5, WARN), (0.75, 1.0, ON))),
    )
    n = len(dials)
    cw = r.width() / n
    rad = min(cw / 2.5, (r.height() - 70) / 2.3)
    cy = r.top() + 30 + (r.height() - 30) / 2
    for i, (title_, frac, val, unit, labels, zones) in enumerate(dials):
        cx = r.left() + cw * (i + 0.5)
        # nothing read: the needle rests at 0 (the reading stays a dash)
        draw_instrument(p, cx, cy, rad, frac or 0.0, labels, title_, val, unit, zones, minor=2,
                        note=note.get(title_) if val is not None else None,
                        backs=backs.get(title_, ()))
    if s.operator_mode != "MINING":
        msg = "mining head off: the laser and scan readings show while it's on"
    elif not any(v is not None for v in (laser, res, inst, q)):
        msg = "nothing read off the HUD (OCR): aim at a rock"
    else:
        msg = line
    if msg:
        text(p, r.center().x(), r.top() + 24, msg, 20, DIM, bold=False)


def draw_mining_ship(p, r, s, sc):
    """Mining head on or off, the rock's mass on a counter, and the ship:
    hull, shields, hydrogen and quantum fuel."""
    panel(p, r)
    x0 = r.left() + 28
    name = (s.ship_name or "SHIP").upper()
    led_text(p, x0, r.top() + 38, led_elide(name, 30, r.width() - 56), 30, TEXT)
    on = s.operator_mode == "MINING"
    chip(p, x0, r.top() + 68, "MINING ON" if on else "MINING OFF", ON if on else MUTED,
         filled=on, h=50, px=24)
    text(p, r.right() - 28, r.top() + 82, "ROCK MASS", 22, MUTED, "r")
    mass = sc.get("rock_mass")
    if mass is not None:
        draw_roller(p, r.right() - 28, r.top() + 150, mass, 40, TEXT, digits=6)
    else:
        text(p, r.right() - 28, r.top() + 150, "—", 60, DIM, "r")
    ship_dials(p, r, s, r.bottom() - 110)


def ship_dials(p, r, s, cy):
    """Hull, shields, hydrogen and quantum fuel in a row; nothing read: at 0."""
    hull, sh = s.hull, s.shield_level
    h2 = layout.ratio(s.instrument("hydrogen_fuel"))
    qt = s.qt_fuel
    qt = layout.ratio(qt[0]) if qt else None
    cells = (("HULL", hull, low_zones(0.5, 0.25)),
             ("SHIELDS", sh if sh is None or sh <= 1.0001 else None, low_zones(0.4, 0.15)),
             ("H₂", h2, low_zones(0.25, 0.10)), ("QT", qt, low_zones(0.25, 0.10)))
    cw = (r.width() - 40) / 4
    rad = min(56, cw / 2 - 14)
    for i, (lab, v, zones) in enumerate(cells):
        cx = r.left() + 20 + cw * (i + 0.5)
        col = ALERT if v is not None and v < zones[0][1] else \
            WARN if v is not None and v < zones[1][1] else ACCENT
        gauge(p, cx, cy, rad, v or 0.0, col, lab, "—" if v is None else f"{v * 100:.0f}%",
              value_color=DIM if v is None else col if col is not ACCENT else None)


def metres_text(v):
    """A distance to the wreck: (number, unit)."""
    if v < 1000:
        return f"{v:,.0f}", "m"
    return (f"{v / 1000:,.1f}", "km") if v < 1e5 else (f"{v / 1000:,.0f}", "km")


def _root(v, top):
    """0..1 on a square-root scale: the small values, where it matters, spread out."""
    return math.sqrt(min(1.0, max(0.0, v) / top))


REACH_M = 300                     # the distance dial's end (farther pins it)
BEAM_M = 150                      # how far the scraper beams reach (the game's data: salvage_head_*)
SPEEDS = (200, 1200)              # m/s, SCM and top: the speed dial of a ship whose own aren't known
RATE_MAX = 0.05                   # SCU/s, the extraction dial's end (it shows cSCU/s, as the HUD does)
SALVAGE_CODE = {"RMC": 0, "CMAT": 1, "SCRA": 2}
BUYERS_H = 330


def draw_salvage(p, view):
    """The depot and what's still to be printed, the wreck and the readings off
    the HUD, the ship, and a small board of who buys it."""
    s, uex = view.s, view.uex
    sc = getattr(s, "screen", None) or {}
    ship = getattr(s, "ship_class", None)
    salvage.DEPOT.update(ship, sc)
    system, sales, at = uex.sales("salvage") if uex is not None else (None, [], None)
    prices = {x.code: x.price for x in sales}
    h = H - 2 * M
    left = QRectF(M, M, 560, h)
    right = QRectF(W - M - 620, M, 620, h)
    mid = QRectF(left.right() + GAP, M, right.left() - left.right() - 2 * GAP, h)
    wreck_h = 252
    ex = getattr(s, "_extras", None)
    job, reward = ex.wreck() if ex is not None and hasattr(ex, "wreck") else (None, None)
    if job:
        job.sample(sc.get("salvage_left"))
    draw_depot(p, left, salvage.DEPOT, salvage.rig(ship), prices)
    draw_wreck(p, QRectF(mid.left(), mid.top(), mid.width(), wreck_h), s, sc, salvage.rig(ship), prices, job, reward)
    draw_salvage_dials(p, QRectF(mid.left(), mid.top() + wreck_h + GAP, mid.width(), h - wreck_h - GAP), s, sc, job)
    draw_salvage_ship(p, QRectF(right.left(), right.top(), right.width(), h - BUYERS_H - GAP), s)
    draw_buyers(p, QRectF(right.left(), right.bottom() - BUYERS_H, right.width(), BUYERS_H), uex, system, sales, at)


def worth(scu, prices, structural=None):
    """[(text, code)]: what this much sells for at best. Which material it is
    isn't on the HUD: RMC from scraping, CMAT from structural salvage; both when
    it isn't known."""
    codes = ("RMC", "CMAT") if structural is None else ("CMAT",) if structural else ("RMC",)
    return [(f"{scu * prices[c]:,.0f}", c) for c in codes if c in prices]


def draw_depot(p, r, depot, rig, prices):
    """What the ship has collected, and the boxes still to be printed from it."""
    read = depot.scu is not None
    cap = depot.cap
    fill_tank(p, QRectF(r.left(), r.top(), r.width(), r.height()), "DEPOT",
              (depot.scu, cap) if read and cap else None)
    x, xr = r.left() + 250, r.right() - 30
    age = time.time() - depot.at
    if read:
        draw_roller(p, xr, r.top() + 130, depot.scu, 48, TEXT, digits=4)
        text(p, xr, r.top() + 196, (f"{depot.scu:,.1f} of {cap:,.0f} SCU" if cap else f"{depot.scu:,.1f} SCU, size not read")
             + ("" if age < 60 else f" · {age / 60:.0f} min ago" if age < 5400
                else f" · {age / 3600:.0f} h ago"), 22, MUTED, "r", bold=False)
    else:
        text(p, xr, r.top() + 130, "—", 70, DIM, "r")
        text(p, xr, r.top() + 196, "not read yet", 22, DIM, "r", bold=False)
    p.setPen(QPen(EDGE, 2))
    p.drawLine(QPointF(x, r.top() + 236), QPointF(xr, r.top() + 236))
    led_text(p, x, r.top() + 270, "STILL TO PRINT", 24, ACCENT)
    if read and rig:
        boxes, rest, secs = salvage.to_print(depot.scu, rig)
        led_text(p, xr, r.top() + 330, f"{boxes}", 62, ON if boxes else DIM, "r")
        text(p, x, r.top() + 318, f"{'box' if boxes == 1 else 'boxes'} of", 22, MUTED, "l", bold=False)
        text(p, x, r.top() + 348, f"{rig.box} SCU", 26, TEXT, "l")
        took = f"{secs:.0f} s" if secs < 100 else f"{secs / 60:.0f} min"
        text(p, x, r.top() + 396, f"{took} to fill" if boxes else "less than a box", 22, MUTED, "l", bold=False)
        if rest >= 0.05:
            text(p, xr, r.top() + 396, f"{rest:.1f} SCU over", 20, DIM, "r", bold=False)
    else:
        text(p, xr, r.top() + 330, "—", 56, DIM, "r")
        if rig:
            text(p, x, r.top() + 330, f"{rig.box} SCU boxes", 22, DIM, "l", bold=False)
    p.setPen(QPen(EDGE, 2))
    p.drawLine(QPointF(x, r.top() + 436), QPointF(xr, r.top() + 436))
    led_text(p, x, r.top() + 470, "WORTH", 24, ACCENT)
    got = worth(depot.scu, prices, depot.structural) if read else []
    for i, (v, code) in enumerate(got):
        y = r.top() + 520 + i * 48
        text(p, x, y, f"as {code}" if len(got) > 1 else code, 22, MUTED, "l", bold=False)
        led_text(p, xr, y, v, 32, ON, "r")
    if not got:
        text(p, xr, r.top() + 520, "—", 40, DIM, "r")


def minutes_text(secs):
    return "less than a minute" if secs < 45 else f"{secs / 60:.0f} min"


def draw_wreck(p, r, s, sc, rig, prices, job=None, reward=None):
    """The ship you're taking apart: from your contract, its facts from the
    wiki, and what the HUD says it yields."""
    p.setPen(QPen(EDGE, 2))
    p.setBrush(QColor("#06090d"))
    p.drawRoundedRect(r, 18, 18)
    ex = getattr(s, "_extras", None)
    w = job and job.wreck
    x, xr = r.left() + 28, r.right() - 28
    state = sc.get("salvage_state")
    cw = 0
    if state:
        cw = chip_width(p, state, 22)
        chip(p, xr - cw, r.top() + 16, state, ON if salvage.GOOD[state] else ALERT, filled=True, h=46, px=22)
    end = job and (job.end or ("SCRAPED" if job.done else None))      # Game.log's word for it
    if end:
        ew = chip_width(p, end, 22)
        cw += ew + (12 if cw else 0)
        chip(p, xr - cw, r.top() + 16, end, ALERT if end == "DESTROYED" else ON, filled=True, h=46, px=22)
    head = f"WRECK · {w.ship.upper()}" if w else "WRECK"
    led_text(p, x, r.top() + 38, led_elide(head, 32, r.width() - 80 - cw), 32, ACCENT)
    f = None
    if w:
        salvage.facts.enabled = ex.info.enabled
        f = salvage.facts.get(w.ship)
    bits = [b for b in ((f"Claim #{w.claim}" if w.claim else None, w.place and short_place(w.place)) if w else ()) if b]
    if reward:
        bits.append(f"pays {reward:,.0f} aUEC")
    if job and job.work >= 45:
        bits.append(("scraped in " if job.done else "scraping for ") + minutes_text(job.work))
    if f:
        bits += [b for b in (f.get("size"), f.get("role")) if b]
    line = " · ".join(bits) if bits else "no salvage contract: the readings below are of what you aim at"
    scroll_text(p, x, r.top() + 84, line, 24, r.width() - 56, TEXT if bits else DIM)
    if f:
        dims = f"{' × '.join(f'{v:.0f}' for v in f['lwh'])} m" if f.get("lwh") else None
        mass = f"hull {f['mass'] / 1000:,.0f} t" if f.get("mass") else None
        own = " · ".join(b for b in (dims, mass) if b)
        parts = ", ".join(f.get("parts") or ())
        scroll_text(p, x, r.top() + 118, own + (f" · as built: {parts}" if parts else ""), 21,
                    r.width() - 56, MUTED)
    # what the HUD says of the piece in your sights
    vol, y_ = sc.get("salvage_volume"), sc.get("salvage_yield")
    est = None
    if y_ is None and vol and rig and rig.per_m3:
        est = vol * rig.per_m3
    amount = y_ if y_ is not None else est
    val = worth(amount, prices, True) if amount is not None else []
    mass = sc.get("salvage_mass")           # the Vulture's HUD has this, not the volume
    cells = (("MASS", f"{mass:,.1f}", "t") if vol is None and mass is not None else
             ("VOLUME", None if vol is None else f"{vol:,.0f}", "m³"),
             ("TARGET YIELD" if est is None else "YIELD, ABOUT", None if amount is None else f"{amount:,.1f}", "SCU"),
             ("WORTH AS CMAT", val[0][0] if val else None, "aUEC"))
    cwid = (r.width() - 56) / 3
    for i, (lab, v, unit) in enumerate(cells):
        cx = x + i * cwid
        text(p, cx, r.top() + 166, lab, 20, MUTED, "l")
        if v is None:
            text(p, cx, r.top() + 208, "—", 40, DIM, "l")
        else:
            nw = led_text(p, cx, r.top() + 208, v, 38, ON if i == 2 else TEXT)
            text(p, cx + nw + 12, r.top() + 212, unit, 22, MUTED, "l", bold=False)


def draw_speedometer(p, cx, cy, rad, s, spd):
    """The speed, slow flight spread out: green up to the ship's SCM speed and
    blue on to its top (NAV) speed, the colours of the mode chips."""
    ex = getattr(s, "_extras", None)
    salvage.facts.enabled = bool(getattr(getattr(ex, "info", None), "enabled", False))
    scm, top = salvage.speeds(getattr(s, "ship_class", None))
    known = bool(top)
    note = None
    if spd is not None and abs(spd) >= 1e6:              # in quantum
        note = ("km/s", MUTED)
    elif known and spd is not None:
        note = (f"m/s · {abs(spd) / top * 100:.0f}% of max", MUTED)
    if not known:
        scm, top = SPEEDS
    split = _root(scm, top)
    bands = ((0, split, ON), (split, 1, INFO)) if known else ()
    marks = [v for v in (0, 25, scm, round(top / 2, -1), top)
             if v in (0, scm, top) or min(abs(_root(v, top) - _root(x, top)) for x in (scm, top)) > 0.09]
    shown = (None if spd is None else f"{spd:.1f}" if abs(spd) < 9.95 else
             fmt_speed(abs(spd))[0] if abs(spd) >= 1e6 else f"{spd:,.0f}")
    draw_instrument(p, cx, cy, rad, 0.0 if spd is None else _root(abs(spd), top),
                    tuple((_root(v, top), f"{v:.0f}") for v in marks), "SPEED", shown, "m/s",
                    zones=bands, backs=bands, minor=2, note=note)


def draw_salvage_dials(p, r, s, sc, job=None):
    """Round cockpit instruments: your speed (telemetry), and what the salvage
    HUD shows."""
    panel(p, r)
    left, dist = sc.get("salvage_left"), sc.get("salvage_distance")
    rate, eff = sc.get("salvage_rate"), sc.get("salvage_efficiency")
    heads = sc.get("salvage_heads")
    pct = ((0, "0"), (0.25, "25"), (0.5, "50"), (0.75, "75"), (1, "100"))
    far = sc.get("salvage_state") == "OUT OF RANGE"
    # how long the rest takes: the pace of the percentage over the time the log
    # says you were scraping
    todo = job.seconds_left() if job and left is not None else None
    if job and job.done:
        pace = ("contract done", ON)
    elif job and job.scraping() is False:
        pace = ("% · paused", WARN)
    elif todo is not None:
        pace = ("% · under 1 min" if todo < 45 else f"% · about {todo / 60:.0f} min", ON)
    else:
        pace = None
    dn, du = metres_text(dist) if dist is not None else (None, "m")
    spd = s.speed
    rad = min((r.height() - 24) / 2.3, r.width() * 0.36 / 2.3)
    cx = r.left() + 12 + rad * 1.15
    draw_speedometer(p, cx, r.center().y(), rad, s, spd)
    # rings: in the beam's reach or not; how much hull is left; scraping well
    # (about 1 cSCU/s is usual in a Vulture); the scraper modules' range, 60-100 %
    reach = _root(BEAM_M, REACH_M)
    rings = {"DISTANCE": ((0, reach, ON), (reach, 1, ALERT)),
             "WRECK LEFT": ((0, 0.25, ALERT), (0.25, 0.5, WARN), (0.5, 1, ON)),
             "EXTRACTION": tuple((_root(a, RATE_MAX), _root(b, RATE_MAX), c) for a, b, c in
                                 ((0, 0.0025, ALERT), (0.0025, 0.01, WARN), (0.01, RATE_MAX, ON))),
             "EFFICIENCY": ((0, 0.6, ALERT), (0.6, 0.8, WARN), (0.8, 1, ON))}
    # the wreck's readings, two by two: a small dial, the number beside it
    dials = (
        ("DISTANCE", None if dist is None else _root(dist, REACH_M), dn, du,
         tuple((_root(v, REACH_M), f"{v}") for v in (0, 20, 75, BEAM_M, REACH_M)),
         (f"{du} · out of range", ALERT) if far and dist is not None else None),
        ("WRECK LEFT", left, None if left is None else f"{left * 100:.0f}", "%", pct, pace),
        ("EXTRACTION", None if rate is None else _root(rate, RATE_MAX), None if rate is None else f"{rate * 100:.2f}",
         "cSCU/s", tuple((_root(v, RATE_MAX), lab) for v, lab in
                        ((0, "0"), (0.0025, ".25"), (0.01, "1"), (0.025, "2.5"), (0.05, "5"))), None),
        ("EFFICIENCY", eff, None if eff is None else f"{eff * 100:.0f}", "%", pct,
         ("L {:.0f} · R {:.0f}".format(*(v * 100 for v in heads)), MUTED) if heads else None))
    quad = QRectF(cx + rad * 1.15 + 24, r.top() + 40, 0, 0)
    quad.setBottomRight(QPointF(r.right() - 12, r.bottom() - 10))
    cw, ch = quad.width() / 2, quad.height() / 2
    small = min((ch - 10) / 2.3, cw * 0.46 / 2.3)
    for i, (name, frac, val, unit, labels, note) in enumerate(dials):
        x, cy = quad.left() + cw * (i % 2), quad.top() + ch * (i // 2 + 0.5)
        # nothing read: the needle rests at 0 (the reading stays a dash)
        draw_instrument(p, x + small * 1.15, cy, small, frac or 0.0, labels, "", "", "",
                        zones=rings[name], minor=1)
        x += small * 2.3 + 16
        text(p, x, cy - 52, name, 22, MUTED, "l")
        if val is None:
            text(p, x, cy, "—", 44, DIM, "l")
        else:
            led_text(p, x, cy, val, 46, TEXT)
        text(p, x, cy + 48, note[0] if note else unit, 20, note[1] if note else MUTED, "l", bold=False)
    msg = None
    if s.operator_mode != "SALVAGE":
        msg = "salvage mode off: the wreck's readings show while it's on"
    elif not any(k in sc for k in salvage.KEYS):
        msg = "nothing read off the HUD (OCR): aim at a wreck"
    if msg:
        text(p, quad.center().x(), r.top() + 24, msg, 20, DIM, bold=False)


def draw_salvage_ship(p, r, s):
    """Salvage mode on or off, the printer, warning lights, and the ship's
    dials (at 0 with nothing read)."""
    panel(p, r)
    x0 = r.left() + 28
    name = (s.ship_name or "SHIP").upper()
    led_text(p, x0, r.top() + 38, led_elide(name, 30, r.width() - 56), 30, TEXT)
    on = s.operator_mode == "SALVAGE"
    x = x0 + chip(p, x0, r.top() + 66, "SALVAGE ON" if on else "SALVAGE OFF", ON if on else MUTED,
                  filled=on, h=48, px=22) + 12
    busy = (getattr(s, "screen", None) or {}).get("salvage_printer")
    if busy:
        x += chip(p, x, r.top() + 66, busy, ALERT if busy in ("BLOCKED", "FULL") else ON if busy == "READY" else ACCENT, h=48, px=22) + 12
    for key, lab in (("pwr", "PWR"), ("cool", "COOL"), ("shld", "SHLD"), ("thr", "THR"),
                     ("hit", "HIT"), ("prox", "PROX"), ("qdrv", "QDRV")):
        a = s.annunciator(key) or ""
        if a.startswith(("MINOR", "MAJOR")) and x < r.right() - 110:
            x += chip(p, x, r.top() + 66, lab, ALERT if a.startswith("MAJOR") else WARN, h=48, px=20) + 10
    ship_dials(p, r, s, r.bottom() - 96)


def draw_buyers(p, r, uex, system, sales, at):
    """Who buys salvage here, as the market's boards show things: code and
    name, the best place and the next one, the prices."""
    board_frame(p, r, f"SELL IN {(system or '?').upper()}", None, sales_note(at) if uex is not None else None)
    if uex is None or not sales:
        text(p, r.center().x(), r.center().y() + 20, "prices are off: switch on the cargo market" if uex is None else
             "asking UEX for prices…" if system else "location unknown", 22, DIM, bold=False)
        return
    x0, xr = r.left() + 28, r.right() - 28
    for i, sale in enumerate(sorted(sales, key=lambda x: SALVAGE_CODE.get(x.code, 9))[:3]):
        y = r.top() + 78 + i * 82
        if i % 2:
            p.fillRect(QRectF(r.left() + 12, y - 4, r.width() - 24, 82), QColor(255, 255, 255, 8))
        led_text(p, x0, y + 20, sale.code, 32, ACCENT)
        text(p, x0, y + 52, elide(p, sale.name, 16, 128), 16, MUTED, "l", bold=False)
        x = x0 + 142
        old = sale.age_s > OLD_PRICE_S
        pw = led_text(p, xr, y + 20, price(sale.price), 32, DIM if old else ON, "r")
        scroll_text(p, x, y + 20, short_place(sale.where) + (f" · {sale.age_s / 86400:.0f} d old" if old else ""),
                    22, xr - pw - x - 14, TEXT)
        if sale.next_price:
            nw = text(p, xr, y + 54, price(sale.next_price), 20, MUTED, "r", mono=True)
            scroll_text(p, x, y + 54, short_place(sale.next_where), 18, xr - nw - x - 14, MUTED)


# ---- on foot: loadout ---------------------------------------------------------
def draw_loadout(p, view):
    s, items = view.s, view.items
    ex = getattr(s, "_extras", None)
    lo = ex.loadout.snapshot() if ex is not None and hasattr(ex, "loadout") else None
    name = items.name if items is not None else (lambda c: c or "")
    cap = items.capacity if items is not None else (lambda c: None)
    left = QRectF(M, M, 1460, H - 2 * M)
    right = QRectF(left.right() + GAP, M, W - M - left.right() - GAP, H - 2 * M)
    panel(p, left)
    panel(p, right)
    title(p, left, "WEAPONS & TOOLS", "Game.log · magazines, not rounds: the game doesn't log "
                                      "shots")
    if lo is None or not (lo["weapons"] or lo["armour"] or lo["spares"]):
        nothing(p, left, "Nothing logged yet",
                "Game.log lists your gear when you load in and when you change it")
        title(p, right, "MEDPENS · SPARE MAGAZINES · ARMOUR")
        return
    weapons = lo["weapons"][:4]
    used = set()
    ch = (left.height() - 96) / max(3, len(weapons))
    for i, w in enumerate(weapons):
        r = QRectF(left.left() + 20, left.top() + 80 + i * ch, left.width() - 40, ch - 12)
        mag = w["mag"] or w["cls"] + "_mag"
        spare = lo["spares"].get(mag, 0)
        used.add(mag)
        tool = w["cls"].startswith("grin_multitool")
        weapon_card(p, r, w, name(w["cls"]), name(mag) if w["mag"] else None, spare,
                    None if tool else cap(mag))
    # right: medpens, spare magazines, armour
    x0, y = right.left() + 28, right.top() + 40
    text(p, x0, y, "MEDPENS", 24, MUTED, "l")
    n = lo["medpens"]
    itemart.frame(p, QRectF(x0 + 150, y - 27, 130, 56), lambda p, q: itemart.weapon(p, q, "crlf_consumable_healing_01"), 8)
    text(p, right.right() - 28, y + 4, str(n), 56, ALERT if n == 0 else ON, "r", mono=True)
    y += 74
    p.setPen(QPen(EDGE, 2))
    p.drawLine(right.left() + 24, y - 20, right.right() - 24, y - 20)
    text(p, x0, y, "SPARE MAGAZINES", 24, MUTED, "l")
    y += 40
    if not lo["spares"]:
        text(p, x0, y, "none", 24, ALERT, "l")
        y += 38
    for mag, k in sorted(lo["spares"].items(), key=lambda kv: kv[0] in used):
        fits = mag in used
        text(p, x0, y, f"{k} ×", 26, TEXT if fits else WARN, "l", mono=True)
        label = name(mag).replace(" Magazine", "") + ("" if fits else "  · no gun for it")
        text(p, x0 + 80, y, elide(p, label, 22, right.width() - 140), 22,
             MUTED if fits else WARN, "l", bold=False)
        y += 36
    y += 20
    p.setPen(QPen(EDGE, 2))
    p.drawLine(right.left() + 24, y - 20, right.right() - 24, y - 20)
    text(p, x0, y, "ARMOUR", 24, MUTED, "l")
    y += 26
    n, g = len(ARMOUR_NAMES), 10
    tw = (right.width() - 40 - (n - 1) * g) / n
    for i, (port, lab) in enumerate(ARMOUR_NAMES):
        cls = lo["armour"].get(port)
        armour_tile(p, QRectF(right.left() + 20 + i * (tw + g), y, tw, right.bottom() - 18 - y), lab,
                    name(cls) if cls else None, port, cls)


def armour_tile(p, r, lab, name, port, cls):
    """One piece of armour: its drawing, the slot and the name under it."""
    pic = QRectF(r.left(), r.top(), r.width(), max(40, r.height() - 92))
    itemart.frame(p, pic, lambda p, q: itemart.armour(p, q, port, cls))
    cx = r.center().x()
    text(p, cx, pic.bottom() + 20, lab, 18, MUTED, bold=False)
    words, lines = (name or "—").split(), [""]
    for w in words:                                   # up to three short lines
        new = (lines[-1] + " " + w).strip()
        if lines[-1] and elide(p, new, 17, r.width(), True) != new and len(lines) < 3:
            lines.append(w)
        else:
            lines[-1] = new
    for k, line in enumerate(lines):
        text(p, cx, pic.bottom() + 43 + k * 21, elide(p, line, 17, r.width(), True), 17, TEXT if name else DIM)


def weapon_card(p, r, w, wname, magname, spare, cap):
    hand = w["in_hand"]
    p.setPen(QPen(ACCENT if hand else EDGE, 4 if hand else 2))
    p.setBrush(QColor("#16324a") if hand else QColor("#0d1319"))
    p.drawRoundedRect(r, 14, 14)
    cy = r.center().y()
    slot = "UTILITY" if w["port"].startswith("utility") else SLOT_NAMES.get(w["port"], "")
    text(p, r.left() + 24, cy - 22, slot, 20, MUTED, "l")
    if hand:
        chip(p, r.left() + 24, cy + 2, "IN HAND", ACCENT, h=40, px=20)
    ph = r.height() - 20
    pw = min(300.0, ph * 2.15)
    itemart.frame(p, QRectF(r.left() + 190, r.top() + 10, pw, ph), lambda p, q: itemart.weapon(p, q, w["cls"]))
    nx = r.left() + 190 + pw + 28
    room = r.right() - 28 - nx - (0 if w["cls"].startswith("grin_multitool") else 490 if cap and magname else 260)
    text(p, nx, cy, elide(p, wname, 26, room, True), fit(p, wname, 38, room, 26), TEXT, "l")
    if w["cls"].startswith("grin_multitool"):
        return
    rx = r.right() - 28
    loaded = magname is not None
    total = (1 if loaded else 0) + spare
    col = ALERT if total == 0 else WARN if spare == 0 else TEXT
    text(p, rx, cy - 14, f"{'1' if loaded else '0'} + {spare}", 44, col, "r", mono=True)
    sub = "loaded + spare mags"
    if cap:
        sub += f" · {cap} a mag · up to {total * cap} rds"
    text(p, rx, cy + 30, sub, 20, MUTED, "r", bold=False)


# ---- on foot: place -----------------------------------------------------------
_map_cache = {}


def find_map(names):
    """Your picture for the most specific place you're in, or None."""
    if not MAPS_DIR.is_dir():
        return None, None
    for nm in reversed(names or []):
        slug = re.sub(r"[^a-z0-9]+", "_", nm.lower()).strip("_")
        for ext in ("png", "jpg", "jpeg", "webp"):
            f = MAPS_DIR / f"{slug}.{ext}"
            if f.is_file():
                key = (str(f), f.stat().st_mtime)
                if key not in _map_cache:
                    _map_cache.clear()
                    _map_cache[key] = QImage(str(f))
                return nm, _map_cache[key]
    return None, None


def draw_place(p, view):
    s, uex = view.s, view.uex
    names = s.location or []
    left = QRectF(M, M, 820, H - 2 * M)
    right = QRectF(W - M - 620, M, 620, H - 2 * M)
    mid = QRectF(left.right() + GAP, M, right.left() - GAP - left.right() - GAP, H - 2 * M)
    for r in (left, mid, right):
        panel(p, r)
    x0 = left.left() + 32
    if not names:
        nothing(p, left, "Location unknown", "telemetry, or Game.log once you use a terminal")
    else:
        here = names[-1]
        text(p, x0, left.top() + 50, elide(p, " › ".join(names[:-1]) or " ", 26,
                                            left.width() - 64), 26, MUTED, "l", bold=False)
        text(p, x0, left.top() + 130, here, fit(p, here, 76, left.width() - 64, 36), TEXT, "l")
        y = left.top() + 230
        j = s.jurisdiction
        if j:
            text(p, x0, y, "JURISDICTION", 20, MUTED, "l")
            text(p, x0, y + 38, elide(p, j, 30, left.width() - 64), 30, TEXT, "l")
            y += 100
        x = x0
        arm = s.armistice
        if arm is not None:
            x += chip(p, x, y, "ARMISTICE" if arm else "NO ARMISTICE", ON if arm else WARN,
                      h=54, px=24) + 14
        cs = s.crime_stat
        if cs:
            chip(p, x, y, f"CRIMESTAT {cs}", ALERT, h=54, px=24)
        y += 100
        sysname = uex.system() if uex is not None else None
        if sysname:
            text(p, x0, y, f"{sysname} system", 26, MUTED, "l", bold=False)
    # middle: your map
    shown, img = find_map(names)
    if img is not None and not img.isNull():
        box = mid.adjusted(14, 14, -14, -14)
        k = min(box.width() / img.width(), box.height() / img.height())
        w, h = img.width() * k, img.height() * k
        p.drawImage(QRectF(box.center().x() - w / 2, box.center().y() - h / 2, w, h), img)
        text(p, mid.right() - 24, mid.bottom() - 26, shown, 20, MUTED, "r", bold=False)
    else:
        slug = re.sub(r"[^a-z0-9]+", "_", (names[-1] if names else "new babbage").lower())
        nothing(p, mid, "No map of this place",
                f"put one at {MAPS_DIR / (slug.strip('_') + '.png')}")
    # right: what UEX knows is here
    title(p, right, "HERE (UEX)")
    if uex is None:
        nothing(p, right, "UEX is off")
        return
    _place, terms = uex.services()
    if not terms:
        nothing(p, right, "No terminals known here")
        return
    have = [lab for key, lab in SERVICES if any(t.get(key) for t in terms)]
    y, x = right.top() + 100, right.left() + 28
    for lab in have:
        tw = chip(p, 0, -1000, lab, ON, h=46, px=22)      # measure
        if x + tw > right.right() - 24:
            x, y = right.left() + 28, y + 60
        chip(p, x, y, lab, ON, filled=False, h=46, px=22)
        x += tw + 12
    y += 90
    text(p, right.left() + 28, y, "COMMODITY TERMINALS", 20, MUTED, "l")
    y += 40
    seen = []
    for t in terms:
        nm = t.get("name") or t.get("displayname") or "?"
        if nm not in seen:
            seen.append(nm)
    for nm in seen[:6]:
        text(p, right.left() + 28, y, elide(p, nm, 22, right.width() - 56), 22, TEXT, "l",
             bold=False)
        y += 34


# ---- on foot: vitals ----------------------------------------------------------
def draw_vitals(p, view):
    s = view.s
    g = s._gauge
    hp, o2 = s.health, s.oxygen
    hunger, thirst = g(s.a("vitals.hunger")), g(s.a("vitals.thirst"))
    bt = s.a("vitals.body_temperature")
    hr = layout.heart_rate(s)
    top_h = 430
    cells = [
        ("HEALTH", hp, f"{hp * 100:.0f}%" if hp is not None else "—", low_zones(0.5, 0.25),
         q(layout.level_color(hp, 0.5, 0.25)) or ON),
        ("OXYGEN", o2, f"{o2 * 100:.0f}%" if o2 is not None else "—", low_zones(0.3, 0.15),
         q(layout.level_color(o2, 0.3, 0.15)) or INFO),
        ("FOOD", hunger, f"{hunger * 100:.0f}%" if hunger is not None else "—", (),
         QColor("#c9a227")),
        ("WATER", thirst, f"{thirst * 100:.0f}%" if thirst is not None else "—", (),
         QColor("#4fa3e0")),
        ("BODY TEMP", (bt.current / bt.max) if bt is not None and bt.max else None,
         f"{bt.current:.1f}°" if bt is not None else "—", (), QColor("#e07a4f")),
        ("HEART", layout.heart_dial(s), f"{hr:.0f} bpm" if hr is not None else "—",
         ((layout._heart_frac(layout.HEART_WARN), layout._heart_frac(layout.HEART_ALERT), WARN),
          (layout._heart_frac(layout.HEART_ALERT), 1.0, ALERT)),
         q(layout.heart_color(s)) or ON),
    ]
    cw = (W - 2 * M - 5 * GAP) / 6
    for i, (lab, frac, val, zones, col) in enumerate(cells):
        r = QRectF(M + i * (cw + GAP), M, cw, top_h)
        panel(p, r)
        gauge(p, r.center().x(), r.top() + 230, 130, frac, col, lab, val, zones)
    y0 = M + top_h + GAP
    bh = H - M - y0
    money_r = QRectF(M, y0, 900, bh)
    panel(p, money_r)
    text(p, money_r.left() + 32, money_r.top() + 40, "WALLET", 24, MUTED, "l")
    uec = s.uec
    text(p, money_r.right() - 32, money_r.top() + bh / 2 + 18,
         "—" if uec is None else f"{uec:,} aUEC", 72, TEXT if uec is not None else DIM, "r",
         mono=True)
    env = QRectF(money_r.right() + GAP, y0, W - M - money_r.right() - GAP, bh)
    panel(p, env)
    e = s.a("environment")
    v = s.a("vitals")
    items = []
    if e is not None:
        t = e.external_temperature
        items += [("OUTSIDE", f"{t:.0f}°", ALERT if not -30 < t < 50 else TEXT),
                  ("AIR", "breathable" if e.breathable_atmosphere else "none",
                   TEXT if e.breathable_atmosphere else ALERT),
                  ("RADIATION", f"{e.ambient_radiation_rate:.2f}",
                   WARN if e.ambient_radiation_rate > 0.01 else TEXT)]
    if v is not None:
        items += [("GRAVITY", f"{v.gravity:.2f} g", TEXT)]
        if v.intoxication_level:
            items += [("INTOXICATION", str(v.intoxication_level), WARN)]
    if not items:
        nothing(p, env, "No surroundings reported yet")
        return
    iw = (env.width() - 40) / len(items)
    for i, (lab, val, col) in enumerate(items):
        x = env.left() + 20 + iw * (i + 0.5)
        text(p, x, env.top() + 44, lab, 22, MUTED)
        text(p, x, env.top() + bh / 2 + 24, val, fit(p, val, 56, iw - 24, 28), col)


PAGES = {"mining": draw_mining, "salvage": draw_salvage, "loadout": draw_loadout,
         "place": draw_place, "vitals": draw_vitals}
