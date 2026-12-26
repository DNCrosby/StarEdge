"""Read values off the game's screen with OCR, for what telemetry and
Game.log don't give (on LIVE 4.10: the quantum drive's state).

Regions are configured in ocr_regions.json (box, when to read, words to look
for). ScreenReader grabs each region from the game window (screen.py),
reads it with RapidOCR (ONNX, CPU, on a couple of threads), and stores the
matched value in ScreenExtras for a few seconds. Snapshot reads it from there
and uses it only where telemetry has nothing.

Optional: needs `pip install -r requirements-ocr.txt`. Without it, or without
an X11 game window, the regions just stay empty.
"""
import difflib
import json
import logging
import re
import threading
import time
from collections import deque
from pathlib import Path

from . import mininglaser, salvage
from .paths import CONFIG_DIR, STATE_DIR
from .screen import GameWindow, is_blank

log = logging.getLogger(__name__)

DEFAULTS = Path(__file__).with_name("ocr_regions.json")
USER_FILE = CONFIG_DIR / "ocr_regions.json"
THREADS = 2              # onnxruntime CPU threads: leave the rest to the game
IDLE_S = 1.0             # loop pause when nothing needs reading
# A value is kept at least HOLD_READS times the real gap between reads of its
# region: reads queue behind each other (each pass takes a while), so a fixed
# ttl shorter than that gap made values blink out between reads.
HOLD_READS = 3.5       # rides out two missed reads in a row
HOLD_MAX_S = 15.0


def load_regions(user_file=USER_FILE):
    """Regions from ocr_regions.json, with the user's file laid over them
    (per region, per setting)."""
    regions = {k: v for k, v in json.loads(DEFAULTS.read_text()).items()
               if not k.startswith("_")}
    try:
        user = json.loads(Path(user_file).read_text())
    except FileNotFoundError:
        user = {}
    except (OSError, ValueError) as e:
        log.warning("ignoring %s: %s", user_file, e)
        user = {}
    for name, over in user.items():
        if name.startswith("_") or not isinstance(over, dict):
            continue
        regions[name] = {**regions.get(name, {}), **over}
    return regions


# ---- when a region is read -------------------------------------------------
def _qt_from_telemetry(s):
    return s.raw("vehicle", "state.quantum_travel") is not None


WHEN = {
    "nav": lambda s: s.in_vehicle and s.seated and s.nav_mode and not _qt_from_telemetry(s),
    "vehicle": lambda s: s.in_vehicle and s.seated,
    # the quantum target's marker: its distance where telemetry has none
    # (4.10), its label where the game names the destination only by a
    # number (5.0)
    "qt_target": lambda s: s.in_vehicle and s.seated and (
        (s.nav_mode and not _qt_from_telemetry(s))
        or (s.qt_dest_id is not None and (s.nav_mode or s.qt_active))),
    "foot": lambda s: s.live and not s.seated,
    # the mining head on (5.0 operator mode), seated
    "mining": lambda s: s.in_vehicle and s.seated and s.operator_mode == "MINING",
    "salvage": lambda s: s.in_vehicle and s.seated and s.operator_mode == "SALVAGE",
    # scan mode (5.0 operator mode), seated
    "scan": lambda s: s.in_vehicle and s.seated and s.operator_mode == "SCANNING",
    "always": lambda s: s.live,
}


_shared = None


def shared():
    """One Engine for all of StarEdge (its models take a while and memory to load)."""
    global _shared
    if _shared is None:
        _shared = Engine()
    return _shared


# ---- OCR engine --------------------------------------------------------------
class Engine:
    """RapidOCR, loaded on first use (a second or so)."""

    def __init__(self, threads=THREADS):
        self.threads = threads
        self._ocr = None
        self._lock = threading.Lock()        # shared(): several threads read with one

    def available(self):
        try:
            import rapidocr  # noqa: F401
            return True
        except ImportError:
            return False

    def _engine(self):
        if self._ocr is None:
            from rapidocr import RapidOCR
            self._ocr = RapidOCR(params={
                "Global.log_level": "error",
                "EngineConfig.onnxruntime.intra_op_num_threads": self.threads,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            })
        return self._ocr

    def read(self, img, detect=True):
        """[(text, score, (x0, y0, x1, y1) as fractions of img)]."""
        import numpy as np
        W, H = img.size
        with self._lock:
            res = self._engine()(np.asarray(img), use_det=detect, use_cls=False)
        txts = res.txts or ()
        scores = res.scores or ()
        boxes = res.boxes if res.boxes is not None and detect else [None] * len(txts)
        out = []
        for t, sc, b in zip(txts, scores, boxes):
            if b is None:
                frac = (0.0, 0.0, 1.0, 1.0)
            else:
                xs, ys = [p[0] for p in b], [p[1] for p in b]
                frac = (min(xs) / W, min(ys) / H, max(xs) / W, max(ys) / H)
            out.append((t, float(sc), frac))
        return out


