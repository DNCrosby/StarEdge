"""Ship silhouettes drawn across a deck's key grid, behind the keys.

Put a silhouette image in the ships folder (Stream Decks tab: Open the ship
pictures) named after the ship's class from telemetry,
e.g. DRAK_Ironclad.png. A class with no exact file falls back to the longest matching
prefix, so DRAK_Ironclad_Assault uses DRAK_Ironclad.png. Any colour image
works: it's reduced to its shape (alpha channel, or brightness if opaque)
and drawn in SILHOUETTE grey.

Pictures fetched from the wiki (pictures.py: blueprint or plain photo style)
carry a "scdeck: picture" PNG tag and are drawn in colour instead, scaled to
cover the whole grid and dimmed to PICTURE_BRIGHTNESS.
"""
import logging
import time
from functools import lru_cache

from PIL import Image, ImageEnhance, ImageOps

from ..paths import STATE_DIR
from .render import BG

log = logging.getLogger(__name__)
SHIPS_DIR = STATE_DIR / "ships"
SILHOUETTE = (46, 53, 63)   # muted; raise for a brighter ship
# Space between keys on the device, as a fraction of a key's width. The XL's
# keys are ~14 mm on a ~19.5 mm pitch: gap ~0.39. Used so the picture lines
# up across the gaps instead of being squeezed.
GAP_RATIO = 0.39
DEVICE_GAP_RATIO = 0.39   # the real spacing, for previews (GAP_RATIO is what tiling assumes)
FILL = 0.92   # how much of the grid the ship spans
PICTURE_BRIGHTNESS = 0.6    # colour pictures behind keys; lower = dimmer
PICTURE_TAG = "scdeck"      # PNG text key; value "picture" = draw in colour
# Stream Deck +: 4x2 keys above an 800x100 touch strip of the same width.
# Gap between keys (and between the key rows and the strip), as a fraction
# of a key's width. Estimated; adjust if the picture doesn't line up.
PLUS_GAP_RATIO = 0.30


def find_image(ship_class, folder=SHIPS_DIR):
    if not ship_class or not folder.is_dir():
        return None
    files = {p.stem.lower(): p for p in folder.iterdir()
             if p.suffix.lower() in (".png", ".webp", ".jpg", ".jpeg")}
    name = ship_class.lower()
    while name:
        if name in files:
            return files[name]
        if "_" not in name:
            break
        name = name.rsplit("_", 1)[0]
    return None


def is_picture(path):
    try:
        with Image.open(path) as img:
            return img.info.get(PICTURE_TAG) == "picture"
    except OSError:
        return False


def _source(path):
    """("picture", RGB image) or ("mask", L image)."""
    if is_picture(path):
        return "picture", Image.open(path).convert("RGB")
    return "mask", _mask(path)


def _mask(path):
    img = Image.open(path)
    if img.mode in ("RGBA", "LA") or "transparency" in img.info:
        m = img.convert("RGBA").getchannel("A")
    else:
        g = ImageOps.autocontrast(img.convert("L"))
        # dark background (screenshot of a ship on black) -> bright ship
        corners = [g.getpixel(p) for p in ((0, 0), (g.width - 1, 0), (0, g.height - 1),
                                           (g.width - 1, g.height - 1))]
        m = g if sum(corners) / 4 < 128 else ImageOps.invert(g)
    bbox = m.point(lambda v: 255 if v > 40 else 0).getbbox()
    return m.crop(bbox) if bbox else m


def _stamp(path):
    """(path, mtime): changes when the picture is replaced, so caches and the
    decks pick up the new one."""
    try:
        return (path, path.stat().st_mtime_ns)
    except OSError:
        return None


RETRY_S = (2, 5, 10, 30)    # waits between attempts at an unreadable picture
_failed = {}                # (builder, stamp, args) -> (attempts, retry at)


