#!/bin/sh
# Installs the ydotoold system unit and the pc-remote user unit, opens the
# port for the local subnet in ufw, and prints the pairing link once.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PORT=${PCR_PORT:-8765}

render() {
	sed -e "s|@ROOT@|$ROOT|g" -e "s|@UID@|$(id -u)|g" -e "s|@GID@|$(id -g)|g" "$1"
}

render "$ROOT/systemd/ydotoold.service" | sudo tee /etc/systemd/system/ydotoold.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now ydotoold.service

mkdir -p "$HOME/.config/systemd/user"
render "$ROOT/systemd/pc-remote.service" > "$HOME/.config/systemd/user/pc-remote.service"
systemctl --user daemon-reload
systemctl --user enable --now pc-remote.service

if command -v ufw >/dev/null && sudo ufw status | grep -q "Status: active"; then
	dev=$(ip -4 route show default | awk '{print $5; exit}')
	subnet=$(ip -4 -o route show scope link dev "$dev" | awk '{print $1; exit}')
	sudo ufw allow from "$subnet" to any port "$PORT" proto tcp comment "pc-remote (LAN only)"
fi

cd "$ROOT" && python3 -m pcremote pair
