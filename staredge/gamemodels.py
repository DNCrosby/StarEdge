"""Pictures of what you carry, drawn from the game's own 3D models.

The game stores no pictures for its inventory: it draws the models. So does
this: weapons and tools from the side, muzzle to the right, armour from the
front, all in the same light and the same few steel blues. The models come out
of the installed game's Data.p4k, which is only read; the pictures are made on
this PC, once per item, and kept in the cache folder (item_art/<class>.png).

The app asks Models.get(class); a helper process (main(), below) does the
work, so the pages stay smooth. Until a picture is there, or when the game's
files can't be read, itemart.py draws the kind of item instead.

How an item leads to its picture:
    Data/Game2.dcb        the item's record: its model, what's fitted to it from
                          the shop (magazine, scope) and on which bone
    *.cdf                 a model in parts: a body on a bone, moving parts (XML)
    *.chr / *.cga         the bones
    *.cgfm *.cgam *.skinm the triangles
None of these formats is documented; they change with game versions, and then
an item has no picture until this is brought up to date.

The same file is in StarEdge and SC_StreamDeckTelemetry: change both.
"""
import array
import json
import logging
import math
import os
import re
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)
VERSION = 1                      # of the drawing: a higher one draws all again
SIZE = {"side": (640, 300), "front": (360, 560), "arms": (360, 560)}
RETRY_S = 120                    # after a helper that failed


# ---- the app's side -----------------------------------------------------------
class Models:
    def __init__(self):
        self.game = None         # folder with Data.p4k (gamelog.LogFollower sets it)
        self.folder = None       # where the pictures are kept
        self._img, self._want, self._no = {}, {}, set()
        self._lock = threading.Lock()
        self._busy, self._later = False, 0.0

    def get(self, cls, view="side"):
        """The item's picture (QImage, clear background), or None for now."""
        if not cls or not re.fullmatch(r"\w+", cls) or self.folder is None:
            return None
        cls = cls.lower()
        worn = re.search(r"_(helmet|core|legs|undersuit|backpack|arms)(_|$)", cls)
        if worn:                 # also when it's carried in the hand
            view = "arms" if worn[1] == "arms" else "front"
        img = self._img.get(cls)
        if img is not None or cls in self._no:
            return img
        with self._lock:
            if cls not in self._want:
                f = self.folder / f"{cls}.v{VERSION}.png"
                if f.is_file():
                    from PySide6.QtGui import QImage
                    img = QImage(str(f))
                    if not img.isNull():
                        self._img[cls] = img
                        return img
                self._want[cls] = view
            if not self._busy and self.game is not None and time.time() >= self._later:
                self._busy = True
                threading.Thread(target=self._run, name="item pictures", daemon=True).start()
        return None

    def _run(self):
        """One helper process for everything wanted so far."""
        with self._lock:
            jobs = dict(self._want)
        p4k = Path(self.game) / "Data.p4k"
        ok = False
        try:
            flags = {"creationflags": 0x08004000} if os.name == "nt" else {}   # no window, low priority
            r = subprocess.run([*_command(), str(p4k), str(self.folder), *(f"{c}:{v}" for c, v in jobs.items())],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               cwd=Path(__file__).resolve().parent.parent if not getattr(sys, "frozen", False) else None,
                               timeout=900, **flags)
            ok = r.returncode == 0
            if not ok:
                log.warning("item pictures: %s", r.stderr.decode(errors="replace").strip()[-300:])
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("item pictures: %s", e)
        with self._lock:
            for c in jobs:
                if (self.folder / f"{c}.v{VERSION}.png").is_file():
                    del self._want[c]
                elif ok:                     # it has no model that can be drawn
                    del self._want[c]
                    self._no.add(c)
            if not ok:
                self._later = time.time() + RETRY_S
            self._busy = False


def _command():
    package = __name__.split(".")[0]
    if getattr(sys, "frozen", False):
        return [sys.executable, "item-art"]
    return [sys.executable, "-m", f"{package}.gamemodels"]


current = Models()


