"""One more Edge page: what the Stream Deck XL's HUD page and fleet keys did.

HUD    touch switches for the panels over the game (server, route, scan), their
       sides, and whose objectives the route panel shows; the server's and your
       PC's numbers; the ship to haul with, which the route panel is planned
       for; what the scan signature in your sights is

The route itself is a panel over the game (overlay.py), not a page here. The
switches run the hotkeys' commands (commands.py), so both do the same.
"""
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPen

from . import edgectl, joinwatch, players, region, scanhud, serverhud
from .edge import (ACCENT, ALERT, DIM, EDGE, H, INFO, MUTED, ON, PANEL, TEXT, W, WARN,
                   draw_bar, elide, fit, money, panel, scroll_text, short_place, text)
from .edge_pages import nothing, title
from .ledfont import led_text

M, GAP = 24, 18
LIT = QColor("#16304d")


def button(p, view, r, label, sub="", lit=False, action=None, color=ACCENT, px=40, sub_color=None):
    """A touch button; without an action it's greyed."""
    panel(p, r, LIT if lit else PANEL, color if lit else EDGE)
    dead = action is None
    cy = r.center().y() - (18 if sub else 0)
    text(p, r.center().x(), cy, label, fit(p, label, px, r.width() - 24, 18),
         DIM if dead else TEXT if lit else MUTED)
    if sub:
        text(p, r.center().x(), cy + 44, elide(p, sub, 24, r.width() - 24), 24,
             DIM if dead else sub_color or (color if lit else MUTED), bold=False)
    if action is not None:
        view.hits.append((QRectF(r), action))


def _do(cid):
    return lambda: edgectl.run_command(cid)


def _title(t):
    from .contractinfo import clean_title
    return clean_title(t)[0] or "Contract"


def _tile(p, r, label, value, color=TEXT, sub=""):
    panel(p, r)
    text(p, r.center().x(), r.top() + 32, label, fit(p, label, 22, r.width() - 20, 12), MUTED)
    text(p, r.center().x(), r.center().y() + 14, value, fit(p, value, 60, r.width() - 24, 24),
         color)
    if sub:
        text(p, r.center().x(), r.bottom() - 24, elide(p, sub, 20, r.width() - 16), 20, MUTED,
             bold=False)


def _level(v, warn, alert, low_bad=False):
    if v is None:
        return DIM
    if low_bad:
        v, warn, alert = -v, -warn, -alert
    return ALERT if v > alert else WARN if v > warn else ON


def _n(v, spec=".0f", unit=""):
    return "—" if v is None else format(v, spec) + unit


