"""Route planning for contracts: the order to make the stops in, and what to
load and drop at each, over every open contract, given

- sequence: a cargo is collected before it can be delivered;
- cargo capacity: the ship can't load more than it holds, so big contracts
  become several trips (load what fits, deliver it, come back);
- travel time between places (starmap: Stanton positions from place names);
- time limits and payouts (contractinfo: from the wiki), to say what each
  contract adds to the route and which ones would finish late.

plan_route puts every pickup before every drop-off, and searches (branch and
bound) for the quickest way round the pickups, then the quickest way round the
drop-offs from the last of them.

Plus the contracts you removed by hand (`MissionPrefs`), kept in
StarEdge's config folder: missions.json, which the deck and the overlay both read.
"""
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field

from . import bigship, starmap
from .paths import CONFIG_DIR
from .starmap import body_of, same_place   # noqa: F401 (used by callers too)

log = logging.getLogger(__name__)
PREFS_FILE = CONFIG_DIR / "missions.json"
MAX_HIDDEN = 200


# --------------------------------------------------------------------------
# Removed contracts and cargo capacity, shared between processes
# --------------------------------------------------------------------------
class MissionPrefs:
    """Contracts removed by hand, and the current ship's cargo capacity.
    Re-read when the file changes, so the overlay follows the deck."""

    def __init__(self, path=PREFS_FILE):
        self.path = path
        self._mtime = None
        self.hidden = {}          # mission id -> title
        self.ship = None          # class of the ship last flown (from the deck)
        self.cargo = {}           # ship class -> SCU (wiki), cached
        self.capacity_override = None
        self.fleet = []           # ship classes you own that haul cargo
        self.intent = None        # the ship you mean to haul with (on foot)
        self.refresh()

    def refresh(self):
        try:
            m = self.path.stat().st_mtime
        except OSError:
            return
        if m == self._mtime:
            return
        self._mtime = m
        try:
            d = json.loads(self.path.read_text())
        except (OSError, ValueError) as e:
            log.warning("can't read %s: %s", self.path, e)
            return
        self.hidden = dict(d.get("hidden") or {})
        self.ship = d.get("ship")
        self.cargo = {k: v for k, v in (d.get("cargo") or {}).items() if isinstance(v, int)}
        ov = d.get("capacity_override")
        self.capacity_override = ov if isinstance(ov, int) and ov > 0 else None
        self.fleet = [f for f in (d.get("fleet") or []) if isinstance(f, str)]
        it = d.get("intent")
        self.intent = it if isinstance(it, str) and it else None

    def save(self):
        hidden = dict(list(self.hidden.items())[-MAX_HIDDEN:])
        d = {"hidden": hidden, "ship": self.ship, "cargo": self.cargo}
        if self.capacity_override:
            d["capacity_override"] = self.capacity_override
        if self.fleet:
            d["fleet"] = self.fleet
        if self.intent:
            d["intent"] = self.intent
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, indent=1))
            tmp.replace(self.path)
            self._mtime = self.path.stat().st_mtime
        except OSError as e:
            log.warning("can't write %s: %s", self.path, e)

    def hide(self, mid, title=None):
        self.refresh()
        self.hidden[mid] = title or ""
        self.save()

    def unhide_all(self):
        self.refresh()
        n = len(self.hidden)
        self.hidden = {}
        self.save()
        return n

    def capacity(self, ship=None):
        """SCU the ship holds: the override, else the wiki's number for `ship`
        (or the one you picked to haul with, or last flew), else None (no limit)."""
        if self.capacity_override:
            return self.capacity_override
        return self.cargo.get(ship or self.intent or self.ship)

    def fleet_holds(self):
        """[(SCU, ship class)] of your cargo fleet, smallest hold first."""
        return sorted((self.cargo[f], f) for f in self.fleet if self.cargo.get(f))

    def set_intent(self, ship):
        """The ship you mean to haul with (None: the ship last flown)."""
        self.refresh()
        if ship != self.intent:
            self.intent = ship
            self.save()

    def set_fleet(self, ships):
        self.refresh()
        ships = list(dict.fromkeys(s for s in ships if s))
        if ships != self.fleet:
            self.fleet = ships
            if self.intent and self.intent not in ships:
                self.intent = None
            self.save()

    def set_ship(self, ship, scu=None):
        """The deck reports the ship (and its capacity once looked up)."""
        changed = ship != self.ship or (scu is not None and self.cargo.get(ship) != scu)
        if not changed:
            return
        self.refresh()
        self.ship = ship
        if scu is not None:
            self.cargo[ship] = scu
        self.save()


