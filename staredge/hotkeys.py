"""Hotkeys: which combo runs which command, and what each combo steps on.

hotkeys.json in the config folder maps command ids (commands.py) to combos:

    {"hud.server": "ctrl+semicolon", "edge.page1": "ctrl+minus", "contract.remove": ""}

A missing id takes its default; "" leaves the command without a hotkey. The
file is read again when it changes, so edits apply at once.

check() rates each hotkey against Star Citizen's binds (scbinds.py: the
defaults and your actionmaps.xml), the desktop's own shortcuts (the platform
backend's reserved_combos) and the other hotkeys:

    conflict  the exact combo is a game bind, a desktop shortcut, or another
              StarEdge hotkey
    caution   the game binds the same key with some of these modifiers
              (Ctrl+Alt+N against LAlt+N, ATC), or the hotkey has no
              modifier (or Shift only), so typing in chat sets it off
    note      the game binds the key alone (N, landing gear): it may see N
              with your modifiers held; the game keeps N and LAlt+N apart,
              so this is usually fine

On Linux StarEdge reads the keyboard beside the game, so the game gets the
keys too; on Windows a hotkey is taken before the game sees it, so an exact
clash costs you the game's bind while StarEdge runs.
"""
import json
import logging
import os
import time
from dataclasses import dataclass

from . import keynames, scbinds, sound
from .commands import BY_ID, COMMANDS, defaults
from .paths import HOTKEYS_FILE

log = logging.getLogger(__name__)

LEVELS = ("conflict", "caution", "note")
CHECK_S = 1.0


@dataclass(frozen=True)
class Issue:
    level: str          # conflict / caution / note
    text: str


# ---- the file ------------------------------------------------------------
_cache = {"mtime": None, "checked": 0.0, "map": None}


def load(path=None, force=False):
    """{command id: canonical combo or ""}, every command present."""
    path = path or HOTKEYS_FILE
    now = time.monotonic()
    if not force and _cache["map"] is not None and now - _cache["checked"] < CHECK_S:
        return dict(_cache["map"])
    _cache["checked"] = now
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = None
    if force or _cache["map"] is None or mtime != _cache["mtime"]:
        out = defaults()
        if mtime is not None:
            try:
                data = json.loads(path.read_text())
            except (OSError, ValueError) as e:
                log.warning("hotkeys: can't read %s (%s): using the defaults", path, e)
                data = {}
            for cid, combo in (data.items() if isinstance(data, dict) else ()):
                if cid not in BY_ID:
                    log.warning("hotkeys: %s: no such command (ignored)", cid)
                    continue
                if not combo:
                    out[cid] = ""
                    continue
                try:
                    out[cid] = keynames.hotkey(str(combo))
                except keynames.ComboError as e:
                    log.warning("hotkeys: %s = %r: %s (left without a hotkey)", cid, combo, e)
                    out[cid] = ""
        _cache["map"], _cache["mtime"] = out, mtime
    return dict(_cache["map"])


def save(mapping, path=None):
    """Write the hotkeys (only those that differ from the defaults are
    kept, so new defaults reach you)."""
    path = path or HOTKEYS_FILE
    d = defaults()
    data = {cid: combo for cid, combo in mapping.items() if cid in BY_ID and combo != d.get(cid)}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)
    _cache["map"] = None
    return load(path, force=True)


def bindings(mapping):
    """{combo: command id} for the combos in use (the first command wins a
    clash; check() reports it)."""
    out = {}
    for c in COMMANDS:
        combo = mapping.get(c.id)
        if combo and combo not in out:
            out[combo] = c.id
    return out


# ---- checks -----------------------------------------------------------
def _shows(b):
    return b.describe()


