"""Contracts and their objectives, from Game.log notifications, and where to
go next.

The game logs every HUD notification with the contract (MissionId) and
objective (ObjectiveId) it belongs to:

    Contract Accepted:  First Haul in System:                 (MissionId)
    New Objective: Deliver 0/30 SCU of Processed Food to Canard View:   (MissionId, ObjectiveId)
    Objective Complete: Go to Comm Array ST1-02               (MissionId, ObjectiveId)
    <EndMission> ... MissionId[...] CompletionType[Complete]

Back in the game after a crash or a trip to the menu, the game lists every
open contract again, with the same MissionId, but not what you've done of it:
finished pickups are never mentioned. So contracts are kept, on disk too
(remember, haul.json), and picked up where they were. Until the game has listed
them they're `waiting`; the ones it doesn't list are over.

Several contracts accepted together often get the objective text for only
one of them (5.0: three Red Wind hauls, one "New Objective" line). Every
objective still gets a marker line with its position:

    <CObjectiveMarkerComponent::AddToPlayerDataBank> ... ZonePos: x: .., y: .., z: ..,
        missionId[...], objectiveId[dropoff_f74ba760-..._0]

Objective ids come from the contract template, so contracts of one kind
share them even when they go to different places; the marker's position
tells them apart. An objective known only by its marker takes the text of
another contract's objective with the same id and a marker at the same
place, without the amount (that differs per contract): "Deliver Waste to
Checkmate ...", amount unknown. With no such twin it's kept without a
place ("destination not in Game.log").
"""
import difflib
import re
import time
from dataclasses import dataclass, field

SHOW_S = 3 * 3600         # out of the game this long: waiting contracts aren't shown
KEEP_S = 7 * 86400        # and forgotten after this long
LISTED_S = 90.0           # back in the game, it lists your contracts within this
_HAUL_ID = re.compile(r"^(?:pickup|dropoff|screen_pickup)_")
NO_MISSION = "00000000-0000-0000-0000-000000000000"

# "Deliver 0/30 SCU of Processed Food to Canard View"
_DELIVER = re.compile(r"^Deliver (?:(\d+)/(\d+) SCU of )?(.+?) to (.+)$", re.I)
# "Pick up 30 SCU of Processed Food from Area18", "Collect ... at ..." (wording unverified)
_PICKUP = re.compile(r"^(?:Pick ?up|Collect|Retrieve|Load) (?:(\d+)(?:/(\d+))? SCU of )?(.+?) "
                     r"(?:from|at) (.+)$", re.I)
# "Go to Comm Array ST1-02", "Travel to ..."
_GOTO = re.compile(r"^(?:Go to|Travel to|Return to|Head to) (.+)$", re.I)


@dataclass
class Objective:
    id: str
    text: str
    done: bool = False
    kind: str = "other"        # deliver, pickup, goto, other
    place: str | None = None   # where it happens, when the text says
    cargo: str | None = None
    scu: tuple | None = None   # (done, total)
    inferred: bool = False     # known only by its marker: text from a twin (or none)

    def __post_init__(self):
        self.parse()

    def parse(self):
        t = self.text.strip()
        for kind, rx in (("deliver", _DELIVER), ("pickup", _PICKUP)):
            m = rx.match(t)
            if m:
                self.kind, self.cargo, self.place = kind, m[3], m[4].strip()
                if m[1]:
                    self.scu = (int(m[1]), int(m[2] or m[1]))
                return
        m = _GOTO.match(t)
        if m:
            self.kind, self.place = "goto", m[1].strip()

    def summary(self):
        if self.kind in ("deliver", "pickup"):
            verb = "drop" if self.kind == "deliver" else "load"
            amount = ""
            if self.scu:
                left = self.scu[1] - self.scu[0] if self.kind == "deliver" else self.scu[1]
                amount = f"{left} SCU "
            return f"{verb} {amount}{self.cargo}"
        return self.text


