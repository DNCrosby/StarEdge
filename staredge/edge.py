"""Flight instruments on a Corsair Xeneon Edge (the 2560x720 touch screen).

    staredge                                   # uses the Edge when it's connected
    staredge --edge-screen DP-5                # pick the screen by connector name
    staredge --edge-window                     # no Edge: show it in a window
    .venv/bin/python -m staredge.edge --demo     # just the Edge, synthetic telemetry
    .venv/bin/python -m staredge.edge --preview out.png --at 30   # draw once to a file

On Linux the Edge is an ordinary monitor (iCUE widgets don't run), so this is
a frameless full-screen Qt window on that screen, fed by the same GameState
as the decks:

- across the top, a compass tape with the heading, when the game sends one;
- left, speed: a moving scale, the number, km/h, boost and G;
- right, vertical speed (a counter whose first drum shows + or -, and an
  aircraft-style dial under it), then both altimeters, above sea level and
  radar (above the ground): each a counter over its wheel, with the
  striped ground bar beside the radar one (radar amber close to the
  ground, red when gear is up low and slow, or for PULL UP);
- middle: empty for now.
- with no heading (in space), or while the quantum drive spools or jumps,
  the compass gives way to the jump: step, destination, distance, arrival
  time and QT fuel.
- what it shows is picked with the four red-outlined keys down the Stream
  page hotkeys (edgectl.py): FLIGHT / MINING / SALVAGE / MARKET
  seated, LOADOUT / PLACE / VITALS / MARKET on foot; the pages besides
  these instruments and the market are in edge_pages.py.
- the market: a cargo market from UEX for where you stand (uex.py): a quote
  board of the most profitable runs for your hold and wallet, and a ticker
  tape of more along the bottom. Across the top, a button for each ship of
  your cargo fleet with what its best run here pays: touch one to plan for
  that ship (touch it again for the ship last flown).

The window asks never to take keyboard focus, even when touched (on Wayland
the desktop has to be told: platform/linux.py, touch_rule), so keystrokes
keep going to the game. Everything is drawn for 2560x720 and
scaled to the screen it lands on.
"""
import argparse
import logging
import math
import os
import re
import time
from dataclasses import dataclass

from .starmap import gm_text
from . import bigship, edgectl, monitors, night, sound, theme, units, winplace
from .ledfont import led_elide, led_text, led_width
from . import fleet as fleetmod
from . import platform as plat

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QGuiApplication, QImage, QLinearGradient,
                           QRadialGradient,
                           QPainter, QPainterPath, QPen, QPolygonF,
                           QTransform)
from PySide6.QtWidgets import QApplication, QWidget

log = logging.getLogger(__name__)

W, H = 2560, 720          # design size (the Edge's native mode)
PLACE_MS, PLACE_FIXES = 5000, 6      # Windows: checks that the pages show on their screen
RAIL_W = 236              # the touch buttons' column beside the page (design px)
FPS = 30                  # while flying; IDLE_FPS otherwise
STRIP_H = 150             # the compass / quantum strip across the top
HDG_PX = 38               # the heading's rolling counter
HIT_FLASH_S = 1.5         # the flash lasts this long after a hit (longer while HIT is lit)
HIT_PULSE_HZ = 3
HIT_DROP = 0.01           # a shield or hull drop this big (0..1) is a hit
SHIELD_SWITCH_S = 3.0     # shield drops don't count as hits this long after the
                          # generators are switched (or at all while they're off)
SHIELD_DOWN = 0.01        # a shield, or one side of it, at or under this is depleted
SHIELD_CONFIRM_S = 0.8    # a shield or hull drop is a hit only if nothing was
                          # switched within this long after it (SCM -> NAV and power
                          # off drop the readings a frame or so before the power shows)
IDLE_FPS = 4
SMOOTH_S = 0.12           # time constant for the moving numbers (telemetry is ~20 Hz)
HEADING_SPAN = 100        # degrees across the compass wheel
TAPE_STEPS = 6            # labelled steps in view on the speed and altitude wheels
SPEED_SPAN = 600          # m/s in view on the speed wheel: fixed, never zooms
SPEED_LIMITS = (-2000, 2000)   # the speed wheel's scale ends here
BURGUNDY = QColor("#a3354a")    # negative speeds: tick marks (the numbers stay white)
CHEVRON = QColor("#5c1622")     # ...and the chevrons rolling down behind them
G_NEUTRAL = 0             # the G wheel is red below this (negative G)
G_NOMINAL = (0, 2, "#1a3a8a")   # ...and dark blue across the nominal range
G_SPAN = 6                # G in view on the G wheel: fixed
G_LIMITS = (-10, 15)      # its scale ends here
G_TAPE_W = 150
BARO_SPAN = 6000          # m in view on the barometric wheel (a label every 1,000)
RADAR_SPAN = 600          # m in view on the radar wheel (a label every 100)
ALT_LIMITS = (0, 10000)   # the radar altitude wheel's scale ends here...
BARO_LIMITS = (0, 40000)  # ...and the barometric (ASL) one's here
ALT_TAPE_W = 200          # each altitude wheel's width
ALT_SIDE = 1120           # the altimeter panel (right), px wide; speed is SPEED_SIDE
SPEED_SIDE = 830           # with the G wheel at its right
SPEED_PX = 140             # the speed's digits (shrink to fit SPEED_NUM_W)
SPEED_NUM_W = 330          # room for the digits; the G wheel starts after it
GROUND_M = 200            # the ground bar rises from here (radar altitude) to 0
GROUND_W = 30             # its width, px
HAZARD = QColor("#e3b341")      # ground bar stripes (with black)
STRIPE_W, STRIPE_PITCH = 9, 20  # their width and spacing, px
WHEEL_ARC = math.radians(72)   # a wheel shows this much either side of its centre
RADAR_CAUTION_M = 50      # radar altitude turns amber below this, in flight

BG = QColor("#0b0f14")
PANEL = QColor("#111820")
EDGE = QColor("#243040")
TEXT = QColor("#e6edf3")
MUTED = QColor("#7d8a99")
DIM = QColor("#3a4654")
ACCENT = QColor("#7cc4ff")
ON = QColor("#3fb950")
WARN = QColor("#d29922")
ALERT = QColor("#e5534b")
INFO = QColor("#2f81f7")
NAV = QColor("#a371f7")


def font(px, bold=True, mono=False):
    f = QFont("DejaVu Sans Mono" if mono else "DejaVu Sans")
    f.setPixelSize(int(px))
    f.setBold(bold)
    return f


# ---- numbers ----------------------------------------------------------------
def nice_step(x):
    """1, 2 or 5 times a power of ten, at least x and at least 1: tape labels
    are always whole numbers."""
    x = max(x, 1.0)
    p = 10 ** math.floor(math.log10(x))
    for m in (1, 2, 5, 10):
        if m * p >= x:
            return int(m * p)
    return int(10 * p)


def fmt_speed(v):
    """(number, unit) for the big speed readout."""
    if v >= 1e6:
        return f"{v / 1000:,.0f}", "km/s"
    return f"{v:,.0f}", "m/s"


def fmt_alt(m):
    if abs(m) >= 100_000:
        return f"{m / 1000:,.0f}", "km"
    return f"{m:,.0f}", "m"


def tape_label(v):
    """Whole numbers only, in full: 12,500 (never 12.5k)."""
    return f"{round(v):,}"


