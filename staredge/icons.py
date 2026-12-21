"""Material Design Icons by name, from an installed Nerd Font (optional).

Nerd Fonts include the Material Design Icons set (glyphs named
"md-<name>"). The overlay draws a few; without the font it shows text only.
The platform backend finds the font (fc-match on Linux, the Fonts folders on
Windows).
"""
import logging
from functools import lru_cache

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _codepoints():
    from .platform import find_nerd_font
    path = find_nerd_font()
    if not path:
        log.info("no Nerd Font found: the overlay shows text without icons")
        return {}
    try:
        from fontTools.ttLib import TTFont
        cmap = TTFont(path, lazy=True).getBestCmap()
    except Exception as e:          # fontTools missing, or a font it can't read
        log.info("can't read icons from %s: %s", path, e)
        return {}
    return {name[3:]: chr(cp) for cp, name in cmap.items() if name.startswith("md-")}


def glyph(name):
    """The character for icon `name`, or None if there's no such icon."""
    if not name:
        return None
    return _codepoints().get(name.replace("-", "_"))
