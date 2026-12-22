#!/bin/bash
# One-shot hardened setup on a single Linux machine (herdr + bridge, two accounts).
# Run from your own account:  sudo ./unix/setup_linux_account.sh
# Creates the non-admin account, a root-owned copy of the bridge, the locked SSH key
# and the bridge service. Does NOT install the rabbit agent. Safe to run again.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo." >&2; exit 1; }
owner="${SUDO_USER:?run with sudo from the herdr account}"
[ "$owner" != root ] || { echo "Run with sudo from the herdr account, not as root." >&2; exit 1; }
acct=rabbit-r1
src="$(cd "$(dirname "$0")/.." && pwd)"
dst=/opt/messager-r1
ohome="$(getent passwd "$owner" | cut -d: -f6)"
auth="$ohome/.ssh/authorized_keys"
cd /
if [ ! -r /etc/ssh/ssh_host_ed25519_key.pub ] || ! { systemctl -q is-active sshd || systemctl -q is-active ssh; }; then
  echo "Start the OpenSSH server first (sshd)." >&2; exit 1
fi

echo "1/5 account"
id "$acct" >/dev/null 2>&1 || useradd -m -s /bin/bash "$acct"
if id -nG "$acct" | grep -qwE 'wheel|sudo|docker'; then echo "$acct has admin groups: stop." >&2; exit 1; fi
ahome="$(getent passwd "$acct" | cut -d: -f6)"
chmod 700 "$ahome"
loginctl enable-linger "$acct"
uid="$(id -u "$acct")"
systemctl start "user@$uid.service"
as() { runuser -u "$acct" -- env -i HOME="$ahome" USER="$acct" LOGNAME="$acct" PATH=/usr/bin:/bin \
       XDG_RUNTIME_DIR="/run/user/$uid" "$@"; }
if as ls "$ohome" >/dev/null 2>&1; then echo "$acct can read $ohome: run chmod 700 on it first." >&2; exit 1; fi

echo "2/5 bridge copy (read-only for $acct)"
install -d -m 755 "$dst" "$dst/unix"
install -m 644 "$src/r1_bridge.py" "$src/r1_tools.py" "$src/messenger.py" "$dst/"
install -m 755 "$src/unix/setup_key.sh" "$src/unix/install_bridge.sh" "$dst/unix/"

echo "3/5 SSH key, limited to the relay"
as "$dst/unix/setup_key.sh" >/dev/null
if [ ! -e "$auth" ]; then
  install -d -m 700 -o "$owner" -g "$(id -gn "$owner")" "$ohome/.ssh"
  install -m 600 -o "$owner" -g "$(id -gn "$owner")" /dev/null "$auth"
fi
pub="$(cat "$ahome/.ssh/messager_r1.pub")"
if ! grep -qF "$(echo "$pub" | cut -d' ' -f2)" "$auth"; then
  cp -p "$auth" "$auth.before-r1-linux"
  [ -z "$(tail -c1 "$auth")" ] || echo >> "$auth"
  printf 'command="/usr/bin/python3 %s/herdr_relay.py",from="127.0.0.1",restrict %s\n' "$src" "$pub" >> "$auth"
fi
printf '127.0.0.1 %s\n' "$(cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)" | as tee "$ahome/.ssh/known_hosts" >/dev/null

echo "4/5 bridge service"
as MESSAGER_HOST="$owner@127.0.0.1" "$dst/unix/install_bridge.sh"

echo "5/5 checks"
curl -fsS http://127.0.0.1:8091/v1/models; echo
echo "Relay answer to an empty request (a refusal is expected):"
echo '{}' | as ssh -T -i "$ahome/.ssh/messager_r1" -o BatchMode=yes "$owner@127.0.0.1" | head -c 300 || true
echo
if [ -d "$ahome/.rabbit-agent" ]; then echo "Done. The rabbit agent is already installed."
else echo "Done. Next: install the rabbit agent as $acct (see unix/README.md)."; fi
