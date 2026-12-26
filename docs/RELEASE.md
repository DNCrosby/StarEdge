Star Citizen telemetry on the Corsair Xeneon Edge or any monitor, with an overlay over the game, run from hotkeys.

**New in 0.4.0**
- **Stream Decks:** StarEdge now runs a Stream Deck XL and a Stream Deck +, with keys that follow your ship and what you're doing. Switch them on in the new Stream Decks tab. Only one program can use a deck, so close Elgato's or any other deck software first. **Linux only for now:** on Windows this is untested and the keys can't press anything in the game.
- **Themes:** a new tab with three looks for the Edge's instruments. Default is as before. Tapes rolls the altimeters on to a red and white OUT OF RANGE. Gauges is an aircraft's panel of round instruments, with three-handed altimeters, odometers under them and a ground warning bar.
- **Salvage page:** your speed against the ship's own limits, how much of the hull is left, extraction, efficiency, time left and how each wreck ended, read off the salvage HUD (needs OCR).
- **Next stop:** the route panel has a box with the next station, how long the flight is and what to load or drop there.
- **Hull C, D and E:** taking a contract the ship you're using can't do now warns you in red, and names the stops without a loading dock.
- **Units of measure**, under Options: metric, or imperial for altitude, vertical speed and mph.
- **Contracts read off the screen:** pickups show sooner, a stray character no longer ends up in a station's name, and a payout of "1M" is no longer taken for a one-minute time limit.
- OCR is on by default when it's in your download. If you switched it off, or saved your options with it off, it stays off.
- A hit on your shields flashes blue while they hold, and red once they're down.

**New in 0.3.8**
- **Fixed on Windows: tapping the Edge threw the game's view down and to the right.** Windows also turned each touch into mouse input, which the game read as one huge mouse movement. StarEdge now takes the touches on its pages itself, so the mouse stays where it is.
- When touches still land on another monitor after setting that up, StarEdge now says to unplug the Edge's USB cable and plug it in again.

**New in 0.3.7**
- **Windows: touches land on the Edge.** Windows sends them to the main monitor until it knows which screen the touch panel belongs to. StarEdge now offers to set that, once, the first time it finds no such setting. Windows asks for administrator rights for this one step.
- **Touch inputs from monitor**, under Options > Secondary Monitor, changes it at any time (Windows, and KDE on Linux). Picking the same monitor again on Windows starts Windows' own touch setup.
- The Status tab on Windows says whether touches go to the Edge.

**New in 0.3.6**
- **Fixed on Windows: "Access is denied" in the log** for `server_hud.json` and other files. StarEdge and its overlay sometimes used the same file at the same moment; it now tries again. Settings, hotkeys and your haul are saved the same safe way. StarEdge doesn't need to run as administrator.

**New in 0.3.5**
- **Windows: the pages stay on the Xeneon Edge.** StarEdge now checks that they really fill it, in front, and puts them right when Windows opened them on another monitor or another program covers them. If one keeps covering them, the Status tab names it.
- **Picking the Edge by hand** under Options fills it; it used to get a bar half as wide.
- The monitor list says which screen Automatic found, and which one is the Edge.

**New in 0.3.4**
- **Your haul survives a crash:** contracts, and what you've already loaded and dropped, are still there after a crash, a trip to the menu or a restart of StarEdge.
- **The route follows you:** EN ROUTE while you jump to a stop, APPROACHING once you drop out there, HERE inside the station's zone, then on to the next. The Market page shows a station's prices while you approach.
- **All pickups first, then all drop-offs,** each by the quickest way round. If the hold can't take it all, it goes in trips.
- **Better routes in Pyro:** real distances between its stations, and the Nyx Gateway in Pyro is no longer mistaken for the one in Stanton.
- **Can a Hull C do it?** With a Hull C, D or E in your fleet, each contract you take tells you whether that ship can load and unload at every stop, also on the Market page. The market now only suggests runs with a loading dock at both ends for those ships.
- **Starlight reminder:** it only loads in a hangar.
- Times on the route say "min" (a bare "m" read as meters), and short trips show Mm or km. With some pickups done, the rest no longer show the whole amount.

