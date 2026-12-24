"""The best cargo runs from where you stand, from UEX (uexcorp.space).

UEX's community-reported prices give, per commodity terminal, the routes to
every terminal that buys what this one sells (commodities_routes: buy and
sell price, the stock here, the demand there, distance). This works out what
one trip earns for you: the load is the smallest of the ship's hold (the
ship last flown, from the wiki or `tools/missions.py capacity N`), the
stock, the demand and what your wallet buys. Runs are then ranked by profit.
Bargains are commodities priced here under UEX's average buy price (all
terminals), each with its best trip by aUEC per hour. System runs are the
best station-to-station trips anywhere in the system you're in, from every
terminal's prices (commodities_prices_all, one request, nothing about you
sent); their distances and times come from starmap.

Where you are comes from telemetry's location (5.0) or Game.log's last
known place, e.g. 'Stanton1 Lorville', 'HUR L1', 'JP PyroStanton', which are
matched to UEX terminals by name. Only terminal ids are sent to UEX; no key
is needed. The terminal list is cached for TERMINALS_TTL_S on disk, routes
for ROUTES_TTL_S in memory (UEX updates hourly).
"""
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import starmap
from .paths import CACHE_DIR

log = logging.getLogger(__name__)
API = "https://api.uexcorp.uk/2.0/"
USER_AGENT = "StarEdge/0.1 (Star Citizen telemetry on the Xeneon Edge)"
TIMEOUT = 20
CACHE_FILE = CACHE_DIR / "uex_terminals.json"
TERMINALS_TTL_S = 12 * 3600
ROUTES_TTL_S = 30 * 60
FORCE_GAP_S = 20           # a forced refresh (the deck's REFRESH key) at most this often
RETRY_S = 120             # after a failed request
MAX_TERMINALS = 4         # terminals asked about per place (Lorville has two)
PER_COMMODITY = 2         # at most this many runs of one commodity
MAX_RUNS = 6
PRICE_MAX_AGE_S = 30 * 86400   # system runs ignore prices older than this

# Game.log place ids that don't carry the station's name
LEO = {"HUR": "Everus Harbor", "CRU": "Seraphim Station", "ARC": "Baijini Point",
       "MIC": "Port Tressler", "P3": "Orbituary", "P6": "Ruin Station"}
PYRO_PLANETS = {"1": ("Pyro I",), "2": ("Monox", "Pyro II"), "3": ("Bloom", "Pyro III"),
                "4": ("Pyro IV",), "5": ("Pyro V",), "6": ("Pyro VI", "Terminus")}
SYSTEMS = ("Stanton", "Pyro", "Nyx", "Castra", "Magnus", "Terra")
FILLER = {"mining", "facility", "research", "outpost", "admin", "the", "station", "center",
          "gateway", "platinum"} | {x.lower() for x in SYSTEMS}
_GENERIC = {x.lower() for x in SYSTEMS} | {"station", "gateway", "outpost", "platinum"}
_LAGRANGE = re.compile(r"\b(ARC|CRU|HUR|MIC)[-_ ]?L([1-5])\b", re.I)
_LEO = re.compile(r"\b(HUR|CRU|ARC|MIC|P[1-6])[-_ ]LEO\b", re.I)
_PYRO_L = re.compile(r"\bP([1-6])[-_ ]L([1-5])\b", re.I)
_JUMP = re.compile(r"\bJP[-_ ]?(" + "|".join(SYSTEMS) + ")(" + "|".join(SYSTEMS) + r")\b", re.I)


_GATEWAY = re.compile(r"^\W*(" + "|".join(SYSTEMS) + r")[-_ ]+Gateway\W*$", re.I)


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _place(t):
    """The place a terminal is at: station, city or outpost."""
    return t.get("space_station_name") or t.get("city_name") or t.get("outpost_name") \
        or t.get("nickname") or t.get("name")


