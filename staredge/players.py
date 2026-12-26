"""How many players are on your shard and server, read when you ask.

The game sends no player counts, but `r_displayinfo 3` in its console prints
them at the top right of the screen:

  Server: pub-euw1b-sc-alpha-500-13459838-game-218, restarts 0, pop. [shard 51, srv 6]

The refresh button or hotkey (commands.py: hud.players) looks there with OCR.
When the line isn't on the screen it opens the console, types that command,
closes the console, takes a picture and types `r_displayinfo 0`: about 2 s.

Apart from the Stream Decks' keys this is the only thing StarEdge types into the
game. It happens only when you ask for it (opening the Stream Deck's HUD page asks
once per server) and only while the game window has the keyboard.
"""
import logging
import threading
import time

from . import platform as plat

log = logging.getLogger(__name__)

LEVEL = 3                        # the r_displayinfo level that shows "pop."
BOX = (0.70, 0.0, 1.0, 0.40)     # top right of the window, where it prints
SETTLE_S = 0.2                   # console open / close animation
DRAW_S = 0.45                    # after the command: the info drawn
FOCUS_S = 10.0                   # wait this long for the game to be clicked
MODS_S = 4.0                     # and for the hotkey's Ctrl to be let go

busy = False
error = None                     # why the last try failed (short), or None
_lock = threading.Lock()
_typist = _can = None


def note():
    """A few words for where the counts go while there are none (or None)."""
    from . import serverhud
    if busy:
        return "reading…"
    if not can_read():
        return "needs OCR"
    if not serverhud.connected():
        return "no server"
    return _error() or "press to read"


def _error():
    """Why the last try failed, unless that's over: it's asked on a server."""
    return None if error in ("not on a server", "game not running") else error


OLD_S = 15 * 60                  # counts older than this: say how to read them again


def hint():
    """For the server panel, while on a server: how to get the counts when
    there are none or they're old; None when there's nothing to say."""
    from . import edgectl, hotkeys, keynames, serverhud
    pl = serverhud.players
    if not serverhud.connected() or (pl and time.time() - pl["at"] < OLD_S and not _error() and not busy):
        return None
    if not can_read():
        return "Player counts need screen reading (OCR), which isn't installed."
    if busy:
        return "Reading the player counts…"
    combo = hotkeys.load().get("hud.players")
    ways = [keynames.display(combo)] if combo else []
    ways.append("REFRESH on the Edge's HUD page" if edgectl.active else "the button on StarEdge's Status tab")
    how = " or ".join(ways)
    if _error():
        return f"Player counts: {error}. Try again with {how}."
    if pl:
        return f"These player counts are old: {how} reads them again."
    return (f"No player counts yet. Get them with {how}: it runs r_displayinfo {LEVEL} in the game's "
            "console for a moment. They don't update by themselves, so repeat it for up-to-date numbers.")


def can_read():
    """OCR is in this build (looked up once)."""
    global _can
    if _can is None:
        from .ocr import shared
        _can = shared().available()
    return _can


def _wait(ok, seconds):
    end = time.monotonic() + seconds
    while not ok():
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def _look(window, engine, scales=(1, 2)):
    """The counts from the screen as it is now, or None."""
    from . import ocr
    img = window.grab(BOX)
    if img is None:
        return None
    for k in scales:
        im = img if k == 1 else img.resize((img.width * k, img.height * k))
        got = ocr.players([t for t, sc, _ in engine.read(im) if sc >= 0.5])
        if got:
            return got
    return None


def _console(typist, command):
    """Open the console, run `command`, close it."""
    typist.key("grave")
    time.sleep(SETTLE_S)
    typist.text(command)
    typist.key("enter")
    time.sleep(0.1)
    typist.key("grave")
    time.sleep(SETTLE_S)


def read_now(window, engine, typist):
    """The whole sequence (blocking): the counts, or None with `error` set.
    `typist`: a function returning the platform's Typist."""
    global error
    from . import serverhud
    if not _wait(lambda: window.focused() is True, 0.3):
        error = "click the game"
        if not _wait(lambda: window.focused() is True, FOCUS_S):
            return None
        error = None
        time.sleep(0.3)
    serverhud.hide_all(True)                 # our panels can be in that corner
    try:
        time.sleep(0.3)                      # the overlay looks five times a second
        got = _look(window, engine, (1,))
        if got:                              # you have it on already: nothing to type
            return got
        try:
            keys = typist()
        except Exception as e:
            log.warning("players: can't type the command: %s", e)
            error = "can't type (see log)"
            return None
        if not _wait(lambda: not keys.mods_held(), MODS_S):
            error = "let go of Ctrl"
            return None
        if window.focused() is not True:
            error = "click the game"
            return None
        try:
            _console(keys, f"r_displayinfo {LEVEL}")
            time.sleep(DRAW_S)
            shots = [window.grab(BOX)]
            time.sleep(0.15)
            shots.append(window.grab(BOX))
        finally:
            if window.focused() is True:     # never into another window
                _console(keys, "r_displayinfo 0")
            else:
                log.warning("players: the game lost the keyboard; r_displayinfo may still be on")
    finally:
        serverhud.hide_all(False)
    shots = [s for s in shots if s is not None]
    if not shots:
        error = "can't see the game"
        return None

    class Kept:                              # the pictures, read after the game is free again
        def __init__(self, img):
            self.img = img

        def grab(self, _box):
            return self.img
    for scales in ((1,), (2,)):
        for img in shots:
            got = _look(Kept(img), engine, scales)
            if got:
                return got
    error = "not found on screen"
    return None


def _make_typist():
    global _typist
    if _typist is None:
        if not hasattr(plat, "Typist"):
            raise RuntimeError("not on this system")
        _typist = plat.Typist()
    return _typist


def request(app, on_done=None):
    """Start a read in the background; False when one is running or it can't.
    on_done(counts or None) is called on the reader's thread."""
    global busy, error
    from . import ocr, serverhud
    s = app.state.snapshot()
    if app.args.demo:
        serverhud.set_players(s.screen.get("players") or {"shard": 412, "server": 58})
        if on_done:
            on_done(serverhud.players)
        return True
    engine = ocr.shared()
    error = ("needs OCR" if not can_read() else
             "game not running" if not s.live else
             "not on a server" if not serverhud.connected() else None)
    if error:
        if on_done:
            on_done(None)
        return False
    with _lock:
        if busy:
            return False
        busy = True

    def run():
        global busy
        got = None
        try:
            from .screen import GameWindow
            got = read_now(GameWindow(), engine, _make_typist)
            if got:
                serverhud.set_players(got)
                log.info("players: shard %d, server %d", got["shard"], got["server"])
            else:
                log.info("players: no reading (%s)", error)
        except Exception:
            log.exception("players: reading failed")
            _fail("failed (see log)")
        finally:
            busy = False
            serverhud.write()
            if on_done:
                on_done(got)
    threading.Thread(target=run, daemon=True, name="players").start()
    return True


def _fail(why):
    global error
    error = why