def draw_hud(p, view):
    off = not serverhud.enabled
    # the switches
    h1 = 200
    w = (W - 2 * M - 5 * GAP) / 6.4
    x, y = M, M
    scan_off = off or not scanhud.enabled
    for label, on, cid, dead, why in (
            ("SERVER", serverhud.shown, "hud.server", off, "HUD is off"),
            ("ROUTE", serverhud.route_shown, "hud.route", off, "HUD is off"),
            ("SCAN", scanhud.shown, "hud.scan", scan_off, "HUD is off" if off else "needs OCR")):
        button(p, view, QRectF(x, y, w, h1), label,
               why if dead else "on the HUD" if on else "hidden", on and not dead,
               None if dead else _do(cid), ON)
        x += w + GAP
    button(p, view, QRectF(x, y, w, h1), "SWAP SIDES", "HUD is off" if off else
           f"route {serverhud.side()} · server {serverhud.side(server=True)}",
           action=None if off else _do("hud.swap"))
    x += w + GAP
    m = edgectl.route_model()
    cs = m["contracts"] if m else []
    ids = [c[0] for c in cs]
    i = ids.index(serverhud.focus) if serverhud.focus in ids else None
    dead = off or not cs
    box = QRectF(x, y, W - M - x, h1)
    aw = 110
    button(p, view, QRectF(box.left(), y, aw, h1), "◀",
           action=None if dead else _do("hud.objectives_prev"), px=56)
    button(p, view, QRectF(box.right() - aw, y, aw, h1), "▶",
           action=None if dead else _do("hud.objectives_next"), px=56)
    mid = QRectF(box.left() + aw + 8, y, box.width() - 2 * aw - 16, h1)
    panel(p, mid, LIT if i is not None else PANEL, ACCENT if i is not None else EDGE)
    text(p, mid.center().x(), y + 40, "OBJECTIVES" + (f" {i + 1}/{len(cs)}" if i is not None else ""),
         24, MUTED)
    what = "no contracts" if not cs else "ALL" if i is None else _title(cs[i][1])
    text(p, mid.center().x(), y + 105, elide(p, what, 32, mid.width() - 24, True), 32,
         TEXT if cs else DIM)
    if cs and i is None:
        text(p, mid.center().x(), y + 155, f"{len(cs)} contract{'s' if len(cs) != 1 else ''}", 24, MUTED, bold=False)

    # the numbers
    now = serverhud.latest()
    y += h1 + GAP
    h2 = 200
    pl = serverhud.players
    hit = serverhud.hitches_last_minute()
    used, budget = now.get("vram_used_mb"), now.get("vram_budget_mb")
    vram = used / budget * 100 if used is not None and budget else None
    ago = (time.time() - pl["at"]) / 60 if pl else None
    read = "" if pl is None else "now" if ago < 1 else f"{ago:.0f} min ago"
    pcol = DIM if pl is None else MUTED if ago > 15 else ON
    fps, ping, loss, mine = (now.get(k) for k in ("server_fps", "ping_ms", "loss_pct", "fps"))
    where = region.label(now.get("shard"))
    where = ("REGION", where or "–", TEXT if where else DIM, region.place(now.get("shard")) or "")
    j = joinwatch.current.model()
    if j and j["level"] == "error":
        where = ("LAST ERROR", j["title"].split()[-1], WARN, "see SERVER")
    elif j:
        where = ("JOINING", joinwatch.clock(j["secs"]),
                 {"joining": ACCENT, "slow": WARN, "lock": ALERT}[j["level"]],
                 {"joining": "", "slow": "slow", "lock": "see SERVER"}[j["level"]])
    tiles = [("SERVER FPS", _n(fps), _level(fps, 20, 10, True), ""),
             ("PING", _n(ping), _level(ping, 100, 200), "ms"),
             ("PACKET LOSS", _n(loss, ".1f", "%"), _level(loss, 0, 2), ""),
             ("HITCHES", _n(hit if hit is not None else now.get("hitches")),
              _level(hit, 2, 10) if hit is not None else TEXT, "last minute" if hit is not None else "total"),
             where,
             ("SHARD PLAYERS", _n(pl and pl["shard"], "d"), pcol, read),
             ("SERVER PLAYERS", _n(pl and pl["server"], "d"), pcol, read),
             None,                                          # the refresh button
             ("YOUR FPS", _n(mine), _level(mine, 30, 20, True), ""),
             ("GPU", _n(now.get("gpu_ms"), ".1f"), TEXT if now.get("gpu_ms") else DIM, "ms"),
             ("VRAM", _n(vram, ".0f", "%"), _level(vram, 85, 95), "")]
    tw = (W - 2 * M - (len(tiles) - 1) * GAP) / len(tiles)
    for k, t in enumerate(tiles):
        r = QRectF(M + k * (tw + GAP), y, tw, h2)
        if t is not None:
            _tile(p, r, *t)
            continue
        why = players.note() if pl is None or players.busy or players.error else "players"
        button(p, view, r, "REFRESH", why, players.busy,
               None if players.busy or not players.can_read() or not serverhud.connected() else _do("hud.players"),
               sub_color=WARN if players.error else None)

    # the cargo ship and the scan
    y += h2 + GAP
    hw = 800
    _draw_haul(p, view, QRectF(M, y, hw, H - M - y), m)
    _draw_scan(p, QRectF(M + hw + GAP, y, W - 2 * M - hw - GAP, H - M - y))


