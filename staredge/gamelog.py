"""Optional extras from Game.log, for things the telemetry API doesn't send.

Log lines change between patches, so everything here is best effort: when a
line isn't found the extra is simply absent (None) and the decks fall back to
telemetry-only behaviour. Currently tracked:

- the item in the player's right hand (AttachmentReceived ... Port[weapon_attach_hand_right])
- the module on each multitool (Port[module_attach] lines follow their tool's line)
- armistice zone, jurisdiction and monitored space (HUD notifications)
- quantum destination and arrival (CSCItemNavigation lines)
- the last known location (route start, arrival, location inventory)
- contracts and their objectives (missions.MissionLog)
- the work on a salvage contract's wreck, and its end (salvage.Jobs)
"""
import json
import logging
import os
import re
import collections
import threading
import time

from . import files, gamemodels, joinwatch
from .loadout import Loadout
from .missions import MissionLog
from .paths import STATE_DIR
from .contractinfo import ContractInfo, clean_title
from . import bigship, salvage, whereabouts
from .plan import CargoLookup, MissionPrefs, Route, plan_route

log = logging.getLogger(__name__)

_ATTACH = re.compile(
    r"<AttachmentReceived> Player\[(?P<player>[^\]]+)\] "
    r"Attachment\[(?P<name>[^,\]]+), (?P<cls>[^,\]]+), (?P<id>\d+)\] "
    r"Status\[(?P<status>[^\]]+)\] Port\[(?P<port>[^\]]+)\]")
_CHARACTER = re.compile(r"<AccountLoginCharacterStatus_Character>.* name (\S+) - state STATE_CURRENT")
# an item put away in a box, locker or another inventory
_STORED = re.compile(r"<OnInventoryStoreItem> Entity\[\S+?_(?P<id>\d+) - Class")
HAND_PORT = "weapon_attach_hand_right"

# HUD notifications; the text can run over several lines, up to '" [n] to queue'
_NOTE_START = 'Added notification "'
_NOTE = re.compile(r'Added notification "(?P<text>.*?)" \[\d+\] to queue.*?'
                   r"MissionId: \[(?P<mid>[^\]]*)\], ObjectiveId: \[(?P<oid>[^\]]*)\]", re.S)
_TIMESTAMP = re.compile(r"^<[^>]*> ?")
_JURISDICTION = re.compile(r"^Entered (.+?) Jurisdiction")
_QT_TARGET = re.compile(r"Player has selected point (\S+) as their destination")
_ROUTE_START = re.compile(r"Projected Start Location is (.+?) for route to destination")
_INVENTORY = re.compile(r"<RequestLocationInventory> Player\[(?P<player>[^\]]+)\] "
                        r"requested inventory for Location\[(?P<loc>[^\]]+)\]")
# your own ship destroyed in a crash (the game logs no lesser collisions)
_FATAL = re.compile(r"<FatalCollision> Fatal Collision occured for vehicle (?P<veh>\S+) .*?"
                    r"PlayerPilot: 1\].*?after hitting entity: (?P<what>[^\[]+?)\s*\[")
_END_MISSION = re.compile(r"<EndMission> .*?MissionId\[(?P<mid>[^\]]+)\]")
# objective state changes; drop-offs can complete with only this line, no notification
_OBJECTIVE = re.compile(r"<ObjectiveUpserted> .*?mission_id (?P<mid>[0-9a-f-]+) - "
                        r"objective_id (?P<oid>\S+) - state MISSION_OBJECTIVE_STATE_(?P<state>[A-Z_]+)")
_COMPLETE = ("MISSION_STATE_COMPLETED", "CompletionType[Complete]")
# "Creating objective marker: missionId [..], generator name [..], contract [..], contractDefinitionId[..]"
_TEMPLATE = re.compile(r"CreateMarker> Creating objective marker: missionId \[(?P<mid>[0-9a-f-]+)\].*?"
                       r"contract \[(?P<contract>[^\]]*)\], contractDefinitionId\[(?P<tid>[0-9a-f-]+)\]")