def window_box(cfg, size):
    """The region's box as fractions of the whole window. With "area": "16:9"
    the box is relative to the centred 16:9 part of a wider window, where the
    game lays out its HUD (on 21:9 and 32:9 screens)."""
    x0, y0, x1, y1 = cfg["box"]
    if cfg.get("area") == "16:9" and size:
        w, h = size
        part = min(1.0, (h * 16 / 9) / w) if w else 1.0
        left = (1 - part) / 2
        x0, x1 = left + x0 * part, left + x1 * part
    return x0, y0, x1, y1


def prepare(img, max_width=1280):
    """Scale big crops down (detection time grows with pixels) and tiny ones
    up (recognition wants text ~30 px high)."""
    w, h = img.size
    if w > max_width:
        img = img.resize((max_width, max(1, round(h * max_width / w))))
    elif h < 32:
        f = 32 / h
        img = img.resize((round(w * f), 32))
    return img


# ---- matching ----------------------------------------------------------------
def _words(text):
    """Lower-case words; a 0 inside a word is an O ('SP00LING')."""
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if re.search(r"[a-z]", w):
            w = w.replace("0", "o")
        out.append(w)
    return out


def similarity(word, want):
    """0..1, or 0 below the slip allowed: none for short words, more for long
    ones ('SPUOLIRG' for SPOOLING)."""
    if word == want:
        return 1.0
    if len(want) <= 3 or abs(len(word) - len(want)) > 2:   # 'COOL' isn't 'COOLING'
        return 0.0
    r = difflib.SequenceMatcher(None, word, want).ratio()
    return r if r >= (0.72 if len(want) >= 7 else 0.8) else 0.0


def phrase_score(words, phrase):
    """How well `phrase` (one or more words) appears in `words`: 0..1."""
    want = _words(phrase)
    n = len(want)
    if not n:
        return 0.0
    best = 0.0
    for i in range(len(words) - n + 1):
        best = max(best, min(similarity(w, p) for w, p in zip(words[i:i + n], want)))
        if best == 1.0:
            return best
    # text glued together by OCR ("QUANTUMTRAVEL")
    joined, target = "".join(words), "".join(want)
    if len(target) > 5 and target in joined:
        best = max(best, 0.9)
    return best


def phrase_in(words, phrase):
    return phrase_score(words, phrase) > 0


def drop_phrases(words, phrases):
    """`words` without any run that matches one of `phrases`, even when OCR
    split it into separate texts ('READY | TO | SCAN')."""
    for ph in phrases:
        want = _words(ph)
        n = len(want)
        i = 0
        while n and i <= len(words) - n:
            if all(similarity(w, p) for w, p in zip(words[i:i + n], want)):
                del words[i:i + n]
            else:
                i += 1
    return words


def match(texts, table, ignore=()):
    """First value in `table` (value -> [phrases]) with a phrase in `texts`.
    Texts containing an `ignore` phrase are left out."""
    words = drop_phrases(_words(" ".join(texts)), ignore)
    best, found = 0.0, None
    for value, phrases in table.items():       # closest match wins, ties go to the first
        score = max((phrase_score(words, p) for p in phrases), default=0.0)
        if score > best:
            best, found = score, value
    return found


_PERCENT = re.compile(r"(\d{1,3})\s*%")


def percents(texts, table, match_table=None):
    """{name: 0..1} for each name in `table` (name -> [words]) whose word is in
    a text that also has a percentage: 'SPOOLING 11%' -> 0.11. With
    `match_table`, the text's closest phrase overall must be one of the
    name's words ('COOLING 80%' is not a spool percentage)."""
    phrases = {w for ws in table.values() for w in ws}
    if match_table:
        phrases |= {p for ps in match_table.values() for p in ps}
    out = {}
    for t in texts:
        m = _PERCENT.search(t)
        if not m or int(m[1]) > 100:
            continue
        words = _words(t)
        best = max(phrases, key=lambda ph: phrase_score(words, ph), default=None)
        if best is None or phrase_score(words, best) == 0:
            continue
        for name, wanted in table.items():
            if name not in out and best in wanted:
                out[name] = int(m[1]) / 100
    return out


_NUMBER = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")
_FIELD_AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*/\s*(\d[\d,]*(?:\.\d+)?)")


def _num(s):
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


_MOD = re.compile(r"([-+\u2212])\s*(\d{1,3})\s*%")


