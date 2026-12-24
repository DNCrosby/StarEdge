"""Game state built from telemetry frames, and a read-only Snapshot of it
with friendly accessors for layout.py.

A frame can carry only some sections, so each section keeps its last value.
A section not seen for STALE_S seconds counts as absent (for example the
vehicle after you leave the seat).
"""
import logging
import math
import re
import threading
import time
from collections import deque

from . import whereabouts

SECTIONS = ("vehicle", "weapons", "actor", "force_feedback", "turret", "game")
STALE_S = 1.5
LIVE_S = 3.0
_ID_SUFFIX = re.compile(r"_\d{9,}$")
log = logging.getLogger(__name__)
# Lights keep changing for a moment after leaving NAV mode; stay in NAV
# handling this long after the quantum drive powers down.
NAV_GRACE_S = 3.0


def has_field(msg, field):
    """The schema has this field (5.0 fields are missing from 4.10 schemas)."""
    return field in msg.DESCRIPTOR.fields_by_name


def enum_name(msg, field):
    """Short enum name, e.g. 'DEPLOYED' for VEHICLE_COMPONENT_DEPLOYMENT_STATE_DEPLOYED."""
    fd = msg.DESCRIPTOR.fields_by_name[field]
    v = getattr(msg, field)
    ev = fd.enum_type.values_by_number.get(v)
    if ev is None:
        return str(v)
    prefix = re.sub(r"(?<!^)(?=[A-Z])", "_", fd.enum_type.name).upper() + "_"
    return ev.name[len(prefix):] if ev.name.startswith(prefix) else ev.name


