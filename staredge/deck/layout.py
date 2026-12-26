"""Deck layout: the file to edit.

- GAME_ACTIONS: on 5.0 the game can take actions directly through telemetry
  (no keystrokes, no window focus needed); which game action each bind uses.
- BINDS: your Star Citizen keyboard binds. These are SC's defaults as best
  known; entries marked "verify" are less certain. Check them against
  Options > Keybindings and fix any that differ.
- PAGES: one 4x8 grid per page for the Stream Deck XL.
- relevant_pages(s): the pages that fit the situation; the first is shown,
  and manual cycling only steps through these.
- PLUS_KEYS / PLUS_DIALS: the Stream Deck +, a dedicated armament and
  countermeasures panel (the same on every page).

Keys: Action (sends keys, lit by telemetry), Readout (shows a value),
Annunciator (ship warning light), GoPage / PageCycle, Blank. Every key takes
icon="<Material Design Icon name>" (https://pictogrammers.com/library/mdi/,
use _ for -). See keys.py.
"""
import logging
import re
import time
from dataclasses import replace

from .keys import (Action, Annunciator, AutoPing, Back, Blank, Dial, Either, Key,
                   PageCycle, PingDial, PingKey, Readout, SystemKey, Text)
from .. import units
from ..plan import money
from ..situation import (ship_role, pct, ratio, level_color, eta_text, big_dist, flying,
                         gear_alert, sink_alert, HEART_WARN, HEART_ALERT,
                         heart_rate, heart_color, heart_dial, _heart_frac, QT_PHASES, qt_state_bar,
                         qt_state_sub)
from .render import ALERT, INFO, MUTED, ON, PANEL, UNKNOWN, WARN, Face

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Star Citizen keyboard binds (defaults; verify in-game)
# --------------------------------------------------------------------------
BINDS = {
    "flight_ready": "ralt+r",  # game default (from defaultProfile.xml)
    "gear": "n",
    "atc": "lalt+n",          # request landing / takeoff
    "vtol": "k",
    "lights": "l",
    "quantum_mode": "b",       # NAV <-> SCM; the game wants a long press of B
    "scan_mode": "v",
    "ping": "tab",
    "mining_mode": "m",
    "salvage_mode": "m",       # verify (operator mode on salvage ships)
    "laser_mode": "mouse2",    # mining: fracture <-> extraction; verify
    "laser_up": "wheelup",     # mining laser power
    "laser_down": "wheeldown",
    "decoupled": "lalt+c",
    "power_all": "u",
    "power_engines": "i",
    "power_shields": "o",
    "power_weapons": "p",
    # Weapons and countermeasures: game defaults from defaultProfile.xml (4.10)
    "decoy": "h",              # launch decoy burst
    "noise": "j",              # launch noise
    "decoy_burst_up": "ralt+h",
    "decoy_burst_down": "lalt+h",
    "missiles_up": "g",        # arm one more missile per salvo (in missile mode)
    "missiles_down": None,     # unbound by default; set yours, or turning left resets
    "missiles_reset": "lalt+g",
    "missile_mode": "mouse3",  # operator mode cycle (guns -> missiles)
    "gimbal": "g",             # gimbal lock toggle (tap; in guns mode)
    "weapon_preset": "wheeldown",  # next weapon preset (guns mode)
    "exit_seat": "y",          # hold
    "qt_engage": None,         # 5.0 game action only (no default key)
    "qt_abort": None,          # 5.0 game action only
    "mobiglas": "f1",
    "map": "f2",
    "inventory": "i",          # on foot
    "flashlight": "t",         # on foot
    "reload": "r",             # on foot
    "tool_mode": "mouse2",     # multitool attachment's alternate mode; verify
    "speed_up": "wheelup",     # speed limiter
    "speed_down": "wheeldown",
    # Power pips (engineering assignment), game defaults (4.10): tap = one pip,
    # held = max (min with Alt); F8 resets the split
    "pips_weapons_up": "f5", "pips_weapons_down": "lalt+f5",
    "pips_weapons_max": "f5", "pips_weapons_min": "lalt+f5",
    "pips_engines_up": "f6", "pips_engines_down": "lalt+f6",
    "pips_engines_max": "f6", "pips_engines_min": "lalt+f6",
    "pips_shields_up": "f7", "pips_shields_down": "lalt+f7",
    "pips_shields_max": "f7", "pips_shields_min": "lalt+f7",
    "pips_reset": "f8",
    "power_throttle_down": "f9", "power_throttle_up": "f10",
    # Shield faces have NO default key in 4.10. These are free in the default
    # profile: bind them in game (Options > Keybindings > Spaceship - Defensive)
    # or press Bind the shield faces on the Stream Decks tab, with the game closed.
    "shield_front": "lctrl+kp8", "shield_back": "lctrl+kp2",
    "shield_left": "lctrl+kp4", "shield_right": "lctrl+kp6",
    "shield_top": "lctrl+kp9", "shield_bottom": "lctrl+kp3",
    "shield_reset": "lctrl+kp5",
}
# The shield face binds above, as the game writes them in actionmaps.xml
SHIELD_FACE_ACTIONS = {
    "shield_front": "v_shield_raise_level_forward", "shield_back": "v_shield_raise_level_back",
    "shield_left": "v_shield_raise_level_left", "shield_right": "v_shield_raise_level_right",
    "shield_top": "v_shield_raise_level_up", "shield_bottom": "v_shield_raise_level_down",
    "shield_reset": "v_shield_reset_level",
}

# --------------------------------------------------------------------------
# 5.0 game actions: used instead of the keystroke when the game allows it
# (it reports its allowlist on connect; "game actions list:" in the log).
# A list means "the first one the game allows". Names are the game's own.
# --------------------------------------------------------------------------
GAME_ACTIONS = {
    "flight_ready": "v_flightready",
    "gear": "v_toggle_landing_system",
    "atc": "v_atc_request",
    "vtol": "v_vtol_toggle",
    "lights": "v_lights",
    "quantum_mode": ["v_master_mode_cycle", "v_master_mode_cycle_long"],
    "qt_engage": "v_toggle_qdrive_engagement",
    "qt_abort": "v_quantum_abort",
    "scan_mode": "v_toggle_scan_mode",
    "ping": "v_invoke_ping",
    "mining_mode": "v_toggle_mining_mode",
    "salvage_mode": "v_toggle_salvage_mode",
    "laser_mode": "v_toggle_mining_laser_type",
    "laser_up": "v_increase_mining_throttle",
    "laser_down": "v_decrease_mining_throttle",
    "decoupled": "v_ifcs_vector_decoupling_toggle",
    "power_all": "v_power_toggle",
    "power_engines": "v_power_toggle_thrusters",
    "power_shields": "v_power_toggle_shields",
    "power_weapons": "v_power_toggle_weapons",
    **{f"pips_{sys}_{op}": f"v_engineering_assignment_{eng}_{act}"
       for sys, eng in (("weapons", "weapons"), ("engines", "engine"), ("shields", "shields"))
       for op, act in (("up", "increase"), ("down", "decrease"), ("max", "max"), ("min", "min"))},
    "pips_reset": "v_engineering_assignment_reset",
    "power_throttle_up": "v_power_throttle_up",
    "power_throttle_down": "v_power_throttle_down",
    **SHIELD_FACE_ACTIONS,
    "decoy": "v_weapon_countermeasure_decoy_launch",
    "noise": "v_weapon_countermeasure_noise_launch",
    "decoy_burst_up": "v_weapon_countermeasure_decoy_burst_increase",
    "decoy_burst_down": "v_weapon_countermeasure_decoy_burst_decrease",
    "missiles_up": "v_weapon_increase_max_missiles",
    "missiles_down": "v_weapon_decrease_max_missiles",
    "missiles_reset": "v_weapon_reset_max_missiles",
    "missile_mode": "v_toggle_missile_mode",
    "gimbal": "v_weapon_gimbals_state_toggle",
    "weapon_preset": "v_weapon_preset_next",
    "map": "v_starmap",
    "flashlight": "toggle_flashlight",
    "reload": "reload",
    "speed_up": "v_ifcs_speed_limiter_up",
    "speed_down": "v_ifcs_speed_limiter_down",
}

# --------------------------------------------------------------------------
# Formatting helpers
# --------------------------------------------------------------------------


def dist(m):
    if m is None:
        return None
    # whole numbers only: 9,999 -> 99,999 -> 100k (never 10.0k)
    return f"{m / 1000:,.0f}k" if abs(m) >= 100_000 else f"{m:,.0f}"


def level_alert(x, caution=0.3, critical=0.15):
    """'critical' / 'caution' / None for a 0..1 level."""
    if x is None:
        return None
    return "critical" if x < critical else "caution" if x < caution else None


def low(caution, critical):
    """Dial zones for a level where low is bad: red under critical, amber
    under caution."""
    return ((0.0, critical, ALERT), (critical, caution, WARN))


# Systems the game powers down itself in NAV mode / quantum travel.
NAV_OFF_SYSTEMS = {"shield_generators", "shield_emitters", "weapons"}


def down_in_flight(system):
    """'offline' when a ship system is off while flying (powered ship), except
    systems NAV mode turns off on purpose."""
    return lambda s: ("offline" if flying(s) and s.power("powerplants")
                      and s.power(system) is False
                      and not (s.nav_mode and system in NAV_OFF_SYSTEMS) else None)


# Sink rate: descending faster than you could still level off above the
# ground. Levelling off from a sink of v m/s takes v^2 / (2 a) metres at an
# upward margin of a m/s^2, plus v * SINK_REACTION_S to react. Red (PULL UP)
# inside that, amber (SINK RATE) inside twice that. Guesses: tune here.


def onoff(v):
    return {True: "ON", False: "OFF"}.get(v)


def gear_text(s):
    return {"DEPLOYED": "DOWN", "RETRACTED": "UP", "DEPLOYING": "▼▼",
            "RETRACTING": "▲▲"}.get(s.gear)


def gear_lit(s):
    # green = down (ready to land), red = up, neutral = moving / unknown
    return {"DEPLOYED": True, "RETRACTED": False}.get(s.gear)


def vtol_lit(s):
    return {"DEPLOYED": True, "RETRACTED": False}.get(s.vtol)


def fuel(name):
    return lambda s: pct(ratio(s.instrument(name)))


def fuel_bar(name):
    return lambda s: ratio(s.instrument(name))


def fuel_color(name):
    return lambda s: level_color(ratio(s.instrument(name)))


def boost(s):
    b = s.instrument("boost")
    return None if b is None else b.reserves


