#!/bin/sh
# Run ONCE as the dedicated account that runs the rabbit agent (macOS or Linux).
# Creates the messenger's ed25519 SSH key (no passphrase), restricts it to this account,
# then prints the public key to add to the relay machine's authorized_keys, with:
#   command="python3 /path/herdr_relay.py",from="<this machine's IP>",restrict ssh-ed25519 AAAA...
# Does nothing else.
set -eu
if [ "$(id -u)" -eq 0 ]; then echo "Run as the rabbit agent's account, not root." >&2; exit 1; fi
dir="$HOME/.ssh"
key="$dir/messager_r1"
mkdir -p "$dir"
chmod 700 "$dir"
if [ -e "$key" ]; then
  echo "Key already exists ($key): nothing regenerated."
else
  ssh-keygen -t ed25519 -N "" -C "rabbit-agent-messenger" -f "$key" -q
fi
chmod 600 "$key"
echo
echo "Public key to add to the relay machine:"
cat "$key.pub"