@dataclass
class Mission:
    id: str
    title: str | None = None
    objectives: dict = field(default_factory=dict)   # id -> Objective, in order
    accepted: float = field(default_factory=time.time)  # log time of "Contract Accepted"
    template: str | None = None    # contractDefinitionId: the wiki's id for its terms
    contract: str | None = None    # the template's debug name, e.g. HaulCargo_..._SupplyGrade
    markers: dict = field(default_factory=dict)    # objective id -> [(x, y, z)] marker positions
    states: dict = field(default_factory=dict)     # objective id -> last ObjectiveUpserted state
    screen_pickups: list = field(default_factory=list)  # pickup lines read off the screen
    waiting: bool = False          # from before you left the game: not listed again yet
    seen: float = field(default_factory=time.time)      # when it was last known to be open

    def open(self):
        return [o for o in self.objectives.values() if not o.done]


@dataclass
class Stop:
    place: str
    jobs: list          # [(mission title, Objective)]
    here: bool = False

    def lines(self):
        return [o.summary() for _, o in self.jobs]


def _near(a, b, tol=1000.0):
    """Marker positions within tol m of each other on every axis."""
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def _without_amount(o):
    """A twin objective's text without its SCU amount (that's per contract)."""
    if o.kind == "deliver" and o.cargo:
        return f"Deliver {o.cargo} to {o.place}"
    if o.kind == "pickup" and o.cargo:
        return f"Pick up {o.cargo} from {o.place}"
    return o.text