def field_value(text, kind):
    """The value in `text` for a field kind: 'percent' (23% -> 0.23),
    'amount' (12/32 -> (12.0, 32.0)), 'number' (12,345 -> 12345.0) or
    'decimal' (a number the HUD always writes with two decimals, may be
    negative: -12.50). The longest number wins: marks beside a value read as
    stray digits."""
    if kind == "percent":
        m = _PERCENT.search(text)
        return int(m[1]) / 100 if m and int(m[1]) <= 100 else None
    if kind == "amount":
        m = _FIELD_AMOUNT.search(text)
        if not m:
            return None
        a, b = _num(m[1]), _num(m[2])
        return (a, b) if a is not None and b else None
    text = text.replace("\u2212", "-")
    if kind == "decimal":
        text = re.sub(r",(\d\d)(?!\d)", r".\1", text)
    found = _NUMBER.findall(text)
    if kind == "decimal":
        found = [n for n in found if "." in n]
    return _num(max(found, key=len)) if found else None


_SHARE = re.compile(r"(\d{1,3}(?:[.,]\d{1,2})?)\s*%")
_MATERIAL = re.compile(r"([^\W\d][^\d%]*?)\s*(\d{1,4})$")


def best_material(found, label):
    """(quality, "Aslarite 6%") for the material of the highest quality in the
    rows under the COMPOSITION label (its box): share, name, quality. Inert
    materials don't count. None without a readable row."""
    lx, ly, h = label[0], label[3], label[3] - label[1]
    best = None
    for text, _, (x0, y0, _x1, y1) in found:
        m = _SHARE.match(text.strip())
        if not m or y0 < ly or x0 < lx - 2 * h:     # (LASER INTENSITY's % is left of them)
            continue
        cy = (y0 + y1) / 2
        right = sorted((b[0], t) for t, _, b in found
                       if b[0] > x0 and abs((b[1] + b[3]) / 2 - cy) < 0.5 * (y1 - y0))
        row = " ".join([text.strip()[m.end():]] + [t for _, t in right]).strip()
        mat = _MATERIAL.match(row)
        if not mat or not 0 < int(mat[2]) <= 1000 or "materia" in mat[1].lower():
            continue
        share = float(m[1].replace(",", "."))
        name = mat[1].split("(")[0].strip().capitalize()
        got = (int(mat[2]), share, name)
        best = max(best or got, got)
    if best is None:
        return None
    q, share, name = best
    return float(q), f"{name} {share:.0f}%" if 0.5 <= share <= 100 else name


_SIGNED = re.compile(r"([-+\u2212]?)\s*(\d{1,3})\s*%")
VALUE_COLUMN = 2.15      # a value's right edge is past this many label widths from
                         # the label's left, a module's percentage before it


def signed_percent(row, lx0, lx1):
    """(value, modifier) of a RESISTANCE row [(text, (x0, x1))], whose value can
    be negative: the last percentage is the value, a signed one before it what
    the laser does to it. One alone is told apart by where it is."""
    got = [(-1 if m[1] in ("-", "\u2212") else 1, m[1], int(m[2]) / 100, x1)
           for text, (_x0, x1) in sorted(row, key=lambda r: r[1][0])
           for m in _SIGNED.finditer(text)]
    mod = None
    if len(got) > 1 and got[-2][1]:
        mod = got[-2][0] * got[-2][2]
    elif len(got) == 1 and got[0][1] and got[0][3] - lx0 < VALUE_COLUMN * (lx1 - lx0):
        return None, got[0][0] * got[0][2]
    return (got[-1][0] * got[-1][2] if got else None), mod


_CARGO_ROW = re.compile(r"(\d{1,4}[.,]\d{1,2})\s*SCU\s*([^\W\d][^\d]*)", re.I)


def cargo_items(found):
    """[("ASLARITE (RAW)", 12.21), ...]: the rows of the ore hold's list."""
    out = []
    for text, _, (x0, y0, _x1, y1) in sorted(found, key=lambda f: f[2][1]):
        if not re.match(r"\s*\d{1,4}[.,]\d{1,2}\s*(SCU|$)", text, re.I):
            continue
        cy = (y0 + y1) / 2
        right = sorted((b[0], t) for t, _, b in found
                       if b[0] > x0 and abs((b[1] + b[3]) / 2 - cy) < 0.5 * (y1 - y0))
        m = _CARGO_ROW.match(" ".join([text] + [t for _, t in right]).strip())
        if m:
            out.append((m[2].strip().upper(), float(m[1].replace(",", "."))))
    return out


