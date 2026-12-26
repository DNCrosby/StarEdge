"""Mission overlay: your contract route, drawn over the game.

    staredge overlay                  # top right of the game window
    staredge overlay --corner top-left --scale 1.2
    staredge overlay --always         # show even with no active contracts
    staredge overlay --preview out.png [--background shot.png]   # draw once, to a file

StarEdge starts it with the app when the overlay is on in its options.

Shows, over every open contract (plan.plan_route):
- totals: time for the whole route, payout, aUEC per hour, and the hold
  (most cargo aboard at once against the ship's capacity);
- the route as a timeline: where you are (green), the next stop (blue) and
  the rest, with what to DROP (orange) and LOAD (green) at each, the leg's
  distance and flight time, and what's aboard after;
- warnings (a contract that would finish late, split loads, guessed times);
- each contract's payout, the minutes it adds to the route, aUEC per hour
  for those minutes (bar), and its time left.

A second panel, server health (server FPS, ping, packet loss with graphs,
frame times, VRAM), shows while its hotkey has it on; StarEdge writes its
data to a file (serverhud.py), which also carries the hotkeys' route, swap
and objectives settings.

A third, what the scan signature you aim at is (ore or salvage, how many,
what it sells for) and the last few seen, shows in scan, mining and salvage
mode, also from a file StarEdge writes (scanhud.py).

Reads Game.log on its own (contracts, objectives, location, armistice). The
window has no frame, stays above the game, and mouse clicks go through it
(on Linux an X11 override-redirect window, on Windows a topmost layered
one). It follows the game window and hides when the game isn't running or
nothing is active. Everything is drawn semi-transparent so the game shows
through. Over exclusive fullscreen it may not show: use borderless windowed.
"""
import argparse
import os
import signal
import sys
import time

from .contractinfo import clean_title
from .gamelog import LogExtras, LogFollower
from .paths import AutoChannel, game_log
from .plan import just_taken, money
from .starmap import LOCAL_HOP_MIN, gm_text
from . import bigship, joinwatch, region, scanhud, serverhud, whereabouts

CORNERS = ("top-right", "top-left", "bottom-right", "bottom-left")
APP_GONE_S = 20
MARGIN = 24
TOP = MARGIN * 4         # further from the top: the game's own HUD is there
WIDTH = 380
MAX_STOPS = 6
MAX_CONTRACTS = 6

# colours (r, g, b)
BG = (13, 17, 23)
TEXT = (230, 237, 243)
MUTED = (139, 148, 158)
BLUE = (88, 166, 255)
GREEN = (63, 185, 80)
ORANGE = (240, 136, 62)
AMBER = (210, 153, 34)
RED = (248, 81, 73)
GREY = (110, 118, 129)
MAROON, MAROON_LIGHT = (72, 10, 24), (112, 22, 42)      # the striped warning


def build(extras, always=False, focus=None):
    """What the overlay shows (plain data), or None when there's nothing.
    `focus`: a mission id whose objectives get a card (the Objectives hotkeys)."""
    contracts = extras.contract_list()
    if not contracts and not always:
        return None
    ids = [c[0] for c in contracts]
    detail = extras.contract_detail(focus) if focus in ids else None
    return {"world": extras.world(), "where": extras.whereabouts(), "route": extras.route(), "contracts": contracts,
            "capacity": extras.capacity(), "ship": extras.prefs.intent or extras.prefs.ship,
            "focus": focus if detail else None, "focus_detail": detail,
            "focus_n": (ids.index(focus) + 1, len(ids)) if detail else None}


# ---- drawing (Qt imported lazily: the module loads without a display) --------
def _qt():
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen, QPolygonF
    return dict(QPointF=QPointF, QRectF=QRectF, Qt=Qt, QColor=QColor, QFont=QFont,
                QLinearGradient=QLinearGradient, QPolygonF=QPolygonF,
                QFontMetricsF=QFontMetricsF, QPainter=QPainter, QPen=QPen)


