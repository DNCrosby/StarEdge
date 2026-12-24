Star Citizen telemetry on the Corsair Xeneon Edge or any monitor, with an overlay over the game, run from hotkeys.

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