def fields(found, spec, none=()):
    """{key: value} for labelled values on the HUD, from OCR `found` [(text,
    score, box)]. spec: key -> {"words": [labels], "kind": see field_value}.
    The value is on the label's row, right of it, or with "at": "above" the
    nearest one over it. "mod": key for a signed percentage between the two
    (what modules do to the value; it's already in it). A label is the text's
    only words: 'Instability (-10%)' is a module's bonus, not a reading.
    Kind "best": best_material under the label, "mod" is which one it is.
    With one of the phrases `none` ('NO DATA') read, the fields without
    "keep" are None: nothing is scanned."""
    texts = [t for t, _, _ in found]
    out = {}
    if any(phrase_in(_words(t), w) for t in texts for w in none):
        out = {k: None for key, f in spec.items() if not f.get("keep")
               for k in (key, f.get("mod")) if k}
    for key, f in spec.items():
        if key in out:
            continue
        kind = f.get("kind", "number")
        for text, _, (x0, y0, x1, y1) in found:
            words = _words(re.sub(r"[-+\u2212]?\d[\d.,%/]*", " ", text))
            if "(" in text or not any(len(words) - ("scu" in words) == len(_words(w))
                                      and phrase_in(words, w) for w in f.get("words", ())):
                continue
            cx, cy, h = (x0 + x1) / 2, (y0 + y1) / 2, y1 - y0
            if kind == "cargo":
                out[key] = cargo_items(found)
                break
            if kind == "best":
                got = best_material(found, (x0, y0, x1, y1))
                if got:
                    out[key], out[f["mod"]] = got
                    break
                continue
            if f.get("at") == "above":
                over = [(cy - (b[1] + b[3]) / 2, t) for t, _, b in found
                        if 0 < cy - (b[1] + b[3]) / 2 < 6 * h and abs((b[0] + b[2]) / 2 - cx) < x1 - x0
                        and field_value(t, kind) is not None]
                row = min(over)[1] if over else ""
            else:
                right = sorted((b[0], t) for t, _, b in found
                               if b[0] > x0 and abs((b[1] + b[3]) / 2 - cy) < 0.6 * h)
                row = " ".join([text] + [t for _, t in right])
            mod = None
            if f.get("mod"):
                m = _MOD.search(row)
                if m:
                    mod = int(m[2]) / 100 * (1 if m[1] == "+" else -1)
                    row = row[:m.start()] + " " + row[m.end():]
            v = field_value(row, kind)
            if kind == "signed_percent":
                v, mod = signed_percent([(text, (x0, x1))] + [
                    (t, (b[0], b[2])) for t, _, b in found if (b[0], t) in right], x0, x1)
            if v is not None:
                out[key] = v
                if f.get("mod"):
                    out[f["mod"]] = mod
                break
    return out


_SIGNATURE = re.compile(r"\D{0,2}([1-9]\d{0,2}[,.]\d{3}|[1-9]\d{3,5})")
_PIN_SIGNATURE = re.compile(r"\D{0,2}\d[,.]([1-9]\d{0,2}[,.]\d{3})")      # "2,7,170"


def _signature_at(found):
    """(signature, its box, sure) nearest the middle across, or None. Not sure:
    it has a digit too many in front ("2,7,170", taken off here)."""
    hits = []
    for text, _score, box in found:
        t = text.strip().replace(" ", "")
        m = _SIGNATURE.fullmatch(t)
        odd = None if m else _PIN_SIGNATURE.fullmatch(t)
        if m or odd:
            n = int(re.sub(r"[,.]", "", (m or odd)[1]))
            hits.append((abs((box[0] + box[2]) / 2 - 0.5), n, box, bool(m)))
    return min(hits)[1:] if hits else None


def signature(found):
    """The scan signature ('21,500' -> 21500) in OCR `found`: a bare number of
    four digits or more (its pin icon may read as a letter), the one nearest
    the middle across; None without one."""
    hit = _signature_at(found)
    return hit[0] if hit else None


WHITE = 180              # the digits are white; the pin's colours have a low channel


def signature_without_pin(img, found, read):
    """The signature with the pin icon before it cut off the picture and the
    rest read again: the pin often reads as a digit, and 2,000 (one salvage
    panel) as 22,000 (eleven). `read`: Engine.read. The second reading counts
    only when it's the first one less its leading digit."""
    import numpy as np
    from PIL import Image
    hit = _signature_at(found)
    if hit is None or hit[0] < 10_000:       # too short to have a digit too many
        return hit and hit[0]
    n, (x0, y0, x1, y1), _sure = hit
    W, H = img.size
    h = (y1 - y0) * H
    crop = img.convert("RGB").crop((max(0, int(x0 * W - h * 0.6)), max(0, int(y0 * H - 2)),
                                    min(W, int(x1 * W + h * 0.4)), min(H, int(y1 * H + 2))))
    px = np.asarray(crop)
    white = np.flatnonzero((px.min(axis=2) > WHITE).sum(axis=0) >= 2)
    if not len(white):
        return n
    crop = crop.crop((max(0, int(white[0]) - 3), 0, crop.width, crop.height))
    back = tuple(int(v) for v in np.median(np.asarray(crop).reshape(-1, 3), axis=0))
    big = Image.new("RGB", (crop.width * 3 + 60, crop.height * 3 + 40), back)
    big.paste(crop.resize((crop.width * 3, crop.height * 3), Image.LANCZOS), (30, 20))
    again = signature([f for f in read(big) if f[1] >= 0.6])
    return again if again and str(n)[1:] == str(again) else n


