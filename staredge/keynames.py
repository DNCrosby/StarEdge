"""Key names and combos, one spelling for every part of StarEdge.

A combo is modifiers and one key joined by "+": "ctrl+alt+1", "lshift+minus".
Canonical text is lower case, modifiers first in the order ctrl, alt, shift,
meta. Hotkeys use the side-less modifiers (ctrl: either Ctrl key); Star
Citizen's own binds can name a side (lalt, rctrl).

Accepted on input and turned into the canonical names: what people type
("Ctrl+Alt+1", "Win+F", "PageUp", "`"), sc-deck's older names ("kp8", "["), and
Star Citizen's actionmaps names ("np_8", "lbracket", "escape").
"""
import re

MODS = ("ctrl", "alt", "shift", "meta")
SIDED = {"lctrl": "ctrl", "rctrl": "ctrl", "lalt": "alt", "ralt": "alt",
         "lshift": "shift", "rshift": "shift", "lmeta": "meta", "rmeta": "meta"}

KEYS = (
    [chr(c) for c in range(ord("a"), ord("z") + 1)]
    + [str(d) for d in range(10)]
    + [f"f{n}" for n in range(1, 25)]
    + [f"kp{d}" for d in range(10)]
    + ["kpplus", "kpminus", "kpmultiply", "kpdivide", "kpenter", "kpdecimal",
       "space", "tab", "enter", "esc", "backspace", "insert", "delete", "home", "end",
       "pgup", "pgdn", "up", "down", "left", "right",
       "grave", "minus", "equal", "lbracket", "rbracket", "backslash", "semicolon",
       "apostrophe", "comma", "period", "slash",
       "capslock", "numlock", "scrolllock", "pause", "printscreen", "menu"]
)
POINTER = ("mouse1", "mouse2", "mouse3", "mouse4", "mouse5", "wheelup", "wheeldown")
_KEYSET = set(KEYS) | set(POINTER)

ALIASES = {
    # modifiers
    "control": "ctrl", "ctl": "ctrl", "option": "alt", "opt": "alt", "altgr": "ralt",
    "win": "meta", "windows": "meta", "super": "meta", "cmd": "meta", "command": "meta",
    "lwin": "lmeta", "rwin": "rmeta", "lsuper": "lmeta", "rsuper": "rmeta",
    "leftctrl": "lctrl", "rightctrl": "rctrl", "leftalt": "lalt", "rightalt": "ralt",
    "leftshift": "lshift", "rightshift": "rshift",
    # keys
    "escape": "esc", "return": "enter", "spacebar": "space", "bksp": "backspace",
    "back": "backspace", "ins": "insert", "del": "delete",
    "pageup": "pgup", "pagedown": "pgdn", "page_up": "pgup", "page_down": "pgdn",
    "pg_up": "pgup", "pg_dn": "pgdn",
    "uparrow": "up", "downarrow": "down", "leftarrow": "left", "rightarrow": "right",
    "`": "grave", "~": "grave", "tilde": "grave", "backquote": "grave",
    "-": "minus", "_": "minus", "=": "equal", "equals": "equal",
    "[": "lbracket", "]": "rbracket", "leftbracket": "lbracket", "rightbracket": "rbracket",
    "\\": "backslash", ";": "semicolon", "'": "apostrophe", "quote": "apostrophe",
    ",": "comma", "<": "comma", ".": "period", ">": "period", "dot": "period", "/": "slash",
    "caps": "capslock", "scroll": "scrolllock", "scrolllock": "scrolllock",
    "print": "printscreen", "prtsc": "printscreen", "sysrq": "printscreen", "apps": "menu",
    # Star Citizen's numpad names (actionmaps.xml)
    "np_add": "kpplus", "np_subtract": "kpminus", "np_multiply": "kpmultiply",
    "np_divide": "kpdivide", "np_enter": "kpenter", "np_period": "kpdecimal",
    # keypad spelled out
    "num+": "kpplus", "num-": "kpminus", "num*": "kpmultiply", "num/": "kpdivide",
    "numenter": "kpenter", "num.": "kpdecimal",
    "mwheel_up": "wheelup", "mwheel_down": "wheeldown",
}
_NUMPAD = re.compile(r"^(?:np_?|kp_?|num ?|numpad ?)(\d)$")

