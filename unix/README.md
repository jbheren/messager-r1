# Unix service scripts (macOS & Linux — sandboxed / two-machine SSH mode)

For single-machine quick start without SSH, run `python3 r1_bridge.py` from the repository root instead
(see the main [README.md](../README.md)).

Use the scripts in this folder when running the **rabbit agent** under a **dedicated standard user
account** (either on the same Mac via `user@127.0.0.1` or on a second machine):

| File | What it does |
|---|---|
| `setup_key.sh` | Creates the dedicated account's ed25519 SSH key for the relay and prints the public key. Once. |
| `install_bridge.sh` | Installs `../r1_bridge.py` as a login service (launchd on macOS, systemd `--user` on Linux) and starts it; `./install_bridge.sh restart` after an update. |

## Setup

1. Create a **dedicated standard user account** for the rabbit agent (OS3 can execute shell commands
   under that account). Give it read-only access to this repository.
2. As that account: `./setup_key.sh`, then add the printed key to `~/.ssh/authorized_keys` on the
   `herdr` account as:
   ```text
   command="python3 /path/to/messager-r1/herdr_relay.py",from="<bridge IP or 127.0.0.1>",restrict ssh-ed25519 AAAA...
   ```
3. Install and start the bridge:
   ```sh
   MESSAGER_HOST=user@127.0.0.1 ./install_bridge.sh
   ```
   *(Replace `127.0.0.1` with the `herdr` machine's IP for a two-machine setup.)*
4. In OS3 settings: **main** model = local model, URL `http://127.0.0.1:8091/v1`, model `herdr-assistant`.

Logs: `~/.local/state/messager-r1/r1-bridge.log`.
