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

CORNERS = ("top-right", "top-left", "bottom-right", "bottom-left")
DEFAULTS = {
    "channel": "auto",          # auto: the running game's, else the last played; or LIVE, PTU...
    "game_root": "",            # the folder holding LIVE, PTU ("": found)
    "edge_screen": "",          # the screen's name ("": find the Xeneon Edge)
    "edge_window": False,       # no Edge: show its pages in a window anyway
    "uex": True,                # the UEX cargo market on foot
    "download": True,           # cargo sizes and payouts from the Star Citizen wiki
    "game_log": True,           # Game.log extras: contracts, location, loadout...
    "ocr": False,               # read the quantum drive and more off the screen
    "overlay": True,            # contract route / server panels over the game
    "overlay_corner": "top-right",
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
    if out["overlay_corner"] not in CORNERS:
        out["overlay_corner"] = DEFAULTS["overlay_corner"]
    return out


def save(values):
    data = {k: values[k] for k in DEFAULTS if k in values}
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, SETTINGS_FILE)