def check_one(combo, cid, mapping, game_binds, reserved, passthrough):
    """[Issue] for one hotkey."""
    out = []
    if not combo:
        return out
    try:
        mods, key = keynames.parse(combo)
    except keynames.ComboError as e:
        return [Issue("conflict", f"can't read {combo!r}: {e}")]
    hk = keynames.generic(mods)
    # other StarEdge hotkeys
    for other, oc in mapping.items():
        if other != cid and oc == combo:
            out.append(Issue("conflict", f"also the hotkey for \u201c{BY_ID[other].label}\u201d"))
    # the desktop / other programs
    if combo in reserved:
        out.append(Issue("conflict", reserved[combo]))
    elif "meta" in hk:
        out.append(Issue("caution", "Win / Meta combos belong to the desktop; it may act on this too"))
    # Star Citizen
    for b in game_binds:
        if not b.combo:
            continue
        try:
            bm, bk = keynames.parse(b.combo)
        except keynames.ComboError:
            continue
        if bk != key:
            continue
        g = keynames.generic(bm)
        if g == hk:
            if passthrough:
                out.append(Issue("conflict", f"Star Citizen binds this: {_shows(b)}. "
                                             "The game gets the keys too, so both happen."))
            else:
                out.append(Issue("conflict", f"Star Citizen binds this: {_shows(b)}. "
                                             "StarEdge takes the combo first, so that game "
                                             "bind won't work while StarEdge runs."))
        elif g < hk and g:
            extra = "+".join(keynames.DISPLAY[m] for m in keynames.MODS if m in hk - g)
            if passthrough:
                out.append(Issue("caution", f"Star Citizen binds {_shows(b)}. With {extra} also "
                                            "held the game may still read it as that."))
            else:
                out.append(Issue("note", f"Star Citizen binds {_shows(b)}; StarEdge takes this "
                                         "combo before the game sees it."))
        elif not g and hk:
            if passthrough:
                out.append(Issue("note", f"the game binds the key alone ({_shows(b)}). It "
                                         "keeps a key and its modified combos apart, so this "
                                         "is usually fine; try it in game."))
    if not hk:
        out.append(Issue("caution", "no modifier: it goes off whenever you press the key, "
                                    "chat and text boxes included"))
    elif hk == {"shift"}:
        out.append(Issue("caution", "Shift only: typing a capital or a symbol sets it off"))
    order = {lvl: i for i, lvl in enumerate(LEVELS)}
    return sorted(out, key=lambda i: order[i.level])


def check(mapping, game_binds, reserved, passthrough):
    """{command id: [Issue], worst first}."""
    return {cid: check_one(combo, cid, mapping, game_binds, reserved, passthrough)
            for cid, combo in mapping.items()}


def worst(issues):
    return issues[0].level if issues else None


def game_binds_for(channel):
    """(binds in force for a channel, how many are your own rebinds)."""
    from .paths import actionmaps
    return scbinds.effective(actionmaps(channel))


# ---- running commands ------------------------------------------------------
class Dispatcher:
    """Runs a command for each hotkey the backend's listener reports. The
    listener calls fire() on its own thread; `post` hands the work to the
    main (Qt) thread."""

    def __init__(self, app, listener, post):
        self.app, self.listener, self.post = app, listener, post
        self.mapping = load()
        self.by_combo = bindings(self.mapping)
        self._seen_mtime = _cache["mtime"]

    def start(self):
        self.listener.set_bindings(set(self.by_combo))
        self.listener.start()

    def reload_if_changed(self):
        """Pick up an edited hotkeys.json (the control window, or by hand)."""
        m = load()
        if m != self.mapping:
            self.mapping = m
            self.by_combo = bindings(m)
            self.listener.set_bindings(set(self.by_combo))
            log.info("hotkeys: reloaded (%d set)", len(self.by_combo))

    def fire(self, combo):
        cid = self.by_combo.get(combo)
        if cid is None:
            return
        sound.play("hotkeys")
        self.post(lambda: self.run(cid, combo))

    def run(self, cid, combo=""):
        c = BY_ID.get(cid)
        if c is None:
            return
        log.info("hotkey %s: %s", keynames.display(combo) if combo else "-", c.label)
        try:
            c.run(self.app)
        except Exception:
            log.exception("hotkey %s (%s) failed", cid, combo)

    def stop(self):
        self.listener.stop()
