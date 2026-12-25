"""Server health and panel switches for the in-game overlay.

StarEdge samples the game's debug telemetry (game.debug: server FPS and frame
times, hitches, ping, packet loss, the client's FPS, GPU and VRAM) once a
second and keeps the last few minutes. The HUD hotkeys (commands.py) turn the
overlay's panels on and off; this writes their settings, and while the server
panel is on the latest values and their history, to server_hud.json in the
state folder, which the overlay (a separate process, overlay.py) reads once a
second.

The HUD hotkeys work only while the overlay runs (app.py sets `enabled`). The
telemetry needs `server.game.telemetry.debug.displayinfo = 1` in the
channel's user.cfg.
"""
import json
import logging
import time
from collections import deque

from . import files, joinwatch, scanhud
from .paths import STATE_DIR

log = logging.getLogger(__name__)

FILE = STATE_DIR / "server_hud.json"
HISTORY_S = 180          # seconds of history kept (one sample a second)
STALE_S = 5              # the overlay hides the panel when the file is older

enabled = False          # the overlay runs (set by __main__)
shown = False            # the server panel is on (the HUD page's SERVER key)
route_shown = False      # the contract route panel is on (ROUTE key)
swapped = False          # route and server panels on each other's side (SWAP key)
corner = "top-right"     # the route panel's corner (the overlay option)
scale = 100              # size of the panels, % (the hud_scale option)
moved = [0, 0]           # px the panels are moved: out (+) / in (-), up (+) / down (-)
focus = None             # mission id whose objectives the route panel shows (None: all)
players = None           # {"shard", "server", "at", "on"}: the counts last read off the screen (players.py)
hidden = False           # every panel off for a moment

# what's sampled: name -> path under game.debug
FIELDS = {
    "server_fps": "server.fps",
    "server_min_ms": "server.min_frame_time_ms",
    "server_max_ms": "server.max_frame_time_ms",
    "hitches": "server.hitch_count",
    "ping_ms": "network.ping_ms",
    "loss_pct": "network.packet_loss_percent",
    "in_bps": "network.bits_per_second_in",
    "out_bps": "network.bits_per_second_out",
    "fps": "fps",
    "frame_ms": "frame_time_ms",
    "main_ms": "main_thread_ms",
    "render_ms": "render_thread_ms",
    "gpu_ms": "gpu_ms",
    "vram_used_mb": "vram.used_mb",
    "vram_budget_mb": "vram.budget_mb",
}
GRAPHED = ("server_fps", "ping_ms", "loss_pct", "fps")

_hist = {k: deque(maxlen=HISTORY_S) for k in GRAPHED}
_hitch_log = deque(maxlen=HISTORY_S)     # (time, hitch count) to count the last minute
_now = {}
_last_sample = 0.0
_online_at = 0.0         # when the game last had a server
GONE_S = 30              # off a server this long: its player counts go
_last_write = 0.0


def _value(s, path):
    """game.debug value, or None when the game doesn't send it."""
    parent, _, field = path.rpartition(".")
    msg = s.raw("game", "debug" + ("." + parent if parent else ""))
    if msg is None:
        return None
    try:
        if msg.DESCRIPTOR.fields_by_name[field].has_presence and not msg.HasField(field):
            return None
        return getattr(msg, field)
    except (KeyError, AttributeError):
        return None


def shard(s):
    """The shard's name, or None. The game has two fields for it and fills in
    only shard_id (LIVE 5.0): "pub_use1b_13459838_220"."""
    return _value(s, "shard_id") or _value(s, "shard_name") or None


