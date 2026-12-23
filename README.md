# StarEdge

Star Citizen's local telemetry beside and over the game, as a standalone
app: no Stream Deck needed. It has **two separate parts**, and you can use
both or just one:

| | 1. The HUD | 2. The Xeneon Edge |
|---|---|---|
| **What** | small see-through panels over the game | full pages of instruments and prices |
| **Where** | on your game monitor | on its own screen: a **Corsair Xeneon Edge** (2560×720 touch screen), or a bar on any other monitor |
| **Shows** | server health, contract route, scan signatures | flight, mining, salvage, cargo market, loadout, place, vitals |
| **Controlled with** | keyboard hotkeys (Ctrl+Alt+1 … 5) | touch buttons beside the page |
| **Turn it off** | each panel with its hotkey, all of them under Options | **Turn off** on the control window's Status tab |

![The HUD over the game on the monitor, and the Edge's pages on their own screen under it](docs/overview.png)

It's the Edge part of sc-deck (SC_StreamDeckTelemetry), with the Stream Deck
XL's keys turned into touch buttons and into **global hotkeys** you can
remap, with warnings when a combo steps on a Star Citizen bind.

**Set Star Citizen's window mode to borderless.** Both parts need it: the HUD
to show over the game, the Edge so that a touch doesn't pull the mouse out.

*The pictures are drawn by the app itself from demo data
(`tools/screenshots.py`); the space behind the HUD is a drawing, not the game.*

## Branches

| Branch | For | Platform backend |
|---|---|---|
| `main` | the shared core: no platform backend, doesn't run by itself | — |
| `linux` | Nobara, Bazzite, Fedora and other Linux desktops (KDE Plasma, GNOME) | `staredge/platform/linux.py`: evdev hotkeys, X11 game window |
| `windows11` | Windows 11 (and 10) | `staredge/platform/windows.py`: RegisterHotKey, Win32 game window |

Everything that doesn't depend on the OS (telemetry, Game.log, the Edge
pages, the overlay, hotkeys and their checks, the control window) lives on
`main`. Fix shared code on `main` and merge it into both platform branches:

```bash
git checkout main      # fix, commit
git checkout linux     && git merge main
git checkout windows11 && git merge main
```

Platform branches only add their backend, packaging and a `docs/` page:
[docs/LINUX.md](docs/LINUX.md) on `linux`, [docs/WINDOWS.md](docs/WINDOWS.md)
on `windows11`.

## 1. The HUD: panels over the game

![Server health on the left, the contract route and the scan panel on the right](docs/hud.png)

| Panel | Hotkey | Shows |
|---|---|---|
| **Server health** | Ctrl+Alt+1 | server FPS, ping and packet loss with their last minutes, frame times, your PC's FPS and VRAM |
| **Contract route** | Ctrl+Alt+2 | your open contracts as one route: where to load and drop what, time, payout, aUEC per hour. Ctrl+Alt+4 steps through each contract's objectives |
| **Scan signature** | Ctrl+Alt+5 | in scan, mining and salvage mode, what the signature you aim at is (17,925 = 5 × Gold), what it sells for and the last few seen |

- Clicks go through the panels. They follow the game window and hide when it
  isn't running. Play in borderless windowed mode, not exclusive fullscreen.
- **Ctrl+Alt+3** swaps the panels' sides.
- The scan panel needs OCR (optional). The signatures are community values in
  `staredge/scanhud.py`: check them after a patch.
- On Linux it's an X11 window, on Windows a topmost click-through window.

The HUD doesn't need an Edge: with the Edge display off it's all you see.

## 2. The Xeneon Edge: its own screen

Four pages for when you're seated in a ship and four for on foot. Pick one
with the **touch buttons** beside the page; they change over when you sit
down or get up.

| In a ship | |
|---|---|
| **FLIGHT**: compass / quantum strip, speed, G, shields and hull, vertical speed, altimeters | ![FLIGHT](docs/edge_flight.png) |
| **MINING**: ore hold, laser and rock (with OCR), where minerals sell best | ![MINING](docs/edge_mining.png) |
| **SALVAGE**: ship status, who buys RMC / CMAT / scrap | ![SALVAGE](docs/edge_salvage.png) |
| **MARKET**: the UEX cargo market | *the same page as on foot* |

| On foot | |
|---|---|
| **LOADOUT**: weapons, magazines, medpens, armour | ![LOADOUT](docs/edge_loadout.png) |
| **PLACE**: where you are, what's here, your map | ![PLACE](docs/edge_place.png) |
| **VITALS**: health, O₂, food, water, heart, money | ![VITALS](docs/edge_vitals.png) |
| **MARKET**: the UEX cargo market | ![MARKET](docs/edge_market.png) |

