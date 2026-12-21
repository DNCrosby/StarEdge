"""The Edge pages picked with the page hotkeys (edgectl.py), beside the
flight instruments and the market that live in edge.py:

seated   MINING   ship status, and where each mineral sells best in this system
         SALVAGE  ship status, and who buys RMC, construction materials, scrap
on foot  LOADOUT  weapons and their magazines, spare magazines, medpens, armour
         PLACE    where you are, what UEX knows is here, and your own map of it
         VITALS   health, O2, food, water, body temperature, heart, money, outside

What the game doesn't send isn't shown: telemetry has no rock scan, no
salvage beam state and no rounds left, so the mining and salvage pages are
about the ship and the money, and the loadout counts magazines, not rounds.
Prices are UEX's (the same `commodities_prices_all` the market uses).
Maps are yours: put a picture in the config folder's maps/ (StarEdge > Open config folder) named after the
place (new_babbage.png, port_tressler.jpg, ...).
"""
import re
import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtCore import QPointF
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPen

from . import situation as layout
from .edge import (ACCENT, ALERT, BG, DIM, EDGE, H, INFO, MUTED, ON, PANEL, TEXT, W, WARN,
                   chip, drum_glass, drum_housing, draw_dial, draw_instrument, draw_roller, elide, fit, low_zones, panel,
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
def ship_panel(p, r, s, job):
    """Ship name, whether the mining / salvage head is on, hull, shields and
    fuel, speed and height, and any warning lights."""
    panel(p, r)
    x0 = r.left() + 28
    name = (s.ship_name or "SHIP").upper()
    text(p, x0, r.top() + 44, elide(p, name, 36, r.width() - 56, True), 36, TEXT, "l")
    om = s.operator_mode
    on = om == job.upper()
    label = f"{job.upper()} {'ON' if on else 'OFF'}" if om else f"{job.upper()} ?"
    cw = chip(p, x0, r.top() + 82, label, ON if on else MUTED, filled=on, h=54, px=26)
    if om and not on:
        text(p, x0 + cw + 18, r.top() + 109, om.replace("_", " ").lower(), 24, DIM, "l",
             bold=False)
    hull, sh = s.hull, s.shield_level
    h2 = layout.ratio(s.instrument("hydrogen_fuel"))
    qt = s.qt_fuel
    qt = layout.ratio(qt[0]) if qt else None
    cells = (("HULL", hull, low_zones(0.5, 0.25)), ("SHIELDS", sh if sh is None or sh <= 1.0001
                                                    else None, low_zones(0.4, 0.15)),
             ("H₂", h2, low_zones(0.25, 0.10)), ("QT FUEL", qt, low_zones(0.25, 0.10)))
    cw = (r.width() - 40) / 4
    rad = min(70, cw / 2 - 16)
    cy = r.top() + 300
    for i, (lab, v, zones) in enumerate(cells):
        cx = r.left() + 20 + cw * (i + 0.5)
        col = ALERT if v is not None and v < zones[0][1] else \
            WARN if v is not None and v < zones[1][1] else ACCENT
        gauge(p, cx, cy, rad, v, col, lab, "—" if v is None else f"{v * 100:.0f}%",
              value_color=col if col is not ACCENT else None)
    y = r.top() + 470
    spd, ralt = s.speed, s.radar_altitude
    text(p, x0, y, "SPEED", 22, MUTED, "l")
    text(p, x0, y + 50, "—" if spd is None else f"{spd:,.0f} m/s", 44, TEXT, "l", mono=True)
    mid = r.left() + r.width() / 2 + 10
    text(p, mid, y, "RADAR ALT", 22, MUTED, "l")
    low = ralt is not None and ralt < 50 and not s.landed
    text(p, mid, y + 50, "—" if ralt is None or ralt > 20000 else f"{ralt:,.0f} m", 44,
         WARN if low else TEXT, "l", mono=True)
    lights = []
    for key, lab in (("pwr", "PWR"), ("cool", "COOL"), ("shld", "SHLD"), ("thr", "THR"),
                     ("hit", "HIT"), ("prox", "PROX"), ("qdrv", "QDRV")):
        a = s.annunciator(key) or ""
        if a.startswith(("MINOR", "MAJOR")):
            lights.append((lab, ALERT if a.startswith("MAJOR") else WARN))
    x = x0
    for lab, col in lights:
        x += chip(p, x, r.bottom() - 82, lab, col, h=52, px=24) + 12
    if not lights:
        text(p, x0, r.bottom() - 56, "no warning lights", 22, DIM, "l", bold=False)


def sales_note(at):
    if not at:
        return "UEX"
    return f"UEX · {max(0, (time.time() - at) / 60):.0f} min ago"


ORE = QColor("#d9a441")          # the ore in the hold gauge
QUALITY_MAX = 1000                # mineral quality scale (the game's 0..1000)
INSTABILITY_MAX = 100             # instability dial's end (bigger readings pin it)
MINING_TOP_H = 200                # the sell strip across the top, as the compass in flight


def draw_mining(p, view):
    """Laid out like the flight page: a strip across the top (here: where
    minerals sell best), then panels of instruments: the ore hold, the
    laser and the rock (round cockpit dials), the ship.
    Laser power, the rock scan and the hold aren't in telemetry: they're
    read off the HUD by OCR (ocr_regions.json "mining") when it's set up."""
    s, uex = view.s, view.uex
    sc = getattr(s, "screen", None) or {}
    sell_strip(p, QRectF(M, M, W - 2 * M, MINING_TOP_H), uex)
    top = M + MINING_TOP_H + 20
    h = H - top - M
    hold_r = QRectF(M, top, 560, h)
    ship_r = QRectF(W - M - 600, top, 600, h)
    dials_r = QRectF(hold_r.right() + 20, top, ship_r.left() - 20 - hold_r.right() - 20, h)
    draw_hold(p, hold_r, sc.get("mining_hold"))
    draw_rock(p, dials_r, s, sc)
    draw_mining_ship(p, ship_r, s, sc)


def sell_strip(p, r, uex):
    """The best price per SCU for the top minerals in this system, as quote
    tiles on a ticker board."""
    p.setPen(QPen(EDGE, 2))
    p.setBrush(QColor("#06090d"))
    p.drawRoundedRect(r, 18, 18)
    if uex is None:
        nothing(p, r, "Ore prices come from UEX", "switch the cargo market on in StarEdge's options")
        return
    system, sales, at = uex.sales("mining")
    led_text(p, r.left() + 28, r.top() + 34, f"SELL IN {(system or '?').upper()}", 26, ACCENT)
    text(p, r.right() - 28, r.top() + 34, sales_note(at) + " · best price / SCU", 20, MUTED,
         "r", bold=False)
    if not sales:
        nothing(p, r.adjusted(0, 40, 0, 0), "Asking UEX for prices…" if system
                else "Location unknown")
        return
    n = 6
    gap = 14
    tw = (r.width() - 48 - gap * (n - 1)) / n
    for i, sale in enumerate(sales[:n]):
        x = r.left() + 24 + i * (tw + gap)
        tile = QRectF(x, r.top() + 64, tw, r.height() - 80)
        p.setPen(QPen(QColor("#1c2733"), 2))
        p.setBrush(QColor("#0b1016"))
        p.drawRoundedRect(tile, 12, 12)
        led_text(p, x + 18, tile.top() + 30, sale.code, 32, ACCENT)
        old = sale.age_s > OLD_PRICE_S
        led_text(p, x + tw - 18, tile.top() + 30, price(sale.price), 32,
                 DIM if old else ON, "r")
        scroll_text(p, x + 18, tile.top() + 74, short_place(sale.where), 22, tw - 36, TEXT)
        if sale.next_price:
            nxt = f"{price(sale.next_price)} {short_place(sale.next_where)}"
            scroll_text(p, x + 18, tile.top() + 104, nxt, 18, tw - 36, MUTED)


def draw_hold(p, r, hold):
    """The ore hold: a tank filling up from the bottom with its scale, and
    the SCU on a rolling counter."""
    panel(p, r)
    tank = QRectF(r.left() + 30, r.top() + 70, 130, r.height() - 100)
    text(p, tank.center().x(), r.top() + 40, "ORE HOLD", 28, MUTED)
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


def draw_rock(p, r, s, sc):
    """Round cockpit instruments: laser power, then the rock in your sights
    (resistance, instability, mineral quality)."""
    panel(p, r)
    laser = sc.get("mining_laser")
    res, inst, q = sc.get("rock_resistance"), sc.get("rock_instability"), sc.get("rock_quality")
    pct_labels = ((0, "0"), (0.25, "25"), (0.5, "50"), (0.75, "75"), (1, "100"))
    dials = (
        ("LASER POWER", laser, f"{laser * 100:.0f}" if laser is not None else None, "%",
         pct_labels, ()),
        ("RESISTANCE", res, f"{res * 100:.0f}" if res is not None else None, "%", pct_labels,
         ((0.6, 0.8, WARN), (0.8, 1.0, ALERT))),
        ("INSTABILITY", None if inst is None else inst / INSTABILITY_MAX,
         None if inst is None else f"{inst:,.1f}", "",
         tuple((k / 4, f"{INSTABILITY_MAX * k // 4}") for k in range(5)),
         ((0.5, 0.75, WARN), (0.75, 1.0, ALERT))),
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
        draw_instrument(p, cx, cy, rad, frac, labels, title_, val, unit, zones, minor=2)
    if s.operator_mode != "MINING":
        msg = "mining head off: the laser and scan readings show while it's on"
    elif not any(v is not None for v in (laser, res, inst, q)):
        msg = "read off the HUD (OCR): not set up for this screen yet"
    else:
        msg = None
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
    hull, sh = s.hull, s.shield_level
    h2 = layout.ratio(s.instrument("hydrogen_fuel"))
    qt = s.qt_fuel
    qt = layout.ratio(qt[0]) if qt else None
    cells = (("HULL", hull, low_zones(0.5, 0.25)),
             ("SHIELDS", sh if sh is None or sh <= 1.0001 else None, low_zones(0.4, 0.15)),
             ("H₂", h2, low_zones(0.25, 0.10)), ("QT", qt, low_zones(0.25, 0.10)))
    cw = (r.width() - 40) / 4
    rad = min(56, cw / 2 - 14)
    cy = r.bottom() - 110
    for i, (lab, v, zones) in enumerate(cells):
        cx = r.left() + 20 + cw * (i + 0.5)
        col = ALERT if v is not None and v < zones[0][1] else \
            WARN if v is not None and v < zones[1][1] else ACCENT
        gauge(p, cx, cy, rad, v, col, lab, "—" if v is None else f"{v * 100:.0f}%",
              value_color=col if col is not ACCENT else None)


def sale_row(p, x, y, w, sale):
    text(p, x, y + 16, sale.code, 26, ACCENT, "l", mono=True)
    text(p, x + 110, y + 16, elide(p, sale.name, 24, 260, True), 24, TEXT, "l")
    old = sale.age_s > OLD_PRICE_S
    pw = text(p, x + w, y + 16, price(sale.price), 32, DIM if old else ON, "r", mono=True)
    where = short_place(sale.where) + (f" · {sale.age_s / 86400:.0f} d old" if old else "")
    text(p, x + w - pw - 20, y + 16, elide(p, where, 22, w - pw - 420), 22, MUTED, "r",
         bold=False)
    if sale.next_price:
        nxt = f"{price(sale.next_price)} {short_place(sale.next_where)}"
        more = f" · {sale.places} places" if sale.places > 2 else ""
        text(p, x + w, y + 44, elide(p, nxt + more, 18, w - 110), 18, DIM, "r", bold=False)


def draw_salvage(p, view):
    s, uex = view.s, view.uex
    left = QRectF(M, M, 700, H - 2 * M)
    ship_panel(p, left, s, "salvage")
    r = QRectF(left.right() + GAP, M, W - M - left.right() - GAP, H - 2 * M)
    panel(p, r)
    if uex is None:
        nothing(p, r, "Prices come from UEX", "switch the cargo market on in StarEdge's options")
        return
    system, sales, at = uex.sales("salvage")
    title(p, r, f"WHO BUYS SALVAGE IN {(system or '?').upper()} · PRICE / SCU",
          sales_note(at))
    if not sales:
        nothing(p, r, "Asking UEX for prices…" if system else "Location unknown")
        return
    order = {"RMC": 0, "CMAT": 1, "SCRA": 2}
    sales = sorted(sales, key=lambda x: order.get(x.code, 9))
    cw = (r.width() - 48 - 2 * GAP) / 3
    for i, sale in enumerate(sales[:3]):
        x = r.left() + 24 + i * (cw + GAP)
        col = QRectF(x, r.top() + 80, cw, r.height() - 96)
        p.setPen(QPen(EDGE, 2))
        p.setBrush(QColor("#0d1319"))
        p.drawRoundedRect(col, 14, 14)
        text(p, x + 20, col.top() + 34, sale.code, 30, ACCENT, "l", mono=True)
        text(p, x + cw - 20, col.top() + 34, elide(p, sale.name, 22, cw - 150), 22, MUTED,
             "r", bold=False)
        text(p, x + 20, col.top() + 100, price(sale.price), 64, ON, "l", mono=True)
        scroll_text(p, x + 20, col.top() + 152, short_place(sale.where), 26, cw - 40, TEXT,
                    bold=True)
        y = col.top() + 206
        for place, pr in sale.ranked[1:7]:
            scroll_text(p, x + 20, y, short_place(place), 22, cw - 200, MUTED)
            text(p, x + cw - 20, y, price(pr), 24, TEXT, "r", mono=True)
            y += 40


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
    ch = (left.height() - 96) / max(4, len(weapons))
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
    y += 40
    for port, lab in ARMOUR_NAMES:
        if y > right.bottom() - 24:
            break
        cls = lo["armour"].get(port)
        text(p, x0, y, lab, 22, MUTED, "l", bold=False)
        text(p, x0 + 170, y, elide(p, name(cls) if cls else "—", 22, right.width() - 230), 22,
             TEXT if cls else DIM, "l")
        y += 34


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
    nx = r.left() + 210
    text(p, nx, cy, elide(p, wname, 38, 640, True), fit(p, wname, 38, 640, 26), TEXT, "l")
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
