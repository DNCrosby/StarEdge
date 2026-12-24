"""Pictures of what you carry, for the LOADOUT page: from the game's own models
once gamemodels.py has made them, and until then, or without the game's files,
these drawings: weapons and tools from the
side, muzzle to the right; armour from the front. All in the same few steel
blues, so they belong together.

A drawing shows the kind of item, read from its class name, not the model: a
sniper rifle, a heavy core. Energy weapons have a lit cell. Armour is one
figure, light, medium or heavy, seen closer; the piece worn is lit.

The same file is in StarEdge and SC_StreamDeckTelemetry: change both.
"""
import re

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen

from . import gamemodels

DARK, MID, BODY, LIGHT, GLOW = "#263746", "#3d5669", "#5f7f98", "#9dbdd3", "#58a6ff"
OFF = {DARK: "#141d26", MID: "#1a2530", BODY: "#212e3a", LIGHT: "#2a3946", GLOW: "#2a3946"}

KINDS = (("multitool", "multitool"), ("tractor", "tractor"), ("salvage", "salvage"), ("medgun", "medgun"),
         ("binoculars", "binoculars"), ("sniper", "sniper"), ("shotgun", "shotgun"), ("pistol", "pistol"),
         ("smg", "smg"), ("lmg|hmg", "lmg"), ("launcher|railgun|rocket", "launcher"), ("rifle|carbine|crossbow", "rifle"),
         ("knife|melee|sword|axe", "knife"), ("grenade|mine", "grenade"), ("medpen|consumable", "medpen"))


def kind(cls):
    """Which drawing an item gets."""
    c = (cls or "").lower()
    return next((k for pat, k in KINDS if re.search(rf"(^|_)({pat})", c)), "tool")


