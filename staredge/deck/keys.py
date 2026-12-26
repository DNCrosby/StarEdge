"""Building blocks for layout.py: keys and dials.

Every key has face(s, ctx) -> Face and press(ctx). `s` is a state.Snapshot,
`ctx` is the deck Controller (keyboard, page switching, brightness, and
do(fn): run fn on the app's thread, for anything that changes StarEdge itself).
"""
import time
from dataclasses import replace

from .render import ALERT, BLANK, INFO, MUTED, OFF, ON, PANEL, UNKNOWN, WARN, Face, alert_phase


class Key:
    def face(self, s, ctx):
        return BLANK

    def press(self, ctx):
        pass


class Blank(Key):
    pass


class Action(Key):
    """Sends a key combo. `lit(s)` returns True (green), False (red) or None
    (no telemetry for it: neutral). `hold` is how long the key is held, for
    SC actions that need a long press."""

    def __init__(self, label, combo, lit=None, hold=0.08, sub=None, state_text=None,
                 icon=None, alert=None, bind=None):
        self.label, self.combo, self.lit, self.hold, self.icon = label, combo, lit, hold, icon
        self.bind = bind        # BINDS name; lets a 5.0 game action replace the keystroke
        self.alert = alert
        self.sub = (combo.upper() if combo else "unbound") if sub is None else sub
        self.state_text = state_text

    def face(self, s, ctx):
        st = self.lit(s) if self.lit else None
        bg = ON if st is True else OFF if st is False else PANEL
        value = self.state_text(s) if self.state_text else ""
        al = self.alert(s) if self.alert else None
        return Face(label=self.label, value=value or "", sub=self._sub(ctx), bg=bg,
                    icon=self.icon, state=st, alert=al, phase=alert_phase(al, s.now))

    def _sub(self, ctx):
        kb = getattr(ctx, "keyboard", None)
        if self.bind and kb is not None and hasattr(kb, "game_action") \
                and kb.game_action(self.bind):
            return "game"       # sent as a game action, not a keystroke
        return self.sub

    def press(self, ctx):
        if self.bind and hasattr(ctx.keyboard, "press"):
            ctx.keyboard.press(self.bind, self.combo, self.hold)
        elif self.combo:
            ctx.keyboard.send(self.combo, self.hold)


class Readout(Key):
    """Shows a value. value(s) -> str or None; bar(s) -> 0..1 or None;
    color(s) -> background colour or None; bar_color: a colour or bar_color(s).
    dial(s) -> 0..1: an analog gauge instead of the big number, for levels
    (fuel, health, heart rate); zones: ((from, to, colour), ...) marked on it,
    and the needle's arc takes the colour of the zone it's in (else
    dial_color)."""

    def __init__(self, label, value, unit="", bar=None, color=None, bar_color=INFO, icon=None,
                 alert=None, dial=None, zones=(), dial_color=ON):
        self.label, self.value, self.unit, self.icon = label, value, unit, icon
        self.alert = alert
        self.bar, self.color, self.bar_color = bar, color, bar_color
        self.dial, self.zones, self.dial_color = dial, zones, dial_color

    def face(self, s, ctx):
        v = self.value(s)
        unit = self.unit(s) if callable(self.unit) else self.unit
        if v is None:
            return Face(label=self.label, value="—", sub=unit if callable(self.unit) else "",
                        bg=UNKNOWN, fg=MUTED, icon=self.icon)
        bar = self.bar(s) if self.bar else None
        bg = (self.color(s) if self.color else None) or PANEL
        al = self.alert(s) if self.alert else None
        bar_color = self.bar_color(s) if callable(self.bar_color) else self.bar_color
        dial = self.dial(s) if self.dial else None
        if dial is not None:
            dial = min(1.0, max(0.0, dial))
            zones = tuple(self.zones(s) if callable(self.zones) else self.zones)
            col = next((c for lo, hi, c in zones if lo <= dial <= hi), None) or \
                (self.dial_color(s) if callable(self.dial_color) else self.dial_color)
            return Face(label=self.label, value=str(v), sub=unit, bg=bg, dial=dial,
                        dial_color=col, zones=zones, icon=self.icon, alert=al,
                        phase=alert_phase(al, s.now))
        return Face(label=self.label, value=str(v), sub=unit, bg=bg, bar=bar,
                    bar_color=bar_color or INFO, icon=self.icon, alert=al,
                    phase=alert_phase(al, s.now))


ANN_COLORS = {"NOMINAL": PANEL, "OFF": UNKNOWN, "MINOR_ON": WARN,
              "MINOR_FLASHING": WARN, "MAJOR_ON": ALERT, "MAJOR_FLASHING": ALERT}


# Lights that report OFF in normal flight: the quantum drive is unpowered in SCM mode.
NORMALLY_OFF = {"qdrv"}
# In NAV mode / quantum travel the game deliberately turns these down (thrusters
# limited, shields and weapons off, coolers reported off): not emergencies.
NAV_EXPECTED = {"thr", "shld", "cool", "wpn"}
NAV_COLOR = "#7cc4ff"


