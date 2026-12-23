"""What the fitted mining laser can crack, for the mining page's dials.

A rock charges only while the power reaching it beats what its mass soaks up:
    laser power * throttle * (1 - resistance) > mass / 5
(the community's formula: peacefroggaming, uverse, scminer; CIG hasn't
published one). Resistance is the HUD's, with the laser's own effect in it.
Checked on LIVE 5.0 with an Arbor MH1: 4,817 at 61 % and 9,223 at 41 % need
2,470 and 3,126, over its 2,340, and the game calls both IMPOSSIBLE.

Laser powers: api.star-citizen.wiki, 4.10.3-LIVE. A patch can change them.
"""
import difflib
import re

POWER = {
    "Arbor MH1": 2340, "Arbor MH2": 2900, "Helix I": 3900, "Helix II": 4930,
    "Hofstede-S1": 2600, "Hofstede-S2": 4060, "Impact I": 2600, "Impact II": 4060,
    "Klein-S1": 3120, "Klein-S2": 4350, "Lancet MH1": 3120, "Lancet MH2": 4350,
    "Pitman": 3900,
}
MASS_DIVISOR = 5
EASY = 0.7               # needing up to this share of full power: green, over it amber
_BONUS = re.compile(r"laser\s*power\s*\(\s*([-+\u2212])\s*(\d{1,3})\s*%", re.I)


def _key(name):
    """Letters and digits only, 1 / l read as I ('ARBOR MHl' is MH1)."""
    return re.sub(r"[^A-Z0-9]", "", name.upper()).replace("1", "I").replace("L", "I")


_KEYS = {_key(n): n for n in POWER}


def laser_name(texts):
    """The fitted laser from the HUD's 'ARBOR MH1 MINING LASER', or None."""
    for t in texts:
        k = _key(t)
        end = k.find(_key("MINING LASER"))
        if end <= 0:
            continue
        k = k[:end]
        if k in _KEYS:
            return _KEYS[k]
        near = difflib.get_close_matches(k, _KEYS, 2, 0.85)
        # a slip that fits two sizes of one laser (MH1 / MH2) isn't guessed at
        if len(near) == 1:
            return _KEYS[near[0]]
    return None


def module_bonus(texts):
    """The modules' laser power effect (0.35 for +35 %) from the HUD's MINING
    MODULES list, top to bottom; those marked OFFLINE don't count."""
    total, offline = 0.0, False
    for t in texts:
        u = t.upper().replace(" ", "")
        if "MODULE" in u and "MODULES" not in u:
            offline = False
        elif difflib.SequenceMatcher(None, u, "OFFLINE").ratio() > 0.8:
            offline = True
        m = _BONUS.search(t)
        if m and not offline:
            total += int(m[2]) / 100 * (-1 if m[1] != "+" else 1)
    return total


def power(name, bonus=0.0):
    p = POWER.get(name)
    return p * (1 + (bonus or 0.0)) if p else None


def needed(mass, resistance):
    """Laser power that just charges the rock (inf at 100 % resistance)."""
    return mass / MASS_DIVISOR / (1 - resistance) if resistance < 1 else float("inf")


def resistance_limit(mass, watts, share=1.0):
    """The most resistance `share` of `watts` can beat at this mass (can be
    under 0: too heavy even then)."""
    return 1 - mass / MASS_DIVISOR / (watts * share)