def _r(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


# (tone, points) in a 200 x 80 box, back to front. "cell": lit on energy weapons.
W = {
    "rifle": [(MID, [(4, 30), (42, 27), (46, 41), (28, 45), (11, 57), (4, 57)]), (DARK, [(14, 35), (36, 33), (36, 38), (14, 44)]),
              (MID, [(58, 40), (74, 40), (67, 67), (52, 67)]), (MID, [(92, 40), (109, 40), (116, 68), (99, 71)]),
              (DARK, _r(154, 29, 34, 5)), (BODY, _r(182, 27, 13, 9)), (BODY, [(40, 22), (112, 22), (118, 27), (118, 42), (44, 42)]),
              (MID, [(114, 24), (160, 24), (160, 37), (114, 41)]), (LIGHT, [(42, 22), (112, 22), (115, 25), (43, 25)]),
              (DARK, _r(62, 18, 88, 4)), (BODY, [(72, 8), (96, 8), (100, 18), (68, 18)]), ("cell", _r(120, 29, 32, 4)), (GLOW, _r(95, 11, 3, 5))],
    "sniper": [(MID, [(2, 28), (44, 26), (48, 40), (30, 42), (12, 56), (2, 56)]), (DARK, [(12, 33), (38, 32), (38, 36), (12, 45)]),
               (MID, [(56, 39), (70, 39), (63, 65), (49, 65)]), (MID, [(84, 39), (100, 39), (103, 55), (87, 55)]),
               (DARK, _r(134, 28, 56, 4)), (BODY, _r(182, 25, 16, 10)), (BODY, [(40, 22), (104, 22), (108, 27), (108, 40), (46, 40)]),
               (MID, [(104, 25), (142, 26), (142, 35), (104, 39)]), (LIGHT, [(42, 22), (104, 22), (107, 25), (43, 25)]),
               (DARK, _r(66, 17, 6, 5)), (DARK, _r(92, 17, 6, 5)), (BODY, [(54, 6), (64, 9), (100, 9), (112, 5), (112, 19), (100, 16), (64, 16), (54, 18)]),
               (GLOW, _r(111, 7, 3, 10)), (DARK, [(132, 35), (136, 35), (128, 62), (124, 62)]), ("cell", _r(108, 29, 30, 3))],
    "smg": [(MID, _r(22, 25, 44, 4)), (MID, _r(20, 25, 6, 30)), (MID, [(24, 47), (62, 36), (62, 41), (24, 54)]),
            (MID, [(80, 41), (95, 41), (90, 67), (75, 67)]), (MID, [(110, 41), (124, 41), (124, 76), (110, 76)]), (LIGHT, _r(110, 72, 14, 4)),
            (DARK, _r(156, 29, 18, 6)), (BODY, [(62, 21), (150, 21), (157, 27), (157, 41), (66, 41)]), (LIGHT, [(63, 21), (150, 21), (153, 24), (64, 24)]),
            (DARK, _r(128, 29, 24, 4)), ("cell", _r(128, 29, 24, 4)), (DARK, _r(80, 17, 56, 4)), (BODY, [(92, 9), (108, 9), (111, 17), (89, 17)]), (GLOW, _r(107, 11, 2, 5))],
    "lmg": [(MID, [(2, 26), (40, 24), (44, 42), (2, 54)]), (DARK, [(12, 32), (34, 30), (34, 38), (12, 44)]), (MID, [(52, 42), (68, 42), (62, 68), (47, 68)]),
            (MID, _r(82, 42, 38, 30)), (BODY, _r(82, 42, 38, 6)), (DARK, _r(88, 54, 26, 3)), (DARK, _r(88, 61, 26, 3)),
            (DARK, _r(160, 28, 30, 7)), (BODY, _r(180, 25, 16, 13)), (BODY, [(38, 18), (124, 18), (130, 24), (130, 43), (42, 43)]),
            (MID, [(126, 21), (168, 21), (168, 41), (126, 43)]), (LIGHT, [(39, 18), (124, 18), (127, 21), (40, 21)]), (DARK, _r(134, 27, 28, 3)), (DARK, _r(134, 34, 28, 3)),
            ("cell", _r(134, 27, 28, 3)), (MID, [(70, 18), (74, 9), (104, 9), (108, 18), (102, 18), (99, 13), (79, 13), (76, 18)]), (DARK, [(152, 41), (157, 41), (150, 68), (145, 68)])],
    "shotgun": [(MID, [(4, 30), (44, 26), (50, 42), (30, 46), (10, 60), (4, 60)]), (MID, [(58, 42), (73, 42), (66, 66), (51, 66)]),
                (DARK, _r(120, 36, 62, 8)), (BODY, _r(112, 23, 78, 10)), (LIGHT, _r(112, 23, 78, 3)), (DARK, _r(186, 22, 6, 12)),
                (BODY, [(42, 20), (108, 20), (114, 25), (114, 44), (48, 44)]), (LIGHT, [(43, 20), (108, 20), (111, 23), (44, 23)]),
                (MID, [(122, 33), (164, 33), (160, 50), (126, 50)]), (DARK, _r(130, 38, 28, 2)), (DARK, _r(130, 43, 28, 2)), (DARK, _r(76, 29, 24, 8)), ("cell", _r(76, 29, 24, 8))],
    "pistol": [(MID, [(66, 38), (90, 38), (82, 74), (58, 74)]), (DARK, [(68, 48), (82, 48), (79, 64), (64, 64)]), (DARK, _r(142, 25, 8, 7)),
               (BODY, [(60, 16), (138, 16), (146, 21), (146, 34), (62, 34)]), (MID, [(68, 34), (136, 34), (136, 41), (92, 42), (68, 42)]),
               (LIGHT, [(61, 16), (138, 16), (142, 19), (61, 19)]), (DARK, _r(66, 22, 3, 10)), (DARK, _r(72, 22, 3, 10)), (DARK, _r(78, 22, 3, 10)), (DARK, _r(104, 23, 24, 6)), ("cell", _r(104, 23, 24, 6)),
               (MID, _r(66, 12, 6, 4)), (MID, _r(130, 12, 5, 4)), (MID, [(92, 42), (110, 42), (108, 55), (92, 57), (92, 54), (105, 52), (106, 45), (92, 45)])],
    "medgun": [(BODY, [(64, 22), (136, 14), (146, 18), (146, 34), (124, 36), (96, 74), (82, 74), (74, 64), (66, 38)]), (None, [(80, 38), (112, 36), (91, 65), (86, 63)]),
               (LIGHT, [(64, 22), (136, 14), (142, 16), (65, 26)]), (MID, _r(142, 20, 14, 10)), (GLOW, _r(92, 12, 32, 5)), (GLOW, _r(125, 22, 4, 12)), (GLOW, _r(121, 26, 12, 4))],
    "multitool": [(MID, [(52, 36), (74, 36), (64, 72), (44, 72)]), (DARK, [(56, 46), (68, 46), (62, 64), (50, 64)]), (BODY, [(48, 18), (112, 14), (124, 22), (124, 38), (54, 40)]),
                  (LIGHT, [(48, 18), (112, 14), (117, 17), (49, 22)]), (MID, _r(88, 40, 36, 15)), (DARK, _r(96, 40, 3, 15)), (DARK, _r(112, 40, 3, 15)), (MID, [(120, 18), (142, 22), (142, 34), (120, 38)]),
                  (DARK, [(142, 20), (156, 24), (150, 28), (142, 27)]), (DARK, [(142, 36), (156, 32), (150, 28), (142, 29)]), (GLOW, _r(136, 26, 8, 4)), (GLOW, _r(60, 27, 14, 3))],
    "tractor": [(MID, [(20, 34), (46, 30), (46, 40), (30, 42), (30, 58), (20, 58)]), (MID, [(58, 44), (74, 44), (68, 70), (53, 70)]), (BODY, [(44, 24), (124, 24), (124, 46), (48, 46)]),
                (LIGHT, _r(44, 24, 80, 3)), (MID, [(80, 12), (146, 12), (152, 20), (120, 20), (112, 24), (80, 24)]), (MID, [(80, 58), (146, 58), (152, 50), (120, 50), (112, 46), (80, 46)]),
                (DARK, _r(124, 28, 22, 14)), (BODY, [(146, 8), (160, 4), (166, 4), (166, 66), (160, 66), (146, 62)]), (DARK, _r(166, 10, 7, 50)), (GLOW, _r(173, 24, 3, 22)), (GLOW, _r(60, 33, 26, 4))],
    "salvage": [(MID, [(16, 32), (46, 28), (46, 40), (28, 42), (28, 58), (16, 58)]), (MID, [(58, 44), (74, 44), (68, 70), (53, 70)]), (BODY, [(44, 20), (130, 20), (136, 26), (136, 46), (48, 46)]),
                (LIGHT, [(44, 20), (130, 20), (133, 23), (45, 23)]), (MID, _r(86, 46, 40, 16)), (DARK, _r(94, 46, 3, 16)), (DARK, _r(114, 46, 3, 16)), (MID, [(134, 22), (160, 14), (184, 14), (184, 22), (164, 26), (134, 32)]),
                (MID, [(134, 38), (164, 42), (184, 46), (184, 54), (160, 54), (134, 46)]), (GLOW, _r(150, 32, 30, 3)), (DARK, _r(70, 29, 40, 7))],
    "launcher": [(MID, [(62, 46), (77, 46), (71, 70), (57, 70)]), (MID, [(112, 46), (124, 46), (120, 66), (109, 66)]), (BODY, _r(14, 22, 168, 24)), (LIGHT, _r(14, 22, 168, 4)),
                 (DARK, _r(6, 18, 14, 32)), (DARK, _r(176, 18, 14, 32)), (MID, _r(48, 22, 8, 24)), (MID, _r(136, 22, 8, 24)), (BODY, [(76, 8), (102, 8), (106, 22), (72, 22)]), (GLOW, _r(100, 11, 3, 7)), ("cell", _r(84, 32, 40, 5))],
    "binoculars": [(BODY, [(58, 20), (128, 16), (140, 20), (140, 56), (128, 60), (58, 54)]), (LIGHT, [(58, 20), (128, 16), (134, 18), (58, 24)]), (DARK, _r(44, 26, 14, 22)), (MID, _r(76, 30, 38, 18)), (DARK, _r(140, 22, 8, 32)), (GLOW, _r(148, 28, 3, 20))],
    "knife": [(MID, [(34, 34), (84, 32), (84, 48), (38, 50)]), (DARK, _r(84, 26, 6, 28)), (BODY, [(90, 32), (150, 32), (172, 44), (90, 48)]), (LIGHT, [(90, 44), (168, 43), (172, 44), (90, 48)])],
    "grenade": [(BODY, [(84, 24), (116, 24), (126, 36), (126, 58), (114, 70), (86, 70), (74, 58), (74, 36)]), (MID, _r(90, 12, 20, 12)), (LIGHT, _r(74, 38, 52, 3)), (GLOW, _r(92, 48, 16, 5)), (DARK, [(110, 12), (126, 16), (130, 34), (126, 34), (121, 19), (110, 17)])],
    "medpen": [(MID, _r(30, 28, 26, 24)), (DARK, _r(18, 34, 12, 12)), (BODY, _r(56, 24, 96, 32)), (LIGHT, _r(56, 24, 96, 5)), (MID, _r(152, 28, 18, 24)), (DARK, _r(170, 36, 12, 8)), (GLOW, _r(100, 31, 6, 18)), (GLOW, _r(94, 37, 18, 6))],
    "tool": [(MID, [(60, 40), (78, 40), (72, 70), (56, 70)]), (BODY, [(50, 20), (130, 20), (138, 28), (138, 42), (54, 42)]), (LIGHT, [(50, 20), (130, 20), (133, 23), (50, 23)]), (DARK, _r(138, 29, 20, 8)), (GLOW, _r(70, 29, 22, 4))],
}

PARTS = {"Armor_Helmet": "helmet", "Armor_Torso": "core", "Armor_Arms": "arms", "Armor_Legs": "legs", "Armor_Undersuit": "suit", "backpack": "pack"}
# what each tile shows of the 100 x 200 figure: middle x, top, height
VIEW = {"helmet": (50, -3, 50), "core": (50, 28, 80), "arms": (50, 22, 128), "legs": (50, 94, 108), "suit": (50, -3, 206), "pack": (50, 12, 100)}
BULK = {"light": 0.0, "medium": 1.0, "heavy": 2.0}


def _both(pts):
    """A shape and its mirror image."""
    return [pts, [(100 - x, y) for x, y in reversed(pts)]]


def _figure(b):
    """[(part, tone, points)] of someone in armour, from the front; b: bulk 0-2."""
    out = []

    def add(part, tone, *shapes):
        out.extend((part, tone, s) for s in shapes)
    # backpack, seen past the shoulders
    add("pack", MID, [(28 - b, 34), (34, 24 - b), (66, 24 - b), (72 + b, 34), (72 + b, 88), (28 - b, 88)])
    # undersuit: the whole body
    add("suit", MID, *_both([(38, 36), (28, 41), (23, 56), (20, 78), (17, 102), (23, 104), (28, 82), (33, 62), (38, 52)]))
    add("suit", DARK, *_both([(17, 102), (23, 104), (23, 113), (18, 115), (15, 109)]))
    add("suit", BODY, [(38, 35), (62, 35), (68, 46), (65, 72), (64, 88), (67, 102), (33, 102), (36, 88), (35, 72), (32, 46)])
    add("suit", MID, *_both([(33, 100), (50, 102), (48, 126), (45, 150), (43, 184), (34, 184), (33, 150), (31, 122)]))
    add("suit", DARK, *_both([(33, 184), (44, 184), (45, 194), (29, 194), (30, 189)]))
    add("suit", LIGHT, *_both([(40, 44), (42, 44), (43, 96), (41, 96)]))
    add("suit", DARK, _r(48.5, 50, 3, 44))
    add("suit", BODY, [(44, 28), (56, 28), (59, 36), (41, 36)])
    # legs
    add("legs", BODY, *_both([(32 - b, 104), (47, 106), (46, 134), (33 - b, 136), (30 - b, 120)]))
    add("legs", LIGHT, *_both([(33 - b, 107), (37 - b, 107), (36 - b, 130), (34 - b, 130)]))
    add("legs", LIGHT, *_both([(33 - b, 137), (46, 136), (45, 147), (39, 151), (34 - b, 147)]))
    add("legs", BODY, *_both([(33 - b, 152), (45, 152), (44, 180), (33 - b, 180), (31 - b, 164)]))
    add("legs", DARK, *_both([(37, 156), (41, 156), (41, 176), (37, 176)]))
    add("legs", MID, *_both([(32 - b, 180), (45, 180), (46, 195), (27 - b, 195), (29 - b, 188)]))
    # arms
    add("arms", BODY, *_both([(27 - b, 56), (34, 58), (30, 74), (22 - b, 72)]))
    add("arms", LIGHT, *_both([(21 - b, 74), (29, 76), (28, 81), (20 - b, 79)]))
    add("arms", BODY, *_both([(19 - b, 81), (28, 83), (24, 102), (15 - b, 100)]))
    add("arms", DARK, *_both([(20 - b, 85), (23 - b, 86), (20 - b, 97), (18 - b, 96)]))
    add("arms", MID, *_both([(15 - b, 101), (24, 103), (24, 113), (18, 116), (13 - b, 110)]))
    add("arms", LIGHT, *_both([(36, 36 - b), (24 - 2 * b, 40 - b), (20 - 2 * b, 54), (25 - b, 59 + b), (34, 52)]))
    add("arms", BODY, *_both([(35, 40 - b), (26 - 2 * b, 43 - b), (23 - 2 * b, 53), (26 - b, 56 + b), (33, 50)]))
    # core
    add("core", BODY, [(36, 38 - b), (64, 38 - b), (70 + b, 48), (66 + b, 70), (34 - b, 70), (30 - b, 48)])
    add("core", LIGHT, *_both([(37, 41 - b), (48.5, 43), (48.5, 60), (38, 63), (33 - b, 50)]))
    add("core", BODY, *_both([(38, 44), (47, 46), (47, 58), (39, 60), (35 - b, 50)]))
    add("core", MID, [(36 - b, 71), (64 + b, 71), (63 + b, 88), (37 - b, 88)])
    add("core", DARK, _r(38, 75, 24, 1.6), _r(38, 80, 24, 1.6))
    add("core", BODY, [(33 - b, 89), (67 + b, 89), (68 + b, 98), (32 - b, 98)])
    add("core", LIGHT, _r(46, 90.5, 8, 6))
    add("core", MID, *_both(_r(34 - b, 91, 6, 9)))
    add("core", GLOW, _r(48.7, 46, 2.6, 9))
    # helmet
    add("helmet", BODY, [(42, 5 - b / 2), (58, 5 - b / 2), (64 + b / 2, 12), (65 + b / 2, 24), (60, 34), (40, 34), (35 - b / 2, 24), (36 - b / 2, 12)])
    add("helmet", LIGHT, [(43, 5 - b / 2), (57, 5 - b / 2), (61, 10), (39, 10)])
    add("helmet", DARK, [(39, 13), (61, 13), (62, 21), (56, 25), (44, 25), (38, 21)])
    add("helmet", GLOW, [(40.5, 14.5), (59.5, 14.5), (60, 17), (40, 17)])
    add("helmet", MID, [(44, 27), (56, 27), (54, 34), (46, 34)])
    add("helmet", DARK, *_both(_r(35 - b / 2, 15, 2.6, 9)))
    return out


PACK = [(MID, [(30, 36), (24, 42), (24, 84), (30, 88)]), (MID, [(70, 36), (76, 42), (76, 84), (70, 88)]), (BODY, [(34, 22), (66, 22), (72, 30), (72, 94), (66, 100), (34, 100), (28, 94), (28, 30)]),
        (LIGHT, [(35, 22), (65, 22), (69, 27), (31, 27)]), (MID, [(35, 34), (65, 34), (65, 58), (35, 58)]), (DARK, _r(39, 39, 22, 2)), (DARK, _r(39, 45, 22, 2)), (DARK, _r(39, 51, 22, 2)),
        (MID, [(35, 64), (65, 64), (65, 92), (35, 92)]), (LIGHT, _r(46, 62, 8, 6)), (GLOW, _r(47, 76, 6, 3)), (DARK, _r(42, 16, 16, 6))]


def _path(pts):
    path = QPainterPath(QPointF(*pts[0]))
    for x, y in pts[1:]:
        path.lineTo(x, y)
    path.closeSubpath()
    return path


def _shape(p, tone, pts, line, lit=True):
    """One plate: shaded from the top, with a dark seam round it."""
    path, box = _path(pts), None
    c = QColor(tone if lit else OFF[tone])
    if lit and tone in (MID, BODY, LIGHT):
        box = path.boundingRect()
        g = QLinearGradient(box.topLeft(), box.bottomLeft())
        g.setColorAt(0, c.lighter(114))
        g.setColorAt(1, c.darker(122))
        p.setBrush(g)
    else:
        p.setBrush(c)
    pen = QPen(QColor("#0c1218"), line)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen if tone != GLOW else Qt.NoPen)
    p.drawPath(path)


