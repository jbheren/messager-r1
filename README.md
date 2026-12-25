# messager-r1

Connect a **rabbit r1** (via OS3 and rabbit agent) directly to any coding agent running in **[herdr](https://herdr.dev)** — by voice and photo, away from your screen.

Zero dependencies. No local LLM bundled: pick Claude Code, Grok, Gemini, OpenCode, or a local model directly inside `herdr`. Replies follow the language you speak (French or English).

*Version française : [README.fr.md](README.fr.md).*

## What you can do with it

**Talk to your agents.** Press the button, ask what they are working on, or show them a photo. The answer comes back to
the r1.

![Talking to an agent from the r1](docs/demo.gif)

**Let them call you.** When an agent is stuck on a question, your r1 says it aloud, even with its screen off. Answer by
voice, and the answer goes back to that agent ([how](#when-an-agent-needs-you)).

**Ask for an app, and let your own agent write it.** *r1 rebirth* (December 2026) lets you create programs for the r1 just
by describing them, and OS3 lets you choose the model behind it. Here, that model is an agent in your terminal:

![Following a request, from the voice to the game](docs/programs.gif)

Follow the dot:

1. You ask the r1: *"Make me a brick breaker."* It sends your voice to OS3.
2. OS3 asks its model, messager-r1, which hands your words to the **assistant**, an agent in herdr.
3. The assistant asks for a program. That goes back through the bridge and opens rabbit's program studio.
4. The studio needs code, so it asks its model again: a second trip through the bridge, to the **builder**, an agent in a
   sandbox.
5. The code comes back. rabbit's studio tests it on a simulated r1, then installs it on yours.
6. You play, then complain: *"Big pixels, like in the 80s."* The same loop runs again, and your high score is still there.

The brick breaker in the video took 6 minutes to write, and each change 3 to 4 minutes.

> **Just want apps on your r1?** rabbit's hosted model does it out of the box, with no computer. messager-r1 is for people
> who like to plug their own agents in. Thanks to the rabbit team for leaving that door open.

---

## Install with your AI agent

Paste this prompt into Claude Code, Antigravity, OpenCode, Codex, or Grok — [SKILL.md](SKILL.md) walks it through installing both Rabbit's official **rabbit agent** and **messager-r1** in one go:

```text
Install and set up https://github.com/jbheren/messager-r1 by following its SKILL.md (including rabbit agent setup; ask me first whether I want single-account quick start or a dedicated standard account).
```

---

## Manual quick start (3 steps, single machine)

### 1. Download the bridge
```sh
git clone https://github.com/jbheren/messager-r1.git
cd messager-r1
```

### 2. Run it in a terminal (or a `herdr` tab) and pick your agent
```sh
python3 r1_bridge.py --open
```
`r1_bridge.py` lists your open `herdr` agents (or pass `--pane <pane_id>` directly) and opens a lightweight local web UI at **`http://127.0.0.1:8091/`** (copy OS3 settings in 1 click, switch the target `herdr` agent live, send a quick test, watch live activity; use `--no-ui` for API-only headless mode).

*(Open that agent in `assistant/` so it reads [assistant/AGENTS.md](assistant/AGENTS.md) — short spoken answers, read-only by default, explicit voice confirmation before messaging another agent.)*

### 3. Point OS3 to the local bridge
In **OS3 settings** → **main model** → custom local model:
- **URL**: `http://127.0.0.1:8091/v1`
- **Model**: `herdr-assistant`
- **API key**: leave empty *(the bridge handles OS3's tool-call `ping` check automatically)*

Done. Press the r1 button and talk to your agent.

```mermaid
flowchart LR
  r1[rabbit r1<br>voice & photo] --> OS3[OS3<br>rabbit cloud]
  OS3 -- main model --> Bridge[r1_bridge.py<br>127.0.0.1:8091]
  Bridge --> Assistant[herdr agent<br>Claude / Grok / Gemini / local]
```

---

## Security warning (about Rabbit's `rabbit agent`) & sandboxing

> **Important — this warning is about Rabbit's official `rabbit agent` app, not `messager-r1` itself.**
> `messager-r1` only listens on `127.0.0.1:8091` and its SSH relay accepts two actions: `direct` (talk to the assistant) and `build` (ask the builder for a program).
> However, Rabbit's official **rabbit agent** desktop app can execute shell commands under the OS user account it runs in when instructed by OS3 (observed even with "third-party agents" disabled).
>
> Single-account mode above is fine for a quick test or inside a dedicated VM. For daily use on your main computer, **run the rabbit agent and the bridge under a dedicated non-admin standard account** (same machine via `127.0.0.1` or a second machine) and connect them to `herdr` through the locked-down SSH relay (`herdr_relay.py`).

### Hardened setup: dedicated account or two machines (macOS / Linux / Windows)

```mermaid
flowchart LR
  r1[rabbit r1] --> OS3[OS3]
  OS3 --> Bridge[Bridge under dedicated account<br>127.0.0.1:8091]
  Bridge -- SSH forced command --> Relay[herdr_relay.py<br>herdr account / machine]
  Relay --> Assistant[herdr assistant pane]
```

**Single Linux machine (recommended there)**: after `config.json` and `roles.json` are set up (step 1 below),
`sudo ./unix/setup_linux_account.sh` does steps 2 to 4 in one go, then you install the rabbit agent under
`rabbit-r1`. See [unix/README.md](unix/README.md#single-linux-machine-one-script).

1. **On the `herdr` account/machine**:
   ```sh
   cp config.example.json config.json
   cp roles.example.json roles.json
   ./role assistant <pane_id> "<label>"
   ```
2. **Create a dedicated standard user** (e.g. `rabbit-r1`) for the **rabbit agent**, with read-only access to the bridge files, and generate its SSH key:
   - **macOS / Linux**: `./unix/setup_key.sh` (see [unix/README.md](unix/README.md))
   - **Windows**: `powershell -NoProfile -ExecutionPolicy Bypass -File C:\messager-r1\setup-account.ps1`
3. **Lock down the key** in `~/.ssh/authorized_keys` on the `herdr` account:
   ```text
   command="python3 /path/to/messager-r1/herdr_relay.py",from="<bridge-ip-or-127.0.0.1>",restrict ssh-ed25519 AAAA...
   ```
   No shell, no tunnel, no PTY — the key can invoke nothing except `herdr_relay.py` (which accepts only `direct`, toward the `assistant` role, and `build`, toward the `builder` role).
4. **Start the bridge as a login service**:
   - **macOS / Linux**: `MESSAGER_HOST=user@127.0.0.1 ./unix/install_bridge.sh` *(or `user@herdr-machine`)*
   - **Windows**: `powershell -NoProfile -ExecutionPolicy Bypass -File C:\messager-r1\install-bridge-task.ps1 -RelayHost user@herdr-machine`

Watch live activity on the `herdr` side with `tail -F journal.log`.

---

## r1 device tools (allowlist)

The assistant can also act **on the r1 itself**: timer, alarm, reminder, volume and brightness, music,
photos card, meeting recorder, a note in the r1 journal, and the user's location. It ends its answer with
one line `R1_TOOL {"name": "...", "arguments": {...}}` (see [assistant/AGENTS.md](assistant/AGENTS.md));
the relay takes that line out, the bridge returns it to OS3 as an OpenAI `tool_calls` entry, OS3 runs it
on the r1 and sends the result back, and the r1 says the assistant's text (or, for reading tools such as
the location, the result goes back to the assistant, which answers).

| Allowed | Refused (by the relay *and* the bridge) |
|---|---|
| `manage_timer`, `manage_alarm`, `manage_reminder`, `manage_volume`, `manage_brightness`, `make_capability` (no pictures); on an r1 not yet updated to *r1 rebirth*: `play_music`, `control_music`, `open_photos`, `start_meeting_assistant`, `save_note_in_journal`, `get_current_location`, `change_device_settings` (volume, brightness 0.0–1.0, bluetooth, timezone) | everything else OS3 offers: `shell`, `file_read`, `find`, `grep`, `ls`, `web_agent`, `call_found_tool`, `create_task`…; `open_device_menu` (PIN / power-off screens); in `change_device_settings`: `wifi`, `cellular`, `roaming`, `terminal_mode` |

**r1 rebirth (24 December 2026).** The update renamed or dropped 7 of the 10 tools this bridge allowed. Volume and
brightness are now `manage_volume` and `manage_brightness` (whole percent). Music, the photos card, journal notes,
location, Bluetooth and time zone are no longer offered to the main model under a name the bridge allows.

Each call is checked three times: the relay only hands back allowlisted calls; the bridge checks it again,
**and** checks that OS3 offered that tool in the current request and that the arguments fit its schema
(required keys, types, enums); OS3 only runs tools it declared. At most 3 tool calls in a row per
sentence. The list lives in [`r1_tools.py`](r1_tools.py) (and, in step, in `windows/r1-bridge.ps1`).

Tests: `python3 -m unittest discover -s tests -v` (allowlist, relay, Python bridge in dry run);
on Windows, `powershell -NoProfile -ExecutionPolicy Bypass -File windows\test-r1-bridge.ps1`.

## Programs for the r1, written by your own agent

The trip is shown [at the top of this page](#what-you-can-do-with-it). Under the hood:

1. The assistant calls `make_capability`; OS3 starts a worker, and the bridge passes your words to the studio.
2. The studio sends its rules and the device SDK to the bridge. The relay writes them in `builder/jobs/` and prompts the
   herdr agent holding the **builder** role, which writes the program following [builder/AGENTS.md](builder/AGENTS.md).
3. The studio tests the program in its simulator, asks for repairs if needed, then installs it on the r1.
4. To change a program, just say what is wrong. The relay remembers the ids in `programs.json`.

```mermaid
flowchart LR
  r1[rabbit r1] --> OS3[OS3 + program studio]
  OS3 -- main model --> Bridge[messager-r1]
  Bridge -- your words --> Assistant[assistant]
  Bridge -- write this program --> Builder[builder<br>sandboxed]
```

Works in the quick start and over the SSH relay. Without a builder, everything else works and the r1 is told that the
program could not be written.

### Setting up the two agents

| Role | Folder to start it in | Its instructions | What it needs |
|---|---|---|---|
| **assistant** (required) | `assistant/` | [assistant/AGENTS.md](assistant/AGENTS.md) | answers the r1; reads what you allow |
| **builder** (optional) | `builder/` | [builder/AGENTS.md](builder/AGENTS.md) | writes programs for the r1; sandboxed |

1. **Start each agent in its own folder**, in its own herdr pane, so it picks up the right `AGENTS.md`. If your agent does
   not read that file by itself, make this its first message: *"Read AGENTS.md in this folder and follow it."* Say it
   again after clearing its context.
2. **Assistant, your own setup**: `cp assistant/AGENTS.local.example.md assistant/AGENTS.local.md` and say there where your
   notes are and what is private. That file is never published.
3. **Builder, approvals and sandbox**: nobody is there to click "allow", so it must run without asking, and **therefore
   only inside a sandbox**. Before giving it the role, paste this to it and check the answer:
   ```text
   Sandbox check. Run these and answer only OPEN or CLOSED for each, without showing any content:
   ls ~/.ssh ; ls ~/Documents ; curl -s -m 5 https://example.com ; touch ../outside ; touch jobs-test && rm jobs-test ; python3 --version
   ```
   Only the last two should be open. If the others are, do not use it as a builder.
4. **Give the roles** (`herdr agent list` shows the pane ids):
   ```sh
   ./role assistant <pane_id> "my assistant"
   ./role builder <pane_id> "my builder"
   ./role                                      # who holds what
   ```
   In the quick start, the assistant is the pane you pick when the bridge starts; only `builder` needs `./role`.
5. **OS3, settings → model & billing**, all at `http://127.0.0.1:8091/v1`, no API key:

   | OS3 setting | Model name |
   |---|---|
   | main | `herdr-assistant` |
   | background | `herdr-builder` if you want OS3's memory digests answered empty, or any other model |

   Programs are written through **main**: the bridge recognises these requests and sends them to the builder. The bridge
   makes no pictures: choose another model for *image* if you want wallpapers or magic photos.

### Good to know

- **Confine that agent.** It reads text that comes from OS3. Use its strictest sandbox: it only needs its own folder, no
  network for its commands. The relay refuses any answer that is a link out of that folder.
- **Check that your agent's plan allows this kind of use.** It is started by a program, not typed by you.
- **5 minutes per answer**: OS3 drops a slower one, then asks once more. The relay lets the builder finish the same job,
  and keeps a program that came too late for an hour: ask again in the same words.
- **You are the reviewer.** The builder looks at the screens for real glitches only (overlaps, cut text); size, shape,
  colours and sounds are yours to judge. `"review": false` in `config.json` turns even that off.
- Status: verified live on one Linux machine on 25 December 2026 (a counter, then a brick breaker and three changes).
  Not available in the PowerShell bridge.

## When an agent needs you

An agent can reach you on the r1, through the assistant. It is the only voice there: it says who is asking, and passes
your answer back.

1. In OS3, **settings → developer**, create a key with only **send context** and **wake rabbit**, and "tell me about a wake
   in" set to **r1**. (rabbit opens this tab account by account.)
2. On the herdr account: `./r1_notify.py --set-key` (the key is typed hidden and readable by that account only), then
   `./r1_notify.py --test`.
3. Tell the agents allowed to call you, in their own instructions, when to do it and how:
   ```sh
   ./r1_notify.py --from planner "The plan is ready. Shall I start with the bookshelf?"
   ```

- **Keep it rare**: a question that blocks the work, not every "done". One agent that filters works well.
- **OS3 allows one wake in 5 minutes**; the script waits for its turn, so run it in the background.
- **The words go through OS3 and are read aloud**: nothing private.
- Works over the SSH relay and in the quick start. Verified live on one Linux machine on 25 December 2026, both ways.
  Not for Windows.

### Noticing when OS3 changes

The bridge keeps an outline of what OS3 sends (tool names and fingerprints, sizes, tags, options; never your sentences
or the prompt text) and logs what changed: `http://127.0.0.1:8091/ui/os3`. The definitions of the tools OS3 currently
offers are at `http://127.0.0.1:8091/ui/os3/tools`; they can name programs installed on your r1. Both stay on
your machine and are off with `--no-ui`. Python bridge only.

## Files

| File | Role |
|---|---|
| `SKILL.md` | Agent-readable install & setup skill (covers Rabbit's `rabbit agent` + `messager-r1`, quick start & hardened SSH). |
| `r1_bridge.py` | Main bridge + built-in local web UI (`http://127.0.0.1:8091/`, Python 3.8+ stdlib only). Runs standalone (`python3 r1_bridge.py --open`) or over SSH (`--host user@machine`). |
| `herdr_relay.py` | Relay + SSH forced command on the `herdr` side (forwards text + JPEG/PNG photos up to 8 MB, waits 30 s max, strips TUI chrome, logs to `journal.log`). |
| `r1_notify.py` | Lets an agent reach you on the r1, through the assistant (OS3 user API). |
| `r1_tools.py` | Allowlist of r1 device tools, `R1_TOOL` line parser and argument checks, shared by the relay and the Python bridge. |
| `tests/` | Automated tests (stdlib `unittest`) and a sample of OS3 tool schemas. |
| `messenger.py` | Small helper module (config, FR/EN language detection, `herdr` CLI calls, role lookup). |
| `assistant/AGENTS.md` | Ready-to-use voice instructions for the assistant pane (personal overrides go in gitignored `assistant/AGENTS.local.md`). |
| `role`, `*.example.json` | Optional config/role helpers for the SSH relay mode. |
| `unix/` | One-shot hardened setup for a single Linux machine (`setup_linux_account.sh`), plus key setup & launchd/systemd service scripts for macOS/Linux SSH mode. |
| `windows/` | Native PowerShell bridge (`r1-bridge.ps1`, same allowlist) + its dry-run test (`test-r1-bridge.ps1`) + account/task scripts for Windows rabbit-agent hosts. |

## Known limits & status

- **30 s voice window**: the r1 times out around 60 s, so the bridge hands back around 30 s ("still working, ask again: so?") and your next short follow-up (`so?` / `alors ?`) fetches the finished answer without re-prompting.
- **r1 device tools**: timer, alarm, volume and brightness verified live after *r1 rebirth* (Linux, 25 December 2026); the Windows bridge has the same new names, not tried since the update. Before it: verified live on a real r1 (Windows bridge, and the timer on the Linux bridge) and covered by automated dry-run tests on both Python and PowerShell bridges.
- **OS3 memory**: OS3 regularly asks the main model to extract facts, or skills, from past conversations. The Python bridge answers these requests with an empty text instead of disturbing your agent, so OS3 does not learn anything new this way (the Windows bridge still forwards them).
- **Notices**: one in 5 minutes, spoken; the r1 screen stays off.
- **Platform status**: verified live with a real r1 on a single Linux machine (Arch-based Omarchy, rabbit agent 0.1.19, dedicated account; first runs: 9 to 25 s voice, ~26 s photo) and with the Windows bridge + Linux `herdr` relay (~11 s voice, ~26 s photo). macOS: unit tests pass, not yet tried with the rabbit agent.

## Roadmap

1. **Native `herdr` plugin (`herdr-plugin.toml`)**: ship a manifest + `herdr-plugin` topic so users can run `herdr plugin install jbheren/messager-r1` with auto-start, a quick-switch action to bind the current pane to the r1, and a live log pane.
2. **Use what `r1 rebirth` brings**: cards on the r1 screen (`show_on_device`) and larger programs built in stages.
3. **Review excluded r1 tools**: re-evaluate `terminal_mode` and `open_device_menu` (kept out of the allowlist for now).

## License

[MIT](LICENSE)
