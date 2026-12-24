"""Cargo ships: every ship's hold from the Star Citizen wiki, and the ones you
own (your fleet, kept in StarEdge's config folder: missions.json by MissionPrefs).

The catalog is the wiki's vehicle list (api.star-citizen.wiki, the same API
the ship pictures come from), kept to ships with a cargo hold and cached in
StarEdge's cache folder: cargo_ships.json for a week. Nothing about you is sent.
"""
import json
import logging
import os
import threading
import time
from pathlib import Path
from .paths import CACHE_DIR

log = logging.getLogger(__name__)
LIST_API = "https://api.star-citizen.wiki/api/v2/vehicles"
CATALOG_FILE = CACHE_DIR / "cargo_ships.json"
CATALOG_TTL_S = 7 * 24 * 3600
PAGE = 50
MAX_PAGES = 40

# Can't use a hangar: they trade only where both ends have a loading dock (the
# box outside big stations, and Levski). UEX says which have one (bigship.py).
DOCK_ONLY = {"MISC_Hull_C", "MISC_Hull_D", "MISC_Hull_E"}

# Variants that aren't separate ships you'd own (store displays).
_SKIP_SUFFIXES = ("_Display",)


def dock_only(ship):
    return bool(ship) and any(ship == d or ship.startswith(d + "_") for d in DOCK_ONLY)


def _fetch_catalog():
    from . import wiki
    ships = {}
    for page in range(1, MAX_PAGES + 1):
        url = f"{LIST_API}?page%5Bnumber%5D={page}&page%5Bsize%5D={PAGE}"
        d = json.loads(wiki._get(url, 20_000_000))
        for v in d.get("data") or []:
            cls, scu = v.get("class_name"), v.get("cargo_capacity")
            if not cls or not isinstance(scu, (int, float)) or scu <= 0:
                continue
            if cls.endswith(_SKIP_SUFFIXES):
                continue
            ships[cls] = {"name": v.get("name") or cls, "scu": int(scu),
                          "vehicle": bool(v.get("is_vehicle"))}
        meta = d.get("meta") or {}
        if page >= (meta.get("last_page") or page):
            break
    if not ships:
        raise ValueError("the wiki listed no ships with a cargo hold")
    return ships


class Catalog:
    """Ship class -> {"name", "scu", "vehicle"}; fetched in the background
    when the cache is missing or old. Never blocks."""

    def __init__(self, path=CATALOG_FILE, fetch=True):
        self.path = path
        self.ships = {}
        self.at = 0.0
        self.error = None
        self._lock = threading.Lock()
        self._busy = False
        try:
            d = json.loads(path.read_text())
            self.ships, self.at = d["ships"], d["at"]
        except (OSError, ValueError, KeyError):
            pass
        if fetch:
            self.refresh()

    def refresh(self, force=False, done=None):
        """Fetch again if old (or force). done(): called after, in that thread."""
        with self._lock:
            if self._busy or (not force and time.time() - self.at < CATALOG_TTL_S):
                return False
            self._busy = True
        threading.Thread(target=self._fetch, args=(done,), name="cargo-catalog",
                         daemon=True).start()
        return True

    def _fetch(self, done):
        try:
            ships = _fetch_catalog()
            self.ships, self.at, self.error = ships, time.time(), None
            log.info("cargo ships: %d with a hold (wiki)", len(ships))
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"at": self.at, "ships": ships}))
                tmp.replace(self.path)
            except OSError as e:
                log.warning("can't write %s: %s", self.path, e)
        except Exception as e:      # network, JSON: keep what we had
            self.error = str(e)
            log.info("cargo ships: can't fetch the list from the wiki: %s", e)
        finally:
            self._busy = False
            if done:
                done()

    def scu(self, ship):
        v = self.ships.get(ship)
        return v["scu"] if v else None

    def name(self, ship):
        v = self.ships.get(ship)
        return v["name"] if v else ship.replace("_", " ")


def short_name(name):
    """'MISC Hull C' -> 'Hull C': the maker is noise on a small button."""
    for maker in ("MISC ", "Drake ", "Anvil ", "Argo ", "RSI ", "Aegis ", "Crusader "):
        if name.startswith(maker):
            return name[len(maker):]
    return name