def _draw_scan(p, r):
    model = scanhud.current
    title(p, r_panel(p, r), "SCAN SIGNATURE", f"prices: {model['system']}" if model and model.get("system") else None)
    if not scanhud.enabled:
        nothing(p, r.adjusted(0, 50, 0, 0), "Needs OCR and the HUD", "both are in StarEdge's options")
        return
    now = model.get("now") if model else None
    if now is None:
        text(p, r.left() + 32, r.top() + 130, "Aim at a signal in scan mode", 34, MUTED, "l")
    else:
        led_text(p, r.left() + 32, r.top() + 130, f"{now['sig']:,}", 60, TEXT)
        best = now["matches"][0] if now["matches"] else None
        x = r.left() + 340
        if best is None:
            mix = (now.get("mix") or [None])[0]
            what = scanhud.mix_text(mix) + " ?" if mix else "Not a known rock"
            text(p, x, r.top() + 112, what, fit(p, what, 44, 660, 26), WARN, "l")
            for k, line in enumerate(scanhud.why(now)[:3]):
                text(p, x, r.top() + 156 + k * 30, elide(p, line, 21, 680), 21, MUTED, "l", bold=False)
        else:
            text(p, x, r.top() + 112, elide(p, f"{best['n']} × {best['name']}", 52, 660, True), 52,
                 ACCENT, "l")
            also = ", ".join(f"{o['n']} × {o['name']}" for o in now["matches"][1:3])
            bits = [best["tier"]] + ([f"with {best['also']}"] if best["also"] else []) + (
                [f"or {also}"] if also else [])
            text(p, x, r.top() + 168, elide(p, " · ".join(bits), 24, 660), 24, MUTED, "l", bold=False)
            if best.get("price"):
                text(p, x, r.top() + 212, elide(p, f"{money(best['price'])} / SCU · {best['where']}", 28, 660),
                     28, ON, "l")
    seen = [e for e in (model.get("seen") or []) if e["matches"]] if model else []
    x = r.left() + 1040
    for k, e in enumerate(seen[:3]):
        yy = r.top() + 104 + k * 50
        b = e["matches"][0]
        text(p, x, yy, f"{e['sig']:,}", 26, MUTED, "l", mono=True)
        text(p, x + 130, yy, elide(p, f"{b['n']} × {b['name']}", 28, 340, True), 28, TEXT, "l")
        if b.get("price"):
            text(p, x + 620, yy, money(b["price"]), 28, ON, "r")


def r_panel(p, r):
    panel(p, r)
    return r


def _striped(p, r, words):
    """A warning on diagonal maroon stripes, as on the route panel."""
    p.save()
    p.setClipRect(r, Qt.IntersectClip)
    p.fillRect(r, QColor("#480a18"))
    p.setPen(QPen(QColor("#70162a"), 16))
    x, h = r.left() - r.height(), r.height()
    while x < r.right() + 30:
        p.drawLine(QPointF(x - 12, r.bottom() + 12), QPointF(x + h + 12, r.top() - 12))
        x += 44
    p.restore()
    text(p, r.center().x(), r.center().y() + 1, words, fit(p, words, 24, r.width() - 24, 14), QColor("#ffffff"))


def _draw_haul(p, view, r, m):
    """The ship to haul with (bigger / smaller / last flown) and its route's totals."""
    ex = edgectl.extras
    prefs = ex.prefs if ex is not None else None
    ship = (prefs.intent or prefs.ship) if prefs is not None else None
    chosen = bool(prefs is not None and prefs.intent)
    title(p, r_panel(p, r), "HAUL WITH", None if ship is None else "chosen" if chosen else "last flown")
    fleet = prefs is not None and bool(prefs.fleet)
    y, h, bw = r.top() + 78, r.height() - 94, 110

    def step(d):
        return (lambda: edgectl.haul_step(prefs, d, view.hold_of)) if fleet else None
    button(p, view, QRectF(r.left() + 16, y, bw, h), "◀", action=step(-1), px=52)
    button(p, view, QRectF(r.right() - 16 - bw, y, bw, h), "▶", action=step(1), px=52)
    mid = QRectF(r.left() + 26 + bw, y, r.width() - 52 - 2 * bw, h)
    if chosen:                               # touch the name: back to the last flown
        panel(p, mid, LIT, ACCENT)
        view.hits.append((mid, lambda: prefs.set_intent(None)))
    cap, route = (m["capacity"], m["route"]) if m else (None, None)
    name = view.ship_name(ship).upper() if ship else "NO SHIP YET"
    cx = mid.center().x()
    text(p, cx, y + 34, elide(p, name, fit(p, name, 42, mid.width() - 30, 28), mid.width() - 30, True),
         fit(p, name, 42, mid.width() - 30, 28), TEXT if ship else DIM)
    line = f"{cap:,} SCU hold" if cap else "hold unknown"
    text(p, cx, y + 76, line if fleet else "pick your cargo fleet in the options", 24,
         ACCENT if cap and fleet else MUTED, bold=False)
    if route and route.alarm:
        _striped(p, QRectF(mid.left(), y + 94, mid.width(), h - 94), route.alarm.short)
    elif route and route.stops:
        n = len(route.stops)
        s = f"{n} stop{'s' if n != 1 else ''} · {route.minutes:.0f} min"
        if route.reward:
            s += f" · {money(route.reward)} aUEC"
        text(p, cx, y + 114, elide(p, s, 24, mid.width() - 30, True), 24, ON)
    else:
        text(p, cx, y + 114, "no contracts to route", 22, DIM, bold=False)