class Painter:
    """Draws the model top-down and returns the height used. Run once on a
    scratch image to size the window, then for real."""

    def __init__(self, scale=1.0, opacity=0.72):
        self.k = scale
        self.opacity = opacity
        self.q = _qt()
        self._height = 600 * scale
        self.icon_family = None
        try:
            from PySide6.QtGui import QFontDatabase
            from .platform import find_nerd_font
            fp = find_nerd_font()
            if fp:
                fid = QFontDatabase.addApplicationFont(str(fp))
                fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
                self.icon_family = fams[0] if fams else None
        except Exception:
            self.icon_family = None

    # helpers -------------------------------------------------------------
    def color(self, rgb, a=255):
        c = self.q["QColor"](*rgb[:3])
        c.setAlpha(int(a))
        return c

    def font(self, pt, bold=False, spacing=None):
        f = self.q["QFont"]("Noto Sans")
        f.setPointSizeF(pt * self.k)
        f.setBold(bold)
        if spacing:
            f.setLetterSpacing(self.q["QFont"].AbsoluteSpacing, spacing * self.k)
        return f

    def text(self, p, x, y, s, pt, rgb, bold=False, a=255, right=False, spacing=None):
        """Draw `s` with its top at y; returns its width. `right`: right-align at x."""
        f = self.font(pt, bold, spacing)
        fm = self.q["QFontMetricsF"](f)
        p.setFont(f)
        p.setPen(self.color(rgb, a))
        w = fm.horizontalAdvance(s)
        p.drawText(self.q["QPointF"](x - w if right else x, y + fm.ascent()), s)
        return w

    def elide(self, s, pt, width, bold=False):
        fm = self.q["QFontMetricsF"](self.font(pt, bold))
        return fm.elidedText(s, self.q["Qt"].ElideRight, max(10.0, width))

    def width_of(self, s, pt, bold=False):
        return self.q["QFontMetricsF"](self.font(pt, bold)).horizontalAdvance(s)

    def icon(self, p, x, y, name, pt, rgb, a=255):
        from .icons import glyph
        ch = glyph(name) if self.icon_family else None
        if not ch:
            return 0
        f = self.q["QFont"](self.icon_family)
        f.setPointSizeF(pt * self.k)
        fm = self.q["QFontMetricsF"](f)
        p.setFont(f)
        p.setPen(self.color(rgb, a))
        p.drawText(self.q["QPointF"](x, y + fm.ascent()), ch)
        return fm.horizontalAdvance(ch)

    def rrect(self, p, x, y, w, h, r, fill=None, line=None, lw=1.0):
        QRectF, QPen, Qt = self.q["QRectF"], self.q["QPen"], self.q["Qt"]
        p.setPen(QPen(line, lw * self.k) if line is not None else Qt.NoPen)
        p.setBrush(fill if fill is not None else Qt.NoBrush)
        p.drawRoundedRect(QRectF(x, y, w, h), r * self.k, r * self.k)

    def pill_width(self, label, icon=True):
        return self.width_of(label, 8.6, True) + (13 * self.k if icon and self.icon_family else 0) + 12 * self.k

    def pill(self, p, x, y, label, rgb, icon=None):
        """A tag like [▼ DROP 39 Quartz]; returns its width."""
        k = self.k
        iw = 13 * k if icon and self.icon_family else 0
        w = self.pill_width(label, icon)
        self.rrect(p, x, y, w, 18 * k, 4, fill=self.color(rgb, 48), line=self.color(rgb, 120), lw=0.8)
        if iw:
            self.icon(p, x + 5 * k, y + 2 * k, icon, 8.5, rgb)
        self.text(p, x + 6 * k + iw, y + 2.2 * k, label, 8.6, rgb, bold=True)
        return w

    def bar(self, p, x, y, w, h, frac, rgb, back_a=40):
        self.rrect(p, x, y, w, h, h / 2 / self.k, fill=self.color(TEXT, back_a))
        if frac and frac > 0:
            self.rrect(p, x, y, max(h, w * min(1.0, frac)), h, h / 2 / self.k,
                       fill=self.color(rgb, 220))

    def line(self, p, xa, ya, xb, yb, rgb, a=160, dashed=False):
        pen = self.q["QPen"](self.color(rgb, a), 1.4 * self.k)
        if dashed:
            pen.setStyle(self.q["Qt"].DashLine)
        p.setPen(pen)
        p.drawLine(self.q["QPointF"](xa, ya), self.q["QPointF"](xb, yb))

    def node(self, p, x, y, rgb, filled, ring):
        r = 5 * self.k
        QPointF = self.q["QPointF"]
        if ring:
            p.setPen(self.q["QPen"](self.color(rgb, 90), 3 * self.k))
            p.setBrush(self.q["Qt"].NoBrush)
            p.drawEllipse(QPointF(x, y), r + 2.5 * self.k, r + 2.5 * self.k)
        p.setPen(self.q["QPen"](self.color(rgb), 1.6 * self.k))
        p.setBrush(self.color(rgb) if filled else self.color(BG))
        p.drawEllipse(QPointF(x, y), r, r)

    def wrap(self, s, pt, width, bold=False, max_lines=2):
        """`s` in lines no wider than `width` (the last one elided)."""
        fm = self.q["QFontMetricsF"](self.font(pt, bold))
        lines, cur = [], ""
        for word in s.split():
            test = f"{cur} {word}".strip()
            if fm.horizontalAdvance(test) <= width or not cur:
                cur = test
            else:
                lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
        if len(lines) > max_lines:
            lines = lines[:max_lines - 1] + [" ".join(lines[max_lines - 1:])]
        return [fm.elidedText(t, self.q["Qt"].ElideRight, max(10.0, width)) for t in lines]

    def objectives_card(self, p, m, x0, x1, y):
        """The picked contract (Objectives hotkeys): its title, payout and time left,
        then every objective, done ones ticked, open ones with the planned
        stop that does them."""
        k = self.k
        title, objs = m["focus_detail"]
        i, n = m["focus_n"]
        route = m["route"]
        v = route.values.get(m["focus"])
        where = {}                      # objective id -> (stop number, stop)
        for si, st in enumerate(route.stops):
            for _t, j in st.jobs:
                if j.mission == m["focus"]:
                    where.setdefault(j.objective.id, (si, st))
        nxt = next((s for s in route.stops if not s.here), None)
        name, rep, bp = clean_title(title)
        top = y
        y += 8 * k
        cx0, cx1 = x0 + 10 * k, x1 - 10 * k
        # first pass sizes the card, second draws it over its background
        for draw in (False, True):
            yy = y
            q = p if draw else None
            def t(*a, **kw):
                return self.text(q, *a, **kw) if draw else self.width_of(a[2], a[3], kw.get("bold", False))
            if draw:
                self.rrect(p, x0, top, x1 - x0, h, 7, fill=self.color(BLUE, 22),
                           line=self.color(BLUE, 130), lw=1.0)
                self.rrect(p, x0, top + 8 * k, 3 * k, h - 16 * k, 1.5, fill=self.color(BLUE, 220))
            t(cx0, yy, f"OBJECTIVES · {i}/{n}", 7.3, BLUE, bold=True, spacing=1.0)
            right = cx1
            if v is not None and v.limit_left is not None:
                left = v.limit_left
                rgb = RED if v.late or left < 10 else AMBER if left < 25 else MUTED
                right -= t(right, yy, f"{max(0, left):.0f} min left", 7.3, rgb, right=True) + 8 * k
            if v is not None and v.reward:
                t(right, yy, money(v.reward) + " aUEC", 7.3, GREEN, bold=True, right=True)
            yy += 14 * k
            for line in self.wrap((name or "Contract") + (" [BP]" if bp else ""), 10.5,
                                  cx1 - cx0, True):
                t(cx0, yy, line, 10.5, TEXT, bold=True)
                yy += 17 * k
            yy += 3 * k
            if not objs:
                t(cx0, yy, "no objectives in Game.log yet (check mobiGlas)", 8.2, MUTED)
                yy += 15 * k
            for o in objs:
                done = o.done
                rgb = GREEN if done else TEXT
                if draw:
                    self.icon(p, cx0, yy - 1 * k, "check_circle" if done else "checkbox_blank_circle_outline",
                              9, GREEN if done else BLUE)
                tag = ""
                if not done and o.id in where:
                    si, st = where[o.id]
                    tag = ("HERE" if st.here else "NEXT" if st is nxt else f"#{si + 1}")
                tw = t(cx1, yy, tag, 7.3, BLUE if tag != "HERE" else GREEN, bold=True,
                       right=True) + 6 * k if tag else 0
                text = o.text or "(objective without text)"
                for li, line in enumerate(self.wrap(text, 8.6, cx1 - cx0 - 16 * k - tw)):
                    t(cx0 + 16 * k, yy, line, 8.6, rgb, a=130 if done else 255)
                    yy += 14 * k
                yy += 3 * k
            h = yy - top + 4 * k
        return top + h + 8 * k

    def alarm(self, p, al, x0, x1, y):
        """The contracts can't be run like this: why, on diagonal maroon stripes."""
        k = self.k
        q = self.q
        inner = x1 - x0 - 20 * k
        body = [(t, 8.8, (255, 236, 238)) for r in al.reasons[:3] for t in self.wrap(r, 8.8, inner, True, 3)]
        if al.tip:
            body += [(t, 8.8, (255, 205, 120)) for t in self.wrap(al.tip, 8.8, inner, True, 2)]
        h = 30 * k + len(body) * 15 * k + 5 * k
        from PySide6.QtGui import QPainterPath, QPolygonF
        clip = QPainterPath()
        clip.addRoundedRect(q["QRectF"](x0, y, x1 - x0, h), 7, 7)
        p.save()
        p.setClipPath(clip, q["Qt"].IntersectClip)
        p.fillRect(q["QRectF"](x0, y, x1 - x0, h), self.color(MAROON, 245))
        p.setPen(q["Qt"].NoPen)
        p.setBrush(self.color(MAROON_LIGHT, 245))
        w = 13 * k
        x = x0 - h
        while x < x1:
            P = q["QPointF"]
            p.drawPolygon(QPolygonF([P(x, y + h), P(x + w, y + h), P(x + w + h, y), P(x + h, y)]))
            x += 2 * w
        p.restore()
        self.rrect(p, x0, y, x1 - x0, h, 7, line=self.color(RED, 200), lw=1.2)
        self.icon(p, x0 + 10 * k, y + 7 * k, "alert", 11, (255, 236, 238))
        self.text(p, x0 + 29 * k, y + 8 * k, al.title, 9.6, (255, 255, 255), bold=True, spacing=0.6)
        yy = y + 28 * k
        for t, pt, rgb in body:
            self.text(p, x0 + 10 * k, yy, t, pt, rgb, bold=True)
            yy += 15 * k
        return y + h + 9 * k

    def reminder(self, p, r, x0, x1, y):
        """What to know about the places of a contract (plan.Reminder): amber,
        green when it's good news, red when your ship can't do it."""
        k = self.k
        tone = GREEN if r.ok else RED if r.bad else AMBER
        body = self.wrap(r.text, 8.6, x1 - x0 - 20 * k, False, 4)
        h = 29 * k + len(body) * 15 * k + 4 * k
        self.rrect(p, x0, y, x1 - x0, h, 7, fill=self.color(tone, 46), line=self.color(tone, 200), lw=1.2)
        self.icon(p, x0 + 10 * k, y + 7 * k, "check" if r.ok else "alert", 11, tone)
        self.text(p, x0 + 29 * k, y + 8 * k, r.title, 9.6, tone, bold=True, spacing=0.4)
        yy = y + 27 * k
        for t in body:
            self.text(p, x0 + 10 * k, yy, t, 8.6, TEXT)
            yy += 15 * k
        return y + h + 9 * k

    def next_stop(self, p, m, x0, x1, y):
        """Where to go next and what for, in a box like the totals' tiles. At
        the last stop, that one."""
        k = self.k
        route = m["route"]
        st = next((s for s in route.stops if not s.here), None)
        now = next((s for s in route.stops if s.here), None)
        last = st is None
        st = st or now
        rgb = GREEN if last else BLUE
        jobs = ([(f"DROP {_amount(j)}", ORANGE) for j in st.drops()] + [(f"LOAD {_amount(j)}", GREEN) for j in st.loads()]
                + [(j.summary(), TEXT) for j in st.others()])
        shown = jobs[:2] if len(jobs) > 3 else jobs[:3]
        h = (42 + 14 * len(shown) + (12 if len(jobs) > len(shown) else 0)) * k
        self.rrect(p, x0, y, x1 - x0, h, 6, fill=self.color(TEXT, 14), line=self.color(TEXT, 26), lw=0.6)
        self.rrect(p, x0, y + 8 * k, 3 * k, h - 16 * k, 1.5, fill=self.color(rgb, 200))
        tx, right = x0 + 10 * k, x1 - 10 * k
        # what's left to do here comes first
        if last:
            first = "you're here"
        elif now is not None and now.jobs:
            work = {(True, False): "loading", (False, True): "unloading"}.get(
                (bool(now.loads()), bool(now.drops())), "the jobs")
            first = f"after {work} here"
        else:
            first = ""
        self.text(p, tx, y + 6 * k, "LAST STOP" if last else "NEXT STOP", 6.8, MUTED, spacing=0.6)
        if first:
            self.text(p, right, y + 6 * k, first, 7.2, GREEN, right=True)
        far = ("" if last else f"{st.leg_min:.0f} min" if st.leg_min else "")
        fw = self.text(p, right, y + 19 * k, far, 11, rgb, bold=True, right=True) if far else 0
        self.text(p, tx, y + 17 * k, self.elide(bigship.short(st.place), 13, right - tx - fw - 8 * k, True), 13, TEXT,
                  bold=True)
        yy = y + 38 * k
        nodock = route.big and route.big[1] and st.dock is False and (st.drops() or st.loads())
        note = f"{route.big[0]}: no dock" if nodock else ""
        for i, (what, col) in enumerate(shown):
            nw = self.text(p, right, yy, note, 7.5, RED, bold=True, right=True) if note and not i else 0
            self.text(p, tx, yy, self.elide(what, 8.6, right - tx - nw - 8 * k, True), 8.6, col, bold=True)
            yy += 14 * k
        if len(jobs) > len(shown):
            self.text(p, tx, yy, f"+{len(jobs) - len(shown)} more", 7.2, MUTED)
        return y + h + 6 * k

    # the panel -------------------------------------------------------------
    def paint(self, p, m, width):
        k = self.k
        pad = 14 * k
        x0, x1 = pad, width - pad
        inner = x1 - x0
        p.setRenderHint(self.q["QPainter"].Antialiasing, True)
        p.setRenderHint(self.q["QPainter"].TextAntialiasing, True)
        # background: translucent, with a tinted header band
        self.rrect(p, 0.5, 0.5, width - 1, self._height - 1, 10,
                   fill=self.color(BG, 255 * self.opacity), line=self.color(BLUE, 90))
        self.rrect(p, 1, 1, width - 2, 34 * k, 9, fill=self.color(BLUE, 34))
        y = pad - 2 * k

        world, route = m["world"], m["route"]
        # header: title + where you are
        self.icon(p, x0, y - 1 * k, "map_marker_path", 11, BLUE)
        self.text(p, x0 + 18 * k, y + 1 * k, "CONTRACT ROUTE", 8.5, BLUE, bold=True, spacing=1.2)
        right = x1
        if world.get("armistice"):
            right -= self.text(p, right, y + 2 * k, "ARMISTICE", 7.5, GREEN, bold=True, right=True) + 8 * k
        where = m.get("where")
        here = whereabouts.label(where) or world.get("location")
        if here:
            self.text(p, right, y + 1 * k, self.elide(here, 8.5, right - x0 - 140 * k), 8.5, TEXT,
                      right=True)
        y += 30 * k

        if not m["contracts"]:
            self.text(p, x0, y, "no active contracts", 9.5, MUTED)
            return y + 22 * k + pad
        focus = m.get("focus")
        if focus:
            y = self.objectives_card(p, m, x0, x1, y)

        if route.alarm:
            y = self.alarm(p, route.alarm, x0, x1, y)

        for r in (r for r in route.reminders if r.keep):
            y = self.reminder(p, r, x0, x1, y)

        # totals tiles
        rate = route.per_hour()
        tiles = [(f"{route.minutes:.0f} min" if route.stops else "—", "ROUTE TIME", TEXT),
                 (money(route.reward) if route.reward else "?", "PAYOUT aUEC",
                  GREEN if route.reward else MUTED),
                 (money(rate) if rate else "?", "aUEC / HOUR", BLUE if rate else MUTED)]
        gap = 6 * k
        tw = (inner - 2 * gap) / 3
        for i, (val, label, rgb) in enumerate(tiles):
            tx = x0 + i * (tw + gap)
            self.rrect(p, tx, y, tw, 42 * k, 6, fill=self.color(TEXT, 14), line=self.color(TEXT, 26), lw=0.6)
            self.rrect(p, tx, y + 8 * k, 3 * k, 26 * k, 1.5, fill=self.color(rgb, 200))
            self.text(p, tx + 10 * k, y + 4 * k, val, 13, rgb, bold=True)
            self.text(p, tx + 10 * k, y + 26 * k, label, 6.8, MUTED, spacing=0.6)
        y += 48 * k
        if route.stops:
            y = self.next_stop(p, m, x0, x1, y)
        if route.unpriced and route.reward:
            n = route.unpriced
            self.text(p, x0, y, f"+ {n} contract{'s' if n > 1 else ''} without a known payout", 7.2, MUTED)
            y += 13 * k

        # hold gauge
        cap = m["capacity"]
        if cap:
            y += 2 * k
            peak = route.peak_load
            frac = peak / cap
            self.icon(p, x0, y - 2 * k, "package_variant_closed", 10, MUTED)
            self.text(p, x0 + 17 * k, y, "HOLD", 7.5, MUTED, bold=True, spacing=0.8)
            label = f"peak {peak} / {cap} SCU"
            lw = self.text(p, x1, y, label, 7.5, TEXT, right=True)
            bx = x0 + 52 * k
            self.bar(p, bx, y + 4 * k, x1 - bx - lw - 10 * k, 6 * k, frac,
                     AMBER if frac >= 0.999 else BLUE)
            y += 20 * k

        # route timeline
        stops = route.stops
        if stops:
            y += 4 * k
            nx = x0 + 7 * k                    # timeline x
            tx = x0 + 22 * k                   # text x
            nxt = next((s for s in stops if not s.here), None)
            shown = stops[:MAX_STOPS]
            for i, st in enumerate(shown):
                if not st.here:
                    # the leg flown to this stop
                    how = (f"jump to {st.jump}" if st.jump else gm_text(st.leg_gm) if st.leg_gm
                           else "nearby" if st.leg_min <= LOCAL_HOP_MIN else "quantum")
                    leg = f"{how} · {st.leg_min:.0f} min" if st.leg_min else ""
                    if st.trip > 1:
                        leg = f"back for trip {st.trip}" + (f" · {leg}" if leg else "")
                    if leg:
                        if i == 0:
                            self.line(p, nx, y + 2 * k, nx, y + 14 * k, GREY, dashed=True)
                        self.text(p, tx, y, "▸ " + leg, 7.2, MUTED)
                        y += 15 * k
                top = y
                mine = not focus or any(j.mission == focus for _t, j in st.jobs)
                rgb = GREEN if st.here else BLUE if st is nxt else GREY
                tag = "HERE" if st.here else "NEXT" if st is nxt else f"#{i + 1}"
                going = None if st.here or st is not nxt else whereabouts.tag(where, st.place)
                eta = tag if st.here else going or f"{tag} · {st.eta_min:.0f} min"
                ew = self.text(p, x1, y + 2 * k, eta, 7.5, rgb, bold=True, right=True)
                self.text(p, tx, y, self.elide(st.place, 10.5, x1 - tx - ew - 8 * k, True), 10.5,
                          TEXT if (st.here or st is nxt) else (200, 205, 212), bold=True,
                          a=255 if mine else 110)
                y += 19 * k
                px = tx
                def tint(j, rgb):          # other contracts' jobs greyed while one is picked
                    return rgb if not focus or j.mission == focus else GREY
                tags = ([(f"DROP {_amount(j)}", tint(j, ORANGE), "arrow_down_bold") for j in st.drops()]
                        + [(f"LOAD {_amount(j)}", tint(j, GREEN), "arrow_up_bold") for j in st.loads()]
                        + [(self.elide(j.summary(), 8.6, x1 - tx - 20 * k, True), tint(j, BLUE), None)
                           for j in st.others()])
                for lab, col, ic in tags:
                    if px + self.pill_width(lab, ic) > x1 and px > tx:
                        px, y = tx, y + 21 * k
                    px += self.pill(p, px, y, lab, col, ic) + 5 * k
                y += 21 * k
                cargo = bool(st.drops() or st.loads())
                if route.big and cargo:            # can a Hull C load here
                    word, tone = {True: ("dock", GREEN), False: ("no loading dock", RED)}.get(
                        st.dock, ("dock unknown", AMBER))
                    self.text(p, x1, y - 1 * k, f"{route.big[0]}: {word}", 7, tone, bold=st.dock is not True,
                              right=True)
                    if not cap or st.load_after is None:
                        y += 13 * k
                if cap and st.load_after is not None and cargo:
                    aw = self.text(p, tx, y - 1 * k, f"{st.load_after} SCU aboard after", 7, MUTED)
                    self.bar(p, tx + aw + 8 * k, y + 3 * k, 60 * k, 4 * k, st.load_after / cap, BLUE, 30)
                    y += 13 * k
                y += 3 * k
                # the line on to the next stop, then this stop's node over it
                if i < len(shown) - 1:
                    self.line(p, nx, top + 12 * k, nx, y + 16 * k, GREEN if st.here else GREY,
                              dashed=not st.here and st is not nxt)
                self.node(p, nx, top + 7 * k, rgb, filled=st.here or st is nxt, ring=st is nxt)
            if len(stops) > MAX_STOPS:
                self.text(p, tx, y, f"+{len(stops) - MAX_STOPS} more stops", 7.5, MUTED)
                y += 14 * k
        else:
            self.text(p, x0, y, "no stops with a place yet", 8.5, MUTED)
            y += 16 * k

        # warnings
        if route.warnings:
            y += 2 * k
            for level, text in route.warnings[:4]:
                rgb = AMBER if level == "caution" else MUTED
                self.icon(p, x0, y - 1 * k, "alert" if level == "caution" else "information_outline", 9, rgb)
                self.text(p, x0 + 16 * k, y, self.elide(text, 8, inner - 16 * k), 8, rgb)
                y += 15 * k

        # contracts and what they're worth
        values = route.values
        if values:
            y += 5 * k
            self.line(p, x0, y, x1, y, GREY, a=90)
            y += 7 * k
            self.text(p, x0, y, "CONTRACTS", 7.5, MUTED, bold=True, spacing=1.0)
            y += 15 * k
            rates = [v.per_hour() for v in values.values() if v.per_hour()]
            best = max(rates) if rates else None
            for v in list(values.values())[:MAX_CONTRACTS]:
                title, rep, bp = clean_title(v.title)
                pay = money(v.reward) if v.reward else "?"
                pw = self.text(p, x1, y, pay, 9.5, GREEN if v.reward else MUTED, bold=True, right=True)
                self.text(p, x0, y, self.elide((title or "Contract") + (" [BP]" if bp else ""), 9,
                                               inner - pw - 10 * k), 9, TEXT)
                y += 16 * k
                bits = []
                if v.on_the_way:
                    bits.append("on the way")
                elif v.added_min:
                    bits.append(f"+{v.added_min:.0f} min")
                if v.per_hour():
                    bits.append(f"{money(v.per_hour())}/h")
                if rep:
                    bits.append(f"{rep} rep")
                iw = self.text(p, x0, y, " · ".join(bits), 7.3, MUTED) if bits else 0
                lw = 0
                if v.limit_left is not None:
                    left = v.limit_left
                    rgb = RED if v.late or left < 10 else AMBER if left < 25 else MUTED
                    lw = self.text(p, x1, y, f"{max(0, left):.0f} min left" + (" · LATE" if v.late else ""),
                                   7.3, rgb, bold=v.late, right=True)
                if best and v.per_hour():
                    bx = x0 + iw + 8 * k
                    bw = min(90 * k, x1 - bx - lw - 10 * k)
                    frac = v.per_hour() / best
                    if bw > 20 * k:
                        self.bar(p, bx, y + 4 * k, bw, 4 * k, frac,
                                 GREEN if frac > 0.66 else AMBER if frac > 0.33 else RED, 30)
                y += 16 * k
            if len(values) > MAX_CONTRACTS:
                self.text(p, x0, y, f"+{len(values) - MAX_CONTRACTS} more", 7.5, MUTED)
                y += 13 * k
        # footer
        y += 3 * k
        n = len(m["contracts"])
        foot = [f"{n} contract{'s' if n != 1 else ''}"]
        if cap:
            foot.append(f"{cap} SCU hold")
        foot.append("Game.log · wiki · times approx.")
        self.text(p, x0, y, " · ".join(foot), 6.8, GREY)
        y += 12 * k
        return y + pad - 4 * k