def compass_label(d):
    """An aircraft compass card's labels, every 30°: N 3 6 E 12 15 S 21 24 W 30 33
    (tens of degrees); None between them."""
    d %= 360
    if d % 30:
        return None
    return {0: "N", 90: "E", 180: "S", 270: "W"}.get(d, str(d // 10))


# ---- smoothing ----------------------------------------------------------------
class Smooth:
    """A value eased towards its target; None when there's no target."""

    def __init__(self, tau=SMOOTH_S, angle=False):
        self.tau, self.angle, self.v = tau, angle, None

    def step(self, target, dt):
        if target is None or self.v is None:
            self.v = target
            return self.v
        k = 1 - math.exp(-dt / self.tau)
        if self.angle:
            diff = (target - self.v + 540) % 360 - 180
            self.v = (self.v + diff * k) % 360
        else:
            self.v += (target - self.v) * k
        return self.v


class WheelRoll(Smooth):
    """Where an altimeter wheel sits: eased to the reading, and with none (the
    flag drops) run up to its top (wheel_end), all the way there in PEG_S."""

    PEG_S = 1.5

    def __init__(self, top, tau=0.5):
        super().__init__(tau)
        self.top = top
        self._from = None              # (where it was, seconds since) while pegging

    def step(self, reading, dt, on=True):
        if reading is not None or not on or self.v is None:
            self._from = None
            return super().step((self.top if reading is None else reading) if on else None, dt)
        start, t = self._from or (self.v, 0.0)
        t = min(self.PEG_S, t + dt)
        self._from = (start, t)
        self.v = self.top - (self.top - start) * (1 - t / self.PEG_S) ** 2
        return self.v


class FlagSwing:
    """A gyro flag on its wire: 1 swung down into the window, 0 up out of it.
    A lightly damped spring, so it drops in with a small bounce and swings
    away. label: what it said when last in (kept while it swings out)."""

    K, DAMP = 55.0, 7.0                   # spring stiffness (1/s^2) and damping (1/s)

    def __init__(self):
        self.pos, self.vel, self.label = 0.0, 0.0, ""
        self.started = False

    def step(self, want_in, label, dt):
        if want_in:
            self.label = label
        target = 1.0 if want_in else 0.0
        if not self.started:                  # the first frame: where it should be
            self.started = True
            self.pos = target
            return self.pos
        if dt <= 0:
            return self.pos
        n = max(1, int(dt / 0.005))           # small steps: it stays stable
        h = dt / n
        for _ in range(n):
            acc = self.K * (target - self.pos) - self.DAMP * self.vel
            self.vel += acc * h
            self.pos += self.vel * h
        if self.pos < 0:                      # it can't go above the top stop
            self.pos, self.vel = 0.0, 0.0
        if abs(target - self.pos) < 0.002 and abs(self.vel) < 0.01:
            self.pos, self.vel = target, 0.0
        return self.pos

    @property
    def moving(self):
        return self.vel != 0.0


class View:
    """What the window draws: the snapshot plus eased numbers and tape zoom."""

    def __init__(self, uex=None, catalog=None, items=None):
        self.s = None
        self.uex = uex                 # uex.UexTrade or None (off)
        self.items = items             # items.Items: gear names (wiki) or None
        self.mode = None               # the page picked with a hotkey (edgectl.mode)
        self.catalog = catalog         # fleet.Catalog: every ship's hold
        self.hits = []                 # [(QRectF in design px, action)] from the last paint
        self.fleet_row = None          # (QRectF, px per ship) of a ship row you can drag
        self._drag = None              # a finger on it: (x where it went down, scroll then)
        self.rail = "off"              # touch buttons beside the page: left, right, off
        self.screens = []              # backlit screens (device QPainterPaths), last paint
        self.market = None             # Market while on foot with UEX on
        self.ticker_x = 0.0            # ticker tape scroll, px
        self._market_t = -1e9
        self._jump = None              # (destination, distance at the start)
        self.jump_progress = None      # 0..1 of the jump (from the distance left)
        self.heading = Smooth(angle=True)
        self.speed = Smooth()
        self.alt = Smooth()
        self.ralt = Smooth()
        self.alt_flag = FlagSwing()      # the altimeter wheels' gyro flags
        self.ralt_flag = FlagSwing()
        self.alt_wheel = WheelRoll(BARO_LIMITS[1])   # where the altimeter wheels sit: the
        self.ralt_wheel = WheelRoll(ALT_LIMITS[1])   # reading, or pegged at the top with none
        self.vsi = Smooth()
        self.g = Smooth()
        self.hit_at = -1e9             # last shield / hull hit (monotonic s)
        self._gens = None              # shield generators powered, last seen
        self._gens_at = -1e9           # when that last changed
        self._hull_hit = -1e9          # last hull drop (monotonic s)
        self._shield_drop = None       # a shield drop waiting to count as a hit
        self._drop_from = ""
        self._plant = None             # ship powered, last seen
        self.shields = ShieldFaces()
        self._last_sh = self._last_hull = None
        self.fpa = Smooth(0.3)          # flight path angle, out of atmosphere
        self.ground = Smooth(0.6)       # ground bar fill 0..1 (eased: it slides)
        self._t = None

    @property
    def flying(self):
        return self.s is not None and self.s.live and self.s.in_vehicle

    @property
    def animating(self):
        """Needs the full frame rate (instruments moving, ticker scrolling)."""
        return (self.flying or bool(self.market and self.market.tape) or self.hit_flash
                or self._drag is not None or edgectl.fleet_scroll % 1
                or self.alt_flag.moving or self.ralt_flag.moving
                or edgectl.current_toast() is not None)

    @property
    def hit_flash(self):
        """0..1 strength of the HIT flash over the whole Edge (every page,
        while you're in a vehicle), or 0."""
        if not self.flying or self.s.power("powerplants") is False:
            return 0.0                      # not in a vehicle, or it's powered off
        lit = (self.s.annunciator("hit") or "").startswith(("MINOR", "MAJOR"))
        age = time.monotonic() - self.hit_at
        if not lit and age > HIT_FLASH_S:
            return 0.0
        pulse = 0.55 + 0.45 * math.cos(age * 2 * math.pi * HIT_PULSE_HZ)
        fade = 1.0 if lit else 1 - age / HIT_FLASH_S
        return max(0.0, pulse * fade)

    @property
    def hit_shielded(self):
        """The shields took the hit (a blue flash), or they're down, all of
        them or on the side that was hit (red). A side that's down has nothing
        left to drop, so with one down, damage to the hull, or a HIT light with
        no side dropping, is taken to have come in there."""
        s, now = self.s, time.monotonic()
        level, faces = s.shield_level, self.shields.fracs()
        if (s.power("shield_generators") is False or getattr(s, "nav_mode", False)
                or (level is None and not faces) or (level is not None and level <= SHIELD_DOWN)):
            return False
        if not faces:
            return True
        down = [f <= SHIELD_DOWN for f in faces]
        recent = SHIELD_CONFIRM_S + HIT_FLASH_S
        struck = [d for d, at in zip(down, self.shields.hit) if now - at <= recent]
        if not struck or now - self._hull_hit <= recent:
            return not any(down)
        return not any(struck)

    def update(self, s, now=None):
        now = time.monotonic() if now is None else now
        dt = 0.0 if self._t is None else min(0.5, now - self._t)
        self._t = now
        self.s = s
        veh = s.live and s.in_vehicle
        self.heading.step(s.heading if veh else None, dt)
        spd = s.speed if veh else None
        alt = s.altitude if veh and not s.out_of_atmosphere else None
        self.speed.step(spd, dt)
        self.alt.step(alt, dt)
        self.vsi.step(s.vertical_speed if veh else None, dt)
        self.g.step(s.g_load if veh else None, dt)
        sh = s.shield_level if veh else None
        hull = s.hull if veh else None
        # shields switched off (or the whole ship powered down, or SCM -> NAV)
        # drain away: that's not something hitting them
        gens = s.power("shield_generators") if veh else None
        plant = s.power("powerplants") if veh else None
        if (gens, plant) != (self._gens, self._plant):
            self._gens, self._plant, self._gens_at = gens, plant, now
            self._shield_drop = None
            self.shields.cancel(now - SHIELD_CONFIRM_S)
        # a drop waits SHIELD_CONFIRM_S: the level falls a frame or so before
        # the power shows off, so it's a hit only if nothing was switched since
        settled = plant is not False and now - self._gens_at >= SHIELD_SWITCH_S
        shield_hits = settled and gens is not False and not getattr(s, "nav_mode", False)
        if (settled and hull is not None and self._last_hull is not None
                and self._last_hull - hull >= HIT_DROP):
            self._hull_hit = now
        if not settled:
            self._shield_drop = None
        elif self._shield_drop is None:
            if (shield_hits and sh is not None and self._last_sh is not None
                    and self._last_sh - sh >= HIT_DROP):
                self._shield_drop = now
                self._drop_from = f"shields {self._last_sh:.2f} -> {sh:.2f}"
            elif (hull is not None and self._last_hull is not None
                  and self._last_hull - hull >= HIT_DROP):
                self._shield_drop = now
                self._drop_from = f"hull {self._last_hull:.3f} -> {hull:.3f}"
        if self._shield_drop is not None and now - self._shield_drop >= SHIELD_CONFIRM_S:
            self.hit_at, self._shield_drop = now, None
            log.info("hit: %s (generators %s, power %s, nav %s)", self._drop_from,
                     gens, plant, getattr(s, "nav_mode", None))
        self._last_sh, self._last_hull = sh, hull
        self.shields.update(s.ship_class if veh else None,
                            s.shield_faces if veh else None, now, hits=shield_hits)
        self.fpa.step(s.flight_path_angle if veh else None, dt)
        ralt = s.radar_altitude if veh else None
        self.ralt.step(ralt if ralt is None or ralt <= ALT_LIMITS[1] else None, dt)
        look = theme.current()
        striped, dials = look == theme.TAPES, look == theme.GAUGES   # no flags: the wheels' own striped end
        self.alt_wheel.top = wheel_end(BARO_LIMITS, BARO_SPAN, striped)
        self.ralt_wheel.top = wheel_end(ALT_LIMITS, RADAR_SPAN, striped)
        over = striped and self.alt.v is not None and self.alt.v > BARO_LIMITS[1]
        # (gauges: with no reading the hands stay where they were)
        if not dials or gauges_mod().measurable(self.alt.v):
            self.alt_wheel.step(None if over else self.alt.v, dt, veh)
        if not dials or self.ralt.v is not None:
            self.ralt_wheel.step(self.ralt.v, dt, veh)
        self.alt_flag.step(self.alt.v is None and not striped, "ALT", dt)
        self.ralt_flag.step(self.ralt.v is None and not striped, "RA", dt)
        self.ground.step(None if ralt is None
                         else 1.0 if s.landed else max(0.0, 1 - ralt / GROUND_M), dt)
        ex = getattr(s, "_extras", None)
        if veh and ex is not None and s.ship_class:
            ex.cargo.want(s.ship_class)      # remember the ship and its hold, for on foot
        self.mode = edgectl.mode(s)
        want = self.uex is not None and self.mode == "market"
        if self.uex is not None and self.mode in ("mining", "salvage", "place"):
            self.uex.want(place_names(s))        # prices for this system, terminals here
        if not want:
            self.market = None
        elif now - self._market_t > 1.0 or self.market is None:
            self._market_t = now
            self.market = Market.of(self.uex, s, self.catalog)
        if self._drag is None and edgectl.fleet_scroll % 1:      # let go: on to a whole ship
            to = round(edgectl.fleet_scroll)
            left = (edgectl.fleet_scroll - to) * math.exp(-dt / 0.06)
            edgectl.fleet_scroll = to + left if abs(left) > 0.01 else float(to)
        edgectl.market = self.market
        edgectl.uex = self.uex
        self.ticker_x += TICKER_PX_S * dt
        d = s.qt_distance if veh and s.qt_state == "TRAVELING" else None
        if d is None:
            self._jump = self.jump_progress = None
        else:
            dest = s.qt_dest_id or s.qt_destination     # the id: steady once named
            if self._jump is None or self._jump[0] != dest or d > self._jump[1]:
                self._jump = (dest, d)
            self.jump_progress = 1 - d / self._jump[1] if self._jump[1] else None


    def touch(self, x, y):
        """A touch at design coordinates (x, y): run what was drawn there."""
        for r, action in self.hits:
            if r.contains(QPointF(x, y)):
                sound.play("touch")
                action()
                self._market_t = -1e9          # show the change on the next tick
                return True
        return False

    def press(self, x, y):
        """A finger down. On the ship row it may become a drag, so what's under
        it runs when it lifts (release)."""
        if self.fleet_row is not None and self.fleet_row[0].contains(QPointF(x, y)):
            self._drag = [x, y, edgectl.fleet_scroll, False]
            return False
        return self.touch(x, y)

    def drag(self, x):
        """The finger moved: the ship row goes with it."""
        if self._drag is None or self.fleet_row is None:
            return False
        dx = x - self._drag[0]
        if not self._drag[3] and abs(dx) < DRAG_PX:
            return False
        self._drag[3] = True
        n = len(self.market.fleet) if self.market else 0
        edgectl.fleet_scroll = min(max(0.0, self._drag[2] - dx / self.fleet_row[1]),
                                   float(max(0, n - edgectl.FLEET_SHOWN)))
        return True

    def release(self):
        """The finger lifted: a tap if it hadn't dragged."""
        d, self._drag = self._drag, None
        return self.touch(d[0], d[1]) if d is not None and not d[3] else False

    def hold_of(self, ship):
        """SCU for a ship class, or None."""
        return Market.hold(ship, getattr(self.s, "_extras", None), self.catalog)

    def ship_name(self, ship):
        name = self.catalog.name(ship) if self.catalog is not None else None
        return name or ship.split("_", 1)[-1].replace("_", " ")

    def choose_ship(self, ship):
        """Plan for `ship` on foot; the chosen ship again: back to the last flown."""
        ex = getattr(self.s, "_extras", None)
        if ex is None:
            return
        ex.prefs.set_intent(None if ex.prefs.intent == ship else ship)
        edgectl.learn_hold(ex.prefs, ship, self.hold_of(ship))


DRAG_PX = 24               # a finger moving less than this is a tap
TICKER_PX_S = 110          # ticker tape speed
SCROLL_PX_S = 45           # a line too long for its room scrolls at this speed,
SCROLL_HOLD_S = 2.5        # resting this long at its start each time round
SCROLL_GAP = "      ·      "   # between the end of the line and its start again


def place_names(s):
    """Where to show prices for: where you are; without the game the last
    place known, else Stanton."""
    return s.location or (["Stanton"] if edgectl.side(s) == "off" else [])


@dataclass
class FleetShip:
    """One of your cargo ships, with its best run from here."""
    ship: str               # class name
    name: str               # short, for the button
    scu: int | None
    best: object            # uex.Run or None (nothing to haul from here)
    selected: bool
    dock_only: bool


class Market:
    """The UEX board for where you stand: place, the best runs, status."""

    def __init__(self):
        self.place = None
        self.runs = []
        self.bargains = []
        self.system = None       # star system you're in
        self.system_runs = []    # best station -> station runs anywhere in it
        self.tape = []
        self.fleet = []          # [FleetShip], biggest hold first
        self.status = None
        self.fetched = None
        self.capacity = self.wallet = self.ship = None
        self.chosen = False      # ship picked on the Edge (else the last flown)
        self.dock_only = False
        self.stops = []          # [(place, loading dock?)] of your contracts, for a Hull C
        self.big = None          # that ship's name

    @staticmethod
    def hold(ship, ex, catalog):
        """SCU for a ship class: the wiki list, else what the deck looked up."""
        scu = catalog.scu(ship) if catalog is not None else None
        if scu is None and ex is not None:
            scu = ex.prefs.cargo.get(ship)
        return scu or None

    @classmethod
    def of(cls, uex, s, catalog=None):
        m = cls()
        names = place_names(s)
        uex.want(names)
        ex = getattr(s, "_extras", None)
        prefs = ex.prefs if ex is not None else None
        if prefs is not None:
            prefs.refresh()
        if prefs is not None and prefs.intent:
            m.ship, m.chosen = prefs.intent, True
            m.capacity = cls.hold(prefs.intent, ex, catalog)
        else:
            m.capacity = (ex.capacity() or None) if ex is not None else None
            m.ship = prefs.ship if prefs is not None else None
        m.dock_only = fleetmod.dock_only(m.ship) and bool(m.capacity)
        m.wallet = s.uec or None
        route = s.route if hasattr(s, "route") else None
        if route is not None and route.big:
            m.big = route.big[0]
            seen = {}
            for st in route.stops:
                if st.drops() or st.loads():
                    seen.setdefault(bigship.short(st.place), st.dock)
            m.stops = list(seen.items())
        m.place, terms, m.fetched, err = uex.status()
        if not names:
            m.status = "Location unknown: it comes from Game.log once you've used a " \
                       "terminal or a quantum route"
        elif not terms:
            m.status = (f"No commodity terminal known at {names[-1]}"
                        if uex._terminals else (err and f"UEX: {err}") or "Asking UEX…")
        elif m.fetched is None:
            m.status = f"UEX: {err}" if err else "Asking UEX for prices…"
        else:
            m.runs = uex.runs(m.capacity, m.wallet, dock_only=m.dock_only)
            m.tape = uex.runs(m.capacity, m.wallet, n=24, per_commodity=3,
                              dock_only=m.dock_only)
            m.bargains = uex.bargains(m.capacity, m.wallet, dock_only=m.dock_only)
        if names and hasattr(uex, "system_runs"):
            m.system, m.system_runs, _ = uex.system_runs(m.capacity, m.wallet, n=ROWS,
                                                         dock_only=m.dock_only)
            if not m.runs and m.fetched is not None:      # not while they're loading
                m.status = ("No run from here has a loading dock at both ends"
                            if m.dock_only else "Nothing here sells for more elsewhere")
        for ship in (prefs.fleet if prefs is not None else []):
            scu = cls.hold(ship, ex, catalog)
            dock = fleetmod.dock_only(ship)
            best = None
            if scu and m.fetched is not None and terms:
                got = uex.runs(scu, m.wallet, n=1, dock_only=dock)
                best = got[0] if got else None
            name = catalog.name(ship) if catalog is not None else ship.replace("_", " ")
            m.fleet.append(FleetShip(ship, fleetmod.short_name(name), scu, best,
                                     ship == m.ship, dock))
        m.fleet.sort(key=lambda f: -(f.scu or 0))
        return m


# ---- drawing helpers ------------------------------------------------------------
PANELS = []                 # panels drawn this frame (design px), for their fasteners
FASTEN_D = 9                # screws this far out from a panel's corners, on the diagonal


def panel(p, r, color=PANEL, border=EDGE):
    PANELS.append(QRectF(r))
    p.setPen(QPen(border, 2))
    p.setBrush(color)
    p.drawRoundedRect(r, 18, 18)


def text(p, x, y, s, px, color=TEXT, align="c", bold=True, valign="m", mono=False):
    """Draw s with its anchor at (x, y): align l/c/r, valign t/m/b."""
    p.setFont(font(px, bold, mono))
    p.setPen(color)
    fm = p.fontMetrics()
    w = fm.horizontalAdvance(s)
    x0 = {"l": x, "c": x - w / 2, "r": x - w}[align]
    base = {"t": y + fm.ascent(), "m": y + (fm.ascent() - fm.descent()) / 2,
            "b": y - fm.descent()}[valign]
    p.drawText(QPointF(x0, base), s)
    return w


FLAG_RED = QColor("#d32f2f")
FLAG_WHITE = QColor("#eceff1")


def draw_flag(p, cx, cy, w, h, label="OFF", angle=0.0):
    """An instrument's failure flag: a red and white barber-pole plate with
    its name on a dark window, shown where the reading would be while the
    game sends none (like a cockpit gauge's OFF flag before it's powered)."""
    p.save()
    p.translate(cx, cy)
    if angle:
        p.rotate(angle)
    box = QRectF(-w / 2, -h / 2, w, h)
    rr = min(8.0, h * 0.18)
    p.setPen(Qt.NoPen)                               # a drop shadow: it sits proud
    p.setBrush(QColor(0, 0, 0, 120))
    p.drawRoundedRect(box.translated(3, 4), rr, rr)
    path = QPainterPath()
    path.addRoundedRect(box, rr, rr)
    p.setClipPath(path)
    p.fillRect(box, FLAG_WHITE)
    stripe = max(10.0, h * 0.42)                     # diagonal red bands, 45°
    p.setBrush(FLAG_RED)
    x = -w / 2 - h
    while x < w / 2 + h:
        p.drawPolygon(QPolygonF([QPointF(x, h / 2), QPointF(x + stripe, h / 2),
                                 QPointF(x + stripe + h, -h / 2), QPointF(x + h, -h / 2)]))
        x += stripe * 2
    p.setClipping(False)
    if label:                                        # the name on a dark window
        px = max(14.0, h * 0.5)
        p.setFont(font(px))
        lw = p.fontMetrics().horizontalAdvance(label) + px * 0.9
        if lw > w * 0.9:                             # a long one: smaller
            px *= w * 0.9 / lw
            lw = w * 0.9
        win = QRectF(-lw / 2, -h * 0.34, lw, h * 0.68)
        p.setBrush(QColor("#111418"))
        p.setPen(QPen(QColor(0, 0, 0, 200), 1.5))
        p.drawRoundedRect(win, 4, 4)
        text(p, 0, 0, label, px, FLAG_WHITE)
    p.setPen(QPen(QColor(0, 0, 0, 220), 2))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(box, rr, rr)
    p.restore()


GYRO_RED = QColor("#f0452a")    # the altimeters' failure flag (like a gyro horizon's)


GYRO_NIGHT_DARK = 160           # at night the flag is this much darker (Qt darker()),
                                # then lit by its instrument's lamps
GYRO_SIZE = 0.75           # a wheel's flag, x its first size
GYRO_OUT_DEG = 100         # a wheel's flag's needle turns this far to take it out of the window
GYRO_NEEDLE = 0.4          # ...its needle: this x the window's height from the pivot to the flag


def draw_gyro_flag(p, r, label, shape="tall", clip=None, swing=1.0):
    """A gyro instrument's warning flag across a window: a red-orange strip
    swung in from a pivot hidden outside it, curving across the face, with
    its name stamped into it a letter at a time (ALT, RA, VS: the
    instrument with no reading). At night it's a dark painted strip lit
    only by its instrument's lamps, like the face behind it. shape: "tall" (a wheel's window: in from the top,
    curving down and right), "wide" (a counter: in from the left, curving
    right and down) or "round" (a dial, r its face's square: in from the top
    left of the bezel). clip: a QPainterPath to keep it in (default: r).
    A "tall" flag hangs from the end of a thin needle running out along
    its top edge to a pivot hidden right of the window: turning, the
    needle lifts it up in an arc out of the top of the window and lowers
    it back in. swing (1 in, 0
    out of sight, between: on its way) is how far it has turned in."""
    x, y, w, h = r.left(), r.top(), r.width(), r.height()
    if swing <= 0.002:
        return
    pivot = None
    if shape == "wide":
        fw = h * 0.62
        pts = (QPointF(x - fw, y + h * 0.42), QPointF(x + w * 0.5, y + h * 0.3),
               QPointF(x + w * 0.97, y + h * 0.62))
    elif shape == "round":
        fw = w * 0.19
        pts = (QPointF(x + w * 0.16, y - fw * 0.3), QPointF(x + w * 0.2, y + h * 0.6),
               QPointF(x + w * 0.6, y + h * 0.84))
    else:
        k = GYRO_SIZE
        fw = max(24.0, w * 0.3 * k)
        hook = QPointF(x + w * 0.5, y + h * 0.05)   # the flag's top, in
        p1 = hook + (QPointF(x + w * 0.36, y + h * 0.45) - hook) * k
        p2 = hook + (QPointF(x + w * 0.62, y + h * 0.8) - hook) * k
        ux, uy = hook.x() - p1.x(), hook.y() - p1.y()     # up the flag's line...
        n = math.hypot(ux, uy) or 1.0
        ux, uy = -uy / n, ux / n                    # ...turned 90 clockwise: along its top
        pivot = QPointF(hook.x() + ux * h * GYRO_NEEDLE, hook.y() + uy * h * GYRO_NEEDLE)
        pts = (hook, p1, p2)

    def at(t):                                      # the strip's centre line
        p0, p1, p2 = pts
        u = 1 - t
        pt = p0 * (u * u) + p1 * (2 * u * t) + p2 * (t * t)
        d = (p1 - p0) * (2 * u) + (p2 - p1) * (2 * t)
        n = math.hypot(d.x(), d.y()) or 1.0
        return pt, QPointF(d.x() / n, d.y() / n)

    n = 60
    samples = [at(i / n) for i in range(n + 1)]
    left = [QPointF(pt.x() - d.y() * fw / 2, pt.y() + d.x() * fw / 2) for pt, d in samples]
    right = [QPointF(pt.x() + d.y() * fw / 2, pt.y() - d.x() * fw / 2) for pt, d in samples]
    d = samples[-1][1]
    path = QPainterPath(left[0])
    for q in left[1:]:
        path.lineTo(q)
    path.cubicTo(left[-1] + d * (fw * 0.6), right[-1] + d * (fw * 0.6), right[-1])  # round end
    for q in reversed(right[:-1]):
        path.lineTo(q)
    path.closeSubpath()
    if clip is None:
        clip = QPainterPath()
        clip.addRoundedRect(r.adjusted(2, 2, -2, -2), 8, 8)
    turn = QTransform()                            # on its needle, turned about the pivot
    if pivot is not None:
        turn.translate(pivot.x(), pivot.y())
        turn.rotate(GYRO_OUT_DEG * (1 - swing))     # clockwise: up out of the window
        turn.translate(-pivot.x(), -pivot.y())
    lamp = QColor(NIGHT["lit"]) if NIGHT["lit"] else None
    # by day the flag's own colour; at night a painted strip in the dark,
    # seen only by the instrument's lamps (lit below, like its window)
    base = GYRO_RED.darker(GYRO_NIGHT_DARK) if lamp else GYRO_RED
    p.save()
    p.setClipPath(clip)
    p.setTransform(turn, True)
    if pivot is not None:
        needle = QPen(QColor("#b9c0c8").darker(GYRO_NIGHT_DARK) if lamp else QColor("#b9c0c8"), 2.4)
        needle.setCapStyle(Qt.RoundCap)
        p.setPen(needle)
        p.drawLine(pivot, pts[0])
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 110))                # its shadow on the face
    p.drawPath(path.translated(fw * 0.08 + 2, fw * 0.12 + 2))
    g = QLinearGradient(left[n // 2], right[n // 2])   # a slight curl across it
    g.setColorAt(0, base.darker(135))
    g.setColorAt(0.45, base)
    g.setColorAt(1, base.lighter(112))
    p.setBrush(QBrush(g))
    p.setPen(QPen(QColor(90, 20, 10, 200).darker(GYRO_NIGHT_DARK) if lamp
                  else QColor(90, 20, 10, 200), 1.5))
    p.drawPath(path)
    # the name stamped into the strip, spaced evenly along it, ending near its tip
    arc = [0.0]
    for (a, _), (b, _) in zip(samples, samples[1:]):
        arc.append(arc[-1] + math.hypot(b.x() - a.x(), b.y() - a.y()))
    px = fw * (0.55 if shape == "round" else 0.62)
    pitch = px * {"wide": 0.95, "round": 1.15}.get(shape, 1.0)
    k = len(label)
    end = arc[-1] - fw * 0.35
    first = end - pitch * (k - 0.5)
    upright = shape != "wide"                       # down the strip, or along it
    face = base.darker(128)                         # the pressed-in letter's floor
    shade = QColor(0, 0, 0, 150)                    # its upper wall, in shadow
    catch = base.lighter(150)                       # its lower wall, catching the light
    catch.setAlpha(200)
    depth = max(1.2, px * 0.045)
    for i, ch in enumerate(label):
        want = first + pitch * i
        j = min(range(len(arc)), key=lambda m: abs(arc[m] - want))
        pt, dd = samples[j]
        ang = math.degrees(math.atan2(dd.y(), dd.x()))
        rot = ang - 90 if upright else ang
        # "down the screen" in the letter's own turned frame: the light
        # comes from above whatever angle the strip has it at
        a = math.radians(-(rot + (GYRO_OUT_DEG * (1 - swing) if pivot is not None else 0)))
        down = QPointF(-math.sin(a) * depth, math.cos(a) * depth)
        p.save()
        p.translate(pt)
        p.rotate(rot)
        text(p, -down.x(), -down.y(), ch, px, shade)    # the shadowed top edge
        text(p, down.x(), down.y(), ch, px, catch)      # the lit bottom edge
        text(p, 0, 0, ch, px, face)
        p.restore()
    if lamp:                                        # the lamps light it where it hangs
        p.setClipPath(path, Qt.IntersectClip)
        p.setTransform(turn.inverted()[0], True)    # lamps stay put in the housing
        if shape == "round":
            fr = min(w, h) / 2
            lamp_crescent(p, QPointF(x + w / 2, y + h / 2), fr, QColor(lamp))
        else:
            lamp_bar(p, r, QColor(lamp))
    p.restore()


def fit(p, s, px, max_w, min_px=60):
    """The largest font size up to px at which s fits in max_w."""
    while px > min_px:
        p.setFont(font(px))
        if p.fontMetrics().horizontalAdvance(s) <= max_w:
            break
        px -= 6
    return px


def chip_width(p, label, px=30):
    """How wide chip() draws it."""
    p.setFont(font(px))
    return p.fontMetrics().horizontalAdvance(label) + 44


def chip(p, x, y, label, color, filled=True, h=64, px=30):
    """A rounded status label; returns its width."""
    p.setFont(font(px))
    w = p.fontMetrics().horizontalAdvance(label) + 44
    r = QRectF(x, y, w, h)
    p.setPen(QPen(color, 3))
    p.setBrush(color.darker(260) if filled else Qt.NoBrush)
    p.drawRoundedRect(r, h / 2, h / 2)
    text(p, x + w / 2, y + h / 2, label, px, color if not filled else TEXT)
    return w


def fade_ends(p, r, width=160, bg=PANEL):
    """Fade a tape into the panel at both ends."""
    for x0, x1 in ((r.left(), r.left() + width), (r.right(), r.right() - width)):
        g = QLinearGradient(x0, 0, x1, 0)
        g.setColorAt(0, bg)
        c = QColor(bg)
        c.setAlpha(0)
        g.setColorAt(1, c)
        p.fillRect(QRectF(min(x0, x1), r.top() + 2, width, r.height() - 4), QBrush(g))


# ---- wheels ---------------------------------------------------------------------
# The tapes are drums seen side on: a value d units from the centre sits at
# angle d / half * WHEEL_ARC round the drum, so marks bunch up and shrink
# towards the edges, and the drum is shaded like a lit cylinder.
def wheel_pos(d, half, radius):
    """(offset in px from the centre, foreshortening 0..1) for a mark d units
    from the centre of a wheel showing `half` units either side; None when
    it's round the back."""
    a = d / half * WHEEL_ARC
    if abs(a) > math.pi / 2 - 0.05:
        return None
    return radius * math.sin(a), math.cos(a)


def wheel_body(p, r, vertical, radius=12):
    """The drum: dark at the rims, lit across the middle, a glint above the
    centre line, and a thin rim line on each edge."""
    p.setPen(QPen(EDGE, 2))
    if vertical:
        g = QLinearGradient(0, r.top(), 0, r.bottom())
    else:
        g = QLinearGradient(r.left(), 0, r.right(), 0)
    for t, c in ((0.0, "#020305"), (0.16, "#0a0e13"), (0.40, "#1b2430"), (0.47, "#243041"),
                 (0.53, "#1d2734"), (0.62, "#161e28"), (0.84, "#0a0e13"), (1.0, "#020305")):
        g.setColorAt(t, QColor(c))
    p.setBrush(QBrush(g))
    p.drawRoundedRect(r, radius, radius)


def wheel_shade(p, r, vertical):
    """Darken the marks towards the rims (drawn over them)."""
    if vertical:
        g = QLinearGradient(0, r.top(), 0, r.bottom())
    else:
        g = QLinearGradient(r.left(), 0, r.right(), 0)
    for t, a in ((0.0, 235), (0.12, 150), (0.3, 40), (0.42, 0), (0.58, 0), (0.7, 40),
                 (0.88, 150), (1.0, 235)):
        c = QColor("#020305")
        c.setAlpha(a)
        g.setColorAt(t, c)
    p.fillRect(r.adjusted(2, 2, -2, -2), QBrush(g))
    # rim lines where the drum meets its housing
    p.setPen(QPen(QColor(255, 255, 255, 18), 2))
    if vertical:
        p.drawLine(QPointF(r.left() + 3, r.top() + 6), QPointF(r.left() + 3, r.bottom() - 6))
        p.drawLine(QPointF(r.right() - 3, r.top() + 6), QPointF(r.right() - 3, r.bottom() - 6))
    else:
        p.drawLine(QPointF(r.left() + 6, r.top() + 3), QPointF(r.right() - 6, r.top() + 3))
        p.drawLine(QPointF(r.left() + 6, r.bottom() - 3), QPointF(r.right() - 6,
                                                                   r.bottom() - 3))


def drum_housing(p, r, m, radius=12):
    """The black plastic housing a drum (or a counter's drums) sits in, like
    the round instruments' case: it stands m px proud of the window r, with
    a drop shadow, a thin lit edge, screws in its corners when there's room
    (m >= 10) and a raised black lip round the window."""
    case = r.adjusted(-m, -m, m, m)
    cr = radius + m * 0.6
    p.save()
    p.setPen(Qt.NoPen)
    for i in range(4, 0, -1):                                 # drop shadow
        p.setBrush(QColor(0, 0, 0, 34))
        p.drawRoundedRect(case.translated(i * 1.2, i * 1.8).adjusted(-i, -i, i, i),
                          cr + i, cr + i)
    g = QLinearGradient(case.topLeft(), case.bottomRight())
    g.setColorAt(0, QColor("#2e3134"))
    g.setColorAt(0.45, QColor("#141517"))
    g.setColorAt(1, QColor("#070708"))
    p.setPen(QPen(QColor(255, 255, 255, 34), 1.5))
    p.setBrush(QBrush(g))
    p.drawRoundedRect(case, cr, cr)
    if m >= 10:                                               # screws, sunk in
        sr = m * 0.28
        for sx, sy in ((0, 0), (1, 0), (0, 1), (1, 1)):
            sc = QPointF(case.left() + m * 0.55 + sx * (case.width() - m * 1.1),
                         case.top() + m * 0.55 + sy * (case.height() - m * 1.1))
            screw(p, sc, sr, dark=True)
    lip = r.adjusted(-5, -5, 5, 5)                            # the raised lip
    g = QLinearGradient(lip.topLeft(), lip.bottomRight())
    g.setColorAt(0, QColor("#3a3d41"))
    g.setColorAt(0.5, QColor("#101113"))
    g.setColorAt(1, QColor("#050506"))
    p.setPen(QPen(QColor(0, 0, 0), 1.5))
    p.setBrush(QBrush(g))
    p.drawRoundedRect(lip, radius + 4, radius + 4)
    p.restore()


def drum_glass(p, r, radius=12):
    """Over a drum's window: the shadow its housing casts across the top,
    and at night a lamp in the housing above lighting it in the night
    colour (NIGHT)."""
    path = QPainterPath()
    path.addRoundedRect(r, radius, radius)
    p.save()
    p.setClipPath(path)
    p.setPen(Qt.NoPen)
    deep = min(r.height() * 0.22, 40)
    g = QLinearGradient(0, r.top(), 0, r.top() + deep)
    g.setColorAt(0, QColor(0, 0, 0, 120))
    g.setColorAt(1, QColor(0, 0, 0, 0))
    p.fillRect(QRectF(r.left(), r.top(), r.width(), deep), QBrush(g))
    if NIGHT["lit"]:
        lamp_bar(p, r, QColor(NIGHT["lit"]))
    p.restore()


LAMP_WHITE = 0.55          # the lamps' hot cores: this much white mixed into the colour


def hot(c, k=LAMP_WHITE):
    """c with k of white mixed in: white light glowing through a coloured
    filter, the core of a lamp's highlight (its glow stays in the colour)."""
    return QColor(round(c.red() + (255 - c.red()) * k),
                  round(c.green() + (255 - c.green()) * k),
                  round(c.blue() + (255 - c.blue()) * k))


def lamp_bar(p, r, lamp):
    """Night, over a rectangular window (clipped to it): the night colour
    washing down from the top, brightest there and gone by the middle, and a
    strip lamp along the bottom edge: a bright bar fading out before the
    corners, glowing up into the window."""
    x0, w = r.left(), r.width()
    thick = max(4.0, min(r.height() * 0.035, 9.0))          # the lamp itself

    def faded_across(y, h, stops, paint):
        """An image w x h at y painted by paint(q), faded towards the sides."""
        img = QImage(int(w) + 2, int(h) + 2, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        q = QPainter(img)
        paint(q)
        across = QLinearGradient(0, 0, w, 0)
        for at, a in stops:
            across.setColorAt(at, QColor(0, 0, 0, a))
        q.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        q.fillRect(QRectF(0, 0, w + 2, h + 2), QBrush(across))
        q.end()
        p.drawImage(QPointF(x0, y), img)

    def vertical(q, y0, y1, stops, core=False):
        g = QLinearGradient(0, y0, 0, y1)
        for at, a in stops:
            c = hot(lamp) if core else QColor(lamp)
            c.setAlpha(a)
            g.setColorAt(at, c)
        q.fillRect(QRectF(0, min(y0, y1), w, abs(y1 - y0)), QBrush(g))

    half = r.height() / 2                  # the wash: top down to the middle
    faded_across(r.top(), half, ((0, 150), (0.2, 255), (0.8, 255), (1, 150)),
                 lambda q: vertical(q, 0, half, ((0, 120), (0.3, 60), (1, 0))))

    glow = thick * 3                       # the bar: a coloured glow round a hot core

    def tube(q):
        vertical(q, glow, 0, ((0, 170), (0.3, 120), (1, 0)))
        vertical(q, glow, glow - thick, ((0, 200), (0.6, 130), (1, 0)), core=True)
    faded_across(r.bottom() - glow, glow, ((0.03, 0), (0.18, 255), (0.82, 255), (0.97, 0)),
                 tube)


def lamp_crescent(p, c, fr, lamp):
    """Night, over a round face (clipped to it): the night colour washing down
    from the top, brightest there and gone by the middle, and a lamp hidden
    under the bottom of the bezel lighting a quarter crescent along the rim,
    about 45 degrees either side of six o'clock, brightest at the rim."""
    p.setPen(Qt.NoPen)
    wash = QLinearGradient(0, c.y() - fr, 0, c.y())
    for at, a in ((0, 110), (0.35, 50), (1, 0)):
        lamp.setAlpha(a)
        wash.setColorAt(at, QColor(lamp))
    p.setBrush(QBrush(wash))
    p.drawEllipse(c, fr, fr)

    def fade(alpha, core):                   # bright at six, gone 45 degrees out
        g = QConicalGradient(c, 270)
        for at, k in ((0, 1), (0.06, 0.75), (0.125, 0), (0.875, 0), (0.94, 0.75), (1, 1)):
            col = hot(lamp) if core else QColor(lamp)
            col.setAlpha(round(alpha * k))
            g.setColorAt(at, col)
        return QBrush(g)

    face = QPainterPath()
    face.addEllipse(c, fr, fr)
    for drop, alpha, core in (
            (0.16, 100, False), (0.08, 160, False), (0.03, 200, True)):
        inner = QPainterPath()
        inner.addEllipse(c - QPointF(0, fr * drop), fr, fr)
        p.setBrush(fade(alpha, core))
        p.drawPath(face.subtracted(inner))


def screw(p, c, sr, dark=False):
    """A cross-head screw at c, radius sr, in a little countersink."""
    p.save()
    g = QLinearGradient(c - QPointF(sr * 1.4, sr * 1.4), c + QPointF(sr * 1.4, sr * 1.4))
    g.setColorAt(0, QColor("#000000"))
    g.setColorAt(1, QColor(255, 255, 255, 50))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(g))
    p.drawEllipse(c, sr * 1.35, sr * 1.35)
    rg = QRadialGradient(c + QPointF(-sr * 0.4, -sr * 0.4), sr * 1.4)
    rg.setColorAt(0, QColor("#3c3f43" if dark else "#a3aab2"))
    rg.setColorAt(1, QColor("#060607" if dark else "#2a2e33"))
    p.setPen(QPen(QColor("#000000"), 1))
    p.setBrush(QBrush(rg))
    p.drawEllipse(c, sr, sr)
    p.setPen(QPen(QColor("#000000"), max(1.2, sr * 0.28)))
    k = sr * 0.6
    p.drawLine(c + QPointF(-k, 0), c + QPointF(k, 0))
    p.drawLine(c + QPointF(0, -k), c + QPointF(0, k))
    p.restore()


def fasteners(p, rects, d, sr=8):
    """Screws holding panels or screens in place: one off each corner of
    each rect, d px out on the diagonal (half the gap between them, so
    neighbours share one)."""
    done = []
    for r in rects:
        for x, y in ((r.left() - d, r.top() - d), (r.right() + d, r.top() - d),
                     (r.left() - d, r.bottom() + d), (r.right() + d, r.bottom() + d)):
            if any(abs(x - a) < 12 and abs(y - b) < 12 for a, b in done):
                continue
            done.append((x, y))
            screw(p, QPointF(x, y), sr)


def mark_screen(p, view, r, radius=18):
    """r (in design units) is a backlit screen: night lighting leaves it as
    it is and darkens only the panel round it (render())."""
    path = QPainterPath()
    path.addRoundedRect(r, radius, radius)
    view.screens.append(p.transform().map(path))


def squashed_text(p, x, y, s, px, color, align, sx=1.0, sy=1.0, bold=True, mono=False):
    """text() foreshortened about its anchor (sx, sy: 0..1)."""
    p.save()
    p.translate(x, y)
    p.scale(max(0.05, sx), max(0.05, sy))
    text(p, 0, 0, s, px, color, align, bold=bold, mono=mono)
    p.restore()


def faded(c, k):
    """Colour c dimmed by foreshortening k (1: facing you)."""
    c = QColor(c)
    c.setAlpha(int(255 * min(1.0, max(0.0, k * 1.15))))
    return c


# ---- compass wheel ------------------------------------------------------------
def draw_compass(p, r, heading):
    panel(p, r)
    cx = r.center().x()
    wheel = QRectF(r.left() + 14, r.top() + 72, r.width() - 28, r.height() - 82)
    tick_base = wheel.bottom() - 5
    label_y = wheel.top() + 22
    drum_housing(p, wheel, 6)
    if heading is None:
        wheel_body(p, wheel, False)
        draw_flag(p, cx, wheel.center().y(), 260, 52, "HDG")
        wheel_shade(p, wheel, False)
        drum_glass(p, wheel)
        text(p, r.left() + 40, r.top() + 36, "HDG", 26, MUTED, "l")
        return
    wheel_body(p, wheel, False)
    half = HEADING_SPAN / 2
    radius = (wheel.width() / 2 - 10) / math.sin(WHEEL_ARC)
    p.save()
    p.setClipRect(wheel.adjusted(2, 2, -2, -2))
    lo = math.floor(heading - half * 1.4)
    hi = math.ceil(heading + half * 1.4)
    for d in range(lo, hi + 1):
        if d % 5:
            continue
        pos = wheel_pos(d - heading, half, radius)
        if pos is None:
            continue
        dx, k = pos
        x = cx + dx
        # ticks every 5°, longer every 10°, longest at the labels every 30°
        name = compass_label(d)
        cardinal = name in ("N", "E", "S", "W")
        size = 2 if name else 1 if d % 10 == 0 else 0
        col = ACCENT if cardinal else TEXT if size else MUTED
        p.setPen(QPen(faded(col, k), max(1.5, (4, 3, 2.5)[2 - size] * k)))
        p.drawLine(QPointF(x, tick_base), QPointF(x, tick_base - (10, 17, 26)[size]))
        if name:
            squashed_text(p, x, label_y, name, 38 if cardinal else 32,
                          faded(ALERT if name == "N" else ACCENT if cardinal else TEXT, k),
                          "c", sx=k, bold=cardinal)
    p.restore()
    wheel_shade(p, wheel, False)
    drum_glass(p, wheel)
    # pointer and readout above the wheel
    # the heading on a rolling counter like the altimeters', over the pointer
    px = HDG_PX
    hw = roller_width(p, px, 3)
    hy = r.top() + 38
    hd = heading % 360
    hd = hd if hd < 359.5 else 0.0   # 359 turns over to 000, never up to 360
    draw_roller(p, cx + hw / 2, hy, hd, px, TEXT, digits=3, dim_lead=False)
    text(p, cx + hw / 2 + 10, hy - px * 0.12, "°", px, MUTED, "l")
    p.setPen(QPen(ACCENT, 3))
    p.drawLine(QPointF(cx, hy + px * 0.65 + 6), QPointF(cx, wheel.top()))
    p.drawLine(QPointF(cx, tick_base - 26), QPointF(cx, tick_base))   # under the labels
    p.setBrush(ACCENT)
    p.setPen(Qt.NoPen)
    p.drawPolygon(QPolygonF([QPointF(cx - 12, wheel.top()), QPointF(cx + 12, wheel.top()),
                             QPointF(cx, wheel.top() + 16)]))
    text(p, r.left() + 40, r.top() + 36, "HDG", 26, MUTED, "l")


# ---- vertical wheels ------------------------------------------------------------
def draw_chevrons(p, r, value, half, radius, lo, step, tint=None, chevrons=True, base=0):
    """Below zero: a dark red band with chevrons pointing down, on the drum
    (so they roll and foreshorten with it), one between each pair of labels."""
    cy = r.center().y()
    top = wheel_pos(base - value, half, radius)
    y0 = r.top() if value < base and top is None else (cy - top[0] if top else None)
    if y0 is None or y0 > r.bottom():
        return
    tint = QColor(tint or "#6e1f2e")      # burgundy band; white numbers read well on it
    tint.setAlpha(120)
    p.fillRect(QRectF(r.left() + 2, max(r.top(), y0), r.width() - 4,
                      r.bottom() - max(r.top(), y0)), tint)
    if not chevrons:
        return
    cx = r.left() + r.width() * 0.42
    hw = r.width() * 0.26
    gap = step                           # one between each pair of labels
    i = 1
    while True:
        v = -i * gap + gap / 2
        i += 1
        if v < lo or v < value - half * 1.4:
            break
        pos = wheel_pos(v - value, half, radius)
        if pos is None:
            continue
        dy, k = pos
        y = cy - dy
        h = 18 * k                       # chevron depth, foreshortened
        pen = QPen(faded(CHEVRON, k * 1.4), max(2.0, 9 * k))
        pen.setCapStyle(Qt.FlatCap)
        pen.setJoinStyle(Qt.MiterJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(cx - hw, y - h), QPointF(cx, y + h),
                                  QPointF(cx + hw, y - h)]))