# ---- the helper's side: reading the game's files --------------------------------
def _unzstd(data, size):
    try:
        from compression import zstd         # Python 3.14
        return zstd.decompress(data)
    except ImportError:
        import zstandard
        return zstandard.ZstdDecompressor().decompress(data, max_output_size=size)


class P4k:
    """The game's archive: a zip with 64-bit sizes and zstd inside."""
    KEEP = (b"data\\objects\\fps_weapons", b"data\\objects\\characters\\human", b"data\\game2.dcb")

    def __init__(self, path):
        self.path, self.files = path, {}
        with open(path, "rb") as f:
            n = f.seek(0, 2)
            f.seek(max(0, n - 70000))
            tail = f.read()
            i = tail.rfind(b"PK\6\6")
            if i < 0:
                raise ValueError("Data.p4k: no directory")
            size, at = struct.unpack_from("<QQ", tail, i + 40)
            f.seek(at)
            d = f.read(size)
        lens, where = struct.Struct("<HHH").unpack_from, struct.Struct("<QQQ").unpack_from
        p, end = 0, len(d)
        while p < end:
            nl, xl, cl = lens(d, p + 28)
            name = d[p + 46:p + 46 + nl].lower()
            if name.startswith(self.KEEP):
                self.files[name.decode("utf-8", "replace")[5:].replace("\\", "/")] = where(d, p + 50 + nl)
            p += 46 + nl + xl + cl

    def __contains__(self, name):
        return name.lower() in self.files

    def read(self, name):
        size, packed, at = self.files[name.lower()]
        with open(self.path, "rb") as f:
            f.seek(at)
            nl, xl = struct.unpack("<HH", f.read(30)[26:])
            f.seek(at + 30 + nl + xl)
            d = f.read(packed)
        return _unzstd(d, size) if d[:4] == b"\x28\xb5\x2f\xfd" else d


