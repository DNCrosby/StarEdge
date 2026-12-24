"""Names for the items Game.log reports by class (klwe_pistol_energy_01 ->
'Arclight Pistol'), and magazine sizes, from the Star Citizen wiki API.

Looked up once each in the background and kept in StarEdge's cache folder: items.json.
Only the item's class name is sent. Until an answer comes (or offline) the
class name is tidied up instead ('KLWE pistol energy').
"""
import json
import logging
import os
import queue
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import gamemodels
from .paths import CACHE_DIR

log = logging.getLogger(__name__)
API = "https://api.star-citizen.wiki/api/v2/items/"
USER_AGENT = "StarEdge/0.1 (Star Citizen telemetry on the Xeneon Edge)"
CACHE_FILE = CACHE_DIR / "items.json"
TIMEOUT = 15


def tidy(cls):
    """A readable stand-in for a class name."""
    parts = [p for p in cls.split("_") if not p.isdigit()]
    if not parts:
        return cls
    return " ".join([parts[0].upper()] + parts[1:])


class Items:
    def __init__(self, enabled=True, cache=CACHE_FILE):
        self.enabled, self.cache = enabled, cache
        gamemodels.current.folder = cache.parent / "item_art"
        self._lock = threading.Lock()
        self._known = {}        # class -> {"name", "capacity"} or None (not found)
        self._asked = set()
        self._q = queue.Queue()
        try:
            self._known = json.loads(cache.read_text())
        except (OSError, ValueError):
            pass
        if enabled:
            threading.Thread(target=self._run, name="items", daemon=True).start()

    def _want(self, cls):
        if self.enabled and cls and cls not in self._known and cls not in self._asked:
            self._asked.add(cls)
            self._q.put(cls)

    def name(self, cls):
        if not cls:
            return ""
        with self._lock:
            got = self._known.get(cls)
        self._want(cls)
        return (got or {}).get("name") or tidy(cls)

    def capacity(self, cls):
        """Rounds in a magazine (or charges in a battery), or None."""
        if not cls:
            return None
        with self._lock:
            got = self._known.get(cls)
        self._want(cls)
        return (got or {}).get("capacity")

    def _run(self):
        while True:
            cls = self._q.get()
            try:
                req = urllib.request.Request(API + urllib.parse.quote(cls),
                                             headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                    d = json.loads(r.read(5_000_000)).get("data") or {}
                cap = ((d.get("magazine") or {}).get("max_ammo_count")
                       or (d.get("ammunition") or {}).get("capacity"))
                got = {"name": d.get("name"), "capacity": cap} if d.get("name") else None
            except urllib.error.HTTPError as e:
                got = None if e.code == 404 else "retry"
            except (urllib.error.URLError, OSError, ValueError) as e:
                log.info("items: can't look up %s: %s", cls, getattr(e, "reason", e))
                got = "retry"
            if got == "retry":
                self._asked.discard(cls)        # try again next time it's shown
                threading.Event().wait(60)
                continue
            with self._lock:
                self._known[cls] = got
                data = json.dumps(self._known)
            try:
                self.cache.parent.mkdir(parents=True, exist_ok=True)
                self.cache.write_text(data)
            except OSError as e:
                log.warning("items: can't write %s: %s", self.cache, e)
