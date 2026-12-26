"""Turn a ship screenshot into a blueprint-style deck backdrop.

The result is a 2:1 RGB PNG (the XL's full-screen shape) tagged as a colour
picture for backdrop.py: dark navy tone, cyan lines traced from the ship's
edges, a drafting grid, and frame ticks. "photo" style keeps the picture as is
(just darkened and cropped).
"""
import math
import os
from collections import deque

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps
from PIL.PngImagePlugin import PngInfo

from .backdrop import PICTURE_TAG

OUT_SIZE = (1536, 768)          # 2x the XL's 768x384 full-screen area
PAPER_DARK = (4, 12, 24)        # blueprint shadows
PAPER_LIGHT = (40, 88, 132)     # blueprint highlights
LINE = (110, 200, 255)          # traced edges
GRID = (60, 120, 170)
TARGET_MEAN = 70                # overall tone; bright daylight shots are darkened to this


def _largest(mask, keep=0.25):
    """Keep the largest 4-connected region of a small 0/255 mask, plus any
    region at least `keep` of its size (split hulls, nacelles)."""
    w, h = mask.size
    px = mask.load()
    seen = bytearray(w * h)
    regions = []
    for y0 in range(h):
        for x0 in range(w):
            i = y0 * w + x0
            if seen[i] or not px[x0, y0]:
                continue
            seen[i] = 1
            q, pts = deque([(x0, y0)]), []
            while q:
                x, y = q.popleft()
                pts.append((x, y))
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < w and 0 <= ny < h:
                        j = ny * w + nx
                        if not seen[j] and px[nx, ny]:
                            seen[j] = 1
                            q.append((nx, ny))
            regions.append(pts)
    out = Image.new("L", mask.size, 0)
    if not regions:
        return out
    biggest = max(len(r) for r in regions)
    o = out.load()
    for r in regions:
        if len(r) >= biggest * keep:
            for x, y in r:
                o[x, y] = 255
    return out


def _fill_holes(mask):
    """Fill enclosed gaps: flood the outside from a border, the rest is ship."""
    pad = Image.new("L", (mask.width + 2, mask.height + 2), 0)
    pad.paste(mask, (1, 1))
    ImageDraw.floodfill(pad, (0, 0), 128)
    return pad.crop((1, 1, mask.width + 1, mask.height + 1)).point(
        lambda v: 0 if v == 128 else 255)


def _ship_mask(img, gray):
    """Rough mask of the ship. Hulls are full of hard panel edges and mostly
    grey; space, planet glow and atmosphere are smooth, and lasers, engine
    glow and planets are coloured. So: dense edges AND low saturation, then
    the largest such region with its holes filled. Done at quarter size."""
    sw, sh = gray.width // 4, gray.height // 4
    e = gray.filter(ImageFilter.GaussianBlur(1)).filter(ImageFilter.FIND_EDGES)
    density = ImageOps.autocontrast(e.resize((sw, sh), Image.BOX).filter(ImageFilter.BoxBlur(4)),
                                    cutoff=1)
    structure = density.point(lambda v: 255 if v > 70 else 0)
    sat = img.resize((sw, sh), Image.BOX).convert("HSV").getchannel("S")
    grey = sat.point(lambda v: 255 if v < 110 else 0)
    m = ImageChops.multiply(structure, grey)
    m = m.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))    # open
    m = m.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(9))    # close
    m = _fill_holes(_largest(m))
    m = m.filter(ImageFilter.MaxFilter(5))
    return m.resize(gray.size, Image.BILINEAR).filter(ImageFilter.GaussianBlur(4))


def _normalise(gray):
    """Gamma so the picture's mean brightness is TARGET_MEAN (darken only)."""
    mean = sum(i * n for i, n in enumerate(gray.histogram())) / (gray.width * gray.height)
    if mean <= TARGET_MEAN or mean >= 254:
        return gray
    g = math.log(TARGET_MEAN / 255) / math.log(mean / 255)
    return gray.point([round(255 * (v / 255) ** g) for v in range(256)])


def blueprint(img, size=OUT_SIZE, edges=0.85, grid=True, background=0.25):
    """`background`: brightness kept outside the ship (space, planets, lasers)."""
    img = ImageOps.fit(img.convert("RGB"), size, Image.LANCZOS)
    w, h = size
    gray = ImageOps.autocontrast(img.convert("L"), cutoff=0.5)

    # paper: the photo's light and shade mapped onto navy
    tone = _normalise(gray.filter(ImageFilter.MedianFilter(5)))
    paper = ImageOps.colorize(tone, PAPER_DARK, PAPER_LIGHT, midpoint=110)
    ship = _ship_mask(img, gray)
    cover = sum(i * n for i, n in enumerate(ship.histogram())) / (255 * w * h)
    if not 0.03 < cover < 0.6:
        # couldn't pick the ship out (busy or bright scene): trace everything, fainter
        ship = Image.new("L", size, 150)
    faded = Image.blend(Image.new("RGB", size, PAPER_DARK), paper, background)
    paper = Image.composite(paper, faded, ship)

    # traced edges, kept to the ship so stars and planets don't turn to noise
    soft = gray.filter(ImageFilter.GaussianBlur(1.4))
    e = soft.filter(ImageFilter.FIND_EDGES)
    e = ImageOps.autocontrast(e, cutoff=2).point(lambda v: 0 if v < 60 else min(255, v * 2))
    e = ImageChops.multiply(e, ship)
    e = e.point(lambda v: int(v * edges))
    out = Image.composite(Image.new("RGB", size, LINE), paper, e)

    if grid:
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        step = w // 48
        for i, x in enumerate(range(0, w, step)):
            d.line([(x, 0), (x, h)], fill=GRID + ((70 if i % 4 == 0 else 28),), width=1)
        for i, y in enumerate(range(0, h, step)):
            d.line([(0, y), (w, y)], fill=GRID + ((70 if i % 4 == 0 else 28),), width=1)
        # frame with ruler ticks, and centre lines
        m = step // 2
        d.rectangle([m, m, w - m, h - m], outline=LINE + (150,), width=2)
        for x in range(m, w - m, step):
            t = step // 2 if (x - m) % (step * 4) == 0 else step // 4
            d.line([(x, m), (x, m + t)], fill=LINE + (150,), width=1)
            d.line([(x, h - m), (x, h - m - t)], fill=LINE + (150,), width=1)
        for y in range(m, h - m, step):
            t = step // 2 if (y - m) % (step * 4) == 0 else step // 4
            d.line([(m, y), (m + t, y)], fill=LINE + (150,), width=1)
            d.line([(w - m, y), (w - m - t, y)], fill=LINE + (150,), width=1)
        for a, b in (((w // 2, m), (w // 2, h - m)), ((m, h // 2), (w - m, h // 2))):
            d.line([a, b], fill=LINE + (45,), width=1)
        out = Image.alpha_composite(out.convert("RGBA"), layer).convert("RGB")
    return out


def photo(img, size=OUT_SIZE):
    return ImageOps.fit(img.convert("RGB"), size, Image.LANCZOS)


def save_picture(img, path, source=""):
    info = PngInfo()
    info.add_text(PICTURE_TAG, "picture")
    if source:
        info.add_text("Source", source)
    path.parent.mkdir(parents=True, exist_ok=True)
    # write then rename, so the decks never read a half-written picture
    tmp = path.with_name(f".{path.name}.tmp")
    img.save(tmp, format="PNG", pnginfo=info)
    os.replace(tmp, path)
    return path