class Records:
    """Game2.dcb, version 8: the game's database of records."""
    SIZES = (1, 2, 4, 8, 1, 2, 4, 8, 1, 4, 8, 16, 4, 4, 4, 8, 8, 20, 4)       # of the value tables, in order
    WIDTH = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 2, 8: 4, 9: 8, 10: 4, 11: 4, 12: 8, 13: 4, 14: 16, 15: 4,
             0x110: 8, 0x210: 8, 0x310: 20}
    TABLE = {10: 12, 13: 13, 0x110: 15}

    def __init__(self, g):
        self.g = g
        c = struct.unpack_from("<30I", g)
        if c[1] != 8:
            raise ValueError(f"Game2.dcb: version {c[1]}")
        ns, np, ne, nm, nr = c[4:9]
        counts = c[10:18] + c[9:10] + c[18:28]
        o = 120
        self.structs = list(struct.iter_unpack("<IIHHI", g[o:o + 16 * ns]))
        o += 16 * ns
        self.props_ = list(struct.iter_unpack("<IHHHH", g[o:o + 12 * np]))
        o += 12 * np + 8 * ne
        maps = list(struct.iter_unpack("<II", g[o:o + 8 * nm]))
        o += 8 * nm
        records = o
        o += 36 * nr
        self.tables = []
        for n, z in zip(counts, self.SIZES):
            self.tables.append(o)
            o += n * z
        self.text, self.names = o, o + c[28]
        o += c[28] + c[29]
        self.data = {}
        for n, i in maps:
            self.data[i] = o
            o += n * self.structs[i][4]
        if o != len(g):
            raise ValueError("Game2.dcb: not laid out as expected")
        self._props = {}
        self.items = {}
        for k in range(nr):
            n, _, _, si, _, ii, _ = struct.unpack_from("<IIII16sHH", g, records + 36 * k)
            if g.startswith(b"EntityClassDefinition.", self.names + n):
                self.items[self._z(self.names + n)[22:].lower()] = (si, ii)

    def _z(self, o):
        return self.g[o:self.g.index(b"\0", o)].decode("utf-8", "replace")

    def props(self, i):
        if i not in self._props:
            _, parent, count, first, _ = self.structs[i]
            self._props[i] = (self.props(parent) if parent != 0xffffffff else []) + [
                (self._z(self.names + p[0]), p[1], p[2], p[3]) for p in self.props_[first:first + count]]
        return self._props[i]

    def at(self, i, k):
        return self.data[i] + k * self.structs[i][4]

    def fields(self, i, o):
        """{name: value} of the instance of struct i at o; text, structs ("_": type)
        and lists of them, read when asked for."""
        out = {"_": self._z(self.names + self.structs[i][0])}
        for name, si, kind, many in self.props(i):
            if many:
                n, first = struct.unpack_from("<II", self.g, o)
                if kind == 16:
                    out[name] = [(si, self.at(si, first + k)) for k in range(n)]
                elif kind in self.TABLE:
                    w, t = self.WIDTH[kind], self.tables[self.TABLE[kind]]
                    out[name] = [self._value(kind, si, t + (first + k) * w) for k in range(n)]
                o += 8
            else:
                out[name] = self._value(kind, si, o)
                o += self.structs[si][4] if kind == 16 else self.WIDTH[kind]
        return out

    def _value(self, kind, si, o):
        if kind == 16:
            return si, o
        if kind in (10, 13):
            return self._z(self.text + struct.unpack_from("<I", self.g, o)[0])
        if kind == 0x110:
            a, b = struct.unpack_from("<II", self.g, o)
            return None if a == 0xffffffff else (a, self.at(a, b & 0xffff))
        if kind == 11:
            return struct.unpack_from("<f", self.g, o)[0]
        return None

    def dig(self, ref, *names):
        for n in names:
            if ref is None:
                return None
            ref = self.fields(*ref).get(n)
        return ref

    def item(self, cls):
        """{"models": [(tags, path)], "fitted": {port: class}, "bones": {port: bone}}"""
        if cls not in self.items:
            return None
        si, ii = self.items[cls]
        out = {"models": [], "fitted": {}, "bones": {}}
        for c in self.fields(si, self.at(si, ii)).get("Components") or ():
            if c is None:
                continue
            f = self.fields(*c)
            if f["_"] == "SGeometryResourceParams":
                self._models(f["Geometry"], "", out["models"])
            elif f["_"] == "SEntityComponentDefaultLoadoutParams" and f.get("loadout"):
                for e in self.fields(*f["loadout"]).get("entries") or ():
                    e = self.fields(*e)
                    if e.get("entityClassName"):
                        out["fitted"][e["itemPortName"]] = e["entityClassName"].lower()
            elif f["_"] == "SItemPortContainerComponentParams":
                for port in f.get("Ports") or ():
                    port = self.fields(*port)
                    bone = self.dig(port.get("AttachmentImplementation"), "Helper", "Helper", "Name")
                    if bone:
                        out["bones"][port["Name"]] = bone.lower()
        return out

    def _models(self, node, tags, out):
        f = self.fields(*node)
        tags = f"{tags} {f.get('Tags') or ''}".strip().lower()
        path = self.dig(f["Geometry"], "Geometry", "path")
        if path:
            path = path.lower().replace("\\", "/")
            out.append((tags, path[5:] if path.startswith("data/") else path))
        for sub in f.get("SubGeometry") or ():
            self._models(sub, tags, out)


def xml(d):
    """CryXmlB: [(tag, {attribute: text}, parent's number)]."""
    if d[:7] != b"CryXmlB":
        raise ValueError("not CryXmlB")
    nodes, n, attrs, _, _, _, data, _ = struct.unpack_from("<8I", d, 12)

    def z(o):
        return d[data + o:d.index(b"\0", data + o)].decode("utf-8", "replace")
    out = []
    for k in range(n):
        tag, _, count, _, parent, first, _, _ = struct.unpack_from("<IIHHiiii", d, nodes + 28 * k)
        a = [struct.unpack_from("<II", d, attrs + 8 * (first + j)) for j in range(count)]
        out.append((z(tag), {z(x): z(y) for x, y in a}, parent))
    return out


def _chunks(d):
    if d[:4] != b"#ivo":
        raise ValueError("not an #ivo file")
    _, n, t = struct.unpack_from("<III", d, 4)
    return {c[0]: (c[1], c[2]) for c in (struct.unpack_from("<IIQ", d, t + 16 * i) for i in range(n))}