class GameState:
    def __init__(self, extras=None, screen=None, jumps=None):
        self.extras = extras            # gamelog.LogExtras or None
        self.screen = screen            # ocr.ScreenExtras or None
        self.jumps = jumps              # qtlog.Recorder or None (logs quantum jumps)
        self.lock = threading.Lock()
        self.sections = {}           # name -> (message, time)
        self.events = deque(maxlen=50)  # (time, event name)
        self.last_frame = 0.0
        self.status = "starting"
        self.frames = 0
        # Last non-zero QT fuel per ship. The game sends 0 while the quantum
        # drive is unpowered (SCM mode), so keep the last real reading.
        self.last_qt = {}
        self._qt_logged = None     # (class, qdrv light, fuel reported?)
        self.qd_on_at = 0.0        # last time the quantum drive was powered (NAV mode)
        # NAV mode on LIVE (no master_mode field): switching to NAV powers the
        # shields down (shield_generators and shield_emitters off) and SCM
        # powers them up again; checked on LIVE 4.10 in a Drake Ironclad. Only
        # trusted for ships whose shields have been seen powered, so a ship
        # without shields doesn't read as always in NAV.
        self._shielded = set()     # ship classes seen with shields powered
        self.nav_by_power = False
        self._lights = None        # last annunciator states, for logging changes
        self.heading = HeadingUnits()
        self.orbit = OrbitProbe()
        self.dest_names = DestNames()
        self.speed_probe = SignProbe("speed", "m/s", what="the speed wheel shows reverse")
        self.g_probe = SignProbe("g", "G", still=0.05, what="the G wheel shows negative G")

    def apply(self, frame):
        now = time.monotonic()
        with self.lock:
            self.last_frame = now
            self.frames += 1
            for name in SECTIONS:
                if has_field(frame, name) and frame.HasField(name):
                    msg = getattr(frame, name)
                    copy = type(msg)()
                    copy.CopyFrom(msg)
                    self.sections[name] = (copy, now)
            if frame.HasField("vehicle"):
                st = frame.vehicle.state
                q = st.flight.instruments.quantum_fuel
                if q > 0 and st.name:
                    self.last_qt[_ID_SUFFIX.sub("", st.name)] = q
                self._log_qt(st, q)
                self._track_lights(st, now)
                self._track_mode(st)
                self.heading.observe(st.flight.instruments.heading, now)
                self.orbit.observe(st.flight.instruments, now)
                self.speed_probe.observe(st.flight.instruments.speed, now)
                gm = st.flight.instruments.g_meter
                self.g_probe.observe(gm.current if st.flight.instruments.HasField("g_meter")
                                     else None, now)
            if frame.HasField("events"):
                for ev in frame.events.events:
                    self.events.append((now, enum_name(ev, "type")))

    def set_status(self, status):
        with self.lock:
            self.status = status

    def _track_mode(self, st):
        """NAV / SCM from the shields' power (see __init__)."""
        if not has_field(st, "power") or not st.HasField("power"):
            return
        pw = st.power
        shields = getattr(pw, "shield_generators", False) or getattr(pw, "shield_emitters", False)
        if shields:
            self._shielded.add(st.class_name)
        nav = bool(pw.powerplants) and not shields and st.class_name in self._shielded
        if nav != self.nav_by_power:
            log.info("mode: %s (shields %s)", "NAV" if nav else "SCM",
                     "off" if not shields else "on")
            self.nav_by_power = nav

    def _track_lights(self, st, now):
        a = st.annunciators
        states = {}
        for fd in a.DESCRIPTOR.fields:
            v = fd.enum_type.values_by_number.get(getattr(a, fd.name))
            states[fd.name] = v.name.rsplit("_STATE_", 1)[-1] if v else "?"
        if states.get("qdrv") not in (None, "OFF", "UNSPECIFIED", "?"):
            self.qd_on_at = now
        if states != self._lights:
            old = self._lights or {}
            log.info("lights: %s", " ".join(f"{k}={v}" for k, v in states.items()
                                             if old.get(k) != v))
            self._lights = states

    def _log_qt(self, st, q):
        """Log quantum fuel / drive changes, to find out when the game reports
        QT fuel (it sends 0 in some states)."""
        try:
            light = st.annunciators.DESCRIPTOR.fields_by_name["qdrv"].enum_type \
                .values_by_number[st.annunciators.qdrv].name.rsplit("_STATE_", 1)[-1]
        except (KeyError, AttributeError):
            light = "?"
        key = (st.class_name, light, q > 0)
        if key != self._qt_logged:
            self._qt_logged = key
            log.info("quantum: ship=%s QDRV light=%s quantum_fuel=%s", st.class_name, light,
                     f"{q:.4g}" if q > 0 else "0 (not reported)")

    def snapshot(self):
        now = time.monotonic()
        with self.lock:
            fresh = {n: m for n, (m, t) in self.sections.items() if now - t < STALE_S}
            snap = Snapshot(fresh, list(self.events), now - self.last_frame < LIVE_S,
                            self.status, now)
            snap._last_qt = dict(self.last_qt)
            snap._heading_scale = self.heading.scale
            snap._orbit_vsi = self.orbit.vsi_live(now)
            snap.nav_mode = bool(fresh.get("vehicle")) and (
                self.nav_by_power or now - self.qd_on_at < NAV_GRACE_S)
        # 5.0 reports the master mode itself: use it instead of the guess
        mm = snap.master_mode
        if mm is not None:
            snap.nav_mode = mm == "NAVIGATION" or snap.qt_state in ("ALIGNING", "TRAVELING")
        if self.extras is not None:
            snap.log_held = self.extras.held()
            snap.log_world = self.extras.world()
            snap._extras = self.extras
        if self.screen is not None:
            snap.screen = self.screen.values()
            self.dest_names.observe(snap)
        snap._dest_names = self.dest_names.names
        if self.jumps is not None:
            snap._jumps = self.jumps
            self.jumps.observe(snap)
        return snap


class HeadingUnits:
    """Works out whether the game sends heading in degrees or radians (not
    yet checked in game). Degrees until shown otherwise: any value past 2*pi
    settles it as degrees for good; radians only after HEADING_PROBE_S of
    headings that swing over most of a circle without ever passing 2*pi.
    HeadingUnits.FORCE forces one."""

    FORCE = None             # "deg" or "rad" to skip the detection

    def __init__(self):
        self.scale = 1.0         # multiply by this to get degrees
        self.decided = False
        self.lo = self.hi = None
        self.seen_s = 0.0
        self._last = None

    def observe(self, h, now):
        if self.FORCE:
            self.scale = 1.0 if self.FORCE == "deg" else 180 / math.pi
            return
        if self.decided or not h or not math.isfinite(h):
            self._last = None
            return
        if self._last is None:
            log.info("heading: first value %.4g", h)
        else:
            self.seen_s += min(0.5, now - self._last)
        self._last = now
        self.lo = h if self.lo is None else min(self.lo, h)
        self.hi = h if self.hi is None else max(self.hi, h)
        if abs(h) > 2 * math.pi + 0.01:
            self.decided, self.scale = True, 1.0
            log.info("heading: degrees (saw %.1f)", h)
        elif self.seen_s > HEADING_PROBE_S and self.hi - self.lo > 4.0:
            self.decided, self.scale = True, 180 / math.pi
            log.warning("heading: looks like radians (%.2f..%.2f over %.0f s); converting",
                        self.lo, self.hi, self.seen_s)