# an objective's marker and where it is (gives objectives the HUD never announced)
_MARKER = re.compile(r"AddToPlayerDataBank> .*?ZonePos: x: (?P<x>-?[\d.]+), y: (?P<y>-?[\d.]+), "
                     r"z: (?P<z>-?[\d.]+), missionId\[(?P<mid>[0-9a-f-]+)\], "
                     r"objectiveId\[(?P<oid>[^\]]+)\]")
_MISSION_ENDED = re.compile(r"<MissionEnded> .*?mission_id (?P<mid>[0-9a-f-]+)")
NOTE_MAX_LINES = 8
_LINE_TIME = re.compile(r"^<(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)Z?>")
# At load-in the game logs "Entering" and "Leaving Armistice Zone" in the same
# moment although you're in the zone: a Leaving this soon after an Entering
# is ignored.
ARMISTICE_FLAP_S = 1.5
# leaving the game world: the main menu finished loading, or the PU connection
# dropped (ExitToMenu, kicks); the menu itself runs as gamerules="SC_Frontend"
_MENU_LOAD = "Loading screen for Frontend_Main"
_PU_RULES = 'gamerules="SC_Default"'
_WORLD_LOAD = "Loading screen for "          # ... Pyro, Nyx, pu: you're in (the menu's is caught first)
HAUL_FILE = STATE_DIR / "haul.json"


def line_time(line):
    """Seconds (epoch, UTC) from the line's <timestamp>, or None."""
    m = _LINE_TIME.match(line)
    if not m:
        return None
    from datetime import datetime, timezone
    try:
        return datetime.fromisoformat(m[1]).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


MARKER = "nav marker"


def place_name(raw):
    """Readable name from an internal id: 'OOC_Stanton_1d_Ita' -> 'Stanton 1d Ita',
    'Nyx_Levski' -> 'Nyx Levski', 'RR_JP_NyxPyro' -> 'JP NyxPyro'.
    Dynamic points (contract and map markers) -> MARKER."""
    if raw.startswith("NavPoint_Dynamic") or raw.startswith("NavPoint Dynamic"):
        return MARKER
    s = re.sub(r"^(OOC|RR|ObjectContainer|OC)_", "", raw)
    return s.replace("_", " ").strip() or raw


