"""What a scan signature is, for the overlay's SCAN panel.

In scan mode the game shows the signature of what you aim at as a bare number
("21,500"). It's the signature of one rock (or salvage panel) times how many
are in the cluster: 21,500 = 5 x Ice (4,300). ocr.py reads the number
(region "signature"); this looks it up, adds what it sells for (UEX), keeps
the last few seen, and writes scan_hud.json in StarEdge's state folder for the
overlay (a separate process, overlay.py).

The panel shows in scan, mining and salvage mode while its
hotkey (commands.py) has it on. It needs OCR and the overlay (app.py starts Feeder).
"""
import json
import logging
import threading
import time

from . import files
from .paths import STATE_DIR

log = logging.getLogger(__name__)

FILE = STATE_DIR / "scan_hud.json"
STALE_S = 5              # the overlay hides the panel when the file is older
EVERY_S = 0.3
MODES = ("SCANNING", "MINING", "SALVAGE")
LINGER_S = 4             # the panel stays this long after leaving those modes
SEEN_MAX = 6             # signatures listed under the current one
SEEN_S = 20 * 60         # and for how long
SETTLE_S = 1.2           # a signature is listed as seen after this long
GROUND_M = 10_000        # radar altitude under this: over ground, gems are likely

UNKNOWN = "no rock, gem or salvage has this signature"
UNKNOWN_MOVING = "the number keeps changing: a ship or other contact, not a rock"
PIN_S = 15               # the same number with and without the pin's digit, this close
MOVING = 3               # this many unknown numbers in PIN_S: it's changing

current = None           # the panel's data last worked out (also for the Edge's HUD page)
enabled = False          # a Feeder is running (set by app.py)
shown = False            # the panel is on (the scan panel hotkey)

# Signature of one rock, by the ore that gives the deposit its name. Community
# tables (starvein.app, scminer.rocks for 5.0; they agree); Gold, Aslarite,
# Iron, Copper, Ice and the panels were seen as exact multiples on LIVE 5.0,
# 2026-12-22. A patch can change them.
ORES = {
    "Quantainium": (3170, "Legendary"), "Stileron": (3185, "Legendary"),
    "Savrilium": (3200, "Legendary"),
    "Ouratite": (3370, "Epic"), "Riccite": (3385, "Epic"), "Lindinium": (3400, "Epic"),
    "Beryl": (3540, "Rare"), "Taranite": (3555, "Rare"), "Borase": (3570, "Rare"),
    "Gold": (3585, "Rare"), "Bexalite": (3600, "Rare"),
    "Laranite": (3825, "Uncommon"), "Aslarite": (3840, "Uncommon"),
    "Titanium": (3855, "Uncommon"), "Tungsten": (3870, "Uncommon"),
    "Agricium": (3885, "Uncommon"), "Torite": (3900, "Uncommon"),
    "Hephaestanite": (4180, "Common"), "Tin": (4195, "Common"), "Quartz": (4210, "Common"),
    "Corundum": (4225, "Common"), "Copper": (4240, "Common"), "Silicon": (4255, "Common"),
    "Iron": (4270, "Common"), "Aluminum": (4285, "Common"), "Ice": (4300, "Common"),
}
# lesser ores that come mixed in (starvein.app)
ALSO = {
    "Quantainium": "Beryl", "Stileron": "Taranite", "Savrilium": "Gold",
    "Ouratite": "Agricium", "Riccite": "Laranite", "Lindinium": "Tungsten",
    "Borase": "Gold, Bexalite", "Gold": "Borase, Bexalite", "Bexalite": "Gold, Borase",
    "Laranite": "Tungsten", "Aslarite": "Titanium, Agricium",
    "Titanium": "Aslarite, Agricium", "Tungsten": "Laranite",
    "Agricium": "Titanium, Aslarite", "Hephaestanite": "Quartz, Silicon", "Tin": "Copper",
    "Quartz": "Hephaestanite, Silicon", "Corundum": "Aluminum", "Copper": "Tin",
    "Silicon": "Hephaestanite, Quartz", "Aluminum": "Corundum",
}
PANEL, HAND, ROC = 2000, 3000, 4000
WRECKS = {1700: "small", 1850: "medium", 2400: "large", 3000: "capital"}
MAX_ROCKS, MAX_PANELS, MAX_GEMS = 15, 50, 25


