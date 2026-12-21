"""What a contract pays and how long it gives you, from the Star Citizen wiki.

Game.log names each contract's template when it places the contract's
markers ("contractDefinitionId[...]"); the wiki's mission data, by the same
id, has the payout (reward_min, aUEC) and the time limit
(time_to_complete_minutes). Looked up once per template in the background
and kept in StarEdge's cache folder: contracts.json (a template's numbers only change
with a patch, so entries are re-fetched after CACHE_DAYS).

Not every template has numbers (some rewards are worked out by the game when
the contract is offered): those stay None and show as "?".

Also cleans contract titles, including the ones the StarStrings
localization mod rewrites, e.g.
  "Member | <EM3>DIRECT</EM3> Supply Haul | Area18 > Baijini Point <EM4>[100 Rep] [BP]*</EM4>"
"""
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from .paths import CACHE_DIR

log = logging.getLogger(__name__)
API = "https://api.star-citizen.wiki/api/v2/missions/"
CACHE_FILE = CACHE_DIR / "contracts.json"
CACHE_DAYS = 14
_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@dataclass
class Terms:
    reward: int | None = None        # aUEC (the template's minimum)
    minutes: int | None = None       # time limit after accepting
    title: str | None = None         # the wiki's title, for the record


class ContractInfo:
    def __init__(self, enabled=True, path=CACHE_FILE):
        self.enabled = enabled
        self.path = path
        self._lock = threading.Lock()
        self._data = {}               # template id -> {"reward", "minutes", "title", "at"}
        self._asked = set()
        self._load()

    def _load(self):
        try:
            self._data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self._data = {}

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=1))
            tmp.replace(self.path)
        except OSError as e:
            log.warning("can't write %s: %s", self.path, e)

    def terms(self, template):
        """Terms for a template id (empty Terms until looked up, or unknown)."""
        if not template:
            return Terms()
        with self._lock:
            d = self._data.get(template)
            stale = d is None or time.time() - d.get("at", 0) > CACHE_DAYS * 86400
            if stale and self.enabled and template not in self._asked and _ID.match(template):
                self._asked.add(template)
                threading.Thread(target=self._fetch, args=(template,), daemon=True,
                                 name="contract-lookup").start()
        if not d:
            return Terms()
        return Terms(d.get("reward"), d.get("minutes"), d.get("title"))

    def _fetch(self, template):
        from . import wiki
        try:
            m = json.loads(wiki._get(API + template, 2_000_000))["data"]
        except wiki.WikiError as e:
            log.info("no wiki terms for contract %s: %s", template, e)
            m = {}
        except (ValueError, KeyError, TypeError) as e:
            log.info("no wiki terms for contract %s: %s", template, e)
            return
        reward = m.get("reward_min") or m.get("reward_max")
        minutes = m.get("time_to_complete_minutes")
        entry = {"reward": int(reward) if isinstance(reward, (int, float)) and reward > 0 else None,
                 "minutes": int(minutes) if isinstance(minutes, (int, float)) and minutes > 0 else None,
                 "title": m.get("title"), "at": time.time()}
        log.info("contract %s: %s aUEC, %s min (wiki)", template, entry["reward"], entry["minutes"])
        with self._lock:
            self._data[template] = entry
            self._save()


# ---- titles -----------------------------------------------------------------
_TAG = re.compile(r"</?EM\d>", re.I)
_REP = re.compile(r"\[(\d[\d,]*) Rep\]", re.I)
_BP = re.compile(r"\[BP\]\*?", re.I)
_RANK = re.compile(r"^\s*\w+ Rank\s*-\s*", re.I)


def clean_title(title):
    """(short title, reputation or None, awards blueprints) for a contract title,
    plain or as rewritten by StarStrings."""
    if not title:
        return title, None, False
    t = _TAG.sub("", title)
    rep = _REP.search(t)
    bp = bool(_BP.search(t))
    t = _BP.sub("", _REP.sub("", t))
    parts = [p.strip() for p in t.split("|") if p.strip()]
    if len(parts) > 1:
        # StarStrings: "Rank | Kind | From > To": keep the kind (and rank if short)
        route = [p for p in parts if ">" in p]
        rest = [p for p in parts if ">" not in p]
        t = " ".join(rest[-1:]) if rest else parts[0]
        if route:
            t = f"{t} ({route[0]})"
    t = _RANK.sub("", t)
    t = " ".join(t.split()).strip(" -:")
    return t or title, int(rep[1].replace(",", "")) if rep else None, bp