class ReminderPainter(Painter):
    """Only the reminders ({"reminders": [plan.Reminder]}), for a contract just
    taken while the route panel is off."""

    def paint(self, p, m, width):
        k = self.k
        pad = 9 * k
        p.setRenderHint(self.q["QPainter"].Antialiasing, True)
        p.setRenderHint(self.q["QPainter"].TextAntialiasing, True)
        self.rrect(p, 0.5, 0.5, width - 1, self._height - 1, 10,
                   fill=self.color(BG, 255 * self.opacity), line=self.color(GREY, 90))
        y = pad
        for r in m["reminders"]:
            y = self.reminder(p, r, pad, width - pad, y)
        return y


SERVER_WIDTH = 320


def _level(v, good, bad, higher_is_better=True):
    """GREEN / AMBER / RED for a value against two limits (MUTED: no value)."""
    if v is None:
        return MUTED
    if higher_is_better:
        return GREEN if v >= good else AMBER if v >= bad else RED
    return GREEN if v <= good else AMBER if v <= bad else RED


def server_fps_color(v):
    return _level(v, 20, 10)


def ping_color(v):
    return _level(v, 100, 200, higher_is_better=False)


def loss_color(v):
    return _level(v, 0.0, 2.0, higher_is_better=False)


def _num(v, fmt="{:.0f}"):
    return "—" if v is None else fmt.format(v)


