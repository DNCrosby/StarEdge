"""Drawing key faces and touch-strip panels with Pillow."""
import math
import subprocess
from dataclasses import dataclass
from functools import lru_cache, partial
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFont

from .. import icons
from ..paths import child_env

PACKAGE = Path(__file__).resolve().parent.parent

# Palette: dark cockpit, colour carries meaning.
BG = "#0b0f14"
PANEL = "#18202a"
TEXT = "#e6edf3"
MUTED = "#7d8a99"
ON = "#1f9d55"       # system on / active
OFF = "#3a1d1d"      # system off
WARN = "#d29922"
ALERT = "#e5534b"
INFO = "#2f81f7"
UNKNOWN = "#2a313b"
ACCENT = "#7cc4ff"   # icon colour on neutral keys


@dataclass(frozen=True)
class Face:
    label: str = ""
    value: str = ""          # big text in the middle
    sub: str = ""            # small text at the bottom
    bg: str = PANEL
    fg: str = TEXT
    bar: float | None = None  # 0..1 gauge along the bottom
    bar_color: str = INFO
    dial: float | None = None  # 0..1 needle on an analog gauge (replaces the big value)
    dial_color: str = INFO
    zones: tuple = ()          # ((from, to, colour), ...) in 0..1, painted on the dial
    border: str | None = None
    icon: str | None = None   # Material Design Icon name, see icons.py
    icon_color: str | None = None
    state: bool | None = None  # on/off for the indicator bar on action keys
    alert: str | None = None  # "offline", "critical" or "caution" (animated)
    phase: int = 0            # animation frame, from alert_phase()
    outline: bool = False     # dark outline round the text, for a light background


BLANK = Face(bg=BG)

# --------------------------------------------------------------------------
# Alerts (style from Art/): full-bleed, animated, under the icon and label.
#   offline  - red/dark-red chevrons pointing down, scrolling down, grey
#              corner brackets (system disabled or offline)
#   critical - flashing red with a big X, grey brackets (damage / act now)
#   caution  - yellow/black hazard stripes round a dark panel, scrolling
#              (needs attention / overheating)
# --------------------------------------------------------------------------
ALERT_FRAMES = {"offline": 8, "caution": 8, "critical": 2}
ALERT_FPS = {"offline": 8, "caution": 8, "critical": 3}
RED, DARK_RED = (255, 0, 0), (115, 22, 22)
HAZARD_YELLOW, HAZARD_BLACK = (255, 204, 0), (0, 0, 0)
ALERT_PANEL = (8, 11, 14)
BRACKET = (73, 73, 79)
ALERT_TEXT = "#d5dde2"
ALERT_ICON = "#c3cdd2"


def alert_phase(alert, now):
    """Animation frame for `alert` at time `now` (seconds)."""
    if not alert:
        return 0
    return int(now * ALERT_FPS[alert]) % ALERT_FRAMES[alert]


def caution_inset(w):
    """Width of the hazard-stripe band; content sits inside it."""
    return round(w * 0.105)


def _chevrons(d, w, h, phase):
    d.rectangle([0, 0, w, h], fill=DARK_RED)
    s = w * 0.13
    period = 2 * s
    cx = w / 2
    off = phase / ALERT_FRAMES["offline"] * period
    y0 = -period * 2 + off
    while y0 < h + cx + period:
        d.polygon([(0, y0 - cx), (cx, y0), (w, y0 - cx), (w, y0 - cx + s),
                   (cx, y0 + s), (0, y0 - cx + s)], fill=RED)
        y0 += period