def sample(s, now=None):
    """Take one sample (at most once a second) and write the file if shown."""
    global _last_sample, _now, _online_at, players
    now = time.time() if now is None else now
    if now - _last_sample < 1.0:
        return
    _last_sample = now
    live = getattr(s, "live", False) and s.raw("game", "debug") is not None
    if live:
        _now = {k: _value(s, p) for k, p in FIELDS.items()}
        _now["shard"] = shard(s) if _now["server_fps"] is not None else None     # not in the menu
        for k in GRAPHED:
            _hist[k].append(_now.get(k))
        if _now.get("hitches") is not None:
            _hitch_log.append((now, _now["hitches"]))
        on = _now["shard"]
        if players and on and players["on"] and players["on"] != on:   # another shard: not those now
            players = None
    else:
        _now = {}
    if connected():
        _online_at = now
    elif players and now - _online_at > GONE_S:
        players = None
    if enabled:
        write(now)        # keeps the file fresh: the overlay trusts it only then


def connected():
    """The game is on a server: only then it sends a server FPS (not in the menu)."""
    return _now.get("server_fps") is not None


def set_players(got):
    """The counts just read (players.py)."""
    global players
    players = dict(got, at=time.time(), on=_now.get("shard"))
    write()


def latest():
    return dict(_now)


def hitches_last_minute(now=None):
    now = time.time() if now is None else now
    old = [c for t, c in _hitch_log if now - t <= 60]
    if len(old) < 2:
        return None
    return max(0, old[-1] - old[0])


def toggle():
    global shown
    shown = not shown
    log.info("server hud: %s", "on" if shown else "off")
    write()
    return shown


def toggle_route():
    global route_shown
    route_shown = not route_shown
    log.info("route panel: %s", "on" if route_shown else "off")
    write()
    return route_shown


def swap():
    global swapped
    swapped = not swapped
    log.info("hud panels: %s", "swapped" if swapped else "as set")
    write()
    return swapped


def set_focus(mid):
    """Show one contract's objectives on the route panel (None: no card).
    Turns the route panel on, since that's where they go."""
    global focus, route_shown
    focus = mid
    if mid is not None:
        route_shown = True
    log.info("route panel focus: %s", mid or "all contracts")
    write()


def hide_all(on):
    """Take every overlay panel off the screen (on) or put them back: the
    overlay checks this five times a second."""
    global hidden
    hidden = on
    write()


def side(server=False):
    """'left' or 'right': where the route panel (or the server panel) is."""
    h = corner.split("-")[1]
    if server != swapped:
        h = "left" if h == "right" else "right"
    return h


def _players_hint():
    from . import players as reader
    return reader.hint()


_failing = False          # the last write went wrong


def write(now=None):
    """server_hud.json: {"show", "route", "swap", "at", "now", "hist", "hitches_1m"}."""
    global _last_write, _failing
    now = time.time() if now is None else now
    data = {"show": shown, "route": route_shown, "swap": swapped, "focus": focus,
            "hide": hidden, "scale": scale, "moved": moved, "at": now}
    if shown:
        data.update(join=joinwatch.current.model(now), now=_now, hist={k: list(v) for k, v in _hist.items()},
                    hitches_1m=hitches_last_minute(now), players=players,
                    players_hint=_players_hint(), connected=connected())
    try:
        files.write(FILE, json.dumps(data))
        _last_write, _failing = now, False
    except OSError as e:
        if not _failing:              # once, not every second
            log.warning("server hud: can't write %s: %s", FILE, e)
        _failing = True


def controls(path=FILE, now=None, route=True):
    """For the overlay: {"route": bool, "swap": bool, "focus": mission id or
    None}; the defaults (`route`)
    when the file is missing or stale (StarEdge not writing it)."""
    now = time.time() if now is None else now
    try:
        data = json.loads(files.read(path))
    except (OSError, ValueError):
        data = {}
    if now - data.get("at", 0) > STALE_S:
        data = {}
    return {"route": data.get("route", route), "swap": data.get("swap", False),
            "focus": data.get("focus"), "hide": data.get("hide", False),
            "scale": data.get("scale"), "moved": data.get("moved")}


def read(path=FILE, now=None):
    """For the overlay: the data to draw, or None (off, stale or missing)."""
    now = time.time() if now is None else now
    try:
        data = json.loads(files.read(path))
    except (OSError, ValueError):
        return None
    if not data.get("show") or now - data.get("at", 0) > STALE_S:
        return None
    return data