class ServerPainter(Painter):
    """The server health panel (serverhud.py's file): server FPS, ping and
    packet loss with the last few minutes as graphs, then server frame
    times, hitches, the client's frame times, VRAM and bandwidth."""

    def spark(self, p, x, y, w, h, values, color, floor=0.0, ceil=None, limit=None, levels=()):
        """A line graph of `values` (None: gaps), newest at the right. Each
        stretch has the colour its values had (`color`: value -> colour, which
        changes at `levels`), fading out below the line."""
        QPointF = self.q["QPointF"]
        self.rrect(p, x, y, w, h, 4, fill=self.color(TEXT, 10))
        vals = [v for v in values if v is not None]
        if len(vals) < 2:
            return
        top = max(ceil or 0, max(vals) * 1.1, (limit or 0) * 1.2) or 1.0
        n = max(len(values), 2)

        def pt(i, v):
            return QPointF(x + w * i / (n - 1), y + h - h * (min(v, top) - floor) / (top - floor))
        runs = []                        # [colour, points]: split where a level is crossed
        for i in range(1, len(values)):
            a, b = values[i - 1], values[i]
            if a is None or b is None:
                continue
            cuts = sorted((lv - a) / (b - a) for lv in levels if min(a, b) < lv < max(a, b))
            for t0, t1 in zip([0.0, *cuts], [*cuts, 1.0]):
                # a stretch that ends at a level belongs to the side it's on
                rgb = color(a + (b - a) * (t0 + t1) / 2)
                p0, p1 = (pt(i - 1 + t, a + (b - a) * t) for t in (t0, t1))
                if runs and runs[-1][0] == rgb and runs[-1][1][-1] == p0:
                    runs[-1][1].append(p1)
                else:
                    runs.append([rgb, [p0, p1]])
        QPolygonF, QLinearGradient = self.q["QPolygonF"], self.q["QLinearGradient"]
        base = y + h
        p.save()
        p.setRenderHint(self.q["QPainter"].Antialiasing, False)
        p.setPen(self.q["Qt"].NoPen)
        for rgb, pts in runs:
            fade = QLinearGradient(0, min(q.y() for q in pts), 0, base)
            fade.setColorAt(0, self.color(rgb, 105))
            fade.setColorAt(1, self.color(rgb, 0))
            p.setBrush(fade)
            p.drawPolygon(QPolygonF([QPointF(pts[0].x(), base), *pts, QPointF(pts[-1].x(), base)]))
        p.restore()
        if limit is not None:
            ly = y + h - h * (limit - floor) / (top - floor)
            self.line(p, x, ly, x + w, ly, AMBER, a=90, dashed=True)
        p.setBrush(self.q["Qt"].NoBrush)
        for rgb, pts in runs:
            p.setPen(self.q["QPen"](self.color(rgb, 235), 1.6 * self.k))
            p.drawPolyline(QPolygonF(pts))

    def join(self, p, j, x0, x1, y):
        """A join under way, or why it failed (joinwatch.py), and what helps."""
        k, inner = self.k, x1 - x0
        rgb = {"joining": BLUE, "lock": RED}.get(j["level"], AMBER)
        if j["level"] != "error":
            self.text(p, x1, y, joinwatch.clock(j["secs"]), 13, rgb, bold=True, right=True)
        self.text(p, x0, y + 1 * k, j["title"], 11, rgb, bold=True)
        y += 21 * k
        for line in self.wrap(j["detail"], 8.2, inner):
            self.text(p, x0, y, line, 8.2, TEXT)
            y += 15 * k
        if j.get("progress") is not None:
            y += 3 * k
            self.rrect(p, x0, y, inner, 6 * k, 3, fill=self.color(rgb, 45))
            if j["progress"] > 0:
                self.rrect(p, x0, y, max(6 * k, inner * j["progress"]), 6 * k, 3, fill=self.color(rgb))
            y += 13 * k
        if j["shard"]:
            d = dict(region.details(j["shard"]))
            where = " · ".join(filter(None, (d.get("region"), d.get("shard") and f"shard {d['shard']}")))
            self.text(p, x0, y, self.elide(where, 8.0, inner), 8.0, MUTED)
            y += 16 * k
        many = len(j["steps"]) > 1
        dx = 15 * k if many else 0
        for n, step in enumerate(j["steps"], 1):
            y += 3 * k
            if many:
                self.text(p, x0, y, f"{n}.", 8.2, rgb, bold=True)
            for line in self.wrap(step, 8.2, inner - dx, max_lines=5):
                self.text(p, x0 + dx, y, line, 8.2, TEXT)
                y += 14 * k
        return y + 6 * k

    def row(self, p, x0, x1, y, label, value, rgb=TEXT):
        self.text(p, x0, y, label, 7.6, MUTED, bold=True, spacing=0.6)
        self.text(p, x1, y, value, 8.4, rgb, right=True)

    def paint(self, p, m, width):
        k = self.k
        pad = 14 * k
        x0, x1 = pad, width - pad
        inner = x1 - x0
        p.setRenderHint(self.q["QPainter"].Antialiasing, True)
        p.setRenderHint(self.q["QPainter"].TextAntialiasing, True)
        now, hist = m.get("now") or {}, m.get("hist") or {}
        sfps, ping, loss = now.get("server_fps"), now.get("ping_ms"), now.get("loss_pct")
        worst = max((c for c in (server_fps_color(sfps), ping_color(ping), loss_color(loss))
                     if c != MUTED), key=(GREEN, AMBER, RED).index, default=BLUE)
        self.rrect(p, 0.5, 0.5, width - 1, self._height - 1, 10,
                   fill=self.color(BG, 255 * self.opacity), line=self.color(worst, 110))
        self.rrect(p, 1, 1, width - 2, 34 * k, 9, fill=self.color(BLUE, 34))
        y = pad - 2 * k
        self.icon(p, x0, y - 1 * k, "server", 11, BLUE)
        self.text(p, x0 + 18 * k, y + 1 * k, "SERVER HEALTH", 8.5, BLUE, bold=True, spacing=1.2)
        if now.get("shard"):
            where = region.label(now["shard"])
            if where:
                self.pill(p, x1 - self.pill_width(where, False), y - 1 * k, where, BLUE)
        y += 30 * k

        if m.get("join"):
            y = self.join(p, m["join"], x0, x1, y)
            if sfps is None:
                return y + pad - 8 * k

        if not m.get("connected", sfps is not None):
            self.text(p, x0, y, "not on a server", 8.5, MUTED)
            return y + 18 * k + pad - 4 * k

        # the three that matter, then the player counts: tiles
        pl = m.get("players")
        if pl:
            ago = max(0, (m.get("at") or time.time()) - pl["at"]) / 60
            rgb = MUTED if ago > 15 else GREEN
            prow = [(str(pl["shard"]), "SHARD PLAYERS", rgb),
                    (str(pl["server"]), "SERVER PLAYERS", rgb),
                    ("now" if ago < 1 else f"{ago:.0f} min" if ago < 60 else f"{ago / 60:.0f} h",
                     "READ", rgb)]
        else:
            prow = [("–", "SHARD PLAYERS", MUTED), ("–", "SERVER PLAYERS", MUTED),
                    ("–", "READ", MUTED)]
        rows = ([(_num(sfps), "SERVER FPS", server_fps_color(sfps)),
                 (_num(ping), "PING ms", ping_color(ping)),
                 (_num(loss, "{:.1f}%"), "PACKET LOSS", loss_color(loss))], prow)
        gap = 6 * k
        tw = (inner - 2 * gap) / 3
        for tiles in rows:
            for i, (val, label, rgb) in enumerate(tiles):
                tx = x0 + i * (tw + gap)
                self.rrect(p, tx, y, tw, 42 * k, 6, fill=self.color(TEXT, 14),
                           line=self.color(TEXT, 26), lw=0.6)
                self.rrect(p, tx, y + 8 * k, 3 * k, 26 * k, 1.5, fill=self.color(rgb, 200))
                big = len(val) <= 7
                self.text(p, tx + 10 * k, y + (4 if big else 9) * k,
                          val if big else self.elide(val, 8.0, tw - 14 * k),
                          13 if big else 8.0, rgb, bold=True)
                self.text(p, tx + 10 * k, y + 26 * k, label, 6.8, MUTED, spacing=0.6)
            y += 48 * k
        if m.get("players_hint"):
            for line in self.wrap(m["players_hint"], 7.8, inner, max_lines=5):
                self.text(p, x0, y, line, 7.8, MUTED)
                y += 13 * k
            y += 3 * k
        y += 2 * k

        # the last few minutes
        mins = max(1, round(len(hist.get("server_fps") or []) / 60))
        for key, label, color, limit, levels in (
                ("server_fps", "SERVER FPS", server_fps_color, 10, (10, 20)),
                ("ping_ms", "PING", ping_color, 200, (100, 200))):
            vals = hist.get(key) or []
            self.text(p, x0, y, label, 7.0, MUTED, bold=True, spacing=0.6)
            got = [v for v in vals if v is not None]
            if got:
                self.text(p, x1, y, f"{min(got):.0f}–{max(got):.0f} · last {mins} min", 7.0, MUTED,
                          right=True)
            y += 13 * k
            self.spark(p, x0, y, inner, 30 * k, vals, color, limit=limit, levels=levels)
            y += 36 * k

        # details
        smin, smax = now.get("server_min_ms"), now.get("server_max_ms")
        if smin is not None or smax is not None:
            self.row(p, x0, x1, y, "SERVER FRAME",
                     f"{_num(smin, '{:.0f}')}–{_num(smax, '{:.0f}')} ms",
                     AMBER if (smax or 0) > 200 else TEXT)
            y += 15 * k
        if now.get("hitches") is not None:
            h1 = m.get("hitches_1m")
            self.row(p, x0, x1, y, "HITCHES",
                     (f"{h1} in the last minute · " if h1 is not None else "")
                     + f"{now['hitches']} total", AMBER if h1 else TEXT)
            y += 15 * k
        fps, fms, gpu = now.get("fps"), now.get("frame_ms"), now.get("gpu_ms")
        if fps is not None:
            client = f"{fps:.0f} fps"
            if fms:
                client += f" · {fms:.1f} ms"
            if gpu:
                client += f" · GPU {gpu:.1f} ms"
            self.row(p, x0, x1, y, "YOUR PC", client, AMBER if fps < 30 else TEXT)
            y += 15 * k
        mt, rt = now.get("main_ms"), now.get("render_ms")
        if mt or rt:
            self.row(p, x0, x1, y, "THREADS", f"main {_num(mt, '{:.1f}')} · render {_num(rt, '{:.1f}')} ms")
            y += 15 * k
        used, budget = now.get("vram_used_mb"), now.get("vram_budget_mb")
        if used and budget:
            frac = used / budget
            self.text(p, x0, y, "VRAM", 7.6, MUTED, bold=True, spacing=0.6)
            self.text(p, x1, y, f"{used / 1024:.1f} / {budget / 1024:.1f} GB", 8.4,
                      AMBER if frac > 0.9 else TEXT, right=True)
            y += 15 * k
            self.bar(p, x0, y, inner, 5 * k, frac, AMBER if frac > 0.9 else BLUE)
            y += 11 * k
        bin_, bout = now.get("in_bps"), now.get("out_bps")
        if bin_ or bout:
            self.row(p, x0, x1, y, "NETWORK",
                     f"in {(bin_ or 0) / 1000:.0f} - out {(bout or 0) / 1000:.0f} kbit/s")
            y += 15 * k
        for what, value in region.details(now.get("shard")):       # which server this is
            label, rgb = {"region": ("REGION", BLUE), "release": ("RELEASE", GREEN),
                          "build": ("GAME BUILD", PURPLE), "shard": ("SHARD", ORANGE)}[what]
            if what == "release" and value != "Live Release":
                rgb = AMBER
            self.row(p, x0, x1, y, label, self.elide(value, 8.4, inner - 90 * k), rgb)
            y += 15 * k
        return y + pad - 6 * k


