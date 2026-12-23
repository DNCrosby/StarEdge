"""Star Citizen's keyboard binds, to warn when a hotkey steps on one.

Two sources:

- DEFAULTS: the game's default keyboard binds, from its own
  defaultProfile.xml (gamebinds.py), with the names in LABELS below.
- your actionmaps.xml (user/client/0/Profiles/default/), where the game
  writes every keyboard bind you changed. A rebind there replaces that
  action's default key, and adds binds the defaults don't have.

Hotkey checks (hotkeys.check) compare a hotkey against all of these.
"""
import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from . import gamebinds, keynames

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Bind:
    combo: str            # Star Citizen's combo, sided modifiers ("lalt+n")
    label: str            # what it does
    context: str = ""     # where: "ship", "on foot", "everywhere", "mining"...
    action: str = ""      # the game's action name (actionmaps.xml), if known
    verified: bool = False
    source: str = "default"   # "default" or "yours" (actionmaps.xml)

    @property
    def mods(self):
        return keynames.parse(self.combo)[0]

    @property
    def key(self):
        return keynames.parse(self.combo)[1]

    def describe(self):
        where = f" ({self.context})" if self.context else ""
        how = "your bind" if self.source == "yours" else (
            "game default" if self.verified else "game default, best known")
        return f"{keynames.display(self.combo)}: {self.label}{where} [{how}]"


def _b(combo, label, context="", action="", verified=False):
    return Bind(keynames.canonical(combo), label, context, action, verified)


# readable names for the binds worth naming, by action or else by combo
LABELS = [
    # --- everywhere / interface -------------------------------------------
    _b("esc", "game menu", "everywhere"),
    _b("grave", "console", "everywhere", verified=True),
    _b("enter", "chat", "everywhere"),
    _b("f1", "mobiGlas", "everywhere", verified=True),
    _b("f2", "star map", "everywhere", "v_starmap", True),
    _b("f4", "third-person camera", "everywhere"),
    _b("f", "interact", "everywhere"),
    _b("lbracket", "accept shared contract / invite", "everywhere", verified=True),
    _b("rbracket", "decline shared contract / invite", "everywhere"),
    _b("z", "free look (hold)", "everywhere"),
    _b("printscreen", "screenshot", "everywhere"),
    # --- ship: flight -----------------------------------------------------
    _b("w", "forward", "ship / on foot"),
    _b("s", "back", "ship / on foot"),
    _b("a", "strafe left", "ship / on foot"),
    _b("d", "strafe right", "ship / on foot"),
    _b("q", "roll left", "ship"),
    _b("e", "roll right", "ship"),
    _b("space", "strafe up / jump", "ship / on foot"),
    _b("lctrl", "strafe down", "ship"),
    _b("lshift", "boost / sprint", "ship / on foot"),
    _b("x", "space brake", "ship"),
    _b("c", "cruise control / crouch", "ship / on foot"),
    _b("lalt+c", "decoupled mode", "ship", "v_ifcs_vector_decoupling_toggle", True),
    _b("ralt+r", "flight ready", "ship", "v_flightready", True),
    _b("n", "landing gear", "ship", "v_toggle_landing_system", True),
    _b("lalt+n", "request landing / takeoff (ATC)", "ship", "v_atc_request", True),
    _b("k", "VTOL", "ship", "v_vtol_toggle", True),
    _b("l", "lights", "ship", "v_lights", True),
    _b("b", "NAV / SCM mode (hold)", "ship", "v_master_mode_cycle", True),
    _b("v", "scan mode", "ship", "v_toggle_scan_mode", True),
    _b("tab", "ping", "ship", "v_invoke_ping", True),
    _b("m", "mining / salvage mode", "ship", "v_toggle_mining_mode", True),
    _b("y", "exit seat (hold)", "ship", verified=True),
    _b("ralt+y", "eject", "ship"),
    _b("backspace", "self-destruct (hold)", "ship"),
    _b("u", "power on / off", "ship", "v_power_toggle", True),
    _b("i", "engines power / inventory", "ship / on foot", "v_power_toggle_thrusters", True),
    _b("o", "shields power", "ship", "v_power_toggle_shields", True),
    _b("p", "weapons power", "ship", "v_power_toggle_weapons", True),
    _b("f5", "weapons power +", "ship", verified=True),
    _b("lalt+f5", "weapons power -", "ship", verified=True),
    _b("f6", "engines power +", "ship", verified=True),
    _b("lalt+f6", "engines power -", "ship", verified=True),
    _b("f7", "shields power +", "ship", verified=True),
    _b("lalt+f7", "shields power -", "ship", verified=True),
    _b("f8", "reset power", "ship", "v_engineering_assignment_reset", True),
    _b("f9", "power throttle -", "ship", "v_power_throttle_down", True),
    _b("f10", "power throttle +", "ship", "v_power_throttle_up", True),
    # --- ship: weapons and countermeasures --------------------------------
    _b("g", "gimbal lock / arm missile", "ship", "v_weapon_gimbals_state_toggle", True),
    _b("lalt+g", "reset missiles", "ship", "v_weapon_reset_max_missiles", True),
    _b("h", "launch decoy", "ship", "v_weapon_countermeasure_decoy_launch", True),
    _b("j", "launch noise", "ship", "v_weapon_countermeasure_noise_launch", True),
    _b("ralt+h", "decoy burst +", "ship", "v_weapon_countermeasure_decoy_burst_increase", True),
    _b("lalt+h", "decoy burst -", "ship", "v_weapon_countermeasure_decoy_burst_decrease", True),
    _b("r", "reload / cycle targets", "on foot / ship", "reload", True),
    _b("t", "flashlight / target", "on foot / ship", "toggle_flashlight", True),
    _b("lalt+1", "pin target 1", "ship"),
    _b("lalt+2", "pin target 2", "ship"),
    _b("lalt+3", "pin target 3", "ship"),
    # --- on foot ----------------------------------------------------------
    _b("1", "sidearm / weapon group", "on foot / ship"),
    _b("2", "primary weapon", "on foot / ship"),
    _b("3", "secondary weapon", "on foot / ship"),
    _b("4", "gadget / medpen", "on foot"),
    _b("5", "multitool", "on foot"),
]