def held_name(s):
    """Short readable name of the item in hand, e.g. 'multitool mining'."""
    cls, module = s.held
    if not cls:
        return None
    name = (module or cls).lower()
    name = re.sub(r"^(grin|behr|gmni|klwe|ksar|crlf|lbco|volt)_", "", name)
    name = re.sub(r"_(01|02|default|store\d+|civilian|ballistic|energy)(?=_|$)", "", name)
    return name.replace("_", " ")


def b(name, label, **kw):
    """Action for a named bind (a 5.0 game action replaces the key when allowed)."""
    if BINDS.get(name) is None and name in GAME_ACTIONS:
        kw.setdefault("sub", "game only")
    return Action(label, BINDS.get(name), bind=name, **kw)


# --------------------------------------------------------------------------
# Keys used on several pages
# --------------------------------------------------------------------------
GEAR = b("gear", "GEAR", lit=gear_lit, state_text=gear_text, icon="airplane_landing",
         alert=gear_alert)
VTOL = b("vtol", "VTOL", lit=vtol_lit, icon="helicopter")
LIGHTS = b("lights", "LIGHTS", lit=lambda s: s.lights, icon="car_light_high")
ATC = b("atc", "ATC", sub="ALT+N", icon="radio_tower")
FLIGHT_READY = b("flight_ready", "FLIGHT READY", lit=lambda s: s.power("powerplants"),
                 icon="rocket_launch")
ENGINES = b("power_engines", "ENGINES", lit=lambda s: s.power("engines"), icon="engine",
            alert=down_in_flight("engines"))
SHIELDS = b("power_shields", "SHIELDS", lit=lambda s: s.power("shield_generators"),
            icon="shield_half_full", alert=down_in_flight("shield_generators"))
WEAPONS = b("power_weapons", "WEAPONS", lit=lambda s: s.power("weapons"), icon="crosshairs_gps")
POWER = b("power_all", "POWER", lit=lambda s: s.power("powerplants"), icon="power")
COUPLED = b("decoupled", "COUPLED", lit=lambda s: s.ifcs("ifcs_coupled"), sub="ALT+C",
            icon="link_variant")
def master_text(s):
    m = s.master_mode
    if m:
        return {"NAVIGATION": "NAV", "SCM": "SCM", "STEALTH": "STLTH"}.get(m, m)
    if not s.in_vehicle or s.power("powerplants") is False:
        return None
    return "NAV" if s.nav_mode else "SCM"


QUANTUM = b("quantum_mode", "NAV / SCM", hold=0.6, sub="hold B", icon="atom_variant",
            state_text=master_text,
            lit=lambda s: (s.master_mode == "NAVIGATION" if s.master_mode else s.nav_mode)
            if s.in_vehicle else None)
SCAN = b("scan_mode", "SCAN", icon="radar")
# PING pings once; the Stream Deck + AUTO PING dial pings on a timer (push:
# on / off, turn: how often), and PING shows it while it runs
AUTO_PING = AutoPing(BINDS.get("ping"), bind="ping")
PING = PingKey(AUTO_PING, sub=(BINDS.get("ping") or "game").upper())


def tick(s, ctx):
    """Called by the deck every refresh, whatever page shows."""
    AUTO_PING.tick(s, ctx)
EXIT_SEAT = b("exit_seat", "EXIT SEAT", hold=1.2, sub="hold Y", icon="exit_run")
MOBIGLAS = b("mobiglas", "MOBIGLAS", icon="tablet_cellphone")
MAP = b("map", "MAP", icon="map")
INVENTORY = b("inventory", "INVENTORY", icon="bag_personal")
FLASHLIGHT = b("flashlight", "FLASHLIGHT", icon="flashlight")

SPEED = Readout("SPEED", lambda s: None if s.speed is None else f"{s.speed:.0f}", "m/s",
                icon="speedometer")
ALT = Readout("ALT", lambda s: dist(units.height(s.altitude)), lambda s: units.height_unit(), icon="altimeter")
RADAR_ALT = Readout("RADAR ALT", lambda s: dist(units.height(s.radar_altitude)),
                    lambda s: {"critical": "PULL UP", "caution": "SINK RATE"}.get(
                        sink_alert(s), units.height_unit()),
                    color=lambda s: WARN if s.radar_altitude is not None
                    and s.radar_altitude < 20 else None, icon="arrow_collapse_down",
                    alert=sink_alert)
VSI = Readout("VERT SPD", lambda s: None if s.instrument("vertical_speed_indicator") is None
              else f"{units.height(s.instrument('vertical_speed_indicator')):+.0f}", lambda s: units.climb_unit(),
              icon="arrow_up_down")
H2 = Readout("H₂", fuel("hydrogen_fuel"), dial=fuel_bar("hydrogen_fuel"), zones=low(0.25, 0.1),
             color=fuel_color("hydrogen_fuel"), icon="gas_station",
             alert=lambda s: level_alert(ratio(s.instrument("hydrogen_fuel")), 0.25, 0.1))
def qt_value(s):
    q = s.qt_fuel
    if q is None:
        return None
    return pct(ratio(q[0]))


def qt_unit(s):
    """Explains a missing or remembered QT reading."""
    q = s.qt_fuel
    if q is None:
        if not s.in_vehicle:
            return ""
        # LIVE 4.10 never sends QT fuel, even with the drive powered
        return "QD off" if s.annunciator("qdrv") == "OFF" else "not sent"
    return "" if q[1] else "last"


QT_WARN, QT_CRITICAL = 0.25, 0.10     # quantum fuel: caution below 25 %, critical below 10 %


def qt_alert(s):
    q = s.qt_fuel
    return level_alert(ratio(q[0]), QT_WARN, QT_CRITICAL) if q and q[1] else None


def qt_bar_color(s):
    q = s.qt_fuel
    x = ratio(q[0]) if q else None
    if x is not None and x < QT_CRITICAL:
        return ALERT
    if x is not None and x < QT_WARN:
        return WARN
    return "#a371f7"


QT = Readout("QT FUEL", qt_value, unit=qt_unit,
             dial=lambda s: ratio(s.qt_fuel[0]) if s.qt_fuel else None,
             zones=low(0.25, 0.10), dial_color="#a371f7",
             color=lambda s: level_color(ratio(s.qt_fuel[0]), QT_WARN, QT_CRITICAL)
             if s.qt_fuel and s.qt_fuel[1] else None,
             bar_color=qt_bar_color, icon="atom", alert=qt_alert)
BOOST = Readout("BOOST", lambda s: pct(boost(s)), dial=boost, dial_color=WARN, icon="flash",
                alert=lambda s: "caution" if s.instrument("boost") is not None
                and s.instrument("boost").critical else None)
GMETER = Readout("G", lambda s: None if s.instrument("g_meter") is None
                 else f"{s.instrument('g_meter').current:.1f}", icon="gauge")
CRUISE = Readout("CRUISE", lambda s: onoff(s.ifcs("ifcs_cruise_mode")), icon="car_cruise_control")
GSAFE = Readout("G-SAFE", lambda s: onoff(s.ifcs("ifcs_g_safe")), icon="seatbelt")
DECOY = b("decoy", "DECOY", icon="flare",
          state_text=lambda s: None if s.countermeasures("DECOY") is None
          else str(s.countermeasures("DECOY")))
NOISE = b("noise", "NOISE", icon="sine_wave",
          state_text=lambda s: None if s.countermeasures("NOISE") is None
          else str(s.countermeasures("NOISE")))
LANDED = Readout("LANDED", lambda s: None if s.landed is None else ("YES" if s.landed else "NO"),
                 color=lambda s: ON if s.landed else None, icon="format_vertical_align_bottom")
HEALTH = Readout("HEALTH", lambda s: pct(s.health), dial=lambda s: s.health,
                 zones=low(0.5, 0.25),
                 color=lambda s: level_color(s.health, 0.5, 0.25),
                 icon="heart_pulse", alert=lambda s: level_alert(s.health, 0.5, 0.25))
OXYGEN = Readout("O₂", lambda s: pct(s.oxygen), dial=lambda s: s.oxygen,
                 zones=low(0.3, 0.15), dial_color=INFO,
                 color=lambda s: level_color(s.oxygen, 0.3, 0.15), icon="lungs",
                 alert=lambda s: level_alert(s.oxygen, 0.3, 0.15))
UEC = Readout("aUEC", lambda s: None if s.uec is None else f"{s.uec:,}", icon="currency_usd")
SHIP = Readout("SHIP", lambda s: s.ship_name, icon="rocket")
HELD = Readout("IN HAND", held_name, icon="hand_back_right")
TEMP = Readout("TEMP", lambda s: None if s.a("environment") is None
               else f"{s.a('environment.external_temperature'):.0f}°", icon="thermometer",
               alert=lambda s: None if s.a("environment") is None
               or -30 < s.a("environment.external_temperature") < 50 else "caution")
AIR = Readout("AIR", lambda s: None if s.a("environment") is None
              else ("OK" if s.a("environment.breathable_atmosphere") else "NO"),
              color=lambda s: None if s.a("environment") is None
              or s.a("environment.breathable_atmosphere") else ALERT, icon="air_filter",
              alert=lambda s: None if s.a("environment") is None
              or s.a("environment.breathable_atmosphere") else "caution")
HEART_ALERTS = True       # animated alerts at those levels (False: colour only).
# Thresholds are guesses; crossings and peaks are logged ("heart:" lines in the
# log) so they can be tuned to what the game actually produces.


_heart = {"level": None, "peak": 0.0}


def _heart_log(hr, level):
    """Log threshold crossings and the peak bpm of each high stretch."""
    h = _heart
    if level:
        h["peak"] = max(h["peak"], hr)
    if level != h["level"]:
        if level:
            log.info("heart: %.0f bpm (%s)", hr, level)
        elif h["level"]:
            log.info("heart: back to %.0f bpm (peak %.0f)", hr, h["peak"])
            h["peak"] = 0.0
        h["level"] = level


def heart_alert(s):
    hr = heart_rate(s)
    if hr is None:
        return None
    level = "critical" if hr >= HEART_ALERT else "caution" if hr >= HEART_WARN else None
    _heart_log(hr, level)
    return level if HEART_ALERTS else None


HEART = Readout("HEART", lambda s: None if heart_rate(s) is None else f"{heart_rate(s):.0f}",
                "bpm", color=heart_color, alert=heart_alert, icon="heart",
                dial=heart_dial, dial_color=ON,
                zones=((_heart_frac(HEART_WARN), _heart_frac(HEART_ALERT), WARN),
                       (_heart_frac(HEART_ALERT), 1.0, ALERT)))