SCAN_WIDTH = 340
PURPLE = (188, 140, 255)
TIERS = {"Legendary": ORANGE, "Epic": PURPLE, "Rare": BLUE, "Uncommon": GREEN,
         "Common": MUTED, "Salvage": AMBER, "Ground": GREEN}


class ScanPainter(Painter):
    """What the scan signature in your sights is (scanhud.py's file): the
    likeliest match big, other things it could be under it, then the last few
    signatures seen with what they sell for."""

    def paint(self, p, m, width):
        k = self.k
        pad = 14 * k
        x0, x1 = pad, width - pad
        inner = x1 - x0
        p.setRenderHint(self.q["QPainter"].Antialiasing, True)
        p.setRenderHint(self.q["QPainter"].TextAntialiasing, True)
        now = m.get("now")
        best = now["matches"][0] if now and now["matches"] else None
        rgb = TIERS.get(best["tier"], BLUE) if best else BLUE
        self.rrect(p, 0.5, 0.5, width - 1, self._height - 1, 10,
                   fill=self.color(BG, 255 * self.opacity), line=self.color(rgb, 110))
        self.rrect(p, 1, 1, width - 2, 34 * k, 9, fill=self.color(BLUE, 34))
        y = pad - 2 * k
        self.icon(p, x0, y - 1 * k, "radar", 11, BLUE)
        self.text(p, x0 + 18 * k, y + 1 * k, "SCAN", 8.5, BLUE, bold=True, spacing=1.2)
        if m.get("system"):
            self.text(p, x1, y + 1 * k, f"prices: {m['system']}", 8.0, MUTED, right=True)
        y += 30 * k

        if now is None:
            self.text(p, x0, y, "aim at a signal in scan mode", 8.5, MUTED)
            y += 18 * k
        else:
            y = self.current(p, m, now, best, rgb, x0, x1, y)

        seen = m.get("seen") or []
        if seen:
            y += 3 * k
            self.line(p, x0, y, x1, y, GREY, a=90)
            y += 7 * k
            self.text(p, x0, y, "SEEN", 7.5, MUTED, bold=True, spacing=1.0)
            y += 15 * k
            for e in seen:
                b = e["matches"][0]
                pay = money(b["price"]) if b.get("price") else ""
                pw = self.text(p, x1, y, pay, 8.6, GREEN, bold=True, right=True) if pay else 0
                self.text(p, x0, y, f"{e['sig']:,}", 8.6, MUTED)
                more = " ?" if len({o["kind"] for o in e["matches"]}) > 1 else ""
                self.text(p, x0 + 52 * k, y,
                          self.elide(f"{b['n']} × {b['name']}{more}", 8.6,
                                     inner - 52 * k - pw - 8 * k, True),
                          8.6, TIERS.get(b["tier"], TEXT), bold=True)
                y += 16 * k
        return y + pad - 6 * k

    def current(self, p, m, now, best, rgb, x0, x1, y):
        """The signature in your sights; returns the new y."""
        k = self.k
        inner = x1 - x0
        sw = self.text(p, x1, y + 3 * k, f"{now['sig']:,}", 12, TEXT, bold=True, right=True)
        if best is None:
            mix = (now.get("mix") or [None])[0]
            if mix is None:
                self.text(p, x0, y + 4 * k, "not a known rock", 10.5, AMBER, bold=True)
                y += 24 * k
            else:                                  # a guess: amber, with a question mark
                self.pill(p, x0, y + 1 * k, "MIXED CLUSTER?", AMBER)
                y += 25 * k
                for line in self.wrap(scanhud.mix_text(mix) + " ?", 12, inner, True):
                    self.text(p, x0, y, line, 12, AMBER, bold=True)
                    y += 20 * k
                pay = [f"{g['name']} {money(g['price'])}" for g in mix["parts"] if g.get("price")]
                if pay:
                    self.text(p, x0, y, self.elide(" · ".join(pay) + " / SCU", 8.6, inner, True), 8.6,
                              GREEN, bold=True)
                    y += 16 * k
            for part in scanhud.why(now):
                for line in self.wrap(part, 8.0, inner, max_lines=3):
                    self.text(p, x0, y, line, 8.0, MUTED)
                    y += 14 * k
            return y + 2 * k
        name = f"{best['n']} × {best['name']}"
        size = 15 if self.width_of(name, 15, True) <= inner - sw - 10 * k else 11
        self.text(p, x0, y + (0 if size == 15 else 3) * k,
                  self.elide(name, size, inner - sw - 10 * k, True), size, rgb, bold=True)
        y += 27 * k
        x = x0 + self.pill(p, x0, y, best["tier"].upper(), rgb) + 8 * k
        if best["also"]:
            self.text(p, x, y + 2.5 * k, self.elide(f"with {best['also']}", 8.0, x1 - x), 8.0, MUTED)
        y += 25 * k
        if best["kind"] == "ore" and m.get("prices"):
            if best.get("price"):
                w = self.text(p, x0, y, f"{money(best['price'])} / SCU", 9.5, GREEN, bold=True)
                where = f"refined · {best['where']}"
                self.text(p, x1, y + 1 * k, self.elide(where, 8.0, inner - w - 10 * k), 8.0,
                          MUTED, right=True)
            else:
                self.text(p, x0, y, "no price known" + (f" in {m['system']}" if m.get("system")
                                                         else ": system unknown"), 8.0, MUTED)
            y += 18 * k
        if best["kind"] == "salvage":
            for g in m.get("salvage") or []:
                w = self.text(p, x0, y, g["code"], 8.6, TEXT, bold=True)
                w = 46 * k + self.text(p, x0 + 46 * k, y, money(g["price"]), 8.6, GREEN, bold=True)
                self.text(p, x1, y, self.elide(g["where"], 8.0, inner - w - 10 * k), 8.0, MUTED,
                          right=True)
                y += 16 * k
        others = now["matches"][1:]
        if others:
            for line in self.wrap("or " + ", ".join(f"{o['n']} × {o['name']}" for o in others),
                                  8.0, inner):
                self.text(p, x0, y, line, 8.0, MUTED)
                y += 14 * k
            y += 2 * k
        return y