def _keys(t):
    """Normalised names a Game.log or telemetry place may contain."""
    keys = set()
    for name in (t.get("space_station_name"), t.get("city_name"), t.get("outpost_name"),
                 t.get("nickname")):
        if not name:
            continue
        keys.add(_norm(name))
        words = re.findall(r"[A-Za-z0-9']+", name)
        kept = [w for w in words if w.lower() not in FILLER]
        keys.add(_norm(" ".join(kept)))
        if len(kept) > 1 and len(_norm(kept[-1])) >= 6 and not kept[-1].isdigit():
            keys.add(_norm(kept[-1]))            # 'Rayari Kaltag Research ...' -> 'kaltag'
    return {k for k in keys if len(k) >= 5 and k not in _GENERIC}


def match_terminals(names, terminals):
    """Commodity terminals at the most specific of names (widest first), as
    (place label, [terminal]); (None, []) when none match."""
    names = [n for n in names if n]
    for i, raw in reversed(list(enumerate(names))):
        found = _match_gateway(raw, names[:i], terminals) or _match_one(raw, terminals)
        if found:
            place = _place(found[0])
            same = [t for t in terminals if _place(t) == place]
            return place, same[:MAX_TERMINALS]
    return None, []


def _match_gateway(raw, wider, terminals):
    """'Pyro Gateway' in 'Stanton System': UEX's 'Pyro Gateway (Stanton)'.
    There's one of that name in each system that has a jump there."""
    m = _GATEWAY.match(raw)
    here = m and next((s for n in wider for s in SYSTEMS
                       if _norm(n) in (s.lower(), s.lower() + "system")), None)
    if not here:
        return []
    place = f"{m[1].capitalize()} Gateway ({here})"
    return [t for t in terminals if _place(t) == place]


def _match_one(raw, terminals):
    m = _LAGRANGE.search(raw)
    if m:
        code = f"{m[1].upper()}L{m[2]}"
        return [t for t in terminals if _norm(t.get("space_station_name")).startswith(code.lower())]
    m = _LEO.search(raw)
    if m and m[1].upper() in LEO:
        return [t for t in terminals if _place(t) == LEO[m[1].upper()]]
    m = _PYRO_L.search(raw)
    if m:
        orbits = {f"{p} Lagrange Point {m[2]}" for p in PYRO_PLANETS[m[1]]}
        return [t for t in terminals if t.get("orbit_name") in orbits]
    m = _JUMP.search(raw)
    if m:
        here, there = m[1].capitalize(), m[2].capitalize()   # in `here`, towards `there`
        return [t for t in terminals if _place(t) == f"{there} Gateway ({here})"]
    n = _norm(raw)
    if len(n) < 4:
        return []
    best, best_len = [], 0
    for t in terminals:
        for k in _keys(t):
            if (k in n or n == k) and len(k) > best_len:
                best, best_len = [t], len(k)
            elif (k in n or n == k) and len(k) == best_len and t not in best:
                best.append(t)
    return best


@dataclass
class Run:
    commodity: str
    code: str               # UEX's short code, e.g. 'WAST' (ticker symbol)
    destination: str        # place (station / city / outpost)
    system: str | None      # destination system, when it's not the origin's
    buy: float              # aUEC per SCU here
    sell: float             # aUEC per SCU there
    scu: int | None         # load for this trip; None: hold unknown (per SCU)
    limit: str              # what sets the load: hold, stock, demand, wallet
    profit: float           # for the load, or per SCU when scu is None
    gm: float | None        # distance
    minutes: float          # rough trip time
    origin: str | None = None   # where to buy, for runs that don't start here

    @property
    def margin(self):       # percent gained on what you pay
        return (self.sell - self.buy) / self.buy * 100

    @property
    def per_scu(self):
        return self.sell - self.buy

    @property
    def cost(self):         # what the load costs here (per SCU when scu is None)
        return self.buy * (self.scu if self.scu is not None else 1)

    @property
    def per_hour(self):
        if self.scu is None or not self.minutes:
            return None
        return self.profit / self.minutes * 60


TRADE_SCU_MIN = 0.008     # trade cargo moves in big containers: ~32 SCU per 15 s


def trip_minutes(gm, scu):
    """Rough: fly there (quantum), load here and unload there."""
    fly = starmap.LOCAL_HOP_MIN if not gm else starmap.JUMP_MIN + gm / starmap.QT_GM_PER_MIN
    return fly + 2 * starmap.STOP_MIN + 2 * (scu or 0) * TRADE_SCU_MIN


