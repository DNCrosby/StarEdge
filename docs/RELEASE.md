Star Citizen telemetry on the Corsair Xeneon Edge or any monitor, with an overlay over the game, run from hotkeys.

**New in 0.3.0**
- A **Windows installer**, with a box for screen reading (OCR). No administrator rights or further downloads needed.
- A new Edge page, **HUD**: switches the panels over the game by touch, picks the ship you haul with (the contract route is planned again for it), and shows the server, players, your PC and the scan. A label above the buttons says ON FOOT or which ship you're in.
- The control window has an **Edge tab**: the same pages, live and clickable, with or without an Edge.
- **Demo mode** (Status tab) shows everything without the game, the overlay included.
- Touches stay on the Edge on KDE Plasma, and the pages can be used without the game running.
- New default hotkeys on the right Ctrl that no Star Citizen bind uses.
- **Player counts** of your shard and server at the press of Ctrl+- or REFRESH on the HUD page (needs OCR). StarEdge types `r_displayinfo 3` into the game's console for it and turns it off again; it types nothing else, and never by itself.
- **Panels start off.** Store the ones you want and recall them with a button or Ctrl+=; after a crash they come back by themselves.
- The contract route reads the real drop-off from the contract page, says when your hold needs several trips, and names a ship of yours that needs one.
- Shields you switch off yourself no longer flash HIT. New failure flags, a better mining page, and contract payouts read off the screen (needs OCR).
- Drag the ships on MARKET. Show the Edge's pages on part of any monitor. The control window opens where you left it.

**Which download?** Windows 11 / 10: `windows-x64-setup.exe`, the installer; tick OCR for the scan signature panel, contract payouts and player counts. `windows-x64.zip` is the same without installing. Linux: `linux-x64.tar.gz` (glibc 2.35 or later). The `-ocr` archives are bigger and add OCR, which the scan signature panel needs.

**Install:** run the installer, or unpack an archive anywhere and start `StarEdge.exe` or `StarEdge`. Nothing else is needed. Uninstall from Windows' settings, or delete the unpacked folder. See `WINDOWS.md` or `LINUX.md` inside for the game's telemetry settings and, on Linux, access to the keyboard for hotkeys.

**Good to know**
- Set Star Citizen to **borderless window**: the overlay needs it to show over the game, and in the other modes a touch on the Edge pulls the mouse out of the game.
- The Windows build has had little testing on real Windows PCs with the game running. Please report what doesn't work.
- The programs aren't signed, so Windows SmartScreen may warn the first time: More info > Run anyway. `SHA256SUMS.txt` has the checksums.
- Unofficial fan app, not affiliated with the Cloud Imperium group of companies.