def _amount(j):
    if j.scu is None:
        return j.cargo or ""
    part = f"/{j.of}" if j.of and j.of != j.scu else ""
    return f"{j.scu}{part} {j.cargo}"


def _measure(painter, model, w):
    from PySide6.QtGui import QImage, QPainter
    scratch = QImage(w, 3000, QImage.Format_ARGB32_Premultiplied)
    pp = QPainter(scratch)
    painter._height = 3000
    h = int(painter.paint(pp, model, w))
    pp.end()
    painter._height = h
    return h


def spot(rect, size, corner, moved=(0, 0)):
    """(x, y) of a panel of `size` in a corner of the game window `rect`, moved
    by (out, up) px: out is away from the middle on both sides, minus is
    towards it. It stays in the window and on its own half."""
    x, y, w, h = rect
    pw, ph = size
    out, up = moved
    side = max(0, min(MARGIN - out, w // 2 - pw))          # px from its side of the window
    py = (TOP if corner.startswith("top") else h - ph - MARGIN) - up
    return (x + side if corner.endswith("left") else x + w - pw - side,
            y + max(0, min(py, h - ph)))


def scan_spot(rect, size, corner, moved=(0, 0), route=None, server=None):
    """(x, y) of the scan panel: in the route's corner, or next to the route
    panel when that's up. `route`, `server`: those panels' (x, y, w, h), or None.
    The first place that's free and in the window."""
    x, y, w, h = rect
    pw, ph = size
    gap = MARGIN // 2
    top = corner.startswith("top")
    other = ("bottom" if top else "top") + "-" + _across(corner).split("-")[1]

    def beside(box, c):
        """Under and over (a bottom corner: over and under) a panel."""
        px = spot(rect, size, c, moved)[0]
        ys = [box[1] + box[3] + gap, box[1] - ph - gap]
        return [(px, py) for py in (ys if top else ys[::-1])]

    def free(p):
        return y <= p[1] <= y + h - ph and not any(
            b and p[0] < b[0] + b[2] and b[0] < p[0] + pw and p[1] < b[1] + b[3] and b[1] < p[1] + ph
            for b in (route, server))
    places = (beside(route, corner) if route else [spot(rect, size, corner, moved)])
    places.append(spot(rect, size, other, moved))
    if server:
        places += beside(server, _across(corner))
    places.append(spot(rect, size, _across(other), moved))
    return next((p for p in places if free(p)), spot(rect, size, other, moved))


def render_image(model, scale=1.0, opacity=0.72, width=WIDTH, cls=None):
    """QImage of the panel (for --preview and tests). Needs a QGuiApplication.
    `cls`: ServerPainter for the server panel."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    painter = (cls or Painter)(scale, opacity)
    w = int(width * scale)
    h = _measure(painter, model, w)
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    pp = QPainter(img)
    painter.paint(pp, model, w)
    pp.end()
    return img


def window_rect(win):
    """(x, y, w, h) of the game window on the screen, or None."""
    return win.rect() if win is not None else None


def _across(corner):
    """top-right -> top-left: the other side, the same height."""
    v, h = corner.split("-")
    return f"{v}-{'left' if h == 'right' else 'right'}"


def _signature(m):
    """Changes when what's drawn changes (redraw only then)."""
    r = m["route"]
    d = m.get("focus_detail")
    return (tuple(sorted(m["world"].items())), id(r), len(m["contracts"]), m["capacity"],
            tuple(round(v.limit_left or 0) for v in r.values.values()), m.get("focus"),
            tuple((o.id, o.done, o.text) for o in d[1]) if d else None)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="staredge overlay", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--channel", default="auto", help="game channel (default: the running game's)")
    ap.add_argument("--game-log", help="Game.log to read (default: the channel's)")
    ap.add_argument("--corner", choices=CORNERS, default="top-right")
    ap.add_argument("--scale", type=float, default=1.0, help="size")
    ap.add_argument("--opacity", type=float, default=0.72, help="background opacity 0..1")
    ap.add_argument("--always", action="store_true",
                    help="show with no contracts, and without the game window")
    ap.add_argument("--no-download", action="store_true",
                    help="don't look payouts or cargo capacity up on the Star Citizen wiki")
    ap.add_argument("--server-corner", choices=CORNERS,
                    help="where the server panel goes (default: across from --corner)")
    ap.add_argument("--no-route", action="store_true",
                    help="only the server panel (no contract route)")
    ap.add_argument("--preview", metavar="PNG", help="draw the panel once to this file and exit")
    ap.add_argument("--background", metavar="IMAGE", help="with --preview: draw over this picture")
    ap.add_argument("--game-root", help="Star Citizen's folder (the one holding LIVE, PTU)")
    ap.add_argument("--follow-app", action="store_true",
                    help="quit when StarEdge stops writing its panel file (started by StarEdge)")
    ap.add_argument("--demo", action="store_true",
                    help="made-up contracts, and no game window needed")
    args = ap.parse_args(argv)
    args.always = args.always or args.demo
    from . import paths
    from .platform import overlay_qpa, place_window
    paths.set_game_root(args.game_root)

    if args.preview:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    elif overlay_qpa():
        # Linux: an X11 window, even on a Wayland desktop: positioning and
        # stay-on-top only work there, and the game is an X11 window too
        os.environ.setdefault("QT_QPA_PLATFORM", overlay_qpa())
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QPainter
    from PySide6.QtWidgets import QApplication, QWidget

    channel = AutoChannel(args.channel)
    extras = LogExtras(lookup_cargo=not args.no_download)
    if args.demo:
        from .demo import demo_extras
        extras = demo_extras()
    else:
        extras.remember(write=False)
        LogFollower(args.game_log or (lambda: game_log(channel())), extras).start()
        extras.where_file = True
    app = QApplication(["staredge-overlay"])

    if args.preview:
        deadline = time.time() + 5
        while not extras.ok and time.time() < deadline:
            time.sleep(0.1)
        extras.route()
        time.sleep(1.5)                    # wiki lookups started by the first plan
        extras._route_key = None
        img = render_image(build(extras, always=True), args.scale, args.opacity)
        if args.background:
            from PySide6.QtGui import QImage
            bg = QImage(args.background).convertToFormat(QImage.Format_ARGB32_Premultiplied)
            if not bg.isNull():
                p = QPainter(bg)
                p.drawImage(bg.width() - img.width() - MARGIN, MARGIN * 4, img)
                p.end()
                img = bg
        img.save(args.preview)
        print(args.preview)
        return

    from .screen import GameWindow

    class Panel(QWidget):
        def __init__(self, cls=Painter, width=WIDTH):
            super().__init__()
            self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                                | Qt.X11BypassWindowManagerHint | Qt.WindowTransparentForInput
                                | Qt.WindowDoesNotAcceptFocus)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.cls, self.width100 = cls, width
            self.model = None
            self.at = None                   # (x, y, w, h) where it was put
            self.resize_to(args.scale)

        def resize_to(self, scale):
            """Drawn at this size from now on (1.0: as designed)."""
            self.painter = self.cls(scale, args.opacity)
            self.w = max(1, round(self.width100 * scale))
            if self.model is not None:
                self.set_model(self.model)

        def set_model(self, model):
            self.model = model
            self.setFixedSize(self.w, _measure(self.painter, model, self.w))
            self.update()

        def paintEvent(self, _event):
            if self.model is None:
                return
            pp = QPainter(self)
            self.painter.paint(pp, self.model, self.w)
            pp.end()

    panel = Panel()
    note = Panel(ReminderPainter)
    server = Panel(ServerPainter, SERVER_WIDTH)
    scan = Panel(ScanPainter, SCAN_WIDTH)
    game = None if args.demo else GameWindow()
    last = {"sig": None}
    size = {"pct": 100, "moved": (0, 0)}

    def area(rect):
        if rect is not None:
            return rect
        scr = app.primaryScreen().geometry()
        return scr.x(), scr.y(), scr.width(), scr.height()

    def put(win, xy):
        win.at = (*xy, win.width(), win.height())
        place_window(win, *xy)

    def place(win, rect, corner):
        put(win, spot(area(rect), (win.width(), win.height()), corner, size["moved"]))

    def resized():
        """Follow the size and position set in StarEdge, at once as they change."""
        ctl = serverhud.controls()
        pct, moved = ctl["scale"] or size["pct"], tuple(ctl["moved"] or size["moved"])  # None: not writing
        if (pct, moved) == (size["pct"], size["moved"]):
            return
        if pct != size["pct"]:
            for win in (panel, note, server, scan):
                win.resize_to(args.scale * pct / 100)
        size["pct"], size["moved"] = pct, moved
        tick()                               # back into their corners
        scan_tick()

    def hidden():
        """Every panel off for a moment (serverhud.hide_all)."""
        if serverhud.controls().get("hide"):
            panel.hide()
            note.hide()
            server.hide()
            scan.hide()
            last["sig"] = None
            return True
        return False

    gone = {"since": None}
    parent = os.getppid()

    def app_alive():
        """--follow-app: StarEdge writes server_hud.json every second; gone
        for APP_GONE_S means it stopped (or crashed): stop too."""
        if not args.follow_app:
            return True
        if os.name != "nt" and os.getppid() != parent:       # it's gone (a crash too)
            return False
        try:
            age = time.time() - serverhud.FILE.stat().st_mtime
        except OSError:
            age = 1e9
        if age < serverhud.STALE_S:
            gone["since"] = None
            return True
        gone["since"] = gone["since"] or time.monotonic()
        return time.monotonic() - gone["since"] < APP_GONE_S

    def tick():
        if not app_alive():
            app.quit()
            return
        if hidden():
            return
        rect = window_rect(game)
        ctl = serverhud.controls(route=not args.follow_app)       # the ROUTE and SWAP hotkeys
        route_corner = _across(args.corner) if ctl["swap"] else args.corner
        server_corner = args.server_corner or _across(args.corner)
        if ctl["swap"]:
            server_corner = _across(server_corner)
        if args.no_route or not ctl["route"]:
            panel.hide()
            last["sig"] = None
        else:
            model = (build(extras, True, ctl["focus"]) if args.demo else
                     build(extras, args.always, ctl["focus"]) if (rect or args.always) else None)
            if model is None:
                panel.hide()
                last["sig"] = None
            else:
                sig = _signature(model)
                if sig != last["sig"]:
                    panel.set_model(model)
                    last["sig"] = sig
                place(panel, rect, route_corner)
                if not panel.isVisible():
                    panel.show()
                panel.raise_()
        # a contract just taken to a place with a catch, while the route panel is off
        new = just_taken(extras.route()) if not panel.isVisible() and (rect or args.always) else None
        if not new:
            note.hide()
        else:
            note.set_model({"reminders": new})
            place(note, rect, route_corner)
            if not note.isVisible():
                note.show()
            note.raise_()
        # the server panel: on while its hotkey says so (serverhud.py)
        data = serverhud.read() if (rect or args.always) else None
        if data is None:
            server.hide()
        else:
            server.set_model(data)
            place(server, rect, server_corner)
            if not server.isVisible():
                server.show()
            server.raise_()

    def scan_tick():
        """The scan panel: on the route panel's side, past it when it's up."""
        if hidden():
            return
        data = scanhud.read()
        rect = window_rect(game) if data is not None else None
        if data is None or not (rect or args.always):
            scan.hide()
            return
        if data != scan.model:
            scan.set_model(data)
        corner = _across(args.corner) if serverhud.controls()["swap"] else args.corner
        put(scan, scan_spot(area(rect), (scan.width(), scan.height()), corner, size["moved"],
                            *(win.at if win.isVisible() else None for win in (note if note.isVisible() else panel, server))))
        if not scan.isVisible():
            scan.show()
        scan.raise_()

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(1000)
    quick = QTimer()                      # hide fast, put back on the next tick
    quick.timeout.connect(hidden)
    quick.timeout.connect(resized)
    quick.start(200)
    scanning = QTimer()
    scanning.timeout.connect(scan_tick)
    scanning.start(300)
    resized()                             # the size set, before the first draw
    tick()
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    # let Python see signals while Qt runs
    pulse = QTimer()
    pulse.timeout.connect(lambda: None)
    pulse.start(250)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
