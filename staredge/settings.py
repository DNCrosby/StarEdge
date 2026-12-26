"""StarEdge's options, in settings.json in the config folder.

Written by the control window's Options tab. Command-line flags win over
these for one run. Most take effect on restart (the control window has a
Restart button); hotkeys and night lighting apply at once from their own
files (hotkeys.json, night.json, theme.json).
"""
import json
import logging

from . import files
from .paths import SETTINGS_FILE

log = logging.getLogger(__name__)

TOUCH_SIDES = ("left", "right", "off")
CORNERS = ("top-right", "top-left", "bottom-right", "bottom-left")
HUD_SCALES = (50, 150)          # smallest and largest "hud_scale"
DEFAULTS = {
    "channel": "auto",          # auto: the running game's, else the last played; or LIVE, PTU...
    "game_root": "",            # the folder holding LIVE, PTU ("": found)
    "display": "auto",          # auto (the Xeneon Edge), a monitor's name (a bar), window, off
    "edge_on": True,            # off: no Edge display for now, only the overlay (edge.power)
    "touch_buttons": "left",    # the page buttons beside the page: left, right, off
    "touch_from": "auto",       # the monitor touches come from: auto (the Edge), or its name
    "touch_asked": "",          # Windows: the Edge's touch panel, once StarEdge offered to pair it
    "bar_rotation": "auto",     # auto, 0, 90, 180, 270 (degrees clockwise)
    "bar_dock": "bottom",       # bar.DOCKS: a side, a corner or center
    "bar_size": "auto",         # how much of the monitor's length: auto, 100, 75, 50, 33, 25 (%)
    "bar_background": "desktop",  # black: the rest of the monitor blacked out; desktop: kept
    "units": "metric",          # units.UNITS: metric or imperial, for heights and vertical speed
    "uex": True,                # the UEX cargo market on foot
    "download": True,           # cargo sizes and payouts from the Star Citizen wiki
    "game_log": True,           # Game.log extras: contracts, location, loadout...
    "ocr": True,                # read the quantum drive and more off the screen
    "overlay": True,            # contract route / server panels over the game
    "overlay_corner": "top-right",
    "hud_scale": 100,           # size of the panels over the game, % (HUD_SCALES)
    "hud_out": 0,               # px the panels are moved out (+) or in to the middle (-)
    "hud_up": 0,                # px they're moved up (+) or down (-)
    "hud_start": "crash",       # panels at the start: hudstate.STARTS
    "hotkeys": True,
    "decks": False,             # drive the Stream Decks (deck/manager.py)
    "deck_keys": True,          # their keys are sent to the game (off: they only show)
    "deck_brightness": 60,      # 5-100 %
    "deck_side": "left",        # the XL's red Edge page keys: left or right
    "deck_autoaccept": False,   # accept contracts your party shares (deck/autoaccept.py)
    "sound_touch": True,        # a click when a touch button is pressed (sound.py)
    "sound_hotkeys": True,      # and when a hotkey is recognized
    "sound_volume": 50,         # 0-100 %
    "sound_file": "",           # another sound file ("": StarEdge's own click)
    "launch_script": "",        # Linux: the LUG launch script ("": its usual place)
    "launcher_exe": "",         # Windows: RSI Launcher.exe ("": its usual place)
    "address": "",              # telemetry host:port ("": from Game.log, else 127.0.0.1:2942)
    "start_hidden": False,      # start in the tray, without the control window
    "verbose": False,
}


def load():
    out = dict(DEFAULTS)
    try:
        data = json.loads(files.read(SETTINGS_FILE))
    except FileNotFoundError:
        return out
    except (OSError, ValueError) as e:
        log.warning("settings: can't read %s (%s): using the defaults", SETTINGS_FILE, e)
        return out
    if isinstance(data, dict):
        for k, v in data.items():
            if k in DEFAULTS and isinstance(v, type(DEFAULTS[k])):
                out[k] = v
    from .bar import BACKGROUNDS, DOCKS, ROTATIONS, SIZES
    for k, ok in (("bar_rotation", ROTATIONS), ("bar_dock", DOCKS), ("bar_size", SIZES),
                  ("bar_background", BACKGROUNDS)):
        if out[k] not in ok:
            out[k] = DEFAULTS[k]
    if isinstance(data, dict) and "display" not in data:      # older settings
        if data.get("edge_screen"):
            out["display"] = data["edge_screen"]
        elif data.get("edge_window"):
            out["display"] = "window"
    if out["touch_buttons"] not in TOUCH_SIDES:
        out["touch_buttons"] = DEFAULTS["touch_buttons"]
    out["hud_scale"] = min(HUD_SCALES[1], max(HUD_SCALES[0], out["hud_scale"]))
    from .units import UNITS
    if out["units"] not in dict(UNITS):
        out["units"] = DEFAULTS["units"]
    if out["deck_side"] not in ("left", "right"):
        out["deck_side"] = DEFAULTS["deck_side"]
    out["deck_brightness"] = min(100, max(5, out["deck_brightness"]))
    out["sound_volume"] = min(100, max(0, out["sound_volume"]))
    from .hudstate import STARTS
    if out["hud_start"] not in dict(STARTS):
        out["hud_start"] = DEFAULTS["hud_start"]
    if out["overlay_corner"] not in CORNERS:
        out["overlay_corner"] = DEFAULTS["overlay_corner"]
    return out


def save(values):
    data = {k: values[k] for k in DEFAULTS if k in values}
    files.write(SETTINGS_FILE, json.dumps(data, indent=2) + "\n")