class CargoLookup:
    """Looks a ship's cargo capacity up on the wiki once, in the background
    (the same API the ship pictures come from)."""

    def __init__(self, prefs, enabled=True):
        self.prefs, self.enabled = prefs, enabled
        self._asked = set()
        self._lock = threading.Lock()

    def want(self, ship):
        if not ship:
            return
        self.prefs.set_ship(ship)
        if not self.enabled or ship in self.prefs.cargo:
            return
        with self._lock:
            if ship in self._asked:
                return
            self._asked.add(ship)
        threading.Thread(target=self._fetch, args=(ship,), daemon=True,
                         name="cargo-lookup").start()

    def _fetch(self, ship):
        from . import wiki
        name = ship
        while True:
            try:
                d = json.loads(wiki._get(wiki.API + name, 5_000_000))["data"]
                scu = d.get("cargo_capacity")
                if isinstance(scu, (int, float)):
                    log.info("cargo capacity of %s: %d SCU (wiki)", ship, scu)
                    self.prefs.set_ship(ship, int(scu))
                return
            except wiki.WikiError as e:
                if "404" not in str(e) or name.count("_") < 2:
                    log.info("no cargo capacity for %s: %s", ship, e)
                    return
            except (ValueError, KeyError) as e:
                log.info("no cargo capacity for %s: %s", ship, e)
                return
            name = name.rsplit("_", 1)[0]


# --------------------------------------------------------------------------
# Planning
# --------------------------------------------------------------------------
NODE_LIMIT = 12000          # stops tried per plan (the first one tried is the greedy route)
BEAM = 40                   # routes kept side by side for a good one to start from
VALUE_NODE_LIMIT = 2500     # per contract, to see what it adds to the route
MAX_VALUED = 8              # contracts valued one by one (more: skip the values)
LATE_MIN = 45.0             # cost of finishing a contract after its time limit...
LATE_PER_MIN = 2.0          # ...plus this per minute over
# TODO: turn back on later. Off since 2026-12-23 at the user's request: time
# limits are still tracked and shown ("28 min left"), but don't raise the striped
# warning, mark a contract LATE or change the order of the stops.
TIME_LIMITS = False
ON_THE_WAY_MIN = 2.0        # a contract adding less than this is "on the way"


@dataclass
class Job:
    """One thing to do at a stop: load or drop `scu` of `cargo`."""
    mission: str
    title: str | None
    objective: object      # missions.Objective
    kind: str              # deliver, pickup, goto, other
    cargo: str | None
    scu: int | None        # amount this visit (None: unknown / not cargo)
    trip: int = 0          # >0 when a load is split over trips
    of: int | None = None  # the objective's whole amount, when split

    def summary(self):
        """"drop 39 SCU Quartz", or "load 25/39 SCU Quartz" for part of a load."""
        if self.kind not in ("deliver", "pickup"):
            return self.objective.summary()
        verb = "drop" if self.kind == "deliver" else "load"
        if self.scu is None:
            return f"{verb} {self.cargo}"
        part = f"/{self.of}" if self.of and self.of != self.scu else ""
        return f"{verb} {self.scu}{part} SCU {self.cargo}"


@dataclass
class PlannedStop:
    """A stop in the plan."""
    place: str
    jobs: list = field(default_factory=list)      # [(title, Job)]
    here: bool = False
    body: str | None = None
    load_after: int | None = None                 # SCU aboard when leaving
    leg_min: float = 0.0                          # flying here from the stop before
    leg_gm: float | None = None
    jump: str | None = None                       # the system jumped to on the way here
    trip: int = 0                                 # >1: back here for the rest (hold too small)
    eta_min: float = 0.0                          # minutes from now to leaving here
    dock: bool | None = None                      # has a loading dock (bigship.py); None: not known

    def lines(self):
        return [j.summary() for _, j in self.jobs]

    def drops(self):
        return [j for _, j in self.jobs if j.kind == "deliver"]

    def loads(self):
        return [j for _, j in self.jobs if j.kind == "pickup"]

    def others(self):
        return [j for _, j in self.jobs if j.kind not in ("deliver", "pickup")]


@dataclass
class ContractValue:
    """What one contract brings to the route."""
    mission: str
    title: str | None
    reward: int | None            # aUEC, None when the wiki doesn't say
    added_min: float | None       # minutes the route takes longer with it
    limit_left: float | None      # minutes left on its time limit
    done_at: float | None         # planned minutes until it's complete
    rep: int | None = None
    blueprint: bool = False

    @property
    def late(self):
        return (TIME_LIMITS and self.limit_left is not None and self.done_at is not None
                and self.done_at > self.limit_left)

    @property
    def on_the_way(self):
        """Adds (next to) nothing: its stops are on the route anyway."""
        return self.added_min is not None and self.added_min < ON_THE_WAY_MIN

    def per_hour(self):
        """aUEC per hour for the minutes it adds (None when it adds next to none)."""
        if not self.reward or not self.added_min or self.on_the_way:
            return None
        return self.reward * 60.0 / self.added_min


@dataclass
class Alarm:
    """The striped warning: what's wrong, why, and what would help."""
    title: str
    reasons: list
    tip: str | None = None
    short: str = ""               # for a small space: "2 TRIPS: 424 SCU, hold 288"


# What to know before taking cargo to or from a place: (its name, headline, why).
PLACE_NOTES = (
    (re.compile(r"\bStarlight\b", re.I), "STARLIGHT: HANGAR LOADING ONLY",
     "No external cargo elevator or box to fly into. Take a ship that can load and unload in a hangar."),
)
MAX_STOPS = 24           # a planned route has no more stops than this
REMIND_S = 30.0          # a reminder pops up for this long after you take the contract