def draw_band(p, r, value, half, radius, lo, hi, color):
    """A tinted band on the drum from lo to hi, rolling with it."""
    cy = r.center().y()

    def y_at(v):
        pos = wheel_pos(v - value, half, radius)
        if pos is None:                     # round the back: off the top or bottom
            return r.top() if v > value else r.bottom()
        return cy - pos[0]
    y0, y1 = max(r.top(), y_at(hi)), min(r.bottom(), y_at(lo))
    if y1 <= y0:
        return
    tint = QColor(color)
    tint.setAlpha(120)
    p.fillRect(QRectF(r.left() + 2, y0, r.width() - 4, y1 - y0), tint)


STRIPE_END = 0.64          # with no reading a striped wheel stops this much of its span past its last number
STRIPE_GAP = 0.04          # ...and is striped from this much past it, clear of the number
_ends = {}                 # (size, night) -> striped_end's surface; (size, night, where) -> it on the wheel


def wheel_end(limits, span, striped):
    """Where an altimeter wheel stops with no reading: its last number, or in
    the Tapes theme past it, with only the stripes in view."""
    return limits[1] + (span * STRIPE_END if striped else 0)


def end_surface(w, radius, dark):
    """What's painted on a wheel past its last number, unrolled, its start at
    the bottom: red and white diagonal stripes, and a plate that reads OUT OF
    RANGE, in mid-window where the wheel stops (wheel_end)."""
    plate = radius * 2 * (STRIPE_END - STRIPE_GAP) * WHEEL_ARC      # up the surface to there
    h = int(plate + radius * math.pi / 2) + 2
    red, white, ink = FLAG_RED, FLAG_WHITE, QColor("#15181c")
    if dark:
        red, white = red.darker(GYRO_NIGHT_DARK), white.darker(GYRO_NIGHT_DARK)
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(white)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(red)
    band = w * 0.2
    y = -w
    while y < h + w:
        p.drawPolygon(QPolygonF([QPointF(0, y + w), QPointF(0, y + w + band * 1.41),
                                 QPointF(w, y + band * 1.41), QPointF(w, y)]))
        y += band * 2.82
    p.fillRect(QRectF(0, h - 4, w, 4), ink)               # where the numbers end
    px = w * 0.195
    box = QRectF(w * 0.08, h - plate - px * 1.95, w * 0.84, px * 3.9)
    p.setPen(QPen(ink, 3))
    p.setBrush(white)
    p.drawRoundedRect(box, 8, 8)
    for i, word in enumerate(("OUT", "OF", "RANGE")):
        text(p, w / 2, h - plate + (i - 1) * px * 1.17, word, px, ink)
    p.end()
    return img


def striped_end(p, r, value, start, half, radius):
    """The striped end of a wheel (end_surface) as far as it has turned into
    the window, bent round the drum like the numbers."""
    w, h = int(r.width()), int(r.height())
    lit = bool(NIGHT["lit"])
    size = (w, h, lit)
    where = (size, round((value - start) / half * 2000))     # finer than a pixel
    img = _ends.get(where)
    if img is None:
        flat = _ends.get(size)
        if flat is None:
            if len(_ends) > 12:
                _ends.clear()
            flat = _ends[size] = end_surface(w, radius, lit)
        img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        q = QPainter(img)
        q.setRenderHint(QPainter.SmoothPixmapTransform)

        def up(y):                       # px up the surface at the window's row y
            a = math.asin(max(-1.0, min(1.0, (h / 2 - y) / radius)))
            return radius * (a + (value - start) / half * WHEEL_ARC)
        for y in range(h):
            a, b = up(y), up(y + 1)
            if a <= 0:
                break
            q.drawImage(QRectF(0, y, w, 1), flat, QRectF(0, flat.height() - a, w, max(0.5, a - b)))
        q.end()
        if abs(value - start - 2 * half * (STRIPE_END - STRIPE_GAP)) < half * 1e-3:
            _ends[where] = img           # at rest: kept
    p.drawImage(r.topLeft(), img)


def draw_vtape(p, r, value, span, side, fmt=tape_label, limits=None, negative=False,
               red=None, label_px=34, band=None, flag="OFF", gyro=False, swing=None, striped=False):
    """A wheel turning under a fixed pointer at mid-height. span: units in
    view (eased, for a smooth zoom); labels are always whole multiples of a
    1-2-5 step. side: where the ticks are ('l' or 'r'); labels sit on the
    other side of them. limits: (lo, hi), no marks beyond them (the value is
    held inside them too). negative: values under zero in burgundy, over
    dark red chevrons pointing down; red=x: instead, under x a plain dark red
    band, marks and numbers staying white (the G wheel, red under 0 G).
    band=(lo, hi, colour): a tinted band (the G wheel's nominal range).
    gyro: the flag is a gyro flag (draw_gyro_flag), swing (0..1) how far
    it's swung in, eased (None: in exactly while there's no value).
    striped: past its last number the wheel is striped (striped_end)."""
    if gyro and swing is None:
        swing = 1.0 if value is None else 0.0
    if gyro and value is None and limits:
        value = wheel_end(limits, span, striped)     # no reading: the wheel stops at its end
    drum_housing(p, r, 12)
    wheel_body(p, r, True)
    cy = r.center().y()
    if value is None or not span:
        wheel_shade(p, r, True)
        drum_glass(p, r)
        if gyro:
            draw_gyro_flag(p, r, flag, swing=swing)
        else:
            draw_flag(p, r.center().x(), cy, r.width() - 24, 48, flag)
        return
    if limits:
        value = min(wheel_end(limits, span, striped), max(limits[0], value))
    step = nice_step(span / TAPE_STEPS)
    minor = step / 5
    half = span / 2
    radius = (r.height() / 2 - 8) / math.sin(WHEEL_ARC)
    p.save()
    p.setClipRect(r.adjusted(2, 2, -2, -2))
    if negative or red is not None:
        draw_chevrons(p, r, value, half, radius, limits[0] if limits else -1e12, step,
                      tint="#7a1a20" if red is not None else None, chevrons=red is None,
                      base=red if red is not None else 0)
    if band is not None:
        draw_band(p, r, value, half, radius, *band)
    at = value
    first = math.floor((at - half * 1.4) / minor)
    last = math.ceil((at + half * 1.4) / minor)
    edge_x = r.right() - 8 if side == "r" else r.left() + 8
    sign = -1 if side == "r" else 1
    for i in range(first, last + 1):
        v = i * minor
        if limits and not limits[0] <= v <= limits[1]:
            continue
        pos = wheel_pos(i * minor - at, half, radius)
        if pos is None:
            continue
        dy, k = pos
        y = cy - dy
        major = i % 5 == 0
        neg = negative and v < 0
        col = (BURGUNDY if major else BURGUNDY.darker(140)) if neg else (
            TEXT if major or red is not None else MUTED)
        p.setPen(QPen(faded(col, k), max(1.0, (4 if major else 2) * k)))
        p.drawLine(QPointF(edge_x, y), QPointF(edge_x + sign * (40 if major else 20), y))
        if major:
            lx = edge_x + sign * 56
            squashed_text(p, lx, y, fmt(i // 5 * step), label_px,
                          faded(TEXT, k),
                          "r" if side == "r" else "l", sy=k, bold=False)
    if striped and limits and value + half * 1.25 > limits[1]:
        striped_end(p, r, value, limits[1] + span * STRIPE_GAP, half, radius)
    p.restore()
    wheel_shade(p, r, True)
    drum_glass(p, r)
    # fixed pointer
    tip = r.right() + 2 if side == "r" else r.left() - 2
    back = tip + 34 * (1 if side == "r" else -1)
    p.setPen(Qt.NoPen)
    p.setBrush(ACCENT)
    p.drawPolygon(QPolygonF([QPointF(back, cy - 20), QPointF(back, cy + 20), QPointF(tip, cy)]))
    # a lit window over the wheel's centre, like a mechanical counter
    win = QRectF(r.left() + 5, cy - 27, r.width() - 10, 54)
    p.setPen(QPen(QColor(124, 196, 255, 170), 2))
    p.setBrush(QColor(124, 196, 255, 26))
    p.drawRoundedRect(win, 8, 8)
    if gyro and swing > 0.002:          # the flag over it all (and on its way out or in)
        draw_gyro_flag(p, r, flag, swing=swing)


def draw_bar(p, x, y, w, h, frac, color, label, value_text):
    text(p, x, y - 22, label, 26, MUTED, "l")
    text(p, x + w, y - 22, value_text, 26, TEXT, "r")
    p.setPen(Qt.NoPen)
    p.setBrush(DIM)
    p.drawRoundedRect(QRectF(x, y, w, h), h / 2, h / 2)
    if frac is not None and frac > 0:
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x, y, max(h, w * min(1.0, frac)), h), h / 2, h / 2)