ONE = ((0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0))          # turn (x, y, z, w), move


def _turn(q, v):
    x, y, z, w = q
    a, b, c = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return v[0] + w * a + y * c - z * b, v[1] + w * b + z * a - x * c, v[2] + w * c + x * b - y * a


def _then(outer, inner):
    (ax, ay, az, aw), (bx, by, bz, bw) = outer[0], inner[0]
    m = _turn(outer[0], inner[1])
    return ((aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
             aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz),
            (m[0] + outer[1][0], m[1] + outer[1][1], m[2] + outer[1][2]))


def bones(d):
    """{name: (turn, move)} and the same as a list, in the model's space."""
    c = _chunks(d)
    if 0xC2011111 in c:                       # .chr
        o = c[0xC2011111][1]
        n = struct.unpack_from("<I", d, o)[0]
        at = [o + 4 + 68 * k + 40 for k in range(n)]
        names = o + 4 + 68 * n
    elif 0xC201973C in c:                     # .cga
        o = c[0xC201973C][1]
        n, size = struct.unpack_from("<II", d, o)
        names = o + 48 + 16 * n
        at = [names + size + 28 * (n + k) for k in range(n)]
    else:
        return {}, []
    poses = []
    for a in at:
        v = struct.unpack_from("<7f", d, a)
        poses.append((v[:4], v[4:]))
    out = {}
    for pose in poses:
        e = d.index(b"\0", names)
        out[d[names:e].decode("utf-8", "replace").lower()] = pose
        names = e + 1
    return out, poses


def node_poses(d):
    """The poses of a .cgf's pieces, as 3 x 4 matrices."""
    if 0x70697FDA not in _chunks(d):
        return []
    o = _chunks(d)[0x70697FDA][1]
    n = struct.unpack_from("<I", d, o + 4)[0]
    return [struct.unpack_from("<12f", d, o + 64 + 208 * k) for k in range(n)]


def mesh(d, poses=()):
    """[(points, triangles, material)] of a .cgfm / .cgam / .skinm."""
    o = _chunks(d)[0xB8757777][1]
    _, _, nv, ni, ns, _ = struct.unpack_from("<6I", d, o)
    lo, hi = struct.unpack_from("<3f", d, o + 48), struct.unpack_from("<3f", d, o + 60)
    subs = [struct.unpack_from("<HH5I", d, o + 168 + 48 * k) for k in range(ns)]
    p, end = o + 168 + 48 * ns, len(d)
    points = index = None
    while p + 8 <= end and (points is None or index is None):
        kind, w = struct.unpack_from("<II", d, p)
        if kind == 0xEECDC168 and w in (2, 4):
            index = array.array("H" if w == 2 else "I", d[p + 8:p + 8 + ni * w])
            p += 8 + ni * w + 3 & ~3
        elif kind == 0x91329AE9 and w == 20:
            points = [v[:3] for v in struct.iter_unpack("<3f8x", d[p + 8:p + 8 + nv * 20])]
            p += 8 + nv * 20
        elif kind in (0x91329AE9, 0xB3A70D5E) and w == 16:
            m = [(a + b) / 2 for a, b in zip(lo, hi)]
            k = [max(1.0, (b - a) / 2) / 32767 for a, b in zip(lo, hi)]      # metres, unless it's big
            points = [(m[0] + x * k[0], m[1] + y * k[1], m[2] + z * k[2])
                      for x, y, z in struct.iter_unpack("<3h10x", d[p + 8:p + 8 + nv * 16])]
            p += 8 + nv * 16
        else:
            p += 4
    if points is None or index is None:
        raise ValueError("no triangles found")
    out = []
    for mat, node, first, count, *_ in subs:
        tri = index[first:first + count]
        pts = points
        if node < len(poses):
            used = {v: _place(poses[node], points[v]) for v in set(tri)}
            pts = used
        out.append((pts, tri, mat))
    return out


def _place(pose, v):
    if len(pose) == 12:
        a, b, c, d, e, f, g, h, i, j, k, m = pose
        x, y, z = v
        return a * x + b * y + c * z + d, e * x + f * y + g * z + h, i * x + j * y + k * z + m
    x, y, z = _turn(pose[0], v)
    return x + pose[1][0], y + pose[1][1], z + pose[1][2]