@dataclass
class Reminder:
    title: str
    text: str
    missions: dict                # mission id -> when it was accepted (time.time())
    ok: bool = False              # good news
    keep: bool = True             # stays on the route panel; else only pops up


@dataclass
class Route:
    stops: list = field(default_factory=list)       # [PlannedStop]
    minutes: float = 0.0
    gm: float = 0.0
    capacity: int | None = None
    values: dict = field(default_factory=dict)      # mission id -> ContractValue
    warnings: list = field(default_factory=list)    # [(level, text)]: "caution" / "info"
    complete: bool = True
    peak_load: int = 0
    reminders: list = field(default_factory=list)   # [Reminder]: what to know about its places
    big: tuple | None = None      # (name, in use) of a ship that needs loading docks (bigship.py)
    alarm: object = None                            # Alarm: why it can't be run as it is

    @property
    def reward(self):
        return sum(v.reward or 0 for v in self.values.values())

    @property
    def unpriced(self):
        return sum(1 for v in self.values.values() if not v.reward)

    def per_hour(self):
        return self.reward * 60.0 / self.minutes if self.reward and self.minutes > 1 else None


def _left(o):
    """SCU still to move for an objective, or None when not stated."""
    if not o.scu:
        return None
    done, total = o.scu
    return max(0, total - done)


class _State:
    """Where the simulated run stands: what's left of each job, what's aboard."""
    __slots__ = ("left", "aboard", "load", "others", "place", "t", "trips", "finish", "peak",
                 "dropping", "pick")

    def copy(self):
        n = _State.__new__(_State)
        n.left, n.aboard, n.trips, n.finish = (list(self.left), dict(self.aboard),
                                               dict(self.trips), dict(self.finish))
        n.load, n.others, n.place, n.t, n.peak = (self.load, set(self.others), self.place,
                                                  self.t, self.peak)
        n.dropping, n.pick = self.dropping, self.pick
        return n


