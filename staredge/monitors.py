"""Which screen is the Xeneon Edge.

By its name first, then by its ID (Windows, where a monitor's name can be
missing), its 2560 x 720 pixels, and last its shape: a small 32:9 screen, for an
Edge that runs at another resolution. Corsair's other XENEON monitors are
ordinary desktop screens and don't count.

The same file is in StarEdge and SC_StreamDeckTelemetry: change both.
"""
import logging
import sys

log = logging.getLogger(__name__)
PIXELS = (2560, 720)
PNP_ID = "CRXED00"               # the Edge's maker and product code (EDID)


def _name(sc):
    return f"{sc.manufacturer()} {sc.model()} {sc.name()}".lower()


def pixels(sc):
    """(long, short) side in pixels, and how far off that can be: Qt gives the
    scaled size in whole numbers, so at 175 % the Edge comes out as 2560 x 719."""
    g, k = sc.geometry(), sc.devicePixelRatio()
    return max(g.width(), g.height()) * k, min(g.width(), g.height()) * k, k


def _edge_pixels(sc):
    a, b, k = pixels(sc)
    return abs(a - PIXELS[0]) <= k + 0.5 and abs(b - PIXELS[1]) <= k + 0.5


def _wide(sc):
    a, b, _ = pixels(sc)
    return b > 0 and 3.4 <= a / b <= 3.7


def _small(sc):
    mm = sc.physicalSize()
    return 300 <= max(mm.width(), mm.height()) <= 420


def find_edge(screens):
    """The Xeneon Edge among Qt's screens, or None."""
    screens = list(screens)
    ids = _windows_ids(screens)
    for test in (lambda s: "xeneon edge" in _name(s),
                 lambda s: ids.get(s.name()) == PNP_ID,
                 lambda s: "xeneon" in _name(s) and _wide(s),
                 _edge_pixels,
                 lambda s: _wide(s) and _small(s)):
        for sc in screens:
            if test(sc):
                return sc
    return None


def describe(screens):
    """The screens in a line, for the log and the Status tab."""
    out = []
    for s in screens:
        a, b, k = pixels(s)
        name = " ".join(filter(None, (s.manufacturer(), s.model()))) or s.name()
        out.append(f"{name} {a:.0f}x{b:.0f}" + (f" at {k * 100:.0f}%" if k != 1 else ""))
    return ", ".join(out) or "none"


def _windows_ids(screens):
    """{Qt's screen name: 'CRXED00'} on Windows, else {}."""
    if sys.platform != "win32":
        return {}
    try:
        return _read_ids(screens)
    except Exception as e:                   # only one of the ways to find it
        log.info("monitors: can't read their IDs: %s", e)
        return {}


def _read_ids(screens):
    import ctypes
    from ctypes import wintypes

    class Device(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32),
                    ("DeviceString", wintypes.WCHAR * 128), ("StateFlags", wintypes.DWORD),
                    ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]

    # its own copy of the library: argument types set here stay here
    user32 = ctypes.WinDLL("user32")
    user32.MonitorFromPoint.restype = wintypes.HANDLE
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Info)]
    user32.EnumDisplayDevicesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(Device),
                                           wintypes.DWORD]
    out = {}
    for s in screens:
        g, k = s.geometry(), s.devicePixelRatio()     # the corner is in pixels, the size is scaled
        at = wintypes.POINT(int(g.x() + g.width() * k / 2), int(g.y() + g.height() * k / 2))
        info = Info(cbSize=ctypes.sizeof(Info))
        if not user32.GetMonitorInfoW(user32.MonitorFromPoint(at, 2), ctypes.byref(info)):
            continue
        n = 0
        while True:
            dev = Device(cb=ctypes.sizeof(Device))
            if not user32.EnumDisplayDevicesW(info.szDevice, n, ctypes.byref(dev), 0):
                break
            n += 1
            parts = dev.DeviceID.split("\\")          # MONITOR\CRXED00\{4d36e96e-...}\0003
            if dev.StateFlags & 1 and len(parts) > 1:           # in use
                out[s.name()] = parts[1].upper()
                break
    return out