class Models3D:
    """Puts an item together: its model's parts, and what's fitted to it."""
    def __init__(self, p4k):
        self.p4k = p4k
        self.records = Records(p4k.read("game2.dcb"))

    def item(self, cls, view, depth=0):
        """[(points, triangles, material)] or None."""
        it = self.records.item(cls)
        if it is None:
            return None
        path = self._model(it["models"], view)
        if path is None:
            return None
        parts, skeleton = self.model(path)
        parts = list(parts)
        if view != "side" and path.endswith(".cga"):         # lies on its front, feet towards +y
            back = "backpack" in path                        # a backpack is seen from behind
            def up(v):
                return (v[0], v[2], -v[1]) if back else (-v[0], -v[2], -v[1])
            parts = [({k: up(pts[k]) for k in set(tri)}, tri, mat) for pts, tri, mat in parts]
        m = re.fullmatch(r"(grin_multitool_01)_default_(\w+)", cls)
        if m and f"{m[1]}_{m[2]}" in self.records.items:         # the head it was sold with
            it["fitted"].setdefault("module_attach", f"{m[1]}_{m[2]}")
        for port, fitted in it["fitted"].items():
            bone = skeleton.get(it["bones"].get(port))
            if bone is None or depth or port not in ("magazine_attach", "optics_attach", "barrel_attach", "module_attach", "canister_attach"):
                continue
            try:
                for pts, tri, mat in self.item(fitted, view, 1) or ():
                    parts.append(({v: _place(bone, pts[v]) for v in set(tri)}, tri, mat + 5))
            except (KeyError, ValueError, struct.error) as e:
                log.info("%s without its %s: %s", cls, fitted, e)
        return parts

    def _model(self, models, view):
        def drawable(p):
            return re.search(r"\.(cdf|skin|cgf|cga)$", p) and self._file(p)
        if view != "side":                  # worn: the skin, not the crate it's carried in
            worn = [p for _, p in models if "characters/human" in p and drawable(p)]
            return min(worn, key=lambda p: ("_prop" in p, not p.endswith(".skin"), "/female" in p), default=None)
        return next((p for _, p in models if drawable(p) and p.startswith("objects/")), None)

    def _file(self, path):
        if path.endswith(".cdf"):
            return path if path in self.p4k else None
        return path + "m" if path + "m" in self.p4k else None

    def model(self, path):
        """(parts, {bone: pose}) of a model file."""
        if not path.endswith(".cdf"):
            named, poses = {}, []
            if path in self.p4k:
                d = self.p4k.read(path)
                named, poses = bones(d) if path.endswith(".cga") else ({}, node_poses(d))
            return mesh(self.p4k.read(path + "m"), poses), named
        nodes = xml(self.p4k.read(path))
        named, parts = {}, []
        for tag, a, _ in nodes:
            f = a.get("File", "").lower().replace("\\", "/")
            if tag == "Model" and f in self.p4k:
                if f.endswith(".cga") and self._file(f):       # bones and triangles in one
                    parts, named = self.model(f)
                else:
                    named, _ = bones(self.p4k.read(f))
        for tag, a, _ in nodes:
            f = a.get("Binding", "").lower().replace("\\", "/")
            if tag != "Attachment" or not f or "/ammo/" in f or not self._file(f):
                continue
            got, _ = self.model(f)
            if a.get("Type") == "CA_BONE":
                w, x, y, z = _numbers(a.get("RelRotation"), (1, 0, 0, 0))
                pose = _then(named.get(a.get("BoneName", "").lower(), ONE),
                             ((x, y, z, w), _numbers(a.get("RelPosition"), (0, 0, 0))))
                got = [({v: _place(pose, pts[v]) for v in set(tri)}, tri, mat) for pts, tri, mat in got]
            parts += got
        return parts, named


def _numbers(s, default):
    try:
        v = tuple(float(x) for x in s.split(","))
        return v if len(v) == len(default) else default
    except (AttributeError, ValueError):
        return default


