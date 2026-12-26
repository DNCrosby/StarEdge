"""The units of measure: metric (as the game has them) unless imperial is
picked in the options.

They're for what an aircraft's instruments show: altitude, radar altitude and
vertical speed, and the speed's km/h or mph. Everything is kept and worked out
in metres and m/s; only what's drawn goes through here. The ship's speed stays
in m/s, and distances in space in km, Mm and Gm, with either.
"""
METRIC, IMPERIAL = "metric", "imperial"
UNITS = ((METRIC, "Metric (m, m/s, km/h)"), (IMPERIAL, "Imperial (ft, ft/s, mph)"))
FEET = 3.28084

_now = METRIC


def use(key):
    """Show these from now on (any thread; the next frame has them)."""
    global _now
    _now = key if key in dict(UNITS) else METRIC


def imperial():
    return _now == IMPERIAL


def factor():
    """What metres, or m/s, are multiplied by to be shown."""
    return FEET if imperial() else 1.0


def height(m):
    """A height in metres, or a speed in m/s, as it's shown; None stays None."""
    return None if m is None else m * factor()


def height_unit():
    return "ft" if imperial() else "m"


def climb_unit():
    return "ft/s" if imperial() else "m/s"


def road_speed(ms):
    """m/s as (number, unit) of the speed people know from the road."""
    return (ms * 2.236936, "mph") if imperial() else (ms * 3.6, "km/h")