# "srv" sometimes reads as "5rv": the count is the number after "rv"
_POP = re.compile(r"shard\D{0,3}(\d+)\D{0,4}?[s5]?rv\D{0,3}(\d+)", re.I)


def players(texts):
    """{"shard", "server"}: the player counts in the game's r_displayinfo 3
    ('pop. [shard 51, srv 6]'), or None."""
    for t in texts:
        m = _POP.search(t)
        if m:
            return {"shard": int(m[1]), "server": int(m[2])}
    return None


# ---- distances and markers ------------------------------------------------------
UNITS = {"m": 1.0, "km": 1e3, "mm": 1e6, "gm": 1e9}
# OCR slips in units: Gm read as 6m / Cm, Mm as Nm / Hm
_DIST = re.compile(r"(\d+(?:[.,]\d+)?)\s*([GgCc]m|[MNH]m|km|m)(?![a-z/])")
_DIST_6M = re.compile(r"^(\d+[.,]\d)6m$")


def distance(text):
    """Metres from a HUD distance like '13.6Gm', '1.5Mm', '5.0km', or None.
    Uppercase M is mega (Mm), lowercase m is metres."""
    t = text.strip().replace(" ", "")
    m = _DIST_6M.match(t)            # '13.66m' is how OCR reads '13.6Gm'
    if m:
        return float(m[1].replace(",", ".")) * 1e9
    m = _DIST.search(t)
    if not m:
        return None
    unit = m[2]
    if unit[0] in "GgCc":
        f = 1e9
    elif unit[0] in "MNH":
        f = 1e6
    else:
        f = UNITS[unit.lower()]
    return float(m[1].replace(",", ".")) * f


def target_marker(found, aim, max_gap=0.12):
    """The marker under the crosshair: (distance m, label or None) from OCR
    `found` [(text, score, box)], or None. Markers are a label above a chevron
    and the distance below it; the target's distance is the one nearest `aim`
    (x, y in the same fractions as the boxes), its label the nearest text
    above it."""
    dists = []
    others = []
    for text, score, (x0, y0, x1, y1) in found:
        d = distance(text)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        (dists if d is not None else others).append((text, d, cx, cy, y0))
    if not dists:
        return None
    ax, ay = aim
    text, d, cx, cy, top = min(dists, key=lambda t: (t[2] - ax) ** 2 + (t[3] - ay) ** 2)
    if abs(cx - ax) > max_gap * 2 or abs(cy - ay) > max_gap * 2:
        return None
    above = [o for o in others if o[3] < top and top - o[3] < max_gap and abs(o[2] - cx) < max_gap
             and re.search(r"[A-Za-z]{3}", o[0])]
    label = min(above, key=lambda o: top - o[3])[0] if above else None
    return d, label


_AMOUNT = re.compile(r"(\d+(?:[.,]\d+)?)\s*([KkMNH]?)\s*/\s*(\d+(?:[.,]\d+)?)\s*([KkMNH]?)")
_SCALE = {"": 1, "k": 1e3, "K": 1e3, "M": 1e6, "N": 1e6, "H": 1e6}


# OCR reads a leading 8 as B, 0 as O, 5 as S, 1 as I/l: 'B99.73K' is 899.73K
_DIGIT_LOOKALIKE = re.compile(r"(?<![A-Za-z])[BOoSIl](?=[\d.,]*\d)|(?<=\d)[Oo](?=[\d.,])")
_LOOKALIKE_DIGIT = {"B": "8", "O": "0", "o": "0", "S": "5", "I": "1", "l": "1"}


