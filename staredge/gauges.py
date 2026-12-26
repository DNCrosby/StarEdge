"""The Edge's flight page in the Gauges theme: round instruments only, like an
aircraft's panel, no tapes. Under each altimeter an odometer has the same
number in digits, and beside the radar one the ground bar fills with stripes
as the ground comes up (edge.draw_ground_bar, as in the other themes).

The altimeters are the classic three-pointer kind, in metres, or feet when the
units are imperial (units.py). The long hand goes round once every 1,000, with
a mark every 10; the short broad one once every 10,000 (its number is the
thousands); a thin one with a triangle at the rim once every 100,000.
"""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QPolygonF

from . import edge, units
from .edge import (ACCENT, ALERT, BEZEL_IN, HAZARD, INFO, MUTED, TEXT, draw_centre, draw_gyro_flag, draw_instrument,
                   draw_vsi_dial, instrument_case, instrument_glass, low_zones, panel, ship_outline, text)

ALT_TOP = 100_000               # the hands start over here, metres or feet: out of range above it
LOW = {"m": 3_000, "ft": 10_000}     # under this the altimeter's striped window shows
TEAL = QColor("#4fc3c8")
HAND = QColor("#f2f4f6")
CASE = 2.24                     # an instrument's case, x its radius
G_RANGE = (-5, 10)              # the G meter's ends (more pins it)...
G_DEG = 20                      # ...degrees for each G, 0 at nine o'clock
TITLE_H = 56                    # over the big ones: the name, or the alert
DRUMS_H = 88                    # under the altimeters: their odometers


def measurable(m):
    """The altimeter can show this altitude (metres)."""
    return m is not None and units.height(m) < ALT_TOP


def turns(height):
    """How far round (0..1, from the top) each hand is: (long, short, thin)."""
    h = max(0.0, height)
    return h / 1000 % 1, h / 10_000 % 1, h / 100_000 % 1


def _at(cx, cy, turn, r):
    a = 2 * math.pi * turn
    return QPointF(cx + r * math.sin(a), cy - r * math.cos(a))


def _flag(p, cx, cy, rad, label):
    """No reading: the flag across the face."""
    fr = rad * BEZEL_IN
    face = QPainterPath()
    face.addEllipse(QPointF(cx, cy), fr, fr)
    draw_gyro_flag(p, QRectF(cx - fr, cy - fr, 2 * fr, 2 * fr), label, "round", face)


def _hand(p, cx, cy, turn, shape, rad, color=HAND):
    """A hand and its shadow. shape: [(along, half width)] x rad, from the tail to the tip."""
    p.save()
    p.translate(cx, cy)
    side = [QPointF(w * rad, -y * rad) for y, w in shape]
    poly = QPolygonF(side + [QPointF(-q.x(), q.y()) for q in reversed(side)])
    drop = QPointF(rad * 0.022, rad * 0.035)
    for off, c in ((drop, QColor(0, 0, 0, 130)), (QPointF(0, 0), color)):
        p.save()
        p.translate(off)
        p.rotate(360 * turn)
        p.setPen(QPen(QColor(0, 0, 0, 160), 1) if c is color else Qt.NoPen)
        p.setBrush(c)
        p.drawPolygon(poly)
        p.restore()
    p.restore()


LONG = ((-0.24, 0.022), (-0.2, 0.034), (0.0, 0.03), (0.74, 0.024), (0.9, 0.003))
SHORT = ((-0.16, 0.04), (0.0, 0.034), (0.16, 0.036), (0.36, 0.085), (0.52, 0.004))
THIN = ((-0.1, 0.009), (0.84, 0.009))


def _window(p, cx, cy, rad, frac, stripe, back):
    """The striped window under the hub, `frac` of it showing stripes."""
    r = QRectF(cx - rad * 0.2, cy + rad * 0.27, rad * 0.4, rad * 0.17)
    p.save()
    p.setPen(QPen(QColor("#3a3d41"), 2))
    p.setBrush(QColor("#050506"))
    p.drawRoundedRect(r, 4, 4)
    if frac > 0:
        shown = r.adjusted(2, 2, -2, -2)
        shown.setTop(shown.bottom() - shown.height() * min(1.0, frac))
        p.setClipRect(shown)
        p.fillRect(r, back)
        pen = QPen(stripe, rad * 0.045)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        x = r.left() - r.height()
        while x < r.right() + r.height():
            p.drawLine(QPointF(x, r.bottom() + 2), QPointF(x + r.height() + 4, r.top() - 2))
            x += rad * 0.1
    p.restore()