class _Problem:
    def __init__(self, missions, here_names, capacity, hidden, deadlines):
        self.capacity = capacity
        self.here = here_names
        self.deadlines = deadlines            # mission id -> minutes left
        self.order = {m.id: i for i, m in enumerate(missions)}
        self.jobs = []                        # dicts: kind, mission, title, o, place, seq, key, left0
        systems = _systems([m for m in missions if m.id not in hidden], here_names)
        for m in missions:
            if m.id in hidden:
                continue
            for o in m.open():
                if not o.place:
                    continue
                kind = o.kind if o.kind in ("deliver", "pickup") else "other"
                self.jobs.append(dict(kind=kind, mission=m.id, title=m.title, o=o,
                                      place=starmap.gateway(o.place, systems[m.id]), seq=len(self.jobs), left0=_left(o),
                                      key=(m.id, (o.cargo or "").lower())))
        self.deliveries = [i for i, j in enumerate(self.jobs) if j["kind"] == "deliver"]
        self.pickups = [i for i, j in enumerate(self.jobs) if j["kind"] == "pickup"]
        done = {}                             # job key -> how many of its pickups are done
        for m in missions:
            for o in m.objectives.values():
                if o.done and o.kind == "pickup":
                    k = (m.id, (o.cargo or "").lower())
                    done[k] = done.get(k, 0) + 1
        # "Collect Quartz From X" doesn't say how much: it's what the contract
        # still has to deliver of that cargo (shared out when several pickups
        # have the same cargo)
        for i in self.pickups:
            j = self.jobs[i]
            if j["left0"] is not None:
                continue
            due = [self.jobs[d]["left0"] for d in self.deliveries if self.jobs[d]["key"] == j["key"]]
            if due and None not in due:
                same = [p for p in self.pickups if self.jobs[p]["key"] == j["key"]]
                # finished pickups had their share: that's aboard (or dropped)
                got = done.get(j["key"], 0)
                due = sum(due)
                if got:
                    total = sum(self.jobs[d]["o"].scu[1] for d in self.deliveries
                                if self.jobs[d]["key"] == j["key"])
                    due = min(due, round(total * len(same) / (len(same) + got)))
                share, extra = divmod(due, len(same))
                j["left0"] = share + (1 if same.index(i) < extra else 0)
        self.other = [i for i, j in enumerate(self.jobs) if j["kind"] == "other"]
        self.timed = TIME_LIMITS and bool(deadlines)
        # the least it can take to get to and stop at each place, for the search's bound
        names = {j["place"].lower(): j["place"] for j in self.jobs}
        start = self.start_place()
        self.least = {k: starmap.STOP_MIN + min((starmap.travel(a, name)[0] for a in [start, *names.values()]
                                                if a != name or a == start), default=0.0)
                      for k, name in names.items()}

    def start_place(self):
        """The most precise of the names for where you are (they come widest
        first, e.g. Stanton, Hurston, Lorville) that the starmap can place."""
        for name in reversed(self.here):
            if starmap.locate(name).system is not None and name.lower() not in ("stanton", "pyro", "nyx"):
                return name
        return self.here[-1] if self.here else None

    def start(self, skip=None):
        """The state now; `skip`: a mission id left out (to value it)."""
        s = _State()
        s.left = [0 if j["mission"] == skip else j["left0"] for j in self.jobs]
        s.others = {i for i in self.other if self.jobs[i]["mission"] != skip}
        open_pick = {self.jobs[i]["key"] for i in self.pickups if s.left[i] != 0}
        s.aboard = {}
        for i in self.deliveries:
            j = self.jobs[i]
            k = j["key"]
            if j["mission"] == skip:
                continue
            if k in open_pick:                  # aboard: what the open pickups won't bring
                mine = [s.left[p] for p in self.pickups if self.jobs[p]["key"] == k]
                due = [self.jobs[d]["left0"] for d in self.deliveries if self.jobs[d]["key"] == k]
                if None not in mine and None not in due and sum(due) > sum(mine):
                    s.aboard[k] = sum(due) - sum(mine)
                continue
            prev = s.aboard.get(k, 0)
            s.aboard[k] = None if j["left0"] is None or prev is None else prev + j["left0"]
        s.load = sum(v for v in s.aboard.values() if v)
        s.peak = s.load
        s.place = self.start_place()
        s.t, s.trips, s.finish = 0.0, {}, {}
        s.dropping, s.pick = False, 0.0       # in the drop-off part; minutes spent on pickups
        self.phase(s)
        return s

    # ---- what can be done where ---------------------------------------------
    def room(self, s):
        return None if self.capacity is None else max(0, self.capacity - s.load)

    def loadable(self, s):
        room = self.room(s)
        return [i for i in self.pickups if s.left[i] != 0 and (room is None or room > 0 or s.left[i] is None)]

    def droppable(self, s):
        return [i for i in self.deliveries if s.left[i] != 0 and s.aboard.get(self.jobs[i]["key"], 0) != 0]

    def phase(self, s):
        """Pickups come first, then the drop-offs: on to those once nothing more
        can be loaded, and back to loading (another trip) once all is dropped."""
        if s.dropping:
            s.dropping = bool(self.droppable(s))
        elif not self.loadable(s):
            s.dropping = bool(self.droppable(s))

    def work(self, s):
        """{(part, place key): [name, [drop job], [pickup job], [other job]]}
        doable now: only pickups in the pickup part, only drops in the other.
        When what's left to collect doesn't fit the hold, a trip may also end
        before it's full."""
        w = {}

        def add(part, slot, jobs):
            for i in jobs:
                at = self.jobs[i]["place"]
                w.setdefault((part, at.lower()), [at, [], [], []])[slot].append(i)
        if not s.dropping:
            add("load", 2, self.loadable(s))
        room = self.room(s)
        if s.dropping or (room is not None and sum(s.left[i] or 0 for i in self.pickups) > room):
            add("drop", 1, self.droppable(s))
        elsewhere = []
        for i in s.others:                     # along with a stop there, else one of its own
            k = self.jobs[i]["place"].lower()
            at = [w[p, k] for p in ("load", "drop") if (p, k) in w]
            for item in at:
                item[3].append(i)
            if not at:
                elsewhere.append(i)
        add("other", 3, elsewhere)
        return w

    def rest(self, s):
        """Minutes the rest takes at least: a leg to and a stop at every place
        with something left, and moving the cargo."""
        names = {self.jobs[i]["place"].lower() for i, n in enumerate(s.left)
                 if n != 0 and self.jobs[i]["kind"] in ("deliver", "pickup")}
        names |= {self.jobs[i]["place"].lower() for i in s.others}
        return sum(self.least[n] for n in names) + starmap.SCU_MIN * sum(n for n in s.left if n)

    def rest_pick(self, s):
        """The same for just the pickups."""
        left = [i for i in self.pickups if s.left[i] != 0]
        return (sum(self.least[n] for n in {self.jobs[i]["place"].lower() for i in left})
                + starmap.SCU_MIN * sum(s.left[i] or 0 for i in left))

    def undone(self, s):
        return sum(1 for i, n in enumerate(s.left)
                   if n != 0 and self.jobs[i]["kind"] in ("deliver", "pickup")) + len(s.others)

    def cost(self, s, ahead=True):
        """What makes one plan better than another, first things first: jobs
        done, time limits, the quickest way round the pickups (to the minute:
        the times are estimates), then the quickest way from there. `ahead`:
        the least it can come to from here on."""
        return (0 if ahead else self.undone(s), self.late_cost(s),
                round(s.pick + (self.rest_pick(s) if ahead else 0)),
                s.t + (self.rest(s) if ahead else 0))

    def rank(self, s, item):
        """Order to try stops in: the first dive is a sensible greedy route."""
        name, drops, picks, _ = item
        at = bool(s.place) and same_place(name, s.place)
        minutes, _ = starmap.travel(s.place, name)
        first = min(((self.order[self.jobs[i]["mission"]], self.jobs[i]["seq"])
                     for i in drops + picks), default=(99, 0))
        return (not picks and not s.dropping, not at, round(minutes), first, name.lower())

    def visit(self, s, name, drops, picks, others):
        """(new state, PlannedStop) after stopping at `name`, or (None, None)."""
        n = s.copy()
        stop = PlannedStop(name, body=body_of(name))
        here = name.lower()
        loaded = moved = 0
        if drops:
            n.dropping = True
            moved = self._drop(n, stop, drops)
        elif picks:
            loaded = self._load(n, stop, picks, name)
        was = n.dropping
        self.phase(n)
        if (drops or picks) and n.dropping != was:       # the next part starts here
            if n.dropping:
                moved += self._drop(n, stop, [i for i in self.droppable(n)
                                              if self.jobs[i]["place"].lower() == here])
            else:
                loaded += self._load(n, stop, [i for i in self.loadable(n)
                                               if self.jobs[i]["place"].lower() == here], name)
            self.phase(n)
        for i in others:
            j = self.jobs[i]
            stop.jobs.append((j["title"], Job(j["mission"], j["title"], j["o"], j["o"].kind,
                                              None, None)))
            n.others.discard(i)
            n.finish[j["mission"]] = None
        if not stop.jobs:
            return None, None
        leg, gm = starmap.travel(s.place, name)
        n.t = s.t + leg + starmap.STOP_MIN + starmap.SCU_MIN * (moved + loaded)
        if not drops:
            n.pick += leg + starmap.STOP_MIN + starmap.SCU_MIN * loaded
        for mid, at in n.finish.items():
            if at is None:
                n.finish[mid] = n.t
        n.place = name
        stop.leg_min, stop.leg_gm, stop.eta_min = leg, gm, n.t
        stop.jump = starmap.jump_to(s.place, name)
        stop.load_after = n.load
        return n, stop

    def _drop(self, n, stop, drops):
        """Drop what's aboard for these jobs; the SCU moved."""
        moved = 0
        for i in drops:
            j = self.jobs[i]
            k = j["key"]
            have = n.aboard.get(k, 0)
            left = n.left[i]
            if have == 0:                       # another drop here took the last of it
                continue
            amount = left if have is None or left is None else min(have, left)
            stop.jobs.append((j["title"], Job(j["mission"], j["title"], j["o"], "deliver",
                                              j["o"].cargo, amount, of=left)))
            if left is not None and amount is not None:
                n.left[i] = left - amount
                if have is not None:
                    n.aboard[k] = have - amount
                n.load = max(0, n.load - amount)
                moved += amount
            else:
                n.left[i] = 0
            n.finish[j["mission"]] = None               # set in visit, after the stop's time
        return moved

    def _load(self, n, stop, picks, place):
        """Load what fits of these jobs; the SCU moved."""
        moved = 0
        want = self._allocate(n, picks, place)
        for i in picks:
            j = self.jobs[i]
            k = j["key"]
            amount = None if n.left[i] is None else want.get(i, 0)
            if amount == 0:
                continue
            n.trips[i] = n.trips.get(i, 0) + 1
            split = (amount is not None and amount < (n.left[i] or 0)) or n.trips[i] > 1
            stop.jobs.append((j["title"], Job(j["mission"], j["title"], j["o"], "pickup",
                                              j["o"].cargo, amount,
                                              trip=n.trips[i] if split else 0,
                                              of=j["left0"] if split else None)))
            if amount is None:
                n.left[i] = 0
                n.aboard[k] = None
            else:
                n.left[i] -= amount
                n.aboard[k] = (n.aboard.get(k) or 0) + amount
                n.load += amount
                moved += amount
            n.finish[j["mission"]] = None
        n.peak = max(n.peak, n.load)
        return moved

    def _allocate(self, s, picks, place):
        """SCU to load from each pickup here ({job: SCU}): with room for it
        all, everything; otherwise cargo for the nearest drop-offs first, so a
        trip empties whole stops rather than a bit of each."""
        left = {i: s.left[i] for i in picks if s.left[i] is not None}
        if self.capacity is None:
            return left
        room = max(0, self.capacity - s.load)
        by_key = {}
        for i in picks:
            if s.left[i]:
                by_key.setdefault(self.jobs[i]["key"], []).append(i)
        spare = {k: s.aboard.get(k) or 0 for k in by_key}   # already aboard for these

        def dest_rank(i):
            return (starmap.travel(place, self.jobs[i]["place"])[0], self.jobs[i]["seq"])
        want = {}
        for d in sorted((d for d in self.deliveries
                         if self.jobs[d]["key"] in by_key and s.left[d]), key=dest_rank):
            k = self.jobs[d]["key"]
            need = s.left[d]
            cover = min(spare[k], need)
            spare[k] -= cover
            need -= cover
            for p in by_key[k]:
                if need <= 0 or room <= 0:
                    break
                n = min(need, room, left[p] - want.get(p, 0))
                if n > 0:
                    want[p] = want.get(p, 0) + n
                    need -= n
                    room -= n
        # room left over: cargo whose drop-off isn't known yet
        for p in picks:
            if room <= 0:
                break
            extra = min(room, left.get(p, 0) - want.get(p, 0))
            if extra > 0 and not any(self.jobs[d]["key"] == self.jobs[p]["key"] and s.left[d]
                                     for d in self.deliveries):
                want[p] = want.get(p, 0) + extra
                room -= extra
        return want

    # ---- search -----------------------------------------------------------
    def late_cost(self, s):
        cost = 0.0
        if not TIME_LIMITS:
            return cost
        for mid, at in s.finish.items():
            limit = self.deadlines.get(mid)
            if limit is not None and at is not None and at > limit:
                cost += LATE_MIN + LATE_PER_MIN * (at - limit)
        return cost

    def solve(self, start, max_stops, node_limit, width=BEAM):
        """(stops, end state, complete): the cheapest plan found."""
        best = {"cost": (float("inf"),), "stops": [], "state": start, "complete": True}
        nodes = [0]

        known = {}                   # what's left and where -> the quickest ways to get there

        def slower(s, n):
            """Been here before with the same left to do, sooner and in no more stops."""
            if self.timed:
                return False
            key = (s.place, s.dropping, tuple(s.left), frozenset(s.others))
            ways = known.setdefault(key, [])
            if any(t <= s.t and p <= s.pick and m <= n for t, p, m in ways):
                return True
            ways.append((s.t, s.pick, n))
            return False

        def finish(s, path):
            cost = self.cost(s, ahead=False)
            if cost < best["cost"]:
                best.update(cost=cost, stops=list(path), state=s, complete=cost[0] == 0)

        def dive(s, path):
            nodes[0] += 1
            if len(path) >= max_stops or nodes[0] > node_limit:
                finish(s, path)
                return
            if self.cost(s) >= best["cost"] or slower(s, len(path)):
                return
            work = self.work(s)
            went = False
            for item in sorted(work.values(), key=lambda it: self.rank(s, it)):
                n, stop = self.visit(s, *item)
                if n is None:
                    continue
                went = True
                path.append(stop)
                dive(n, path)
                path.pop()
            if not went:
                finish(s, path)

        # a good route first (the most promising few after each stop), then every
        # order that could beat it
        level = [(start, [])]
        for _ in range(max_stops):
            after = []
            for s, path in level:
                work = self.work(s)
                if not work:
                    finish(s, path)
                for item in work.values():
                    n, stop = self.visit(s, *item)
                    if n is not None:
                        after.append((self.cost(n), len(after), n, path + [stop]))
            level, seen = [], set()
            for _c, _i, n, path in sorted(after, key=lambda a: a[:2]):
                key = (n.place, n.dropping, tuple(n.left), frozenset(n.others))
                if key not in seen and len(level) < width:
                    seen.add(key)
                    level.append((n, path))
        for s, path in level:
            finish(s, path)
        dive(start, [])
        return best["stops"], best["state"], best["complete"]


