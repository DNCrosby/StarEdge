# StarEdge on Linux

For Nobara, Bazzite, Fedora and other distributions, on KDE Plasma
(Wayland or X11) or GNOME. Star Citizen runs under Wine (LUG's helper
script, Lutris, ...).

## Install the download

Unpack `StarEdge-…-linux-x64.tar.gz` anywhere, for example in `~/Apps`, then:

```bash
cd ~/Apps/StarEdge
./StarEdge                         # run it
./install-desktop.sh               # application menu entry
./install-desktop.sh --autostart   # ...and start in the tray at login
```

It needs no Python. Hotkeys need access to the keyboards (below); the udev
rules file is in the folder too. `./install-desktop.sh --remove` takes the
menu entry out again before you delete the folder.

## Install from source

```bash
git clone <this repo> StarEdge && cd StarEdge && git checkout linux
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements-linux.txt
.venv/bin/pip install -r requirements-ocr.txt      # optional: OCR
tools/linux/install-desktop.sh                      # application menu entry
tools/linux/install-desktop.sh --autostart          # ...and start in the tray at login
./staredge.sh                                       # or StarEdge in the menu
```

**Bazzite** (and other Fedora Atomic images) has no compiler, so pip may not
build `evdev`; install the prebuilt one instead:
`.venv/bin/pip install evdev-binary python-xlib` (then the rest of
`requirements.txt`).

## Hotkeys: reading the keyboard

StarEdge reads the keyboards directly (`/dev/input/event*` through evdev),
next to the game. That works on Wayland and X11, whichever window has
focus, without asking the desktop, and **the game gets the keys too**: a
hotkey that is also a game bind does both (the Hotkeys tab warns).

Your user needs read access to the keyboards. The Status tab says whether it
has it ("keyboards readable for hotkeys"). If not, one of:

- **udev rule** (no log-out needed; the logged-in user only):

  ```bash
  sudo cp tools/linux/70-staredge-keyboards.rules /etc/udev/rules.d/
  sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=input
  ```

- **input group** (then log out and in):

  ```bash
  sudo usermod -aG input "$USER"
  ```

  On Bazzite / Fedora Atomic the group lives in `/usr/lib/group`, so copy it
  first: `grep -E '^input:' /usr/lib/group | sudo tee -a /etc/group`.

Either way any program you run can read your keystrokes, so only do it on
your own PC. (Nobara already gives the logged-in user access to some input
devices; check the Status tab before changing anything.)

The player-count refresh types `r_displayinfo` into the game's console through
a virtual keyboard, which needs `/dev/uinput`; the udev rule above gives access
to that too (on many desktops, Steam's rules already do). The Stream Decks' keys need it as
well, and the rules file gives access to the decks themselves.

Hotkeys follow key positions: evdev reports physical keys, named as on a US
keyboard.

KDE Plasma and the kernel keep some combos for themselves; the Hotkeys tab
marks them as conflicts: Ctrl+Alt+F1 … F12 (switch to a text console),
Ctrl+F1 … F4 (switch desktops), Ctrl+Alt+Esc (kill a window), Ctrl+Alt+L
(lock), Ctrl+Alt+Del, Alt+Tab, Alt+F4, Meta combos and more
(`reserved_combos()` in `staredge/platform/linux.py`).

## The game window and the overlay

The game is an X11 window (XWayland on a Wayland desktop). StarEdge finds it
by its WM_CLASS (`starcitizen.exe`) with python-xlib, for the overlay's
place, focus, and OCR grabs. The overlay itself is an X11 override-redirect
window (`QT_QPA_PLATFORM=xcb`): no frame, always above the game, clicks go
through. Use borderless windowed in game.

## Starting the game

**Launch Star Citizen** (Status tab) runs your LUG launch script
(`~/Games/star-citizen/sc-launch.sh`, or the one set under Options) with
`GRPC_CLIENT_SERVER_ENABLED=true` and `GRPC_CLIENT_SERVER_PORT=2942` added.
The script closes every Wine program first, so the button is off while the
game runs. The Status tab reads the running launcher's environment
(`/proc/<pid>/environ`) and says when it was started without them: quit it
completely and launch from StarEdge.

To start it another way, put the two `export` lines in the launch script.

## The Edge screen

On Linux the Edge is an ordinary monitor (iCUE widgets don't run). StarEdge
finds it by its model name (`XENEON EDGE`), else by its 2560×720 size, or use
the screen picked under Options. The window never takes keyboard focus, even
when touched; on KDE Plasma (Wayland) that needs a window rule, which the button
**Set up touch on the Edge** on the Status tab adds. StarEdge also tells KDE
which screen the touch panel belongs to when it starts, if none is set: touches
can land on another monitor otherwise (System Settings > Touchscreen).

## A bar on another monitor

Options > Xeneon Edge > *Show the Edge's pages* can put them on any monitor
as a bar (see the README). With *Keep the desktop for other windows*, Wayland
doesn't let a window put itself at an exact place, so StarEdge then runs on
XWayland (as the overlay always does) and marks the bar as a dock panel with
a strut: KDE Plasma keeps maximized windows clear of its strip, like a
taskbar. *Black out the rest* runs full screen on that monitor and works on
Wayland as is.

## Coming from sc-deck

StarEdge drives the Stream Decks itself now, so sc-deck isn't needed any more
([STREAMDECK.md](STREAMDECK.md)). The first run copies sc-deck's settings (`~/.config/sc-deck`: fleet and
removed contracts, night lighting, maps, OCR regions) and caches into
StarEdge's folders. Don't run both at the same time: each would put a window on
the Edge, and StarEdge leaves the decks alone while sc-deck has them.
