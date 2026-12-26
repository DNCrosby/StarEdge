"""The look of the Xeneon Edge's instruments, picked on the control window's
Themes tab.

Kept in CONFIG_DIR/theme.json and read again whenever it changes, so a new
pick shows at once, without a restart: {"theme": "default"}
"""
import json
import logging
import threading
import time

from . import files
from .paths import CONFIG_DIR

log = logging.getLogger(__name__)
FILE = CONFIG_DIR / "theme.json"
DEFAULT, TAPES, GAUGES = "default", "tapes", "gauges"
THEMES = (          # (key, name, what's different)
    (DEFAULT, "Default", "With no reading, a red flag (ALT, RA) swings in over an altimeter's wheel."),
    (TAPES, "Tapes", "No flags on the altimeters: above what they can measure, and in space, "
                     "the wheel rolls on to a red and white striped end that reads OUT OF RANGE."),
    (GAUGES, "Gauges", "Round instruments, like an aircraft's panel. The altimeters have real ones' hands, "
                       "the long one for hundreds and tens, the short broad one for thousands, "
                       "the thin one for ten thousands."))
KEYS = tuple(k for k, _n, _d in THEMES)
CHECK_S = 1.0               # how often the file is looked at for changes

_lock = threading.Lock()
_cache = {"mtime": None, "checked": None, "theme": DEFAULT}


def current():
    """The theme's key."""
    now = time.monotonic()
    with _lock:
        if _cache["checked"] is not None and now - _cache["checked"] < CHECK_S:
            return _cache["theme"]
        _cache["checked"] = now
        try:
            mtime = FILE.stat().st_mtime_ns
        except OSError:
            mtime = None
        if mtime != _cache["mtime"]:
            got = None
            if mtime is not None:
                try:
                    got = json.loads(files.read(FILE)).get("theme")
                except (OSError, ValueError, AttributeError) as e:
                    log.warning("theme: can't read %s (%s): using the default", FILE, e)
            _cache.update(mtime=mtime, theme=got if got in KEYS else DEFAULT)
            log.info("theme: %s", _cache["theme"])
        return _cache["theme"]


def save(key):
    """Keep the pick; whatever draws the Edge follows by itself. OSError when
    it can't be written."""
    if key not in KEYS:
        raise ValueError(key)
    files.write(FILE, json.dumps({"theme": key}))
    with _lock:                       # this process sees it at once
        _cache.update(theme=key, mtime=FILE.stat().st_mtime_ns, checked=time.monotonic())