class Annunciator(Key):
    """One of the ship's caution/warning lights (pwr, shld, qdrv, ...)."""

    def __init__(self, label, name, icon=None):
        self.label, self.name, self.icon = label, name, icon

    def face(self, s, ctx):
        st = s.annunciator(self.name)
        if st is None:
            return Face(label=self.label, bg=UNKNOWN, fg=MUTED, icon=self.icon)
        if (getattr(s, "nav_mode", False) and self.name in NAV_EXPECTED
                and st != "MAJOR_FLASHING"):
            return Face(label=self.label, sub="nav", bg=PANEL, icon=self.icon,
                        icon_color=NAV_COLOR)
        al = None
        if st.startswith("MAJOR"):
            al = "critical"
        elif st.startswith("MINOR"):
            al = "caution"
        elif st == "OFF" and s.power("powerplants") and self.name not in NORMALLY_OFF:
            al = "offline"      # light reports the system off while the ship is powered
        bg = PANEL if al else ANN_COLORS.get(st, PANEL)
        return Face(label=self.label, sub=st.replace("_", " ").lower(), bg=bg, icon=self.icon,
                    icon_color="#7fd4a0" if st == "NOMINAL" else None,
                    alert=al, phase=alert_phase(al, s.now))


class Opens(Key):
    """Shows `inner` (e.g. a system's power key with its on/off state) and opens
    `page` when pressed; that page carries the inner key's own action."""

    def __init__(self, inner, page, hint="more ▸"):
        self.inner, self.page, self.hint = inner, page, hint

    def face(self, s, ctx):
        f = self.inner.face(s, ctx)
        return replace(f, sub=self.hint)

    def press(self, ctx):
        ctx.set_manual(self.page)


STATUS_COLORS = {"ok": ON, "warn": WARN, "bad": ALERT, "off": OFF, "standby": INFO}


class SystemKey(Key):
    """A ship system's health at a glance: green ok, yellow warning, red fault
    (dark red: switched off, blue: standing by in NAV mode, grey: no data).
    status(s) -> (level, text) or (level, text, bar). Pressing opens `page`,
    where that system's details and controls are. Solid colours, no
    animation: the main page stays calm; the alerts live on the sub-pages."""

    def __init__(self, label, status, page, icon=None):
        self.label, self.status, self.page, self.icon = label, status, page, icon

    def face(self, s, ctx):
        level, text, *rest = self.status(s)
        bar = rest[0] if rest else None
        bg = STATUS_COLORS.get(level, UNKNOWN)
        dial = None if bar is None or not text else min(1.0, max(0.0, bar))
        return Face(label=self.label, value=text or "", sub="open ▸" if self.page else "",
                    bg=bg, fg=MUTED if level is None else "#ffffff", icon=self.icon,
                    icon_color="#ffffff" if level else None,
                    bar=None if dial is not None else bar, bar_color="#ffffff",
                    dial=dial, dial_color="#ffffff")

    def press(self, ctx):
        if self.page:
            ctx.set_manual(self.page)


class Back(Key):
    """Leaves a sub-page: back to automatic page switching."""

    def face(self, s, ctx):
        return Face(label="BACK", bg=INFO, icon="arrow_left_bold")

    def press(self, ctx):
        ctx.set_auto()


class PageCycle(Key):
    """Shows the current page; each press steps to the next page (manual),
    and stepping past the last page returns to automatic switching."""

    def face(self, s, ctx):
        return Face(label="AUTO" if ctx.manual_page is None else "MANUAL",
                    value=ctx.page_name.replace("_", " ").upper(),
                    sub="press: next", bg=INFO if ctx.manual_page is None else WARN,
                    icon="view_dashboard")

    def press(self, ctx):
        ctx.next_page()


class GoPage(Key):
    def __init__(self, label, page, icon=None):
        self.label, self.page, self.icon = label, page, icon

    def face(self, s, ctx):
        cur = ctx.page_name == self.page
        return Face(label=self.label, bg=INFO if cur else PANEL, icon=self.icon)

    def press(self, ctx):
        ctx.set_manual(self.page)


class Text(Key):
    def __init__(self, label, text=lambda s, ctx: "", bg=PANEL, icon=None):
        self.label, self.text, self.bg, self.icon = label, text, bg, icon

    def face(self, s, ctx):
        return Face(label=self.label, value=self.text(s, ctx), bg=self.bg, icon=self.icon)


class Dial:
    """A Stream Deck + dial and the touch-strip panel above it."""

    def __init__(self, label, value=lambda s, ctx: "", turn=None, push=None, sub="", icon=None):
        self.label, self.value, self._turn, self._push, self.sub = label, value, turn, push, sub
        self.icon = icon

    def face(self, s, ctx):
        return Face(label=self.label, value=self.value(s, ctx) or "—", sub=self.sub,
                    icon=self.icon)

    def turn(self, ctx, amount):
        if self._turn:
            self._turn(ctx, amount)

    def push(self, ctx):
        if self._push:
            self._push(ctx)