# Which way the game counts hunger and thirst (full = 100 or starving = 100)
# isn't known yet, so their dials have no red end.
HUNGER = Readout("HUNGER", lambda s: pct(s._gauge(s.a("vitals.hunger"))), icon="food",
                 dial=lambda s: s._gauge(s.a("vitals.hunger")), dial_color="#c9a227")
THIRST = Readout("THIRST", lambda s: pct(s._gauge(s.a("vitals.thirst"))), icon="water",
                 dial=lambda s: s._gauge(s.a("vitals.thirst")), dial_color="#4fa3e0")

# --- 5.0 readouts -----------------------------------------------------------


def frac(x):
    """5.0 levels are expected as 0..1; show anything else as sent."""
    if x is None:
        return None
    return pct(x) if x <= 1.0001 else f"{x:.0f}"


def frac_bar(x):
    return None if x is None or x > 1.0001 else x


QT_DONE = "#56d364"       # a step that's finished: full green bar


def qt_phase_color(s):
    return QT_PHASES.get(s.qt_phase, (None, None, None))[1]


def qt_state_text(s):
    ph = s.qt_phase
    return QT_PHASES[ph][0] if ph in QT_PHASES else ph


def qt_step(value, active_phase, later):
    """Background, bar colour for SPOOL / CALIBRATE: the step's colour while
    it runs, green once done (or when a later step shows)."""
    def colors(s):
        v, ph = value(s), s.qt_phase
        if (v or 0) >= 0.999 or ph in later:
            return ON, QT_DONE
        if ph == active_phase:
            return QT_PHASES[ph][1], QT_PHASES[ph][2]
        return None, QT_PHASES[active_phase][2]
    return colors


SHIELD_LVL = Readout("SHIELDS", lambda s: frac(s.shield_level),
                     dial=lambda s: frac_bar(s.shield_level), dial_color="#58a6ff",
                     zones=low(0.4, 0.15),
                     icon="shield_half_full",
                     unit=lambda s: " ".join(f"{f * 100:.0f}" for f in s.shield_faces)
                     if s.shield_faces and all(f <= 1.0001 for f in s.shield_faces)
                     and len(s.shield_faces) <= 4 else "",
                     alert=lambda s: None if s.nav_mode or s.shield_level is None
                     or s.shield_level > 1.0001 else level_alert(s.shield_level, 0.4, 0.15))
HULL = Readout("HULL", lambda s: frac(s.hull), dial=lambda s: frac_bar(s.hull),
               zones=low(0.5, 0.25),
               icon="shield_airplane",
               color=lambda s: None if s.hull is None or s.hull > 1.0001
               else level_color(s.hull, 0.5, 0.25),
               alert=lambda s: None if s.hull is None or s.hull > 1.0001
               else level_alert(s.hull, 0.5, 0.25))
QT_STATE = Readout("QUANTUM", qt_state_text, icon="atom_variant", unit=qt_state_sub,
                   color=qt_phase_color, bar=qt_state_bar,
                   bar_color=lambda s: QT_PHASES.get(s.qt_phase, (0, 0, INFO))[2],
                   alert=lambda s: "caution" if s.qt_phase == "OBSTRUCTED" else None)
_spool_colors = qt_step(lambda s: s.qt_spool, "SPOOLING",
                        ("CALIBRATING", "READY", "TRAVELING", "COOLDOWN"))
_cal_colors = qt_step(lambda s: s.qt_calibration, "CALIBRATING",
                      ("READY", "TRAVELING", "COOLDOWN"))
QT_SPOOL = Readout("SPOOL", lambda s: pct(s.qt_spool), bar=lambda s: s.qt_spool,
                   icon="rotate_right", color=lambda s: _spool_colors(s)[0],
                   bar_color=lambda s: _spool_colors(s)[1])
QT_CAL = Readout("CALIBRATE", lambda s: pct(s.qt_calibration), bar=lambda s: s.qt_calibration,
                 icon="target", color=lambda s: _cal_colors(s)[0],
                 bar_color=lambda s: _cal_colors(s)[1])
def split_name(text, first=12):
    """Long names over two lines: (big part, small part), e.g.
    'ARC-L1 Wide Forest Station' -> ('ARC-L1', 'Wide Forest Station')."""
    if not text or len(text) <= first:
        return text, ""
    head, _, rest = text.partition(" ")
    return (head, rest) if rest else (text, "")


QT_SPOOLED = ("CALIBRATING", "READY", "TRAVELING")
QT_CALIBRATED = ("READY", "TRAVELING")


def qt_calibrated(s):
    """Calibration is done and the quantum fuel is known: the CALIBRATE key
    shows the fuel instead."""
    return s.qt_fuel is not None and (
        s.qt_phase in QT_CALIBRATED or (s.qt_calibration or 0) >= 0.999)


def qt_spooled(s):
    """Spooling is done and a target distance is known: the SPOOL key shows
    the distance instead."""
    return s.qt_distance is not None and (
        s.qt_phase in QT_SPOOLED or (s.qt_spool or 0) >= 0.999)


def dist_sub(s):
    if s.qt_phase == "TRAVELING" and s.qt_progress is not None:
        return f"{s.qt_progress * 100:.0f}% there"
    return s.qt_destination or ""


# Distance to the quantum target in the phase's colour; fills while travelling.
QT_DIST_LIVE = Readout("DISTANCE", lambda s: big_dist(s.qt_distance), unit=dist_sub,
                       icon="map_marker_distance", color=qt_phase_color,
                       bar=lambda s: s.qt_progress if s.qt_phase == "TRAVELING" else None,
                       bar_color=lambda s: QT_PHASES["TRAVELING"][2])
QT_PROGRESS = Readout("JUMP", lambda s: pct(s.qt_progress), icon="progress_clock",
                      bar=lambda s: s.qt_progress,
                      bar_color=lambda s: QT_PHASES["TRAVELING"][2],
                      color=lambda s: QT_PHASES["TRAVELING"][1] if s.qt_progress else None)

QT_DEST = Readout("DESTINATION", lambda s: split_name(s.qt_destination)[0],
                  unit=lambda s: split_name(s.qt_destination)[1] if s.qt_destination else "",
                  icon="map_marker")
def _eta(s):
    if s.qt_eta is not None:
        return eta_text(s.qt_eta)
    est = s.qt_trip_estimate                # before the jump: how long it takes
    return "≈" + eta_text(est[0]) if est else None


def _eta_note(s):
    if s.qt_eta is None and s.qt_trip_estimate:
        return f"trip · {s.qt_trip_estimate[1]} jumps"
    return f"{s.qt_eta_learned} jumps" if s.qt_eta_learned else ""


QT_ETA = Readout("ETA", _eta, unit=_eta_note, icon="timer_outline")
QT_DIST = Readout("DISTANCE", lambda s: big_dist(s.qt_distance), icon="map_marker_distance")
QT_ENGAGE = b("qt_engage", "QT ENGAGE", icon="rocket_launch")
QT_ABORT = b("qt_abort", "QT ABORT", icon="cancel")

LOCATION = Readout("LOCATION", lambda s: split_name(s.location[-1])[0] if s.location else None,
                   unit=lambda s: s.location[-2] if s.location and len(s.location) > 1 else "",
                   icon="map_marker")
ARMISTICE = Readout("ARMISTICE", lambda s: None if s.armistice is None
                    else ("YES" if s.armistice else "NO"),
                    color=lambda s: ON if s.armistice else None,
                    unit=lambda s: s.jurisdiction or "", icon="shield_check")


def contract_text(s):
    c = s.contract
    if c is None:
        return None
    if c["total"]:
        return f"{c['done']}/{c['total']}"
    return "active"


def contract_sub(s):
    c = s.contract
    if c is None:
        return ""
    return c["objective"] or c["title"] or ""


CONTRACT = Readout("CONTRACT", contract_text, unit=contract_sub, icon="clipboard_text")


def stop_sub(s):
    st = s.next_stop
    if st is None:
        return ""
    return ("here: " if st.here else "") + "; ".join(st.lines())


# Game.log: the next place to go for an open contract objective (cargo etc.)
NEXT_STOP = Readout("NEXT STOP", lambda s: split_name(s.next_stop.place)[0] if s.next_stop else None,
                    unit=stop_sub, icon="map_marker_path",
                    color=lambda s: INFO if s.next_stop and not s.next_stop.here else None)
def stop_n(s, n):
    """The n-th stop after the next one (0 = next)."""
    away = [st for st in s.stops if not st.here] if s.stops else []
    return away[n] if len(away) > n else None


def stop_key(label, n):
    return Readout(label, lambda s: split_name(stop_n(s, n).place)[0] if stop_n(s, n) else None,
                   unit=lambda s: "; ".join(stop_n(s, n).lines()) if stop_n(s, n) else "",
                   icon="map_marker_path")


STOP_2 = stop_key("THEN", 1)
STOP_3 = stop_key("AFTER", 2)
STOP_4 = stop_key("THEN", 3)


# ---- managing contracts (Game.log) -------------------------------------
# The game doesn't always log a contract's end (abandoning one from the
# mobiGlas may leave no trace), so the mission page can drop one by hand.
CONFIRM_S = 3.0
_contract_pick = {"i": 0, "armed": 0.0, "note": ("", 0.0)}


def short_title(title):
    """"Member Rank - Medium Cargo Haul" -> "Medium Cargo Haul"."""
    return re.sub(r"^\w+ Rank\s*-\s*", "", (title or "").strip()) or None


def _log_contracts(s):
    ex = getattr(s, "_extras", None)
    return ex.contract_list() if ex is not None and hasattr(ex, "contract_list") else []


def _picked(s):
    cs = _log_contracts(s)
    if not cs:
        return None, 0, 0
    i = _contract_pick["i"] % len(cs)
    return cs[i], i, len(cs)


def _pick_note(text):
    _contract_pick["note"] = (text, time.monotonic())


class ContractPick(Key):
    """The contract REMOVE acts on; press for the next one."""

    def face(self, s, ctx):
        c, i, n = _picked(s)
        if c is None:
            return Face(label="CONTRACT", value="—", sub="none in log", bg=UNKNOWN, fg=MUTED,
                        icon="clipboard_list")
        _mid, title, objs = c
        big, small = split_name(short_title(title) or "contract")
        return Face(label=f"CONTRACT {i + 1}/{n}", value=big, sub=small or "press: next",
                    bg=INFO, icon="clipboard_list")

    def press(self, ctx):
        _contract_pick["i"] += 1
        _contract_pick["armed"] = 0.0


