"""The operating system's part of StarEdge, behind one set of names.

Each platform branch carries one backend module:

    linux.py     (branch linux)      evdev hotkeys, X11 game window
    windows.py   (branch windows11)  RegisterHotKey, Win32 game window

A backend provides:

    NAME                      "linux" / "windows"
    HOTKEYS_PASS_THROUGH      True: the game also gets a hotkey's keys (Linux
                              reads the keyboard beside the game); False: the
                              hotkey is taken before the game sees it (Windows)
    dirs(app)                 (config, state, cache) folders
    default_game_roots()      [Path] where Star Citizen usually is
    find_processes(exe)       [(pid, command line or exe path)]
    process_env(pid)          {name: value}, or None when it can't be read
    HotkeyListener(on_combo)  .set_bindings({combo}) .start() .stop()
                              .status (text) .errors ({combo: why})
                              .pause(on) while a hotkey is being recorded
    GameWindow()              .window() .rect() .size() .focused() .grab(box)
                              (the overlay follows it; OCR reads it)
    combo_from_qt(event)      the hotkey a Qt key press means, as the listener
                              would see it (the recorder in the control window)
    reserved_combos()         {combo: what the desktop or another program does}
    overlay_qpa()             Qt platform plugin for the overlay, or None
    place_window(widget, x, y)  move a top-level window to screen pixels
    find_nerd_font()          path of a Nerd Font (icons in the overlay) or None
    open_path(path)           show a file or folder in the desktop's app
    launch_game(settings, env)  start the game with these environment settings
    launch_notes(settings)    [text] about how the game is started here
    setup_checks(settings)    [(ok, text)] for the control window

Optional: KeySender() -> .press(combo, hold, gap) .close(), for the Stream
Decks (without it their keys only show things); deck_rival() -> what else is
using the decks, or None; app_qpa(settings) -> Qt platform plugin for the whole app or None;
reserve_bar(widget, dock) / release_bar(widget): keep other windows out of a
bar's strip (dock: top / bottom / left / right; called before it shows);
check_place(widget, screen, fix) -> what's wrong with the Edge's pages on their
screen, or "" (Windows: on another monitor, or covered);
migrate(config_dir, cache_dir) on the first run (Linux brings
sc-deck's settings over), setup_actions() -> [(button label, fn)] for the
Status tab (fn returns a message or None).

Combos are keynames' canonical text ("ctrl+alt+1").
"""
import sys

if sys.platform == "win32":
    _MOD, _BRANCH = "windows", "windows11"
else:
    _MOD, _BRANCH = "linux", "linux"

try:
    if _MOD == "windows":
        from .windows import *  # noqa: F401,F403
        from . import windows as backend  # noqa: F401
    else:
        from .linux import *  # noqa: F401,F403
        from . import linux as backend  # noqa: F401
except ModuleNotFoundError as e:
    if e.name != f"{__name__}.{_MOD}":
        raise
    raise SystemExit(
        f"StarEdge: no {_MOD} backend in this checkout. The main branch is the shared "
        f"core only: check out the '{_BRANCH}' branch to run on this system.") from None