class Either(Key):
    """Shows (and presses) `primary` when use(s) is true, else `fallback`.
    Used to put 5.0-only readouts where the game sends them, keeping the
    4.10 key elsewhere."""

    def __init__(self, primary, fallback, use):
        self.primary, self.fallback, self.use = primary, fallback, use

    def _pick(self, s):
        return self.primary if s is not None and self.use(s) else self.fallback

    def face(self, s, ctx):
        return self._pick(s).face(s, ctx)

    def press(self, ctx):
        self._pick(getattr(ctx, "_snap", None)).press(ctx)


# --------------------------------------------------------------------------
# Ping on a timer
# --------------------------------------------------------------------------
PING_STEPS = (2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 45, 60)   # seconds between pings
PING_DEFAULT = 5
FOCUS_CHECK_S = 0.5


class AutoPing:
    """Pings every `interval` seconds while on. The Stream Deck + PING dial
    switches it on / off (push) and sets the interval (turn: clockwise pings
    more often, 2 s at the most); the PING key pings once.

    Keystrokes go to the focused window, so a timed ping is only sent while
    the game window has focus, you're seated in a ship and telemetry is live
    (a 5.0 game action needs no focus)."""

    def __init__(self, combo, bind=None, hold=0.08):
        self.combo, self.bind, self.hold = combo, bind, hold
        self.step_i = PING_STEPS.index(PING_DEFAULT)
        self.on = False
        self.last = 0.0              # monotonic time of the last ping sent
        self._win = None
        self._focus = (0.0, True)    # (checked at, focused)

    @property
    def interval(self):
        return PING_STEPS[self.step_i]

    def faster(self, n):
        """n > 0: ping more often (shorter interval); n < 0: less often."""
        self.step_i = max(0, min(len(PING_STEPS) - 1, self.step_i - n))

    def fire(self, ctx):
        kb = getattr(ctx, "keyboard", None)
        if kb is None:
            return
        if self.bind and hasattr(kb, "press"):
            kb.press(self.bind, self.combo, self.hold)
        elif self.combo:
            kb.send(self.combo, self.hold)
        self.last = time.monotonic()

    def toggle(self, ctx):
        self.on = not self.on
        if self.on:
            self.fire(ctx)               # first ping now, then on the timer

    def _game_action(self, ctx):
        kb = getattr(ctx, "keyboard", None)
        return bool(self.bind and kb is not None and hasattr(kb, "game_action")
                    and kb.game_action(self.bind))

    def focused(self):
        """The game window has keyboard focus; True when that can't be told."""
        now = time.monotonic()
        at, ok = self._focus
        if now - at < FOCUS_CHECK_S:
            return ok
        try:
            if self._win is None:
                from ..screen import GameWindow
                self._win = GameWindow()
            ok = self._win.focused() is not False
        except Exception:
            ok = True
        self._focus = (now, ok)
        return ok

    def ready(self, s, ctx):
        return bool(s.live and s.in_vehicle and s.seated
                    and (self._game_action(ctx) or self.focused()))

    def due_in(self):
        """Seconds to the next timed ping (0..interval), or None when off."""
        if not self.on:
            return None
        return max(0.0, self.interval - (time.monotonic() - self.last))

    def tick(self, s, ctx):
        if self.on and time.monotonic() - self.last >= self.interval and self.ready(s, ctx):
            self.fire(ctx)

    def face(self, s, ctx, label="PING", icon="access_point", sub_off="push: auto"):
        """Panel / key face: green with a countdown while on, amber when paused."""
        if self.on:
            due = self.due_in()
            paused = not self.ready(s, ctx)
            return Face(label=label, value=f"every {self.interval}s",
                        sub="paused: game not focused" if paused else f"next in {due:.0f}s",
                        bg=WARN if paused else ON, icon=icon, state=True,
                        bar=round(1 - due / self.interval, 1), bar_color=INFO)
        return Face(label=label, value=f"{self.interval}s · off", sub=sub_off, bg=PANEL,
                    icon=icon, state=False)


class PingDial(Dial):
    """Stream Deck + dial: push switches auto ping on / off, turning sets how
    often (clockwise: more often, down to every 2 s)."""

    def __init__(self, timer):
        super().__init__("AUTO PING", icon="access_point")
        self.timer = timer

    def face(self, s, ctx):
        return self.timer.face(s, ctx, label="AUTO PING", sub_off="push: on · turn: rate")

    def turn(self, ctx, amount):
        self.timer.faster(amount)

    def push(self, ctx):
        self.timer.toggle(ctx)


class PingKey(Key):
    """Pings once; shows the auto ping when it's on."""

    def __init__(self, timer, label="PING", icon="access_point", sub="TAB"):
        self.timer, self.label, self.icon, self.sub = timer, label, icon, sub

    def face(self, s, ctx):
        if self.timer.on:
            return self.timer.face(s, ctx, label=self.label, icon=self.icon)
        return Face(label=self.label, sub=self.sub, bg=PANEL, icon=self.icon)

    def press(self, ctx):
        self.timer.fire(ctx)