def _systems(missions, here):
    """{mission id: the star systems it's likely in, best first}: where its
    other places are, then the other contracts', then where you are. For
    "Nyx Gateway", which Stanton and Pyro both have."""
    count = {}
    for m in missions:
        c = count[m.id] = {}
        for o in m.objectives.values():
            if o.place and starmap.gateway(o.place, ("Stanton", "Pyro", "Nyx")) == o.place:
                system = starmap.locate(o.place).system
                if system:
                    c[system] = c.get(system, 0) + 1
    total = {}
    for c in count.values():
        for k, n in c.items():
            total[k] = total.get(k, 0) + n
    at = [starmap.locate(h).system for h in reversed(here)
          if starmap.gateway(h, ("Stanton", "Pyro", "Nyx")) == h]

    def best(c):
        return sorted(c, key=lambda k: -c[k])
    return {mid: [x for x in best(c) + best(total) + at if x] for mid, c in count.items()}


def plan_route(missions, here=None, capacity=None, hidden=(), deadlines=None, terms=None,
               max_stops=MAX_STOPS, node_limit=NODE_LIMIT, value_contracts=True, ships=(), big=None,
               there=True):
    """The route for the open objectives of `missions` (missions.Mission, oldest
    first): stops in order with what to load and drop at each, travel times,
    and what each contract brings.

    `here`: names of where you are (`there` False: on the way there). `capacity`: SCU (None: no limit).
    `deadlines`: {mission id: minutes left}. `terms`: {mission id: (reward,
    rep, blueprint)} for the contract values. `ships`: [(SCU, class)] of your
    fleet, to name one that needs no second trip.

    Model: a delivery can be made once its cargo is aboard. Cargo with an open
    pickup in the same contract is aboard only after that pickup; cargo with
    none (already collected, or a pickup the log never showed) is taken as
    aboard. A pickup loads what fits, cargo for the nearest drop-offs first.
    All the pickups come first, in the quickest order, then all the drop-offs, in
    the quickest order from the last pickup (that place's own drops are made
    there and then). Only when the hold can't take it all does it go in trips,
    each of them pickups first."""
    here_names = [h for h in (here or []) if h]
    deadlines = deadlines or {}
    terms = terms or {}
    prob = _Problem(missions, here_names, capacity, hidden, deadlines)
    stops, end, complete = prob.solve(prob.start(), max_stops, node_limit)
    if there and stops and here_names and any(same_place(stops[0].place, h) for h in here_names):
        stops[0].here = True
    route = Route(stops=stops, minutes=end.t, capacity=capacity, complete=complete,
                  peak_load=end.peak, gm=sum(st.leg_gm or 0 for st in stops))

    # what each contract brings: the route without it, for the minutes it adds
    mids = []
    for j in prob.jobs:
        if j["mission"] not in mids:
            mids.append(j["mission"])
    titles = {j["mission"]: j["title"] for j in prob.jobs}
    for mid in mids:
        reward, rep, bp = terms.get(mid, (None, None, False))
        added = None
        if value_contracts and len(mids) > 1 and len(mids) <= MAX_VALUED:
            _, without, _ = prob.solve(prob.start(skip=mid), max_stops, VALUE_NODE_LIMIT)
            added = max(0.5, end.t - without.t)
        elif len(mids) == 1:
            added = end.t
        route.values[mid] = ContractValue(mid, titles.get(mid), reward, added,
                                          deadlines.get(mid), end.finish.get(mid), rep, bp)
    route.warnings = _warnings(route, prob, here_names)
    route.big = big
    for st in stops:
        st.dock = bigship.dock(st.place)
    route.reminders = _reminders(missions, hidden, big, prob)
    route.alarm = _alarm(route, prob, missions, here_names, capacity, hidden, deadlines,
                         max_stops, ships)
    lost = [m for m in missions if m.id not in hidden
            and any(o.kind == "deliver" and not o.place for o in m.open())]
    if lost:
        n = len(lost)
        route.warnings.insert(0, ("caution", f"{n} contract{'s' if n > 1 else ''}: drop-off "
                                  "not in Game.log (check mobiGlas)"))
    done = ("COMPLETED", "FAILED", "ABANDONED", "CANCELLED")
    no_pickup = [m for m in missions if m.id not in hidden
                 and any(oid.startswith("pickup") and oid not in m.objectives
                         and getattr(m, "states", {}).get(oid) not in done
                         for oid in getattr(m, "markers", {}))]
    if no_pickup:
        n = len(no_pickup)
        route.warnings.insert(0, ("caution", f"{n} contract{'s' if n > 1 else ''}: pickup "
                                  "not in Game.log, cargo taken as aboard (check mobiGlas)"))
    return route


