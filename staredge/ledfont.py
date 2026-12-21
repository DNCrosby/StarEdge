"""A 5x7 LED dot-matrix font, like a 1990s stock exchange ticker board.

Each character is a grid of dots: lit ones in the colour with a soft glow,
unlit ones faintly visible behind them as on a real LED panel. Upper case
only, as tickers were (lower case is shown in capitals). Rendered strings
are cached as images, so a scrolling tape costs one blit per string.

    led_text(p, x, y, "SILI 4,500 ▲12%", 34, QColor(...), align="l")

px is the size the text would have in an ordinary font: the dots fill
about the cap height of that size, and a character is about as wide as a
monospaced one.
"""
import unicodedata
from collections import OrderedDict

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

GLYPHS = {
    "A": [" ### ", "#   #", "#   #", "#####", "#   #", "#   #", "#   #"],
    "B": ["#### ", "#   #", "#   #", "#### ", "#   #", "#   #", "#### "],
    "C": [" ### ", "#   #", "#    ", "#    ", "#    ", "#   #", " ### "],
    "D": ["#### ", "#   #", "#   #", "#   #", "#   #", "#   #", "#### "],
    "E": ["#####", "#    ", "#    ", "#### ", "#    ", "#    ", "#####"],
    "F": ["#####", "#    ", "#    ", "#### ", "#    ", "#    ", "#    "],
    "G": [" ### ", "#   #", "#    ", "# ###", "#   #", "#   #", " ####"],
    "H": ["#   #", "#   #", "#   #", "#####", "#   #", "#   #", "#   #"],
    "I": [" ### ", "  #  ", "  #  ", "  #  ", "  #  ", "  #  ", " ### "],
    "J": ["  ###", "   # ", "   # ", "   # ", "   # ", "#  # ", " ##  "],
    "K": ["#   #", "#  # ", "# #  ", "##   ", "# #  ", "#  # ", "#   #"],
    "L": ["#    ", "#    ", "#    ", "#    ", "#    ", "#    ", "#####"],
    "M": ["#   #", "## ##", "# # #", "# # #", "#   #", "#   #", "#   #"],
    "N": ["#   #", "#   #", "##  #", "# # #", "#  ##", "#   #", "#   #"],
    "O": [" ### ", "#   #", "#   #", "#   #", "#   #", "#   #", " ### "],
    "P": ["#### ", "#   #", "#   #", "#### ", "#    ", "#    ", "#    "],
    "Q": [" ### ", "#   #", "#   #", "#   #", "# # #", "#  # ", " ## #"],
    "R": ["#### ", "#   #", "#   #", "#### ", "# #  ", "#  # ", "#   #"],
    "S": [" ####", "#    ", "#    ", " ### ", "    #", "    #", "#### "],
    "T": ["#####", "  #  ", "  #  ", "  #  ", "  #  ", "  #  ", "  #  "],
    "U": ["#   #", "#   #", "#   #", "#   #", "#   #", "#   #", " ### "],
    "V": ["#   #", "#   #", "#   #", "#   #", "#   #", " # # ", "  #  "],
    "W": ["#   #", "#   #", "#   #", "# # #", "# # #", "# # #", " # # "],
    "X": ["#   #", "#   #", " # # ", "  #  ", " # # ", "#   #", "#   #"],
    "Y": ["#   #", "#   #", " # # ", "  #  ", "  #  ", "  #  ", "  #  "],
    "Z": ["#####", "    #", "   # ", "  #  ", " #   ", "#    ", "#####"],
    "0": [" ### ", "#   #", "#  ##", "# # #", "##  #", "#   #", " ### "],
    "1": ["  #  ", " ##  ", "  #  ", "  #  ", "  #  ", "  #  ", " ### "],
    "2": [" ### ", "#   #", "    #", "   # ", "  #  ", " #   ", "#####"],
    "3": ["#####", "   # ", "  #  ", "   # ", "    #", "#   #", " ### "],
    "4": ["   # ", "  ## ", " # # ", "#  # ", "#####", "   # ", "   # "],
    "5": ["#####", "#    ", "#### ", "    #", "    #", "#   #", " ### "],
    "6": ["  ## ", " #   ", "#    ", "#### ", "#   #", "#   #", " ### "],
    "7": ["#####", "    #", "   # ", "  #  ", " #   ", " #   ", " #   "],
    "8": [" ### ", "#   #", "#   #", " ### ", "#   #", "#   #", " ### "],
    "9": [" ### ", "#   #", "#   #", " ####", "    #", "   # ", " ##  "],
    " ": ["   "] * 7,
    ".": [" ", " ", " ", " ", " ", " ", "#"],
    ",": ["  ", "  ", "  ", "  ", " #", " #", "# "],      # a tail: never a decimal point
    ":": [" ", "#", " ", " ", " ", "#", " "],
    "'": ["#", "#", " ", " ", " ", " ", " "],
    "-": ["    ", "    ", "    ", "####", "    ", "    ", "    "],
    "+": ["     ", "  #  ", "  #  ", "#####", "  #  ", "  #  ", "     "],
    "/": ["    #", "    #", "   # ", "  #  ", " #   ", "#    ", "#    "],
    "%": ["##   ", "##  #", "   # ", "  #  ", " #   ", "#  ##", "   ##"],
    "(": ["  #", " # ", "#  ", "#  ", "#  ", " # ", "  #"],
    ")": ["#  ", " # ", "  #", "  #", "  #", " # ", "#  "],
    "·": [" ", " ", " ", "#", " ", " ", " "],
    "→": ["      ", "   #  ", "   ## ", "######", "   ## ", "   #  ", "      "],
    "▲": ["     ", "     ", "  #  ", " ### ", "#####", "     ", "     "],
    "▼": ["     ", "     ", "#####", " ### ", "  #  ", "     ", "     "],
    "◆": ["     ", "  #  ", " ### ", "#####", " ### ", "  #  ", "     "],
    "&": [" ##  ", "#  # ", "# #  ", " #   ", "# # #", "#  # ", " ## #"],
    "?": [" ### ", "#   #", "    #", "   # ", "  #  ", "     ", "  #  "],
    "!": ["#", "#", "#", "#", "#", " ", "#"],
    "#": [" # # ", " # # ", "#####", " # # ", "#####", " # # ", " # # "],
    "…": ["     ", "     ", "     ", "     ", "     ", "     ", "# # #"],
    "_": ["#####" if i == 6 else "     " for i in range(7)],
    "=": ["     ", "     ", "#####", "     ", "#####", "     ", "     "],
    "<": ["   #", "  # ", " #  ", "#   ", " #  ", "  # ", "   #"],
    ">": ["#   ", " #  ", "  # ", "   #", "  # ", " #  ", "#   "],
    "°": ["### ", "# # ", "### ", "    ", "    ", "    ", "    "],
}
ALIAS = {"−": "-", "—": "-", "–": "-", "₂": "2", "×": "X", "◂": "<", "▸": ">", "■": "#"}
CAP = 0.74          # dot grid height, as a share of px
UNLIT_ALPHA = 22    # unlit dots (0 to hide them)
_cache = OrderedDict()
CACHE_MAX = 600