- **Until you pick, the Edge picks:** the ship's job seated (MINING in a
  Prospector, MOLE, Golem…, SALVAGE in a Vulture, Reclaimer, Fortune, else
  FLIGHT), the market on foot. Each side keeps its own pick.
- **Touch buttons** go on the left or right, or away (Options). Set
  Star Citizen to **borderless window**: in the other modes a touch pulls the
  mouse out of the game. If you can't, give the pages hotkeys in the Hotkeys
  tab.
- **On / off** at any time with **Turn off** on the Status tab or in the tray
  menu, remembered for next time. Off leaves only the HUD and the hotkeys.
- **Where:** the Xeneon Edge when it's connected, or a **bar on any
  monitor** you pick: the Edge's 32:9 shape across the monitor's whole
  width (or height), docked top / bottom / left / right / centre, turned 0,
  90, 180 or 270°, the rest of the monitor blacked out or left to the
  desktop (Options > Xeneon Edge; `staredge/bar.py`). With neither, the
  HUD and hotkeys still work.
- **Toasts:** every hotkey says what it did across the bottom of the Edge
  for a moment ("SERVER PANEL ON", "HAUL WITH CATERPILLAR · 3 of 7").
- Night lighting, the quantum jump log, OCR (optional) and the UEX market
  work as in sc-deck.

## The control window

![Status tab](docs/status.png)

What's connected, what still needs setting up, and the Edge display's
**Turn off / Turn on** button. Closing it quits StarEdge.

## Hotkeys

![Hotkeys tab](docs/hotkeys.png)

| Default | Does | Was on the Stream Deck XL |
|---|---|---|
| Ctrl+Alt+1 | server health panel on / off | HUD page: SERVER |
| Ctrl+Alt+2 | contract route panel on / off | HUD page: ROUTE |
| Ctrl+Alt+3 | swap the panels' sides | HUD page: SWAP SIDES |
| Ctrl+Alt+4 | objectives: next contract (all, 1, 2, …, all) | HUD page: OBJECTIVES |
| Ctrl+Alt+Shift+4 | objectives: previous contract | HUD page: PREV |
| Ctrl+Alt+5 | scan signature panel on / off (needs OCR) | HUD page: SCAN |
| Ctrl+Alt+, | cargo fleet: previous ship (bigger hold) | fleet keys: ◀ |
| Ctrl+Alt+. | cargo fleet: next ship (smaller hold) | fleet keys: ▶ |
| Ctrl+Alt+/ | cargo fleet: back to the ship last flown | fleet keys: HAUL WITH |
| none | Edge page 1 … 4 (touch buttons), Edge display on / off (control window) | left column, red keys |

Change them in the control window's **Hotkeys** tab: pick a command, **Set…**
and press the combo (or type it: `ctrl+alt+kp1`). **Test** runs a command
without the hotkey. They're saved in `hotkeys.json` in the config folder
(only those you changed) and apply at once.

### The checks

Each hotkey is checked against Star Citizen's keyboard binds (the defaults
in `staredge/scbinds.py`, plus every keyboard rebind in your channel's
`user/client/0/Profiles/default/actionmaps.xml`), the desktop's own
shortcuts, and the other hotkeys:

| Level | When | Example |
|---|---|---|
| **conflict** (red) | the exact combo is a game bind, a desktop shortcut, or another StarEdge hotkey | `N` (landing gear), `Alt+N` (ATC), `Ctrl+Alt+F2` (Linux: switches to a text console), `Ctrl+Num 8` with sc-deck's shield-face rebind |
| **caution** (amber) | the game binds the key with some of these modifiers, or the hotkey has no modifier / Shift only | `Ctrl+Alt+N`: LAlt+N is ATC; the game may still read it as that |
| **note** (grey) | the game binds the key alone | `Ctrl+Alt+4`: 4 is gadget / medpen on foot; the game keeps 4 and its modified combos apart, so this is usually fine |

Setting a combo with a conflict asks first. What happens on a clash
depends on the platform: on Linux StarEdge reads the keyboard beside the
game, so **both** act; on Windows the hotkey is taken before the game sees
it, so that game bind **stops working** while StarEdge runs.

The defaults marked "verified" in `scbinds.py` were read from the game's
`defaultProfile.xml` (4.10) for sc-deck; the rest are best known
(`[game default, best known]` in the warning). The three overlay defaults
Ctrl+Alt+1 … 3 get a *caution* because LAlt+1 … 3 are listed as "pin
target", one of the best-known ones: check in game, and correct
`DEFAULTS` if it's wrong.