class ContractRemove(Key):
    """Drops the picked contract from the plan: press twice within CONFIRM_S."""

    def face(self, s, ctx):
        text, at = _contract_pick["note"]
        if text and time.monotonic() - at < 2.0:
            return Face(label="REMOVE", value=text, bg=PANEL, icon="check")
        c, _i, _n = _picked(s)
        if c is None:
            return Face(label="REMOVE", bg=UNKNOWN, fg=MUTED, icon="delete_outline")
        if time.monotonic() - _contract_pick["armed"] < CONFIRM_S:
            return Face(label="REMOVE?", value="press", sub="again to confirm", bg=ALERT,
                        icon="delete_alert")
        return Face(label="REMOVE", sub="press twice", bg=PANEL, icon="delete_outline")

    def press(self, ctx):
        s = getattr(ctx, "_snap", None)
        c, _i, _n = _picked(s) if s is not None else (None, 0, 0)
        if c is None:
            return
        if time.monotonic() - _contract_pick["armed"] < CONFIRM_S:
            ctx.do(lambda: s._extras.hide(c[0]))
            _contract_pick["armed"] = 0.0
            _pick_note("removed")
        else:
            _contract_pick["armed"] = time.monotonic()


class ContractRestore(Key):
    """Brings back every contract removed by hand."""

    def face(self, s, ctx):
        ex = getattr(s, "_extras", None)
        n = len(ex.prefs.hidden) if ex is not None and hasattr(ex, "prefs") else 0
        return Face(label="RESTORE", value=str(n) if n else "", sub="removed" if n else "none",
                    bg=PANEL, fg="#e6edf3" if n else MUTED, icon="restore")

    def press(self, ctx):
        s = getattr(ctx, "_snap", None)
        ex = getattr(s, "_extras", None)
        if ex is not None and hasattr(ex, "restore"):
            def back():
                n = ex.restore()
                _pick_note(f"{n} back" if n else "none")
            ctx.do(back)


def hold_text(s):
    ex = getattr(s, "_extras", None)
    cap = ex.capacity(s.ship_class) if ex is not None and hasattr(ex, "capacity") else None
    return None if cap is None else f"{cap}"


def hold_sub(s):
    st = s.next_stop
    if st is None or getattr(st, "load_after", None) is None:
        return "SCU"
    return f"SCU · {st.load_after} aboard after"


# Cargo capacity of the ship (wiki), which the stop plan fills trips to
HOLD = Readout("CARGO HOLD", hold_text, unit=hold_sub, icon="package_variant_closed")


# the route over every open contract (plan.plan_route)
def _route(s):
    r = s.route
    return r if r.stops else None


def route_sub(s):
    r = _route(s)
    if r is None:
        return ""
    pay = f" · {money(r.reward)}" if r.reward else ""
    return f"{len(r.stops)} stop{'s' if len(r.stops) != 1 else ''}{pay}"


ROUTE = Readout("ROUTE", lambda s: f"{_route(s).minutes:.0f} min" if _route(s) else None,
                unit=route_sub, icon="map_marker_distance",
                color=lambda s: WARN if _route(s) and any(lv == "caution" for lv, _ in s.route.warnings)
                else INFO if _route(s) else None)


def _here_stop(s):
    r = s.route
    return r.stops[0] if r.stops and r.stops[0].here else None


# what to do at the stop you're at: load / drop
HERE_STOP = Readout("DO HERE", lambda s: split_name(_here_stop(s).place)[0] if _here_stop(s) else None,
                    unit=lambda s: "; ".join(_here_stop(s).lines()) if _here_stop(s) else "",
                    icon="truck_delivery", color=lambda s: ON if _here_stop(s) else None)


def _rate(s):
    r = s.route
    return r.per_hour() if r.stops else None


EARNINGS = Readout("aUEC / HOUR", lambda s: money(_rate(s)) if _rate(s) else None,
                   unit=lambda s: f"{money(s.route.reward)} payout" if s.route.reward else "",
                   icon="cash_multiple")
CRIME = Readout("CRIMESTAT", lambda s: None if s.crime_stat is None else str(s.crime_stat),
                color=lambda s: ALERT if s.crime_stat else None, icon="handcuffs",
                alert=lambda s: "caution" if s.crime_stat else None)
FPS = Readout("FPS", lambda s: None if s.debug("fps") is None else f"{s.debug('fps'):.0f}",
              icon="monitor",
              color=lambda s: WARN if s.debug("fps") is not None and s.debug("fps") < 30 else None)
NET_PING = Readout("PING", lambda s: None if s.debug("network") is None
                   else f"{s.debug('network.ping_ms'):.0f}", "ms", icon="wan",
                   color=lambda s: WARN if s.debug("network") is not None
                   and s.debug("network.ping_ms") > 150 else None)


def v5(key, fallback=None):
    """`key` when the game sends 5.0 telemetry, else `fallback` (blank)."""
    return Either(key, fallback or Blank(), lambda s: s.v5)


def on_edge(key, *modes, also=None):
    """`key`, or a blank while the Edge is open showing one of `modes`
    (which already shows the same value: no need for it twice). also(s):
    a further condition for the Edge to show it."""
    def shown_there(s):
        from .. import edgectl
        return (edgectl.active and s.live and edgectl.mode(s) in modes
                and (also is None or also(s)))
    return Either(Blank(), key, shown_there)


def edge_quantum_strip(s):
    """The Edge's flight page has its quantum strip up (edge.py: in space,
    where there's no heading, or in a jump), not the compass."""
    from ..edge import has_quantum
    return (s.heading is None or s.qt_active) and has_quantum(s)


def known(key, value):
    """`key` on 5.0, or when Game.log / the screen supplied `value(s)`; else blank."""
    return Either(key, Blank(), lambda s: s.v5 or value(s) is not None)


ANN = {n: Annunciator(label, n, icon=icon) for n, label, icon in (
    ("pwr", "PWR", "power_plug"), ("wpn", "WPN", "crosshairs"), ("thr", "THR", "engine_outline"),
    ("shld", "SHLD", "shield"), ("cool", "COOL", "snowflake"), ("qdrv", "QDRV", "atom_variant"),
    ("radr", "RADR", "radar"), ("prox", "PROX", "motion_sensor"), ("hit", "HIT", "target"),
    ("misl", "MISL", "bomb"))}

LASER_UP = b("laser_up", "LASER POWER +", sub="WHEEL", icon="arrow_up_bold")
LASER_DOWN = b("laser_down", "LASER POWER −", sub="WHEEL", icon="arrow_down_bold")

PAGE = PageCycle()


# --- the Xeneon Edge, from the deck (edgectl.py) ------------------------------
MODE_RED = "#e5484d"          # the Edge mode keys' outline


class EdgeMode(Key):
    """One of the four keys down the XL's left column, outlined in red: picks
    what the Xeneon Edge shows (edgectl.py). Seated: FLIGHT, MINING, SALVAGE,
    MARKET; on foot: LOADOUT, PLACE, VITALS, MARKET. The page showing is
    filled red."""

    def __init__(self, slot):
        self.slot = slot

    def face(self, s, ctx):
        from .. import edgectl
        m = edgectl.modes(s)[self.slot]
        name, icon = edgectl.MODE_NAMES[m], edgectl.MODE_ICONS[m]
        if not edgectl.active:
            return Face(label=name, value="", sub="no Edge", bg=PANEL, fg=MUTED,
                        icon=icon, border="#6e2a2d")
        on = s is not None and edgectl.mode(s) == m
        return Face(label=name, value="", sub="EDGE ◂" if on else "",
                    bg="#7a1f24" if on else PANEL, icon=icon, border=MODE_RED,
                    icon_color="#ffffff" if on else "#ff8a8e")

    def press(self, ctx):
        from .. import edgectl
        s = getattr(ctx, "_snap", None)
        ctx.do(lambda: log.info("edge: %s (from the deck)", edgectl.choose(s, self.slot)))


EDGE_MODES = [EdgeMode(i) for i in range(4)]


class HaulShip(Key):
    """The ship the Edge plans cargo runs for: each press, the next ship of
    your cargo fleet, then back to the one you last flew. Shows its best run
    from where you are."""

    def face(self, s, ctx):
        from .. import edgectl
        ex = getattr(s, "_extras", None)
        prefs = ex.prefs if ex is not None else None
        if prefs is None or not prefs.fleet:
            return Face(label="HAUL WITH", value="—", sub="set fleet", bg=UNKNOWN, fg=MUTED,
                        icon="truck_cargo_container")
        ship = prefs.intent or prefs.ship
        m = edgectl.market
        name, best = (ship or "?").replace("_", " "), None
        if m is not None:
            for f in m.fleet:
                if f.ship == ship:
                    name, best = f.name, f.best
            if m.ship == ship and m.runs:
                best = m.runs[0]
        sub = "last flown" if not prefs.intent else ""
        if best is not None:
            sub = f"+{money(best.profit)}" + ("/SCU" if best.scu is None else "")
        return Face(label="HAUL WITH", value=name.upper(), sub=sub,
                    bg=INFO if prefs.intent else PANEL, icon="truck_cargo_container")

    def press(self, ctx):
        from .. import edgectl
        ex = getattr(getattr(ctx, "state", None), "extras", None)
        if ex is None:
            return
        ctx.do(lambda: log.info("edge: hauling with %s (from the deck)",
                                edgectl.next_ship(ex.prefs) or "the ship last flown"))


HAUL_SHIP = HaulShip()


def _fleet_ships(s):
    """(fleet ships as the Edge lists them, index of the one planned for)."""
    from .. import edgectl
    m = edgectl.market
    if m is None or not m.fleet:
        return [], None
    return m.fleet, next((i for i, f in enumerate(m.fleet) if f.selected), None)


class ShipStep(Key):
    """Bottom row of the XL while the Edge shows the market: an arrow to the
    previous (d=-1, bigger) or next (d=1, smaller) ship of your cargo fleet,
    biggest hold first; the Edge's six fleet buttons scroll to keep it in view."""

    def __init__(self, d):
        self.d = d

    def face(self, s, ctx):
        ships, _sel = _fleet_ships(s)
        icon = "arrow_left_bold" if self.d < 0 else "arrow_right_bold"
        return Face(bg=PANEL, icon=icon,
                    icon_color=INFO if len(ships) > 1 else "#3a4450")   # dim: nothing to step

    def press(self, ctx):
        ctx.command("fleet.bigger" if self.d < 0 else "fleet.smaller")


class FleetPlace(Key):
    """Between the ship keys: the ship planned for, its place in the fleet,
    and what its best run pays. Press: back to the ship last flown."""

    def face(self, s, ctx):
        ships, sel = _fleet_ships(s)
        if sel is None:
            return Face(label="HAUL WITH", value="—", sub="set fleet" if not ships else "",
                        bg=PANEL, fg=MUTED, icon="truck_cargo_container")
        f = ships[sel]
        sub = f"{sel + 1} of {len(ships)}"
        if f.best is not None:
            sub += f" · +{money(f.best.profit)}"
        return Face(label="HAUL WITH", value=f.name.upper(), sub=sub, bg=INFO,
                    icon="truck_cargo_container")

    def press(self, ctx):
        ctx.command("fleet.flown")