def _reminders(missions, hidden, big=None, prob=None):
    out = _dock_reminders(missions, hidden, big, prob) if big else []
    if big and big[1]:                 # flying a Hull C, or about to: that says it all
        return out
    for rx, title, text in PLACE_NOTES:
        mids = {m.id: m.accepted for m in missions if m.id not in hidden
                and any(o.kind in ("deliver", "pickup") and o.place and rx.search(o.place) for o in m.open())}
        if mids:
            out.append(Reminder(title, text, mids))
    return out


def _dock_reminders(missions, hidden, big, prob):
    """One for every cargo contract, for when it's taken; and with the ship in
    use, one that stays with every stop it can't use."""
    name, in_use = big[0].upper(), big[1]
    out, never = [], {}
    for m in missions:
        if m.id in hidden:
            continue
        jobs = [j for j in prob.jobs if j["mission"] == m.id and j["kind"] in ("deliver", "pickup")]
        gaps = _unknown_ends(m)
        if not jobs and not gaps:
            continue
        what = {}                       # place -> pickup / drop-off / both
        for j in jobs:
            what.setdefault(bigship.short(j["place"]), (j["place"], set()))[1].add(
                "drop-off" if j["kind"] == "deliver" else "pickup")
        has = {p: bigship.dock(full) for p, (full, _) in what.items()}
        no = [f"{p} ({' and '.join(sorted(what[p][1], reverse=True))})" for p in what if has[p] is False]
        unsure = [p for p in what if has[p] is None]
        for p in what:
            if has[p] is False:
                never[p] = None
        doubt = ([f"Not known for {', '.join(unsure)}."] if unsure else []) + (
            [f"The {' and '.join(gaps)} {'is' if len(gaps) == 1 else 'are'}n't known yet."] if gaps else [])
        at = {m.id: m.accepted}
        if no:
            out.append(Reminder(f"{name} CAN'T DO THIS ONE", " ".join(
                [f"No loading dock at {', '.join(no)}. Take a ship that fits a hangar."] + doubt), at, keep=False))
        elif doubt:
            out.append(Reminder(f"{name}: CHECK THE STOPS", " ".join(
                doubt + ([f"Loading dock at {', '.join(p for p in what if has[p])}."]
                         if any(has.values()) else [])), at, keep=False))
        else:
            out.append(Reminder(f"{name} CAN DO THIS ONE", f"Loading dock at every stop: {', '.join(what)}.",
                                at, ok=True, keep=False))
    if never and in_use:
        out.insert(0, Reminder(f"{name}: NO LOADING DOCK", f"It can't load or unload at {', '.join(never)}. "
                               "Take a ship that fits a hangar for that.", {}))
    return out


