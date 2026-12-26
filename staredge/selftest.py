"""Does this build work: `StarEdge self-test REPORT [--ocr]`.

For the packaged builds (tools/package/build.py), where a missing library or
data file only shows when it's used. Draws the Edge, loads the platform
backend and what telemetry and the overlay need, and with --ocr reads a
number off a picture. Writes a report; exit code 1 when something fails.
"""
import os
import sys
import time
import traceback
from pathlib import Path


def _backend():
    from . import platform as plat
    listener = plat.HotkeyListener(lambda combo: None)
    listener.set_bindings({"ctrl+alt+shift+f11"})
    listener.start()
    status = listener.status
    listener.stop()
    plat.GameWindow()
    return f"{plat.NAME}; hotkeys: {status}"


def _edge():
    from .edge import View, render
    from .state import GameState
    view = View()
    view.update(GameState().snapshot())
    img = render(view)
    if img.isNull():
        raise RuntimeError("nothing drawn")
    return f"drawn {img.width()}x{img.height()}"


def _windows():
    from . import commands, control, edge_pages, overlay  # noqa: F401
    overlay.ServerPainter()
    return f"{len(commands.COMMANDS)} commands"


def _fonts():
    from PySide6.QtGui import QFontDatabase
    if "DejaVu Sans" not in QFontDatabase.families():
        raise RuntimeError("DejaVu Sans missing")
    return "DejaVu Sans"


def _telemetry():
    import grpc
    from google.protobuf import descriptor_pb2, descriptor_pool  # noqa: F401
    from . import telemetry  # noqa: F401
    grpc.insecure_channel("127.0.0.1:1").close()
    return f"grpc {grpc.__version__}"


def _https():
    import ssl
    n = len(ssl.create_default_context().get_ca_certs())
    if hasattr(sys, "_MEIPASS") and not n:
        raise RuntimeError("no CA certificates found: downloads would fail")
    return f"{ssl.OPENSSL_VERSION}, {n} CA certificates loaded"


def _sound():
    import miniaudio
    from . import sound
    sound.backends = [miniaudio.Backend.NULL]          # no sound card on the build machines
    voice = sound._Voice()
    voice.hit(sound.louder(sound.click(), 50))
    dev = sound._open(voice)
    for _ in range(100):
        if voice.at:
            break
        time.sleep(0.02)
    dev.close()
    if not voice.at:
        raise RuntimeError("nothing was played")
    return f"miniaudio {miniaudio.__version__}"


def _decks():
    """The keys drawn, and the library there; no deck is opened."""
    from StreamDeck.DeviceManager import DeviceManager  # noqa: F401
    from .deck import controller, layout, pictures  # noqa: F401
    from .deck.render import draw_face
    from .state import GameState
    s = GameState().snapshot()
    faces = [k.face(s, None) for k in layout.PAGES["flight"] if type(k).__name__ == "Readout"]
    for f in faces:
        draw_face(f, 96, 96)
    return f"{len(layout.PAGES)} pages"


def _models():
    """The zstd reader for the game's files (item pictures)."""
    from . import gamemodels
    packed = bytes.fromhex("28b52ffd2005290000") + b"hello"
    if gamemodels._unzstd(packed, 5) != b"hello":
        raise RuntimeError("zstd misread")
    return "zstd"


def _ocr():
    from PIL import Image, ImageDraw, ImageFont
    from .ocr import Engine, signature
    from .app import PACKAGE_DIR
    img = Image.new("RGB", (640, 200), (12, 20, 30))
    ImageDraw.Draw(img).text((220, 70), "21,500", fill=(220, 235, 255),
                             font=ImageFont.truetype(str(PACKAGE_DIR / "fonts" / "DejaVuSans.ttf"), 52))
    found = Engine().read(img)
    if signature(found) != 21500:
        raise RuntimeError(f"read {found}")
    return "read 21,500"


def main(argv):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from . import __version__
    from .app import load_fonts
    qapp = QApplication(["StarEdge"])
    load_fonts()
    tests = [_backend, _fonts, _edge, _windows, _telemetry, _https, _sound, _decks, _models]
    if "--ocr" in argv:
        tests.append(_ocr)
    lines, failed = [f"StarEdge {__version__} on {sys.platform}, Python {sys.version.split()[0]}"], 0
    for t in tests:
        try:
            lines.append(f"ok    {t.__name__[1:]}: {t()}")
        except Exception:
            failed += 1
            lines.append(f"FAIL  {t.__name__[1:]}: {traceback.format_exc()}")
    files = [a for a in argv if not a.startswith("--")]
    if files:
        Path(files[0]).write_text("\n".join(lines) + "\n", encoding="utf-8")
    elif sys.stdout is not None:
        print("\n".join(lines))
    del qapp
    return 1 if failed else 0