HEADING_PROBE_S = 120


class SignProbe:
    """Logs whether a reading the Edge shows below zero ever goes negative
    (the speed wheel shows reverse, the G wheel negative G, but the game may
    only send sizes). '<name>: negative' the first time; otherwise a reminder
    after each SPEED_LOG_S of it moving that it hasn't yet, with the range."""

    def __init__(self, name, unit, still=0.5, what="the Edge's wheel shows it"):
        self.name, self.unit, self.still, self.what = name, unit, still, what
        self.lo = self.hi = None
        self.negative = False
        self.moving_s = 0.0
        self._last = None
        self._next_log = SPEED_LOG_S

    def observe(self, v, now):
        if self.negative or v is None or not math.isfinite(v) or abs(v) < self.still:
            self._last = None
            return
        if self._last is not None:
            self.moving_s += min(0.5, now - self._last)
        self._last = now
        self.lo = v if self.lo is None else min(self.lo, v)
        self.hi = v if self.hi is None else max(self.hi, v)
        if v < 0:
            self.negative = True
            log.info("%s: negative values sent (saw %.1f %s): %s", self.name, v, self.unit,
                     self.what)
        elif self.moving_s >= self._next_log:
            self._next_log += SPEED_LOG_S
            log.info("%s: never negative yet (%.1f..%.1f %s over %.0f s)",
                     self.name, self.lo, self.hi, self.unit, self.moving_s)


SPEED_LOG_S = 300

ATMOSPHERE_TOP_M = 20_000   # above this (or with no altitude) and no air: out of atmosphere
ORBIT_LOG_S = 60            # a summary line this often while out of atmosphere
ORBIT_VSI_HOLD_S = 10       # vertical speed counts as sent if it moved this recently


def out_of_atmosphere(density, altitude):
    """No air density, and no altitude or above any atmosphere. (Density
    alone isn't enough: a game build or the demo that doesn't send it reads
    0 everywhere.) On LIVE altitude has no 'not sent' marker, so a missing
    one reads exactly 0: with no air, that's not sea level."""
    return (density is not None and abs(density) < 1e-6
            and (altitude is None or altitude == 0 or altitude > ATMOSPHERE_TOP_M))


class OrbitProbe:
    """Finds out what the game sends out of atmosphere (in orbit, in space):
    does vertical speed move there, is there an altitude or radar altitude?
    Logs it ("orbit:" lines) when you leave the atmosphere, every
    ORBIT_LOG_S while out, and when you're back. The flight path indicator
    on the Edge shows only while vertical speed is seen moving (vsi_live)."""

    def __init__(self):
        self.out = False
        self.since = self.logged = 0.0
        self.vsi_moved_at = None
        self._reset()

    def _reset(self):
        self.n = self.vsi_nonzero = self.alt_n = self.ralt_n = 0
        self.vsi_lo = self.vsi_hi = None

    def observe(self, ins, now):
        density = ins.atmospheric_density if has_field(ins, "atmospheric_density") else None
        alt = None
        if has_field(ins, "altitude") and _present(ins, "altitude"):
            alt = ins.altitude if abs(ins.altitude) < 1e30 else None
        out = out_of_atmosphere(density, alt)
        vsi = ins.vertical_speed_indicator if has_field(ins, "vertical_speed_indicator") \
            else None
        if out and not self.out:
            self.out, self.since, self.logged = True, now, now
            self._reset()
            log.info("orbit: out of atmosphere (density %s, altitude %s, radar altitude %s, "
                     "vertical speed %s, speed %.0f)", _g(density), _g(alt),
                     _g(ins.radar_altitude), _g(vsi), ins.speed)
        elif not out and self.out:
            self._summary(now, "back in atmosphere after")
            self.out = False
            self.vsi_moved_at = None
        if not self.out:
            return
        self.n += 1
        if alt:                   # LIVE sends 0 for 'none'
            self.alt_n += 1
        if ins.radar_altitude and abs(ins.radar_altitude) < 1e30:
            self.ralt_n += 1
        if vsi is not None and abs(vsi) > 0.01:
            self.vsi_nonzero += 1
            self.vsi_moved_at = now
            self.vsi_lo = vsi if self.vsi_lo is None else min(self.vsi_lo, vsi)
            self.vsi_hi = vsi if self.vsi_hi is None else max(self.vsi_hi, vsi)
        if now - self.logged >= ORBIT_LOG_S:
            self.logged = now
            self._summary(now, "out of atmosphere for")

    def _summary(self, now, what):
        n = max(1, self.n)
        vs = (f"vertical speed moved in {self.vsi_nonzero}/{n} frames "
              f"({self.vsi_lo:+.1f}..{self.vsi_hi:+.1f} m/s)" if self.vsi_nonzero
              else f"vertical speed always 0 ({n} frames)")
        log.info("orbit: %s %.0f s: %s; altitude in %d, radar altitude in %d frames",
                 what, now - self.since, vs, self.alt_n, self.ralt_n)

    def vsi_live(self, now):
        return (self.out and self.vsi_moved_at is not None
                and now - self.vsi_moved_at < ORBIT_VSI_HOLD_S)