def draw_dial(p, cx, cy, r, frac, color, zones=()):
    """An analog gauge like the deck's (render._dial): a 240-degree arc open
    at the bottom, coloured zones on its inner edge, the filled arc to the
    value, quarter ticks, the needle and its hub."""
    round_housing(p, cx, cy, r)
    box = QRectF(cx - r, cy - r, 2 * r, 2 * r)
    tw = max(4.0, r * 0.18)
    start, sweep = 210, -240               # Qt: degrees counter-clockwise from 3 o'clock

    def arc(rect, a0, span, col, width):
        pen = QPen(col, width)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawArc(rect, int(a0 * 16), int(span * 16))

    inset = tw / 2
    track = box.adjusted(inset, inset, -inset, -inset)
    arc(track, start, sweep, QColor("#232b35"), tw)
    for lo, hi, col in zones:
        zw = tw * 0.45
        zr = track.adjusted(tw / 2 - zw / 2, tw / 2 - zw / 2, -(tw / 2 - zw / 2),
                            -(tw / 2 - zw / 2))
        arc(zr, start + sweep * lo, sweep * (hi - lo), QColor(col), zw)
    f = None if frac is None else min(1.0, max(0.0, frac))
    if f:
        arc(track, start, sweep * f, color, tw)
    p.setPen(QPen(MUTED, 2))
    for i in range(5):
        a = math.radians(start + sweep * i / 4)
        r0, r1 = r - tw - r * 0.14, r - tw - 2
        p.drawLine(QPointF(cx + r0 * math.cos(a), cy - r0 * math.sin(a)),
                   QPointF(cx + r1 * math.cos(a), cy - r1 * math.sin(a)))
    if f is None:
        round_glass(p, cx, cy, r)
        return
    a = math.radians(start + sweep * f)
    needle = QPen(TEXT, max(3.0, r * 0.07))
    needle.setCapStyle(Qt.RoundCap)
    p.setPen(needle)
    ln = r - tw * 0.5
    p.drawLine(QPointF(cx - 0.16 * r * math.cos(a), cy + 0.16 * r * math.sin(a)),
               QPointF(cx + ln * math.cos(a), cy - ln * math.sin(a)))
    p.setPen(Qt.NoPen)
    p.setBrush(TEXT)
    hub = r * 0.1
    p.drawEllipse(QPointF(cx, cy), hub, hub)
    round_glass(p, cx, cy, r)


ROUND_FACE, ROUND_CASE = 1.06, 1.17   # x a small dial's radius: its face, its bezel ring


def round_housing(p, cx, cy, r, face=None, case=None):
    """A small dial's bezel, like the instruments': a black plastic ring
    standing round a dark face, its shadow down and right. face, case: their
    radii (default: ROUND_FACE, ROUND_CASE times r)."""
    c = QPointF(cx, cy)
    ro, fr = case or r * ROUND_CASE, face or r * ROUND_FACE
    p.save()
    p.setPen(Qt.NoPen)
    for i in range(4, 0, -1):
        p.setBrush(QColor(0, 0, 0, 36))
        p.drawEllipse(c + QPointF(i * 0.8, i * 1.3), ro + i * 0.6, ro + i * 0.6)
    g = QLinearGradient(QPointF(cx - ro, cy - ro), QPointF(cx + ro, cy + ro))
    g.setColorAt(0, QColor("#3a3d41"))
    g.setColorAt(0.5, QColor("#141517"))
    g.setColorAt(1, QColor("#050506"))
    p.setPen(QPen(QColor(255, 255, 255, 34), 1.2))
    p.setBrush(QBrush(g))
    p.drawEllipse(c, ro, ro)
    g = QLinearGradient(QPointF(cx - fr, cy - fr), QPointF(cx + fr, cy + fr))
    g.setColorAt(0, QColor("#020203"))                  # the ring's inner wall
    g.setColorAt(1, QColor("#25282c"))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(g))
    p.drawEllipse(c, fr + 1.5, fr + 1.5)
    rg = QRadialGradient(c, fr)
    rg.setColorAt(0, QColor("#12151a"))
    rg.setColorAt(1, QColor("#050608"))
    p.setBrush(QBrush(rg))
    p.drawEllipse(c, fr, fr)
    p.restore()


def round_glass(p, cx, cy, r):
    """The bezel's shadow across the top of a small dial, and its night lamps."""
    instrument_shade(p, cx, cy, r * ROUND_FACE / BEZEL_IN)


def low_zones(caution, critical):
    return ((0.0, critical, ALERT), (critical, caution, WARN))


# ---- panels -----------------------------------------------------------------
def draw_speed(p, r, view):
    panel(p, r)
    s = view.s
    spd = view.speed.v
    tape = QRectF(r.left() + 24, r.top() + 24, 210, r.height() - 48)
    draw_vtape(p, tape, spd, SPEED_SPAN, "r", limits=SPEED_LIMITS, negative=True, flag="SPD")
    x = tape.right() + 60
    text(p, x, r.top() + 50, "SPEED", 32, MUTED, "l")
    if spd is None:
        fw = min(360, r.right() - x - 40 - G_TAPE_W)
        draw_flag(p, x + fw / 2, r.top() + 180, fw, 100, "SPD")
    else:
        draw_speed_reading(p, r, s, x, spd)
    draw_g_tape(p, r, view)


def draw_speed_reading(p, r, s, x, spd):
    """The speed in big digits, its unit, and the boost gauge under them."""
    num, unit = fmt_speed(abs(spd))
    back = round(spd) < 0                # going backwards: a minus sign
    if back:
        num = "-" + num
    text(p, x, r.top() + 180, num, fit(p, num, SPEED_PX, SPEED_NUM_W, 60), TEXT, "l")
    w = text(p, x, r.top() + 280, unit, 38, MUTED, "l")
    if unit == "m/s":
        road, road_unit = units.road_speed(abs(spd))
        text(p, x + w + 18, r.top() + 280, f"·  {road:,.0f} {road_unit}", 32, MUTED, "l",
             bold=False)
    reserves = s.instrument("boost.reserves") if s.v("flight.instruments.boost") else None
    if reserves is not None:
        engaged = s.instrument("boost.engaged")
        dr = 50
        cx, cy = x + dr, r.bottom() - 30 - dr * 0.75
        draw_dial(p, cx, cy, dr, reserves,
                  ALERT if s.instrument("boost.critical") else WARN if engaged else ACCENT,
                  low_zones(0.25, 0.10))
        text(p, cx + dr + 22, cy - 18, "BOOST" + (" ON" if engaged else ""), 26, MUTED, "l")
        text(p, cx + dr + 22, cy + 22, f"{reserves * 100:.0f}%", 36, TEXT, "l")


def draw_g_tape(p, r, view):
    """G: a wheel like speed's at the right (no number: the wheel reads it)."""
    gt = QRectF(r.right() - 24 - G_TAPE_W, r.top() + 70, G_TAPE_W, r.height() - 94)
    text(p, gt.center().x(), r.top() + 42, "G LOAD", 28, MUTED)
    draw_vtape(p, gt, view.g.v, G_SPAN, "l", limits=G_LIMITS, red=G_NEUTRAL, label_px=30,
               band=G_NOMINAL, flag="G")


def draw_ground_bar(p, r, frac, level):
    """The ground coming up: diagonal yellow and black hazard stripes filling
    from the bottom as the radar altitude falls under GROUND_M; red and black
    when the sink rate says pull up. Nothing in it when it's empty. It sits
    in a housing like the drums'."""
    drum_housing(p, r, 8, radius=6)
    p.fillRect(r, QColor("#050608"))
    if frac is None or frac <= 0.005:
        drum_glass(p, r, radius=6)
        return
    h = r.height() * min(1.0, frac)
    fill = QRectF(r.left(), r.bottom() - h, r.width(), h)
    path = QPainterPath()
    path.addRoundedRect(fill, 6, 6)
    p.save()
    p.setClipPath(path)
    p.fillRect(fill, QColor("#000000"))
    stripe = ALERT if level == "critical" else HAZARD
    pen = QPen(stripe, STRIPE_W)
    pen.setCapStyle(Qt.FlatCap)
    p.setPen(pen)
    w = r.width()
    # fixed to the bar, so they don't crawl as it fills: from the bottom up
    y = r.bottom() + w
    while y > fill.top() - STRIPE_PITCH:     # rising to the right, like the art
        p.drawLine(QPointF(r.left() - 2, y + 2), QPointF(r.right() + 2, y - w - 2))
        y -= STRIPE_PITCH
    p.restore()
    p.setPen(QPen(stripe, 3))
    p.drawLine(QPointF(fill.left(), fill.top()), QPointF(fill.right(), fill.top()))
    drum_glass(p, r, radius=6)


ROLL_M = 0.3              # a roller digit turns over in the last this much of each step


def sign_drum(p, cell, cy, value, px, color):
    """A drum with + and - on it, before a counter's digits: + when climbing,
    - when sinking; it rolls between them across zero (within 0.5)."""
    t = min(1.0, max(0.0, value + 0.5))      # 0: '-' in the window, 1: '+'
    step = px * 1.05
    wheel_body(p, cell, True, radius=6)
    p.save()
    p.setClipRect(cell.adjusted(2, 2, -2, -2))
    # + sits above - on the drum: '+' at y = cy - (1-t)*step... rolls down to '-'
    for sym, off in (("+", t - 1), ("−", t)):
        y = cy + off * step
        k = max(0.0, 1 - abs(y - cy) / (cell.height() * 0.8))
        text(p, cell.center().x(), y, sym, px, faded(color, k), mono=True)
    p.restore()
    wheel_shade(p, cell, True)


def roller_width(p, px, digits=5, signed=False):
    """How wide draw_roller draws (its drums, without the housing)."""
    p.setFont(font(px, True, True))
    fm = p.fontMetrics()
    cw = fm.horizontalAdvance("0") + 14
    w = digits * cw + (digits - 1) * 4 + (fm.horizontalAdvance(",") if digits > 3 else 0)
    return w + (cw + 4 if signed else 0)


def draw_roller(p, right, cy, value, px, color, digits=5, signed=False, dim_lead=True,
                comma=True, blank=False):
    """A mechanical counter: one small drum per digit, right edge at x=right,
    centred on cy. Whole numbers only: a digit turns over to the next in the
    last ROLL_M of its step (carrying like an odometer), so at rest every
    digit sits square. Leading zeros dim (unless not dim_lead: a heading
    reads 045). blank: the drums turned to their blank faces (no reading).
    Returns its width."""
    p.setFont(font(px, True, True))
    fm = p.fontMetrics()
    dw = fm.horizontalAdvance("0")
    cw, ch, gap = dw + 14, px * 1.3, 4
    comma = fm.horizontalAdvance(",") if comma and digits > 3 else 0
    width = digits * cw + (digits - 1) * gap + comma
    if signed:
        width += cw + gap
    v = min(abs(value), 10 ** digits - 1) if signed else max(0.0, value)
    x = right - width
    window = QRectF(x - 6, cy - ch / 2 - 6, width + 12, ch + 12)
    drum_housing(p, window, 10, radius=8)
    if signed:
        cell = QRectF(x, cy - ch / 2, cw, ch)
        if blank:
            wheel_body(p, cell, True, radius=6)
            wheel_shade(p, cell, True)
        else:
            sign_drum(p, cell, cy, value, px, color)
        x += cw + gap
    step = px * 1.05                 # distance between digits on a drum
    for place in range(digits - 1, -1, -1):
        unit = 10 ** place
        d = int(v // unit) % 10
        rem = v % unit if place else v - math.floor(v)
        span = unit if place else 1
        frac = min(1.0, max(0.0, (rem - (span - ROLL_M)) / ROLL_M))
        lead = dim_lead and place > 0 and v < unit
        cell = QRectF(x, cy - ch / 2, cw, ch)
        wheel_body(p, cell, True, radius=6)
        p.save()
        p.setClipRect(cell.adjusted(2, 2, -2, -2))
        for k in ((-1, 0, 1, 2) if not blank else ()):
            y = cy + (k - frac) * step
            k_fade = max(0.0, 1 - abs(y - cy) / (ch * 0.8))
            text(p, cell.center().x(), y, str((d + k) % 10), px,
                 faded(DIM if lead else color, k_fade), mono=True)
        p.restore()
        wheel_shade(p, cell, True)
        x += cw + gap
        if place == 3 and comma:
            text(p, x - gap / 2 + comma / 2, cy + px * 0.12, ",", px, MUTED, mono=True)
            x += comma
    drum_glass(p, window, radius=8)
    return width


ALT_PX = 46                # altitude and vertical speed counters
VSI_MAX = 200              # m/s at the dial's end (both ways); the scale is square-root
VSI_MARKS = (0, 10, 50, 100, 200)
VSI_MARKS_FT = (0, 50, 200, 600)      # ft/s
VSI_MINOR = 2              # unlabelled ticks between two marks
VSI_SWEEP = 150            # degrees from 0 (nine o'clock) to VSI_MAX, either way


def counter(p, right, cy, label, value, color=TEXT, unit="m", note=None,
            label_color=MUTED, digits=5, signed=False, label_x=None, flag="OFF", px=ALT_PX):
    """A label over a rolling counter and its unit, right edge at `right`.
    The label is centred over the drums (label_x: centred there instead)."""
    uw = text(p, right, cy + px * 0.3, unit, 32, MUTED, "r")
    if label_x is None:
        drums = right - uw - 18
        label_x = drums - roller_width(p, px, digits, signed) / 2
    text(p, label_x, cy - ALT_PX * 1.3, label, 26, label_color)
    if value is None:                 # the drums blank (the wheel below has the flag)
        draw_roller(p, right - uw - 18, cy, 0, px, color, digits, signed, blank=True)
        if note:
            text(p, right, cy + px * 1.15, note, 22, MUTED, "r", bold=False)
        return
    draw_roller(p, right - uw - 18, cy, value, px, color, digits, signed)


def vsi_frac(v):
    return min(1.0, math.sqrt(abs(v) / VSI_MAX))


HOOD_OUT, BEZEL_OUT, BEZEL_IN = 1.11, 1.0, 0.955      # x the dial radius: the face
                                                     # ends at BEZEL_IN, past the marks


_stamps = {}               # what of an instrument never changes, painted once: key -> image
STAMPS_MAX = 80


def stamp(p, key, cx, cy, reach, paint):
    """paint(q), which draws only within `reach` of (cx, cy), from an image
    kept from the last time: the same key, size and place on the screen."""
    m = p.combinedTransform()
    dpr = p.device().devicePixelRatio()
    c = m.map(QPointF(cx, cy))
    n = math.ceil(reach * math.hypot(m.m11(), m.m12())) + 2
    x0, y0 = math.floor(c.x()) - n, math.floor(c.y()) - n
    key = (key, NIGHT["lit"], n, dpr, *(round(v, 3) for v in (m.m11(), m.m12(), m.m21(), m.m22(),
                                                             c.x() - x0, c.y() - y0)))
    img = _stamps.get(key)
    if img is None:
        if len(_stamps) >= STAMPS_MAX:
            _stamps.clear()
        img = QImage(2 * n + 1, 2 * n + 1, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        q = QPainter(img)
        q.setRenderHints(p.renderHints())
        q.setTransform(m * QTransform.fromTranslate(-x0, -y0))
        paint(q)
        q.end()
        img.setDevicePixelRatio(dpr)
        _stamps[key] = img
    p.save()
    p.resetTransform()
    p.drawImage(QPointF(x0 / dpr, y0 / dpr), img)
    p.restore()


def instrument_case(p, cx, cy, rad):
    """A panel instrument's body (paint_case), from its stamp."""
    stamp(p, ("case", rad), cx, cy, rad * 1.7 + 24, lambda q: paint_case(q, cx, cy, rad))


def paint_case(p, cx, cy, rad):
    """A panel instrument's body, like a real cockpit gauge: a black plastic
    case with a drop shadow and black screws sunk in its corners, a raised
    black bezel ring (the sun shade) and the face inside it (a little
    lighter in the middle)."""
    c = QPointF(cx, cy)
    case = QRectF(cx - rad * 1.12, cy - rad * 1.12, rad * 2.24, rad * 2.24)
    cr = rad * 0.22
    # drop shadow under the case
    p.setPen(Qt.NoPen)
    for i in range(6, 0, -1):
        p.setBrush(QColor(0, 0, 0, 22))
        p.drawRoundedRect(case.translated(i * 1.6, i * 2.2).adjusted(-i, -i, i, i),
                          cr + i, cr + i)
    # the case: moulded black plastic, a soft sheen at the top left and a
    # thin lit edge so it stands off the dark panel
    g = QLinearGradient(case.topLeft(), case.bottomRight())
    g.setColorAt(0, QColor("#2e3134"))
    g.setColorAt(0.45, QColor("#141517"))
    g.setColorAt(1, QColor("#070708"))
    p.setPen(QPen(QColor(255, 255, 255, 34), 1.5))
    p.setBrush(QBrush(g))
    p.drawRoundedRect(case, cr, cr)
    inner = case.adjusted(rad * 0.04, rad * 0.04, -rad * 0.04, -rad * 0.04)
    g = QLinearGradient(inner.topLeft(), inner.bottomRight())
    g.setColorAt(0, QColor("#1c1e20"))
    g.setColorAt(1, QColor("#0a0b0c"))
    p.setPen(QPen(QColor(0, 0, 0, 160), 1.2))
    p.setBrush(QBrush(g))
    p.drawRoundedRect(inner, cr * 0.85, cr * 0.85)
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):      # screws, sunk in holes
        sc = QPointF(cx + sx * rad * 0.97, cy + sy * rad * 0.97)
        hr = rad * 0.075                                       # the hole: its far
        g = QLinearGradient(sc - QPointF(hr, hr), sc + QPointF(hr, hr))   # wall lit
        g.setColorAt(0, QColor("#000000"))
        g.setColorAt(1, QColor("#3a3d41"))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(sc, hr, hr)
        sr = rad * 0.05                                        # the black screw head
        rg = QRadialGradient(sc + QPointF(-sr * 0.4, -sr * 0.4), sr * 1.4)
        rg.setColorAt(0, QColor("#3c3f43"))
        rg.setColorAt(1, QColor("#060607"))
        p.setPen(QPen(QColor("#000000"), 1.2))
        p.setBrush(QBrush(rg))
        p.drawEllipse(sc, sr, sr)
        p.setPen(QPen(QColor("#000000"), max(1.5, sr * 0.28)))
        p.drawLine(sc + QPointF(-sr * 0.7, sr * 0.7), sc + QPointF(sr * 0.7, -sr * 0.7))
    # the bezel ring: black plastic standing proud of the case, a sheen along
    # its rounded top edge, its shadow falling down and right onto the case
    hood_o, hood_i = rad * HOOD_OUT, rad * BEZEL_OUT
    p.setPen(Qt.NoPen)
    for i in range(5, 0, -1):
        p.setBrush(QColor(0, 0, 0, 40))
        p.drawEllipse(c + QPointF(i * rad * 0.006, i * rad * 0.01),
                      hood_o + i * 0.8, hood_o + i * 0.8)
    hood = QRectF(cx - hood_o, cy - hood_o, hood_o * 2, hood_o * 2)
    g = QLinearGradient(hood.topLeft(), hood.bottomRight())   # its outer wall
    g.setColorAt(0, QColor("#34373b"))
    g.setColorAt(0.5, QColor("#141517"))
    g.setColorAt(1, QColor("#050506"))
    p.setPen(QPen(QColor("#000000"), 1.5))
    p.setBrush(QBrush(g))
    p.drawEllipse(hood)
    lip = (hood_o + hood_i) / 2                               # its rounded top edge
    g = QLinearGradient(QPointF(cx - lip, cy - lip), QPointF(cx + lip, cy + lip))
    g.setColorAt(0, QColor(255, 255, 255, 60))
    g.setColorAt(0.45, QColor(255, 255, 255, 0))
    g.setColorAt(0.8, QColor(255, 255, 255, 0))
    g.setColorAt(1, QColor(255, 255, 255, 22))
    pen = QPen(QBrush(g), (hood_o - hood_i) * 0.4)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(c, lip, lip)
    g = QLinearGradient(hood.topLeft(), hood.bottomRight())   # its inner wall: in
    g.setColorAt(0, QColor("#030303"))                        # shadow at the top,
    g.setColorAt(1, QColor("#2a2d31"))                        # catching light below
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(g))
    p.drawEllipse(c, hood_i, hood_i)
    # the bezel: a flat black ring round the face
    p.setBrush(QColor("#060607"))
    p.drawEllipse(c, rad * BEZEL_IN, rad * BEZEL_IN)
    p.setPen(QPen(QColor(255, 255, 255, 28), 1.2))
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(cx - rad * BEZEL_IN, cy - rad * BEZEL_IN,
                     rad * BEZEL_IN * 2, rad * BEZEL_IN * 2), 200 * 16, 140 * 16)
    # the face, a touch lighter in the middle, shaded at the rim
    p.setPen(Qt.NoPen)
    fr = rad * BEZEL_IN
    rg = QRadialGradient(c, fr)
    rg.setColorAt(0, QColor("#1a1d21"))
    rg.setColorAt(0.85, QColor("#0b0c0e"))
    rg.setColorAt(1, QColor("#030304"))
    p.setBrush(QBrush(rg))
    p.drawEllipse(c, fr, fr)


