#!/usr/bin/env python3
"""Draws the README's pictures (docs/*.png) with the app's own code.

    python tools/screenshots.py [OUT_DIR] [--no-uex]

Run it on a platform branch (linux or windows11), with the game's files there
for the telemetry schema. The telemetry, contracts, gear and scan readings are
made up; the prices are UEX's of the moment. The game behind the HUD in
overview.png and hud.png is a drawing, not Star Citizen. Uses its own empty
config, so nothing of yours is in the pictures.
"""
import argparse
import math
import os
import random
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="staredge-shots-")
for var in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "APPDATA", "LOCALAPPDATA"):
    os.environ[var] = os.path.join(_tmp.name, var.lower())

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (QColor, QFont, QImage, QLinearGradient, QPainter,  # noqa: E402
                           QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import QApplication, QLabel, QTabWidget  # noqa: E402

from staredge import app as appmod  # noqa: E402
from staredge import edge, edge_pages, edgectl, overlay, scanhud, serverhud  # noqa: E402
from staredge.demo import ROCK, WRECK, DemoFeed, demo_extras, route_model  # noqa: E402
from staredge.state import GameState  # noqa: E402
from staredge.telemetry import Schema, ensure_schema  # noqa: E402

edge_pages.MAPS_DIR = Path("~/.config/staredge/maps")     # what the PLACE page tells you

BLUE, ORANGE = QColor("#58a6ff"), QColor("#f0883e")


# ---- made-up data ------------------------------------------------------------
class Items:
    NAMES = {"rifle": "P4-AR Rifle", "rifle_mag": "P4-AR Rifle Magazine",
             "smg": "P8-SC SMG", "smg_mag": "P8-SC SMG Magazine",
             "pistol": "LH86 Pistol", "pistol_mag": "LH86 Pistol Magazine",
             "helmet": "ORC-mkX Helmet", "core": "ORC-mkX Core", "arms": "ORC-mkX Arms",
             "legs": "ORC-mkX Legs"}

    def name(self, cls):
        return self.NAMES.get(cls, cls or "")

    def capacity(self, cls):
        return {"rifle_mag": 40, "smg_mag": 45, "pistol_mag": 15}.get(cls)


def gear():
    from staredge.edge_pages import ARMOUR_NAMES
    worn = dict(zip([port for port, _ in ARMOUR_NAMES], ("helmet", "core", "arms", "legs")))
    lo = {"weapons": [dict(cls="rifle", port="wep_stocked_2", in_hand=True, mag="rifle_mag"),
                      dict(cls="smg", port="wep_stocked_3", in_hand=False, mag="smg_mag"),
                      dict(cls="pistol", port="wep_sidearm", in_hand=False, mag="pistol_mag")],
          "spares": {"rifle_mag": 5, "smg_mag": 3, "pistol_mag": 2}, "medpens": 3,
          "armour": worn, "in_hand": "rifle"}
    return SimpleNamespace(loadout=SimpleNamespace(snapshot=lambda: lo))


def server_model():
    rnd = random.Random(4)
    fps = [24 + 4 * math.sin(i / 19) + rnd.uniform(-1.5, 1.5) for i in range(180)]
    ping = [48 + 9 * math.sin(i / 27) + rnd.uniform(-4, 4) for i in range(180)]
    return {"now": dict(server_fps=fps[-1], ping_ms=ping[-1], loss_pct=0.1, server_min_ms=31,
                        server_max_ms=58, hitches=12, fps=84, frame_ms=11.9, main_ms=9.8,
                        render_ms=7.1, gpu_ms=10.6, vram_used_mb=9100, vram_budget_mb=15200,
                        in_bps=212_000, out_bps=38_000, shard="pub_euw1b_00000000_010"),
            "hist": {"server_fps": fps, "ping_ms": ping}, "hitches_1m": 0, "at": time.time(),
            "players": {"shard": 412, "server": 58, "at": time.time()}}


def scan_model(uex):
    scan, now = scanhud.Scan(uex), time.time() - 60
    for i, sig in enumerate((21500, 12000, 11475, 17925)):
        for dt in (0, 2):
            m = scan.model(SimpleNamespace(
                live=True, in_vehicle=True, seated=True, operator_mode="SCANNING",
                screen={"signature": sig}, radar_altitude=None,
                location=["Stanton", "Hurston"]), now + i * 15 + dt)
    return m


# ---- pictures ----------------------------------------------------------------
def claim():
    """A salvage contract, for the salvage page."""
    from staredge.salvage import Wreck, facts
    w = Wreck("Aegis Redeemer", "CRU-L1 Ambitious Dream Station", "28269", "demo", True)
    facts.get(w.ship)                       # looked up in the background
    end = time.time() + 15
    while facts.get(w.ship) is None and time.time() < end:
        time.sleep(0.2)
    # (location, route... : none, as LogExtras without a contract to haul)
    ex = demo_extras()
    ex.wreck = lambda: (w, None)
    ex.info.enabled = True
    return ex


def shot(schema, uex, catalog, at, page, ship="DRAK_Cutlass_Black", mode=None, screen=None):
    """One Edge page with its touch buttons."""
    state = GameState()
    feed = DemoFeed(schema, state.apply, state.set_status, ship=ship)
    state.set_status("demo")
    view = edge.View(uex, catalog, Items())
    view.rail = "left"
    for dt in (0.0, 1.0, 2.0):
        f = feed.frame(at)
        if mode:
            st = f.actor.state
            st.operator_mode = st.DESCRIPTOR.fields_by_name["operator_mode"].enum_type \
                .values_by_name["ACTOR_OPERATOR_MODE_" + mode].number
        state.apply(f)
        s = state.snapshot()
        s.screen, s._extras = dict(screen or {}), (
            gear() if page == "loadout" else claim() if page == "salvage" else edgectl.extras if page == "market" else None)
        serverhud._last_sample = 0.0
        serverhud.sample(s)
        edgectl.mode(s)
        edgectl.show(s, page)
        edgectl.toast = None
        view.update(s, time.monotonic() + dt)
        end = time.time() + 20              # this place's prices, asked for just now
        while page == "market" and uex is not None and time.time() < end and uex.status()[2] is None:
            time.sleep(0.3)
        view._market_t = -1e9
    return edge.render(view)


def label(p, x, y, s, px, color, bold=True, align="l"):
    f = QFont("Noto Sans")
    f.setPixelSize(px)
    f.setBold(bold)
    p.setFont(f)
    p.setPen(color)
    w = p.fontMetrics().horizontalAdvance(s)
    p.drawText(QPointF(x - (w if align == "r" else w / 2 if align == "c" else 0), y), s)


def backdrop(w, h):
    """Space, a planet and a rock to scan: stands in for the game."""
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, w, h)
    g.setColorAt(0, QColor("#0a1524"))
    g.setColorAt(1, QColor("#1f2440"))
    p.fillRect(0, 0, w, h, g)
    rnd = random.Random(7)
    p.setPen(Qt.NoPen)
    for _ in range(420):
        p.setBrush(QColor(255, 255, 255, rnd.randint(40, 200)))
        r = rnd.uniform(0.5, 1.8)
        p.drawEllipse(QPointF(rnd.uniform(0, w), rnd.uniform(0, h)), r, r)
    c, rad = QPointF(w * 0.5, h * 1.42), h * 0.78
    g = QRadialGradient(QPointF(w * 0.42, h * 0.78), rad)
    g.setColorAt(0, QColor("#c98a56"))
    g.setColorAt(0.6, QColor("#7a4630"))
    g.setColorAt(1, QColor("#2a1a1c"))
    p.setBrush(g)
    p.drawEllipse(c, rad, rad)
    cx, cy = w / 2, h * 0.43
    rock = QPainterPath()
    for i in range(11):
        a, r = i * math.tau / 11, h * 0.075 * rnd.uniform(0.75, 1.15)
        pt = QPointF(cx + r * 1.3 * math.cos(a), cy + r * math.sin(a))
        rock.lineTo(pt) if i else rock.moveTo(pt)
    rock.closeSubpath()
    g = QLinearGradient(cx - 80, cy - 80, cx + 80, cy + 80)
    g.setColorAt(0, QColor("#8fa3b8"))
    g.setColorAt(1, QColor("#33404f"))
    p.setBrush(g)
    p.drawPath(rock)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(140, 220, 255, 190), 2))
    p.drawEllipse(QPointF(cx, cy), h * 0.13, h * 0.13)
    label(p, cx, cy + h * 0.185, "17,925", 26, QColor(170, 230, 255), align="c")
    p.end()
    return img


