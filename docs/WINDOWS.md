# StarEdge on Windows 11

Also works on Windows 10.

## Install

Download `StarEdge-…-windows-x64-setup.exe` from the
[releases](https://github.com/DNCrosby/StarEdge/releases) and run it. It
installs for your Windows user, without administrator rights, and has
everything inside, Python included.

- **Screen reading (OCR)** is a box to tick. The scan signature panel, the
  mining readout, contract payouts and player counts need it. Run the
  installer again to add or remove it.
- It can add a desktop shortcut and start StarEdge with Windows, in the tray.
- Uninstall it from Windows' settings (Apps). Your StarEdge options stay in
  `%APPDATA%\StarEdge`.

It isn't signed, so SmartScreen may warn the first time: *More info* > *Run
anyway*.

Without installing: unpack `StarEdge-…-windows-x64.zip` (`-ocr` with screen
reading) anywhere and start `StarEdge.exe`.

## Build

Needs Python 3.11 or later. In PowerShell, from the repository (branch
`windows11`):

```powershell
powershell -ExecutionPolicy Bypass -File tools\windows\build.ps1        # -Ocr: with OCR
```

It makes `.venv-build`, installs what's needed, fetches the DejaVu fonts the
Edge is drawn in (Windows doesn't have them; they go in `staredge\fonts`, not
in git), builds and tests **`dist\StarEdge\StarEdge.exe`**, and zips it.
`tools\package\installer.py` makes the installer from the two zips (needs Inno
Setup 6). `python tools\windows\check_backend.py` tries hotkeys, screen capture and the
overlay's window on this PC.

Run from source instead: `py -3 -m venv .venv`,
`.venv\Scripts\pip install -r requirements-windows.txt`, then `staredge.bat`
(run the build script once first, or the Edge falls back to another font).

To start the unpacked one with Windows: put a shortcut to `StarEdge.exe --hidden` in
`shell:startup`.

## Hotkeys

Hotkeys are registered with Windows (`RegisterHotKey`). They work while the
game has focus, and Windows hands the combo to StarEdge **instead of** the
game: a hotkey that is also a game bind takes that bind away while StarEdge
runs (the Hotkeys tab says so). The modifier keys themselves still reach the
game while you hold them.

A combo another program already registered can't be had: the Hotkeys tab
marks it *not registered* and says why. The tab also warns about Windows'
own shortcuts (Alt+Tab, Ctrl+Shift+Esc…) and common overlays when they're
installed (NVIDIA Alt+Z / Alt+F9 / Alt+R, AMD Alt+R / Ctrl+Shift+O, Discord
Shift+\`, Intel's Ctrl+Alt+arrows).

Keys are by position, named as on a US keyboard, as Star Citizen binds them
(`staredge/platform/windows.py` turns them into your layout's keys). Num
Enter can't be a hotkey: Windows gives it the same key code as Enter.

## Starting the game with telemetry

The RSI Launcher must start with `GRPC_CLIENT_SERVER_ENABLED=true` and
`GRPC_CLIENT_SERVER_PORT=2942`. Two ways, both on the Status tab:

- **Set telemetry variables for my Windows user** (once): writes them to
  your user environment (`HKCU\Environment`). Quit the RSI Launcher from its
  tray icon and start it again; from then on it always has them, however
  you start it.
- **Launch Star Citizen**: starts `RSI Launcher.exe` with them added, for
  this time. A launcher already running keeps its old environment, so quit
  it first (tray icon > Quit, not just closing the window).

Windows doesn't let StarEdge read another program's environment, so the
Status tab can only check your user's variables, not the running launcher.

**Add the telemetry lines to user.cfg** writes the three 5.0 lines into the
channel's `user.cfg` (`...\StarCitizen\LIVE\user.cfg`).

The game folder is found at `C:\Program Files\Roberts Space
Industries\StarCitizen`, or `\Roberts Space Industries\StarCitizen` on any
drive (also under `Program Files` and `Games`); set it under Options if it's
elsewhere.

## The overlay

A frameless, always-on-top, click-through window (Qt's translucent,
transparent-for-input window: a layered `WS_EX_TRANSPARENT` window), kept
over the game's client area with `SetWindowPos` in physical pixels, so
display scaling doesn't move it. The game window is found by its title,
*Star Citizen*.

Play in **borderless windowed** (Options > Graphics > Window Mode).
Nothing can draw over exclusive fullscreen without hooking into the game,
which Easy Anti-Cheat wouldn't allow, and StarEdge doesn't touch the game
process at all.

## The Edge, or a bar on another monitor

The Xeneon Edge is found by its model name, else by its 2560×720 size in
physical pixels. With iCUE installed the Edge may run iCUE's widgets: set
it up as an ordinary extended display in Windows (Settings > System >
Display) for StarEdge to use it.

StarEdge checks every few seconds that the pages really fill the Edge, and
puts them right when Windows opened them on another monitor or another program
covers them. If that program keeps coming back, StarEdge gives up after a few
times and the Status tab names it.

Any other monitor can carry the bar (see the README). With *Keep the
desktop for other windows* and the bar docked to an edge, it registers as an
AppBar, like the taskbar: maximized windows stop at it. *Black out the
rest* runs full screen on that monitor.

Windows sends a USB touch panel's touches to the main monitor until the panel
is paired with its screen. The Status tab says whether the Edge's is. StarEdge
offers to pair it the first time it finds no such setting, once; **Touch
inputs from monitor** (Options > Secondary Monitor) changes it at any time. It writes the setting
Windows' own touch setup writes (a value for the panel under
`HKLM\SOFTWARE\Microsoft\Wisp\Pen\Digimon`) and restarts the panel; Windows asks
for administrator rights for that step only. Picking the
monitor that's set already starts Windows' own setup (`MultiDigiMon.exe -touch`): press Enter
until its text is on the Edge, then tap the Edge. Touch needs the Edge's USB
connection as well as its picture; another USB port counts as a new panel.

If touches still land on another monitor after that, unplug the Edge's USB cable
and plug it in again, or restart Windows: the setting counts from when the panel
connects.

StarEdge takes the touches on its pages itself. Windows would turn them into mouse
input as well: the cursor jumps to the Edge, and Star Citizen moves the view by it.

## Not checked yet

This branch was written on Linux and tried under Wine, not yet on a Windows PC
with the game running. Most likely to need a fix there:

- the overlay's and AppBar's placement under display scaling (125 % / 150 %);
- `RegisterHotKey` while Star Citizen has focus (expected to work: it isn't
  affected by the game's raw input);
- pairing the Edge's touch panel (the panel's restart needs a real one);
- finding the game window by its title, and `ImageGrab` of it for OCR.