SCREEN_NIGHT = 0.5          # how much of the night lighting a backlit screen takes
NIGHT = {"lit": None}       # night colour while drawing for night lighting (lamps on)


def instrument_shade(p, cx, cy, rad, lamps=2):
    """The sun shade's shadow on the face: a soft crescent across the top,
    over the marks (drawn after them, before the glass). At night (lamps
    on), the night colour washing down from the top and a quarter crescent of
    light along the rim at the bottom (lamp_crescent)."""
    c = QPointF(cx, cy)
    fr = rad * BEZEL_IN
    face = QPainterPath()
    face.addEllipse(c, fr, fr)
    p.save()
    p.setClipPath(face)
    p.setPen(Qt.NoPen)
    for i, drop in enumerate((0.03, 0.06, 0.1, 0.15, 0.21)):
        lit = QPainterPath()
        lit.addEllipse(c + QPointF(fr * drop * 0.35, fr * drop), fr, fr)
        p.setBrush(QColor(0, 0, 0, 70 - i * 11))
        p.drawPath(face.subtracted(lit))
    if NIGHT["lit"] and lamps:
        lamp_crescent(p, c, fr, QColor(NIGHT["lit"]))
    p.restore()



def instrument_glass(p, cx, cy, rad, hub=True):
    """What's over the needle (paint_glass), from its stamp."""
    stamp(p, ("glass", rad, hub), cx, cy, rad + 4, lambda q: paint_glass(q, cx, cy, rad, hub))


def paint_glass(p, cx, cy, rad, hub=True):
    """The hub cap over the needle, and the glass: a soft reflection across
    the top and a glint at the rim. At night, lit as lamp_crescent says."""
    instrument_shade(p, cx, cy, rad, lamps=1)
    c = QPointF(cx, cy)
    if hub:
        hr = rad * 0.1
        rg = QRadialGradient(c + QPointF(-hr * 0.35, -hr * 0.35), hr * 1.3)
        rg.setColorAt(0, QColor("#9aa1a9"))
        rg.setColorAt(1, QColor("#1b1e22"))
        p.setPen(QPen(QColor("#050506"), 1.5))
        p.setBrush(QBrush(rg))
        p.drawEllipse(c, hr, hr)
    glass = QPainterPath()
    glass.addEllipse(c, rad * BEZEL_IN, rad * BEZEL_IN)
    p.save()
    p.setClipPath(glass)
    g = QLinearGradient(QPointF(cx, cy - rad), QPointF(cx, cy + rad * 0.1))
    g.setColorAt(0, QColor(255, 255, 255, 46))
    g.setColorAt(1, QColor(255, 255, 255, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(g))
    p.drawEllipse(QPointF(cx - rad * 0.25, cy - rad * 0.55), rad * 1.05, rad * 0.62)
    p.restore()
    pen = QPen(QColor(255, 255, 255, 70), rad * 0.02)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(cx - rad * 0.91, cy - rad * 0.91, rad * 1.82, rad * 1.82),
              100 * 16, 55 * 16)


def instrument_needle(p, cx, cy, tip, tail, rad, color=None):
    """A needle from tail to tip with its shadow on the face."""
    nw = max(4.0, rad * 0.05)
    sh = QPointF(rad * 0.03, rad * 0.045)
    pen = QPen(QColor(0, 0, 0, 150), nw * 1.3)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.drawLine(tail + sh, tip + sh)
    pen = QPen(color or QColor("#f2f4f6"), nw)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.drawLine(tail, tip)


INSTR_START, INSTR_SWEEP = 225, 270     # dials: 0 at seven-thirty, full at four-thirty


def draw_instrument(p, cx, cy, rad, frac, labels, title, value=None, unit="",
                    zones=(), minor=1, color=None, note=None, backs=()):
    """A round cockpit instrument (like the vertical speed one) for 0..1:
    labels = ((frac, text), ...) for the major marks, `minor` plain ticks
    between each two, coloured arcs `zones` ((lo, hi, colour)) inside the
    marks, the title on the face, the reading under the hub. frac None: no
    needle, the reading a dash. note: (text, colour) under the reading.
    backs: ((lo, hi, colour), ...) sectors of the face tinted."""
    instrument_case(p, cx, cy, rad)

    def at(f, rr):
        a = math.radians(INSTR_START - INSTR_SWEEP * f)
        return QPointF(cx + rr * math.cos(a), cy - rr * math.sin(a))

    face = QRectF(cx - rad * 0.95, cy - rad * 0.95, rad * 1.9, rad * 1.9)
    for lo, hi, col in backs:
        if hi <= lo:
            continue
        g = QRadialGradient(QPointF(cx, cy), rad * 0.95)      # deeper towards the rim
        for at_, alpha in ((0.0, 0), (0.35, 45), (1.0, 150)):
            c = QColor(col)
            c.setAlpha(alpha)
            g.setColorAt(at_, c)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawPie(face, int((INSTR_START - INSTR_SWEEP * lo) * 16),
                  int(-INSTR_SWEEP * (hi - lo) * 16))
    box = QRectF(cx - rad * 0.9, cy - rad * 0.9, rad * 1.8, rad * 1.8)
    for lo, hi, col in zones:
        pen = QPen(QColor(col), rad * 0.06)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawArc(box, int((INSTR_START - INSTR_SWEEP * lo) * 16),
                  int(-INSTR_SWEEP * (hi - lo) * 16))
    fr = [f for f, _ in labels]
    for f, lab in labels:
        p.setPen(QPen(TEXT, 4))
        p.drawLine(at(f, rad * 0.74), at(f, rad * 0.93))
        lp = at(f, rad * 0.6)
        text(p, lp.x(), lp.y(), lab, rad * 0.15, TEXT)
    p.setPen(QPen(MUTED, 2.5))
    for f0, f1 in zip(fr, fr[1:]):
        for j in range(1, minor + 1):
            f = f0 + (f1 - f0) * j / (minor + 1)
            p.drawLine(at(f, rad * 0.84), at(f, rad * 0.93))
    teal = QColor("#4fc3c8")
    text(p, cx, cy + rad * 0.25, title, rad * 0.085, teal)
    shown = "—" if value is None else value + (f" {unit}" if unit == "%" else "")
    text(p, cx, cy + rad * 0.66, shown, rad * 0.19, DIM if value is None else TEXT,
         mono=value is not None)
    if note:
        text(p, cx, cy + rad * 0.84, note[0], rad * 0.12, note[1])
    elif unit and unit != "%":
        text(p, cx, cy + rad * 0.84, unit, rad * 0.075, teal)
    if frac is not None:
        f = min(1.0, max(0.0, frac))
        instrument_needle(p, cx, cy, at(f, rad * 0.9), at(f, -rad * 0.18), rad, color)
    instrument_glass(p, cx, cy, rad)


def draw_vsi_dial(p, cx, cy, rad, vsi, flag="OFF"):
    """A vertical speed indicator like an aircraft's: a dark case, 0 at nine
    o'clock, climb round the top, sink round the bottom, to VSI_MAX either
    way on a square-root scale (fine near zero)."""
    instrument_case(p, cx, cy, rad)
    c = QPointF(cx, cy)
    def at(f, up, rr):
        a = math.radians(180 - VSI_SWEEP * f if up else 180 + VSI_SWEEP * f)
        return QPointF(cx + rr * math.cos(a), cy - rr * math.sin(a))

    vsi_marks = VSI_MARKS_FT if units.imperial() else VSI_MARKS
    for up in (True, False):
        fr = [vsi_frac(m / units.factor()) for m in vsi_marks]
        for f in fr:                               # the labelled marks
            p.setPen(QPen(TEXT, 4))
            p.drawLine(at(f, up, rad * 0.74), at(f, up, rad * 0.93))
        p.setPen(QPen(MUTED, 2.5))                 # VSI_MINOR short ticks between each pair
        for f0, f1 in zip(fr, fr[1:]):
            for j in range(1, VSI_MINOR + 1):
                f = f0 + (f1 - f0) * j / (VSI_MINOR + 1)
                p.drawLine(at(f, up, rad * 0.84), at(f, up, rad * 0.93))
        for m in vsi_marks[1:]:
            lp = at(vsi_frac(m / units.factor()), up, rad * 0.6)
            text(p, lp.x(), lp.y(), str(m), rad * 0.15, TEXT)
    text(p, cx - rad * 0.6, cy, "0", rad * 0.17, TEXT)
    teal = QColor("#4fc3c8")
    text(p, cx, cy - rad * 0.36, "UP", rad * 0.1, teal)
    text(p, cx, cy - rad * 0.2, "VERT SPEED", rad * 0.085, teal)
    text(p, cx, cy + rad * 0.2, units.climb_unit(), rad * 0.085, teal)
    text(p, cx, cy + rad * 0.36, "DOWN", rad * 0.1, teal)
    if vsi is not None:
        instrument_needle(p, cx, cy, at(vsi_frac(vsi), vsi >= 0, rad * 0.9),
                          at(vsi_frac(vsi), vsi >= 0, -rad * 0.18), rad)
    else:                       # the flag swung across the face, under the glass
        fr = rad * BEZEL_IN
        face = QPainterPath()
        face.addEllipse(QPointF(cx, cy), fr, fr)
        draw_gyro_flag(p, QRectF(cx - fr, cy - fr, 2 * fr, 2 * fr), flag, "round", face)
    instrument_glass(p, cx, cy, rad)


def radar_alert(s):
    """(the reading's colour, its label, the label's colour, sink_alert): the
    alerts take the label's place."""
    from . import situation as layout
    sink = layout.sink_alert(s)
    raw = s.radar_altitude
    crit = layout.gear_alert(s) == "critical"
    low = raw is not None and not s.landed and raw < RADAR_CAUTION_M
    col = (ALERT if crit or sink == "critical"
           else WARN if low or sink == "caution" else TEXT)
    label, lcol = "RADAR ALTITUDE", MUTED
    if sink == "critical":
        flash = int(time.monotonic() * 3) % 2 == 0
        label, lcol = "PULL UP", ALERT if flash else TEXT
    elif crit:
        label, lcol = "GEAR UP", ALERT
    elif sink == "caution":
        label, lcol = "SINK RATE", WARN
    return col, label, lcol, sink


def draw_altitude(p, r, view):
    """Left, vertical speed: a counter with a +/- drum, and a dial under it.
    Right, both altimeters, above sea level (barometric) and above the ground
    under you (radar): each a counter with its wheel under it, the ground
    bar right of the radar one. A counter always reads what its wheel shows,
    also with the flag in (no reading, pegged at the top). Sink warnings take the radar label's place."""
    from . import situation as layout
    panel(p, r)
    s = view.s
    alt, ralt = view.alt.v, view.ralt.v
    fa, fr_, fv = "ALT", "RA", "VS"           # the flags: which instrument has no reading
    cy = r.top() + 100                        # the counters' centre line
    top = r.top() + 162                       # the wheels
    h = r.bottom() - 24 - top
    col_w = 320
    bar = QRectF(r.right() - 24 - GROUND_W, top, GROUND_W, h)
    rcol = bar.left() - 16                    # right edge of the radar counter
    acol = rcol - col_w - 24
    rtape = QRectF(rcol - 52 - ALT_TAPE_W, top, ALT_TAPE_W, h)
    atape = QRectF(acol - 52 - ALT_TAPE_W, top, ALT_TAPE_W, h)
    af, rf = getattr(view, "alt_flag", None), getattr(view, "ralt_flag", None)
    aw, rw = getattr(view, "alt_wheel", None), getattr(view, "ralt_wheel", None)
    # one number for wheel and counter: with no reading both stop at the top
    # (in the Tapes theme the wheel goes on, on to its striped end)
    striped = theme.current() == theme.TAPES
    alt = next((v for v in (aw.v if aw else None, alt) if v is not None),
               wheel_end(BARO_LIMITS, BARO_SPAN, striped))
    ralt = next((v for v in (rw.v if rw else None, ralt) if v is not None),
                wheel_end(ALT_LIMITS, RADAR_SPAN, striped))
    k = units.factor()                        # the wheels and counters are in the units picked
    draw_vtape(p, atape, alt * k, BARO_SPAN * k, "l", limits=(0, BARO_LIMITS[1] * k), gyro=True,
               label_px=28 if units.imperial() else 34,
               flag=af.label if af and af.label else fa, swing=af.pos if af else 0.0 if striped else None, striped=striped)
    draw_vtape(p, rtape, ralt * k, RADAR_SPAN * k, "l", limits=(0, ALT_LIMITS[1] * k), gyro=True,
               flag=rf.label if rf and rf.label else fr_, swing=rf.pos if rf else 0.0 if striped else None, striped=striped)
    alt, ralt = min(alt, BARO_LIMITS[1]), min(ralt, ALT_LIMITS[1])
    sink = layout.sink_alert(s)
    draw_ground_bar(p, bar, view.ground.v, sink)
    asl_digits, px = (6, 39) if units.imperial() else (5, ALT_PX)      # feet are longer numbers
    counter(p, acol, cy, "ALTITUDE  ASL", alt * k, unit=units.height_unit(), digits=asl_digits, flag=fa, px=px)
    col, label, lcol, sink = radar_alert(s)
    counter(p, rcol, cy, label, ralt * k, col, unit=units.height_unit(), label_color=lcol, flag=fr_, px=px)
    # vertical speed
    vsi = view.vsi.v
    # the digits, their label and the dial share one centre line; "m/s" hangs
    # off to the right of the digits, clear of the ASL counter
    left, vright = r.left() + 24, atape.left() - 60
    p.setFont(font(32))
    unit_w = p.fontMetrics().horizontalAdvance(units.climb_unit())
    p.setFont(font(32))
    m_w = p.fontMetrics().horizontalAdvance(units.height_unit())
    asl_left = acol - m_w - 18 - roller_width(p, px, asl_digits) - 8     # its reading frame
    half = roller_width(p, px, 4, True) / 2
    mid = min((left + vright) / 2, asl_left - 24 - unit_w - 18 - half)
    counter(p, mid + half + 18 + unit_w, cy, "VERTICAL SPEED", units.height(vsi), unit=units.climb_unit(), digits=4,
            signed=True, label_x=mid, flag=fv, px=px,
            color=ALERT if sink == "critical" else WARN if sink == "caution" else TEXT)
    rad = min((mid - left) / 1.12, (r.bottom() - 30 - top) / 2.24 + 8)
    draw_vsi_dial(p, mid, (top + r.bottom() - 24) / 2 + 4, rad, vsi, fv)


def mode_chip(s):
    if s.qt_state == "TRAVELING":
        return "QUANTUM", NAV
    if s.master_mode == "STEALTH":
        return "STEALTH", MUTED
    if s.nav_mode:
        return "NAV", INFO
    if s.power("powerplants"):
        return "SCM", ON
    return None


def draw_radar(p, r, s):
    """Radar altitude: the number that matters close to the ground."""
    cx = r.center().x()
    ralt = s.radar_altitude
    landed = s.landed
    text(p, cx, r.top() + 140, "RADAR ALTITUDE", 30, MUTED)
    if ralt is None:
        draw_flag(p, cx, r.top() + 240, min(420, r.width() - 120), 100,
                  "OUT OF RANGE" if theme.current() == theme.TAPES else "RA")
    else:
        from . import situation as layout
        crit = layout.gear_alert(s) == "critical"
        low = not landed and ralt < RADAR_CAUTION_M
        num, unit = (f"{units.height(ralt):,.0f}", "ft") if units.imperial() else fmt_alt(ralt)
        px = fit(p, num, 140, r.width() - 200)
        p.setFont(font(px))
        nw = p.fontMetrics().horizontalAdvance(num)
        p.setFont(font(40))
        uw = p.fontMetrics().horizontalAdvance(unit)
        x0 = cx - (nw + 16 + uw) / 2
        sink_lvl = layout.sink_alert(s)
        text(p, x0, r.top() + 240, num, px,
             ALERT if crit or sink_lvl == "critical"
             else WARN if low or sink_lvl == "caution" else TEXT, "l")
        text(p, x0 + nw + 16, r.top() + 280, unit, 40, MUTED, "l", valign="b")
        sink = layout.sink_alert(s)
        if sink == "critical":
            flash = int(time.monotonic() * 3) % 2 == 0
            text(p, cx, r.top() + 330, "PULL UP", 40, ALERT if flash else TEXT)
        elif crit:
            text(p, cx, r.top() + 330, "GEAR UP", 34, ALERT)
        elif sink == "caution":
            text(p, cx, r.top() + 330, "SINK RATE", 36, WARN)


FPA_PX_PER_DEG = 9         # flight path ladder scale
FPA_RUNG = 5               # degrees between rungs


def draw_fpa(p, r, fpa, ralt=None):
    """Flight path ladder for out of atmosphere (the HUD has one only in
    air): the horizon moves against a fixed flight path marker by the angle
    you're climbing (+) or descending (-) at. Pitch from motion, not from
    where the nose points; no roll (the game doesn't send attitude)."""
    outer = r
    r = QRectF(outer.center().x() - 190, outer.top(), 380, outer.height())   # the ladder
    cx, cy = r.center().x(), r.center().y()
    hy = cy + fpa * FPA_PX_PER_DEG              # horizon: below you when climbing
    p.save()
    path = QPainterPath()
    path.addRoundedRect(r, 14, 14)
    p.setClipPath(path)
    p.fillRect(r, QColor("#0a1622"))
    if hy < r.bottom():                         # the planet side, dark burgundy
        ground = QRectF(r.left(), max(r.top(), hy), r.width(), r.bottom() - max(r.top(), hy))
        p.fillRect(ground, QColor("#26121a"))
    # rungs: solid above the horizon, dashed below; whole degrees
    lo = math.floor((fpa - r.height() / 2 / FPA_PX_PER_DEG) / FPA_RUNG) * FPA_RUNG
    hi = math.ceil((fpa + r.height() / 2 / FPA_PX_PER_DEG) / FPA_RUNG) * FPA_RUNG
    for d in range(int(lo), int(hi) + 1, FPA_RUNG):
        if d == 0 or abs(d) > 90:
            continue
        y = hy - d * FPA_PX_PER_DEG
        if not r.top() + 10 < y < r.bottom() - 10:
            continue
        half = 130 if d % 10 == 0 else 85
        pen = QPen(TEXT if d > 0 else BURGUNDY.lighter(130), 3)
        if d < 0:
            pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        for sgn in (-1, 1):
            x0, x1 = cx + sgn * 60, cx + sgn * half
            p.drawLine(QPointF(x0, y), QPointF(x1, y))
            p.drawLine(QPointF(x1, y), QPointF(x1, y + (12 if d > 0 else -12)))
        if d % 10 == 0:
            for sgn in (-1, 1):
                text(p, cx + sgn * (half + 34), y, f"{abs(d)}", 26, TEXT if d > 0 else MUTED,
                     bold=False)
    if r.top() < hy < r.bottom():               # the horizon line, full width
        p.setPen(QPen(ACCENT, 4))
        p.drawLine(QPointF(r.left(), hy), QPointF(r.right(), hy))
    p.restore()
    p.setPen(QPen(EDGE, 2))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(r, 14, 14)
    # flight path marker: fixed in the middle (circle and wings)
    p.setPen(QPen(ON, 4))
    p.drawEllipse(QPointF(cx, cy), 16, 16)
    p.drawLine(QPointF(cx - 52, cy), QPointF(cx - 16, cy))
    p.drawLine(QPointF(cx + 16, cy), QPointF(cx + 52, cy))
    p.drawLine(QPointF(cx, cy - 16), QPointF(cx, cy - 34))
    # the angle as a whole number, and what it means
    deg = round(fpa)
    word = "CLIMBING" if deg > 0 else "DESCENDING" if deg < 0 else "LEVEL"
    lx, rx = outer.left() + 6, outer.right() - 6
    text(p, lx, cy - 52, "FLIGHT", 24, MUTED, "l")
    text(p, lx, cy - 24, "PATH", 24, MUTED, "l")
    text(p, lx, cy + 28, f"{deg:+d}°" if deg else "0°", 52,
         TEXT if deg >= 0 else BURGUNDY.lighter(140), "l")
    text(p, rx, cy - 24, word, 20, MUTED, "r")
    if ralt is not None and abs(ralt) < 1e9:
        text(p, rx, cy + 14, "RADAR", 20, MUTED, "r")
        text(p, rx, cy + 44, f"{ralt:,.0f} m", 28, TEXT, "r", bold=False)