def _picture(p, r, cls, view):
    """The game's own model of the item, if there's a picture of it yet."""
    img = gamemodels.current.get(cls, view)
    if img is None:
        return False
    k = min(r.width() / img.width(), r.height() / img.height())
    w, h = img.width() * k, img.height() * k
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.drawImage(QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h), img)
    return True


def weapon(p, r, cls):
    """The item from the side, as big as fits in r."""
    if _picture(p, r, cls, "side"):
        return
    shapes = W[kind(cls)]
    energy = re.search(r"_(energy|laser|plasma|electron)(_|$)", (cls or "").lower())
    k = min(r.width() / 200, r.height() / 80)
    # small things (a pistol) bigger, up to 1.35 x, and in the middle
    xs = [x for _, s in shapes for x, _ in s]
    ys = [y for _, s in shapes for _, y in s]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    k = min(k * 1.35, r.width() * 0.94 / w, r.height() * 0.88 / h)
    p.save()
    p.translate(r.center().x() - k * (min(xs) + w / 2), r.center().y() - k * (min(ys) + h / 2))
    p.scale(k, k)
    for tone, pts in shapes:
        if tone is None:                     # a hole: the frame's colour
            p.setPen(QPen(QColor("#0c1218"), 0.8))
            p.setBrush(QColor(BACK))
            p.drawPath(_path(pts))
        elif tone != "cell":
            _shape(p, tone, pts, 0.8)
        elif energy:
            _shape(p, GLOW, pts, 0.8)
    p.restore()