# ---- the helper's side: drawing ---------------------------------------------------
SHADES = ((0.0, (18, 27, 36)), (0.35, (52, 76, 96)), (0.7, (112, 148, 174)), (1.0, (206, 228, 242)))
TONES = (1.0, 0.8, 1.1, 0.68, 0.92, 0.74, 1.05, 0.86)     # materials apart, a little
LIGHT = (-0.42, 0.62, 0.66)                                # from the left, above and the front


def _shade(v):
    for (a, ca), (b, cb) in zip(SHADES, SHADES[1:]):
        if v <= b:
            t = max(0.0, (v - a) / (b - a))
            return [ca[i] + (cb[i] - ca[i]) * t for i in range(3)]
    return SHADES[-1][1]


def draw(parts, view, w, h):
    """RGBA bytes of the parts, seen from the side or the front, as big as fits."""
    # to the picture's axes: right, up, towards you
    turn = (lambda v: (v[1], v[2], v[0])) if view == "side" else (lambda v: (-v[0], v[2], v[1]))
    seen = []
    for pts, tri, mat in parts:
        used = {v: turn(pts[v]) for v in set(tri)}
        if used:
            seen.append((used, tri, mat))
    if not seen:
        return None
    if view == "arms":
        _hang(seen)
    elif view == "side":                                    # a pen lies down
        xs, ys = ([v[i] for used, _, _ in seen for v in used.values()] for i in (0, 1))
        if max(ys) - min(ys) > 2 * (max(xs) - min(xs)):
            seen = [({k: (v[1], -v[0], v[2]) for k, v in used.items()}, tri, mat) for used, tri, mat in seen]
    x0, x1, y0, y1 = 1e9, -1e9, 1e9, -1e9
    for used, _, _ in seen:
        xs, ys = [v[0] for v in used.values()], [v[1] for v in used.values()]
        x0, x1, y0, y1 = min(x0, *xs), max(x1, *xs), min(y0, *ys), max(y1, *ys)
    if not (0 < x1 - x0 < 50 and 0 < y1 - y0 < 50):
        return None
    k = min((w - 8) / (x1 - x0), (h - 8) / (y1 - y0))
    ox, oy = w / 2 - k * (x0 + x1) / 2, h / 2 + k * (y0 + y1) / 2
    deep, lum = array.array("f", [-1e9]) * (w * h), array.array("f", [0.0]) * (w * h)
    for used, tri, mat in seen:
        normal = {v: [0.0, 0.0, 0.0] for v in used}
        for i in range(0, len(tri) - 2, 3):
            a, b, c = used[tri[i]], used[tri[i + 1]], used[tri[i + 2]]
            ux, uy, uz, vx, vy, vz = b[0] - a[0], b[1] - a[1], b[2] - a[2], c[0] - a[0], c[1] - a[1], c[2] - a[2]
            n = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            for v in tri[i:i + 3]:
                m = normal[v]
                m[0] += n[0]
                m[1] += n[1]
                m[2] += n[2]
        tone = TONES[mat % len(TONES)]
        point = {}
        for v, (x, y, z) in used.items():
            nx, ny, nz = normal[v]
            size = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            if nz < 0:                                      # seen from behind: a thin sheet
                size = -size
            nx, ny, nz = nx / size, ny / size, nz / size
            lit = max(0.0, nx * LIGHT[0] + ny * LIGHT[1] + nz * LIGHT[2])
            point[v] = (x * k + ox, oy - y * k, z * k, tone * (0.13 + 0.62 * lit + 0.12 * max(0.0, ny) + 0.3 * lit ** 12))
        for i in range(0, len(tri) - 2, 3):
            _fill(deep, lum, w, h, point[tri[i]], point[tri[i + 1]], point[tri[i + 2]])
    out = bytearray(w * h * 4)
    table = [bytes(int(c) for c in _shade(i / 255)) + b"\xff" for i in range(256)]
    for y in range(h):
        for x in range(w):
            i = y * w + x
            z = deep[i]
            if z < -1e8:
                continue
            dark = 0.0                                      # in a corner, or behind an edge
            for dx, dy in ((3, 0), (-3, 0), (0, 3), (0, -3), (7, -7), (-7, -7), (7, 7), (-7, 7)):
                if 0 <= x + dx < w and 0 <= y + dy < h:
                    gap = deep[i + dx + dy * w] - z
                    if gap > 2:
                        dark += min(gap, 14) / 14
            out[4 * i:4 * i + 4] = table[max(0, min(255, int(255 * lum[i] * (1 - 0.085 * dark))))]
    return bytes(out)


