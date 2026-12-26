# StarEdge

Star Citizen's local telemetry beside and over the game. It has **two separate
parts**, and you can use both or just one, plus
[Elgato Stream Decks](docs/STREAMDECK.md) if you have them:

| | 1. The HUD | 2. The Xeneon Edge |
|---|---|---|
| **What** | small see-through panels over the game | full pages of instruments and prices |
| **Where** | on your game monitor | on its own screen: a **Corsair Xeneon Edge** (2560×720 touch screen), or a bar on any other monitor |
| **Shows** | server health, contract route, scan signatures | flight, mining, salvage, cargo market, loadout, place, vitals, the HUD's switches and your cargo ship |
| **Controlled with** | keyboard hotkeys (right Ctrl with `;` `'` `\` `.` `8` `-` `=`), or the Edge's HUD page | touch buttons beside the page |
| **Turn it off** | each panel with its hotkey, all of them under Options | untick **Enable** next to Secondary Monitor on the control window's Status tab |

![The HUD over the game on the monitor, and the Edge's pages on their own screen under it](docs/overview.png)

It replaces sc-deck (SC_StreamDeckTelemetry): the Stream Deck XL and + work as
they did there, from the **Stream Decks** tab. Without them, touch buttons and
**global hotkeys** do the same; you can remap those, with warnings when a combo
steps on a Star Citizen bind.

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
| **Server health** | Ctrl+; | server FPS, ping and packet loss with their last minutes, the server's region (US, EU, ASIA, AUS), players on the shard and server, frame times, your PC's FPS and VRAM, and which server it is: region, live or PTU, game build, shard |
| **Contract route** | Ctrl+' | your open contracts as one route: where to load and drop what, time, payout, aUEC per hour, with a box for the next stop: how far, and what to do there. Ctrl+. steps through each contract's objectives. Taking cargo to or from Starlight reminds you that it only loads in a hangar, also with the panel off. With a Hull C, D or E in your fleet, each contract you take tells you whether that ship can load and unload at its stops (it needs a loading dock), and every stop is marked; the Market page shows the same for all your contracts |
| **Scan signature** | Ctrl+\ | in scan, mining and salvage mode, what the signature you aim at is (17,925 = 5 × Gold), what it sells for and the last few seen |

- Clicks go through the panels. They follow the game window and hide when it
  isn't running. Play in borderless windowed mode, not exclusive fullscreen.
- **Joining a server:** the server panel counts the time and names the step.
  After 2½ minutes it says it's slow; after 5 it says you may be **shard locked**
  (your character is still held by the shard you were last on) and lists what
  helps, in order. After an error it shows the code, and what to do for the ones
  it knows. The advice is players', not CIG's (`staredge/joinwatch.py`).
- **Ctrl+8** swaps the panels' sides.
- The scan panel needs OCR, which is on when it's installed (a tick in the
  options). The signatures are community values in
  `staredge/scanhud.py`: check them after a patch. A number that isn't a known
  rock shows what it might be: two kinds of rock that add up to it, or the
  nearest rock's number. Those are guesses, marked with a question mark. The
  last 30 pictures of such numbers stay in `scan_shots` in the state folder, on
  your PC only.
- With OCR, a contract's payout, time limit and pickups are read off the
  contract page when you accept it (`contract_shots` in the state folder keeps
  the last 30). Otherwise the payout is the wiki's minimum.
- **Salvage** isn't in the game's telemetry: with OCR, the depot, the target's
  volume and yield, the distance, the extraction rate and what's left of the
  wreck are read off the HUD in salvage mode. The wreck is the one of your
  contract, its facts the wiki's; box sizes and times come from the game's data.
  How long you've been scraping, when the contract is done and when the hull is
  broken up come from Game.log; the time left is worked out from that and the
  percentage read. A finished wreck stays on the page for up to half an hour.
  This is new and not yet fitted to every cockpit: `salvage_shots` in the state
  folder keeps the last 24 pictures of what was read, on your PC only.
- **Player counts** are read when you ask: **Ctrl+-**, REFRESH on the Edge's HUD
  page, or the button on the Status tab (needs OCR). The game shows them only
  with `r_displayinfo 3`, so StarEdge types that into the game's console, reads
  the screen and types `r_displayinfo 0`: about 2 seconds. Without Stream Decks it's the
  only thing StarEdge ever types into the game, and never by itself. If you have the
  display on already it only reads.
- **Size:** the slider on the Status tab scales all the panels from 50% to 150%,
  while you watch.
- **Position:** two numbers next to it move the panels out or in (towards the
  middle, on both sides) and up or down, to keep them off other things.
- **Every panel starts off.** Store the ones you want on the Status tab and
  recall them there or with **Ctrl+=**. After a crash they come back as they
  were; *When StarEdge starts* changes that.
- The route does all the pickups first, in the quickest order, then all the
  drop-offs, in the quickest order from the last pickup.
- It follows you: EN ROUTE while you jump to a stop, APPROACHING once you drop
  out there, HERE inside the station's zone, and on to the next stop when you've
  loaded or dropped everything, or left.
- After a crash, a trip to the menu or a restart of StarEdge, your contracts and
  what you've already loaded and dropped are still there (`haul.json`). The game
  lists your open contracts when you're back in; any it doesn't list go.
- When the hold is too small for the contracts, the route says how many trips it
  takes and which ship of your cargo fleet would do it in one.
- On Linux it's an X11 window, on Windows a topmost click-through window.

The HUD doesn't need an Edge: with the secondary monitor off it's all you see.

## 2. The Xeneon Edge: its own screen

Four pages for when you're seated in a ship and four for on foot. Pick one
with the **touch buttons** beside the page; they change over when you sit
down or get up, and the label above them says ON FOOT or which ship you're in. The
fifth button, HUD, is always there.

| In a ship | |
|---|---|
| **FLIGHT**: compass / quantum strip, speed, G, shields and hull, vertical speed, altimeters | ![FLIGHT](docs/edge_flight.png) |
| **MINING**: ore hold, laser and rock (with OCR), where minerals sell best | ![MINING](docs/edge_mining.png) |
| **SALVAGE**: the depot and boxes still to print, the wreck, your speed, who buys RMC / CMAT / scrap | ![SALVAGE](docs/edge_salvage.png) |
| **MARKET**: the UEX cargo market | *the same page as on foot* |

| On foot | |
|---|---|
| **LOADOUT**: weapons, magazines, medpens, armour, each with a picture made from the game's own model | ![LOADOUT](docs/edge_loadout.png) |
| **PLACE**: where you are, what's here, your map | ![PLACE](docs/edge_place.png) |
| **VITALS**: health, O₂, food, water, heart, money | ![VITALS](docs/edge_vitals.png) |
| **MARKET**: the UEX cargo market | ![MARKET](docs/edge_market.png) |

| Always there | |
|---|---|
| **HUD**: switches for the panels over the game, their sides, whose objectives show; the server, players, your PC, the cargo ship, the scan | ![HUD](docs/edge_hud.png) |

- **HUD:** ◀ ▶ step through your cargo fleet, and the contract route over the game
  is planned again for that ship's hold. Touch the ship's name to go back to the
  one you last flew.
- **MARKET** compares your cargo ships (Options > Cargo fleet): tap one to plan
  for it, drag the row left or right (or touch the arrow at its end) to see the
  others, biggest hold first.
- **HIT** flashes when the shields or hull drop: blue while the shields take it,
  red when they're down, or depleted on the side that was hit. Shields that go down because
  you switched them off, changed to NAV or powered the ship down don't count.
- **Without the game** touch the label above the buttons for the ship or the on-foot pages. Prices work; the
  instruments are blank.
- **Until you pick, the Edge picks:** the ship's job seated (MINING in a
  Prospector, MOLE, Golem…, SALVAGE in a Vulture, Reclaimer, Fortune, Moth, Salvation, else
  FLIGHT), the market on foot. Each side keeps its own pick.
- **Touch buttons** go on the left or right, or away (Options). With a Stream Deck XL
  on they're away: its red column picks the pages. Set
  Star Citizen to **borderless window**: in the other modes a touch pulls the
  mouse out of the game. If you can't, give the pages hotkeys in the Hotkeys
  tab.
- **On / off** at any time with the **Enable** box next to Secondary Monitor on the Status tab or in the
  tray menu, remembered for next time. Off leaves only the HUD and the hotkeys.
- **Where:** the Xeneon Edge when it's connected, or part of **any other
  monitor** (Options > Show it on): all, three quarters, half, a third or a
  quarter of its width in the Edge's 32:9 shape, along a side, in a corner or
  in the middle, turned 0, 90, 180 or 270°. The rest is left to the desktop or
  blacked out (`staredge/bar.py`). With neither, the HUD and hotkeys still
  work.
  The Edge is found by itself, also when you plug it in or wake it later.
- **StarEdge's own window** stays above the pages when it's on their screen,
  and opens on another monitor when you have one.
- **KDE Plasma on Wayland** can send the Edge's touches to another monitor
  (its touch panel and screen report different sizes), so StarEdge sets the
  panel's screen when it starts. KDE also gives the focus to the window you
  touch, away from the game: press **Set up touch on the Edge** on the Status
  tab once, which adds a window rule.
- **Windows** sends the Edge's touches to the main monitor until it knows
  which screen the touch panel belongs to. StarEdge offers to set that the
  first time it finds no such setting, and never asks again. Windows asks for
  administrator rights for this one step.
- **Touch inputs from monitor** (Options > Secondary Monitor) changes which
  monitor the touches belong to, at once, on Windows and KDE.
- **Toasts:** every hotkey says what it did across the bottom of the Edge
  for a moment ("SERVER PANEL ON", "HAUL WITH CATERPILLAR · 3 of 7").
- Night lighting, the quantum jump log, OCR (optional) and the UEX market
  work as in sc-deck.

## The control window

![Status tab](docs/status.png)

What's connected, what still needs setting up, and the **Enable** box
for the **Secondary Monitor** (the Xeneon Edge or any other). Closing it quits StarEdge.

It opens where you left it, but never on the Edge (`staredge/winplace.py`). On
KDE Plasma (Wayland) that takes a window rule, which StarEdge adds.

**Start the demo** shows everything without the game: a made-up flight on the
Edge, and all three HUD panels on your main monitor. **Stop the demo** goes
back.

**Units of measure**, at the top of the Options tab, are metric unless you pick
imperial: altitude in feet, vertical speed in ft/s and mph under the speed, in
every theme and on the Stream Decks. Ship speed stays in m/s and distances in
space in km, Mm and Gm, as in the game.

**The Themes tab** picks how the Edge's instruments look, with a picture of
each; a pick shows at once. **Default** has red flags that swing in over the
altimeters when there's no reading. **Tapes** has none: above what they can
measure (40,000 m, radar 10,000 m), and in space, their wheels roll on to a red
and white striped end that reads OUT OF RANGE. **Gauges** makes the flight page
an aircraft's panel of round instruments. Its altimeters have
real ones' hands: the long one goes round every 1,000 m (a mark every 10), the
short broad one shows thousands, the thin one ten thousands. They measure up to
100,000 m (radar 10,000); with no reading a flag covers the face.
An odometer under each has the same height in digits, and the striped bar beside the
radar altimeter fills as the ground comes up: yellow, and red for PULL UP.

![The flight page in the Gauges theme](docs/edge_gauges.png)

![Themes tab](docs/themes.png)

**The Stream Decks tab** turns a Stream Deck XL and + on or off at once, sets
their brightness and whether their keys reach the game, and shows a live picture
of them. Everything about them is in [docs/STREAMDECK.md](docs/STREAMDECK.md).

![Stream Decks tab](docs/streamdeck_tab.png)

**The Sounds tab** sets the click you hear when you touch a button or StarEdge
recognizes a hotkey: on or off for each, the volume, and your own sound file
(WAV, MP3, OGG or FLAC) in its place.

**The About tab** has the version and a button that looks on GitHub for a newer
one; StarEdge never looks by itself. The Windows installer's version downloads
the new installer and runs it, an unpacked download saves the new one to your
Downloads folder, and a git checkout does a `git pull` (only when nothing is
changed there). Downloads are checked against GitHub's SHA-256.

**The Edge tab** has the Edge's pages live, to click with the mouse: what you
pick there shows on the Edge too. It also works with the Edge off or without one.

![Edge tab](docs/edge_tab.png)

## Hotkeys

![Hotkeys tab](docs/hotkeys.png)

| Default | Does | Was on the Stream Deck XL |
|---|---|---|
| Ctrl+; | server health panel on / off | HUD page: SERVER |
| Ctrl+' | contract route panel on / off | HUD page: ROUTE |
| Ctrl+\ | scan signature panel on / off (needs OCR) | HUD page: SCAN |
| Ctrl+8 | swap the panels' sides | HUD page: SWAP SIDES |
| Ctrl+- | read the player counts (needs OCR) | HUD page: REFRESH |
| Ctrl+= | recall the stored panels | Status tab: Recall |
| Ctrl+. | objectives: next contract (all, 1, 2, …, all) | HUD page: OBJECTIVES |
| none | objectives: previous contract | HUD page: PREV |
| none | cargo fleet: previous / next ship, back to the ship last flown (touch the ships on MARKET) | fleet keys |
| none | Edge page 1 … 4, HUD (touch buttons), Secondary monitor on / off (control window) | left column, red keys |

Use the **right** Ctrl: the left one is strafe down. No bind of Star Citizen
5.0 uses these keys, alone or with others. (Up to 0.2.0 they were Ctrl+Alt with
the numbers, which the game can read as Alt+1 to 3: mining consumables and
target pins.)

Change them in the control window's **Hotkeys** tab: pick a command, **Set…**
and press the combo (or type it: `ctrl+alt+kp1`). **Test** runs a command
without the hotkey. They're saved in `hotkeys.json` in the config folder
(only those you changed) and apply at once.

### The checks

Each hotkey is checked against Star Citizen's keyboard binds (the defaults,
plus every keyboard rebind in your channel's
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

The game's defaults are in `staredge/gamebinds.py`, read from its own
`defaultProfile.xml` (5.0). A later patch can change them.

Hotkeys follow key **positions** (a US layout's names): on another layout
`Ctrl+;` is the key where US keyboards have the semicolon.

## Download

[Releases](https://github.com/DNCrosby/StarEdge/releases) have an installer for
Windows, and StarEdge as a folder that needs nothing installed, Python included:

| Download | For |
|---|---|
| `StarEdge-…-windows-x64-setup.exe` | Windows 11 or 10: the installer, with OCR to tick |
| `StarEdge-…-windows-x64.zip` | Windows without installing |
| `StarEdge-…-linux-x64.tar.gz` | Linux (glibc 2.35 or later) |
| the same with `-ocr` | with OCR, which the scan signature panel needs (bigger) |

The installer needs no administrator rights or internet: everything is inside,
OCR too. Run it again to add or remove OCR; uninstall from Windows' settings.

The others: unpack anywhere and start `StarEdge.exe` (Windows) or `StarEdge` (Linux).
`WINDOWS.md` / `LINUX.md` inside say what each system needs. To remove it,
delete the folder. Settings are kept apart (see Files).

**Making a release:** set `__version__` in `staredge/__init__.py`, merge `main`
into both branches, push, then `git tag v0.1.0 && git push origin v0.1.0` with
that version. `.github/workflows/release.yml` builds and tests the downloads on
Windows and Linux and publishes them. To build one yourself see
`tools/package/build.py`, and `installer.py` there for the installer.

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
staredge --demo          the demo: made-up telemetry and HUD, no game needed
staredge --edge-window   its pages in an ordinary window (to try them)
staredge --display DP-2 --size 50 --dock bottom-right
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
| log, quantum jumps, schema, overlay data, the decks' ship pictures | `~/.local/state/staredge/` | `%LOCALAPPDATA%\StarEdge\state\` |
| UEX, wiki caches | `~/.cache/staredge/` | `%LOCALAPPDATA%\StarEdge\cache\` |

On Linux the first run copies sc-deck's settings (fleet, removed contracts,
night lighting, maps, OCR regions) and caches, if there are any.

## Layout of the code

| | |
|---|---|
| `app.py` | the app: data, Edge window, overlay process, hotkeys, tray |
| `control.py` | control window: Status, Edge, Hotkeys, Options, Log |
| `commands.py` | what hotkeys do (add one here) |
| `deck/` | the Stream Decks: `layout.py` has every page and key (change them there) |
| `hotkeys.py`, `keynames.py`, `scbinds.py` | hotkey file, combos, the checks, Star Citizen's binds |
| `edge.py`, `edge_pages.py`, `hud_pages.py`, `edgetab.py`, `mininglaser.py`, `edgectl.py`, `ledfont.py`, `night.py`, `theme.py`, `themetab.py`, `gauges.py` | the Edge |
| `bar.py` | which display, and the bar's place, size and rotation |
| `overlay.py`, `serverhud.py`, `scanhud.py` | the overlay and the files that drive it |
| `telemetry.py`, `protos.py`, `state.py`, `situation.py`, `demo.py` | telemetry |
| `gamelog.py`, `missions.py`, `plan.py`, `whereabouts.py`, `starmap.py`, `contractinfo.py`, `loadout.py` | Game.log, contracts and the route |
| `uex.py`, `fleet.py`, `items.py`, `wiki.py` | UEX and the wiki |
| `gamemodels.py`, `itemart.py` | Pictures of your gear: from the models in the game's `Data.p4k` (only read), or drawings |
| `ocr.py`, `contractshot.py`, `screen.py`, `qtlog.py` | OCR, contract payouts off the screen, the game window, the jump log |
| `gamesetup.py`, `settings.py`, `paths.py` | setup checks, options, folders |
| `platform/` | the OS backend (per branch) |

## Not checked yet

- On a real Edge and in a real game: the app has only run against demo
  telemetry so far, with simulated touches and key presses.
- Whether Star Citizen acts on LAlt+N when Ctrl+Alt+N is pressed.
- Windows with the game: every release build is tested on Windows by GitHub
  (drawing, hotkeys, screen capture, OCR), but not beside Star Citizen.