def armour(p, r, port, cls):
    """One piece from the front, lit on the dimmed figure; all dim when `cls` is None."""
    part = PARTS[port]
    if cls and _picture(p, r, cls, "arms" if part == "arms" else "front"):
        return
    m = re.search(r"_(light|medium|heavy)(_|$)", (cls or "").lower())
    x, top, height = VIEW[part]
    k = r.height() / height
    p.save()
    p.setClipRect(r)
    p.translate(r.center().x() - k * x, r.top() - k * top)
    p.scale(k, k)
    if part == "pack":
        for tone, pts in PACK:
            _shape(p, tone, pts, 0.6, cls is not None)
    else:
        shapes = _figure(BULK[m[1]] if m else 1.0)
        for name, tone, pts in shapes:       # the undersuit alone, or everything
            if (name == "suit") if part == "suit" else name != "pack":
                _shape(p, tone, pts, 0.5, cls is not None and name == part)
        if part == "suit":
            for name, tone, pts in shapes:
                if name == "helmet":
                    _shape(p, tone, pts, 0.5, False)
    p.restore()


BACK = "#0a0f14"             # behind every drawing


def frame(p, r, draw, radius=10):
    """A rounded frame with a soft light behind, and draw(p, inner rect) in it."""
    p.save()
    path = QPainterPath()
    path.addRoundedRect(r, radius, radius)
    g = QLinearGradient(r.topLeft(), r.bottomLeft())
    g.setColorAt(0, QColor("#111b25"))
    g.setColorAt(1, QColor(BACK))
    p.fillPath(path, g)
    p.setClipPath(path)
    draw(p, QRectF(r).adjusted(4, 4, -4, -4))
    p.setClipping(False)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor("#22303c"), 2))
    p.drawPath(path)
    p.restore()
