"""Binds the shield-face keys the decks send (layout.BINDS shield_*) in Star
Citizen, which ships them without a key.

It adds a keyboard rebind for each to the channel's actionmaps.xml and keeps
your other binds; a copy of the file is saved next to it first. The game
writes the file when it exits, so only with the game closed. By hand: Options >
Keybindings > Spaceship - Defensive.
"""
import shutil
import time
import xml.etree.ElementTree as ET

from .. import paths
from .layout import BINDS, SHIELD_FACE_ACTIONS

ACTIONMAP = "spaceship_defensive"


def _sc_key(combo):
    """The game's name for a combo: 'lctrl+kp8' -> 'lctrl+np_8'."""
    return "+".join("np_" + p[2:] if p.startswith("kp") and p[2:].isdigit() else p
                    for p in combo.split("+"))


def _plan(path):
    """(the file with the binds in it, [(action, old input, new input)])."""
    tree = ET.parse(path)
    profile = tree.getroot().find("ActionProfiles")
    if profile is None:
        raise RuntimeError(f"no ActionProfiles in {path}")
    amap = next((m for m in profile.findall("actionmap") if m.get("name") == ACTIONMAP), None)
    if amap is None:
        amap = ET.SubElement(profile, "actionmap", name=ACTIONMAP)
    changes = []
    for bind, action in SHIELD_FACE_ACTIONS.items():
        want = "kb1_" + _sc_key(BINDS[bind])
        act = next((a for a in amap.findall("action") if a.get("name") == action), None)
        if act is None:
            act = ET.SubElement(amap, "action", name=action)
        kb = next((r for r in act.findall("rebind") if r.get("input", "").startswith("kb1_")), None)
        old = kb.get("input") if kb is not None else None
        if old == want:
            continue
        if kb is None:
            ET.SubElement(act, "rebind", input=want)
        else:
            kb.set("input", want)
        changes.append((action, old, want))
    return tree, changes


def _path(channel):
    path = paths.actionmaps(channel)
    if not path.exists():
        raise RuntimeError(f"{path} not found: start the game once, so that it makes it.")
    return path


def missing(channel):
    """[(action, old input or None, new input)] that bind() would write."""
    return _plan(_path(channel))[1]


def bind(channel):
    """Write them; returns the backup's path (None: they were bound already)."""
    if paths.running_game_channel():
        raise RuntimeError("Star Citizen is running and would undo this when it exits. Close it first.")
    path = _path(channel)
    tree, changes = _plan(path)
    if not changes:
        return None
    backup = path.with_name(f"actionmaps.xml.staredge-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(path, backup)
    ET.indent(tree, space=" ")
    tmp = path.with_name("actionmaps.xml.tmp")
    tree.write(tmp, encoding="utf-8", xml_declaration=False)
    tmp.replace(path)
    return backup