**New in 0.3.3**
- **The Xeneon Edge is found more reliably,** above all on Windows: with any display scaling, by its hardware ID when Windows gives no name, and also when you plug it in or wake it after StarEdge started. If it isn't found, the Status tab lists the monitors StarEdge sees; please include that line in a report.
- **StarEdge's own window no longer hides behind the Edge's pages** when both are on the same screen. On Linux with Wayland this needs KDE.
- **Pictures of your loadout,** drawn from the game's own 3D models on your PC. The first set takes about half a minute.
- **Help when you're shard locked** or can't join: what is going on and what you can do about it.
- **Server panel:** a progress bar while you load in, and graph lines that keep their green, orange or red so you can see how it went.
- The altitude wheel runs up to 40,000 within 1.5 seconds when the reading ends.
- Fixed: the medpen count left out pens in the oxygen pen slots, and gear from your last life stayed in the list.

**New in 0.3.2**
- **Where your server is:** US, EU, ASIA or AUS in the server panel's header, and with the place (such as Virginia) on the Edge's HUD page. It shows as soon as you're on a server, without OCR.
- **Which server it is,** at the bottom of the server panel: region, live or PTU, game build and shard number, each in its own color.
- Fixed: the shard's name never showed, and the player counts of the last shard stayed when you joined another one.

**New in 0.3.1**
- **Contracts read right:** StarEdge now waits until the game has typed the whole contract page out, so places are no longer cut short ("Ba" for Baijini Point) and payouts no longer read as 207. A heading in the contract's text isn't taken for cargo any more. Contracts saved by 0.3.0 are repaired where possible.
- **Size and position of the panels** over the game: a slider from 50% to 150% and two numbers to move them out or in and up or down, on the Status tab. They follow while you change them.
- **Sounds:** a click when you touch a button or StarEdge recognizes a hotkey. The new Sounds tab has a switch for each, the volume, and your own sound file.
- **About tab:** the version, and a button that gets the newest one from GitHub. StarEdge never looks by itself.
- **Scan signatures** that aren't a single known rock show what they might be, a mixed cluster or the nearest rock, marked as a guess. The pin icon before the number is no longer read as a digit.
- The server panel says when you're not on a server, and how to get the player counts when there are none or they're old.
- The Edge's switch is now called **Secondary Monitor: Enable**. The control window's tabs scroll when the window is small.

**New in 0.3.0:** a Windows installer, the HUD page and the Edge tab, demo mode, player counts on request, and stored panels.

**Which download?** Windows 11 / 10: `windows-x64-setup.exe`, the installer; tick OCR for the scan signature panel, contract payouts and player counts. `windows-x64.zip` is the same without installing. Linux: `linux-x64.tar.gz` (glibc 2.35 or later). The `-ocr` archives are bigger and add OCR, which the scan signature panel needs.

**Install:** run the installer, or unpack an archive anywhere and start `StarEdge.exe` or `StarEdge`. Nothing else is needed. Uninstall from Windows' settings, or delete the unpacked folder. See `WINDOWS.md` or `LINUX.md` inside for the game's telemetry settings and, on Linux, access to the keyboard for hotkeys.

**Good to know**
- Set Star Citizen to **borderless window**: the overlay needs it to show over the game, and in the other modes a touch on the Edge pulls the mouse out of the game.
- The Windows build has had little testing on real Windows PCs with the game running. Please report what doesn't work.
- The programs aren't signed, so Windows SmartScreen may warn the first time: More info > Run anyway. `SHA256SUMS.txt` has the checksums.
- Unofficial fan app, not affiliated with the Cloud Imperium group of companies.