DISPLAY = {
    "ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "meta": "Win/Meta",
    "lctrl": "LCtrl", "rctrl": "RCtrl", "lalt": "LAlt", "ralt": "RAlt",
    "lshift": "LShift", "rshift": "RShift", "lmeta": "LWin", "rmeta": "RWin",
    "esc": "Esc", "enter": "Enter", "space": "Space", "tab": "Tab", "backspace": "Backspace",
    "insert": "Insert", "delete": "Delete", "home": "Home", "end": "End",
    "pgup": "PgUp", "pgdn": "PgDn", "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "grave": "`", "minus": "-", "equal": "=", "lbracket": "[", "rbracket": "]",
    "backslash": "\\", "semicolon": ";", "apostrophe": "'", "comma": ",", "period": ".",
    "slash": "/", "capslock": "CapsLock", "numlock": "NumLock", "scrolllock": "ScrollLock",
    "pause": "Pause", "printscreen": "PrintScreen", "menu": "Menu",
    "kpplus": "Num +", "kpminus": "Num -", "kpmultiply": "Num *", "kpdivide": "Num /",
    "kpenter": "Num Enter", "kpdecimal": "Num .",
    "mouse1": "Mouse 1", "mouse2": "Mouse 2", "mouse3": "Mouse 3",
    "mouse4": "Mouse 4", "mouse5": "Mouse 5", "wheelup": "Wheel up", "wheeldown": "Wheel down",
}


class ComboError(ValueError):
    pass


def name(part):
    """One part of a combo in its canonical name, or ComboError."""
    p = part.strip().lower()
    if not p:
        raise ComboError("empty key name")
    p = ALIASES.get(p, p)
    m = _NUMPAD.match(p)
    if m:
        return "kp" + m.group(1)
    if p in MODS or p in SIDED or p in _KEYSET:
        return p
    raise ComboError(f"unknown key {part.strip()!r}")


def parse(text):
    """(modifiers, key) from combo text. Modifiers are a tuple in canonical
    order, each 'ctrl' or a sided 'lctrl'; the key is never a modifier, except
    a combo of modifiers only, whose last one is taken as the key."""
    if text is None:
        raise ComboError("no combo")
    s = text.strip()
    # "+" itself as a key: "ctrl++" or a trailing "plus"
    parts = [p for p in re.split(r"\s*\+\s*", s)] if s else []
    if s.endswith("++"):
        parts = parts[:-2] + ["kpplus"]
    parts = [p for p in parts if p != ""]
    if not parts:
        raise ComboError("empty combo")
    names = [name(p) for p in parts]
    key = names[-1]
    mods = names[:-1]
    if key in MODS or key in SIDED:
        if any(n not in MODS and n not in SIDED for n in mods):
            raise ComboError(f"{text!r}: the key must come last")
    for m in mods:
        if m not in MODS and m not in SIDED:
            raise ComboError(f"{text!r}: only one key, after the modifiers")
    seen, out = set(), []
    for m in sorted(mods, key=lambda m: MODS.index(SIDED.get(m, m))):
        base = SIDED.get(m, m)
        if base in seen:
            raise ComboError(f"{text!r}: {base} given twice")
        seen.add(base)
        out.append(m)
    return tuple(out), key


def canonical(text):
    """Canonical combo text ('Ctrl+Alt+1' -> 'ctrl+alt+1')."""
    mods, key = parse(text)
    return "+".join(mods + (key,))


def generic(mods):
    """Modifiers without sides: ('lalt', 'ctrl') -> frozenset({'alt', 'ctrl'})."""
    return frozenset(SIDED.get(m, m) for m in mods)


def hotkey(text):
    """Canonical text for a hotkey: side-less modifiers, a keyboard key."""
    mods, key = parse(text)
    if key in POINTER:
        raise ComboError("hotkeys take keyboard keys (not mouse buttons)")
    if key in MODS or key in SIDED:
        raise ComboError("a hotkey needs a key besides the modifiers")
    g = generic(mods)
    return "+".join([m for m in MODS if m in g] + [key])


def display(text):
    """'ctrl+alt+kp1' -> 'Ctrl+Alt+Num 1'."""
    try:
        mods, key = parse(text)
    except ComboError:
        return text
    def one(n):
        if n in DISPLAY:
            return DISPLAY[n]
        if n.startswith("kp") and n[2:].isdigit():
            return "Num " + n[2:]
        return n.upper()
    return "+".join(one(n) for n in mods + (key,))
