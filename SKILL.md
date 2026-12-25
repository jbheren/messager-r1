---
name: messager-r1-setup
description: >
  Install and configure Rabbit's official rabbit agent (OS3) and the messager-r1 bridge so a
  rabbit r1 can talk directly to a coding agent running in herdr. Supports 3-step single-machine
  setup and hardened dedicated-account / two-machine SSH setup.
---

# Skill — Install & Set Up `messager-r1` (+ `rabbit agent` for OS3)

Follow this procedure step by step. Always explain security implications **before** installing
anything, and ask the user for confirmation before creating OS accounts, modifying `~/.ssh/authorized_keys`,
or installing login services.

---

## Step 0 — Security warning & architecture choice (ask the user first)

Explain this clearly before doing anything:

- **The security warning applies to Rabbit's official `rabbit agent` app — not to `messager-r1` itself.**
  - `messager-r1` only listens on `127.0.0.1:8091` and its SSH relay accepts two actions: `direct`
    (talk to the assistant) and `build` (ask the builder for a program).
  - Rabbit's official **rabbit agent** desktop app can execute shell commands and read files under
    whichever OS user account it runs in when instructed by OS3 (observed even when "third-party
    agents" is turned off in OS3).

Ask the user which mode they want:
1. **Quick start (single machine, current user account or dedicated VM)** — 3 steps, no SSH. Fine
   for testing or inside a dedicated VM; warn against using their main account for daily use.
2. **Hardened setup (recommended for daily use)** — install **rabbit agent** and the bridge under
   a **dedicated non-admin standard account** (e.g. `rabbit-r1`), either on the **same machine**
   (`127.0.0.1`) or on a **second machine** (e.g. Windows desktop + Linux laptop), connected to
   `herdr` through the locked-down SSH forced-command relay (`herdr_relay.py`).

Check prerequisites on the `herdr` machine:
- `python3 --version` (3.8+ required; no third-party packages needed).
- `herdr agent list` (verify `herdr` is installed and running; if not, refer the user to https://herdr.dev).

---

## Step 1 — Install & pair Rabbit's official `rabbit agent` (OS3)

Guide the user through installing the official **rabbit agent** under the account chosen in Step 0:

1. Download the official **rabbit agent** for macOS, Windows, or Linux from **https://os3.rabbit.tech**
   (or https://www.rabbit.tech).
2. **If using Hardened mode (recommended)**:
   - Create a dedicated non-admin standard user account (e.g. `rabbit-r1`) on the machine that will
     host the rabbit agent.
   - Sign in as that dedicated user (or fast-switch to its session) and install/run the rabbit agent
     **only** under that account — never under the user's main account.
   - Do **not** grant broad folder permissions outside what OS3 strictly needs.
3. Pair the machine with the user's Rabbit / OS3 account following the on-screen pairing flow.
4. In OS3 settings, recommend disabling **"third-party agents"** unless explicitly wanted (while
   reminding the user that account isolation is what actually enforces the boundary).

Wait for the user to confirm the rabbit agent is paired and online in OS3 before proceeding.

---

## Step 2 — Install `messager-r1` and connect it to a `herdr` agent

Clone the repository if not already present:
```sh
git clone https://github.com/jbheren/messager-r1.git
cd messager-r1
```

### Path A — Quick start (single machine, 3 steps, no SSH)

1. Check open agents with `herdr agent list`.
   - Recommend opening a dedicated agent pane inside `messager-r1/assistant/` so it automatically
     reads `assistant/AGENTS.md` (short spoken replies, read-only by default, explicit voice
     confirmation before messaging other agents).
   - Any CLI agent supported by `herdr` works: Claude Code, Grok, Gemini, OpenCode, `pi` with a
     local LLM, etc.
2. Start the bridge in a terminal or a `herdr` tab:
   ```sh
   python3 r1_bridge.py --open          # picks agent + opens local web UI at http://127.0.0.1:8091/
   # or bind directly to one pane (add --no-ui for API-only headless mode):
   python3 r1_bridge.py --pane <pane_id>
   ```
3. Verify the startup line confirms `r1 bridge listening on http://127.0.0.1:8091/v1 (model: herdr-assistant)` and `Web UI: http://127.0.0.1:8091/`.

### Path B — Hardened setup (dedicated standard account, same machine or two machines)

**Single Linux machine**: do step 1 below, then have the user run `sudo ./unix/setup_linux_account.sh`, which
covers steps 2 to 4. In that case, do Step 1 of this skill (rabbit agent) *after* the script, following
[unix/README.md](unix/README.md). Never ask the user to paste the OS3 install command in the chat: it holds a
pairing token.

1. **On the `herdr` account/machine**:
   ```sh
   cp config.example.json config.json
   cp roles.example.json roles.json
   ```
   - Edit `config.json` with the user's display name (`user`) and fallback language (`en` or `fr`).
   - Open the dedicated assistant pane in `assistant/`, and check it has read `assistant/AGENTS.md` (if it does not load that
     file by itself, prompt it to). For private paths and rules: copy `assistant/AGENTS.local.example.md` to
     `assistant/AGENTS.local.md` (gitignored) and fill it in with the user.
   - Bind the pane to the `assistant` role:
     ```sh
     ./role assistant <pane_id> "<label>"
     ```
2. **On the dedicated `rabbit-r1` account** (copy the repo or `windows/` / `unix/` + `r1_bridge.py`
   into a folder readable **read-only** by `rabbit-r1`):
   - **macOS / Linux**: run `./unix/setup_key.sh` as `rabbit-r1`.
   - **Windows**: run `powershell -NoProfile -ExecutionPolicy Bypass -File C:\messager-r1\setup-account.ps1`
     in the `rabbit-r1` session.
   - Both scripts generate an ed25519 SSH key (`~/.ssh/messager_r1`) and print the public key.
3. **Lock down SSH on the `herdr` account** (confirm with user before editing `~/.ssh/authorized_keys`):
   Add this exact forced-command line to `~/.ssh/authorized_keys`:
   ```text
   command="python3 /ABSOLUTE/PATH/TO/messager-r1/herdr_relay.py",from="<BRIDGE_IP_OR_127.0.0.1>",restrict <PUBLIC_KEY>
   ```
   - Same machine (two accounts): use `from="127.0.0.1"` and `MESSAGER_HOST=<herdr_user>@127.0.0.1`.
   - Two machines: use the bridge machine's LAN IP and restrict firewall port 22 to that IP only.
4. **Install and start the bridge service** as `rabbit-r1`:
   - **macOS / Linux**:
     ```sh
     MESSAGER_HOST=<herdr_user>@<127.0.0.1-or-herdr-ip> ./unix/install_bridge.sh
     ```
   - **Windows**:
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File C:\messager-r1\install-bridge-task.ps1 -RelayHost <herdr_user>@<herdr-ip>
     ```

---

## Step 3 — Configure OS3 and verify end-to-end

Guide the user to configure OS3 (on https://os3.rabbit.tech or in the OS3 app):

1. Open **Settings → Models → Main model → Custom / Local model** (selecting the paired machine running the bridge):
   - **URL**: `http://127.0.0.1:8091/v1`
   - **Model name**: `herdr-assistant`
   - **API key**: leave empty
2. Save — OS3 runs a built-in `ping` tool-call check. `r1_bridge.py` / `r1-bridge.ps1` answers it
   automatically without touching the `herdr` agent.
3. **Verify**:
   - Check the bridge HTTP endpoint locally if troubleshooting:
     `curl -s http://127.0.0.1:8091/v1/models` (must list `herdr-assistant` and `herdr-builder`).
   - Ask a short question on the **rabbit r1** (e.g. *"What time is it?"* or *"Which agents are running?"*).
   - Watch `tail -F journal.log` on the `herdr` machine to confirm the round-trip.
4. **r1 device tools** (timer, alarm, volume, music...): nothing to install, the allowlist ships in
   `r1_tools.py` and `r1-bridge.ps1`. Make sure the assistant pane reads `assistant/AGENTS.md`
   (section "Acting on the r1 itself"), run the tests (`python3 -m unittest discover -s tests`; on
   Windows `windows\test-r1-bridge.ps1`), then try a harmless one on the r1: *"Set a 1-minute timer."*
   The journal shows `r1 tool asked: manage_timer`, the bridge log `returned a call to manage_timer`.
   Explain to the user what is allowed and refused (README, section "r1 device tools").

5. **Programs for the r1** (optional; Python bridge, quick start or SSH relay): tell the user what it implies first (README,
   section "Programs for the r1"): a second agent, confined, started by a program, on their own plan. If they agree,
   follow README, section "Setting up the two agents":
   - start it in `builder/`, in its own herdr pane, with its strictest sandbox **and** no approval prompts (nobody is there
     to answer them; never one without the other);
   - make sure it has read `builder/AGENTS.md` (if it does not load that file by itself, prompt it to);
   - run the sandbox check from the README and show the user the result. Stop if the user's files or the network are open;
   - `./role builder <pane_id> "<label>"`.
   In OS3, *main* stays `herdr-assistant` (programs go through it); *background* may be `herdr-builder` (same URL). Try:
   *"Make me a program for the r1: a counter, the button adds one."* The journal shows `BUILD to`, then `Published`.

6. **Let agents call the user** (optional): README, section "When an agent needs you". The user makes the key in OS3 and
   types it themselves with `./r1_notify.py --set-key`: never ask for it in the chat. Then agree with them on which agent
   may call, for what, and at what hours, and write it in that agent's own instructions.

## Troubleshooting notes
- *"The local builder could not write the program"*: no pane holds the `builder` role, it is busy, or it took too long
  (see `journal.log`). Ask again in the same words: a program that came too late is kept for an hour.
- If the agent takes longer than ~30 s, the relay returns *"I'm on it... Ask me again: so?"* so the
  r1 does not time out; a short follow-up (*"so?"* / *"alors ?"*) reads the finished answer without
  re-prompting the agent.
- Never expose port `8091` beyond `127.0.0.1`.
- Never commit `config.json`, `roles.json`, `assistant/AGENTS.local.md`, `journal.log`, `programs.json`,
  `builds.json`, `notices.json`, `builder/jobs/` or `photos/`.
