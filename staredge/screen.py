"""The Star Citizen window: find it, its place on screen, focus, pixels.

The work is the platform backend's (X11 on Linux, Win32 on Windows); this
module keeps the names the rest of StarEdge uses.
"""
from .platform import GameWindow  # noqa: F401


def is_blank(img, threshold=4):
    """All (nearly) black: the window is there but the capture shows nothing,
    as happens with some fullscreen presentation paths."""
    lo, hi = img.convert("L").getextrema()
    return hi <= threshold
