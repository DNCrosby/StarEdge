"""Which panels are on over the game: stored, recalled, and put back.

Every panel starts off. hud.json in the config folder keeps two sets: the one
you stored (the Store button or its hotkey) and the last one in use, written
whenever it changes, so a crash can't lose it. The option "hud_start" says
what StarEdge starts with (STARTS). A restart from StarEdge's own button keeps
the panels as they are.
"""
import json
import logging
import os

from . import scanhud, serverhud
from .paths import CONFIG_DIR

log = logging.getLogger(__name__)

FILE = CONFIG_DIR / "hud.json"
STARTS = (("crash", "All off, or as they were after a crash"),
          ("off", "All off, always"),
          ("stored", "The stored panels"),
          ("last", "As they were last time"))
_file = None             # None: don't write (the demo)
_data = {}


def current():
    return {"server": serverhud.shown, "route": serverhud.route_shown, "scan": scanhud.shown,
            "swap": serverhud.swapped, "focus": serverhud.focus}


def apply(d):
    serverhud.shown = bool(d.get("server"))
    serverhud.route_shown = bool(d.get("route"))
    scanhud.shown = bool(d.get("scan"))
    serverhud.swapped = bool(d.get("swap"))
    serverhud.focus = d.get("focus") if isinstance(d.get("focus"), str) else None
    serverhud.write()


def names(d):
    """'server, route' for a set, or 'all off'."""
    on = [n for n in ("server", "route", "scan") if d.get(n)]
    return (", ".join(on) or "all off") + (", sides swapped" if d.get("swap") else "")


def _load(file):
    try:
        d = json.loads(file.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log.warning("hud: can't read %s: %s", file, e)
        return {}
    return {k: v for k, v in d.items() if isinstance(v, (dict, bool))} if isinstance(d, dict) else {}


def _save():
    if _file is None:
        return
    try:
        _file.parent.mkdir(parents=True, exist_ok=True)
        tmp = _file.with_suffix(".tmp")
        tmp.write_text(json.dumps(_data, indent=1) + "\n")
        os.replace(tmp, _file)
    except OSError as e:
        log.warning("hud: can't write %s: %s", _file, e)


def begin(mode, demo=False, file=FILE):
    """At the start: the panels this run begins with."""
    global _file, _data
    _data = _load(file)
    if demo:                                 # everything on, to look at; nothing kept
        _file = None
        apply({"server": True, "route": True, "scan": True})
        return
    _file = file
    last, stored = _data.get("last") or {}, _data.get("stored") or {}
    crashed, restarted = _data.get("running") is True, _data.get("restart") is True
    if restarted or mode == "last" or (mode == "crash" and crashed):
        start, why = last, "restarted" if restarted else "after a crash" if crashed else "last time's"
    elif mode == "stored":
        start, why = stored, "stored"
    else:
        start, why = {}, "off at the start"
    log.info("hud: %s (%s)", names(start), why)
    apply(start)
    _data.update(last=current(), running=True, restart=False)
    _save()


def track():
    """Note a change (once a second), for after a crash."""
    if _file is not None and _data.get("last") != current():
        _data["last"] = current()
        _save()


def end(restart=False):
    """A proper stop, so the next start isn't after a crash."""
    if _file is not None:
        _data.update(last=current(), running=False, restart=restart)
        _save()


def store():
    d = current()
    d["focus"] = None                        # that contract is gone another day
    _data["stored"] = d
    _save()
    log.info("hud: stored %s", names(d))
    return d


def stored():
    return _data.get("stored")


def recall():
    """The stored panels back on; None when nothing's stored."""
    d = stored()
    if d is not None:
        apply(d)
        track()
        log.info("hud: recalled %s", names(d))
    return d