class UexRefresh(Key):
    """Beside the fleet keys: ask UEX for the prices again now (they're
    otherwise kept 30 minutes). Shows how old the prices are, and when it's
    asking."""

    def face(self, s, ctx):
        from .. import edgectl
        u, m = edgectl.uex, edgectl.market
        if u is None:
            return Face(label="REFRESH", value="", sub="no UEX", bg=PANEL, fg=MUTED,
                        icon="refresh")
        if u.busy:
            return Face(label="ASKING UEX", value="", bg=INFO, icon="cloud_sync")
        if u.error:
            return Face(label="REFRESH UEX", value="", sub="failed", bg=PANEL,
                        icon="cloud_alert", icon_color=ALERT)
        sub = ""
        if m is not None and m.fetched:
            age = (time.time() - m.fetched) / 60
            sub = "just now" if age < 1 else f"{age:.0f} min old"
        return Face(label="REFRESH UEX", value="", sub=sub, bg=PANEL, icon="refresh",
                    icon_color=INFO)

    def press(self, ctx):
        from .. import edgectl
        if edgectl.uex is not None:
            log.info("uex: refresh from the deck%s",
                     "" if edgectl.uex.refresh() else " (asked moments ago: skipped)")


def _market_on_edge(s):
    from .. import edgectl
    return edgectl.active and s.live and edgectl.mode(s) == "market"


MARKET_ROW = [ShipStep(-1), FleetPlace(), ShipStep(1), UexRefresh()]   # bottom row, after MARKET
BACK = Back()
_ = Blank()

# --------------------------------------------------------------------------
# System status row: the top of every ship page. Each key is one system's
# health (green ok / yellow warning / red fault) and opens that system's page.
# --------------------------------------------------------------------------


def ann_level(a):
    if a is None:
        return None
    return "bad" if a.startswith("MAJOR") else "warn" if a.startswith("MINOR") else None


def worst(*levels):
    order = ("bad", "warn", "off", "standby", "ok")
    found = [lv for lv in levels if lv]
    return min(found, key=order.index) if found else None


def power_status(system, ann, nav_standby=False):
    """Status of a powered system from its power state and caution light."""
    def status(s):
        p, a = s.power(system), s.annunciator(ann)
        if p is None and a is None:
            return None, ""
        if s.nav_mode and nav_standby and a != "MAJOR_FLASHING":
            return "standby", "NAV"
        lv = ann_level(a)
        if lv:
            return lv, "FAULT" if lv == "bad" else "CHECK"
        if p is False or (a == "OFF" and s.power("powerplants")):
            # off while flying a powered ship is a problem; parked it isn't
            return ("bad" if flying(s) and s.power("powerplants") else "off"), "OFF"
        return "ok", "ON" if p else "OK"
    return status


def fuel_level(x, warn, crit):
    if x is None:
        return None
    return "bad" if x < crit else "warn" if x < warn else "ok"


def shields_status(s):
    level, text = power_status("shield_generators", "shld", nav_standby=True)(s)
    sl = s.shield_level
    if level in ("ok", None) and sl is not None and sl <= 1.0001:
        level = worst(level, fuel_level(sl, 0.4, 0.15))
        return level, f"{sl * 100:.0f}%", sl
    return level, text


def quantum_status(s):
    q = s.qt_fuel
    x = ratio(q[0]) if q else None
    fuel = fuel_level(x, QT_WARN, QT_CRITICAL)
    a = s.annunciator("qdrv")
    ph = s.qt_phase
    level = worst(fuel, ann_level(a), "warn" if ph == "OBSTRUCTED" else None)
    if ph:
        text = QT_PHASES[ph][0] if ph in QT_PHASES else ph
        text = {"CALIBRATING": "CALIB", "COOLDOWN": "COOL", "OBSTRUCTED": "BLOCKED",
                "TRAVELING": "IN QT", "SPOOLING": "SPOOL"}.get(text, text)
        return worst(level, "ok"), text, x
    if a is None and x is None:
        return None, ""
    if not s.nav_mode:  # SCM: the quantum drive is unpowered, standing by
        return level if level in ("bad", "warn") else "standby", "SCM", x
    return worst(level, "ok"), pct(x) or "NAV", x


def fuel_status(s):
    h2 = ratio(s.instrument("hydrogen_fuel"))
    if h2 is None:
        return None, ""
    return fuel_level(h2, 0.25, 0.10), pct(h2), h2


def landing_status(s):
    if s.gear is None and s.annunciator("prox") is None:
        return None, ""
    level = worst("bad" if gear_alert(s) else None, ann_level(s.annunciator("prox")),
                  "warn" if s.gear in ("DEPLOYING", "RETRACTING") else None, "ok")
    return level, "LANDED" if s.landed else (gear_text(s) and "GEAR " + gear_text(s)) or ""


def mission_status(s):
    c = s.contract
    if c is None:
        return None, "none"
    return "ok", contract_text(s)


SYS_POWER = SystemKey("POWER", power_status("powerplants", "pwr"), "power", icon="power")
SYS_ENGINES = SystemKey("ENGINES", power_status("engines", "thr", nav_standby=True), "engines",
                        icon="engine")
SYS_SHIELDS = SystemKey("SHIELDS", shields_status, "shields", icon="shield_half_full")
SYS_WEAPONS = SystemKey("WEAPONS", power_status("weapons", "wpn", nav_standby=True), "weapons",
                        icon="crosshairs_gps")
SYS_QUANTUM = SystemKey("QUANTUM", quantum_status, "quantum", icon="atom_variant")
SYS_FUEL = SystemKey("FUEL", fuel_status, "quantum", icon="gas_station")
SYS_LANDING = SystemKey("LANDING", landing_status, "landing", icon="airplane_landing")
SYS_MISSION = SystemKey("MISSION", mission_status, "mission", icon="clipboard_text")

# Seven keys a row: the first column of the XL is the Edge's (EDGE_MODES).
# FUEL is left out (H2 has its own key), PROX is on the landing page.
SYSTEMS_ROW = [SYS_POWER, SYS_ENGINES, SYS_SHIELDS, SYS_WEAPONS, SYS_QUANTUM,
               SYS_LANDING, SYS_MISSION]
WARN_ROW = [ANN["pwr"], ANN["shld"], ANN["thr"], ANN["qdrv"], ANN["hit"],
            ANN["misl"], PAGE]

# --------------------------------------------------------------------------
# Stream Deck XL pages (4 rows x 8)
# --------------------------------------------------------------------------
PAGES = {
    "offline": [
        Text("STAREDGE", bg=INFO, icon="rocket"),
        Text("", lambda s, ctx: {"FRONT_END": "menu", "LOADING": "loading"}.get(
            s.game_state, "waiting"), icon="lan_disconnect"), _, _, _, _, _, _,
        _, _, _, _, _, _, _, _,
        _, _, _, _, _, _, _, _,
        _, _, _, _, _, _, _, PAGE,
    ],
    # --- ships -----------------------------------------------------------
    # the main ship page: stays put; the top row opens each system's page
    "flight": [
        *SYSTEMS_ROW,
        H2, QT, BOOST, v5(HULL, GMETER), CRUISE, GSAFE, COUPLED,    # speed, alt: the Edge
        FLIGHT_READY, QUANTUM, SCAN, PING, LIGHTS, GEAR, EXIT_SEAT,
        *WARN_ROW,
    ],
    # opened from QUANTUM / FUEL; stays open until BACK
    "quantum": [
        BACK, QUANTUM, QT_ENGAGE, QT_ABORT, SCAN, PING, MAP, ANN["qdrv"],
        # SPOOL and CALIBRATE turn into DISTANCE and QT FUEL once done; the
        # keys they free show jump progress and speed
        H2, known(NEXT_STOP, lambda s: s.next_stop), known(CONTRACT, lambda s: s.contract),
        known(LOCATION, lambda s: s.location),
        # the jump's readouts: on the Edge's quantum strip while it shows flight
        *[on_edge(k, "flight", also=edge_quantum_strip) for k in (
            QT_STATE, Either(QT_DIST_LIVE, QT_SPOOL, qt_spooled),
            Either(QT, QT_CAL, qt_calibrated), QT_DEST, QT_ETA,
            Either(QT_PROGRESS, QT_DIST, qt_spooled), Either(SPEED, QT, qt_calibrated))],
        on_edge(SPEED, "flight"),
        _, _, _, _,
        _, _, _, _, _, _, _, _,
    ],
    "landing": [
        BACK, GEAR, VTOL, LIGHTS, ATC, COUPLED, FLIGHT_READY, EXIT_SEAT,
        LANDED, H2, QT, ANN["prox"],
        Readout("PROX ASSIST", lambda s: onoff(s.ifcs("ifcs_proximity_assist_landing")),
                icon="motion_sensor"),
        *[on_edge(k, "flight") for k in (SPEED, RADAR_ALT, VSI)],     # the Edge's
        _, _, _, _, _, _, _, _,
        _, _, _, _, _, _, _, _,
    ],
    "mission": [
        BACK, MOBIGLAS, MAP, known(ROUTE, _route), ContractPick(), ContractRemove(),
        ContractRestore(), HOLD,
        known(HERE_STOP, _here_stop), known(NEXT_STOP, lambda s: s.next_stop),
        known(STOP_2, lambda s: stop_n(s, 1)), known(STOP_3, lambda s: stop_n(s, 2)),
        known(STOP_4, lambda s: stop_n(s, 3)), known(CONTRACT, lambda s: s.contract),
        known(EARNINGS, _rate), _,
        known(LOCATION, lambda s: s.location), known(ARMISTICE, lambda s: s.armistice),
        v5(CRIME), QT_DEST, _, _, _, _,
        _, _, _, _, _, _, _, _,
    ],
    "mining_ship": [
        *SYSTEMS_ROW,
        *[on_edge(k, "mining") for k in (H2, QT)], BOOST, on_edge(SHIP, "mining"),
        DECOY, NOISE, QUANTUM,       # speed, radar alt: the Edge
        b("mining_mode", "MINING MODE", icon="pickaxe"),
        b("laser_mode", "FRACTURE / EXTRACT", sub="RMB", icon="swap_horizontal_bold"),
        LASER_UP, LASER_DOWN, SCAN, PING, EXIT_SEAT,
        *WARN_ROW,
    ],
    "salvage_ship": [
        *SYSTEMS_ROW,
        *[on_edge(k, "salvage") for k in (H2, QT)], BOOST, on_edge(SHIP, "salvage"),
        DECOY, NOISE, QUANTUM,       # speed, radar alt: the Edge
        b("salvage_mode", "SALVAGE MODE", icon="magnet"),
        SCAN, PING, COUPLED, VTOL, _, EXIT_SEAT,
        *WARN_ROW,
    ],
    "gunner": [
        WEAPONS, DECOY, NOISE, _, _, _, _, EXIT_SEAT,
        SHIP, SPEED, HEALTH, _, _, _, _, _,
        ANN["shld"], ANN["hit"], ANN["misl"], _, _, _, _, _,
        _, _, _, _, _, _, _, PAGE,
    ],
    "ground": [
        POWER, ENGINES, LIGHTS, _, _, _, _, EXIT_SEAT,
        SPEED, H2, SHIP, HEALTH, _, _, _, _,
        _, _, _, _, _, _, _, _,
        _, _, _, _, _, _, _, PAGE,
    ],
    # --- on foot ---------------------------------------------------------
    "on_foot": [
        MOBIGLAS, MAP, INVENTORY, FLASHLIGHT, HELD, HEALTH, OXYGEN, UEC,
        TEMP, AIR, HEART, HUNGER, THIRST,
        Readout("STATE", lambda s: (s.locomotion or "").replace("_", " ") or None,
                icon="account"), HAUL_SHIP, _,
        known(LOCATION, lambda s: s.location), known(ARMISTICE, lambda s: s.armistice),
        known(CONTRACT, lambda s: s.contract), v5(CRIME),
        known(NEXT_STOP, lambda s: s.next_stop), _, v5(FPS), v5(NET_PING),
        _, _, _, _, _, _, _, PAGE,
    ],
    "fps_combat": [
        b("reload", "RELOAD", icon="autorenew"), FLASHLIGHT, INVENTORY, MOBIGLAS,
        HELD, HEALTH, OXYGEN, MAP,
        TEMP, AIR, HEART, _, _, _, _, _,
        _, _, _, _, _, _, _, _,
        _, _, _, _, _, _, _, PAGE,
    ],
    "fps_mining": [
        b("tool_mode", "FRACTURE / EXTRACT", sub="RMB", icon="swap_horizontal_bold"),
        FLASHLIGHT, INVENTORY, MOBIGLAS, HELD, HEALTH, OXYGEN, MAP,
        LASER_UP, LASER_DOWN, TEMP, AIR, HEART, _, _, _,
        _, _, _, _, _, _, _, _,
        _, _, _, _, _, _, _, PAGE,
    ],
    "fps_tool": [
        b("tool_mode", "TOOL MODE", sub="RMB", icon="swap_horizontal_bold"),
        FLASHLIGHT, INVENTORY, MOBIGLAS, HELD, HEALTH, OXYGEN, MAP,
        TEMP, AIR, HEART, _, _, _, _, _,
        _, _, _, _, _, _, _, _,
        _, _, _, _, _, _, _, PAGE,
    ],
}
PAGE_ORDER = list(PAGES)
SHIP_PAGES = {"flight", "quantum", "landing", "mining_ship", "salvage_ship", "gunner",
              "ground"}