def _brackets(d, w, h):
    m, leg, lw = round(w * 0.075), round(h * 0.2), max(2, w // 48)
    for y, dy in ((m, 1), (h - 1 - m, -1)):
        d.line([(m, y + dy * leg), (m, y), (w - 1 - m, y), (w - 1 - m, y + dy * leg)],
               fill=BRACKET, width=lw)


def _hazard(d, w, h, phase):
    d.rectangle([0, 0, w, h], fill=HAZARD_BLACK)
    period = w / 4
    s = period / 2
    off = phase / ALERT_FRAMES["caution"] * period
    x0 = -period + off
    while x0 < w + h + period:
        d.polygon([(x0, 0), (x0 + s, 0), (x0 + s - h, h), (x0 - h, h)], fill=HAZARD_YELLOW)
        x0 += period
    b = caution_inset(w)
    d.rectangle([b, b, w - 1 - b, h - 1 - b], fill=ALERT_PANEL)


def _alert_image(alert, phase, w, h):
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    if alert == "offline":
        _chevrons(d, w, h, phase)
        _brackets(d, w, h)
    elif alert == "critical":
        on = phase == 0
        d.rectangle([0, 0, w, h], fill=RED if on else (40, 8, 8))
        m, lw = w * 0.14, max(4, w // 8)
        col = (60, 0, 0) if on else RED
        d.line([(m, m), (w - m, h - m)], fill=col, width=lw)
        d.line([(w - m, m), (m, h - m)], fill=col, width=lw)
        _brackets(d, w, h)
    elif alert == "caution":
        _hazard(d, w, h, phase)
    return img


@lru_cache(maxsize=4)
def _font_path(bold):
    own = PACKAGE / "fonts" / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")
    if own.exists():                 # shipped with the Windows build
        return str(own)
    try:
        out = subprocess.run(["fc-match", "-f", "%{file}",
                              "DejaVu Sans:bold" if bold else "DejaVu Sans"],
                             capture_output=True, text=True, timeout=5, env=child_env()).stdout
        return out or None
    except (OSError, subprocess.SubprocessError):
        return None


@lru_cache(maxsize=64)
def font(size, bold=True):
    path = _font_path(bold)
    return ImageFont.truetype(path, size) if path else ImageFont.load_default()


def _fit(draw, text, max_w, start, bold=True, min_size=9):
    size = int(start)
    while size > min_size:
        f = font(size, bold)
        if draw.textlength(text, font=f) <= max_w:
            return f
        size -= 1
    return font(min_size, bold)


def _lines(draw, text, max_w, start, bold=True):
    """Split a label over up to two lines, choosing the larger font."""
    one = _fit(draw, text, max_w, start, bold)
    words = text.split()
    if len(words) < 2 or one.size >= start * 0.8:
        return [text], one
    best = None
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        f = _fit(draw, max(a, b, key=lambda t: draw.textlength(t, font=font(int(start), bold))),
                 max_w, start, bold)
        if best is None or f.size > best[1].size:
            best = ([a, b], f)
    return best if best[1].size > one.size else ([text], one)


def _icon_color(face, neutral):
    if face.alert:
        return ALERT_ICON
    if face.icon_color:
        return face.icon_color
    if face.bg == UNKNOWN:
        return MUTED
    return ACCENT if neutral else "#ffffff"


def _rgba(color, alpha):
    c = ImageColor.getrgb(color)
    return (c[0], c[1], c[2], alpha)


def draw_face(face, w, h, backdrop=None):
    """Render a key. With `backdrop` (a w x h tile of a ship silhouette) the
    key background is see-through: neutral keys lightly, coloured keys less."""
    neutral = face.bg in (PANEL, UNKNOWN, BG)
    radius = min(w, h) // 8
    border_w = max(2, w // 30) if face.border else 0
    if backdrop is None:
        img = Image.new("RGB", (w, h), BG)
        ImageDraw.Draw(img).rounded_rectangle(
            [1, 1, w - 2, h - 2], radius=radius, fill=face.bg,
            outline=face.border, width=border_w)
    else:
        img = backdrop.convert("RGBA")
        # neutral keys: no panel, the ship shows through; lit keys: tinted
        if not neutral or face.border:
            over = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            ImageDraw.Draw(over).rounded_rectangle(
                [1, 1, w - 2, h - 2], radius=radius,
                fill=None if neutral else _rgba(face.bg, 150),
                outline=face.border, width=border_w)
            img = Image.alpha_composite(img, over)
        img = img.convert("RGB")
    if face.alert:
        img = _alert_image(face.alert, face.phase, w, h)
        neutral = False
    d = ImageDraw.Draw(img)
    # over a ship, outline text and icons so they read on the grey
    sw = max(2, w // 40) if (backdrop is not None or face.outline) and not face.alert else 0
    txt = partial(d.text, stroke_width=sw, stroke_fill=BG) if sw else d.text
    pad = max(3, min(w, h) // 24)
    if face.alert == "caution":
        pad = caution_inset(w) + 2
    elif face.alert:
        pad = round(w * 0.075) + 3      # inside the corner brackets
    inner = w - 2 * pad - 4
    muted = MUTED if neutral else "#f0f3f6"
    fg = ALERT_TEXT if face.alert else face.fg
    if face.alert:
        muted = ALERT_TEXT
    ch = icons.glyph(face.icon)
    bar_h = h // 10 if face.bar is not None else 0

    if face.value and face.dial is not None:
        # Gauge: [icon] LABEL on top, a 240-degree dial with the needle, the
        # value in the dial's open bottom.
        y = pad + 2
        if face.label or ch:
            lf = _fit(d, face.label, inner - (h // 5 if ch else 0), max(11, h // 8)) \
                if face.label else font(max(11, h // 8))
            isz = int(lf.size * 1.3)
            tw = d.textlength(face.label, font=lf) if face.label else 0
            gap = 3 if ch and face.label else 0
            x = (w - ((isz if ch else 0) + gap + tw)) / 2
            row_mid = y + isz / 2
            if ch:
                txt((x, row_mid), ch, font=icons.font(isz),
                    fill=_icon_color(face, neutral), anchor="lm")
                x += isz + gap
            if face.label:
                txt((x, row_mid), face.label, font=lf, fill=muted, anchor="lm")
            y += isz + 1
        _dial(d, txt, face, w / 2, y, inner, h - pad - y, fg, muted)
    elif face.value:
        # Readout: [icon] LABEL on top, big value, sub (unit) and bar below.
        sub_h = 0
        if face.sub:
            sf = _fit(d, face.sub, inner, max(9, h // 8), bold=False)
            sub_h = sf.size + 2
        bottom = h - pad - sub_h - bar_h
        y = pad + 2
        if face.label or ch:
            lf = _fit(d, face.label, inner - (h // 5 if ch else 0), max(11, h // 7)) \
                if face.label else font(max(11, h // 7))
            isz = int(lf.size * 1.35)
            tw = d.textlength(face.label, font=lf) if face.label else 0
            gap = 4 if ch and face.label else 0
            total = (isz if ch else 0) + gap + tw
            x = (w - total) / 2
            row_mid = y + isz / 2
            if ch:
                txt((x, row_mid), ch, font=icons.font(isz),
                    fill=_icon_color(face, neutral), anchor="lm")
                x += isz + gap
            if face.label:
                txt((x, row_mid), face.label, font=lf, fill=muted, anchor="lm")
            y += isz + 2
        vf = _fit(d, face.value, inner, (bottom - y) * 0.8)
        txt((w / 2, (y + bottom) / 2), face.value, font=vf, fill=fg, anchor="mm")
        if face.sub:
            txt((w / 2, h - pad - bar_h), face.sub, font=sf, fill=muted, anchor="mb")
    else:
        # Action (style from Art/): icon, label under it, state bar at the
        # bottom; the keybind is a small tag in the top-right corner.
        ind_h = max(2, h // 32)
        y_ind = h - pad - ind_h
        lab_bottom = y_ind - max(3, h // 24)
        top = pad + 1
        if face.sub:
            tf = _fit(d, face.sub, w * 0.45, max(8, h // 10), bold=False, min_size=7)
            txt((w - pad, pad), face.sub, font=tf, fill=muted, anchor="rt")
        lab_top = lab_bottom
        if face.label:
            lines, f = _lines(d, face.label, inner, max(10, h // 7))
            lab_top = lab_bottom - len(lines) * (f.size + 1)
            yy = lab_top
            for ln in lines:
                txt((w / 2, yy), ln, font=f, fill=fg, anchor="mt")
                yy += f.size + 1
        if ch:
            isz = int(min(lab_top - top - 2, inner) * 0.9)
            if isz > 8:
                txt((w / 2, (top + lab_top) / 2), ch, font=icons.font(isz),
                    fill=_icon_color(face, neutral), anchor="mm")
        if face.alert in ("offline", "critical"):
            pass                        # as in Art/: no state bar on red alerts
        elif face.state is not None or face.alert:
            col = ((110, 160, 140) if face.state else (205, 85, 80)) if face.state is not None \
                else (110, 120, 130)
            bw = w * 0.22
            d.rectangle([w / 2 - bw / 2, y_ind, w / 2 + bw / 2, y_ind + ind_h], fill=col)

    if face.bar is not None:
        bh = max(4, h // 14)
        x0, x1, y1 = pad + 2, w - pad - 2, h - pad
        d.rounded_rectangle([x0, y1 - bh, x1, y1], radius=bh // 2, fill=BG)
        frac = min(1.0, max(0.0, face.bar))
        if frac > 0:
            d.rounded_rectangle([x0, y1 - bh, x0 + (x1 - x0) * frac, y1], radius=bh // 2,
                                fill=face.bar_color)
    return img


DIAL_START, DIAL_SWEEP = 150, 240     # degrees, clockwise from 3 o'clock (Pillow's arcs)


def _dial(d, txt, face, cx, top, width, height, fg, muted):
    """An analog gauge in the box (cx - width/2, top, width, height): track,
    coloured zones, the filled arc to the value, needle and hub; the value
    (and unit) sit in the gap at the bottom."""
    # the arc's lowest points are at sin(30) = 0.5 r below the centre; leave
    # room under them for the value
    r = min(width / 2, height / 1.72)
    cy = top + r + max(0, height - 1.72 * r) / 2
    box = [cx - r, cy - r, cx + r, cy + r]
    tw = max(3, int(r * 0.2))
    end = DIAL_START + DIAL_SWEEP
    d.arc(box, DIAL_START, end, fill="#232b35", width=tw)
    for lo, hi, col in face.zones:      # thin coloured band on the inside edge
        zw = max(2, tw // 2)
        zi = tw - zw
        d.arc([box[0] + zi, box[1] + zi, box[2] - zi, box[3] - zi],
              DIAL_START + DIAL_SWEEP * lo, DIAL_START + DIAL_SWEEP * hi, fill=col, width=zw)
    frac = min(1.0, max(0.0, face.dial))
    if frac > 0.004:
        d.arc(box, DIAL_START, DIAL_START + DIAL_SWEEP * frac, fill=face.dial_color, width=tw)
    # ticks at quarters
    for i in range(5):
        a = math.radians(DIAL_START + DIAL_SWEEP * i / 4)
        r0, r1 = r - tw - max(2, r * 0.12), r - tw - 1
        d.line([cx + r0 * math.cos(a), cy + r0 * math.sin(a),
                cx + r1 * math.cos(a), cy + r1 * math.sin(a)], fill=muted, width=1)
    a = math.radians(DIAL_START + DIAL_SWEEP * frac)
    ln = r - tw * 0.6
    nw = max(2, int(r * 0.08))
    d.line([cx - 0.18 * r * math.cos(a), cy - 0.18 * r * math.sin(a),
            cx + ln * math.cos(a), cy + ln * math.sin(a)], fill="#ffffff", width=nw)
    hub = max(2, r * 0.11)
    d.ellipse([cx - hub, cy - hub, cx + hub, cy + hub], fill="#ffffff")
    # value in the opening at the bottom, unit under it when there's room
    gap_w = r * 1.5
    vf = _fit(d, face.value, gap_w, r * 0.44, min_size=8)
    vy = cy + r * 0.52
    txt((cx, vy), face.value, font=vf, fill=fg, anchor="mm")
    if face.sub and vy + vf.size * 0.5 + 9 <= top + height:
        sf = _fit(d, face.sub, gap_w, max(8, r * 0.24), bold=False, min_size=7)
        if vy + vf.size * 0.5 + sf.size <= top + height + 2:
            txt((cx, vy + vf.size * 0.5), face.sub, font=sf, fill=muted, anchor="mt")


def draw_strip(panels, w, h, backdrop=None):
    """Stream Deck + touch strip: one panel above each dial. `backdrop` is a
    w x h image (the ship) shown behind all panels."""
    img = Image.new("RGB", (w, h), BG)
    pw = w // len(panels)
    for i, face in enumerate(panels):
        tile = backdrop.crop((i * pw, 0, (i + 1) * pw, h)) if backdrop is not None else None
        img.paste(draw_face(face, pw, h, tile), (i * pw, 0))
    return img


# --------------------------------------------------------------------------
# Notices across the touch strip (notices.py)
# --------------------------------------------------------------------------
NOTICE_COLORS = {          # (background, accent stripe)
    "info": ("#0d2a4d", INFO),
    "caution": ("#3d2c00", WARN),
    "critical": ("#5a1414", ALERT),
}


def draw_notice(text, sub, level, icon, w, h, phase=0, more=0):
    """One notice over the whole strip: coloured by level, icon on the left,
    big text, a smaller line under it, "+n" when more are waiting. Critical
    notices flash (phase 0/1)."""
    bg, accent = NOTICE_COLORS.get(level, NOTICE_COLORS["info"])
    if level == "critical" and phase:
        bg, accent = ALERT, "#ffffff"
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([1, 1, w - 2, h - 2], radius=h // 8, fill=bg)
    stripe = max(6, w // 80)
    d.rounded_rectangle([1, 1, stripe + h // 8, h - 2], radius=h // 8, fill=accent)
    d.rectangle([stripe, 1, stripe + h // 8, h - 2], fill=bg)
    x = stripe + h // 5
    ch = icons.glyph(icon)
    if ch:
        isz = int(h * 0.62)
        d.text((x + isz / 2, h / 2), ch, font=icons.font(isz), fill=accent if not phase else
               "#ffffff", anchor="mm")
        x += isz + h // 5
    right = w - h // 5
    if more:
        mf = font(max(12, h // 4))
        tag = f"+{more}"
        tw = d.textlength(tag, font=mf)
        d.text((right - tw, h / 2), tag, font=mf, fill=MUTED if not phase else "#ffffff",
               anchor="lm")
        right -= tw + h // 5
    avail = right - x
    tf = _fit(d, text, avail, int(h * (0.42 if sub else 0.5)), min_size=12)
    if sub:
        sf = _fit(d, sub, avail, int(h * 0.24), bold=False, min_size=10)
        total = tf.size + 4 + sf.size
        y = (h - total) / 2
        d.text((x, y), text, font=tf, fill=TEXT, anchor="lt")
        d.text((x, y + tf.size + 4), sub, font=sf, fill="#d0d7de", anchor="lt")
    else:
        d.text((x, h / 2), text, font=tf, fill=TEXT, anchor="lm")
    return img
