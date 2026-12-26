"""What the game state means: ship roles, alerts and readout formats.

Taken from sc-deck's deck layout (layout.py) without the Stream Deck parts:
the Xeneon Edge pages use these to pick a page, colour a reading or raise
an alert. The thresholds are guesses tuned in play; change them here.
"""
import logging
import re

log = logging.getLogger(__name__)

# Colours (hex), as the decks used them
ON = "#1f9d55"
WARN = "#d29922"
ALERT = "#e5534b"
INFO = "#2f81f7"

# --------------------------------------------------------------------------
# Ship roles, matched against the class name telemetry reports
# (e.g. MISC_Prospector, DRAK_Golem_OX). First match wins; no match = flight.
# --------------------------------------------------------------------------
SHIP_ROLES = [
    (r"^(MISC_Prospector|ARGO_MOLE|DRAK_Golem|RSI_Orion|GRIN_ROC|ARGO_ATLS_GEO)", "mining"),
    (r"^(DRAK_Vulture|AEGS_Reclaimer|MISC_Fortune|ARGO_MOTH|RSI_Salvation)", "salvage"),
]


def ship_role(s):
    c = s.ship_class or ""
    for pattern, role in SHIP_ROLES:
        if re.match(pattern, c, re.I):
            return role
    return None


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------
def pct(x):
    """Telemetry ratios (0..1) as percent text."""
    return None if x is None else f"{x * 100:.0f}%"


def ratio(x):
    """Fuel may come as 0..1 or as an amount; treat <= 1 as a ratio."""
    if x is None:
        return None
    return x if x <= 1.0 else None


def level_color(x, warn=0.3, alert=0.15):
    if x is None:
        return None
    return ALERT if x < alert else WARN if x < warn else None


def eta_text(sec):
    if sec is None:
        return None
    sec = int(round(sec))
    return f"{sec // 60}:{sec % 60:02d}" if sec >= 60 else f"{sec}s"


def big_dist(m):
    if m is None:
        return None
    # whole numbers only; a bigger unit once it reads 10 or more (4,520 Mm, 21 Gm)
    for unit, size in (("Gm", 1e9), ("Mm", 1e6), ("km", 1e3)):
        if abs(m) >= 10 * size:
            return f"{m / size:,.0f} {unit}"
    return f"{m:,.0f} m"


# --------------------------------------------------------------------------
# Flight alerts
# --------------------------------------------------------------------------
def flying(s):
    return s.in_vehicle and s.landed is False


def gear_alert(s):
    """Gear up, low and slow, not landed: about to land on the belly."""
    ralt, spd = s.radar_altitude, s.speed
    if (flying(s) and s.gear == "RETRACTED" and ralt is not None and ralt < 30
            and spd is not None and spd < 60):
        return "critical"
    return None


# Sink rate: descending faster than you could still level off above the
# ground. Levelling off from a sink of v m/s takes v^2 / (2 a) metres at an
# upward margin of a m/s^2, plus v * SINK_REACTION_S to react. Red (PULL UP)
# inside that, amber (SINK RATE) inside twice that. Guesses: tune here.
SINK_MIN = 4.0            # m/s down; slower is a normal landing
SINK_RECOVERY = 8.0       # m/s^2 of upward thrust to spare (most ships have more)
SINK_REACTION_S = 2.0


def sink_recovery_m(sink):
    return sink * sink / (2 * SINK_RECOVERY) + sink * SINK_REACTION_S


def sink_alert(s):
    """'critical' (pull up), 'caution' (sink rate) or None, from the radar
    altitude and the vertical speed."""
    ralt, vsi = s.radar_altitude, s.instrument("vertical_speed_indicator")
    if ralt is None or vsi is None or s.landed or not s.in_vehicle:
        return None
    sink = -vsi
    if sink < SINK_MIN:
        return None
    need = sink_recovery_m(sink)
    if ralt < need:
        return "critical"
    if ralt < 2 * need:
        return "caution"
    return None


# --------------------------------------------------------------------------
# Heart rate (bpm). The game's own heart-rate HUD appears at 100; 170 is the
# maximum, where the character stops running.
# --------------------------------------------------------------------------
HEART_WARN = 100
HEART_ALERT = 145
HEART_MIN, HEART_MAX = 40, 180   # the heart-rate dial's scale, bpm


def heart_rate(s):
    hr = s.a("vitals.heart_rate") if s.a("vitals") is not None else None
    return hr if hr else None


def heart_color(s):
    hr = heart_rate(s)
    if hr is None:
        return None
    return ALERT if hr >= HEART_ALERT else WARN if hr >= HEART_WARN else None


def heart_dial(s):
    hr = heart_rate(s)
    return None if hr is None else (hr - HEART_MIN) / (HEART_MAX - HEART_MIN)


def _heart_frac(bpm):
    return (bpm - HEART_MIN) / (HEART_MAX - HEART_MIN)


# --------------------------------------------------------------------------
# Quantum drive steps: (short text, background, bar colour). Amber builds
# energy, teal locks on, green is go, purple is in quantum, slate is cooling
# down, red is blocked.
# --------------------------------------------------------------------------
QT_PHASES = {
    "SPOOLING":    ("SPOOL",   "#8a5a00", "#f2b84b"),
    "CALIBRATING": ("CALIB",   "#0b5f7a", "#4fc3f7"),
    "OBSTRUCTED":  ("BLOCKED", "#8e2b27", "#ff7b72"),
    "READY":       ("READY",   ON,        "#56d364"),
    "TRAVELING":   ("TRAVEL",  "#5b33b0", "#b392f0"),
    "COOLDOWN":    ("COOL",    "#2c4258", "#8fb3d9"),
    "IDLE":        ("IDLE",    None,      INFO),
    "OFF":         ("OFF",     None,      INFO),
}


def qt_state_bar(s):
    """The current step's progress."""
    ph = s.qt_phase
    if ph == "SPOOLING":
        return s.qt_spool
    if ph == "CALIBRATING":
        return s.qt_calibration
    if ph == "COOLDOWN":
        return s.qt_cooldown
    if ph in ("READY", "TRAVELING"):
        return 1.0
    return None


def qt_state_sub(s):
    ph = s.qt_phase
    v = {"SPOOLING": s.qt_spool, "CALIBRATING": s.qt_calibration,
         "COOLDOWN": s.qt_cooldown}.get(ph)
    if v is not None:
        return pct(v)
    if ph == "READY":
        return "engage"
    if ph == "OBSTRUCTED":
        return "path blocked"
    return "spooled" if s.master_spooled else ""