def relevant_pages(s):
    """Pages that fit what you're doing, best first. auto_page shows the
    first; the page key and dial 1 cycle through these only."""
    if not s.live or s.game_state in ("FRONT_END", "LOADING"):
        return ["offline"]
    if not (s.seated and s.in_vehicle):
        kind = s.held_kind
        if kind == "mining":
            return ["fps_mining", "on_foot"]
        if kind in ("tractor", "salvage", "healing"):
            return ["fps_tool", "on_foot"]
        if kind in ("weapon", "medgun"):
            return ["fps_combat", "on_foot"]
        return ["on_foot"]
    if s.crew_role == "GUNNER":
        return ["gunner"]
    if s.vehicle_type in ("GROUND", "GRAVLEV"):
        return ["ground"]
    # One steady main page per ship (no switching on quantum or altitude: that
    # made the deck flick back and forth); the system keys open the rest.
    role = {"mining": "mining_ship", "salvage": "salvage_ship"}.get(ship_role(s))
    return [role, "flight"] if role else ["flight"]


def auto_page(s):
    return relevant_pages(s)[0]


def show_backdrop(s, page):
    """Draw the ship's silhouette (ships/<class>.png) behind these pages."""
    return page in SHIP_PAGES


# --------------------------------------------------------------------------
# Stream Deck +: armament and countermeasures only (same on every page)
# --------------------------------------------------------------------------


def wsettings(s, name):
    w = s.raw("weapons", "settings")
    return None if w is None else getattr(w, name)


def weapons_ready(s):
    """(ready, total) for ship weapons in the current preset, or None."""
    w = s.raw("weapons")
    if w is None or not len(w.weapons):
        return None
    ws = [x for x in w.weapons if x.contained_in_preset] or list(w.weapons)
    return sum(1 for x in ws if x.ready_to_fire), len(ws)


def ready_text(s):
    r = weapons_ready(s)
    return None if r is None else f"{r[0]}/{r[1]}"


def ready_alert(s):
    r = weapons_ready(s)
    if r is None or not s.power("weapons"):
        return None
    return "caution" if r[0] < r[1] else None


def preset_text(s):
    w = s.raw("weapons")
    if w is None:
        return None
    return w.preset_name or (f"#{w.preset_index + 1}" if w.preset_index or len(w.weapons) else None)


def cm_count(kind):
    return lambda s: s.countermeasures(kind)


def cm_alert(kind, low=3):
    def alert(s):
        n = s.countermeasures(kind)
        if n is None or not s.in_vehicle:
            return None
        return "critical" if n == 0 else "caution" if n <= low else None
    return alert


def cm_text(kind):
    return lambda s: None if s.countermeasures(kind) is None else str(s.countermeasures(kind))


CM_DECOY = b("decoy", "DECOY", icon="flare", state_text=cm_text("DECOY"), alert=cm_alert("DECOY"))
CM_NOISE = b("noise", "NOISE", icon="sine_wave", state_text=cm_text("NOISE"),
             alert=cm_alert("NOISE"))
GIMBAL = b("gimbal", "GIMBAL LOCK", lit=lambda s: wsettings(s, "gimbals_locked"),
           icon="crosshairs")
MISSILES = b("missile_mode", "MISSILES", sub="MMB", icon="rocket_launch_outline")
PRESET = b("weapon_preset", "PRESET", icon="layers", state_text=preset_text)
READY = Readout("READY", ready_text, icon="crosshairs_gps", alert=ready_alert,
                color=lambda s: ON if (weapons_ready(s) or (0, 1))[0] == (weapons_ready(s)
                                                                          or (0, 1))[1] else None)
ARM_WEAPONS = b("power_weapons", "WEAPONS", lit=lambda s: s.power("weapons"), icon="pistol")

# Pilot notices (gear, hits, missile lock, low fuel, armistice, contracts, ...)
# take over the + touch strip for a few seconds; touch it to dismiss. See
# notices.py for the events and their levels. False: the strip shows only dials.
NOTICES = True

PLUS_KEYS = [
    ARM_WEAPONS, GIMBAL, PRESET, MISSILES,
    CM_DECOY, CM_NOISE, ANN["wpn"], ANN["misl"],
]


def plus_keys_for(page):
    return PLUS_KEYS


def _press(bind, hold=0.08):
    return lambda ctx: _send(ctx, bind, hold)


def _send(ctx, bind, hold=0.05):
    """Press a named bind (game action or key). False if neither is available."""
    kb = ctx.keyboard
    if hasattr(kb, "press"):
        if not BINDS.get(bind) and not kb.game_action(bind):
            return False
        kb.press(bind, BINDS.get(bind), hold)
        return True
    if BINDS.get(bind):
        kb.send(BINDS[bind], hold)
        return True
    return False


def _available(ctx, bind):
    kb = ctx.keyboard
    return bool(BINDS.get(bind) or (hasattr(kb, "game_action") and kb.game_action(bind)))


def _count_value(kind):
    return lambda s, ctx: None if s.countermeasures(kind) is None else str(s.countermeasures(kind))


# Telemetry doesn't report decoy burst size or missiles per salvo, so the dials
# send the game's controls and briefly show what was sent ("burst +1"); the
# panel otherwise shows what telemetry does know (counts, missile light).
FEEDBACK_S = 1.5
_feedback = {}       # dial name -> (text, time)


def _note(name, text):
    _feedback[name] = (text, time.monotonic())


def _shown(name, fallback):
    def value(s, ctx):
        text, at = _feedback.get(name, ("", 0.0))
        return text if time.monotonic() - at < FEEDBACK_S else fallback(s, ctx)
    return value


def _stepper(name, what, up, down, reset=None):
    """Turn: send `up`/`down` once per detent. With `down` unbound, turning
    left sends `reset` instead (once)."""
    def turn(ctx, amount):
        bind = up if amount > 0 else down
        if amount < 0 and not _available(ctx, bind) and reset and _available(ctx, reset):
            _send(ctx, reset)
            _note(name, f"{what} reset")
            return
        if not _available(ctx, bind):
            _note(name, "unbound")
            return
        for _i in range(abs(amount)):
            _send(ctx, bind)
        _note(name, f"{what} {'+' if amount > 0 else '−'}{abs(amount)}")
    return turn


PLUS_DIALS = [
    Dial("DECOY", _shown("decoy", _count_value("DECOY")), push=_press("decoy"),
         turn=_stepper("decoy", "burst", "decoy_burst_up", "decoy_burst_down"),
         sub="turn: burst · push: launch", icon="flare"),
    Dial("NOISE", _count_value("NOISE"), push=_press("noise"), sub="push: launch",
         icon="sine_wave"),
    PingDial(AUTO_PING),          # was WEAPONS: push auto ping on / off, turn: how often
    Dial("MISSILES", _shown("missiles", lambda s, ctx: missile_text(s)),
         turn=_stepper("missiles", "salvo", "missiles_up", "missiles_down", "missiles_reset"),
         push=_press("missile_mode"), sub="turn: salvo · push: mode",
         icon="rocket_launch_outline"),
]


def missile_text(s):
    """5.0: missile mode from the operator mode; else the MISL light."""
    if s.operator_mode and s.in_vehicle and s.operator_mode != "INACTIVE":
        return "armed" if s.operator_mode == "MISSILE" else "guns mode"
    return (s.annunciator("misl") or "").replace("_", " ").lower() or None