def _safe(fn, stamp, *args):
    """Call a cached builder. A failure (e.g. a file still being written) isn't
    cached: it's retried after RETRY_S, logged once, and a new version of the
    file (new stamp) is tried straight away."""
    key = (fn.__name__, stamp, args)
    tries, at = _failed.get(key, (0, 0.0))
    if tries and time.monotonic() < at:
        return None
    try:
        res = fn(stamp, *args)
    except Exception as e:
        if not tries:
            log.warning("can't read %s (%s); retrying in %ds", stamp[0].name, e, RETRY_S[0])
        _failed[key] = (tries + 1, time.monotonic() + RETRY_S[min(tries, len(RETRY_S) - 1)])
        return None
    if tries:
        log.info("read %s after %d retries", stamp[0].name, tries)
        del _failed[key]
    return res


def tiles(path, cols, rows, key_w, key_h):
    """List of rows*cols RGB tiles (key_w x key_h) of the picture spread over
    the whole grid, gaps included. None if the image can't be read."""
    stamp = _stamp(path)
    return _safe(_tiles, stamp, cols, rows, key_w, key_h) if stamp else None


@lru_cache(maxsize=16)
def _tiles(stamp, cols, rows, key_w, key_h):
    src = _source(stamp[0])
    gap = round(key_w * GAP_RATIO)
    cw, ch = cols * key_w + (cols - 1) * gap, rows * key_h + (rows - 1) * gap
    canvas = _canvas(src, cw, ch)
    out = []
    for r in range(rows):
        for c in range(cols):
            x, y = c * (key_w + gap), r * (key_h + gap)
            out.append(canvas.crop((x, y, x + key_w, y + key_h)))
    return out


def _canvas(src, cw, ch):
    kind, img = src
    if kind == "picture":
        # cover: fill the grid, cropping the overflow evenly
        pic = ImageOps.fit(img, (cw, ch), Image.LANCZOS, centering=(0.5, 0.5))
        return ImageEnhance.Brightness(pic).enhance(PICTURE_BRIGHTNESS)
    mask = img
    scale = min(cw * FILL / mask.width, ch * FILL / mask.height)
    mask = mask.resize((max(1, int(mask.width * scale)), max(1, int(mask.height * scale))),
                       Image.LANCZOS)
    canvas = Image.new("RGB", (cw, ch), BG)
    ship = Image.new("RGB", mask.size, SILHOUETTE)
    canvas.paste(ship, ((cw - mask.width) // 2, (ch - mask.height) // 2), mask)
    return canvas


def plus_tiles(path, key_px=120, strip_w=800, strip_h=100):
    """Stream Deck +: (8 key tiles of key_px, strip image strip_w x strip_h),
    one picture across keys and strip. Works in strip pixels: the key rows
    span the strip's width, so a key is strip_w / (4 + 3*gap) strip pixels."""
    stamp = _stamp(path)
    return _safe(_plus_tiles, stamp, key_px, strip_w, strip_h) if stamp else None


@lru_cache(maxsize=16)
def _plus_tiles(stamp, key_px, strip_w, strip_h):
    src = _source(stamp[0])
    k = strip_w / (4 + 3 * PLUS_GAP_RATIO)      # key size in strip pixels
    g = k * PLUS_GAP_RATIO
    keys_h = 2 * k + g
    cw, ch = strip_w, round(keys_h + g + strip_h)
    canvas = _canvas(src, cw, ch)
    keys = []
    for r in range(2):
        for c in range(4):
            x, y = c * (k + g), r * (k + g)
            keys.append(canvas.crop((round(x), round(y), round(x + k), round(y + k)))
                        .resize((key_px, key_px), Image.LANCZOS))
    sy = round(keys_h + g)
    strip = canvas.crop((0, sy, strip_w, sy + strip_h))
    return keys, strip


def for_ship(ship_class, cols, rows, key_w, key_h):
    """(identity, tiles) or (None, None). The identity changes whenever the
    picture does, which is what tells the decks to redraw."""
    path = find_image(ship_class)
    t = tiles(path, cols, rows, key_w, key_h) if path else None
    return (_stamp(path), t) if t else (None, None)


def for_plus(ship_class, key_px=120, strip_w=800, strip_h=100):
    """(path, key tiles, strip image) or (None, None, None)."""
    path = find_image(ship_class)
    res = plus_tiles(path, key_px, strip_w, strip_h) if path else None
    return (_stamp(path), *res) if res else (None, None, None)