# ---- centre: shield faces ---------------------------------------------------
# What each entry of VehicleShields.faces is, by how many the ship sends. The
# game doesn't name them and no one documents the order: this follows the
# order of its face keys (front, back, left, right, top, bottom). If a hit
# from ahead lights up the wrong side, change it here.
FACE_ORDER = {
    2: ("FRONT", "BACK"),
    4: ("FRONT", "BACK", "LEFT", "RIGHT"),
    6: ("FRONT", "BACK", "LEFT", "RIGHT", "TOP", "BOTTOM"),
}
FACE_ARC = {"FRONT": 90, "RIGHT": 0, "BACK": 270, "LEFT": 180}   # centre angle, degrees
SHIELD = QColor("#4fb3ff")
FACE_FLASH_S = 0.7        # a face that took a hit glows this long


class ShieldFaces:
    """The faces as 0..1 for drawing, and when each last took a hit. Values
    above 1 (hit points, not fractions) are taken against the most each face
    has shown on this ship."""

    def __init__(self):
        self.ship = None
        self.raw = None
        self.top = []
        self.hit = []

    def update(self, ship, faces, now, hits=True):
        """`hits`: False while a drop isn't a hit (generators off / just switched)."""
        if ship != self.ship:
            self.ship, self.top, self.hit, self.raw = ship, [], [], None
            if ship and faces:
                log.info("shields: %s sends %d face(s): %s", ship, len(faces),
                         " ".join(f"{f:.2f}" for f in faces))
        if not faces:
            self.raw = None
            return
        if len(self.top) != len(faces):
            self.top, self.hit = [0.0] * len(faces), [-1e9] * len(faces)
        old = self.raw
        for i, f in enumerate(faces):
            self.top[i] = max(self.top[i], f)
            if (hits and old and len(old) == len(faces)
                    and self.frac_of(old[i], i) - self.frac_of(f, i) >= HIT_DROP):
                self.hit[i] = now
        self.raw = list(faces)

    def cancel(self, since):
        """Forget face hits from `since` on (they were the shields switching)."""
        self.hit = [-1e9 if h >= since else h for h in self.hit]

    def frac_of(self, v, i):
        if v <= 1.0001:
            return max(0.0, v)
        return v / self.top[i] if self.top[i] else 0.0

    def fracs(self):
        return None if self.raw is None else [self.frac_of(v, i) for i, v in enumerate(self.raw)]

    def flash(self, i, now=None):
        """0..1: how hard face i glows from its last hit."""
        age = (time.monotonic() if now is None else now) - self.hit[i]
        return max(0.0, 1 - age / FACE_FLASH_S) if 0 <= age < FACE_FLASH_S else 0.0


def shield_color(f):
    return ALERT if f < 0.2 else WARN if f < 0.5 else SHIELD


def ship_outline(cx, cy, size):
    """A plain fighter seen from above, nose up, `size` long."""
    u = size / 2
    pts = [(0, -1), (0.12, -0.62), (0.16, -0.2), (0.62, 0.22), (0.66, 0.42), (0.2, 0.36),
           (0.24, 0.74), (0.42, 0.92), (0.4, 1.0), (0, 0.86)]
    pts = pts + [(-x, y) for x, y in reversed(pts[1:-1])]
    path = QPainterPath(QPointF(cx + pts[0][0] * u, cy + pts[0][1] * u))
    for x, y in pts[1:]:
        path.lineTo(QPointF(cx + x * u, cy + y * u))
    path.closeSubpath()
    return path


def draw_centre(p, r, view, bare=False):
    """The shields seen from above: the bubble round the ship split into its
    faces (front, back, left, right; top and bottom as bars underneath), each
    coloured by its level, glowing red for a moment when it takes a hit. The
    hull below. (The old name / status chips / flight path ladder version
    is kept as draw_centre_status.) bare: only the bubble, as big as r."""
    if not bare:
        panel(p, r)
    s = view.s
    cx = r.center().x()
    x0, x1 = r.left() + 24, r.right() - 24
    if not bare:
        text(p, x0, r.top() + 38, "SHIELDS", 26, MUTED, "l")
    level = s.shield_level
    fracs = view.shields.fracs()
    gens = s.power("shield_generators")
    off = gens is False or (s.nav_mode and gens is not True)
    names = FACE_ORDER.get(len(fracs)) if fracs else None
    if level is not None and level > 1.0001 and fracs:
        level = sum(fracs) / len(fracs)
    if level is not None and level <= 1.0001 and not bare:
        text(p, x0 + 150, r.top() + 38, "OFF" if off else f"{level * 100:.0f}%", 30,
             MUTED if off else shield_color(level), "l", mono=not off)
    # the bubble
    has_tb = bool(names and "TOP" in names)
    foot = 44 + (60 if has_tb else 0)        # top / bottom bars under the bubble
    rad0 = min((x1 - x0) / 2 - 12, (r.height() - 70 - 18 - foot) / 2)   # bezel and all
    cy = r.top() + 70 + rad0 + 18
    if bare:
        rad0 = min(r.width() / 2, (r.height() - (62 if has_tb else 0)) / 2) - 3
        cy = r.top() + rad0 + 3 if has_tb else r.center().y()
    band = max(14.0, rad0 * 0.16)
    rad = rad0 - 22 - band / 2               # the ring, inside its bezel
    face_r = rad + band / 2 + 6
    round_housing(p, cx, cy, rad, face_r, rad0)
    box = QRectF(cx - rad, cy - rad, rad * 2, rad * 2)
    # the ship fills from the bottom with its hull level
    hull = s.hull
    hull = hull if hull is not None and hull <= 1.0001 else None
    hcol = (ALERT if hull < 0.25 else WARN if hull < 0.5 else ON) if hull is not None else None
    label_r = rad - band * 0.5 - 30           # where the face numbers sit
    ship = ship_outline(cx, cy, min(rad * 1.25, 2 * (label_r - 18)))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#223042"))
    p.drawPath(ship)
    if hull:
        sb = ship.boundingRect()
        h = sb.height() * max(0.0, hull)
        p.save()
        p.setClipPath(ship)
        g = QLinearGradient(QPointF(sb.left(), 0), QPointF(sb.right(), 0))
        dark = QColor(hcol)
        dark.setAlpha(150)
        g.setColorAt(0, dark)
        g.setColorAt(0.5, QColor(hcol).lighter(115))
        g.setColorAt(1, dark)
        p.setBrush(QBrush(g))
        p.drawRect(QRectF(sb.left(), sb.bottom() - h, sb.width(), h))
        p.restore()
    p.setPen(QPen(QColor("#4a5d72"), 2))
    p.setBrush(Qt.NoBrush)
    p.drawPath(ship)

    def arc(start, span, color, width=band):
        pen = QPen(color, width)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawArc(box, int(start * 16), int(span * 16))

    def face(centre, half, f, flash, label=None):
        arc(centre - half, half * 2, QColor("#1a2430"))            # the empty track
        if not off and f > 0:
            arc(centre - half * f, half * 2 * f, shield_color(f))  # shrinks to the middle
        if flash:
            arc(centre - half, half * 2, QColor(255, 70, 60, int(230 * flash)), band * 1.6)
        if label is not None and not off:
            a = math.radians(centre)
            lr = label_r
            text(p, cx + lr * math.cos(a), cy - lr * math.sin(a),
                 "—" if off else f"{f * 100:.0f}", 24, MUTED if off else TEXT, mono=True)

    if fracs and names:
        ring = [(n, i) for i, n in enumerate(names) if n in FACE_ARC]
        half = 180 / len(ring) - 4
        for n, i in ring:
            face(FACE_ARC[n], half, fracs[i], view.shields.flash(i), label=True)
    elif fracs or level is not None:       # one bubble (or faces we can't place)
        f = (sum(fracs) / len(fracs)) if fracs else level
        f = f if f is not None and f <= 1.0001 else 0
        flash = max((view.shields.flash(i) for i in range(len(fracs))), default=0) if fracs else 0
        face(90, 178, f, flash)
        if bare and not off:
            text(p, cx, cy + label_r, f"{f * 100:.0f}", 24, TEXT, mono=True)
        if fracs and not names and len(fracs) > 1:
            text(p, cx, cy + rad0 + 16, f"{len(fracs)} faces", 20, DIM, bold=False)
    else:
        arc(0, 360, QColor("#1a2430"))
        text(p, cx, cy, "no shield data", 22, DIM, bold=False)
    if off and (fracs or level is not None):
        text(p, cx, cy + rad * 0.8, "NAV · OFF" if s.nav_mode else "OFF", 24, MUTED)
    instrument_shade(p, cx, cy, face_r / BEZEL_IN, lamps=0)   # the bezel's shadow
    y = cy + rad0 + 22
    if has_tb:                               # top and bottom: bars side by side
        w = (x1 - x0 - 16) / 2
        for k, n in enumerate(("TOP", "BOTTOM")):
            i = names.index(n)
            f = fracs[i]
            bx = x0 + k * (w + 16)
            text(p, bx, y + 10, "BTM" if bare and n == "BOTTOM" else n, 18, MUTED, "l")
            text(p, bx + w, y + 10, "—" if off else f"{f * 100:.0f}", 20, TEXT, "r", mono=True)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#1a2430"))
            p.drawRoundedRect(QRectF(bx, y + 26, w, 10), 5, 5)
            if not off:
                p.setBrush(shield_color(f))
                p.drawRoundedRect(QRectF(bx, y + 26, w * f, 10), 5, 5)
            fl = view.shields.flash(i)
            if fl:
                p.setBrush(QColor(255, 70, 60, int(230 * fl)))
                p.drawRoundedRect(QRectF(bx, y + 22, w, 18), 6, 6)
        y += 52
    if bare:
        return
    # hull: label and percent at the top right (the ship shows it filled)
    hx = r.right() - 24
    lw = text(p, hx, r.top() + 38, "HULL", 26, MUTED, "r") + 14
    if hull is None:
        text(p, hx - lw, r.top() + 38, "—", 28, DIM, "r")
    else:
        text(p, hx - lw, r.top() + 38, f"{hull * 100:.0f}%", 28, hcol, "r", mono=True)


def draw_centre_status(p, r, view):
    panel(p, r)
    s = view.s
    cx = r.center().x()
    name = s.ship_name or "SHIP"
    p.setFont(font(44))
    if p.fontMetrics().horizontalAdvance(name) > r.width() - 260:
        name = name[:22] + "…"
    text(p, r.left() + 36, r.top() + 54, name, 44, TEXT, "l")
    mc = mode_chip(s)
    if mc:
        p.setFont(font(30))
        w = p.fontMetrics().horizontalAdvance(mc[0]) + 44
        chip(p, r.right() - 32 - w, r.top() + 22, mc[0], mc[1])
    landed = s.landed
    if view.fpa.v is not None:          # out of atmosphere: where you're heading
        draw_fpa(p, QRectF(r.left() + 30, r.top() + 92, r.width() - 60, r.height() - 92 - 104),
                 view.fpa.v, s.radar_altitude)
    else:
        draw_radar(p, r, s)
    # status chips along the bottom
    chips = []
    gear = s.gear
    if gear:
        chips.append(({"DEPLOYED": "GEAR DOWN", "RETRACTED": "GEAR UP"}.get(gear, "GEAR MOVING"),
                      ON if gear == "DEPLOYED" else WARN if gear in ("DEPLOYING", "RETRACTING")
                      else MUTED))
    if landed:
        chips.append(("LANDED", ON))
    coupled = s.ifcs("ifcs_coupled")
    if coupled is not None:
        chips.append(("COUPLED", MUTED) if coupled else ("DECOUPLED", WARN))
    if s.ifcs("ifcs_cruise_mode"):
        chips.append(("CRUISE", INFO))
    if s.ifcs("ifcs_g_safe") is False:
        chips.append(("G-SAFE OFF", WARN))
    p.setFont(font(28))
    widths = [p.fontMetrics().horizontalAdvance(c[0]) + 44 for c in chips]
    total = sum(widths) + 16 * max(0, len(chips) - 1)
    x = cx - total / 2
    for (label, color), w in zip(chips, widths):
        chip(p, x, r.bottom() - 90, label, color, px=28)
        x += w + 16


# ---- quantum strip (in place of the compass) ----------------------------------
def has_quantum(s):
    return (s.qt_phase not in (None, "OFF") or bool(s.qt_destination)
            or s.qt_fuel is not None)


def draw_quantum(p, r, s, view=None):
    from . import situation as layout
    panel(p, r)
    ph = s.qt_phase
    _, _, bar = layout.QT_PHASES.get(ph, (None, None, None))
    color = QColor(bar) if bar else MUTED
    text(p, r.left() + 40, r.top() + 34, "QUANTUM", 24, MUTED, "l")
    # step, with its percentage
    label = {"SPOOLING": "SPOOLING", "CALIBRATING": "CALIBRATING", "OBSTRUCTED": "BLOCKED",
             "READY": "READY", "TRAVELING": "IN QUANTUM", "COOLDOWN": "COOLING",
             "IDLE": "IDLE"}.get(ph, "QT OFF" if not s.nav_mode else "NAV")
    sub = layout.qt_state_sub(s) if ph else ""
    cw = chip(p, r.left() + 40, r.top() + 58, label, color, h=60, px=30)
    if sub:
        text(p, r.left() + 40 + cw + 16, r.top() + 88, sub, 24, MUTED, "l", bold=False)
    cols = [(r.left() + 470, "DESTINATION"), (r.left() + 1420, "DISTANCE"),
            (r.left() + 1790, "ARRIVAL IN"), (r.left() + 2090, "QT FUEL")]
    for x, head in cols:
        text(p, x, r.top() + 34, head, 24, MUTED, "l")
    dest = s.qt_destination
    if dest:
        fit_text(p, cols[0][0], r.top() + 86, dest, 48, cols[1][0] - cols[0][0] - 50, TEXT,
                 min_px=36, two_line_px=24)
    else:
        text(p, cols[0][0], r.top() + 86, "no destination set", 34, DIM, "l", bold=False)
    dist = layout.big_dist(s.qt_distance)
    text(p, cols[1][0], r.top() + 86, dist or "—", 48 if dist else 40, TEXT if dist else DIM, "l")
    eta = layout.eta_text(s.qt_eta)
    note = None
    if eta is None and s.qt_trip_estimate is not None:     # before the jump: its length
        secs, n = s.qt_trip_estimate
        eta, note = "≈" + layout.eta_text(secs), f"trip · from {n} jumps"
    elif eta is not None and s.qt_eta_learned:
        note = f"from {s.qt_eta_learned} jumps"
    text(p, cols[2][0], r.top() + 86, eta or "—", 48 if eta else 40, TEXT if eta else DIM, "l")
    if note:
        text(p, cols[2][0], r.top() + 124, note, 20, MUTED, "l", bold=False)
    fuel = s.qt_fuel
    if fuel is None:
        text(p, cols[3][0], r.top() + 86, "—", 40, DIM, "l")
    else:
        ratio, live = fuel
        fc = ALERT if ratio < 0.10 else WARN if ratio < 0.25 else ON
        dr = 46
        cx, cy = cols[3][0] + dr, r.top() + 98
        draw_dial(p, cx, cy, dr, ratio, fc if live else MUTED, low_zones(0.25, 0.10))
        w = text(p, cx + dr + 22, r.top() + 86, f"{ratio * 100:.0f}%", 48,
                 fc if live else MUTED, "l")
        if not live:
            text(p, cx + dr + 22, r.top() + 124, "last reading", 20, MUTED, "l", bold=False)
    # the jump (or the current step) as a bar under destination .. arrival
    prog = layout.qt_state_bar(s)
    if ph == "TRAVELING":
        prog = s.qt_progress if s.qt_progress is not None else (view and view.jump_progress)
    if prog is not None and ph not in (None, "OFF", "IDLE"):
        x0, x1 = cols[0][0], cols[3][0] - 60
        p.setPen(Qt.NoPen)
        p.setBrush(DIM)
        p.drawRoundedRect(QRectF(x0, r.top() + 124, x1 - x0, 12), 6, 6)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x0, r.top() + 124, max(12, (x1 - x0) * min(1, prog)), 12), 6, 6)


# ---- on foot: UEX market board and ticker tape -------------------------------
UP = QColor("#3fb950")


def money(v):
    return f"{v:,.0f}"


def short_money(v):
    """2,812,000 -> '2.81M', 624,128 -> '624k'."""
    if abs(v) >= 1e9:
        return f"{v / 1e9:.2f}B"
    if abs(v) >= 1e6:
        return f"{v / 1e6:.2f}M"
    if abs(v) >= 1e4:
        return f"{v / 1e3:.0f}k"
    return money(v)


HEADER_H = 124
HEADER_LEFT = 640          # place and wallet; the fleet buttons take the rest
SHIP_W = 300               # widest a fleet button gets


def draw_ship_button(p, r, f):
    """One fleet ship: its name and hold; what its best run here costs (red)
    and pays (green)."""
    sel = f.selected
    p.setPen(QPen(ACCENT if sel else EDGE, 4 if sel else 2))
    p.setBrush(QColor("#16324a") if sel else QColor("#0d1319"))
    p.drawRoundedRect(r, 14, 14)
    x0, x1 = r.left() + 16, r.right() - 16
    b = f.best
    hold = f"{f.scu:,} SCU" if f.scu else "hold ?"
    p.setFont(font(16, False))
    hw = p.fontMetrics().horizontalAdvance(hold)
    text(p, x1, r.top() + 30, hold, 16, MUTED, "r", bold=False)
    room = x1 - x0 - hw - 14
    name = f.name.upper()
    px = 24
    while px > 16:
        p.setFont(font(px))
        if p.fontMetrics().horizontalAdvance(name) <= room:
            break
        px -= 2
    while len(name) > 4 and p.fontMetrics().horizontalAdvance(name) > room:
        name = name[:-2].rstrip() + "…"
    text(p, x0, r.top() + 28, name, px, TEXT if sel else MUTED, "l")
    if b is None:
        text(p, x0, r.top() + 72, "—", 30, DIM, "l")
        why = "no dock" if f.dock_only and f.scu else ("no runs" if f.scu else "")
        text(p, x1, r.top() + 74, why, 18, DIM, "r", bold=False)
        return
    gain, cost = f"+{short_money(b.profit)}", f"-{short_money(b.cost)}"
    k = 1.0                                      # both shrink till they clear
    while k > 0.5 and led_width(gain, 32 * k) + led_width(cost, 24 * k) + 14 > x1 - x0:
        k -= 0.05
    led_text(p, x1, r.top() + 72, gain, 32 * k, UP, "r")
    led_text(p, x0, r.top() + 74, cost, 24 * k, DOWN, "l")


MORE_W = 76                # a "more ships this way" arrow, beside the fleet buttons