Hotkeys follow key **positions** (a US layout's names): on another layout
`Ctrl+Alt+,` is the key where US keyboards have the comma.

## Download

[Releases](https://github.com/DNCrosby/StarEdge/releases) have StarEdge as a
folder that needs nothing installed, Python included:

| Download | For |
|---|---|
| `StarEdge-…-windows-x64.zip` | Windows 11 or 10 |
| `StarEdge-…-linux-x64.tar.gz` | Linux (glibc 2.35 or later) |
| the same with `-ocr` | with OCR, which the scan signature panel needs (bigger) |

Unpack it anywhere and start `StarEdge.exe` (Windows) or `StarEdge` (Linux).
`WINDOWS.md` / `LINUX.md` inside say what each system needs. To remove it,
delete the folder. Settings are kept apart (see Files).

**Making a release:** set `__version__` in `staredge/__init__.py`, merge `main`
into both branches, push, then `git tag v0.1.0 && git push origin v0.1.0` with
that version. `.github/workflows/release.yml` builds and tests the downloads on
Windows and Linux and publishes them. To build one yourself see
`tools/package/build.py`.

## Star Citizen setup

The Status tab checks all of this and fixes what it can.

1. The RSI Launcher must be started with these in its environment (the
   game inherits them): `GRPC_CLIENT_SERVER_ENABLED=true`,
   `GRPC_CLIENT_SERVER_PORT=2942`. **Launch Star Citizen** in StarEdge does
   it (see your platform's page for how).
2. 5.0 and later also need, in each channel's `user.cfg`
   (**Add the telemetry lines to user.cfg** writes them):

   ```
   server.game.telemetry.enabled = 1
   server.game.telemetry.trigger.actions.enabled = 1
   server.game.telemetry.debug.displayinfo = 1
   ```

The telemetry schema is extracted from the channel's `StarCitizen.exe`
into StarEdge's state folder whenever the build changes (it's CIG's, so it
isn't in git).

## Running

```
staredge                 live: telemetry, the Edge, the overlay, hotkeys
staredge --demo          synthetic telemetry, no game needed
staredge --edge-window   its pages in an ordinary window (to try them)
staredge --display DP-2 --rotation 90 --dock right --background desktop
                         a bar on that monitor
staredge --hidden        start in the tray
staredge --help          everything else (each option overrides settings.json once)
python -m staredge.edge --preview out.png --at 32   # draw the Edge once from demo data
staredge overlay --preview out.png                  # draw the overlay once
python tools/screenshots.py                         # draw this README's pictures again
```

How to install and start it is on your platform's page.

Closing the control window quits StarEdge, the Edge's pages and the overlay
included, like **Quit** on the Status tab and in the tray menu. Minimise it to
keep StarEdge running.

## Files

| | Linux | Windows |
|---|---|---|
| settings, hotkeys, night lighting, fleet, maps | `~/.config/staredge/` | `%APPDATA%\StarEdge\` |
| log, quantum jumps, schema, overlay data | `~/.local/state/staredge/` | `%LOCALAPPDATA%\StarEdge\state\` |
| UEX, wiki caches | `~/.cache/staredge/` | `%LOCALAPPDATA%\StarEdge\cache\` |

On Linux the first run copies sc-deck's settings (fleet, removed contracts,
night lighting, maps, OCR regions) and caches, if there are any.

## Layout of the code

| | |
|---|---|
| `app.py` | the app: data, Edge window, overlay process, hotkeys, tray |
| `control.py` | control window: Status, Hotkeys, Options, Log |
| `commands.py` | what hotkeys do (add one here) |
| `hotkeys.py`, `keynames.py`, `scbinds.py` | hotkey file, combos, the checks, Star Citizen's binds |
| `edge.py`, `edge_pages.py`, `edgectl.py`, `ledfont.py`, `night.py` | the Edge |
| `bar.py` | which display, and the bar's place, size and rotation |
| `overlay.py`, `serverhud.py`, `scanhud.py` | the overlay and the files that drive it |
| `telemetry.py`, `protos.py`, `state.py`, `situation.py`, `demo.py` | telemetry |
| `gamelog.py`, `missions.py`, `plan.py`, `starmap.py`, `contractinfo.py`, `loadout.py` | Game.log, contracts and the route |
| `uex.py`, `fleet.py`, `items.py`, `wiki.py` | UEX and the wiki |
| `ocr.py`, `screen.py`, `qtlog.py` | OCR, the game window, the jump log |
| `gamesetup.py`, `settings.py`, `paths.py` | setup checks, options, folders |
| `platform/` | the OS backend (per branch) |

## Not checked yet

- On a real Edge and in a real game: the app has only run against demo
  telemetry so far, with simulated touches and key presses.
- The best-known default binds in `scbinds.py` (and whether Star Citizen
  acts on LAlt+N when Ctrl+Alt+N is pressed).
- Windows with the game: every release build is tested on Windows by GitHub
  (drawing, hotkeys, screen capture, OCR), but not beside Star Citizen.
