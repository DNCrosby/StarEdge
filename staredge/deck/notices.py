"""Pilot notices for the Stream Deck + touch strip: something just happened
(gear moving, taking hits, missile lock, low fuel, armistice, contract done,
...), shown across the strip for a few seconds, then the dials come back.

Sources, all compared tick to tick (NoticeBoard.update):
- telemetry: gear, landing, NAV / SCM, coupled, the ship's warning lights
  (HIT, PROX, MISL, SHLD, PWR, ...), systems switching off in flight, fuel
  levels, your health / oxygen / heart rate; on 5.0 also hull and shield
  damage and CrimeStat;
- the quantum drive's steps (telemetry on 5.0, the screen reader on LIVE);
- Game.log: HUD notifications (armistice, jurisdiction, restricted area, low
  fuel, contracts, ...) and fatal collisions (gamelog.LogExtras.events).

Levels: "info" (blue, a few seconds), "caution" (amber, longer), "critical"
(red, flashing, stays while the condition lasts). Touching the strip while a
notice shows dismisses it instead of pushing a dial.
"""
import re
import time
from dataclasses import dataclass, field

from ..plan import just_taken

DURATION = {"info": 3.0, "caution": 5.0, "critical": 6.0}
RANK = {"info": 0, "caution": 1, "critical": 2}
MAX_QUEUE = 6
REPEAT_S = 8.0         # the same notice again within this is merged, not repeated
ARRIVAL_S = 12.0       # "at Seraphim: drop ..., load ...": long enough to read and act on
ROUTE_S = 8.0          # "route updated" after taking a contract
LOG_RECENT_S = 15.0    # Game.log events older than this (read at start-up) are ignored


@dataclass
class Notice:
    text: str
    sub: str = ""
    level: str = "info"
    icon: str | None = None
    key: str = ""                  # same key: replaces the older one
    at: float = field(default_factory=time.monotonic)
    until: float = 0.0
    active: object = None          # active(s) -> bool: keep showing while true (critical)

    def __post_init__(self):
        if not self.until:
            self.until = self.at + DURATION[self.level]
        self.key = self.key or self.text


# ---- warning lights ---------------------------------------------------------
ANN_TEXT = {
    "hit": ("TAKING HITS", "target"),
    "prox": ("PROXIMITY", "motion_sensor"),
    "misl": ("MISSILE", "bomb"),
    "shld": ("SHIELDS", "shield_alert"),
    "pwr": ("POWER", "flash_alert"),
    "thr": ("THRUSTERS", "engine_off"),
    "cool": ("COOLING", "snowflake_alert"),
    "qdrv": ("QUANTUM DRIVE", "atom_variant"),
    "radr": ("RADAR", "radar"),
    "wpn": ("WEAPONS", "crosshairs"),
}
NAV_EXPECTED = {"thr", "shld", "cool", "wpn"}   # NAV mode turns these down on purpose


def _ann_rank(st):
    if not st:
        return 0
    return 2 if st.startswith("MAJOR") else 1 if st.startswith("MINOR") else 0


# ---- Game.log notifications: prefix -> (text, level, icon, sub from the rest) --
LOG_NOTES = [
    ("Entering Armistice Zone", "ARMISTICE", "info", "shield_check", "combat prohibited"),
    ("Leaving Armistice Zone", "LEAVING ARMISTICE", "caution", "shield_off", "weapons free"),
    ("Entered Monitored Space", "MONITORED SPACE", "info", "eye", ""),
    ("Exited Monitored Space", "LEFT MONITORED SPACE", "caution", "eye_off", "no comm array"),
    ("Entering Restricted Area", "RESTRICTED AREA", "critical", "alert_octagon", "turn back"),
    ("Restricted Area", "RESTRICTED AREA", "critical", "alert_octagon", "turn back"),
    ("Leaving Restricted Area", "LEFT RESTRICTED AREA", "info", "check", ""),
    ("Low Fuel", "LOW FUEL", "caution", "gas_station", ""),
    ("Heal:", "HEALTH LOW", "critical", "account_injury", "use a MedPen"),
    ("Stamina", "HEART RATE HIGH", "caution", "heart_pulse", "rest"),
    ("Incapacitated", "INCAPACITATED", "critical", "account_injury", ""),
    ("Quantum Travel: Your destination is obstructed", "QT OBSTRUCTED", "caution",
     "atom_variant", "clear the path"),
    ("Contract Accepted", "CONTRACT ACCEPTED", "info", "clipboard_text", None),
    ("Contract Complete", "CONTRACT COMPLETE", "info", "clipboard_check", None),
    ("Contract Failed", "CONTRACT FAILED", "caution", "clipboard_alert", None),
    ("Objective Complete", "OBJECTIVE DONE", "info", "check", None),
    ("New Objective", "NEW OBJECTIVE", "info", "clipboard_list", None),
    ("Hangar Request Completed", "HANGAR READY", "info", "garage", ""),
    ("A Refinery Work Order has been Completed", "REFINERY DONE", "info", "factory", None),
]
_JURISDICTION = re.compile(r"^Entered (.+?) Jurisdiction")