def more_arrow(p, cx, cy, d, n):
    """A chevron pointing d (-1 left, 1 right) over how many ships are off that
    way (drag the row, or touch this, to see them)."""
    w, h = 12, 20
    path = QPainterPath()
    path.moveTo(cx - d * w, cy - 14 - h)
    path.lineTo(cx + d * w, cy - 14)
    path.lineTo(cx - d * w, cy - 14 + h)
    p.setPen(QPen(ACCENT, 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    text(p, cx, cy + 24, f"+{n}", 18, MUTED)


def draw_header(p, r, s, market, view=None):
    panel(p, r)
    loc = s.location
    where = "SEATED" if s.in_vehicle else {"EVA": "EVA"}.get(s.locomotion, "ON FOOT")
    w = chip(p, r.left() + 26, r.top() + 14, where, INFO, h=52, px=26)
    place = (market and market.place) or (loc[-1] if loc else "location unknown")
    x = r.left() + 26 + w + 22
    room = r.left() + HEADER_LEFT - x
    px = 46
    while px > 26 and led_width(place.upper(), px) > room:
        px -= 2
    led_text(p, x, r.top() + 40, led_elide(place.upper(), px, room), px,
             TEXT if loc else MUTED, "l")
    bits = []
    if market and market.wallet:
        bits.append(("WALLET", f"{money(market.wallet)} aUEC"))
    if s.health is not None:
        bits.append(("HEALTH", f"{s.health * 100:.0f}%"))
    x = r.left() + 30
    room = r.left() + HEADER_LEFT - 20 - x       # clear of the fleet buttons
    k = 1.0
    while k > 0.6:                               # all of them, smaller if need be
        p.setFont(font(round(20 * k)))
        need = sum(p.fontMetrics().horizontalAdvance(label) + 10 + led_width(val, 28 * k)
                   for label, val in bits) + 34 * k * max(0, len(bits) - 1)
        if need <= room:
            break
        k -= 0.05
    for label, val in bits:
        x += text(p, x, r.top() + 96, label, round(20 * k), MUTED, "l") + 10
        x += led_text(p, x, r.top() + 96, val, 28 * k, TEXT, "l") + 34 * k
    if market is None:
        return
    left, right = r.left() + HEADER_LEFT, r.right() - 14
    if not market.fleet:
        hold = f"{market.capacity:,} SCU" if market.capacity else "? (profit per SCU)"
        ship = f" · {market.ship.replace('_', ' ')}" if market.ship else ""
        text(p, right - 16, r.top() + 44, f"HOLD {hold}{ship}", 30, TEXT, "r")
        text(p, right - 16, r.top() + 92, "Pick your cargo ships in StarEdge's options "
             "to compare them here", 20, MUTED, "r", bold=False)
        return
    gap = 12
    sel = next((i for i, f in enumerate(market.fleet) if f.selected), None)
    total = len(market.fleet)
    scroll = edgectl.fleet_window(total, sel)
    n = min(edgectl.FLEET_SHOWN, total)
    more_l = math.ceil(scroll - 0.01)
    more_r = total - n - math.floor(scroll + 0.01)
    arrow = MORE_W if total > n else 0            # room for the "more" arrows
    bw = min(SHIP_W, (right - left - 2 * arrow - gap * (n - 1)) / n)
    x = right - arrow - n * bw - (n - 1) * gap
    cy = r.top() + r.height() / 2
    if more_l:
        more_arrow(p, x - arrow / 2, cy, -1, more_l)
    if more_r:
        more_arrow(p, right - arrow / 2, cy, 1, more_r)
    row = QRectF(x, r.top() + 12, n * bw + (n - 1) * gap, r.height() - 24)
    if view is not None and total > n:
        view.fleet_row = row, bw + gap
        if more_l:
            view.hits.append((QRectF(x - arrow, row.top(), arrow, row.height()),
                              lambda: edgectl.scroll_fleet(-1)))
        if more_r:
            view.hits.append((QRectF(right - arrow, row.top(), arrow, row.height()),
                              lambda: edgectl.scroll_fleet(1)))
    p.save()
    p.setClipRect(row.adjusted(-2, -2, 2, 2), Qt.IntersectClip)
    for i, f in enumerate(market.fleet):
        br = QRectF(x + (i - scroll) * (bw + gap), row.top(), bw, row.height())
        seen = br.intersected(row)
        if seen.width() < 1:
            continue
        draw_ship_button(p, br, f)
        if view is not None:
            view.hits.append((seen, lambda ship=f.ship: view.choose_ship(ship)))
    p.restore()


ROW_H = 60
ROWS = 5


def board_frame(p, r, title, market, right_note=None):
    panel(p, r)
    nw = 0
    if right_note:
        nw = text(p, r.right() - 28, r.top() + 34, right_note, 20, MUTED, "r", bold=False)
    title = led_elide(title, 30, r.width() - 56 - nw - 20)
    led_text(p, r.left() + 28, r.top() + 34, title, 30, ACCENT, "l")
    p.setPen(QPen(EDGE, 2))
    p.drawLine(QPointF(r.left() + 24, r.top() + 64), QPointF(r.right() - 24, r.top() + 64))


def row_y(r, i):
    """Top of row i (two lines: quote, then details)."""
    return r.top() + 100 + i * ROW_H


def stripe(p, r, i):
    if i % 2:
        p.fillRect(QRectF(r.left() + 12, row_y(r, i) - 4, r.width() - 24, ROW_H),
                   QColor(255, 255, 255, 8))


def symbol(p, x, y, run):
    """Ticker symbol over the commodity's name."""
    text(p, x, y + 20, run.code, 34, ACCENT, "l", mono=True)
    name = run.commodity if len(run.commodity) <= 18 else run.commodity[:17] + "…"
    text(p, x, y + 48, name, 18, MUTED, "l", bold=False)


def trip_text(run):
    where = run.destination
    if run.system and f"({run.system})" not in where:
        where += f" ({run.system})"
    trip = "local" if not run.gm else gm_text(run.gm)
    return where, f"{trip} · {run.minutes:.0f} min"


def load_text(run):
    if run.scu is None:       # the header says the hold is unknown
        return ""
    tag = "" if run.limit == "hold" else f" ({run.limit})"
    return f"{run.scu:,} SCU{tag}"


def profit_text(run):
    return f"+{money(run.profit)}" + ("/SCU" if run.scu is None else "")


def runs_title(market):
    if not market.capacity:
        return "FROM HERE · PER SCU"
    name = market.ship.replace("_", " ") if market.ship else "HOLD"
    for f in market.fleet:
        if f.ship == market.ship:
            name = f.name
    how = "" if market.chosen else " · LAST FLOWN"
    dock = " · LOADING DOCKS" if market.dock_only else ""
    return f"FROM HERE · {name.upper()} {market.capacity:,} SCU{how}{dock}"


DOWN = QColor("#f85149")    # money you pay out (the investment)
PRICE_PX = 34               # buy -> sell per SCU
SYM_W = 170                 # the symbol column
COST_RIGHT = 200            # right edge of the INVEST column, from the board's right


def fit_text(p, x, cy, s, px, max_w, color, min_px=40, two_line_px=28):
    """Left-aligned s centred on cy, as large as fits in max_w: shrinks to
    min_px, then goes over two lines (split at the word that balances them
    best, each line down to two_line_px), and only then cuts with an
    ellipsis."""
    def width(t, size):
        p.setFont(font(size))
        return p.fontMetrics().horizontalAdvance(t)
    size = px
    while size > min_px and width(s, size) > max_w:
        size -= 2
    if width(s, size) <= max_w:
        text(p, x, cy, s, size, color, "l")
        return
    words = s.split()
    if len(words) > 1:
        splits = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
        a, b = min(splits, key=lambda ab: max(width(ab[0], px), width(ab[1], px)))
        size = min(px, int(min_px * 0.85))
        while size > two_line_px and max(width(a, size), width(b, size)) > max_w:
            size -= 2
        gap = size * 0.58
        text(p, x, cy - gap, elide(p, a, size, max_w, True), size, color, "l")
        text(p, x, cy + gap, elide(p, b, size, max_w, True), size, color, "l")
        return
    text(p, x, cy, elide(p, s, size, max_w, True), size, color, "l")


def elide(p, s, px, max_w, bold=False):
    """s, cut with an ellipsis to fit max_w at px."""
    p.setFont(font(px, bold))
    fm = p.fontMetrics()
    if fm.horizontalAdvance(s) <= max_w:
        return s
    while len(s) > 2 and fm.horizontalAdvance(s + "…") > max_w:
        s = s[:-1]
    return s.rstrip(" ·→") + "…"


def scroll_text(p, x, cy, s, px, max_w, color, bold=False):
    """Plain left-aligned text in max_w; when it's too long it rests at its
    start, then scrolls left round and round (a gap, then the start again)
    so the whole of it gets read. Needs the page redrawing (the market page
    is: its ticker scrolls)."""
    p.setFont(font(px, bold))
    fm = p.fontMetrics()
    w = fm.horizontalAdvance(s)
    if w <= max_w:
        text(p, x, cy, s, px, color, "l", bold=bold)
        return
    loop = w + fm.horizontalAdvance(SCROLL_GAP)
    t = time.monotonic() % (SCROLL_HOLD_S + loop / SCROLL_PX_S)
    off = max(0.0, t - SCROLL_HOLD_S) * SCROLL_PX_S
    h = fm.height()
    p.save()
    p.setClipRect(QRectF(x, cy - h, max_w, h * 2))
    text(p, x - off, cy, s, px, color, "l", bold=bold)
    text(p, x - off + loop, cy, s, px, color, "l", bold=bold)
    p.restore()


def size_to_fit(p, s, px, max_w, min_px, led=False, bold=True):
    """The largest size from px down to min_px (in steps of 1) at which s is
    no wider than max_w, LED dots or the plain font."""
    def width(size):
        if led:
            return led_width(s, size)
        p.setFont(font(size, bold))
        return p.fontMetrics().horizontalAdvance(s)
    while px > min_px and width(px) > max_w:
        px -= 1
    return px


def note_text(p, x, y, s, px, max_w, color, align="r", min_px=13):
    """A small plain note no wider than max_w: smaller first, then cut."""
    size = size_to_fit(p, s, px, max_w, min_px, bold=False)
    text(p, x, y, elide(p, s, size, max_w), size, color, align, bold=False)


def column_heads(p, r, price_head):
    """Small headings over the columns, on a line of their own."""
    y = r.top() + 82
    text(p, r.left() + 28 + SYM_W, y, price_head, 17, MUTED, "l")
    text(p, r.right() - COST_RIGHT, y, "INVEST", 17, DOWN, "r")
    text(p, r.right() - 28, y, "PROFIT", 17, UP, "r")


def board_row(p, r, i, run, line1, line2, note_left=None, note_right=None):
    """One quote: symbol and name; a price line and a detail line; red
    investment then green profit (what you pay, what you clear)."""
    y = row_y(r, i)
    stripe(p, r, i)
    x0 = r.left() + 28
    led_text(p, x0, y + 20, run.code, size_to_fit(p, run.code, 32, SYM_W - 14, 18, led=True),
             ACCENT, "l")
    text(p, x0, y + 48, elide(p, run.commodity, 16, SYM_W - 14), 16, MUTED, "l", bold=False)
    x = x0 + SYM_W
    cost_l = r.right() - COST_RIGHT - 165     # where the money columns start
    room = cost_l - x - 10
    need = sum(led_width(s, px) for s, px, _c in line1)
    k = min(1.0, room / need) if need else 1.0     # long prices shrink to fit
    xx = x
    for s, px, c in line1:
        xx += led_text(p, xx, y + 20, s, px * k, c, "l")
    scroll_text(p, x, y + 50, line2, 18, cost_l - x - 10, MUTED)
    # each money column keeps to its own width, so nothing runs into the next
    cost_w = r.right() - COST_RIGHT - cost_l - 10
    profit_w = COST_RIGHT - 28 - 30
    cost = f"-{short_money(run.cost)}"          # "per SCU" goes on the line under,
    profit = f"+{short_money(run.profit)}"      # not after the figures
    if run.scu is None and not note_left:
        note_left = "per SCU"
    led_text(p, r.right() - COST_RIGHT, y + 20, cost,
             size_to_fit(p, cost, 28, cost_w, 14, led=True), DOWN, "r")
    led_text(p, r.right() - 28, y + 20, profit,
             size_to_fit(p, profit, 32, profit_w, 16, led=True), UP, "r")
    if note_left:
        note_text(p, r.right() - COST_RIGHT, y + 50, note_left, 17, cost_w,
                  MUTED if run.limit in ("hold", "per SCU") else WARN)
    if note_right:
        note_text(p, r.right() - 28, y + 50, note_right, 17, profit_w, MUTED)


_PLACE_FILLER = re.compile(r"\s*\((Stanton|Pyro|Nyx)\)|\s+(Service Station|Station|Research Outpost"
                           r"|Mining Facility|Mining Area|Refueling|Salvage Center)\b", re.I)


def short_place(name):
    """'Starlight Service Station' -> 'Starlight', 'Stanton Gateway (Pyro)' ->
    'Stanton Gateway': room for both ends of a run on one line."""
    return _PLACE_FILLER.sub("", name or "").strip() or (name or "")


def per_hour_text(run):
    ph = run.per_hour
    return f"{short_money(ph)}/h" if ph else None


def prices_line(run):
    return [(f"{money(run.buy)} → {money(run.sell)}", PRICE_PX, TEXT)]


def draw_runs(p, r, market):
    board_frame(p, r, runs_title(market), market)
    if not market.runs:
        text(p, r.center().x(), r.center().y() + 30, market.status or "—", 30, MUTED, bold=False)
        return
    column_heads(p, r, "BUY → SELL / SCU")
    for i, run in enumerate(market.runs[:ROWS - bool(market.stops)]):
        where, trip = trip_text(run)
        board_row(p, r, i, run, prices_line(run), f"▲{run.margin:.0f}% · {where} · {trip}",
                  load_text(run), per_hour_text(run))


def draw_system(p, r, market):
    age = None
    if market.fetched:
        age = f"UEX · {max(0, (time.time() - market.fetched) / 60):.0f} min ago"
    title = f"BEST IN {market.system.upper()}" if market.system else "BEST IN SYSTEM"
    board_frame(p, r, title, market, age)
    if not market.system_runs:
        msg = "" if market.status else (
            "Asking UEX…" if market.system else "System unknown")
        text(p, r.center().x(), r.center().y() + 30, msg, 30, MUTED, bold=False)
        return
    column_heads(p, r, "BUY → SELL / SCU")
    for i, run in enumerate(market.system_runs[:ROWS - bool(market.stops)]):
        mins = f"{run.minutes:.0f} min"
        trip = f"{gm_text(run.gm)} · {mins}" if run.gm else mins
        board_row(p, r, i, run, prices_line(run),
                  f"{short_place(run.origin)} → {short_place(run.destination)}",
                  load_text(run), trip)


def draw_bargains(p, r, market):
    board_frame(p, r, "LOCAL BARGAINS", market, "cheap here, best yield")
    if not market.bargains:
        msg = "Nothing here sells for more elsewhere" if market.runs else ""
        text(p, r.center().x(), r.center().y() + 30, msg, 28, MUTED, bold=False)
        return
    column_heads(p, r, "PRICE HERE / SCU")
    for i, b in enumerate(market.bargains[:ROWS - bool(market.stops)]):
        run = b.run
        where, trip = trip_text(run)
        board_row(p, r, i, run,
                  [(money(run.buy), PRICE_PX, TEXT), (f" ▲{b.yield_pct:.0f}%", 28, UP)],
                  f"→ {where} {money(run.sell)} · {trip}",
                  load_text(run), per_hour_text(run))


def draw_tape(p, r, market, offset):
    """A ticker tape: every run, scrolling right to left, round and round."""
    p.setPen(QPen(EDGE, 2))
    p.setBrush(QColor("#06090d"))
    p.drawRoundedRect(r, 12, 12)
    if not market.tape:
        text(p, r.center().x(), r.center().y(), market.status or "", 30, DIM, bold=False)
        return
    items = []
    for run in market.tape:
        items.append([(run.code, ACCENT), (f" {money(run.sell)} ", TEXT),
                      (f"▲{run.margin:.1f}%", UP),
                      (f"  {run.destination}  ", MUTED), (profit_text(run), UP),
                      ("   ◆   ", DIM)])
    px = 46
    widths = [sum(led_width(t.upper(), px) + pitch_gap(px) for t, _ in it) for it in items]
    total = sum(widths)
    p.save()
    p.setClipRect(r.adjusted(4, 2, -4, -2))
    x = r.left() - (offset % total)
    y = r.center().y()
    while x < r.right():
        for it, w in zip(items, widths):
            if x + w > r.left() and x < r.right():
                xx = x
                for t, c in it:
                    xx += led_text(p, xx, y, t.upper(), px, c, "l") + pitch_gap(px)
            x += w
    p.restore()
    fade_ends(p, r, 120, QColor("#06090d"))


def pitch_gap(px):
    """The dot gap between two LED strings set side by side."""
    from .ledfont import pitch
    return pitch(px)


def draw_docks(p, r, market):
    """Your contracts' stops, and whether a Hull C can load and unload there."""
    p.setPen(QPen(EDGE, 2))
    p.setBrush(QColor("#0d1319"))
    p.drawRoundedRect(r, 12, 12)
    no, unsure = [sum(d is v for _, d in market.stops) for v in (False, None)]
    name = market.big.upper()
    verdict, col = ((f"{name} CAN'T USE {no} STOP{'S' if no > 1 else ''}", DOWN) if no else
                    (f"{name}: {unsure} STOP{'S' if unsure > 1 else ''} UNKNOWN", WARN) if unsure else
                    (f"{name} CAN LOAD AT EVERY STOP", UP))
    y, x = r.center().y() + 1, r.left() + 24
    x += text(p, x, y, "YOUR CONTRACTS", 22, MUTED, "l") + 24
    x += text(p, x, y, verdict, 26, col, "l") + 40
    marks = {True: ("✓", UP, ""), False: ("✕", DOWN, " · no loading dock"), None: ("?", WARN, " · not known")}
    items = [(f"{marks[d][0]} {place}{marks[d][2]}", marks[d][1]) for place, d in
             sorted(market.stops, key=lambda s: (s[1] is True, s[1] is None))]      # the trouble first
    px, gap = 26, 36
    while px > 16:
        p.setFont(font(px))
        if sum(p.fontMetrics().horizontalAdvance(t) + gap for t, _ in items) <= r.right() - x:
            break
        px -= 1
    for i, (t, c) in enumerate(items):
        p.setFont(font(px))
        if x + p.fontMetrics().horizontalAdvance(t) > r.right() - (70 if i < len(items) - 1 else 12):
            text(p, x, y, f"+{len(items) - i}", px, MUTED, "l")
            break
        x += text(p, x, y, t, px, c, "l") + gap


def draw_market(p, view):
    s, market = view.s, view.market
    m, gap = 24, 18
    top, bh = m + HEADER_H + gap, H - 2 * m - HEADER_H - 102 - 2 * gap
    if market.stops:                        # your contracts, in the place of a row
        docks = QRectF(m, top, W - 2 * m, ROW_H - gap + 8)
        draw_docks(p, docks, market)
        top, bh = top + ROW_H + 8, bh - ROW_H - 8
    bw = (W - 2 * m - 2 * gap) / 3          # here | the system | bargains here
    head = QRectF(m, m, W - 2 * m, HEADER_H)
    boards = [QRectF(m + i * (bw + gap), top, bw, bh) for i in range(3)]
    tape = QRectF(m, H - m - 102, W - 2 * m, 102)
    draw_header(p, head, s, market, view)
    draw_runs(p, boards[0], market)
    draw_system(p, boards[1], market)
    draw_bargains(p, boards[2], market)
    draw_tape(p, tape, market, view.ticker_x)
    # each board is a backlit screen, screwed to the panel round it
    for r in (head, *boards):
        mark_screen(p, view, r)
    mark_screen(p, view, tape, 12)
    PANELS.append(tape)             # screwed down like the panels


def draw_idle(p, view):
    s = view.s
    cx, cy = W / 2, H / 2
    p.setPen(QPen(EDGE, 2))
    p.setBrush(PANEL)
    p.drawRoundedRect(QRectF(24, 24, W - 48, H - 48), 18, 18)
    if s is None or not s.live:
        status = s.status if s is not None else "starting"
        text(p, cx, cy - 50, "WAITING FOR STAR CITIZEN", 64, MUTED)
        text(p, cx, cy + 40, f"telemetry: {status}", 36, DIM, bold=False)
        if view.rail != "off":
            text(p, cx, cy + 110, "touch a page to look at it without the game", 30, DIM, bold=False)
        return
    if s.menu_open:
        text(p, cx, cy, "LOADING" if s.game_state == "LOADING" else "MAIN MENU", 64, MUTED)
        return
    if view.market is not None:
        draw_market(p, view)
        return
    loc = s.location
    text(p, cx, cy - 60, {"EVA": "EVA"}.get(s.locomotion, "ON FOOT"), 72, TEXT)
    if loc:
        text(p, cx, cy + 30, " · ".join(loc[-3:]), 40, MUTED, bold=False)
    hp, o2 = s.health, s.oxygen
    vitals = []
    if hp is not None:
        vitals.append(f"HEALTH {hp * 100:.0f}%")
    if o2 is not None and o2 < 0.999:
        vitals.append(f"O₂ {o2 * 100:.0f}%")
    if vitals:
        text(p, cx, cy + 110, "    ".join(vitals), 36, MUTED)


def to_design(w, h, x, y):
    """Window coordinates -> the 2560x720 design coordinates paint() uses."""
    k = min(w / W, h / H)
    return (x - (w - W * k) / 2) / k, (y - (h - H * k) / 2) / k


def paint(p, w, h, view):
    """Draw the whole screen for view into a w x h device: the page, the
    screws holding its panels, then the hit flash over everything."""
    PANELS.clear()
    draw_page(p, w, h, view)
    fasteners(p, PANELS, FASTEN_D)
    inner = rail_transform(view.rail)
    if inner is not None:                # back out of the page, beside it
        p.setTransform(inner.inverted()[0], True)
        view.hits = [(inner.mapRect(r), act) for r, act in view.hits]
        if view.fleet_row is not None:
            row, step = view.fleet_row
            view.fleet_row = inner.mapRect(row), step * inner.m11()
        draw_rail(p, view)
    k = view.hit_flash
    draw_hit(p, k, k > 0 and view.hit_shielded)
    draw_toast(p, edgectl.current_toast())


def rail_transform(side):
    """Where the page goes with the touch buttons beside it (a little smaller,
    the same shape), or None without them."""
    if side not in ("left", "right"):
        return None
    k = (W - RAIL_W) / W
    return QTransform(k, 0, 0, k, RAIL_W if side == "left" else 0, (H - H * k) / 2)


def draw_rail(p, view):
    """The touch buttons: where you are (ON FOOT, or the ship you're in; without
    the game, touch it for the other set), the four pages for that, and
    HUD."""
    s = view.s
    if s is None:
        return
    m, gap, hh = 24, 12, 84
    x = m if view.rail == "left" else W - RAIL_W
    bw = RAIL_W - m
    sd = edgectl.side(s)
    r = QRectF(x, m, bw, hh)
    if sd == "off":
        panel(p, r)
        top, name, col = "GAME OFF", "SHIP ⇄" if edgectl.off_side == "seat" else "ON FOOT ⇄", TEXT
        view.hits.append((r, lambda: edgectl.flip_side(view.s)))
    else:                                    # a plain label: nothing to touch
        seat = sd == "seat"
        top, col = ("IN SHIP", ON) if seat else ("YOU ARE", INFO)
        name = view.ship_name(s.ship_class or "SHIP").upper() if seat else "ON FOOT"
    text(p, r.center().x(), r.top() + 22, top, 18, MUTED)
    text(p, r.center().x(), r.top() + 54, elide(p, name, fit(p, name, 32, bw - 16, 20), bw - 16, True),
         fit(p, name, 32, bw - 16, 20), col)
    modes = edgectl.modes(s)
    now = view.mode
    y = m + hh + gap
    bh = (H - m - y - len(modes) * gap) / (len(modes) + 1)

    def button(label, sub, lit, action):
        nonlocal y
        r = QRectF(x, y, bw, bh)
        panel(p, r, QColor("#16304d") if lit else PANEL, ACCENT if lit else EDGE)
        text(p, r.center().x(), r.center().y() - 14, label, fit(p, label, 36, bw - 24, 20),
             TEXT if lit else MUTED)
        text(p, r.center().x(), r.center().y() + 26, sub, fit(p, sub, 20, bw - 20, 14),
             ACCENT if lit else MUTED, bold=False)
        view.hits.append((r, action))
        y += bh + gap
    for mode in modes + edgectl.EXTRA_MODES:
        button(edgectl.MODE_NAMES[mode], edgectl.MODE_SUBS.get(mode, ""), mode == now,
               lambda mode=mode: edgectl.show(view.s, mode))


def gauges_mod():
    from . import gauges                 # it needs this module's drawing
    return gauges


def draw_page(p, w, h, view):
    """The page for view (True: one of edge_pages.PAGES)."""
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.fillRect(QRectF(0, 0, w, h), BG)
    view.hits = []
    view.fleet_row = None
    view.screens = []
    k = min(w / W, h / H)
    p.translate((w - W * k) / 2, (h - H * k) / 2)
    p.scale(k, k)
    inner = rail_transform(view.rail)
    if inner is not None:
        p.setTransform(inner, True)
    if view.market is not None:          # MARKET picked by hotkey (or on foot by default)
        draw_market(p, view)
        return False
    from . import edge_pages
    page = edge_pages.PAGES.get(view.mode)
    if view.mode in edgectl.EXTRA_MODES:
        from . import hud_pages
        page = hud_pages.draw_hud
    if page is not None and view.s is not None:
        page(p, view)
        return True
    if not view.flying and view.mode != "flight":      # flight without the game: blank dials
        draw_idle(p, view)
        return False
    m, gap = 24, 20
    strip = QRectF(m, m, W - 2 * m, STRIP_H)
    s = view.s
    if theme.current() == theme.GAUGES:                # the whole page; the jump over it in space
        r = QRectF(m, m, W - 2 * m, H - 2 * m)
        if (view.heading.v is None or s.qt_active) and has_quantum(s):
            draw_quantum(p, strip, s, view)
            r.setTop(m + STRIP_H + gap)
        gauges_mod().draw_flight(p, r, view)
        return False
    if (view.heading.v is None or s.qt_active) and has_quantum(s):
        draw_quantum(p, strip, s, view)       # no compass in space: the jump instead
    else:
        draw_compass(p, strip, view.heading.v)
    top = m + STRIP_H + gap
    ph = H - top - m
    draw_speed(p, QRectF(m, top, SPEED_SIDE, ph), view)
    draw_altitude(p, QRectF(W - m - ALT_SIDE, top, ALT_SIDE, ph), view)
    cl = m + SPEED_SIDE + gap
    draw_centre(p, QRectF(cl, top, W - m - ALT_SIDE - gap - cl, ph), view)
    return False


def draw_hit(p, k, shielded=False):
    """Shields or hull hit: the whole screen flashes semi-transparent, blue
    when the shields took it and red when they're down (hit_shielded), with a
    big HIT across it. k: 0..1 strength."""
    if k <= 0:
        return
    p.fillRect(QRectF(0, 0, W, H), QColor(*((30, 110, 240) if shielded else (229, 40, 40)), int(120 * k)))
    p.setPen(QPen(QColor(*((80, 160, 255) if shielded else (255, 60, 60)), int(255 * k)), 10))
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(5, 5, W - 10, H - 10))
    text(p, W / 2, H / 2, "HIT", 420, QColor(255, 255, 255, int(235 * k)))


TOAST_COLORS = {"info": INFO, "on": ON, "off": MUTED, "warn": WARN, "alert": ALERT}


def draw_toast(p, toast):
    """What a hotkey just did, on a panel across the bottom middle of the
    screen (edgectl.flash), fading out at the end."""
    if toast is None:
        return
    title, detail, level, left = toast
    a = min(1.0, left / 0.3)
    color = QColor(TOAST_COLORS.get(level, INFO))
    w, h = 1180, 112
    r = QRectF((W - w) / 2, H - h - 40, w, h)
    p.save()
    p.setOpacity(a)
    p.setPen(QPen(color, 4))
    p.setBrush(QColor(8, 12, 18, 236))
    p.drawRoundedRect(r, 18, 18)
    p.fillRect(QRectF(r.left() + 2, r.top() + 2, 18, h - 4), color)
    cx = r.center().x() + 10
    if detail:
        text(p, cx, r.top() + 40, title, fit(p, title, 48, w - 80, 24), TEXT)
        text(p, cx, r.top() + 84, detail, fit(p, detail, 30, w - 80, 16), MUTED, bold=False)
    else:
        text(p, cx, r.center().y(), title, fit(p, title, 56, w - 80, 24), TEXT)
    p.restore()


_tables = {}


def _gray_lut(gray, table):
    """gray (Grayscale8) looked up through table (256 ARGB), as RGB32."""
    ind = QImage(gray.constBits(), gray.width(), gray.height(), gray.bytesPerLine(),
                 QImage.Format_Indexed8)
    ind.setColorTable(table)
    return ind.convertToFormat(QImage.Format_RGB32)


def night_image(img, color):
    """img lit for the night (night.py): by each pixel's brightness, the
    dark panel dimmed and washed with the night colour, the lit parts kept in
    their own colours; then a soft glow round what's lit."""
    w, h = img.width(), img.height()
    if color not in _tables:
        _tables[color] = (
            [0xFF000000 | v << 16 | v << 8 | v for v in night.dim_table()],
            [0xFF000000 | r << 16 | g << 8 | b for r, g, b in night.wash_table(color)])
    dim, wash = _tables[color]
    gray = img.convertToFormat(QImage.Format_Grayscale8)
    out = img.convertToFormat(QImage.Format_RGB32)
    p = QPainter(out)
    p.setCompositionMode(QPainter.CompositionMode_Multiply)
    p.drawImage(0, 0, _gray_lut(gray, dim))
    p.setCompositionMode(QPainter.CompositionMode_Screen)
    p.drawImage(0, 0, _gray_lut(gray, wash))
    p.end()
    small = out.scaled(max(1, w // 12), max(1, h // 12), Qt.IgnoreAspectRatio,
                       Qt.SmoothTransformation)
    p = QPainter(out)
    p.setRenderHint(QPainter.SmoothPixmapTransform)      # a soft glow, not blocks
    p.setCompositionMode(QPainter.CompositionMode_Plus)
    p.setOpacity(night.GLOW)
    p.drawImage(QRectF(0, 0, w, h), small)
    p.end()
    return out


def panel_lamps(img, color):
    """Night: flood lamps along the top edge (night.PANEL_LAMPS of them)
    lighting the panel in the night colour, brightest just under each and
    falling off down the screen and towards the gaps between them."""
    w, h = img.width(), img.height()
    n = night.PANEL_LAMPS
    if not n:
        return
    p = QPainter(img)
    p.setCompositionMode(QPainter.CompositionMode_Screen)    # light only adds
    p.setPen(Qt.NoPen)
    reach = h * night.LAMP_REACH
    for i in range(n):
        c = QPointF(w * (2 * i + 1) / (2 * n), -h * 0.04)
        rg = QRadialGradient(c, reach)
        lamp = QColor(color)
        for at, a in ((0, 1.0), (0.12, 0.7), (0.35, 0.3), (0.7, 0.08), (1, 0)):
            lamp.setAlpha(round(255 * night.LAMP * a))
            rg.setColorAt(at, QColor(lamp))
        p.setBrush(QBrush(rg))
        p.drawRect(QRectF(c.x() - reach, 0, reach * 2, reach))
    p.end()


def render(view, w=W, h=H, tint=None):
    """The screen as an image; tint: lit for the night in that colour (None:
    as drawn)."""
    NIGHT["lit"] = tint
    img = QImage(w, h, QImage.Format_RGB32)
    p = QPainter(img)
    paint(p, w, h, view)
    p.end()
    NIGHT["lit"] = None
    if not tint:
        return img
    out = night_image(img, tint)
    panel_lamps(out, tint)
    if view.screens:                # backlit screens: only part of the night lighting
        p = QPainter(out)
        p.setOpacity(1 - SCREEN_NIGHT)
        keep = QPainterPath()
        for path in view.screens:
            keep = keep.united(path)
        p.setClipPath(keep)
        p.drawImage(0, 0, img)
        p.end()
    return out


# ---- window -------------------------------------------------------------------
def find_screen(app, name=None):
    """The Xeneon Edge (or the screen called name, e.g. 'DP-5'), or None."""
    screens = app.screens()
    if name:
        for sc in screens:
            if sc.name() == name or name.lower() in (sc.model() or "").lower():
                return sc
        return None
    return monitors.find_edge(screens)


class EdgeWindow(QWidget):
    """The Edge's pages on screen. With a bar.Placement: full screen on the
    Edge, or a bar on another monitor (turned, docked, the rest blacked out
    or left to the desktop), never taking focus. Without one (`windowed`):
    an ordinary window of the Edge's shape."""

    def __init__(self, state, placement=None, uex=None, catalog=None, items=None,
                 windowed=False, screen=None, rail="off"):
        self.pl = placement
        self.touched = None                # called after a touch (stacking.py)
        self.notice = ""                   # what's wrong with its place, for the Status tab
        self.fixes = PLACE_FIXES
        windowed = windowed or placement is None
        flags = (Qt.Window if windowed else
                 Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowStaysOnTopHint)
        if placement is not None and placement.background == "desktop" and not placement.edge:
            flags |= Qt.Tool                # a panel: no taskbar entry
        super().__init__(None, flags)
        self.state = state
        self.view = View(uex, catalog, items)
        self.view.rail = rail
        edgectl.active = True
        self.windowed = windowed
        self.setWindowTitle("StarEdge: Edge pages" if windowed else "StarEdge: Xeneon Edge")
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        if not windowed:
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.setFocusPolicy(Qt.NoFocus)
            if placement.edge:
                self.setCursor(Qt.BlankCursor)
        self.create()
        self.windowHandle().setScreen(placement.screen if placement else screen)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000 // IDLE_FPS)
        self.reserved = False
        if windowed:
            self.resize(W // 2, H // 2)
            from PySide6.QtGui import QGuiApplication
            winplace.restore(self, "edge", QGuiApplication.instance())
            self.show()
        elif placement.window == placement.screen.geometry():
            self.setGeometry(placement.window)
            self.showFullScreen()
            if hasattr(plat, "check_place"):
                self.placer = QTimer(self)
                self.placer.timeout.connect(self.check_place)
                self.placer.start(PLACE_MS)
                QTimer.singleShot(400, self, self.check_place)
        else:                       # a bar, the desktop kept round it
            self.setGeometry(placement.window)
            if hasattr(plat, "reserve_bar") and placement.reserves:
                try:      # before showing: window managers take panels as they map
                    self.reserved = plat.reserve_bar(self, placement.dock)
                except Exception as e:
                    log.warning("bar: can't reserve its strip of the screen: %s", e)
            self.show()

    def check_place(self):
        """Windows: whether the pages really fill their screen, in front.
        Another program's window there that stays on top too (iCUE's widgets)
        may come up later and cover them: come forward again, a few times,
        then only say so."""
        try:
            found = plat.check_place(self, self.pl.screen, fix=self.fixes > 0)
        except Exception as e:
            log.info("edge: can't check its place: %s", e)
            self.placer.stop()
            return
        if found:
            if self.fixes > 0:
                log.warning("edge: the pages were %s: %s", found, "put right" if self.fixes > 1 else
                            "put right a last time")
                self.fixes -= 1
                if self.touched is not None:
                    self.touched()         # StarEdge's own window stays above them
                return
        notice = f". But the pages are {found}" if found else ""
        if notice != self.notice:
            self.notice = notice
            log.info("edge: %s", notice[6:] if notice else "the pages are in front again")

    def tick(self):
        self.view.update(self.state.snapshot())
        want = 1000 // (FPS if self.view.animating else IDLE_FPS)
        if self.timer.interval() != want:
            self.timer.setInterval(want)
        self.update()

    def _bar(self):
        """(transform from the bar's own coordinates, length, thickness)."""
        if self.pl is None:
            return QTransform(), self.width(), self.height()
        return self.pl.transform(), int(round(self.pl.length)), int(round(self.pl.thickness))

    def paintEvent(self, _ev):
        tint = night.current()
        p = QPainter(self)
        if self.pl is not None and self.pl.background == "black":
            p.fillRect(self.rect(), Qt.black)
        tr, w, h = self._bar()
        p.setTransform(tr)
        if tint is None:
            paint(p, w, h, self.view)
        else:                       # drawn, then lit like a cockpit at night
            p.drawImage(0, 0, render(self.view, w, h, tint))
        p.end()

    def _at(self, ev):
        """Where an event is, in design coordinates."""
        return self._design(ev.position().x(), ev.position().y())

    def _design(self, x, y):
        _tr, w, h = self._bar()
        if self.pl is not None:
            x, y = self.pl.to_bar(x, y)
        return to_design(w, h, x, y)

    def mousePressEvent(self, ev):
        """A mouse click, or a touch that the system turns into one."""
        self._press(*self._at(ev))
        ev.accept()

    def _press(self, x, y):
        """Buttons on the board, or the start of a drag."""
        was = edgectl.mode(self.view.s)
        if 0 <= x <= W and 0 <= y <= H and self.view.press(x, y):
            self.tick()
        log.info("touch: at %d, %d on %s: %s -> %s", x, y, self.screen().name(), was, self.view.mode)

    def mouseMoveEvent(self, ev):
        self._drag(self._at(ev)[0])
        ev.accept()

    def _drag(self, x):
        if self.view.drag(x):
            self.update()

    def mouseReleaseEvent(self, ev):
        self._release()
        ev.accept()

    def _release(self):
        self.view.release()
        self.tick()
        if self.touched is not None:
            self.touched()

    def nativeEvent(self, kind, message):
        """Windows: touches are taken here. Left to the system, each would also
        move the mouse pointer to the Edge, and the game's view with it."""
        touch = None if self.windowed or not hasattr(plat, "touch_event") else plat.touch_event(message)
        if touch is None:
            return super().nativeEvent(kind, message)
        try:
            what, x, y = touch
            k = self.devicePixelRatioF()
            if what == "down":
                self._press(*self._design(x / k, y / k))
            elif what == "move":
                self._drag(self._design(x / k, y / k)[0])
            elif what == "up":
                self._release()
        except Exception:
            log.exception("touch: failed")
        return True, 0

    def closeEvent(self, ev):
        self.timer.stop()
        if self.windowed:
            winplace.track(self, "edge", closing=True)
        if self.reserved:
            try:
                plat.release_bar(self)
            except Exception:
                pass
            self.reserved = False
        super().closeEvent(ev)


class EdgeDisplay:
    """The Edge window on its own Qt application, run on the main thread."""

    def __init__(self, app, window):
        self.app, self.window = app, window

    def run(self, stop):
        """Show until stop is set (polled, so Python signal handlers still run)."""
        poll = QTimer()
        poll.timeout.connect(lambda: stop.is_set() and self.app.quit())
        poll.start(100)
        self.app.exec()
        poll.stop()

    def close(self):
        self.window.close()


def open_display(state, screen_name=None, log=None, uex=None, catalog=None, items=None):
    """An EdgeDisplay on the Edge (or on screen_name as a bar), or None."""
    app = QApplication.instance() or QApplication(["StarEdge"])
    app.setQuitOnLastWindowClosed(False)
    from . import bar
    pl, _w, note = bar.resolve(app, {"display": screen_name or "auto"})
    if log:
        log.info("edge: %s", note)
    if pl is None:
        return None
    return EdgeDisplay(app, EdgeWindow(state, pl, uex, catalog, items))


# ---- standalone ---------------------------------------------------------------
def main():
    import logging
    import signal
    import threading

    from .demo import DemoFeed
    from .state import GameState
    from .telemetry import Schema, ensure_schema

    ap = argparse.ArgumentParser(prog="scdeck.edge", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo", action="store_true", help="show synthetic telemetry")
    ap.add_argument("--preview", help="draw once to this PNG (demo data) and exit")
    ap.add_argument("--at", type=float, default=30, help="seconds into the demo loop")
    ap.add_argument("--channel", default="LIVE", help="schema for the demo (PTU: 5.0 fields)")
    ap.add_argument("--edge-screen", help="screen name, e.g. DP-5 (default: find the Edge)")
    ap.add_argument("--no-uex", action="store_true", help="no UEX cargo prices on foot")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    log = logging.getLogger("staredge")
    schema = Schema(ensure_schema(args.channel))
    state = GameState()

    if args.preview:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        _app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841 (fonts)
        feed = DemoFeed(schema, state.apply, state.set_status)
        state.set_status("demo")
        view = View()
        for dt in (0.0, 1.0):       # settle the eased values
            state.apply(feed.frame(args.at))
            view.update(state.snapshot(), time.monotonic() + dt)
        render(view).save(args.preview)
        print(args.preview)
        return
    if not args.demo:
        ap.error("live telemetry comes through the app (staredge); use --demo or --preview")
    feed = DemoFeed(schema, state.apply, state.set_status)
    feed.start()
    from .uex import UexTrade
    uex = None if args.no_uex else UexTrade()
    from .items import Items
    disp = open_display(state, args.edge_screen, log, uex,
                        fleetmod.Catalog() if uex else None, Items())
    if disp is None:
        raise SystemExit("no Xeneon Edge screen found (try --edge-screen NAME)")
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    disp.run(stop)
    feed.stop()


if __name__ == "__main__":
    main()
