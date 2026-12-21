"""Night lighting: the Xeneon Edge drawn in one colour
(red, green, amber or white, like a cockpit's night lighting), so a dark
room isn't lit up by them.

Settings live in CONFIG_DIR/night.json, written by StarEdge's options and read
again here whenever it changes, so a change shows at once, without a restart:

    {"mode": "schedule",          # off | on | schedule
     "color": "red",              # red | green | amber | white
     "start": "20:00",            # schedule: on from here (the PC's local time)...
     "end": "07:00",              # ...to here (past midnight is fine)
     "colors": {"red": "#ff2a1a", ...}}   # the shade of each colour

Everything is turned to grey by brightness, then coloured: white becomes the
chosen colour, black stays black.
"""
import json
import logging
import threading
import time
from datetime import datetime

from .paths import CONFIG_DIR

log = logging.getLogger(__name__)
FILE = CONFIG_DIR / "night.json"
MODES = ("off", "on", "schedule")
COLORS = ("red", "green", "amber", "white")
DEFAULT_COLORS = {"red": "#ff2a1a", "green": "#33ff66", "amber": "#ffb000",
                  "white": "#ffffff"}
DEFAULTS = {"mode": "off", "color": "red", "start": "20:00", "end": "07:00",
            "colors": dict(DEFAULT_COLORS)}
CHECK_S = 2.0               # how often the file is looked at for changes

_lock = threading.Lock()
_cache = {"mtime": None, "checked": 0.0, "settings": None}


def _clean(d):
    """d with every setting present and sane (bad values: the default)."""
    out = dict(DEFAULTS)
    if isinstance(d, dict):
        out.update({k: v for k, v in d.items() if k in DEFAULTS})
    if out["mode"] not in MODES:
        out["mode"] = DEFAULTS["mode"]
    if out["color"] not in COLORS:
        out["color"] = DEFAULTS["color"]
    for k in ("start", "end"):
        if parse_hm(out[k]) is None:
            out[k] = DEFAULTS[k]
    colors = dict(DEFAULT_COLORS)
    if isinstance(out["colors"], dict):
        colors.update({k: v for k, v in out["colors"].items()
                       if k in COLORS and isinstance(v, str) and v.startswith("#")})
    out["colors"] = colors
    return out


def load():
    """The settings, read again only when the file has changed."""
    now = time.monotonic()
    with _lock:
        if _cache["settings"] is not None and now - _cache["checked"] < CHECK_S:
            return _cache["settings"]
        _cache["checked"] = now
        try:
            mtime = FILE.stat().st_mtime
        except OSError:
            mtime = None
        if _cache["settings"] is None or mtime != _cache["mtime"]:
            data = {}
            if mtime is not None:
                try:
                    data = json.loads(FILE.read_text())
                except (OSError, ValueError) as e:
                    log.warning("night: can't read %s (%s); night lighting off", FILE, e)
                    data = {"mode": "off"}
            _cache["settings"], _cache["mtime"] = _clean(data), mtime
        return _cache["settings"]


def save(settings):
    """Write the settings (StarEdge's options); the Edge picks them up by itself."""
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    clean = _clean(settings)
    tmp.write_text(json.dumps(clean, indent=2))
    tmp.replace(FILE)
    with _lock:                       # this process sees the change at once too
        _cache.update(settings=clean, mtime=FILE.stat().st_mtime,
                      checked=time.monotonic())


def parse_hm(s):
    """'20:30' -> minutes after midnight (1230), or None."""
    try:
        h, m = str(s).split(":")
        h, m = int(h), int(m)
    except ValueError:
        return None
    return h * 60 + m if 0 <= h < 24 and 0 <= m < 60 else None


def in_window(start, end, now):
    """Is now (a datetime) between start and end ('HH:MM', local time)? The
    window may run past midnight (20:00 to 07:00); start == end: never."""
    a, b = parse_hm(start), parse_hm(end)
    t = now.hour * 60 + now.minute
    if a is None or b is None or a == b:
        return False
    return a <= t < b if a < b else t >= a or t < b


def tint(now=None, settings=None):
    """The colour ('#rrggbb') to draw everything in now, or None (day)."""
    st = settings or load()
    mode = st["mode"]
    if mode == "off":
        return None
    if mode == "schedule" and not in_window(st["start"], st["end"], now or datetime.now()):
        return None
    return st["colors"][st["color"]]


_logged = {"tint": "unset"}


def current():
    """tint(), logging each change between day and night."""
    t = tint()
    if t != _logged["tint"]:
        if _logged["tint"] != "unset" or t is not None:
            log.info("night lighting %s", f"on ({t})" if t else "off")
        _logged["tint"] = t
    return t


# Like a cockpit at night: the panel everything is mounted on goes dark and
# takes a wash of the night colour; what's lit (screens, readouts, coloured
# lights, markings) keeps its own colour, a little dimmed, and glows softly.
# Both are set by each pixel's brightness, so dark = panel, bright = lit.
PANEL_DIM = 0.38     # the darkest parts are kept at this much of their brightness...
LIT_DIM = 0.92       # ...the brightest at this much (in between: a smooth curve)
DIM_FROM, DIM_TO = 0.04, 0.8    # brightness range the curve runs over
WASH = 0.05          # the night colour washed evenly over the panel (0..1)...
WASH_TO = 0.35       # ...fading out by this brightness, so lit things keep theirs
GLOW = 0.25          # soft glow round what's lit
PANEL_LAMPS = 4      # flood lamps across the top of the Edge, lighting the panel...
LAMP = 0.6           # ...this strong right under one (0..1)...
LAMP_REACH = 0.95    # ...fading out this far down (x the screen's height)


def rgb(color):
    c = color.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _smooth(a, b, x):
    t = min(1.0, max(0.0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


def dim_table():
    """256 grey levels: brightness -> how much of the pixel is kept (0..255)."""
    return [round(255 * (PANEL_DIM + (LIT_DIM - PANEL_DIM) * _smooth(DIM_FROM, DIM_TO, i / 255)))
            for i in range(256)]


def wash_table(color):
    """256 (r, g, b): brightness -> the night colour laid over it (screened)."""
    r, g, b = rgb(color)
    out = []
    for i in range(256):
        k = WASH * (1 - _smooth(0.0, WASH_TO, i / 255))
        out.append((round(r * k), round(g * k), round(b * k)))
    return out


def apply_pil(img, color):
    """A PIL image (a deck key, the + strip) lit for the night: the dark
    panel dimmed with the night colour washed over it, the lit parts kept in
    their own colours with a soft glow."""
    if not color:
        return img
    from PIL import Image, ImageChops, ImageFilter
    img = img.convert("RGB")
    gray = img.convert("L")
    keep = gray.point(dim_table())
    out = ImageChops.multiply(img, Image.merge("RGB", (keep, keep, keep)))
    wash = wash_table(color)
    out = ImageChops.screen(out, Image.merge("RGB", [gray.point([t[ch] for t in wash])
                                                    for ch in range(3)]))
    halo = out.filter(ImageFilter.GaussianBlur(max(2.0, min(img.size) / 24)))
    return ImageChops.add(out, halo.point(lambda v: round(v * GLOW)))