def _reported(r, side):
    """SCU players reported (stock at origin, demand at destination), or 0.
    UEX's plain scu_origin/scu_destination are default inventory sizes
    (12000, 36000...) rather than what's there: never a limit."""
    if (r.get(f"scu_{side}_users_rows") or 0) > 0:
        return int(r.get(f"scu_{side}_users") or 0)
    return 0


def best_runs(rows, terminals, capacity=None, wallet=None, n=MAX_RUNS,
              per_commodity=PER_COMMODITY, by="profit", dock_only=False):
    """The n most profitable single trips from routes rows. With no hold
    size (capacity None or 0) there's no honest load: runs are per SCU
    (scu None, profit per SCU), best margin per SCU first. dock_only: a ship
    that can't use a hangar (Hull C): both ends need a loading dock."""
    by_id = {t["id"]: t for t in terminals}
    runs = []
    for r in rows:
        buy, sell = r.get("price_origin") or 0, r.get("price_destination") or 0
        if buy <= 0 or sell <= buy or (r.get("scu_origin") or 0) <= 0:
            continue
        if dock_only and not (r.get("has_loading_dock_origin")
                              and r.get("has_loading_dock_destination")):
            continue
        if capacity:
            limits = [("hold", int(capacity))]
            stock, demand = _reported(r, "origin"), _reported(r, "destination")
            if stock > 0:
                limits.append(("stock", stock))
            if demand > 0:
                limits.append(("demand", demand))
            if wallet is not None:
                limits.append(("wallet", int(wallet // buy)))
            limit, scu = min(limits, key=lambda kv: kv[1])
            if scu <= 0:
                continue
            profit = scu * (sell - buy)
        else:
            limit, scu, profit = "per SCU", None, sell - buy
        dest = by_id.get(r.get("id_terminal_destination"))
        place = _place(dest) if dest else (r.get("destination_terminal_name") or "?")
        system = r.get("destination_star_system_name")
        gm = r.get("distance")
        name = r.get("commodity_name") or "?"
        runs.append(Run(name, (r.get("commodity_code") or name[:4]).upper(), place,
                        system if system and system != r.get("origin_star_system_name") else None,
                        buy, sell, scu, limit, profit, gm,
                        trip_minutes(gm, scu)))
    if by == "per_hour" and capacity:
        runs.sort(key=lambda x: -(x.per_hour or 0))
    elif by == "margin":
        runs.sort(key=lambda x: (-x.margin, x.buy))
    else:
        runs.sort(key=lambda x: (-x.profit, x.minutes))
    out, seen = [], {}
    for run in runs:
        if seen.get(run.commodity, 0) >= per_commodity:
            continue
        if any(o.commodity == run.commodity and o.destination == run.destination for o in out):
            continue          # the same trip from the other terminal here
        seen[run.commodity] = seen.get(run.commodity, 0) + 1
        out.append(run)
        if len(out) >= n:
            break
    return out


@dataclass
class Bargain:
    """A commodity sold here, with the trip that pays most back on it."""
    run: Run                # the trip with the best yield (sell / buy)
    average: float | None   # UEX's average buy price, all terminals (for reference)

    @property
    def yield_pct(self):    # percent gained on what you pay
        return self.run.margin

    @property
    def discount(self):     # percent under the average (negative: over), or None
        return (1 - self.run.buy / self.average) * 100 if self.average else None


def bargains(rows, terminals, averages, capacity=None, wallet=None, n=MAX_RUNS,
             dock_only=False):
    """What's cheapest to buy here for the most it sells for: per commodity
    the trip with the best yield (sell / buy), highest yield first, the
    cheaper one first on a tie."""
    by_commodity = {}
    for r in rows:
        by_commodity.setdefault(r.get("id_commodity"), []).append(r)
    out = []
    for cid, rs in by_commodity.items():
        best = best_runs(rs, terminals, capacity, wallet, n=1, by="margin",
                         dock_only=dock_only)
        if best:
            out.append(Bargain(best[0], averages.get(cid)))
    out.sort(key=lambda b: (-b.yield_pct, b.run.buy))
    return out[:n]


def system_runs(prices, terminals, system, capacity=None, wallet=None, codes=None,
                n=5, per_commodity=PER_COMMODITY, dock_only=False, now=None):
    """The n most profitable station-to-station trips inside `system` (a
    star system name), from every terminal's prices: buy where it's sold
    (price_buy), sell where it's bought for more (price_sell). The load is
    the hold, cut to the stock there (scu_buy) and what the wallet buys.
    Common goods carry UEX's default inventory sizes (12,000, 24,000 ...),
    bigger than any hold, so they never limit; rare ones (Compboard, Diamond)
    carry real, small figures that do. No hold size: per SCU, like best_runs.
    One trip per commodity and destination, and per commodity and origin
    (neighbouring outposts often sell at the same price)."""
    now = time.time() if now is None else now
    codes = codes or {}
    terms = {t["id"]: t for t in terminals if t.get("star_system_name") == system}
    sellers, buyers = {}, {}             # commodity id -> [(price, terminal)]
    for r in prices:
        t = terms.get(r.get("id_terminal"))
        if t is None or now - (r.get("date_modified") or 0) > PRICE_MAX_AGE_S:
            continue
        if dock_only and not t.get("has_loading_dock"):
            continue
        cid = r.get("id_commodity")
        if (r.get("price_buy") or 0) > 0 and (r.get("scu_buy") or 0) > 0:
            sellers.setdefault(cid, []).append((r["price_buy"], t, r))
        if (r.get("price_sell") or 0) > 0:
            buyers.setdefault(cid, []).append((r["price_sell"], t, r))
    runs = []
    for cid, offers in sellers.items():
        for buy, ta, r in offers:
            for sell, tb, _ in buyers.get(cid, ()):
                if sell <= buy or _place(ta) == _place(tb):
                    continue
                if capacity:
                    limits = [("hold", int(capacity)), ("stock", int(r["scu_buy"]))]
                    if wallet is not None:
                        limits.append(("wallet", int(wallet // buy)))
                    limit, scu = min(limits, key=lambda kv: kv[1])
                    if scu <= 0:
                        continue
                    profit = scu * (sell - buy)
                else:
                    limit, scu, profit = "per SCU", None, sell - buy
                minutes, gm = starmap.travel(_place(ta), _place(tb))
                minutes += 2 * starmap.STOP_MIN + 2 * (scu or 0) * TRADE_SCU_MIN
                name = r.get("commodity_name") or "?"
                runs.append(Run(name, (codes.get(cid) or name[:4]).upper(), _place(tb), None,
                                buy, sell, scu, limit, profit, gm, minutes, _place(ta)))
    runs.sort(key=lambda x: (-x.profit, x.minutes))
    out, seen = [], {}
    for run in runs:
        if seen.get(run.commodity, 0) >= per_commodity:
            continue
        if any(o.commodity == run.commodity and (o.destination == run.destination
                                                 or o.origin == run.origin) for o in out):
            continue
        seen[run.commodity] = seen.get(run.commodity, 0) + 1
        out.append(run)
        if len(out) >= n:
            break
    return out


SALVAGE_CODES = ("RMC", "CMAT", "SCRA")    # what salvage ships bring home


@dataclass
class Sale:
    """Where one commodity sells best in a system."""
    name: str
    code: str
    price: float            # per SCU, the best
    where: str
    next_price: float | None    # the second-best place
    next_where: str | None
    places: int             # how many places buy it
    age_s: float            # age of the best price
    ranked: tuple = ()      # ((place, price), ...) best first


def sell_board(prices, terminals, system, ids, codes=None, now=None):
    """[Sale] for each commodity id in `ids` that something in `system`
    buys, highest price first (prices under PRICE_MAX_AGE_S old)."""
    now = time.time() if now is None else now
    codes = codes or {}
    terms = {t["id"]: t for t in terminals if t.get("star_system_name") == system}
    by = {}
    for r in prices:
        cid = r.get("id_commodity")
        t = terms.get(r.get("id_terminal"))
        if cid not in ids or t is None or (r.get("price_sell") or 0) <= 0:
            continue
        if now - (r.get("date_modified") or 0) > PRICE_MAX_AGE_S:
            continue
        by.setdefault(cid, {})
        place = _place(t)
        old = by[cid].get(place)
        if old is None or r["price_sell"] > old[0]:
            by[cid][place] = (r["price_sell"], r)
    out = []
    for cid, places in by.items():
        ranked = sorted(places.items(), key=lambda kv: -kv[1][0])
        (where, (price, r)), nxt = ranked[0], ranked[1] if len(ranked) > 1 else None
        name = r.get("commodity_name") or "?"
        out.append(Sale(name, (codes.get(cid) or name[:4]).upper(), price, where,
                        nxt[1][0] if nxt else None, nxt[0] if nxt else None, len(ranked),
                        now - (r.get("date_modified") or now),
                        tuple((pl, pr) for pl, (pr, _r) in ranked)))
    out.sort(key=lambda x: -x.price)
    return out


def _get(resource, **params):
    q = "&".join(f"{k}={v}" for k, v in params.items())
    req = urllib.request.Request(f"{API}{resource}?{q}", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        d = json.loads(r.read(20_000_000))
    if d.get("status") != "ok":
        raise ValueError(f"UEX {resource}: {d.get('status')} {d.get('message') or ''}".strip())
    return d.get("data") or []


class UexTrade:
    """Fetches in the background; want() and runs() never block."""

    def __init__(self, enabled=True, cache=CACHE_FILE):
        self.enabled = enabled
        self.cache = cache
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._names = ()
        self._terminals = []
        self._terminals_at = 0.0
        self._averages = {}      # commodity id -> average buy price
        self._codes = {}         # commodity id -> code ('SILI')
        self._kinds = {}         # commodity id -> 'mining' / 'salvage'
        self._prices = ([], 0.0) # every terminal's prices, fetched at
        self._routes = {}        # terminal id -> (rows, fetched at)
        self._failed_at = 0.0
        self._force = False      # refresh(): fetch again now, whatever the age
        self._forced_at = 0.0
        self.busy = False        # fetching now
        self.error = None
        self._load()
        if enabled:
            threading.Thread(target=self._run, name="uex", daemon=True).start()

    def _load(self):
        try:
            d = json.loads(self.cache.read_text())
            self._terminals, self._terminals_at = d["terminals"], d["at"]
            self._averages = {int(k): v for k, v in (d.get("averages") or {}).items()}
            self._codes = {int(k): v for k, v in (d.get("codes") or {}).items()}
            self._kinds = {int(k): v for k, v in (d.get("kinds") or {}).items()}
        except (OSError, ValueError, KeyError):
            pass

    def want(self, names):
        """Where you are now (place names, widest first)."""
        names = tuple(n for n in (names or ()) if n)
        if names != self._names:
            self._names = names
            self._wake.set()

    def refresh(self):
        """Ask UEX again now for the prices here and in the system (a deck key).
        False when it asked under FORCE_GAP_S ago (UEX only updates hourly:
        no need to hammer it)."""
        now = time.time()
        if now - self._forced_at < FORCE_GAP_S:
            return False
        self._forced_at, self._force, self._failed_at = now, True, 0.0
        self._wake.set()
        return True

    def status(self):
        """(place, terminals, runs fetched at or None, error or None) for here."""
        with self._lock:
            place, terms = match_terminals(self._names, self._terminals)
            got = [self._routes[t["id"]][1] for t in terms if t["id"] in self._routes]
            return place, terms, (min(got) if got and len(got) == len(terms) else None), \
                self.error

    def runs(self, capacity=None, wallet=None, n=MAX_RUNS, per_commodity=PER_COMMODITY,
             dock_only=False):
        with self._lock:
            _, terms = match_terminals(self._names, self._terminals)
            rows = [r for t in terms for r in self._routes.get(t["id"], ((), 0))[0]]
            return best_runs(rows, self._terminals, capacity, wallet, n, per_commodity,
                             dock_only=dock_only)

    def bargains(self, capacity=None, wallet=None, n=MAX_RUNS, dock_only=False):
        with self._lock:
            _, terms = match_terminals(self._names, self._terminals)
            rows = [r for t in terms for r in self._routes.get(t["id"], ((), 0))[0]]
            return bargains(rows, self._terminals, self._averages, capacity, wallet, n,
                            dock_only=dock_only)

    def system(self):
        """The star system you're in (from the terminals here), or None."""
        with self._lock:
            _, terms = match_terminals(self._names, self._terminals)
        for t in terms:
            if t.get("star_system_name"):
                return t["star_system_name"]
        systems = {t.get("star_system_name") for t in self._terminals}
        for name in reversed(self._names):
            bare = name.removesuffix(" System")    # open space: 'Stanton System', 'Stanton'
            if bare in systems:
                return bare
            sysname = starmap.locate(name).system
            if sysname:
                return sysname
        return None

    def system_runs(self, capacity=None, wallet=None, n=5, dock_only=False):
        """(system, runs, prices fetched at or None)."""
        system = self.system()
        with self._lock:
            prices, at = self._prices
            if not system or not prices:
                return system, [], (at or None)
            return system, system_runs(prices, self._terminals, system, capacity, wallet,
                                       self._codes, n, dock_only=dock_only), at

    def sales(self, kind):
        """(system, [Sale] for 'mining' or 'salvage' goods, prices fetched at or None)."""
        system = self.system()
        with self._lock:
            prices, at = self._prices
            ids = {cid for cid, k in self._kinds.items() if k == kind}
            if not system or not prices:
                return system, [], (at or None)
            return system, sell_board(prices, self._terminals, system, ids, self._codes), at

    def services(self):
        """(place, [terminal dicts]) for where you are: what UEX knows is here."""
        with self._lock:
            return match_terminals(self._names, self._terminals)

    def _run(self):
        while True:
            self._wake.wait(60)
            self._wake.clear()
            if time.time() - self._failed_at < RETRY_S:
                continue
            force, self._force = self._force, False
            self.busy = True
            try:
                self._refresh(force)
                self.error = None
            except (OSError, ValueError, urllib.error.URLError) as e:
                self._failed_at = time.time()
                self.error = str(getattr(e, "reason", e))[:80]
                log.warning("uex: %s", self.error)
            finally:
                self.busy = False

    def _refresh(self, force=False):
        """Fetch what's missing or stale; force: the prices and the routes
        from here again, whatever their age."""
        now = time.time()
        if force:
            log.info("uex: refreshing (asked from the deck)")
        if (not self._terminals or not self._averages or not self._codes or not self._kinds
                or now - self._terminals_at > TERMINALS_TTL_S):
            terms = _get("terminals", type="commodity")
            commodities = _get("commodities")
            avgs = {c["id"]: c["price_buy"] for c in commodities if c.get("price_buy")}
            codes = {c["id"]: c["code"] for c in commodities if c.get("code")}
            kinds = {c["id"]: "salvage" if c.get("code") in SALVAGE_CODES else "mining"
                     for c in commodities
                     if c.get("is_mineral") or c.get("code") in SALVAGE_CODES}
            with self._lock:
                self._terminals, self._terminals_at = terms, now
                self._averages, self._codes, self._kinds = avgs, codes, kinds
            log.info("uex: %d commodity terminals, %d commodity prices", len(terms), len(avgs))
            try:
                self.cache.parent.mkdir(parents=True, exist_ok=True)
                self.cache.write_text(json.dumps({"at": now, "terminals": terms,
                                                  "averages": avgs, "codes": codes,
                                                  "kinds": kinds}))
            except OSError as e:
                log.warning("uex: can't write %s: %s", self.cache, e)
        if self._names and (force or now - self._prices[1] > ROUTES_TTL_S):
            rows = _get("commodities_prices_all")
            with self._lock:
                self._prices = (rows, now)
            log.info("uex: %d prices at every terminal", len(rows))
        with self._lock:
            place, terms = match_terminals(self._names, self._terminals)
        if self._names and not terms:
            log.info("uex: no commodity terminal known at %s", " / ".join(self._names))
        for t in terms:
            got = self._routes.get(t["id"])
            if got and now - got[1] < ROUTES_TTL_S and not force:
                continue
            rows = _get("commodities_routes", id_terminal_origin=t["id"])
            with self._lock:
                self._routes[t["id"]] = (rows, now)
            log.info("uex: %d routes from %s (%s)", len(rows), t.get("nickname"), place)
