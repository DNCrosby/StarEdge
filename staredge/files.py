"""Small files that StarEdge's window and its overlay share, or that must
never be left half written.

Windows refuses to replace a file while anyone has it open, the overlay
reading it or a virus scanner looking at it ("Access is denied"), and to open
one that is just being replaced. Both last milliseconds: try again.

The same file is in StarEdge and SC_StreamDeckTelemetry: change both.
"""
import os
import time

TRIES, WAIT_S = 12, 0.01             # about 0.1 s in all: the window's thread waits here


def _patiently(do):
    for left in range(TRIES - 1, -1, -1):
        try:
            return do()
        except PermissionError:
            if not left:
                raise
            time.sleep(WAIT_S)


def write(path, text):
    """Write the file in one go, its folder too: readers see the old one or
    the new one. OSError when it can't be done."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    _patiently(lambda: tmp.write_text(text))
    _patiently(lambda: os.replace(tmp, path))


def read(path):
    """The file's text."""
    return _patiently(path.read_text)
