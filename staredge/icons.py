"""Material Design Icons by name, from an installed Nerd Font (optional).

Nerd Fonts include the Material Design Icons set (glyphs named
"md-<name>"). The overlay draws a few and the Stream
Decks' keys many; without the font they show text only.
The platform backend finds the font (fc-match on Linux, the Fonts folders on
Windows).
"""
import logging
from functools import lru_cache

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def font_path():
    from .platform import find_nerd_font
    return find_nerd_font()


@lru_cache(maxsize=1)
def _codepoints():
    path = font_path()
    if not path:
        log.info("no Nerd Font found: text without icons on the overlay and the Stream Decks")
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


@lru_cache(maxsize=64)
def font(size):
    """For drawing glyph()'s characters with Pillow; only when there is one."""
    from PIL import ImageFont
    return ImageFont.truetype(font_path(), size)
