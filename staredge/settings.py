"""StarEdge's options, in settings.json in the config folder.

Written by the control window's Options tab. Command-line flags win over
these for one run. Most take effect on restart (the control window has a
Restart button); hotkeys and night lighting apply at once from their own
files (hotkeys.json, night.json).
"""
import json
import logging
import os

from .paths import SETTINGS_FILE

log = logging.getLogger(__name__)

TOUCH_SIDES = ("left", "right", "off")
CORNERS = ("top-right", "top-left", "bottom-right", "bottom-left")
DEFAULTS = {
    "channel": "auto",          # auto: the running game's, else the last played; or LIVE, PTU...
    "game_root": "",            # the folder holding LIVE, PTU ("": found)
    "display": "auto",          # auto (the Xeneon Edge), a monitor's name (a bar), window, off
    "edge_on": True,            # off: no Edge display for now, only the overlay (edge.power)
    "touch_buttons": "left",    # the page buttons beside the page: left, right, off
    "bar_rotation": "auto",     # auto, 0, 90, 180, 270 (degrees clockwise)
    "bar_dock": "bottom",       # bar.DOCKS: a side, a corner or center
    "bar_size": "auto",         # how much of the monitor's length: auto, 100, 75, 50, 33, 25 (%)
    "bar_background": "desktop",  # black: the rest of the monitor blacked out; desktop: kept
    "uex": True,                # the UEX cargo market on foot
    "download": True,           # cargo sizes and payouts from the Star Citizen wiki
    "game_log": True,           # Game.log extras: contracts, location, loadout...
    "ocr": False,               # read the quantum drive and more off the screen
    "overlay": True,            # contract route / server panels over the game
    "overlay_corner": "top-right",
    "hud_start": "crash",       # panels at the start: hudstate.STARTS
    "hotkeys": True,
    "launch_script": "",        # Linux: the LUG launch script ("": its usual place)
    "launcher_exe": "",         # Windows: RSI Launcher.exe ("": its usual place)
    "address": "",              # telemetry host:port ("": from Game.log, else 127.0.0.1:2942)
    "start_hidden": False,      # start in the tray, without the control window
    "verbose": False,
}


def load():
    out = dict(DEFAULTS)
    try:
        data = json.loads(SETTINGS_FILE.read_text())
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
    from .hudstate import STARTS
    if out["hud_start"] not in dict(STARTS):
        out["hud_start"] = DEFAULTS["hud_start"]
    if out["overlay_corner"] not in CORNERS:
        out["overlay_corner"] = DEFAULTS["overlay_corner"]
    return out


def save(values):
    data = {k: values[k] for k in DEFAULTS if k in values}
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, SETTINGS_FILE)