def _g(x):
    return "none" if x is None else f"{x:.4g}"


def _present(msg, name):
    """Sent: for an optional field, set; a plain field always counts."""
    try:
        return msg.HasField(name)
    except ValueError:          # no presence tracking: plain proto3 field
        return True


def _get(msg, path):
    """Walk 'a.b.c'; None if a message field along the way is unset, or the
    schema doesn't have it (5.0 fields on a 4.10 schema)."""
    for part in path.split("."):
        if msg is None:
            return None
        fd = msg.DESCRIPTOR.fields_by_name.get(part)
        if fd is None:
            return None
        if fd.message_type is not None and not fd.is_repeated:
            if not msg.HasField(part):
                return None
        elif fd.has_presence and not msg.HasField(part):
            return None
        msg = getattr(msg, part)
    return msg


UNNAMED_DEST = "Quantum target"    # set, but no name for it yet


def _numeric(name):
    """An entity id ('991536367468'), not a place name."""
    return str(name).strip().isdigit()


class DestNames:
    """Names for quantum destinations the game gives only as a number: the
    HUD label over the target's distance (ocr qt_target_label), taken while
    spooling, calibrating or jumping (lined up on the target, so the marker
    under the crosshair is the destination's)."""
    KEEP = 64
    PHASES = ("SPOOLING", "CALIBRATING", "ALIGNING", "READY", "TRAVELING")

    def __init__(self):
        self.names = {}

    def observe(self, snap):
        key = snap.qt_dest_id
        label = snap.screen.get("qt_target_label")
        if not key or not label or snap.qt_phase not in self.PHASES:
            return
        if self.names.get(key) != label:
            log.info("quantum destination %s: %s (from the HUD)", key, label)
            self.names[key] = label
            while len(self.names) > self.KEEP:
                self.names.pop(next(iter(self.names)))