def _glyph(ch):
    ch = ALIAS.get(ch, ch)
    if ch not in GLYPHS:
        ch = ch.upper()
    if ch not in GLYPHS:
        base = unicodedata.normalize("NFKD", ch)[:1].upper()
        ch = base if base in GLYPHS else "?"
    return GLYPHS[ch]


def pitch(px):
    return px * CAP / 7


def led_width(s, px):
    d = pitch(px)
    return sum((len(_glyph(c)[0]) + 1) * d for c in s) - (d if s else 0)


def led_elide(s, px, max_w):
    """s, cut with an ellipsis to fit max_w."""
    if led_width(s, px) <= max_w:
        return s
    while len(s) > 1 and led_width(s + "…", px) > max_w:
        s = s[:-1]
    return s.rstrip(" ·→") + "…"


def _render(s, px, rgba):
    d = pitch(px)
    pad = d
    w, h = led_width(s, px), 7 * d
    img = QImage(max(1, int(w + 2 * pad + 1)), int(h + 2 * pad + 1),
                 QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    q = QPainter(img)
    q.setRenderHint(QPainter.Antialiasing)
    q.setPen(Qt.NoPen)
    col = QColor.fromRgba(rgba)
    glow, off = QColor(col), QColor(col)
    glow.setAlpha(int(col.alpha() * 0.28))
    off.setAlpha(UNLIT_ALPHA)
    r_on, r_glow, r_off = d * 0.43, d * 0.72, d * 0.36
    x = pad
    for c in s:
        g = _glyph(c)
        for row, line in enumerate(g):
            for k, bit in enumerate(line):
                cx, cy = x + (k + 0.5) * d, pad + (row + 0.5) * d
                if bit == "#":
                    q.setBrush(glow)
                    q.drawEllipse(QPointF(cx, cy), r_glow, r_glow)
                    q.setBrush(col)
                    q.drawEllipse(QPointF(cx, cy), r_on, r_on)
                elif UNLIT_ALPHA and c != " ":
                    q.setBrush(off)
                    q.drawEllipse(QPointF(cx, cy), r_off, r_off)
        x += (len(g[0]) + 1) * d
    q.end()
    return img, pad


def led_text(p, x, y, s, px, color, align="l", valign="m"):
    """Draw s in LED dots with its anchor at (x, y), like edge.text():
    align l/c/r, valign t/m/b. Returns the width."""
    if not s:
        return 0
    key = (s, round(px, 1), QColor(color).rgba())
    hit = _cache.get(key)
    if hit is None:
        hit = _render(s, px, key[2])
        _cache[key] = hit
        if len(_cache) > CACHE_MAX:
            _cache.popitem(last=False)
    else:
        _cache.move_to_end(key)
    img, pad = hit
    w, h = led_width(s, px), 7 * pitch(px)
    x0 = {"l": x, "c": x - w / 2, "r": x - w}[align]
    y0 = {"t": y, "m": y - h / 2, "b": y - h}[valign]
    p.drawImage(QRectF(x0 - pad, y0 - pad, img.width(), img.height()), img)
    return w