def hud(models, w=1920, h=1080, scale=1.2):
    """The three overlay panels where they go over the game."""
    route, server, scan = models
    img = backdrop(w, h)
    m = overlay.MARGIN
    p = QPainter(img)
    ri = overlay.render_image(route, scale)
    si = overlay.render_image(server, scale, width=overlay.SERVER_WIDTH, cls=overlay.ServerPainter)
    ci = overlay.render_image(scan, scale, width=overlay.SCAN_WIDTH, cls=overlay.ScanPainter)
    p.drawImage(w - ri.width() - m, m * 2, ri)
    p.drawImage(m, m * 2, si)
    y = m * 2 + ri.height() + m // 2
    if y + ci.height() + m <= h:
        p.drawImage(w - ci.width() - m, y, ci)
    else:                               # no room past it: the other bottom corner
        p.drawImage(m, h - ci.height() - m, ci)
    p.end()
    return img


def overview(game, page):
    """The two parts and where they are: the HUD over the game on the
    monitor, the Edge's pages on their own screen under it."""
    w, h = 2000, 1790
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor("#0d1117"))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    grey = QColor("#9aa5b1")

    def device(r, src, color):
        p.setPen(QPen(color, 5))
        p.setBrush(QColor("#05070a"))
        p.drawRoundedRect(r.adjusted(-16, -16, 16, 16), 18, 18)
        p.drawImage(r, src)

    def heading(y, n, name, what, color):
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(104, y - 14), 28, 28)
        label(p, 104, y - 1, n, 36, QColor("#0d1117"), align="c")
        label(p, 150, y, name, 42, color)
        nw = p.fontMetrics().horizontalAdvance(name)
        label(p, 150 + nw + 28, y, what, 30, grey, bold=False)

    heading(66, "1", "HUD", "panels over the game, on your monitor · keyboard hotkeys", BLUE)
    device(QRectF(120, 112, 1760, 990), game, BLUE)
    heading(1190, "2", "Xeneon Edge", "its own screen, off if you like · touch buttons", ORANGE)
    device(QRectF(80, 1236, 1840, 517.5), page, ORANGE)
    label(p, 1880, 66, "background: a drawing", 20, QColor("#6e7681"), bold=False, align="r")
    p.end()
    return img