def amount_ratio(text, need_decimals=False):
    """'1.05M/1.10M' -> 0.9545 (current / max), or None. With need_decimals,
    both numbers must have a decimal part, as the HUD's fuel gauges do (so a
    stray '4/19' elsewhere on screen isn't taken for one)."""
    text = _DIGIT_LOOKALIKE.sub(lambda c: _LOOKALIKE_DIGIT[c[0]], text.replace(" ", ""))
    m = _AMOUNT.search(text)
    if not m:
        return None
    if m.start() and text[m.start() - 1].isalnum():
        return None     # a number with its first digit misread: '?99.73K' isn't 99.73K
    if need_decimals and not all(re.search(r"[.,]", n) for n in (m[1], m[3])):
        return None
    a, b = float(m[1].replace(",", ".")), float(m[3].replace(",", "."))
    ua, ub = _SCALE[m[2]], _SCALE[m[4]]
    if ua != ub and a <= b:
        ua = ub     # '4.13K/4.30M' is a misread unit; a real '900K/1.10M' has a > b
    cur, top = a * ua, b * ub
    if top <= 0 or cur > top * 1.05:
        return None
    return min(1.0, cur / top)


def gauge(found, label):
    """The 'cur/max' value under the HUD label `label` (e.g. 'qt fuel'):
    0..1 or None. Without the label, the right-most value (QT FUEL is right of
    H2 FUEL)."""
    def centres(name):
        return [((x0 + x1) / 2, y1) for t, _, (x0, y0, x1, y1) in found
                if phrase_score(drop_phrases(_words(t), ()), name) > 0
                or phrase_score(_words(t), name.replace("qt", "ot")) > 0]
    labels = centres(label)
    # with the label in view, any value under it; without, only HUD-style ones
    values = [(r, (x0 + x1) / 2, y0) for t, _, (x0, y0, x1, y1) in found
              for r in [amount_ratio(t, need_decimals=not labels)] if r is not None]
    if not values:
        return None
    if labels:
        lx, ly = labels[0]
        # other gauges' labels (H2 FUEL beside QT FUEL): a value nearer one of
        # them is theirs, even when this gauge's own value didn't read
        others = [c for c in centres(OTHER_GAUGE.get(label, "")) if abs(c[0] - lx) > 0.02] \
            if OTHER_GAUGE.get(label) else []
        below = [v for v in values if v[2] >= ly - 0.05
                 and all(abs(v[1] - lx) <= abs(v[1] - ox) for ox, _ in others)]
        return min(below, key=lambda v: abs(v[1] - lx))[0] if below else None
    return max(values, key=lambda v: v[1])[0]


OTHER_GAUGE = {"qt fuel": "h2 fuel", "h2 fuel": "qt fuel"}


class Travel:
    """ETA and progress from the target distance falling during quantum travel."""

    def __init__(self, window_s=6.0):
        self.window_s = window_s
        self.hist = deque()
        self.start = None

    def reset(self):
        self.hist.clear()
        self.start = None

    def update(self, now, d, travelling):
        """{'qt_eta': s, 'qt_progress': 0..1} (values may be None)."""
        if not travelling:
            self.reset()
            return {"qt_eta": None, "qt_progress": None}
        if self.start is None or d > self.start:
            self.start = d
        self.hist.append((now, d))
        while self.hist and now - self.hist[0][0] > self.window_s:
            self.hist.popleft()
        eta = None
        t0, d0 = self.hist[0]
        if now - t0 >= 1.5 and d0 > d:
            eta = d / ((d0 - d) / (now - t0))
        progress = 1 - d / self.start if self.start else None
        return {"qt_eta": eta, "qt_progress": progress}


# ---- results -------------------------------------------------------------------
class ScreenExtras:
    """Values read off the screen, each kept for its region's ttl."""

    def __init__(self):
        self.lock = threading.Lock()
        self._v = {}       # name -> (value, expires at)
        self.status = "off"

    def put(self, name, value, ttl):
        with self.lock:
            if value is None:
                self._v.pop(name, None)
            else:
                self._v[name] = (value, time.monotonic() + ttl)

    def values(self):
        now = time.monotonic()
        with self.lock:
            return {k: v for k, (v, until) in self._v.items() if until > now}


SCAN_SHOTS, SCAN_KEEP = STATE_DIR / "scan_shots", 30


SALVAGE_SHOTS, SALVAGE_KEEP, SALVAGE_EVERY_S = STATE_DIR / "salvage_shots", 24, 20
_salvage_shot = 0.0


def keep_picture(img, texts, got):
    """In salvage mode, now and then a picture of what was read and the words
    found on it: the last SALVAGE_KEEP, in the state folder, to fit the reading
    to a cockpit it doesn't suit. They stay on this PC."""
    global _salvage_shot
    now = time.monotonic()
    if now - _salvage_shot < SALVAGE_EVERY_S and _salvage_shot:
        return
    _salvage_shot = now
    try:
        SALVAGE_SHOTS.mkdir(parents=True, exist_ok=True)
        name = SALVAGE_SHOTS / time.strftime("%Y%m%d-%H%M%S")
        img.convert("RGB").save(name.with_suffix(".jpg"), quality=88)
        name.with_suffix(".txt").write_text(f"{got}\n" + "\n".join(texts), encoding="utf-8")
        for old in sorted(SALVAGE_SHOTS.glob("*"))[:-2 * SALVAGE_KEEP]:
            old.unlink(missing_ok=True)
    except OSError as e:
        log.debug("salvage: can't keep the picture: %s", e)