def _unknown_ends(m):
    """["pickup", "drop-off"]: what the contract has that nobody has named yet."""
    done = ("COMPLETED", "FAILED", "ABANDONED", "CANCELLED")
    out = []
    if any(oid.startswith("pickup") and oid not in m.objectives and m.states.get(oid) not in done
           for oid in m.markers):
        out.append("pickup")
    if any(o.kind == "deliver" and (not o.place or starmap.only_system(o.place)) for o in m.open()):
        out.append("drop-off")
    return out


def just_taken(route, seen=None, now=None):
    """The reminders for contracts taken in the last REMIND_S. `seen`: a set the
    caller keeps, to get each only once per contract."""
    now = time.time() if now is None else now
    out = []
    for r in route.reminders:
        new = {(mid, r.title) for mid, at in r.missions.items() if at and now - at < REMIND_S}
        if seen is not None:
            new -= seen
            seen |= new
        if new:
            out.append(r)
    return out


def plan(missions, here=None, capacity=None, hidden=(), max_stops=MAX_STOPS):
    """The stops alone (see plan_route)."""
    return plan_route(missions, here, capacity, hidden, max_stops=max_stops,
                      value_contracts=False).stops


def _trips(route):
    """The most times one place is loaded at; numbers those stops (trip)."""
    seen = {}
    for st in route.stops:
        if st.loads():
            k = st.place.lower()
            seen[k] = st.trip = seen.get(k, 0) + 1
    return max(seen.values(), default=0)