def log_notice(text):
    """Notice for a Game.log HUD notification, or None for tutorial hints and
    the like."""
    head, _, rest = text.partition(":")
    rest = rest.strip().rstrip(":").strip()
    for prefix, title, level, icon, sub in LOG_NOTES:
        if text.startswith(prefix):
            return Notice(title, rest if sub is None else sub, level, icon, key="log:" + title)
    m = _JURISDICTION.match(text)
    if m:
        return Notice("JURISDICTION", m[1], "info", "gavel", key="log:jurisdiction")
    return None


# ---- the board -----------------------------------------------------------------
def _ratio(x):
    return x if x is not None and 0 <= x <= 1.0001 else None


def _crossed(prev, cur, *levels):
    """The lowest of `levels` that the value fell through, or None."""
    if prev is None or cur is None:
        return None
    hit = [lv for lv in levels if prev >= lv > cur]
    return min(hit) if hit else None


class NoticeBoard:
    """Watches snapshots and keeps the notices to show."""

    def __init__(self):
        self.queue = []            # [Notice], newest last
        self._prev = None
        self._log_seq = 0
        self._recent = {}          # key -> monotonic time last posted
        self._route_mids = None    # contracts in the route last tick (None: not seen yet)
        self._route_warn = set()
        self._reminded = set()         # contracts whose reminder was shown
        self._at_stop = None       # place of the stop you were last told about

    # ---- posting ---------------------------------------------------------
    def post(self, n):
        now = n.at
        last = self._recent.get(n.key)
        self._recent[n.key] = now
        for old in self.queue:
            if old.key == n.key:
                # same thing again: refresh it instead of stacking
                old.text, old.sub, old.level, old.icon = n.text, n.sub, n.level, n.icon
                old.until = max(old.until, n.until)
                old.active = n.active or old.active
                return
        if last is not None and now - last < REPEAT_S and n.level == "info":
            return                 # flapping (e.g. armistice at a station edge)
        self.queue.append(n)
        del self.queue[:-MAX_QUEUE]

    def dismiss(self):
        """Touch: drop the notice on show."""
        cur = self.current()
        if cur:
            self.queue.remove(cur)
            self._recent[cur.key] = time.monotonic()

    def current(self, s=None):
        """The notice to show now, or None: the most severe, then the newest."""
        now = time.monotonic()
        keep = []
        for n in self.queue:
            alive = now < n.until or (n.active is not None and s is not None and _safe(n.active, s))
            if alive:
                keep.append(n)
        self.queue = keep
        if not keep:
            return None
        return max(keep, key=lambda n: (RANK[n.level], n.at))

    def waiting(self):
        return max(0, len(self.queue) - 1)

    # ---- watching ----------------------------------------------------------
    def update(self, s):
        self._from_log(s)
        self._route(s)
        p, self._prev = self._prev, s
        if p is None or not s.live:
            return
        if s.in_vehicle and p.in_vehicle and s.ship_class == p.ship_class:
            self._vehicle(p, s)
        if not s.in_vehicle and not p.in_vehicle:
            self._on_foot(p, s)
        self._person(p, s)

    def _from_log(self, s):
        ex = getattr(s, "_extras", None)
        if ex is None or not hasattr(ex, "events_since"):
            return
        self._log_seq, events = ex.events_since(self._log_seq)
        wall = time.time()
        for at, kind, text in events:
            if at is not None and wall - at > LOG_RECENT_S:
                continue           # from before StarEdge started
            if kind == "notification":
                n = log_notice(text)
            elif kind == "collision":
                n = Notice("COLLISION", text, "critical", "alert_octagon", key="collision")
            else:
                n = None
            if n:
                self.post(n)

    def _route(self, s):
        """Contract route: what changed when you took a contract, and what to
        load and drop when you reach a stop."""
        if getattr(s, "_extras", None) is None or not hasattr(s._extras, "route"):
            return
        r = s.route
        mids = set(r.values)
        before, self._route_mids = self._route_mids, mids
        if before is not None and mids - before and r.stops:
            nxt = next((st for st in r.stops if not st.here), r.stops[0])
            rate = r.per_hour()
            sub = [f"{len(r.stops)} stops · ~{r.minutes:.0f} min"]
            if r.reward:
                sub.append(f"{money(r.reward)}" + (f" · {money(rate)}/h" if rate else ""))
            sub.append(f"next {nxt.place}")
            self.post(Notice("ROUTE UPDATED", " · ".join(sub), "info", "map_marker_path",
                             key="route", until=time.monotonic() + ROUTE_S))
        for m in just_taken(r, self._reminded):
            self.post(Notice(m.title, m.text, "info" if m.ok else "critical" if m.bad else "caution",
                             "check" if m.ok else "alert", key="remind:" + m.title,
                             until=time.monotonic() + ARRIVAL_S))
        # keyed by what it's about ("Rush job: ~24 min, 20 left" -> "Rush job"),
        # so a minute ticking over isn't a new warning
        warn = {text.split(":")[0]: text for level, text in r.warnings if level == "caution"}
        for k in sorted(set(warn) - self._route_warn):
            self.post(Notice("ROUTE WARNING", warn[k], "caution", "clock_alert", key="route-warn:" + k))
        self._route_warn = set(warn)
        here = r.stops[0] if r.stops and r.stops[0].here else None
        if here is None:
            self._at_stop = None
            return
        if here.place == self._at_stop:
            return
        self._at_stop = here.place
        cargo = [j for _, j in here.jobs if j.kind in ("deliver", "pickup")]
        if not cargo:
            return
        drops = [_short_job(j) for j in here.drops()]
        loads = [_short_job(j) for j in here.loads()]
        sub = []
        if drops:
            sub.append("DROP " + ", ".join(drops))
        if loads:
            sub.append("LOAD " + ", ".join(loads))
        after = r.stops[1].place if len(r.stops) > 1 else None
        if after:
            sub.append(f"then {after}")
        self.post(Notice(f"AT {here.place.upper()}", " · ".join(sub), "caution",
                         "truck_delivery", key="arrive:" + here.place,
                         until=time.monotonic() + ARRIVAL_S))

    def _vehicle(self, p, s):
        # gear and landing
        if p.gear != s.gear and s.gear in ("DEPLOYING", "RETRACTING") and p.gear is not None:
            down = s.gear == "DEPLOYING"
            self.post(Notice("GEAR DOWN" if down else "GEAR UP", "", "info",
                             "airplane_landing" if down else "airplane_takeoff", key="gear"))
        if p.landed is False and s.landed is True:
            self.post(Notice("TOUCHDOWN", "", "info", "airplane_landing", key="landed"))
        if p.nav_mode != s.nav_mode and p.nav_mode is not None:
            self.post(Notice("NAV MODE" if s.nav_mode else "SCM MODE",
                             "quantum drive on" if s.nav_mode else "combat ready", "info",
                             "atom_variant" if s.nav_mode else "crosshairs_gps", key="mode"))
        c0, c1 = p.ifcs("ifcs_coupled"), s.ifcs("ifcs_coupled")
        if c0 is not None and c1 is not None and c0 != c1:
            self.post(Notice("COUPLED" if c1 else "DECOUPLED", "", "info", "link_variant",
                             key="coupled"))
        # warning lights
        for name, (text, icon) in ANN_TEXT.items():
            a0, a1 = p.annunciator(name), s.annunciator(name)
            if s.nav_mode and name in NAV_EXPECTED and a1 != "MAJOR_FLASHING":
                continue
            r0, r1 = _ann_rank(a0), _ann_rank(a1)
            if r1 > r0:
                level = "critical" if r1 == 2 else "caution"
                self.post(Notice(text, "warning" if r1 == 2 else "caution", level, icon,
                                 key="ann:" + name,
                                 active=(lambda s, n=name: _ann_rank(s.annunciator(n)) == 2)
                                 if r1 == 2 else None))
        # systems switched off while flying
        if s.landed is False and s.power("powerplants"):
            for system, text in (("shield_generators", "SHIELDS OFF"), ("engines", "ENGINES OFF"),
                                 ("weapons", "WEAPONS OFF")):
                if p.power(system) is True and s.power(system) is False and not (
                        s.nav_mode and system in ("shield_generators", "weapons")):
                    self.post(Notice(text, "in flight", "caution", "power", key="pwr:" + system))
        # fuel
        h0 = _ratio(p.instrument("hydrogen_fuel"))
        h1 = _ratio(s.instrument("hydrogen_fuel"))
        lv = _crossed(h0, h1, 0.25, 0.10)
        if lv:
            self.post(Notice("H₂ FUEL LOW", f"{h1 * 100:.0f}% left",
                             "critical" if lv <= 0.10 else "caution", "gas_station", key="fuel:h2"))
        q0 = _ratio(p.qt_fuel[0]) if p.qt_fuel and p.qt_fuel[1] else None
        q1 = _ratio(s.qt_fuel[0]) if s.qt_fuel and s.qt_fuel[1] else None
        lv = _crossed(q0, q1, 0.25, 0.10)
        if lv:
            self.post(Notice("QT FUEL LOW", f"{q1 * 100:.0f}% left",
                             "critical" if lv <= 0.10 else "caution", "atom", key="fuel:qt"))
        # 5.0: hull and shield damage
        hu0, hu1 = _ratio(p.hull), _ratio(s.hull)
        if hu0 is not None and hu1 is not None and hu0 - hu1 >= 0.02:
            self.post(Notice("HULL DAMAGE", f"{hu1 * 100:.0f}% hull",
                             "critical" if hu1 < 0.5 else "caution", "shield_airplane",
                             key="hull"))
        sh0, sh1 = _ratio(p.shield_level), _ratio(s.shield_level)
        if sh0 is not None and sh1 is not None and sh0 - sh1 >= 0.05 and not s.nav_mode:
            self.post(Notice("SHIELD HIT", f"{sh1 * 100:.0f}% shields",
                             "critical" if sh1 < 0.15 else "caution", "shield_half_full",
                             key="shield"))
        # quantum drive steps
        ph0, ph1 = p.qt_phase, s.qt_phase
        if ph0 != ph1:
            if ph1 == "READY" and ph0 in ("SPOOLING", "CALIBRATING", "OBSTRUCTED"):
                self.post(Notice("QT READY", s.qt_destination or "", "info", "rocket_launch",
                                 key="qt"))
            elif ph1 == "OBSTRUCTED":
                self.post(Notice("QT OBSTRUCTED", "clear the path", "caution", "atom_variant",
                                 key="qt"))
            elif ph0 == "TRAVELING" and ph1 in ("COOLDOWN", None, "IDLE"):
                self.post(Notice("QT ARRIVED", s.qt_destination or "", "info", "map_marker_check",
                                 key="qt"))

    def _on_foot(self, p, s):
        o0, o1 = _ratio(p.oxygen), _ratio(s.oxygen)
        lv = _crossed(o0, o1, 0.25, 0.10)
        if lv:
            self.post(Notice("OXYGEN LOW", f"{o1 * 100:.0f}%",
                             "critical" if lv <= 0.10 else "caution", "lungs", key="o2"))

    def _person(self, p, s):
        h0, h1 = _ratio(p.health), _ratio(s.health)
        if h0 is not None and h1 is not None and h0 - h1 >= 0.05:
            self.post(Notice("INJURED", f"health {h1 * 100:.0f}%",
                             "critical" if h1 < 0.3 else "caution", "account_injury",
                             key="health"))
        c0, c1 = getattr(p, "crime_stat", None), getattr(s, "crime_stat", None)
        if c0 is not None and c1 is not None and c1 > c0:
            self.post(Notice(f"CRIMESTAT {c1}", "", "critical", "handcuffs", key="crime"))


def _short_job(j):
    """"39 Quartz" / "25/39 Quartz" / "Quartz"."""
    if j.scu is None:
        return j.cargo or j.summary()
    part = f"/{j.of}" if j.of and j.of != j.scu else ""
    return f"{j.scu}{part} {j.cargo}"


def money(n):
    from ..plan import money as m
    return m(n)


def _safe(fn, s):
    try:
        return bool(fn(s))
    except Exception:
        return False