class Snapshot:
    """What layout.py sees. Every accessor returns None when the game didn't
    send that value, so keys can show 'unknown' instead of a wrong state."""

    def __init__(self, sections, events, live, status, now):
        self.log_held = (None, None)   # from gamelog, when enabled
        self.log_world = {}            # gamelog: armistice, jurisdiction, location, qt_target
        self._extras = None            # gamelog.LogExtras, for contracts and stops
        self.screen = {}               # ocr: values read off the screen, e.g. qt_state
        self._last_qt = {}
        self._dest_names = {}          # DestNames: quantum destination id -> HUD label
        self._jumps = None             # qtlog.Recorder: past jumps, for ETAs
        self._heading_scale = 1.0      # degrees per unit of the heading field
        self._orbit_vsi = False        # OrbitProbe: vertical speed moving out of atmosphere
        self.nav_mode = False   # quantum drive powered (NAV / quantum travel), with grace
        self._s = sections
        self.events = events
        self.live = live
        self.status = status
        self.now = now

    # ---- raw access -------------------------------------------------------
    def raw(self, section, path=None):
        msg = self._s.get(section)
        return msg if path is None or msg is None else _get(msg, path)

    def v(self, path):
        """Value under vehicle.state, e.g. s.v('flight.instruments.speed')."""
        return self.raw("vehicle", "state." + path)

    def a(self, path):
        """Value under actor, e.g. s.a('vitals.health')."""
        return self.raw("actor", path)

    def _enum(self, section, path):
        parent, _, field = path.rpartition(".")
        msg = self.raw(section, parent) if parent else self._s.get(section)
        if msg is None or not has_field(msg, field):
            return None
        if msg.DESCRIPTOR.fields_by_name[field].has_presence and not msg.HasField(field):
            return None
        name = enum_name(msg, field)
        return None if name == "UNSPECIFIED" else name

    def recent_event(self, name, within=3.0):
        return any(n == name and self.now - t < within for t, n in self.events)

    # ---- actor ------------------------------------------------------------
    @property
    def locomotion(self):   # ON_FOOT, EVA, SEATED or None
        return self._enum("actor", "state.locomotion")

    @property
    def crew_role(self):    # PILOT, GUNNER, CREW or None
        return self._enum("actor", "state.crew_role")

    @property
    def seated(self):
        return self.locomotion == "SEATED"

    @property
    def seat(self):
        return self.a("state.seat_name") or None

    @property
    def uec(self):
        return self.a("state.uec_balance")

    def _gauge(self, g):
        if g is None:
            return None
        return g.current / g.max if g.max else g.current

    @property
    def health(self):       # 0..1
        return self._gauge(self.a("vitals.health"))

    @property
    def oxygen(self):       # 0..1
        return self._gauge(self.a("vitals.oxygen"))

    # ---- vehicle ----------------------------------------------------------
    @property
    def in_vehicle(self):
        return self._s.get("vehicle") is not None and bool(self.v("name"))

    @property
    def ship_name(self):
        n = self.v("name")
        return _ID_SUFFIX.sub("", n).replace("_", " ") if n else None

    @property
    def gear(self):         # RETRACTED, DEPLOYING, DEPLOYED, RETRACTING or None
        return self._enum("vehicle", "state.flight.state.gear")

    @property
    def vtol(self):
        return self._enum("vehicle", "state.flight.state.vtol")

    @property
    def landed(self):
        return self.v("flight.state.is_landed") if self.v("flight.state") else None

    @property
    def lights(self):
        return self.v("lights_enabled") if self.in_vehicle else None

    def instrument(self, name):
        return self.v("flight.instruments." + name)

    @property
    def speed(self):
        return self.instrument("speed")

    def _alt(self, name):
        a = self.instrument(name)
        return None if a is None or abs(a) > 1e30 else a

    @property
    def altitude(self):
        return self._alt("altitude")

    @property
    def radar_altitude(self):
        return self._alt("radar_altitude")

    @property
    def vertical_speed(self):   # m/s, + climbing
        return self.instrument("vertical_speed_indicator")

    @property
    def out_of_atmosphere(self):
        """In a ship with no air density outside and no altitude (or above
        ATMOSPHERE_TOP_M): where the game's HUD has no flight path ladder."""
        if not self.in_vehicle:
            return False
        return out_of_atmosphere(self.instrument("atmospheric_density"), self.altitude)

    @property
    def flight_path_angle(self):
        """Degrees above (+) or below (-) the local horizon that you're
        moving, from vertical speed and speed; only out of atmosphere and
        while the game is seen sending vertical speed there (OrbitProbe).
        None otherwise."""
        if not (self._orbit_vsi and self.out_of_atmosphere):
            return None
        vsi, spd = self.vertical_speed, self.speed
        if vsi is None or not spd or abs(spd) < 1.0:
            return None
        return math.degrees(math.asin(max(-1.0, min(1.0, vsi / abs(spd)))))

    @property
    def heading(self):
        """Compass heading 0..360 degrees, or None when the game doesn't send
        one (the field has no 'not sent' marker, so exactly 0 counts as not
        sent; real headings are never exactly 0.0)."""
        h = self.instrument("heading")
        if not h or not math.isfinite(h):
            return None
        return (h * self._heading_scale) % 360

    @property
    def g_load(self):
        g = self.instrument("g_meter")
        return None if g is None else g.current

    def power(self, system):
        """engines, shield_generators, weapons, ... -> True/False/None"""
        p = self.v("power")
        return None if p is None else getattr(p, system)

    def ifcs(self, setting):
        """ifcs_coupled, ifcs_g_safe, ifcs_cruise_mode, ... -> True/False/None
        (None when the ship doesn't have the setting)."""
        av = self.v("flight.settings." + setting)
        if av is None or not av.enabled:
            return None
        return av.active

    def annunciator(self, name):
        """pwr, wpn, thr, shld, cool, qdrv, radr, prox, hit, misl ->
        NOMINAL, OFF, MINOR_FLASHING, MINOR_ON, MAJOR_FLASHING, MAJOR_ON or None"""
        return self._enum("vehicle", "state.annunciators." + name)

    def countermeasures(self, kind):
        """'DECOY' or 'NOISE' -> count or None"""
        w = self._s.get("weapons")
        if w is None:
            return None
        for cm in w.countermeasures:
            if enum_name(cm, "type") == kind:
                return cm.amount
        return None

    # ---- ship identity and hand (context for page selection) ---------------
    @property
    def ship_class(self):
        """e.g. 'DRAK_Ironclad', 'ANVL_Arrow' (no entity id)."""
        c = self.v("class_name") or self.v("name")
        return _ID_SUFFIX.sub("", c) if c else None

    @property
    def vehicle_type(self):  # SPACESHIP, GROUND, GRAVLEV, BOAT or None
        return self._enum("vehicle", "state.type")

    @property
    def held(self):
        """(item class, multitool module class) in the right hand, or (None, None).
        Telemetry first (weapons list while on foot, unverified on LIVE), then
        Game.log."""
        if not self.seated:
            w = self._s.get("weapons")
            if w is not None and len(w.weapons):
                return _ID_SUFFIX.sub("", w.weapons[0].name), None
        return self.log_held

    @property
    def held_kind(self):
        """What's in hand, broadly: 'mining', 'tractor', 'salvage', 'healing'
        (multitool or dedicated tool), 'medgun', 'weapon', or None."""
        cls, module = self.held
        if not cls:
            return None
        c = (module or cls).lower()
        for key, kind in (("mining", "mining"), ("tractor", "tractor"),
                          ("salvage", "salvage"), ("repair", "salvage"),
                          ("healing", "healing"), ("medgun", "medgun")):
            if key in c:
                return kind
        if c.startswith(("drink", "food", "crlf_consumable")) or "consumable" in c:
            return None
        return "weapon"

    @property
    def qt_fuel(self):
        """(ratio, live) for quantum fuel: live=True when the game reports it
        now; (last reading, False) while the drive is unpowered; or None."""
        q = self.instrument("quantum_fuel")
        if q:
            return q, True
        q = self.screen.get("qt_fuel") if self.in_vehicle else None   # HUD (ocr), LIVE
        if q is not None:
            return q, True
        name = self.v("name")
        last = self._last_qt.get(_ID_SUFFIX.sub("", name)) if name else None
        return (last, False) if last else None

    # ---- 5.0 additions (all None on 4.10, or while the game doesn't send them)
    @property
    def v5(self):
        """The game speaks the 5.0 telemetry (master mode, quantum travel, ...)."""
        v = self._s.get("vehicle") or self._s.get("actor")
        if v is None:
            return False
        return has_field(v.state, "master_mode" if self._s.get("vehicle") else "operator_mode")

    @property
    def master_mode(self):      # NAVIGATION, SCM, STEALTH or None
        return self._enum("vehicle", "state.master_mode.mode")

    @property
    def master_spooled(self):
        m = self.v("master_mode")
        return None if m is None else m.spooled

    # the screen's (ocr) quantum phases, as telemetry's quantum states
    _PHASE_STATE = {"SPOOLING": "ALIGNING", "CALIBRATING": "ALIGNING",
                    "OBSTRUCTED": "ALIGNING", "READY": "IDLE"}
    QT_ACTIVE_PHASES = ("SPOOLING", "CALIBRATING", "OBSTRUCTED", "READY", "TRAVELING",
                        "COOLDOWN")

    def _screen_phase(self):
        if not self.in_vehicle or self.v("quantum_travel") is not None:
            return None
        # QT EXIT in the key hints means travelling, whatever the status bar
        # says (it reads READY in travel); but spooling, calibrating or cooling
        # on the status bar is newer than a held-over travel reading
        bar = self.screen.get("qt_state")
        if bar in ("SPOOLING", "CALIBRATING", "COOLDOWN", "OBSTRUCTED"):
            return bar
        return self.screen.get("qt_travel") or bar

    @property
    def qt_state(self):         # OFF, IDLE, ALIGNING, TRAVELING, COOLDOWN or None
        """Telemetry (5.0), else read off the screen (ocr) while in a ship."""
        st = self._enum("vehicle", "state.quantum_travel.state")
        if st is None:
            ph = self._screen_phase()
            st = self._PHASE_STATE.get(ph, ph)
        return st

    @property
    def qt_phase(self):
        """The quantum drive's step, finer than qt_state: SPOOLING, CALIBRATING,
        OBSTRUCTED, READY, TRAVELING, COOLDOWN, IDLE, OFF or None. From the
        screen on LIVE; worked out from the spool / calibration ratios on 5.0."""
        ph = self._screen_phase()
        if ph is not None or self.v("quantum_travel") is None:
            return ph
        st = self._enum("vehicle", "state.quantum_travel.state")
        spool = self._qt("spool_ratio") or 0
        cal = self._qt("calibration_ratio") or 0
        if st == "ALIGNING":
            return "SPOOLING" if spool < 0.999 else "CALIBRATING" if cal < 0.999 else "READY"
        if st == "IDLE":
            return "READY" if spool >= 0.999 and cal >= 0.999 \
                else "SPOOLING" if spool > 0 else "IDLE"
        return st

    def _qt(self, field):
        return self.v("quantum_travel." + field)

    @property
    def qt_spool(self):
        """0..1: telemetry, else the screen's "SPOOLING n%", else full once the
        screen shows a later step (the percentage is gone by then)."""
        v = self._qt("spool_ratio")
        if v is not None or not self.in_vehicle:
            return v
        v = self.screen.get("qt_spool")
        if v is None and self._screen_phase() in ("CALIBRATING", "READY", "TRAVELING"):
            return 1.0
        return v

    @property
    def qt_calibration(self):
        """0..1: telemetry, else the screen's "CALIBRATING n%", else full when
        the screen shows READY or travelling."""
        v = self._qt("calibration_ratio")
        if v is not None or not self.in_vehicle:
            return v
        v = self.screen.get("qt_calibration")
        if v is None and self._screen_phase() in ("READY", "TRAVELING"):
            return 1.0
        return v

    @property
    def qt_cooldown(self):      # 0..1, the screen's "COOLING n%" (LIVE)
        return self.screen.get("qt_cooldown") if self._screen_phase() == "COOLDOWN" else None

    @property
    def qt_dest_id(self):
        """The quantum destination's id when the game gives only a number for
        it (5.0 telemetry and Game.log both do, for most places), else None."""
        d = self._qt("destination")
        if d is not None:
            name = d.display_name or d.id or ""
            return name if _numeric(name) else None
        logged = self.log_world.get("qt_target") if self.in_vehicle else None
        return logged if logged and _numeric(logged) else None

    @property
    def qt_destination(self):
        """A name for the quantum destination: telemetry (5.0), else the one
        last selected (Game.log). Where those give only a number, the label
        over the target's distance on the HUD (ocr), remembered for that
        destination once read while spooling or jumping (DestNames), else
        UNNAMED_DEST."""
        d = self._qt("destination")
        if d is not None:
            name = d.display_name or d.id or None
            if name and not _numeric(name):
                return name
        elif not self.in_vehicle:
            return None
        logged = None if d is not None else self.log_world.get("qt_target")
        if logged and not _numeric(logged) and logged != "nav marker":
            return logged
        key = self.qt_dest_id
        if key and key in self._dest_names:
            return self._dest_names[key]
        label = self.screen.get("qt_target_label") if self.in_vehicle else None
        if label:
            return label
        if key:
            return UNNAMED_DEST
        return logged

    @property
    def qt_eta_game(self):
        """Seconds: telemetry, else from the target distance falling (ocr).
        0 (no jump under way) is None."""
        v = self._qt("eta_seconds")
        if v is None and self.in_vehicle:
            v = self.screen.get("qt_eta")
        return v if v else None

    def _qt_fit(self):
        j = self._jumps
        return j.model.get(self.ship_class) if j is not None and self.in_vehicle else None

    @property
    def qt_eta(self):
        """Seconds left in the jump: from this ship's logged jumps (qtlog) where
        they've estimated better than the game, else the game's (qt_eta_game)."""
        game = self.qt_eta_game
        f = self._qt_fit()
        if f is None or self.qt_phase != "TRAVELING" or not (f.beats_game or not game):
            return game
        cur = self._jumps.current()
        if cur is None:
            return game
        t0, d0 = cur
        return max(0.0, f.trip_s(d0) - (time.monotonic() - t0))

    @property
    def qt_eta_learned(self):
        """(jumps behind it) when qt_eta comes from this ship's logged jumps, else None."""
        f = self._qt_fit()
        if f is None or self.qt_phase != "TRAVELING" or self._jumps.current() is None:
            return None
        return f.n if (f.beats_game or not self.qt_eta_game) else None

    @property
    def qt_trip_estimate(self):
        """(seconds, jumps behind it): how long a jump to the target would take,
        before jumping, from this ship's logged jumps; None without enough."""
        f = self._qt_fit()
        d = self.qt_distance
        if f is None or not d or self.qt_phase == "TRAVELING":
            return None
        return f.trip_s(d), f.n

    @property
    def qt_distance(self):
        """Metres: telemetry, else the target marker's distance (ocr)."""
        v = self._qt("remaining_distance_m")
        return self.screen.get("qt_target") if v is None and self.in_vehicle else v

    @property
    def qt_progress(self):
        """0..1 of the current jump done (ocr, from the distance at its start)."""
        return self.screen.get("qt_progress") if self.in_vehicle else None

    @property
    def qt_active(self):
        """Spooling, aligning or travelling."""
        return self.qt_phase in self.QT_ACTIVE_PHASES

    @property
    def shield_level(self):     # as sent (expected 0..1)
        sh = self.v("shields")
        return None if sh is None else sh.level

    @property
    def shield_faces(self):
        sh = self.v("shields")
        return None if sh is None or not len(sh.faces) else list(sh.faces)

    @property
    def hull(self):             # as sent (expected 0..1)
        return self.v("health")

    @property
    def operator_mode(self):    # FLIGHT, COMBAT, MISSILE, MINING, SALVAGE, SCANNING, ... or None
        return self._enum("actor", "state.operator_mode")

    @property
    def location(self):
        """Place names, widest first (e.g. ['Stanton', 'Hurston', 'Lorville'])."""
        loc = self.a("state.location")
        if loc is None:
            here = self.log_world.get("location")      # Game.log: last known place
            return [here] if here else None
        names = [n.display_name or n.id for n in loc.hierarchy if n.display_name or n.id]
        w = self._extras.whereabouts() if self._extras is not None else None
        if w and w["phase"] == whereabouts.APPROACH and not any(whereabouts.specific(n) for n in names):
            names.append(w["place"])           # the game names it only once you're in its zone
        return names or None

    @property
    def jurisdiction(self):
        j = self.a("state.location.jurisdiction")
        if j is None:
            return self.log_world.get("jurisdiction")
        return j.display_name or j.id or None

    @property
    def armistice(self):
        loc = self.a("state.location")
        return self.log_world.get("armistice") if loc is None else loc.armistice_zone

    @property
    def contract(self):
        """dict(title, giver, objective, done, total, ends_at_ms) or None."""
        d = self.a("state.tracked_contract.details")
        if d is None:
            return self._log_contract()
        return {"title": d.title or None, "giver": d.giver_name or None,
                "objective": (d.current_objective.text or None)
                if d.HasField("current_objective") else None,
                "done": d.objectives_completed, "total": d.objectives_total,
                "ends_at_ms": d.ends_at_unix_ms if d.HasField("ends_at_unix_ms") else None}

    def _log_contract(self):
        """The newest contract from Game.log, in contract()'s format."""
        if self._extras is None:
            return None
        contracts = self._extras.contracts()
        if not contracts:
            return None
        title, open_objs = contracts[-1]
        return {"title": title, "giver": None,
                "objective": open_objs[0].summary() if open_objs else None,
                "done": None, "total": None, "ends_at_ms": None}

    @property
    def stops(self):
        """Places to go for open contract objectives (Game.log), in route
        order: [plan.PlannedStop]."""
        return self.route.stops

    @property
    def route(self):
        """The plan over every open contract (plan.Route; empty without Game.log)."""
        if self._extras is None:
            from .plan import Route
            return Route()
        return self._extras.route(self.location, ship=self.ship_class)

    @property
    def next_stop(self):
        """The first stop that isn't where you are, else the one you're at."""
        stops = self.stops
        away = [st for st in stops if not st.here]
        return (away or stops or [None])[0]

    @property
    def crime_stat(self):
        st = self.a("state")
        return st.crime_stat if st is not None and has_field(st, "crime_stat") else None

    @property
    def game_state(self):       # FRONT_END, LOADING, IN_GAME or None
        return self._enum("game", "state")

    @property
    def menu_open(self):
        g = self._s.get("game")
        return None if g is None else g.menu_open

    def debug(self, path):
        """game.debug values, e.g. s.debug('fps'), s.debug('network.ping_ms')."""
        return self.raw("game", "debug." + path)