# --------------------------------------------------------------------------
# Sub-pages: opened from the systems row, left with BACK or after
# SUBPAGE_TIMEOUT s without a key press. Telemetry doesn't report power pips
# or (on LIVE) shield faces, so these keys send controls without a state.
# --------------------------------------------------------------------------
POWER_PAGES = {"engines", "shields", "weapons", "power"}  # the dials set pips here
SUBPAGES = POWER_PAGES | {"hud"}                          # close after SUBPAGE_TIMEOUT
SUBPAGE_TIMEOUT = 20.0
HOLD_MAX = 0.45      # the game turns a press held past 0.25 s into max / min

PIP_ICONS = {"weapons": "crosshairs_gps", "engines": "engine", "shields": "shield_half_full"}
PIP_NAMES = {"weapons": "WPN", "engines": "ENG", "shields": "SHLD"}


def pips(sys):
    """{op: key} for a system's power pips."""
    n = PIP_NAMES[sys]
    return {
        "up": b(f"pips_{sys}_up", f"{n} +", icon="plus_box", sub=BINDS[f"pips_{sys}_up"].upper()),
        "down": b(f"pips_{sys}_down", f"{n} −", icon="minus_box",
                  sub=BINDS[f"pips_{sys}_down"].upper()),
        "max": b(f"pips_{sys}_max", f"{n} MAX", icon="arrow_collapse_up", hold=HOLD_MAX,
                 sub="hold " + BINDS[f"pips_{sys}_max"].upper()),
        "min": b(f"pips_{sys}_min", f"{n} MIN", icon="arrow_collapse_down", hold=HOLD_MAX,
                 sub="hold " + BINDS[f"pips_{sys}_min"].upper()),
    }


PIPS = {sys: pips(sys) for sys in PIP_NAMES}
PIPS_RESET = b("pips_reset", "RESET PIPS", icon="scale_balance")
PWR_THR_DOWN = b("power_throttle_down", "POWER −", icon="speedometer_slow")
PWR_THR_UP = b("power_throttle_up", "POWER +", icon="speedometer")


def face_key(bind, label, icon):
    return b(bind, label, icon=icon)


SH_FRONT = face_key("shield_front", "FRONT", "arrow_up_bold")
SH_BACK = face_key("shield_back", "REAR", "arrow_down_bold")
SH_LEFT = face_key("shield_left", "LEFT", "arrow_left_bold")
SH_RIGHT = face_key("shield_right", "RIGHT", "arrow_right_bold")
SH_TOP = face_key("shield_top", "TOP", "arrow_collapse_up")
SH_BOTTOM = face_key("shield_bottom", "BOTTOM", "arrow_collapse_down")
SH_RESET = face_key("shield_reset", "EVEN", "shield_sync")


def power_row(sys, toggle, status):
    p = PIPS[sys]
    return [BACK, toggle, p["up"], p["down"], p["max"], p["min"], PIPS_RESET, status]


def other_pips(sys):
    """+ / − for the two other systems."""
    out = []
    for other in PIP_NAMES:
        if other != sys:
            out += [PIPS[other]["up"], PIPS[other]["down"]]
    return out


PAGES.update({
    "power": [
        BACK, POWER, FLIGHT_READY, PIPS_RESET, PWR_THR_DOWN, PWR_THR_UP, ANN["pwr"], ANN["cool"],
        *[PIPS[sys][op] for sys in PIP_NAMES for op in ("up", "down")], _, _,
        *[PIPS[sys][op] for sys in PIP_NAMES for op in ("max", "min")], _, _,
        _, _, _, _, _, _, _, _,
    ],
    # faces laid out as seen from above: FRONT ahead, REAR behind; TOP / BOTTOM aside
    "shields": [
        *power_row("shields", SHIELDS, v5(SHIELD_LVL, ANN["shld"])),
        _, _, SH_FRONT, _, _, SH_TOP, _, ANN["hit"],
        _, SH_LEFT, SH_RESET, SH_RIGHT, _, _, _, _,
        _, _, SH_BACK, _, _, SH_BOTTOM, _, _,
    ],
    "engines": [
        *power_row("engines", ENGINES, BOOST),
        PWR_THR_DOWN, PWR_THR_UP, COUPLED, CRUISE, GSAFE, SPEED, ANN["thr"], ANN["cool"],
        *other_pips("engines"), _, _, _, _,
        _, _, _, _, _, _, _, _,
    ],
    "weapons": [
        *power_row("weapons", WEAPONS, READY),
        GIMBAL, PRESET, MISSILES, CM_DECOY, CM_NOISE, ANN["wpn"], ANN["misl"], ANN["hit"],
        *other_pips("weapons"), _, _, _, _,
        _, _, _, _, _, _, _, _,
    ],
})


def edge_column(keys):
    """A page of 4 rows x 8 with the Edge mode keys down the first column.
    Rows already 7 keys wide get them as they are; an 8-key row gives up a
    blank (the first), or, with none, its last key, which moves to the first
    blank further down the page."""
    n = 7 if len(keys) == 28 else 8          # pages drawn 7 wide already
    rows = [list(keys[i:i + n]) for i in range(0, len(keys), n)]
    out, spill = [], []
    for row in rows:
        if len(row) == 8:
            blank = next((i for i, k in enumerate(row) if k is _), None)
            if blank is not None:
                row.pop(blank)
            else:
                spill.append(row.pop())
        out.append(row)
    for row in out:
        for i, k in enumerate(row):
            if spill and k is _:
                row[i] = spill.pop(0)
    if spill:
        log.warning("edge column: no room for %d key(s)", len(spill))
    out[-1][:len(MARKET_ROW)] = [Either(m, k, _market_on_edge)
                                 for m, k in zip(MARKET_ROW, out[-1])]
    return [k for slot, row in zip(EDGE_MODES, out) for k in (slot, *row)]


def xl_keys(page, side="left"):
    """A page's keys as they go on the XL: PAGES has the Edge mode keys in the
    first column; side "right" puts them in the last, the rest one to the left."""
    keys = PAGES.get(page, [])
    if side != "right":
        return keys
    return [k for i in range(0, len(keys), 8) for k in (*keys[i + 1:i + 8], keys[i])]


def _pip_dial(sys):
    n = PIP_NAMES[sys]
    return Dial(n + " PIPS", _shown("pips_" + sys, lambda s, ctx: "turn ±"),
                turn=_stepper("pips_" + sys, n, f"pips_{sys}_up", f"pips_{sys}_down"),
                push=lambda ctx, sys=sys: (_send(ctx, f"pips_{sys}_max", HOLD_MAX),
                                           _note("pips_" + sys, f"{n} max")),
                sub="turn: pips · push: max", icon=PIP_ICONS[sys])


POWER_DIALS = [
    _pip_dial("weapons"), _pip_dial("engines"), _pip_dial("shields"),
    Dial("POWER", _shown("power_thr", lambda s, ctx: "turn ±"),
         turn=_stepper("power_thr", "power", "power_throttle_up", "power_throttle_down"),
         push=lambda ctx: (_send(ctx, "pips_reset"), _note("power_thr", "pips reset")),
         sub="turn: throttle · push: reset", icon="lightning_bolt"),
]


# --- HUD: the overlay's panels, from a page of their own (serverhud.py) ------
def _overlay_off():
    from .. import serverhud
    return not serverhud.enabled


class HudKey(Key):
    """On every XL page, left of the page key: opens the HUD page (and, on
    it, closes it). Grey and inert when the overlay isn't running."""

    def face(self, s, ctx):
        from .. import serverhud
        if _overlay_off():
            return Face(label="HUD", sub="overlay off", bg=UNKNOWN, fg=MUTED,
                        icon="monitor_eye", icon_color=MUTED)
        here = ctx.page_name == "hud"
        lit = serverhud.shown or serverhud.route_shown
        return Face(label="HUD", sub="◂ close" if here else "open ▸", bg=INFO,
                    icon="monitor_eye", icon_color="#ffffff" if lit else None)

    def press(self, ctx):
        if _overlay_off():
            return
        if ctx.page_name == "hud":
            ctx.set_auto()
        else:
            ctx.set_manual("hud")
            _players_if_new(ctx)


class HudToggle(Key):
    """Turns one of the overlay's panels on and off."""

    def __init__(self, label, icon, is_on, toggle, value=lambda: ""):
        self.label, self.icon = label, icon
        self.is_on, self.toggle, self.value = is_on, toggle, value

    def face(self, s, ctx):
        if _overlay_off():
            return Face(label=self.label, sub="overlay off", bg=UNKNOWN, fg=MUTED,
                        icon=self.icon, icon_color=MUTED)
        on = self.is_on()
        return Face(label=self.label, value=self.value() if on else "",
                    sub="on HUD" if on else "hidden", bg=INFO if on else PANEL,
                    fg="#ffffff" if on else MUTED, icon=self.icon,
                    icon_color="#ffffff" if on else None)

    def press(self, ctx):
        if not _overlay_off():
            ctx.do(self.toggle)


class HudSwap(Key):
    """Puts the route and server panels on each other's side."""

    def face(self, s, ctx):
        from .. import serverhud
        if _overlay_off():
            return Face(label="SWAP SIDES", sub="overlay off", bg=UNKNOWN, fg=MUTED,
                        icon="swap_horizontal", icon_color=MUTED)
        r = serverhud.side()
        return Face(label="SWAP SIDES", value="◂ ROUTE" if r == "left" else "ROUTE ▸",
                    sub=f"server {serverhud.side(server=True)}", bg=PANEL,
                    icon="swap_horizontal")

    def press(self, ctx):
        from .. import serverhud
        if not _overlay_off():
            ctx.do(serverhud.swap)


class HudFocus(Key):
    """Steps through the contracts (all, 1, 2, ... all) whose objectives the
    route panel shows on a card of their own. `step` +1: the big key, showing
    the pick; -1: back."""

    def __init__(self, step):
        self.step = step

    @staticmethod
    def _pick(s):
        """(contracts, index of the pick or None)."""
        from .. import serverhud
        cs = _log_contracts(s)
        ids = [c[0] for c in cs]
        return cs, (ids.index(serverhud.focus) if serverhud.focus in ids else None)

    def face(self, s, ctx):
        icon = "format_list_checks" if self.step > 0 else "chevron_left"
        if _overlay_off():
            return Face(label="OBJECTIVES" if self.step > 0 else "PREV", sub="overlay off",
                        bg=UNKNOWN, fg=MUTED, icon=icon, icon_color=MUTED)
        cs, i = self._pick(s)
        if not cs:
            return Face(label="OBJECTIVES" if self.step > 0 else "PREV", value="—",
                        sub="no contracts", bg=UNKNOWN, fg=MUTED, icon=icon)
        if self.step < 0:
            return Face(label="PREV", sub="contract", bg=PANEL, icon="chevron_left")
        if i is None:
            return Face(label="OBJECTIVES", value="ALL", sub=f"{len(cs)} contracts",
                        bg=PANEL, icon=icon)
        _mid, title, objs = cs[i]
        big, _small = split_name(short_title(title) or "contract")
        return Face(label=f"OBJECTIVES {i + 1}/{len(cs)}", value=big,
                    sub=f"{len(objs)} open", bg=INFO, icon=icon, icon_color="#ffffff")

    def press(self, ctx):
        from .. import serverhud
        s = getattr(ctx, "_snap", None)
        if _overlay_off() or s is None:
            return
        cs, i = self._pick(s)
        if not cs:
            ctx.do(lambda: serverhud.set_focus(None))
            return
        n = len(cs) + 1                    # the contracts, then "all"
        cur = len(cs) if i is None else i
        j = (cur + self.step) % n
        ctx.do(lambda: serverhud.set_focus(None if j == len(cs) else cs[j][0]))