def _alarm(route, prob, missions, here_names, capacity, hidden, deadlines, max_stops, ships):
    """Alarm when the contracts can't be done in one trip, or not in time."""
    trips = _trips(route)
    reasons, tip, brief, single = [], None, "", True
    if prob.jobs and capacity is not None and (trips > 1 or not route.complete):
        big = _Problem(missions, here_names, None, hidden, deadlines)
        _, one, _ = big.solve(big.start(), max_stops, VALUE_NODE_LIMIT)
        if one.peak > capacity:
            single = False
            many = f"{trips} trips" if route.complete else "more trips than can be planned"
            reasons.append(f"Cargo size: {one.peak:,} SCU to carry, your hold takes {capacity:,}. "
                           f"It needs {many}." if capacity else
                           f"Cargo size: {one.peak:,} SCU to carry, and this ship has no cargo hold.")
            brief = f"{trips if route.complete else 'MANY'} TRIPS: {one.peak:,} SCU, HOLD {capacity:,}" \
                if capacity else f"NO HOLD: {one.peak:,} SCU TO CARRY"
            fits = next((s for s in ships if s[0] >= one.peak), None)
            if fits:
                tip = f"In one trip with your {ship_name(fits[1])} ({fits[0]:,} SCU)"
                if route.complete and route.minutes - one.t >= 1:
                    tip += f", ~{route.minutes - one.t:.0f} min less"
            elif ships:
                tip = "No ship in your cargo fleet holds that much"
    if single and not route.complete and prob.jobs:
        single = False
        reasons.append("Too many stops for one route: some of the jobs are left out.")
        brief = "TOO MANY STOPS"
    for v in route.values.values():
        if v.late:
            reasons.append(f"Time limit: {short(v.title)} takes ~{v.done_at:.0f} min, "
                           f"{max(0, v.limit_left):.0f} min left.")
            brief = brief or f"TOO LATE: {v.done_at:.0f} MIN, {max(0, v.limit_left):.0f} LEFT"
    if not reasons:
        return None
    return Alarm("NOT POSSIBLE IN TIME" if single else "NOT POSSIBLE IN A SINGLE TRIP", reasons, tip, brief)


def ship_name(cls):
    """'Hull B' for MISC_Hull_B."""
    return " ".join(cls.split("_")[1:]) or cls


def _warnings(route, prob, here_names):
    out = []
    unknown = sorted({st.place for st in route.stops if starmap.locate(st.place).system is None})
    if unknown:
        out.append(("info", "times are guesses for " + ", ".join(unknown[:3])))
    rate = route.per_hour()
    priced = [v for v in route.values.values() if v.per_hour()]
    if rate and len(priced) > 1:
        for v in priced:
            if v.per_hour() < 0.4 * rate and v.added_min >= 10:
                out.append(("info", f"{short(v.title)} adds {v.added_min:.0f} min "
                                    f"for {money(v.reward)}: low value"))
    first_drop = next((i for i, st in enumerate(route.stops) if st.drops()), None)
    if first_drop is not None and any(st.loads() for st in route.stops[first_drop + 1:]):
        out.append(("info", "the hold can't take every pickup at once: goes in trips"))
    return out


def short(title):
    from .contractinfo import clean_title
    return clean_title(title)[0] or "Contract"


def money(n):
    """aUEC, short: 81k, 1.2M."""
    if n is None:
        return "?"
    if n >= 1_000_000:
        return f"{n / 1e6:.1f}M"
    if n >= 10_000:
        return f"{n / 1000:.0f}k"
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(int(n))


def total_scu(missions, hidden=()):
    """(SCU to deliver, SCU to load) over the open objectives."""
    drop = load = 0
    for m in missions:
        if m.id in hidden:
            continue
        for o in m.open():
            n = _left(o) or 0
            if o.kind == "deliver":
                drop += n
            elif o.kind == "pickup":
                load += n
    return drop, load