def _altimeter_face(p, cx, cy, rad, name, color, unit):
    instrument_case(p, cx, cy, rad)
    for i in range(100):                    # a mark every 10 of the long hand
        tens, fifties = i % 10 == 0, i % 5 == 0
        p.setPen(QPen(TEXT if fifties else MUTED, rad * (0.022 if tens else 0.012 if fifties else 0.007)))
        p.drawLine(_at(cx, cy, i / 100, rad * (0.8 if tens else 0.85 if fifties else 0.885)),
                   _at(cx, cy, i / 100, rad * 0.935))
    for n in range(10):
        q = _at(cx, cy, n / 10, rad * 0.67)
        text(p, q.x(), q.y(), str(n), rad * 0.2, color)
    text(p, cx, cy - rad * 0.4, name, rad * 0.095, TEXT)
    text(p, cx, cy - rad * 0.28, "FEET" if unit == "ft" else "METERS", rad * 0.07, TEAL)


def draw_altimeter(p, cx, cy, rad, height, name, flag=None, window=None, color=TEXT):
    """A three-pointer altimeter. height: in the units shown; None: the hands at 0. flag: across the
    face while there's no reading (the hands stay where they were)."""
    unit = units.height_unit()
    edge.stamp(p, ("altimeter", rad, name, color.name(), unit), cx, cy, rad * 1.7 + 24,
               lambda q: _altimeter_face(q, cx, cy, rad, name, color, unit))
    if window:
        _window(p, cx, cy, rad, *window)
    long, short, thin = turns(height or 0.0)
    _hand(p, cx, cy, thin, THIN, rad)
    a, b, c = _at(cx, cy, thin, rad * 0.8), _at(cx, cy, thin - 0.012, rad * 0.93), _at(cx, cy, thin + 0.012, rad * 0.93)
    p.setPen(QPen(QColor(0, 0, 0, 160), 1))
    p.setBrush(HAND)
    p.drawPolygon(QPolygonF([a, b, c]))
    _hand(p, cx, cy, short, SHORT, rad)
    _hand(p, cx, cy, long, LONG, rad)
    if flag:
        _flag(p, cx, cy, rad, flag)
    instrument_glass(p, cx, cy, rad)


def draw_g_meter(p, cx, cy, rad, g):
    """Like an aircraft's accelerometer: 0 at nine o'clock, positive G up and
    over, negative down; blue across the usual range, red below zero."""
    instrument_case(p, cx, cy, rad)
    lo, hi = G_RANGE

    def turn(v):
        return 0.75 + min(hi, max(lo, v)) * G_DEG / 360

    box = QRectF(cx - rad * 0.9, cy - rad * 0.9, rad * 1.8, rad * 1.8)
    p.setBrush(Qt.NoBrush)
    for a, b, col in ((lo, 0, ALERT), (edge.G_NOMINAL[0], edge.G_NOMINAL[1], INFO)):
        pen = QPen(QColor(col), rad * 0.06)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.drawArc(box, int((180 - a * G_DEG) * 16), int(-(b - a) * G_DEG * 16))
    for v in range(lo, hi + 1):
        major = v % 2 == 0
        p.setPen(QPen(TEXT if major else MUTED, 4 if major else 2.5))
        p.drawLine(_at(cx, cy, turn(v), rad * (0.76 if major else 0.84)), _at(cx, cy, turn(v), rad * 0.93))
        if major:
            q = _at(cx, cy, turn(v), rad * 0.59)
            text(p, q.x(), q.y(), str(v), rad * 0.16, TEXT)
    text(p, cx, cy - rad * 0.28, "G LOAD", rad * 0.1, TEAL)
    if g is None:
        _flag(p, cx, cy, rad, "G")
    else:
        _hand(p, cx, cy, turn(g), LONG, rad)
    instrument_glass(p, cx, cy, rad)


def draw_heading(p, cx, cy, rad, heading):
    """A directional gyro: the card turns, the ship stays, the heading at the top."""
    instrument_case(p, cx, cy, rad)
    hd = heading or 0.0
    for d in range(0, 360, 5):
        turn = (d - hd) / 360
        ten = d % 10 == 0
        p.setPen(QPen(TEXT if ten else MUTED, rad * (0.018 if ten else 0.011)))
        p.drawLine(_at(cx, cy, turn, rad * (0.8 if ten else 0.85)), _at(cx, cy, turn, rad * 0.92))
        name = edge.compass_label(d)
        if name:
            p.save()
            p.translate(_at(cx, cy, turn, rad * 0.66))
            p.rotate(360 * turn)
            big = name in ("N", "E", "S", "W")
            text(p, 0, 0, name, rad * (0.2 if big else 0.15), ALERT if name == "N" else ACCENT if big else TEXT)
            p.restore()
    p.setPen(QPen(QColor("#e3b341"), rad * 0.025))
    p.setBrush(Qt.NoBrush)
    p.drawPath(ship_outline(cx, cy, rad * 0.62))
    p.setPen(QPen(QColor(0, 0, 0, 180), 1))
    p.setBrush(QColor("#e3b341"))               # the lubber line
    p.drawPolygon(QPolygonF([QPointF(cx - rad * 0.06, cy - rad * 0.95), QPointF(cx + rad * 0.06, cy - rad * 0.95),
                             QPointF(cx, cy - rad * 0.78)]))
    if heading is None:
        _flag(p, cx, cy, rad, "HDG")
    instrument_glass(p, cx, cy, rad, hub=False)