def identify(sig, ground=False):
    """What a signature can be, likeliest first: [{"kind", "name", "n",
    "tier", "also"}] with kind ore / salvage / gems. Only exact multiples count.
    ground: over a surface, so gem deposits come before salvage."""
    sig = int(sig)
    ores = [dict(kind="ore", name=name, n=sig // base, tier=tier, also=ALSO.get(name, ""))
            for name, (base, tier) in ORES.items()
            if sig % base == 0 and 1 <= sig // base <= MAX_ROCKS]
    ores.sort(key=lambda m: m["n"])
    salvage, gems = [], []
    if sig % PANEL == 0 and 1 <= sig // PANEL <= MAX_PANELS:
        salvage.append(dict(kind="salvage", name="Salvage panels", n=sig // PANEL, tier="Salvage",
                            also=""))
    if sig in WRECKS:
        salvage.append(dict(kind="salvage", name=f"Wreck debris ({WRECKS[sig]} ship)", n=1,
                            tier="Salvage", also=""))
    for base, name in ((ROC, "ROC gems"), (HAND, "Hand-mined gems")):
        if sig % base == 0 and 1 <= sig // base <= MAX_GEMS:
            gems.append(dict(kind="gems", name=name, n=sig // base, tier="Ground", also=""))
    return ores + (gems + salvage if ground else salvage + gems)


def without_pin(sig):
    """OCR sometimes reads the pin icon before the number as a digit (27,170
    for 7,170): when `sig` is nothing known but is without its first digit,
    the latter."""
    sig = int(sig)
    rest = str(sig)[1:]
    if not identify(sig) and len(rest) >= 4 and rest[0] != "0" and identify(int(rest)):
        return int(rest)
    return sig


MIX_ROCKS = 10           # a mixed cluster has at most this many rocks
MIXES = 3                # guesses shown
NEAR = 15                # "close to 9 x Gold": this far off at most


def mixes(sig, around=()):
    """Two kinds of rock that add up to `sig` exactly, likeliest first: [{"parts":
    [{"n", "name", "tier"}, ...], "around": how many of the two were scanned
    here lately}]. Only guesses: about half of all numbers fit some mix of up
    to 8 rocks by chance, so ores in `around` (seen lately) come first."""
    sig, out = int(sig), []
    ores = list(ORES.items())
    for i, (a, (x, ta)) in enumerate(ores):
        for b, (y, tb) in ores[i + 1:]:
            for n in range(1, min(MIX_ROCKS, sig // x + 1)):
                m, rest = divmod(sig - n * x, y)
                if rest == 0 and 1 <= m <= MIX_ROCKS - n:
                    out.append({"parts": [{"n": n, "name": a, "tier": ta}, {"n": m, "name": b, "tier": tb}],
                                "around": (a in around) + (b in around)})
    out.sort(key=lambda g: (-g["around"], sum(p["n"] for p in g["parts"])))
    return out[:MIXES]


def near(sig):
    """{"n", "name", "sig", "off"}: the closest whole number of one rock when it's
    within NEAR (a misread digit, or a value a patch changed), else None."""
    sig = int(sig)
    best = None
    for name, (base, _tier) in ORES.items():
        n = round(sig / base)
        off = sig - n * base
        if 1 <= n <= MAX_ROCKS and 0 < abs(off) <= NEAR and (best is None or abs(off) < abs(best["off"])):
            best = {"n": n, "name": name, "sig": n * base, "off": off}
    return best


def mix_text(g):
    """'3 × Gold + 5 × Ice'"""
    return " + ".join(f"{p['n']} × {p['name']}" for p in g["parts"])


def why(entry):
    """What to say under a number that isn't a known rock: [line]."""
    if entry.get("moving"):
        return [UNKNOWN_MOVING]
    out, mix = [], entry.get("mix") or []
    if mix:
        a = mix[0]["around"]
        out.append("a guess: adds up exactly" + (", both scanned here" if a == 2 else
                                                 ", one of them scanned here" if a else ""))
        if mix[1:]:
            out.append("or " + ", or ".join(mix_text(g) for g in mix[1:]))
    else:
        out.append(UNKNOWN)
    if entry.get("near"):
        c = entry["near"]
        out.append(f"{abs(c['off'])} {'more' if c['off'] > 0 else 'less'} than {c['n']} × {c['name']} ({c['sig']:,})")
    return out


def price_of(match, sales):
    """{"price", "where"} for a match's ore (refined) from {name: Sale}, or {}."""
    sale = sales.get(match["name"]) if match["kind"] == "ore" else None
    return {"price": sale.price, "where": sale.where} if sale else {}


class Scan:
    """Follows the signature read off the screen and builds the panel's data."""

    def __init__(self, uex=None):
        self.uex = uex
        self.seen = []            # [(signature, ground, last seen)], newest first
        self.active_at = -1e9
        self.last = None
        self.since = 0.0          # when the current signature first read
        self.unknown = {}         # numbers that match nothing -> when last read
        self.known = {}           # numbers that match something -> when last read

    def model(self, s, now=None):
        """The panel's data, or None when there's nothing to show."""
        now = time.time() if now is None else now
        mode = s.operator_mode if s.live and s.in_vehicle and s.seated else None
        if mode in MODES:
            self.active_at = now
        elif now - self.active_at > LINGER_S:
            self.last = None
            return None
        sig = s.screen.get("signature") if mode == "SCANNING" else None
        if sig is not None:
            sig = without_pin(sig)
            self.unknown = {k: t for k, t in self.unknown.items() if now - t < PIN_S}
            self.known = {k: t for k, t in self.known.items() if now - t < PIN_S}
            if not identify(sig):                 # 1,520 right after 11,520: its first digit lost
                whole = [k for k in self.known if str(k)[1:] == str(int(sig))]
                sig = whole[0] if whole else sig
            if identify(sig):
                self.known[int(sig)] = now
            else:
                rest = str(int(sig))[1:]          # 24,466 right after 4,466: the pin again
                if len(rest) >= 4 and int(rest) in self.unknown:
                    sig = int(rest)
                self.unknown[int(sig)] = now
        if sig != self.last:
            self.since = now
        alt = s.radar_altitude
        ground = alt is not None and alt < GROUND_M
        # listed once it has held for more than one read: a misread doesn't
        if sig is not None and now - self.since >= SETTLE_S and identify(sig, ground):
            self.seen = [x for x in self.seen if x[0] != sig]
            self.seen.insert(0, (sig, ground, now))
        self.seen = [x for x in self.seen if now - x[2] < SEEN_S][:SEEN_MAX + 1]
        if sig != self.last and sig is not None:
            log.info("scan: %d = %s", sig, ", ".join(
                f"{m['n']} x {m['name']}" for m in identify(sig, ground)) or "no match")
        self.last = sig

        system, ores, scrap = None, {}, []
        if self.uex is not None:
            self.uex.want(s.location or [])
            system, sales, _at = self.uex.sales("mining")
            ores = {x.name: x for x in sales}
            scrap = [{"code": x.code, "price": x.price, "where": x.where}
                     for x in self.uex.sales("salvage")[1]]

        around = {m[0]["name"] for v, _g, _t in self.seen if (m := identify(v)) and m[0]["kind"] == "ore"}

        def entry(value, over_ground):
            e = {"sig": int(value), "moving": len(self.unknown) >= MOVING, "matches": [
                {**m, **price_of(m, ores)} for m in identify(value, over_ground)]}
            if not e["matches"] and not e["moving"]:       # no rock: what it might be instead
                e["mix"], e["near"] = mixes(value, around), near(value)
                for g in e["mix"]:
                    for part in g["parts"]:
                        part.update(price_of(dict(part, kind="ore"), ores))
            return e
        return {"mode": mode or "", "system": system, "salvage": scrap,
                "prices": self.uex is not None,
                "now": entry(sig, ground) if sig is not None else None,
                "seen": [entry(v, g) for v, g, _t in self.seen if v != sig][:SEEN_MAX]}


class Feeder(threading.Thread):
    """Writes scan_hud.json: at once when it changes, else every second."""

    def __init__(self, state, uex=None):
        super().__init__(daemon=True, name="scanhud")
        self.state, self.scan = state, Scan(uex)

    def run(self):
        global current
        last, at = None, 0.0
        while True:
            try:
                current = self.scan.model(self.state.snapshot())
                model = current if shown else None
                now = time.time()
                if model != last or (model is not None and now - at > 1.0):
                    write(model, now)
                    last, at = model, now
            except Exception:
                log.exception("scan hud failed")
                time.sleep(5)
            time.sleep(EVERY_S)


def toggle():
    global shown
    shown = not shown
    log.info("scan panel: %s", "on" if shown else "off")
    return shown


_failing = False          # the last write went wrong


def write(model, now=None, path=FILE):
    global _failing
    try:
        files.write(path, json.dumps({"at": now or time.time(), "scan": model}))
        _failing = False
    except OSError as e:
        if not _failing:              # once, not every second
            log.warning("scan hud: can't write %s: %s", path, e)
        _failing = True


def read(path=FILE, now=None):
    """For the overlay: the data to draw, or None (off, stale or missing)."""
    now = time.time() if now is None else now
    try:
        data = json.loads(files.read(path))
    except (OSError, ValueError):
        return None
    return data.get("scan") if now - data.get("at", 0) <= STALE_S else None