def _hang(seen):
    """Arms are modelled held out: lets them hang, close together."""
    for side in (-1, 1):
        arm = [v for used, _, _ in seen for v in used.values() if v[0] * side > 0]
        if not arm:
            continue
        reach = max(v[0] * side for v in arm)
        near = min(v[0] * side for v in arm)
        end = (reach - near) * 0.15
        tops, tips = ([v for v in arm if test(v[0] * side)] for test in (lambda x: x < near + end, lambda x: x > reach - end))
        sx, sy = (sum(v[i] for v in tops) / len(tops) for i in (0, 1))
        hx, hy = (sum(v[i] for v in tips) / len(tips) for i in (0, 1))
        turn = side * (math.atan2(-(sy - hy), abs(hx - sx)) + math.radians(82))
        c, s = math.cos(-turn), math.sin(-turn)
        for used, _, _ in seen:
            for k, v in used.items():
                if v[0] * side > 0:
                    x, y = v[0] - sx, v[1] - sy
                    used[k] = (x * c - y * s + side * 0.13, x * s + y * c, v[2])


def _fill(deep, lum, w, h, a, b, c):
    area = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    if -1e-6 < area < 1e-6:
        return
    x0, x1 = max(0, math.ceil(min(a[0], b[0], c[0]) - 0.5)), min(w - 1, math.floor(max(a[0], b[0], c[0]) + 0.5))
    y0, y1 = max(0, math.ceil(min(a[1], b[1], c[1]) - 0.5)), min(h - 1, math.floor(max(a[1], b[1], c[1]) + 0.5))
    ux, uy = (c[1] - a[1]) / area, -(c[0] - a[0]) / area
    vx, vy = -(b[1] - a[1]) / area, (b[0] - a[0]) / area
    dz1, dz2, dl1, dl2 = b[2] - a[2], c[2] - a[2], b[3] - a[3], c[3] - a[3]
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            u = (x - a[0]) * ux + (y - a[1]) * uy
            v = (x - a[0]) * vx + (y - a[1]) * vy
            if u >= -1e-4 and v >= -1e-4 and u + v <= 1.0001:
                z = a[2] + u * dz1 + v * dz2
                i = y * w + x
                if z > deep[i]:
                    deep[i] = z
                    lum[i] = a[3] + u * dl1 + v * dl2


def main(argv):
    """Data.p4k, the pictures' folder, then class:side or class:front."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    p4k, folder, jobs = argv[0], Path(argv[1]), argv[2:]
    if hasattr(os, "nice"):
        os.nice(10)
    try:
        models = Models3D(P4k(p4k))
    except (OSError, ValueError, KeyError, struct.error, ImportError) as e:
        print(f"can't read {p4k}: {e}", file=sys.stderr)
        return 1
    folder.mkdir(parents=True, exist_ok=True)
    for job in jobs:
        cls, _, view = job.partition(":")
        t = time.time()
        try:
            parts = models.item(cls, view)
            w, h = SIZE[view]
            rgba = draw(parts, view, 2 * w, 2 * h) if parts else None
        except (KeyError, ValueError, IndexError, struct.error) as e:
            print(f"{cls}: {e!r}", file=sys.stderr)
            continue
        if rgba is None:
            print(f"{cls}: no model", file=sys.stderr)
            continue
        img = QImage(rgba, 2 * w, 2 * h, 8 * w, QImage.Format_RGBA8888)
        img = img.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        done = folder / f"{cls}.v{VERSION}.png"
        part = done.with_suffix(".part")
        if img.save(str(part), "PNG"):
            os.replace(part, done)
        print(f"{cls}: {sum(len(p[1]) for p in parts) // 3} triangles, {time.time() - t:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