def _percent(p, cx, cy, rad, v, title, zones, note=None):
    marks = ((0, "0"), (0.25, "25"), (0.5, "50"), (0.75, "75"), (1, "100"))
    draw_instrument(p, cx, cy, rad, v, marks, title, None if v is None else f"{v * 100:.0f}", "%",
                    zones=zones, note=note)


def draw_odometer(p, cx, cy, height, digits, color=TEXT):
    """The altitude in digits, centred on cx with its unit after it; None: blank drums."""
    w = edge.roller_width(p, edge.ALT_PX, digits)
    edge.draw_roller(p, cx + w / 2, cy, height or 0.0, edge.ALT_PX, color, digits, blank=height is None)
    text(p, cx + w / 2 + 18, cy + edge.ALT_PX * 0.3, units.height_unit(), 32, MUTED, "l")


def draw_flight(p, r, view):
    """The instruments in r: speed, both altimeters big, the rest between them
    two by two (G and boost, heading and vertical speed, shields and hull)."""
    from .edge_pages import draw_speedometer
    panel(p, r)
    s, gap = view.s, 14
    small = min(300.0, (r.height() - 3 * gap) / 2)
    ground = edge.GROUND_W + 26                                # the bar in its housing
    wide = r.width() - ground
    big = min((wide - 3 * small - 7 * gap) / 3, r.height() - TITLE_H - DRUMS_H - gap)
    gap = (wide - 3 * big - 3 * small) / 7                     # what's over goes between them
    rad, sr = big / CASE, small / CASE
    cy = r.top() + TITLE_H + (r.height() - TITLE_H - DRUMS_H - big) / 2 + big / 2
    drums = cy + big / 2 + DRUMS_H / 2 + 2
    x = r.left() + gap
    spd = view.speed.v
    text(p, x + big / 2, cy - big / 2 - 26, "SPEED", 28, MUTED)
    draw_speedometer(p, x + big / 2, cy, rad, s, spd)
    if spd is None:
        _flag(p, x + big / 2, cy, rad, "SPD")
    x += big + gap
    vgap = (r.height() - 2 * small) / 3
    ys = [r.top() + vgap + small / 2, r.bottom() - vgap - small / 2]
    cx = [x + small / 2 + i * (small + gap) for i in range(3)]
    boost = s.instrument("boost.reserves") if s.v("flight.instruments.boost") else None
    engaged = boost is not None and s.instrument("boost.engaged")
    draw_g_meter(p, cx[0], ys[0], sr, view.g.v)
    _percent(p, cx[0], ys[1], sr, boost, "BOOST", low_zones(0.25, 0.10), ("ON", ACCENT) if engaged else None)
    draw_heading(p, cx[1], ys[0], sr, view.heading.v)
    draw_vsi_dial(p, cx[1], ys[1], sr, view.vsi.v, "VS")
    draw_centre(p, QRectF(cx[2] - small / 2, ys[0] - small / 2, small, small), view, bare=True)
    hull = s.hull
    _percent(p, cx[2], ys[1], sr, hull if hull is not None and hull <= 1.0001 else None, "HULL", low_zones(0.5, 0.25))
    x += 3 * (small + gap)
    # above sea level: the barber pole shows close to the ground, as on the real thing
    alt = units.height(view.alt_wheel.v)
    text(p, x + big / 2, cy - big / 2 - 26, "ALTITUDE  ASL", 28, MUTED)
    reads = measurable(view.alt.v)
    draw_odometer(p, x + big / 2, drums, alt if reads else None, 6)
    draw_altimeter(p, x + big / 2, cy, rad, alt, "ALTITUDE", None if reads else "ALT",
                   (1.0 if alt is not None and alt < LOW[units.height_unit()] else 0.0, QColor("#eceff1"), QColor("#111418")))
    x += big + gap
    # above the ground: the window fills with the ground bar's stripes instead, and the bar beside it
    ralt = units.height(view.ralt_wheel.v)
    color, label, lcol, sink = edge.radar_alert(s)
    text(p, x + big / 2, cy - big / 2 - 26, label, 28 if lcol is MUTED else 34, lcol)
    draw_odometer(p, x + big / 2, drums, None if view.ralt.v is None else ralt, 5, color)
    edge.draw_ground_bar(p, QRectF(x + big + (gap + ground - edge.GROUND_W) / 2, cy - big / 2 + 10,
                                   edge.GROUND_W, big - 20), view.ground.v, sink)
    draw_altimeter(p, x + big / 2, cy, rad, ralt, "RADAR ALT",
                   None if view.ralt.v is not None else "RA",
                   (view.ground.v or 0.0, ALERT if sink == "critical" else HAZARD, QColor("#000000")), color)