class LogExtras:
    """What Game.log adds. Read by Snapshot through GameState."""

    def __init__(self, prefs=None, lookup_cargo=False):
        self.lock = threading.Lock()
        # removed contracts and cargo capacity, shared with the other process
        # (deck or overlay) through StarEdge's config folder: missions.json
        self.prefs = prefs or MissionPrefs()
        self.cargo = CargoLookup(self.prefs, enabled=lookup_cargo)
        # payouts and time limits by contract template (wiki, cached on disk)
        self.info = ContractInfo(enabled=lookup_cargo)
        self._route_key = None
        self._route = Route()
        self.player = None
        self.hand = None          # (item id, class) or None
        self.modules = {}         # multitool item id -> module class
        self.loadout = Loadout()  # weapons, magazines, medpens, armour
        self._last_tool = None    # id of the last multitool body seen
        self.ok = False           # True once the log has been read
        self.where = (0.0, None)  # whereabouts.py: (when, where you are on your route)
        self.where_file = False   # the overlay: read that from the app's file
        self.missions = MissionLog()
        self._note = None         # lines of a notification still being read
        # what happened, for notices: (log time, kind, text), numbered
        self.events = collections.deque(maxlen=64)
        self._event_seq = 0
        self._haul = None         # haul.json: (path, whether to write it, what it says)
        self.hooks = []           # callables given every line
        self._clear_world()

    def _clear_world(self):
        self.armistice = None     # True / False / None (not seen yet)
        self._armistice_in_at = None   # log time of the last "Entering Armistice Zone"
        self.jurisdiction = None
        self.monitored = None
        self.qt_target = None     # place name of the selected quantum destination
        self.qt_arrived_at = 0.0  # time.time() of the last quantum arrival
        self.location = None      # last known place name
        self.missions.reset()
        self.jobs = salvage.Jobs()     # the wrecks worked on

    def reset(self):
        with self.lock:
            self.player = self.hand = self._last_tool = None
            joinwatch.current.reset()
            self.modules = {}
            self._note = None
            self.loadout.reset()
            self._clear_world()

    def world(self):
        """dict of what the log says about where you are (values may be None)."""
        with self.lock:
            return {"armistice": self.armistice, "jurisdiction": self.jurisdiction,
                    "monitored": self.monitored, "qt_target": self.qt_target,
                    "location": self.location, "qt_arrived_at": self.qt_arrived_at}

    def remember(self, write=True, path=HAUL_FILE):
        """Keep the contracts and what's done of them in haul.json (`write`
        False, the overlay: only read it), and start with what's there."""
        self._haul = (path, write, None)
        with self.lock:
            self._load_haul()

    def _load_haul(self):
        try:
            self.missions.restore(json.loads(files.read(self._haul[0]))["missions"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("can't read %s: %s", self._haul[0], e)

    def log_time(self, lines):
        """The log's clock, from the newest of these lines that has a time."""
        for line in reversed(lines):
            at = line_time(line if isinstance(line, str) else line.decode("utf-8", errors="replace"))
            if at:
                self.missions.clock = at
                return

    def save_haul(self):
        """Write haul.json when anything in it changed."""
        if not self._haul or not self._haul[1]:
            return
        path, write, before = self._haul
        with self.lock:
            data = self.missions.dump()
        # (when each was last seen doesn't count as a change, but for its hour)
        now = json.dumps({k: {**v, "seen": v["seen"] // 3600} for k, v in data.items()})
        if now == before:
            return
        try:
            files.write(path, json.dumps({"at": time.time(), "missions": data}))
            self._haul = (path, write, now)
        except OSError as e:
            log.warning("can't write %s: %s", path, e)

    def wreck(self):
        """(salvage.Job or None, what its contract pays or None)."""
        with self.lock:
            job = self.jobs.current(self._visible())
            m = job and job.mission
            if m is None:
                return job, None
            return job, (self._screen_terms().get(m.id) or {}).get("reward") or self.info.terms(m.template).reward

    def _end(self, mid, complete, at):
        """A contract is over. Call with the lock held."""
        m = self.missions.missions.get(mid)
        if m is not None:
            self.jobs.ended(m, complete, at)
        self.missions.end(mid)

    def whereabouts(self):
        """whereabouts.Tracker.now, or None when it isn't known (or the app is off)."""
        at, w = whereabouts.read() if self.where_file else self.where
        return w if time.time() - at < whereabouts.STALE_S else None

    def _visible(self):
        self.prefs.refresh()
        return [m for m in self.missions.active() if m.id not in self.prefs.hidden]

    def contracts(self):
        """[(title, [open Objective])] of active contracts, oldest first,
        without the ones removed by hand."""
        with self.lock:
            return [(m.title, m.open()) for m in self._visible()]

    def contract_list(self):
        """[(mission id, title, [open Objective])], oldest first, removed ones left out."""
        with self.lock:
            return [(m.id, m.title, m.open()) for m in self._visible()]

    def contract_detail(self, mid):
        """(title, [Objective], done and open, in order) of an active contract
        not removed by hand, else None. Copies: safe to read unlocked."""
        import copy
        with self.lock:
            m = self.missions.missions.get(mid)
            if m is None or m not in self._visible():
                return None
            return m.title, [copy.copy(o) for o in m.objectives.values()]

    def hide(self, mid):
        """Remove a contract from the plan (the game didn't log its end)."""
        with self.lock:
            m = self.missions.missions.get(mid)
            title = m.title if m else None
        self.prefs.hide(mid, title)
        log.info("contract removed by hand: %s", title or mid)

    def restore(self):
        """Bring back every contract removed by hand; returns how many."""
        return self.prefs.unhide_all()

    def capacity(self, ship=None):
        self.prefs.refresh()
        return self.prefs.capacity(ship)

    def stops(self, here=None, ship=None):
        """The planned stops: [plan.PlannedStop], in order (see route)."""
        return self.route(here, ship).stops

    def route(self, here=None, ship=None):
        """The plan over every open contract (plan.Route): stops with what to
        load and drop, times, and what each contract is worth. `ship`: the
        class of the ship flown, for its cargo capacity. Planned again only
        when something it depends on changes."""
        if ship:
            self.cargo.want(ship)
        cap = self.capacity(ship)
        now = time.time()
        w = self.whereabouts()
        there = not (w and w["phase"]) or w["phase"] == whereabouts.AT
        with self.lock:
            if w and w["phase"]:
                here = w["names"]
            here = tuple(h for h in (here or [self.location]) if h)
            seen = self._screen_terms()
            for mid, d in seen.items():           # pickups the log doesn't name
                if d.get("pickups"):
                    self.missions.screen_pickups(mid, d["pickups"])
                if d.get("drops"):                # "Ruin Station" where it says "Pyro System"
                    self.missions.screen_drops(mid, d["drops"])
            missions = [m for m in self.missions.active() if m.id not in self.prefs.hidden]
            terms, deadlines = {}, {}
            for m in missions:
                t = self.info.terms(m.template)
                sc = seen.get(m.id) or {}         # read off the screen (contractshot.py)
                reward = sc.get("reward") or t.reward
                minutes = sc.get("minutes") or (None if sc.get("no_limit") else t.minutes)
                _, rep, bp = clean_title(m.title)
                terms[m.id] = (reward, rep, bp)
                if minutes:
                    deadlines[m.id] = (m.accepted + minutes * 60 - now) / 60
            ships = self.prefs.fleet_holds()
            big = bigship.ship(self.prefs, ship)
            key = (here, there, cap, big, bigship.refresh(), tuple(ships), tuple(terms.items()),
                   tuple((m.id, m.title, m.waiting, tuple((o.id, o.text, o.place, o.done) for o in m.objectives.values()))
                         for m in missions),
                   int(now // 60) if deadlines else 0)
            if key == self._route_key:
                return self._route
            try:
                route = plan_route(missions, list(here), cap, deadlines=deadlines, terms=terms, ships=ships,
                                   big=big, there=there)
            except Exception:
                log.exception("route planning failed")
                route = Route()
            if any(m.waiting for m in missions):
                route.warnings.insert(0, ("info", "kept from before you left: checked once you're back in"))
            self._route_key, self._route = key, route
            return route

    def _screen_terms(self):
        """contractshot.py's file, read again when it changes."""
        from .contractshot import FILE, load
        try:
            mt = FILE.stat().st_mtime
        except OSError:
            return {}
        if getattr(self, "_screen_at", None) != mt:
            self._screen_at, self._screen = mt, load()
        return self._screen

    def _event(self, at, kind, text):
        """Call with the lock held."""
        self._event_seq += 1
        self.events.append((self._event_seq, at, kind, text))

    def events_since(self, seq):
        """(latest number, [(log time, kind, text)] newer than `seq`)."""
        with self.lock:
            return self._event_seq, [(at, kind, text) for n, at, kind, text in self.events
                                     if n > seq]

    def held(self):
        """(item class, multitool module class or None) or (None, None)."""
        with self.lock:
            if not self.hand:
                return None, None
            item_id, cls = self.hand
            return cls, self.modules.get(item_id)

    def feed(self, line):
        joinwatch.current.feed(line)
        for hook in self.hooks:
            try:
                hook(line)
            except Exception:
                log.exception("Game.log hook failed")
        if self._note is not None:            # continuation of a notification
            self._note.append(_TIMESTAMP.sub("", line, count=1))
            if "to queue" in line or len(self._note) > NOTE_MAX_LINES:
                text, self._note = "\n".join(self._note), None
                self._notification(text)
            return
        if _NOTE_START in line and "SHUDEvent_OnNotification" in line:
            if "to queue" in line:
                self._notification(line)
            else:
                self._note = [line]
            return
        if "CSCItemNavigation" in line:
            self._navigation(line)
            return
        if _MENU_LOAD in line or ("<Channel Disconnected>" in line and _PU_RULES in line):
            # Back at the main menu (or dropped from the PU): the game logs no end
            # for open contracts here, but lists every one still open ("Contract
            # Accepted") when you join again. Until then they wait (missions.py).
            with self.lock:
                self.missions.clock = line_time(line) or self.missions.clock
                if self.missions.active():
                    log.info("left the game world: contracts wait for the next time")
                self._clear_world()
            return
        if _WORLD_LOAD in line:
            with self.lock:
                self.missions.entered(line_time(line))
            return
        if self.missions.joined is not None:
            with self.lock:
                self.missions.settle(line_time(line))
        if "<RequestLocationInventory>" in line:
            m = _INVENTORY.search(line)
            if m and (not self.player or m["player"] == self.player):
                with self.lock:
                    self.location = place_name(m["loc"])
            return
        if "<ObjectiveUpserted>" in line:
            m = _OBJECTIVE.search(line)
            if m:
                with self.lock:
                    self.missions.objective_state(m["mid"], m["oid"], m["state"])
                    mission = self.missions.missions.get(m["mid"])
                    if mission is not None and m["state"] == "INPROGRESS":
                        self.jobs.tick(mission, m["oid"], line_time(line))
            return
        if "AddToPlayerDataBank>" in line:
            m = _MARKER.search(line)
            if m:
                with self.lock:
                    self.missions.marker(m["mid"], m["oid"],
                                         (float(m["x"]), float(m["y"]), float(m["z"])))
            return
        if "CreateMarker> Creating objective marker" in line:
            m = _TEMPLATE.search(line)
            if m:
                with self.lock:
                    self.missions.template(m["mid"], m["contract"], m["tid"])
            return
        if "<FatalCollision>" in line:
            m = _FATAL.search(line)
            if m:
                what = m["what"].strip()
                with self.lock:
                    self._event(line_time(line), "collision",
                                "ship destroyed" if what == "UNKNOWN" else f"hit {what}")
            return
        if "<EndMission>" in line or "<MissionEnded>" in line:
            m = _END_MISSION.search(line) or _MISSION_ENDED.search(line)
            if m:
                with self.lock:
                    self._end(m["mid"], any(c in line for c in _COMPLETE), line_time(line))
            return
        if "<Vehicle Destroyed>" in line:
            with self.lock:
                self.jobs.destroyed(line, line_time(line), self.player)
            return
        if "<OnInventoryStoreItem>" in line:
            m = _STORED.search(line)
            if m:
                self.loadout.remove(m["id"])
            return
        if "AttachmentReceived" in line:
            m = _ATTACH.search(line)
            if not m or m["cls"] == "Default" or m["name"].startswith("Inventory_LocalAttach"):
                return
            if self.player and m["player"] != self.player:
                return
            if m["status"] == "persistent":
                self.loadout.attach(m["id"], m["cls"], m["port"])
            with self.lock:
                if m["port"] == "module_attach":
                    if "multitool" in m["cls"] and self._last_tool:
                        self.modules[self._last_tool] = m["cls"]
                    return
                if m["cls"].startswith("grin_multitool_01"):
                    self._last_tool = m["id"]
                if m["port"] == HAND_PORT:
                    self.hand = (m["id"], m["cls"])
                elif self.hand and m["id"] == self.hand[0]:
                    self.hand = None          # holstered / stowed
        elif "AccountLoginCharacterStatus_Character" in line:
            m = _CHARACTER.search(line)
            if m:
                with self.lock:
                    self.player = m.group(1)


    def _notification(self, raw):
        m = _NOTE.search(raw)
        if not m:
            return
        text = " ".join(m["text"].split())       # one line, single spaces
        at = line_time(raw)
        with self.lock:
            if text.startswith("Entering Armistice Zone"):
                self.armistice = True
                self._armistice_in_at = at
            elif text.startswith("Leaving Armistice Zone"):
                came_in = self._armistice_in_at
                if at is None or came_in is None or at - came_in > ARMISTICE_FLAP_S:
                    self.armistice = False
                else:
                    log.debug("ignoring Leaving Armistice Zone %.1f s after Entering", at - came_in)
                    text = None             # load-in flap: no notice either
            elif text.startswith("Entered Monitored Space"):
                self.monitored = True
            elif text.startswith("Exited Monitored Space"):
                self.monitored = False
            else:
                j = _JURISDICTION.match(text)
                if j:
                    self.jurisdiction = j[1]
            if text is not None:
                if text.startswith("Contract Complete"):
                    self._end(m["mid"], True, at)
                self.missions.notification(text, m["mid"], m["oid"], at)
                self._event(at, "notification", text)

    def _navigation(self, line):
        with self.lock:
            m = _QT_TARGET.search(line)
            if m:
                self.qt_target = place_name(m[1])
                return
            m = _ROUTE_START.search(line)
            if m:
                start = place_name(m[1].strip())
                if start != MARKER and start != "Error":
                    self.location = start
                return
            if "Arrived at Final Destination" in line:
                if self.qt_target:
                    # at a marker, or a place the log gives only as an id
                    # (5.0: "selected point 991536367468"), you're somewhere
                    # unnamed: better unknown than wrong
                    unnamed = self.qt_target == MARKER or self.qt_target.isdigit()
                    self.location = None if unnamed else self.qt_target
                self.qt_target = None
                self.qt_arrived_at = time.time()


class LogFollower(threading.Thread):
    """Follows Game.log (from the start of the current session), feeding
    LogExtras. Handles the game rewriting the log on restart."""

    def __init__(self, path, extras, poll=0.25):
        """`path`: Game.log, or a callable giving it (follows LIVE/PTU switches)."""
        super().__init__(daemon=True, name="gamelog")
        self.where = path if callable(path) else (lambda: path)
        self.extras, self.poll = extras, poll
        self.path = None
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        # Opened, read and closed on every poll: on Windows a file held open
        # can't be moved, and the game moves Game.log to logbackups/ when it
        # starts. Read as bytes from the last position (text-mode positions
        # aren't byte offsets on Windows); lines lose their \r.
        ident = None
        pos = 0
        buf = b""
        while not self._stop.is_set():
            try:
                path = str(self.where())
                if path != self.path:           # switched channel
                    self.path, ident = path, None
                    gamemodels.current.game = os.path.dirname(path)
                st = os.stat(self.path)
                new_ident = (st.st_ino, st.st_dev) if st.st_ino else None
                if ident is None or new_ident != ident or st.st_size < pos:
                    ident, pos, buf = new_ident or ("size", st.st_size), 0, b""
                    self.extras.reset()
                    log.info("following %s", self.path)
                if st.st_size > pos:
                    with open(self.path, "rb") as f:
                        f.seek(pos)
                        chunk = f.read()
                    pos += len(chunk)
                    lines = (buf + chunk).split(b"\n")
                    buf = lines.pop()
                    for line in lines:
                        self.extras.feed(line.rstrip(b"\r").decode("utf-8", errors="replace"))
                    self.extras.log_time(lines)
                self.extras.ok = True
                self.extras.save_haul()
            except FileNotFoundError:
                ident = None
            except Exception:
                log.exception("reading Game.log failed")
            self._stop.wait(self.poll)
