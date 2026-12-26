# Stream Decks

StarEdge drives a **Stream Deck XL** and a **Stream Deck +**, or one of them,
beside the Edge and the HUD. This is what sc-deck (SC_StreamDeckTelemetry) did;
StarEdge replaces it.

![Stream Decks tab](streamdeck_tab.png)

## Turn them on

Tick **Use the Stream Decks** on the Stream Decks tab. It works at once and is
remembered. Plug a deck in or pull it out whenever you like: StarEdge looks
every five seconds. Quit sc-deck (or Elgato's own software) first: two programs
on one deck draw over each other. StarEdge waits while sc-deck has them.

- **Send the decks' keys to the game**: off, the decks only show things. The keys
  for StarEdge itself (pages, panels, the Edge, the cargo ship) still work. In the
  demo nothing is ever sent.
- **Brightness** follows the slider.
- **Edge page keys on the XL**: the red column on the left or the right.
- **Accept contracts your party shares**: when Game.log shows a contract shared
  with you, StarEdge presses `[` until it's accepted, for at most 10 seconds.
  Off unless you tick it.
- **Bind the shield faces**: the game has no keys for them. This binds the ones the
  SHIELDS page sends (left Ctrl with the number pad) in the channel's
  `actionmaps.xml`, with the game closed, and keeps a copy of the old file.

On Linux you need the `hidapi` library (Fedora, Nobara: `hidapi`; Debian, Ubuntu:
`libhidapi-libusb0`), access to the decks and to `/dev/uinput`: the udev rules in
[LINUX.md](LINUX.md) give both. The keys' icons come from a Nerd Font, if one is
installed. On Windows the decks aren't tried yet, and the keys that press
something in the game can't be sent there.

## What a key does in the game

From 5.0 on the game takes many actions straight from StarEdge: no key press, your
binds don't matter, the window needs no focus. Those keys say "game" in the
corner. Everything else is a key press, which goes to the window that has the
keyboard, as if you typed it. The binds are the game's defaults, in `BINDS` in
`staredge/deck/layout.py`: change them there if yours differ.

## The Stream Deck XL

Its pages follow what you're doing: flight, mining or salvage in a ship, gunner,
ground vehicle, and on foot by what's in your hand. The key at the bottom right
says which page it is; press it for the next one that fits, and past the last it's
automatic again.

- **The left column**, outlined in red (*Edge page keys on the XL* on the tab moves it
  to the right; the other keys move over by one), picks the Edge's page. The Edge's own touch
  buttons go away while the XL is on, so the page has the whole width; they come
  back when it's off or unplugged. With MARKET showing,
  the keys beside it step through your cargo fleet and ask UEX for new prices.
- **The top row** in a ship is one key per system: green is fine, yellow a warning,
  red a fault, blue standing by, dark red off. Each opens its page: POWER, ENGINES,
  SHIELDS and WEAPONS have the power pips (and close after 20 seconds without a
  press), QUANTUM the jump, LANDING and MISSION the rest. BACK goes back.
- **HUD** opens the switches for the panels over the game, the contracts' objectives,
  the server's numbers and PLAYERS. Opening it on a new server reads the player counts
  once by itself.
- **Behind the keys** is your ship, from the Star Citizen wiki. **Open the ship
  pictures** shows the folder: a picture of your own named after the ship's class
  wins. `tools/ship_picture.py` picks another of the wiki's.

## The Stream Deck +

Weapons, gimbal, preset, missiles, decoy, noise and two warning lights, the same on
every page. The dials: decoy (turn: burst size), noise, **auto ping** (push: on or
off, turn: every 2 to 60 seconds) and missiles; on the power pages they set the pips.
Auto ping only presses while you're seated in a ship, and with the game in front.

The touch strip shows **notices** for a few seconds: gear, warning lights, low fuel,
hits, armistice, contracts. Touch it to dismiss one.

## Changing the layout

`staredge/deck/layout.py` has every page, key and dial; `keys.py` beside it the kinds
of keys. Restart StarEdge after a change.