def _defaults():
    by_action = {b.action: b.label for b in LABELS if b.action}
    by_combo = {b.combo: b.label for b in LABELS}
    out, known = [], set()
    for amap, rows in gamebinds.BINDS.items():
        for combo, actions in rows:
            known.add(combo)
            for a in actions.split():
                out.append(Bind(combo, by_action.get(a) or _words(a), amap.replace("_", " "), a, True))
    # what the profile doesn't list: Esc, the console, a screenshot
    out += [b for b in LABELS if b.combo not in known and b.context == "everywhere"]
    # the readable name first where a key has several actions
    named = {b.label for b in LABELS}
    out.sort(key=lambda b: (b.combo, b.label not in named and b.label != by_combo.get(b.combo)))
    return out


def _words(action):
    a = action[2:] if action.startswith(("v_", "o_", "w_")) else action
    return a.replace("_", " ")


DEFAULTS = _defaults()


def read_actionmaps(path):
    """Your keyboard binds from actionmaps.xml: [Bind], [] when the file is
    missing or unreadable."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return []
    out = []
    for amap in root.iter("actionmap"):
        for action in amap.findall("action"):
            name = action.get("name") or ""
            for rb in action.findall("rebind"):
                inp = (rb.get("input") or "").strip()
                if not inp.startswith("kb"):
                    continue
                combo = inp.split("_", 1)[1] if "_" in inp else ""
                if not combo.strip():          # "kb1_ " clears the bind
                    out.append(Bind("", "", amap.get("name", ""), name, True, "cleared"))
                    continue
                try:
                    canon = keynames.canonical(combo)
                except keynames.ComboError:
                    log.debug("actionmaps: can't read %r (%s)", inp, name)
                    continue
                out.append(Bind(canon, _label(name), amap.get("name", "").replace("_", " "),
                                name, True, "yours"))
    return out


def _label(action):
    """'v_toggle_landing_system' -> 'toggle landing system'; a default's
    label when there's one for that action."""
    for b in DEFAULTS:
        if b.action and b.action == action:
            return b.label
    return _words(action)


def effective(actionmaps_path=None):
    """The binds in force: the defaults, less the actions you rebound or
    cleared, plus your binds."""
    yours = read_actionmaps(actionmaps_path) if actionmaps_path else []
    moved = {b.action for b in yours if b.action}
    binds = [b for b in DEFAULTS if not (b.action and b.action in moved)]
    binds += [b for b in yours if b.source == "yours"]
    return binds, len([b for b in yours if b.source == "yours"])
