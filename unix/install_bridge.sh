#!/bin/sh
# Installs r1_bridge.py as a user service that starts at login, then starts it.
#   macOS: LaunchAgent ~/Library/LaunchAgents/local.messager-r1.bridge.plist (launchd)
#   Linux: ~/.config/systemd/user/r1-bridge.service (systemd --user)
# Usage:  MESSAGER_HOST=user@laptop ./install_bridge.sh     install or update, then (re)start
#         ./install_bridge.sh restart                        restart after editing r1_bridge.py
# Run it as the account that runs the rabbit agent. No root needed.
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
bridge="$(cd "$here/.." && pwd)/r1_bridge.py"
py="$(command -v python3)"
label="local.messager-r1.bridge"
os="$(uname -s)"

check() {
  sleep 2
  if (exec 3<>/dev/tcp/127.0.0.1/8091) 2>/dev/null || nc -z 127.0.0.1 8091 2>/dev/null; then
    echo "Bridge listening on 127.0.0.1:8091."
  else
    echo "Bridge not listening yet: see ~/.local/state/messager-r1/r1-bridge.log" >&2
  fi
}

if [ "${1:-}" = "restart" ]; then
  case "$os" in
    Darwin) launchctl kickstart -k "gui/$(id -u)/$label" ;;
    *) systemctl --user restart r1-bridge.service ;;
  esac
  check; exit 0
fi

: "${MESSAGER_HOST:?set MESSAGER_HOST=user@machine running herdr_relay.py}"

case "$os" in
  Darwin)
    plist="$HOME/Library/LaunchAgents/$label.plist"
    mkdir -p "$(dirname "$plist")"
    cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key><array><string>$py</string><string>$bridge</string></array>
  <key>EnvironmentVariables</key><dict><key>MESSAGER_HOST</key><string>$MESSAGER_HOST</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict>
</plist>
PLIST
    launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
    launchctl bootstrap "gui/$(id -u)" "$plist"
    ;;
  *)
    unit="$HOME/.config/systemd/user/r1-bridge.service"
    mkdir -p "$(dirname "$unit")"
    cat > "$unit" <<UNIT
[Unit]
Description=r1 bridge: fake OpenAI model for OS3, relays to herdr

[Service]
Environment=MESSAGER_HOST=$MESSAGER_HOST
ExecStart=$py $bridge
Restart=on-failure

[Install]
WantedBy=default.target
UNIT
    systemctl --user daemon-reload
    systemctl --user enable --now r1-bridge.service
    systemctl --user restart r1-bridge.service
    ;;
esac
check