def control_window(qapp, out):
    """The Status, Edge and Hotkeys tabs, home folder paths shortened to ~."""
    from staredge.control import ControlWindow
    a = appmod.App(appmod.parse_args(["--demo", "--display", "window", "--no-uex", "--no-overlay",
                                      "--no-download"]), qapp)
    w = ControlWindow(a)
    w.timer.stop()
    end = time.time() + 1.5
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.02)
    w._refresh()
    for lab in w.findChildren(QLabel):
        lab.setText(lab.text().replace(str(Path.home()), "~"))
    w.st["hotkeys"].setText("listening on 1 keyboard device(s)")      # not whose
    w.show()
    tabs = w.centralWidget()
    assert isinstance(tabs, QTabWidget)
    edgectl.show(a.state.snapshot(), "hud")
    for i, (name, height) in enumerate((("status", 660), ("edge_tab", 400), ("hotkeys", 680))):
        tabs.setCurrentIndex(i)
        w.resize(980, height)
        for _ in range(10):
            qapp.processEvents()
            a.edge.tick()
            w.edge_tab.tick()
            time.sleep(0.05)
        w.grab().save(str(out / f"{name}.png"))
    w._closing = True
    w.close()
    a.shutdown()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default=ROOT / "docs", type=Path)
    ap.add_argument("--no-uex", action="store_true", help="no prices (offline)")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    qapp = QApplication(["staredge-screenshots"])
    schema = Schema(ensure_schema("LIVE"))
    uex = catalog = None
    if not args.no_uex:
        from staredge.fleet import Catalog
        from staredge.uex import UexTrade
        uex, catalog = UexTrade(), Catalog()
        uex.want(["Stanton", "Hurston", "Lorville"])
        end = time.time() + 45
        while time.time() < end and not (uex.sales("mining")[1] and uex.system_runs() and uex.runs()
                                              and catalog.ships):
            time.sleep(0.3)
        if not uex.sales("mining")[1]:
            print("no UEX prices:", uex.error)
    edgectl.extras = demo_extras(fresh=True)
    serverhud.enabled = serverhud.shown = serverhud.route_shown = True
    scanhud.enabled = scanhud.shown = True
    serverhud.set_players({"shard": 412, "server": 58})
    scanhud.current = scan_model(uex)
    players = {"players": {"shard": 412, "server": 58}}
    pages = {"flight": dict(at=21, page="flight"),
             "mining": dict(at=50, page="mining", ship="MISC_Prospector", mode="MINING", screen=ROCK),
             "salvage": dict(at=41, page="salvage", ship="DRAK_Vulture", mode="SALVAGE", screen=WRECK),
             "market": dict(at=2, page="market"), "loadout": dict(at=2, page="loadout"),
             "place": dict(at=2, page="place"), "vitals": dict(at=2, page="vitals"),
             "hud": dict(at=30, page="hud", screen=players)}
    imgs = {}
    for name, kw in pages.items():
        imgs[name] = shot(schema, uex, catalog, **kw)
        imgs[name].scaledToWidth(1920, Qt.SmoothTransformation).save(str(args.out / f"edge_{name}.png"))
    game = hud((route_model(), server_model(), scan_model(uex)))
    game.save(str(args.out / "hud.png"))
    overview(game, imgs["flight"]).save(str(args.out / "overview.png"))
    control_window(qapp, args.out)
    print("\n".join(sorted(str(f) for f in args.out.glob("*.png"))))


if __name__ == "__main__":
    main()