class MissionLog:
    """Not thread-safe by itself: LogExtras holds the lock."""

    def __init__(self):
        self.missions = {}     # id -> Mission, in order accepted
        self.ended = set()     # missions ended: later marker lines don't bring them back
        self.kept = {}         # id -> Mission: not listed when you came back, in case it still is
        self.clock = None      # the log's time now
        self.joined = None     # log time you got back in, until the waiting ones are settled

    def reset(self):
        """You left the game (or it started again): what was open waits."""
        for m in self.missions.values():
            if not m.waiting:
                m.waiting, m.seen = True, self.clock or time.time()
        self.joined = None

    def entered(self, at):
        """The game world has loaded."""
        self.joined = at

    def settle(self, at):
        """Call with the log's time: what the game hasn't listed by now is over."""
        if self.joined is None or at is None or at - self.joined < LISTED_S:
            return
        self.joined = None
        for mid in [k for k, m in self.missions.items() if m.waiting]:
            self.kept[mid] = self.missions.pop(mid)

    def _mission(self, mid):
        m = self.missions.get(mid)
        if m is None and mid in self.kept:
            m = self.missions[mid] = self.kept.pop(mid)
        if m is None:
            m = self.missions[mid] = Mission(mid)
        elif m.waiting:                # listed again: carry on where it was
            m.waiting = False
            m.objectives = {k: o for k, o in m.objectives.items() if _HAUL_ID.match(k)}
            m.markers = {k: v for k, v in m.markers.items() if _HAUL_ID.match(k)}
        return m

    # ---- kept on disk ------------------------------------------------------
    def dump(self):
        """What to keep: {mission id: ...}, plain data."""
        out = {}
        for m in [*self.kept.values(), *self.missions.values()]:
            if m.objectives or m.title:
                out[m.id] = {
                    "title": m.title, "accepted": m.accepted, "template": m.template, "contract": m.contract,
                    "seen": round(m.seen if m.waiting or m.id in self.kept else self.clock or time.time()), "states": dict(m.states), "screen_pickups": list(m.screen_pickups),
                    "markers": {k: [list(p) for p in v] for k, v in m.markers.items()},
                    "objectives": [{"id": o.id, "text": o.text, "done": o.done, "inferred": o.inferred,
                                    "kind": o.kind, "place": o.place, "cargo": o.cargo,
                                    "scu": list(o.scu) if o.scu else None} for o in m.objectives.values()]}
        return out

    def restore(self, data, now=None):
        """dump()'s contracts, waiting for the game to list them."""
        now = time.time() if now is None else now
        for mid, d in data.items():
            if mid in self.missions or mid in self.ended or now - d["seen"] > KEEP_S:
                continue
            m = Mission(mid, d["title"], accepted=d["accepted"], template=d["template"], contract=d["contract"],
                        markers={k: [tuple(p) for p in v] for k, v in d["markers"].items()},
                        states=dict(d["states"]), screen_pickups=list(d["screen_pickups"]),
                        waiting=True, seen=d["seen"])
            for x in d["objectives"]:
                o = m.objectives[x["id"]] = Objective(x["id"], x["text"], done=x["done"], inferred=x["inferred"])
                o.kind, o.place, o.cargo = x["kind"], x["place"], x["cargo"]
                o.scu = tuple(x["scu"]) if x["scu"] else None
            self.missions[mid] = m

    def notification(self, text, mid, oid, at=None):
        if not mid or mid == NO_MISSION:
            return
        head, _, rest = text.partition(":")
        rest = rest.strip().rstrip(":").strip()
        head = head.strip()
        if head == "Contract Accepted":
            m = self._mission(mid)
            if at and not m.title:         # listed again later: it was accepted before
                m.accepted = at
            m.title = rest or m.title
        elif head == "New Objective" and oid:
            m = self._mission(mid)
            o = m.objectives.get(oid)
            if o is None or o.inferred:
                m.objectives[oid] = Objective(oid, rest)
            else:          # progress update, e.g. Deliver 10/30
                o.text, o.done = rest, False
                o.parse()
            self._infer()            # twins of it in other contracts
        elif head == "Objective Complete" and oid:
            m = self._mission(mid)
            o = m.objectives.get(oid)
            if o is None:
                o = m.objectives[oid] = Objective(oid, rest)
            o.done = True
        elif head in ("Contract Complete", "Contract Failed", "Contract Abandoned"):
            self.end(mid)

    def template(self, mid, contract, template):
        """From CreateMarker lines: which contract template a mission is."""
        if not mid or mid == NO_MISSION:
            return
        m = self._mission(mid)
        m.contract, m.template = contract or m.contract, template or m.template

    def objective_state(self, mid, oid, state):
        """From ObjectiveUpserted: COMPLETED / FAILED / ABANDONED close an
        objective we know; INPROGRESS reopens it. Unknown objectives (hidden
        ones the HUD never announced) are ignored."""
        m = self._mission(mid) if mid in self.missions or mid in self.kept else None
        if m is not None:
            m.states[oid] = state
        o = m.objectives.get(oid) if m else None
        if o is None:
            return
        if state in ("COMPLETED", "FAILED", "ABANDONED", "CANCELLED"):
            o.done = True
        elif state == "INPROGRESS":
            o.done = False

    def marker(self, mid, oid, pos):
        """From AddToPlayerDataBank: an objective's marker, at pos (x, y, z)."""
        if not mid or mid == NO_MISSION or not oid or mid in self.ended:
            return
        m = self._mission(mid)
        seen = m.markers.setdefault(oid, [])
        if not any(_near(pos, p) for p in seen):
            seen.append(pos)
        self._infer()

    def _infer(self):
        """Objectives known only by their markers (see the module notes)."""
        for m in self.missions.values():
            for oid, spots in m.markers.items():
                o = m.objectives.get(oid)
                if o is not None and not o.inferred:
                    continue
                twin = self._twin(m, oid, spots)
                kind = "pickup" if oid.startswith("pickup") else \
                    "deliver" if oid.startswith("dropoff") else None
                if twin is not None:
                    text = _without_amount(twin)
                elif kind == "deliver":
                    text = "Deliver cargo (destination not in Game.log)"
                elif kind == "pickup":
                    continue        # an unknown pickup: the cargo counts as aboard
                else:
                    continue
                if o is None or o.text != text:
                    o = m.objectives[oid] = Objective(oid, text, inferred=True)
                    if twin is None:
                        o.kind, o.place, o.cargo = "deliver", None, None
                st = m.states.get(oid)
                o.done = st in ("COMPLETED", "FAILED", "ABANDONED", "CANCELLED")

    def _twin(self, m, oid, spots):
        """The objective another contract has with id oid and a marker at
        one of `spots`, stated (not inferred) and with a place; or None."""
        for other in self.missions.values():
            if other is m:
                continue
            o = other.objectives.get(oid)
            if o is None or o.inferred or not o.place:
                continue
            if any(_near(a, b) for a in spots for b in other.markers.get(oid, ())):
                return o
        return None

    def screen_pickups(self, mid, texts):
        """Pickups read off the contract page (contractshot.py), e.g.
        "Collect Quartz from Shubin Mining Facility SCD-1": hauling contracts
        never say in Game.log where the cargo is, only that there's a pickup
        marker (pickup_<id>_N). They take those markers' ids in order, so
        the log's ObjectiveUpserted COMPLETED closes them; extra ones get
        ids of their own. Left alone when the log names the pickups itself."""
        m = self.missions.get(mid)
        if m is None or not texts or m.screen_pickups == texts:
            return

        def n(oid):
            tail = oid.rsplit("_", 1)[-1]
            return (int(tail) if tail.isdigit() else 0, oid)
        oids = sorted({o for o in list(m.markers) + list(m.objectives) if o.startswith("pickup")},
                      key=n)
        ours = {got[4].strip() for t in m.screen_pickups if (got := _PICKUP.match(t))}   # an earlier reading
        if any(not m.objectives[o].inferred and m.objectives[o].place and m.objectives[o].place not in ours
               for o in oids if o in m.objectives):
            return
        cargos = {o.cargo for o in m.objectives.values() if o.kind == "deliver" and o.cargo}
        lines = []
        for text in texts:                    # "Titanlum": as the log spells what's delivered
            got = _PICKUP.match(text)
            near = got and difflib.get_close_matches(got[3], cargos, 1, 0.8)
            if near:
                text = text[:got.start(3)] + near[0] + text[got.end(3):]
            if text not in lines:
                lines.append(text)
        for i, text in enumerate(lines):
            oid = oids[i] if i < len(oids) else f"screen_pickup_{i}"
            o = m.objectives[oid] = Objective(oid, text)
            o.done = m.states.get(oid) in ("COMPLETED", "FAILED", "ABANDONED", "CANCELLED")
        m.screen_pickups = list(texts)

    def screen_drops(self, mid, drops):
        """Where the cargo goes, read off the contract page ([[cargo, place,
        SCU]]), for deliveries the log gives only a system ("to Pyro System")
        or no destination at all."""
        from .starmap import only_system
        m = self.missions.get(mid)
        if m is None:
            return
        rest = list(drops)
        vague = []
        for o in m.objectives.values():
            if o.kind != "deliver":
                continue
            near = [d for d in rest if o.cargo and difflib.SequenceMatcher(
                None, d[0].lower(), o.cargo.lower()).ratio() >= 0.8
                and (not o.scu or o.scu[1] == d[2])]
            if near:
                rest.remove(near[0])
                if not o.place or only_system(o.place):
                    o.place = near[0][1]
            elif o.inferred and not o.place:
                vague.append(o)
        if len(vague) == len(rest):              # the ones the log says nothing about, in order
            for o, (cargo, place, scu) in zip(vague, rest):
                o.cargo, o.place, o.scu = cargo, place, (0, scu)

    def end(self, mid):
        self.missions.pop(mid, None)
        self.kept.pop(mid, None)
        self.ended.add(mid)

    # ---- reading -----------------------------------------------------------
    def active(self):
        now = time.time()
        return [m for m in self.missions.values() if (m.objectives or m.title)
                and not (m.waiting and now - m.seen > SHOW_S)]

    def stops(self, here=None):
        """Places with open objectives, in the order to visit: where you are
        first, then pickups before drop-offs, then oldest contract first.
        `here`: current location names (any of them may match a stop)."""
        by_place = {}
        order = []
        for m in self.missions.values():
            for o in m.open():
                if not o.place:
                    continue
                key = o.place.lower()
                if key not in by_place:
                    by_place[key] = Stop(o.place, [])
                    order.append(key)
                by_place[key].jobs.append((m.title, o))
        names = [h.lower() for h in (here or []) if h]
        for s in by_place.values():
            p = s.place.lower()
            s.here = any(p in h or h in p for h in names)

        def rank(key):
            s = by_place[key]
            pickup = any(o.kind == "pickup" for _, o in s.jobs)
            return (not s.here, not pickup, order.index(key))
        return [by_place[k] for k in sorted(order, key=rank)]

    def next_stop(self, here=None):
        """The first stop that isn't where you are, else the one you're at."""
        stops = self.stops(here)
        away = [s for s in stops if not s.here]
        return (away or stops or [None])[0]
