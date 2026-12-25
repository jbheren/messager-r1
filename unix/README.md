# Unix service scripts (macOS & Linux — sandboxed / two-machine SSH mode)

For single-machine quick start without SSH, run `python3 r1_bridge.py` from the repository root instead
(see the main [README.md](../README.md)).

Use the scripts in this folder when running the **rabbit agent** under a **dedicated standard user
account** (either on the same Mac via `user@127.0.0.1` or on a second machine):

| File | What it does |
|---|---|
| `setup_linux_account.sh` | Single Linux machine: dedicated account, bridge copy, locked key and service in one run (with `sudo`). |
| `setup_key.sh` | Creates the dedicated account's ed25519 SSH key for the relay and prints the public key. Once. |
| `install_bridge.sh` | Installs `../r1_bridge.py` as a login service (launchd on macOS, systemd `--user` on Linux) and starts it; `./install_bridge.sh restart` after an update. |

## Single Linux machine, one script

Needs systemd, a running OpenSSH server, `curl`, and a home directory closed to other accounts (`chmod 700 ~`).
Set up `config.json` and `roles.json` first (main README), then, from your own account:

```sh
sudo ./unix/setup_linux_account.sh
```

It creates the non-admin account `rabbit-r1`, puts a root-owned copy of the bridge in `/opt/messager-r1`,
adds an SSH key limited to the relay (`from="127.0.0.1"`; your `authorized_keys` is backed up first), starts the
bridge as a service that runs without an open session, and checks it. The final
`unknown action; allowed: direct, build` is the expected answer. Run it again after updating the repository.

Then install the rabbit agent **as `rabbit-r1`**:

1. Install and enable cron, which the rabbit agent requires (Arch: `sudo pacman -S cronie && sudo systemctl enable --now cronie`).
2. `sudo machinectl shell rabbit-r1@`, and check that `whoami` says `rabbit-r1`.
3. Paste there the command from OS3 (**Settings → Rabbit agents → Register rabbit agent → Linux**). It holds a
   pairing token: do not share it. If it asks for `sudo`, stop: this account must not have it.
4. In OS3, pick this machine for the **main** model, with the URL and model name from the main README.

**Local web interfaces**: `rabbit-r1` can reach anything listening on `127.0.0.1`. Put a password on those that
expose your files (Syncthing's interface has none by default).

## Manual setup (macOS, or two machines)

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
