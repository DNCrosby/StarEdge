#!/usr/bin/env bash
# Put StarEdge in the application menu (and, with --autostart, start it in
# the tray when you log in). Remove with --remove.
set -euo pipefail
here="$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
auto="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
desktop() {
  cat <<DESK
[Desktop Entry]
Type=Application
Name=StarEdge
Comment=Star Citizen telemetry on the Xeneon Edge
Exec="$here/staredge.sh" $1
Icon=$here/staredge/icon.png
Terminal=false
Categories=Game;Utility;
StartupWMClass=staredge
DESK
}
if [[ "${1:-}" == "--remove" ]]; then
  rm -f "$apps/staredge.desktop" "$auto/staredge.desktop"
  echo "removed"; exit 0
fi
mkdir -p "$apps"
desktop "" > "$apps/staredge.desktop"
echo "added $apps/staredge.desktop"
if [[ "${1:-}" == "--autostart" ]]; then
  mkdir -p "$auto"
  desktop "--hidden" > "$auto/staredge.desktop"
  echo "added $auto/staredge.desktop (starts in the tray at login)"
fi