PLAYERS_OLD = "#3fb950"        # the HUD's green


def _mix(a, b, f):
    """The colour f (0..1) of the way from a to b ("#rrggbb")."""
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) * (1 - f) + int(b[i:i + 2], 16) * f):02x}"
                         for i in (1, 3, 5))


PLAYERS_FADE_S = 2 * 3600      # a reading greys out over this long


def _age_text(at):
    m = int((time.time() - at) // 60)
    if m < 1:
        return "now"
    return f"{m} min" if m < 60 else f"{m // 60}h {m % 60:02d}m"


class PlayersKey(Key):
    """Player counts (shard and server) from r_displayinfo, read when
    pressed: the info shows for about a second (players.py)."""

    def face(self, s, ctx):
        from .. import players, serverhud
        icon = "account_group"
        if players.busy:
            return Face(label="PLAYERS", value="\u2026", sub="reading", bg=INFO, icon=icon)
        if not ctx.keyboard.enabled or not s.live:
            return Face(label="PLAYERS", sub="game / keys off", bg=UNKNOWN, fg=MUTED,
                        icon=icon, icon_color=MUTED)
        last = serverhud.players
        if last is None:
            why = players.note()
            if why != "press to read":
                return Face(label="PLAYERS", sub=why, bg=UNKNOWN, fg=MUTED, icon=icon,
                            icon_color=MUTED)
            return Face(label="PLAYERS", value="", sub=why, bg=PLAYERS_OLD, icon=icon,
                        outline=True)
        # the button goes the other way from the counts on the HUD: those fade from
        # green to grey over 2 h, it fades from grey to green, to be pressed again
        f = min(1.0, max(0.0, (time.time() - last["at"]) / PLAYERS_FADE_S))
        bg = _mix(PANEL, PLAYERS_OLD, f)
        # the count fades like the HUD's, till it would blend into the button
        fg = _mix(PLAYERS_OLD, "#8b949e", f) if f < 0.2 else "#ffffff"
        return Face(label="PLAYERS", value=str(last["shard"]),
                    sub=f"srv {last['server']} \u00b7 {_age_text(last['at'])}",
                    bg=bg, fg=fg, icon=icon, outline=f >= 0.2)

    def press(self, ctx):
        s = getattr(ctx, "_snap", None)
        if ctx.keyboard.enabled and s is not None and s.live:
            ctx.command("hud.players")


def _sh(name):
    from .. import serverhud
    return getattr(serverhud, name)


def _dbg(path):
    from .. import serverhud
    return lambda s: serverhud._value(s, path)


def _lvl(v, warn, alert, low_bad=False):
    if v is None:
        return None
    if low_bad:
        return ALERT if v < alert else WARN if v < warn else None
    return ALERT if v > alert else WARN if v > warn else None


def _fmt(get, spec):
    return lambda s: None if get(s) is None else format(get(s), spec)


def _hitches_text(s):
    from .. import serverhud
    n = serverhud.hitches_last_minute()
    if n is not None:
        return str(n)
    total = _dbg("server.hitch_count")(s)
    return None if total is None else str(total)


def _hitches_sub(s):
    from .. import serverhud
    return "last min" if serverhud.hitches_last_minute() is not None else "total"


def _vram(s):
    used, budget = _dbg("vram.used_mb")(s), _dbg("vram.budget_mb")(s)
    return used / budget if used is not None and budget else None


_srv_fps, _ping, _loss = _dbg("server.fps"), _dbg("network.ping_ms"), _dbg("network.packet_loss_percent")
_fps, _gpu = _dbg("fps"), _dbg("gpu_ms")
def _players_if_new(ctx):
    """Read the player counts when there's no reading for this shard yet:
    pulling up the HUD on a new server does that once."""
    from .. import players, serverhud
    if serverhud.players is None and serverhud.connected() and players.can_read():
        PlayersKey().press(ctx)


class HudServer(HudToggle):
    """The server health panel on / off; turning it on also reads the player
    counts when there's none for this shard yet."""

    def press(self, ctx):
        if _overlay_off():
            return
        ctx.do(lambda: self.toggle() and _players_if_new(ctx))


HUD_SERVER = HudServer("SERVER", "server", lambda: _sh("shown"),
                       lambda: _sh("toggle")(), value=lambda: "panel")
HUD_ROUTE = HudToggle("ROUTE", "map_marker_path", lambda: _sh("route_shown"),
                      lambda: _sh("toggle_route")(), value=lambda: "contracts")
HUD_SWAP = HudSwap()


class HudScan(HudToggle):
    """The scan signature panel on / off (scanhud.py); it needs OCR."""

    def face(self, s, ctx):
        from .. import scanhud
        if not _overlay_off() and not scanhud.enabled:
            return Face(label=self.label, sub="needs OCR", bg=UNKNOWN, fg=MUTED,
                        icon=self.icon, icon_color=MUTED)
        return super().face(s, ctx)


def _scan(name):
    from .. import scanhud
    return getattr(scanhud, name)


HUD_SCAN = HudScan("SCAN", "radar", lambda: _scan("shown"), lambda: _scan("toggle")(),
                   value=lambda: "minerals")
SRV_FPS = Readout("SERVER FPS", _fmt(_srv_fps, ".0f"), icon="server",
                  color=lambda s: _lvl(_srv_fps(s), 20, 10, low_bad=True))
SRV_PING = Readout("PING", _fmt(_ping, ".0f"), "ms", icon="wan",
                   color=lambda s: _lvl(_ping(s), 100, 200))
SRV_LOSS = Readout("PACKET LOSS", _fmt(_loss, ".1f"), "%", icon="lan_disconnect",
                   color=lambda s: _lvl(_loss(s), 0, 2))
SRV_HITCH = Readout("HITCHES", _hitches_text, _hitches_sub, icon="pulse")
PC_FPS = Readout("YOUR FPS", _fmt(_fps, ".0f"), icon="monitor",
                 color=lambda s: _lvl(_fps(s), 30, 20, low_bad=True))
PC_GPU = Readout("GPU", _fmt(_gpu, ".1f"), "ms", icon="expansion_card")
PC_VRAM = Readout("VRAM", lambda s: pct(_vram(s)), icon="chart_line", bar=_vram,
                  color=lambda s: _lvl(_vram(s), 0.85, 0.95))


def _region(what):
    """The server's region from the shard's name (region.py), once on a server."""
    from .. import region, serverhud
    return lambda s: getattr(region, what)(serverhud.latest().get("shard"))


class RegionKey(Readout):
    """The server's region; while joining, how long that takes (joinwatch.py)."""

    def face(self, s, ctx):
        from .. import joinwatch
        j = joinwatch.current.model()
        if j is None:
            return super().face(s, ctx)
        if j["level"] == "error":
            return Face(label="LAST ERROR", value=j["title"].split()[-1], sub="see SERVER", bg=WARN, icon=self.icon)
        return Face(label="JOINING", value=joinwatch.clock(j["secs"]),
                    sub={"joining": "", "slow": "slow", "lock": "see SERVER"}[j["level"]],
                    bg={"joining": INFO, "slow": WARN, "lock": ALERT}[j["level"]], icon=self.icon)


SRV_REGION = RegionKey("REGION", _region("label"), lambda s: _region("place")(s) or "", icon="map_marker")

PAGES["hud"] = [        # 7 wide: edge_column adds the Edge keys
    BACK, HUD_ROUTE, HUD_SERVER, HUD_SWAP, HUD_SCAN, HudFocus(-1), HudFocus(1),
    SRV_FPS, SRV_PING, SRV_LOSS, SRV_HITCH, PlayersKey(), SRV_REGION, _,
    PC_FPS, PC_GPU, PC_VRAM, _, _, _, _,
    _, _, _, _, _, _, _,
]

PAGES = {name: edge_column(keys) for name, keys in PAGES.items()}


ANN_RANK = {"MAJOR_FLASHING": 4, "MAJOR_ON": 3, "MINOR_FLASHING": 2, "MINOR_ON": 1}


class WorstAnnunciator(Key):
    """Two annunciators on one key: whichever is the more serious, else the
    first, labelled with both (the full ship pages, where HUD took MISL's key)."""

    def __init__(self, a, b):
        self.a, self.b = a, b

    def face(self, s, ctx):
        ra = ANN_RANK.get(s.annunciator(self.a.name), 0)
        rb = ANN_RANK.get(s.annunciator(self.b.name), 0)
        if rb > ra:
            return self.b.face(s, ctx)
        f = self.a.face(s, ctx)
        return f if ra else replace(f, label=f"{self.a.label} · {self.b.label}")


HUD = HudKey()
HUD_SLOT = 30            # bottom row, left of the page key (8 wide; col 0 = Edge keys)


def _place_hud(keys):
    """HUD in its slot; the key there moves to a free slot (bottom row
    first), or, with none, MISL joins HIT on one key."""
    keys = list(keys)
    moved, keys[HUD_SLOT] = keys[HUD_SLOT], HUD
    if moved is _:
        return keys
    free = [i for i in range(len(keys) - 1, 0, -1) if keys[i] is _ and i % 8]
    if free:
        keys[free[0]] = moved
    elif moved is ANN["misl"] and ANN["hit"] in keys:
        keys[keys.index(ANN["hit"])] = WorstAnnunciator(ANN["hit"], ANN["misl"])
    else:
        log.warning("hud key: no room for %s", type(moved).__name__)
    return keys


PAGES = {name: _place_hud(keys) for name, keys in PAGES.items()}


def dials_for(page):
    """On the power sub-pages the dials set pips; elsewhere countermeasures and weapons."""
    return POWER_DIALS if page in POWER_PAGES else PLUS_DIALS