class ScreenReader(threading.Thread):
    """Reads the configured regions while their `when` holds."""

    def __init__(self, state, extras, regions=None, window=None, engine=None):
        super().__init__(daemon=True, name="ocr")
        self.state, self.extras = state, extras
        self.regions = regions if regions is not None else load_regions()
        self.win = window or GameWindow()
        self.engine = engine or shared()
        self._next = {}          # region -> monotonic time of next read
        self._last = {}          # region -> last value (for logging changes)
        self._read_at = {}       # region -> monotonic time of the last read
        self._gap = 0.0          # latest gap between reads of any region
        self._box_pref = {}      # region -> index of the box that last read (alt_boxes)
        self._warned = set()
        self._stop = threading.Event()
        self._travel = Travel()

    def stop(self):
        self._stop.set()

    def _warn_once(self, key, msg, *args):
        if key not in self._warned:
            self._warned.add(key)
            log.warning(msg, *args)

    def read_region(self, name, cfg):
        """(value, [texts], {extra name: value}) for one region now, or None if
        it couldn't be grabbed. A region with "alt_boxes" (where the HUD puts
        it in other ships' cockpits) tries the box that last worked first, then
        the others while nothing reads."""
        boxes = [cfg["box"]] + list(cfg.get("alt_boxes", ()))
        if len(boxes) == 1:
            return self._read_box(name, cfg)
        first = self._box_pref.get(name, 0)
        order = [first] + [i for i in range(len(boxes)) if i != first]
        result = None
        for i in order:
            r = self._read_box(name, dict(cfg, box=boxes[i]))
            if r is None:
                return result
            result = r
            if r[0] is not None:
                if i != self._box_pref.get(name, 0):
                    log.info("ocr %s: found at box %d %s", name, i, boxes[i])
                self._box_pref[name] = i
                return r
        return result

    def _read_box(self, name, cfg):
        img = self.win.grab(window_box(cfg, self.win.size()))
        if img is None:
            return None
        if is_blank(img):
            self._warn_once("blank", "screen capture of the game window is black; "
                            "OCR can't read it (see README: OCR)")
            return None
        img = prepare(img, cfg.get("max_width", 1280))
        self._img = img
        found = self.engine.read(img, detect=cfg.get("detect", True))
        found = [f for f in found if f[1] >= cfg.get("min_score", 0.5)]
        texts = [t for t, _, _ in found]
        if cfg.get("extract") == "target":
            return self._read_target(cfg, found, texts)
        if cfg.get("extract") == "gauge":
            return gauge(found, cfg.get("label", "")), texts, {}
        if cfg.get("extract") == "signature":
            return signature_without_pin(img, found, self.engine.read), texts, {}
        if cfg.get("extract") == "laser":
            return mininglaser.laser_name(texts), texts, {}
        if cfg.get("extract") == "module_bonus":
            down = [t for t, _, b in sorted(found, key=lambda f: f[2][1] + f[2][3])]
            return (mininglaser.module_bonus(down) if any("MODULE" in t.upper() for t in texts)
                    else None), texts, {}
        if cfg.get("extract") == "salvage":
            (bx0, by0, bx1, by1), (ax, ay) = cfg["box"], cfg.get("aim", (0.5, 0.5))
            got = salvage.read(found, ((ax - bx0) / (bx1 - bx0), (ay - by0) / (by1 - by0)))
            keep_picture(img, texts, got)
            return len(got) or None, texts, got
        if cfg.get("extract") == "salvage_left":
            return salvage.left(found), texts, {}
        if cfg.get("extract") == "fields":
            got = fields(found, cfg.get("fields", {}), cfg.get("none", ()))
            # 'NO DATA' counts as a read (0 values): it clears the last rock
            return (sum(v is not None for v in got.values()) if got else None), texts, got
        value = match(texts, cfg.get("match", {}), cfg.get("ignore", ()))
        extra = (percents(texts, cfg.get("percent", {}), cfg.get("match"))
                 if value is not None else {})
        return value, texts, extra

    def _read_target(self, cfg, found, texts):
        """The quantum target marker: value = distance (m); extras: its label,
        and ETA / progress while travelling."""
        bx0, by0, bx1, by1 = cfg["box"]
        ax, ay = cfg.get("aim", [(bx0 + bx1) / 2, (by0 + by1) / 2])
        aim = ((ax - bx0) / (bx1 - bx0), (ay - by0) / (by1 - by0))   # into crop fractions
        got = target_marker(found, aim)
        travelling = self.extras.values().get("qt_travel") == "TRAVELING"
        if got is None:
            return None, texts, {"qt_target_label": None}
        d, label = got
        extra = {"qt_target_label": label}
        extra.update(self._travel.update(time.monotonic(), d, travelling))
        return d, texts, extra

    def run(self):
        if not self.engine.available():
            self.extras.status = "missing"
            log.warning("OCR off: rapidocr isn't installed (use the -ocr download, or "
                        "pip install -r requirements-ocr.txt)")
            return
        self.extras.status = "on"
        log.info("OCR on: %s", ", ".join(self.regions) or "no regions")
        while not self._stop.is_set():
            pause = IDLE_S
            try:
                s = self.state.snapshot()
                now = time.monotonic()
                for name, cfg in self.regions.items():
                    when = WHEN.get(cfg.get("when", "always"))
                    if when is None:
                        self._warn_once(("when", name), "OCR region %s: unknown when=%r",
                                        name, cfg.get("when"))
                        continue
                    if not when(s):
                        self._forget(name)
                        continue
                    if now < self._next.get(name, 0):
                        pause = min(pause, self._next[name] - now)
                        continue
                    every = float(cfg.get("every", 1.0))
                    self._next[name] = now + every
                    pause = min(pause, every)
                    t0 = time.monotonic()
                    got = self.read_region(name, cfg)
                    if got is None:
                        self._forget(name)
                        continue
                    value, texts, extra = got
                    if cfg.get("extract") == "signature":
                        self._keep_scan(value, texts)
                    prev, self._read_at[name] = self._read_at.get(name), t0
                    if prev:
                        self._gap = t0 - prev
                    gap = max(every, t0 - prev if prev else self._gap)
                    ttl = max(float(cfg.get("ttl", 2 * every)),
                              min(HOLD_MAX_S, HOLD_READS * gap))
                    if value is None:
                        # a missed read (text garbled, HUD flicker): keep what
                        # was there until it expires, so keys don't blink
                        continue
                    self.extras.put(name, value, ttl)
                    for key in list(cfg.get("percent", {})) + [k for k in extra
                                                               if k not in cfg.get("percent", {})]:
                        self.extras.put(key, extra.get(key), ttl)
                    log.debug("ocr %s: %s %r (%.0f ms)", name, value, texts,
                              (time.monotonic() - t0) * 1000)
                    if value != self._last.get(name):
                        log.info("ocr %s: %s  (read: %s)", name, value,
                                 " | ".join(texts)[:160] or "nothing")
                        self._last[name] = value
            except Exception:
                log.exception("OCR pass failed")
                pause = 5.0
            self._stop.wait(max(0.05, pause))

    def _keep_scan(self, value, texts):
        """In scan mode, a picture of what the signature was read from when it
        isn't a rock we know (or nothing was read): the last SCAN_SHOTS, in the
        state folder, to see why. They stay on this PC."""
        from . import scanhud
        now = time.monotonic()
        wait = 15 if value is None else 4
        if now - getattr(self, "_shot_at", -1e9) < wait or (
                value is not None and scanhud.identify(scanhud.without_pin(value))):
            return
        self._shot_at = now
        try:
            SCAN_SHOTS.mkdir(parents=True, exist_ok=True)
            name = time.strftime("%Y%m%d-%H%M%S") + f"_{value or 'nothing'}.png"
            self._img.save(SCAN_SHOTS / name)
            for old in sorted(SCAN_SHOTS.glob("*.png"))[:-SCAN_KEEP]:
                old.unlink(missing_ok=True)
            log.info("scan: not a known rock: %s (read: %s), picture kept as %s", value,
                     " | ".join(texts)[:120] or "nothing", name)
        except OSError as e:
            log.debug("scan: can't keep the picture: %s", e)

    def _forget(self, name):
        if self._last.get(name) is not None:
            log.info("ocr %s: cleared", name)
        self._last[name] = None
        self._read_at.pop(name, None)
        self.extras.put(name, None, 0)
        for key in (list(self.regions.get(name, {}).get("percent", {}))
                    + [k for key, f in self.regions.get(name, {}).get("fields", {}).items()
                       for k in (key, f.get("mod")) if k]):
            self.extras.put(key, None, 0)
        if self.regions.get(name, {}).get("extract") == "target":
            for key in ("qt_target_label", "qt_eta", "qt_progress"):
                self.extras.put(key, None, 0)
            self._travel.reset()
