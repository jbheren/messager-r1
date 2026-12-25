#!/usr/bin/env python3
"""r1_bridge.py - fake OpenAI model + minimal local web UI for rabbit OS3 -> herdr.

Listens on 127.0.0.1:8091 (OpenAI-compatible /v1/models and /v1/chat/completions), answers OS3's
tool-call check ("call the ping function") by itself, and forwards your voice prompt (and optional
r1 photo, 8 MB max) directly to an agent running in herdr. Also serves a zero-dependency local
status & agent-picker UI at http://127.0.0.1:8091/ (disable with --no-ui).

Two ways to run it (Python 3.8+, standard library only):
  1. Single machine (simplest):
       python3 r1_bridge.py                # picks your agent interactively (or roles.json)
       python3 r1_bridge.py --open         # same, and opens the web UI in your browser
       python3 r1_bridge.py --pane w8:p2   # binds directly to one herdr pane
  2. Sandboxed account or two machines (over locked-down SSH):
       MESSAGER_HOST=user@herdr-machine python3 r1_bridge.py

OS3 settings: main -> local model, URL http://127.0.0.1:8091/v1, model "herdr-assistant".

r1 device tools: when the agent asks for one (see r1_tools.py) and it is allowed and offered by OS3 in
the current request, the bridge returns it to OS3 as an OpenAI tool call; OS3 runs it on the r1 and
sends the result back (role=tool), and the bridge then says the agent's text, or passes the result
back to the agent for tools that read something.
"""
import argparse
import base64
import hashlib
from collections import deque
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import r1_tools  # noqa: E402
from messenger import guess_lang, say  # noqa: E402
PHOTO_MAX = 8 * 1024 * 1024
MODEL = "herdr-assistant"
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "messager-r1"
LOG = STATE / "r1-bridge.log"
OS3_TOOLS = STATE / "os3-tools.json"  # definitions of the tools OS3 offers in a conversation
SHAPES = STATE / "os3-shapes.json"   # what OS3 sends: names, sizes and fingerprints, never the text itself
# Path of an attached photo quoted by OS3 in the text (the rabbit agent's "attachments" folder)
PHOTO_PATH = re.compile(r"(/[^\s\"'<>|*?]*?/attachments/[^\s\"'<>|*?/]+\.(?:jpe?g|png))", re.I)

OPTS = None
LOCAL_RELAY = None      # tuple (herdr_relay_module, active_pane_id) in local mode
STATE_LOCK = threading.Lock()
EVENTS = deque(maxlen=25)
PENDING = {}            # tool call id -> {"name", "say", "t"}: what to say once OS3 has run it
PENDING_TTL = 600

FAVICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="32" height="32">
  <rect x="1.5" y="1.5" width="29" height="29" rx="5" fill="#1a1b26" stroke="#ff5a1f" stroke-width="2"/>
  <rect x="5" y="5" width="15" height="15" rx="2" fill="#13151f" stroke="#3b4261" stroke-width="1"/>
  <path d="M8.5 10.5 L11.5 13 L8.5 15.5" fill="none" stroke="#7aa2f7" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
  <line x1="13.5" y1="15.5" x2="17" y2="15.5" stroke="#7dcfff" stroke-width="1.8" stroke-linecap="round"/>
  <rect x="23" y="5.5" width="4" height="4" rx="1" fill="#24283b" stroke="#565f89" stroke-width="1"/>
  <rect x="23" y="12" width="4" height="10" rx="2" fill="#ff5a1f"/>
  <line x1="5.5" y1="25" x2="19.5" y2="25" stroke="#3b4261" stroke-width="1.5" stroke-linecap="round"/>
</svg>"""

UI_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>messager-r1 — bridge</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<style>
  :root {
    --bg: #1a1b26; --card: #24283b; --card2: #1f2335; --border: #3b4261;
    --fg: #c0caf5; --muted: #565f89; --blue: #7aa2f7; --cyan: #7dcfff;
    --green: #9ece6a; --orange: #ff5a1f; --red: #f7768e;
  }
  [data-theme="light"] {
    --bg: #e1e2e7; --card: #eef0f6; --card2: #d5d6db; --border: #b4b7c7;
    --fg: #3760bf; --muted: #6172b0; --blue: #2e7de9; --cyan: #007197;
    --green: #587539; --orange: #e04a12; --red: #d20065;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font: 13px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    background: var(--bg); color: var(--fg); padding: 20px; max-width: 820px; margin: 0 auto;
  }
  header {
    display: flex; align-items: center; justify-content: space-between;
    padding-bottom: 14px; margin-bottom: 16px; border-bottom: 1px solid var(--border);
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .brand h1 { font-size: 16px; font-weight: 700; letter-spacing: 0.02em; }
  .brand .sub { font-size: 11px; color: var(--muted); }
  .pill {
    display: inline-flex; align-items: center; gap: 6px; font-size: 11px;
    padding: 3px 9px; border-radius: 999px; border: 1px solid var(--border); background: var(--card);
  }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--green); }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 12px; }
  @media (max-width: 680px) { .grid { grid-template-columns: 1fr; } }
  section {
    background: var(--card); border: 1px solid var(--border); border-radius: 6px; padding: 14px;
  }
  h2 {
    font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted);
    margin-bottom: 10px; display: flex; align-items: center; justify-content: space-between;
  }
  .kv { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 5px 0; }
  .kv code { color: var(--cyan); font-size: 12px; word-break: break-all; }
  button {
    font: inherit; font-size: 11px; color: var(--fg); background: var(--card2);
    border: 1px solid var(--border); border-radius: 4px; padding: 4px 9px; cursor: pointer;
  }
  button:hover { border-color: var(--blue); color: var(--blue); }
  button.primary { background: var(--orange); border-color: var(--orange); color: #fff; font-weight: 700; }
  button.primary:hover { opacity: 0.9; color: #fff; }
  .agent {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 7px 9px; border: 1px solid var(--border); border-radius: 4px; margin-bottom: 6px;
    background: var(--card2); cursor: pointer;
  }
  .agent:hover { border-color: var(--blue); }
  .agent.active { border-color: var(--orange); box-shadow: inset 3px 0 0 var(--orange); }
  .agent .meta { color: var(--muted); font-size: 11px; }
  .badge { font-size: 10px; padding: 1px 6px; border-radius: 3px; border: 1px solid var(--border); }
  .badge.working { color: var(--orange); border-color: var(--orange); }
  .badge.idle, .badge.done { color: var(--green); border-color: var(--green); }
  .test-row { display: flex; gap: 8px; margin-bottom: 8px; }
  input[type="text"] {
    flex: 1; font: inherit; font-size: 12px; color: var(--fg); background: var(--card2);
    border: 1px solid var(--border); border-radius: 4px; padding: 6px 9px; outline: none;
  }
  input[type="text"]:focus { border-color: var(--blue); }
  .reply {
    font-size: 12px; color: var(--cyan); background: var(--card2); border: 1px solid var(--border);
    border-radius: 4px; padding: 8px 10px; min-height: 36px; white-space: pre-wrap; display: none;
  }
  .log { max-height: 220px; overflow-y: auto; font-size: 11px; }
  .log-row {
    display: grid; grid-template-columns: 62px 1fr auto; gap: 8px; padding: 5px 0;
    border-bottom: 1px dashed var(--border);
  }
  .log-row:last-child { border-bottom: 0; }
  .ts { color: var(--muted); }
  .dur { color: var(--green); white-space: nowrap; }
  .err { color: var(--red); }
  footer {
    margin-top: 12px; font-size: 11px; color: var(--muted);
    display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px;
  }
</style>
</head>
<body>
<header>
  <div class="brand">
    <img src="/favicon.svg" width="28" height="28" alt="messager-r1">
    <div>
      <h1>messager-r1</h1>
      <div class="sub">rabbit r1 (OS3) &rarr; herdr bridge</div>
    </div>
  </div>
  <div style="display:flex;align-items:center;gap:8px">
    <span class="pill"><span class="dot"></span><span id="mode">loading...</span></span>
    <button id="theme-btn" title="Toggle theme">theme</button>
  </div>
</header>

<div class="grid">
  <section>
    <h2>OS3 Settings <span>local model</span></h2>
    <div class="kv"><span>URL</span><code id="os3-url">-</code><button onclick="copyEl('os3-url', this)">copy</button></div>
    <div class="kv"><span>Model</span><code id="os3-model">herdr-assistant</code><button onclick="copyEl('os3-model', this)">copy</button></div>
    <div class="kv"><span>API key</span><code style="color:var(--muted)">(leave empty)</code></div>
  </section>

  <section>
    <h2>Target Agent <button id="refresh-btn" onclick="refresh()">refresh</button></h2>
    <div id="agents">Loading...</div>
  </section>
</div>

<section style="margin-bottom:12px">
  <h2>Quick Test <span id="test-meta"></span></h2>
  <form class="test-row" onsubmit="sendTest(event)">
    <input id="test-input" type="text" placeholder="Type a voice prompt as if from your rabbit r1...">
    <button class="primary" id="test-btn" type="submit">Send</button>
  </form>
  <div class="reply" id="test-reply"></div>
</section>

<section>
  <h2>Live Activity <span id="evt-count">0</span></h2>
  <div class="log" id="log"><div class="ts">Waiting for requests...</div></div>
</section>

<footer>
  <span>Bound to 127.0.0.1 only &middot; zero external dependencies</span>
  <span><a href="https://nofutu.re" target="_blank" rel="noopener" style="color:var(--muted);text-decoration:none">nofutu.re</a></span>
</footer>

<script>
const $ = id => document.getElementById(id);
const savedTheme = localStorage.getItem('r1-theme');
if (savedTheme) document.documentElement.setAttribute('data-theme', savedTheme);
$('theme-btn').onclick = () => {
  const cur = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', cur);
  localStorage.setItem('r1-theme', cur);
};

async function copyEl(id, btn) {
  try { await navigator.clipboard.writeText($(id).textContent); btn.textContent = 'copied'; setTimeout(() => btn.textContent = 'copy', 1200); }
  catch { btn.textContent = 'select'; }
}

function esc(s) {
  return String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}

async function selectPane(pane) {
  await fetch('/ui/select', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({pane}) });
  refresh();
}

async function sendTest(ev) {
  ev.preventDefault();
  const text = $('test-input').value.trim();
  if (!text) return;
  $('test-btn').disabled = true; $('test-btn').textContent = '...';
  $('test-reply').style.display = 'block'; $('test-reply').textContent = 'Waiting for agent...';
  $('test-meta').textContent = '';
  try {
    const r = await fetch('/ui/test', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({text}) });
    const d = await r.json();
    $('test-reply').textContent = d.reply || d.error || '(empty)';
    if (d.seconds != null) $('test-meta').textContent = d.seconds + ' s';
    $('test-input').value = '';
  } catch (e) {
    $('test-reply').textContent = 'Error: ' + e;
  } finally {
    $('test-btn').disabled = false; $('test-btn').textContent = 'Send';
    refresh();
  }
}

async function refresh() {
  try {
    const r = await fetch('/ui/state');
    const d = await r.json();
    $('mode').textContent = d.mode_label;
    $('os3-url').textContent = d.os3_url;
    $('os3-model').textContent = d.model;
    if (d.mode === 'local') {
      $('refresh-btn').style.display = '';
      if (!d.agents.length) {
        $('agents').innerHTML = '<div class="ts">No open herdr agents found.</div>';
      } else {
        $('agents').innerHTML = d.agents.map(a => {
          const act = a.pane === d.active_pane ? ' active' : '';
          const nm = esc(a.name || a.type);
          const fld = a.folder ? ' [' + esc(a.folder) + ']' : '';
          return `<div class="agent${act}" onclick="selectPane('${esc(a.pane)}')">
            <div><strong>${nm}</strong> <span class="meta">${esc(a.pane)}${fld}</span></div>
            <span class="badge ${esc(a.status)}">${esc(a.status)}</span>
          </div>`;
        }).join('');
      }
    } else {
      $('refresh-btn').style.display = 'none';
      $('agents').innerHTML = `<div class="meta">${esc(d.target_info)}</div>`;
    }
    $('evt-count').textContent = d.events.length;
    if (!d.events.length) {
      $('log').innerHTML = '<div class="ts">Waiting for requests...</div>';
    } else {
      $('log').innerHTML = d.events.map(e => {
        const cls = e.ok ? 'dur' : 'err';
        const tag = e.photo ? ' [photo]' : '';
        return `<div class="log-row"><span class="ts">${esc(e.time)}</span><span>${esc(e.summary)}${tag}</span><span class="${cls}">${esc(e.meta)}</span></div>`;
      }).join('');
    }
  } catch {}
}

refresh();
setInterval(refresh, 2500);
</script>
</body>
</html>"""


def log(text):
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {text}\n")
    except OSError:
        pass


def record_event(summary, meta, ok=True, photo=False):
    with STATE_LOCK:
        EVENTS.appendleft({
            "time": time.strftime("%H:%M:%S"),
            "summary": summary[:140],
            "meta": meta,
            "ok": ok,
            "photo": photo,
        })


def pick_local_agent(pane_arg):
    """Resolve a target herdr agent on this machine: --pane, roles.json (assistant), or interactive menu."""
    sys.path.insert(0, str(HERE))
    import herdr_relay  # noqa: E402
    from messenger import list_agents, resolve_role  # noqa: E402

    agents = list_agents()
    if not agents:
        sys.exit("No running agents found in herdr. Open an agent in herdr first, then re-run.")

    if pane_arg:
        for a in agents:
            if a["pane"] == pane_arg:
                return herdr_relay, a
        available = ", ".join(f"{a['pane']} ({a['name'] or a['type']})" for a in agents)
        sys.exit(f"Pane {pane_arg!r} not found in herdr. Open agents: {available}")

    configured = resolve_role("assistant")
    if configured:
        return herdr_relay, configured

    if len(agents) == 1:
        return herdr_relay, agents[0]

    if not sys.stdin.isatty():
        return herdr_relay, agents[0]

    print("Open herdr agents:")
    for i, a in enumerate(agents, 1):
        name = a["name"] or a["type"]
        folder = f" [{a['folder']}]" if a["folder"] else ""
        print(f"  {i}. {a['pane']}  {name}{folder} ({a['status']})")
    while True:
        choice = input(f"Pick the agent for your rabbit r1 [1-{len(agents)}]: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(agents):
            return herdr_relay, agents[int(choice) - 1]
        print("Enter a valid number.")


def call_relay(payload):
    """Forward the payload to herdr: dry-run, local in-process, or SSH forced command."""
    if OPTS.dry_run:
        time.sleep(0.5)
        if payload.get("resultat_outil"):
            r = payload["resultat_outil"]
            return {"reponse": f"received (dry run): result of {r['name']}: {r.get('content')}"}
        if payload.get("texte", "").startswith("DRYRUN_RELAY "):  # tests: the relay answer to fake
            return json.loads(payload["texte"][len("DRYRUN_RELAY "):])
        img = f" [image, {len(payload['image_b64'])} base64 chars]" if payload.get("image_b64") else ""
        return {"reponse": f"received (dry run): {payload['texte']}{img}"}
    with STATE_LOCK:
        local = LOCAL_RELAY
    if local is not None:
        herdr_relay, pane_id = local
        from messenger import list_agents
        agent = next((a for a in list_agents() if a["pane"] == pane_id), None)
        return herdr_relay.direct_to_agent(agent, payload)
    cmd = ["ssh", "-T", "-i", OPTS.key, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
           "-o", "StrictHostKeyChecking=accept-new", OPTS.host]
    try:
        p = subprocess.run(cmd, input=json.dumps(payload).encode(), capture_output=True,
                           timeout=OPTS.wait + 20)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"relay: no answer within {OPTS.wait + 20} s")
    out = p.stdout.decode("utf-8", "replace").strip()
    if not out:
        raise RuntimeError(f"relay unreachable (ssh exit {p.returncode}): "
                           f"{p.stderr.decode('utf-8', 'replace').strip()}")
    return json.loads(out)


def is_memory_job(sentence):
    """OS3's own memory upkeep, sent to the main model about once an hour: not the user speaking."""
    s = sentence.lstrip()
    return ((s.startswith("[Observation Time]") and "[Recent Extracted Facts]" in s)
            or (s.startswith("[Skills you already stored]") and "[Your notes as they stand]" in s))


def text_of(content):
    if isinstance(content, str):
        return content
    return " ".join(p.get("text", "") for p in content or [] if isinstance(p, dict) and p.get("type") == "text")


def find_photo(content, text):
    """Photo in the last user message: an image_url data part, else an attachment path quoted in the text."""
    if isinstance(content, list):
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "image_url":
                continue
            url = part.get("image_url")
            url = url if isinstance(url, str) else (url or {}).get("url", "")
            m = re.match(r"^data:image/[a-zA-Z+.-]+;base64,(.+)$", url, re.S)
            if m:
                b64 = m.group(1)
                size = len(b64) * 3 // 4
                if size > PHOTO_MAX:
                    log(f"photo skipped: {size / 2**20:.1f} MB, over 8 MB")
                    return None
                return {"b64": b64, "size": size, "source": "parts"}
    home = Path.home().resolve()
    for m in PHOTO_PATH.finditer(text or ""):
        path = Path(m.group(1)).resolve()
        if home not in path.parents:   # never read outside the account's home folder
            continue
        if not path.is_file():
            log(f"photo quoted but missing: {path.name}")
            continue
        size = path.stat().st_size
        if size > PHOTO_MAX:
            log(f"photo skipped: {size / 2**20:.1f} MB, over 8 MB")
            return None
        return {"b64": base64.b64encode(path.read_bytes()).decode(), "size": size, "source": "attachment"}
    return None


def shape_of(body, kind, agent=""):
    """Outline of an OS3 request, to notice when OS3 changes. No sentence, no memory, no prompt text."""
    msgs = body.get("messages") or []
    tools = {}
    for t in body.get("tools") or []:
        f = t.get("function") or t
        tools[str(f.get("name"))] = hashlib.sha256(json.dumps(f, sort_keys=True).encode()).hexdigest()[:10]
    system = [text_of(m.get("content")) for m in msgs if m.get("role") in ("system", "developer")]
    return {
        "kind": kind,
        "client": agent,
        "options": {k: (v if isinstance(v, (bool, int, float)) else type(v).__name__)
                    for k, v in sorted(body.items()) if k not in ("messages", "tools")},
        "roles": sorted({str(m.get("role")) for m in msgs}),
        "parts": sorted({str(p.get("type")) for m in msgs if isinstance(m.get("content"), list)
                         for p in m["content"] if isinstance(p, dict)}),
        "tags": sorted({t for m in msgs if m.get("role") == "user"
                        for t in re.findall(r"<([a-z][a-z0-9_-]{2,40})[ >]", text_of(m.get("content")))})[:40],
        "system_chars": [len(t) for t in system],
        "tools": tools,
    }


def shape_changes(old, new):
    """Readable differences between two outlines of the same kind of request."""
    out = []
    a, b = old.get("tools", {}), new["tools"]
    for label, names in (("tools added", b.keys() - a.keys()), ("tools removed", a.keys() - b.keys()),
                         ("tools modified", {n for n in a.keys() & b.keys() if a[n] != b[n]})):
        if names:
            out.append(f"{label}: {', '.join(sorted(names))}")
    for k in ("client", "options", "roles", "parts", "tags"):
        if old.get(k) != new[k]:
            out.append(f"{k}: {json.dumps(old.get(k))} -> {json.dumps(new[k])}")
    before, after = sum(old.get("system_chars", [])), sum(new["system_chars"])
    if abs(after - before) > max(2000, before * 0.05):
        out.append(f"system prompt: {before} -> {after} characters")
    return out


def record_shape(body, kind, agent=""):
    """Keep the last outline of each kind of request and log what changed. Never breaks an answer."""
    try:
        new = shape_of(body, kind, agent)
        with STATE_LOCK:
            try:
                d = json.loads(SHAPES.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                d = {"last": {}, "changes": []}
            old = d["last"].get(kind)
            diff = shape_changes(old, new) if old else ["first request of this kind"]
            new["time"] = time.strftime("%Y-%m-%d %H:%M:%S")
            d["last"][kind] = new
            d["changes"] = (d["changes"] + [{"time": new["time"], "kind": kind, "what": x} for x in diff])[-200:]
            STATE.mkdir(parents=True, exist_ok=True)
            SHAPES.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
            if kind == "conversation" and new["tools"] and (new["tools"] != (old or {}).get("tools") or not OS3_TOOLS.exists()):
                OS3_TOOLS.write_text(json.dumps(body["tools"], ensure_ascii=False, indent=1), encoding="utf-8")
        for x in diff:
            log(f"OS3 change ({kind}): {x[:600]}")
    except Exception as e:  # noqa: BLE001 - watching must never cost the user an answer
        log(f"outline not recorded: {e}")


def ui_state():
    with STATE_LOCK:
        local = LOCAL_RELAY
        evts = list(EVENTS)
    base = {
        "model": MODEL,
        "os3_url": f"http://127.0.0.1:{OPTS.port}/v1",
        "events": evts,
    }
    if OPTS.dry_run:
        return {**base, "mode": "dry", "mode_label": "dry run", "target_info": "Dry-run mode (echoes requests without calling herdr)."}
    if local is not None:
        _, active_pane = local
        try:
            from messenger import list_agents
            agents = list_agents()
        except Exception:
            agents = []
        return {**base, "mode": "local", "mode_label": f"local · {active_pane}", "active_pane": active_pane, "agents": agents}
    return {**base, "mode": "ssh", "mode_label": "SSH relay", "target_info": f"Locked SSH relay -> {OPTS.host} (assistant role configured on the herdr host)."}


class Bridge(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _local_host_ok(self):
        host = (self.headers.get("Host") or "").lower().split(":")[0]
        return host in ("127.0.0.1", "localhost", "")

    def send(self, code, ctype, body):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

    def do_GET(self):
        if self.path.startswith("/v1/models"):
            self.send(200, "application/json", json.dumps(
                {"object": "list", "data": [{"id": MODEL, "object": "model", "owned_by": "local"}]}))
            return
        if not OPTS.no_ui and self._local_host_ok():
            if self.path in ("/", "/index.html"):
                self.send(200, "text/html", UI_HTML)
                return
            if self.path == "/favicon.svg":
                self.send(200, "image/svg+xml", FAVICON_SVG)
                return
            if self.path == "/ui/os3":
                with STATE_LOCK:
                    known = SHAPES.read_text(encoding="utf-8") if SHAPES.exists() else '{"last": {}, "changes": []}'
                self.send(200, "application/json", known)
                return
            if self.path == "/ui/os3/tools":
                with STATE_LOCK:
                    known = OS3_TOOLS.read_text(encoding="utf-8") if OS3_TOOLS.exists() else "[]"
                self.send(200, "application/json", known)
                return
            if self.path == "/ui/state":
                self.send(200, "application/json", json.dumps(ui_state(), ensure_ascii=False))
                return
        self.send(404, "application/json", '{"error":{"message":"not found"}}')

    def do_POST(self):
        if not OPTS.no_ui and self._local_host_ok() and self.path.startswith("/ui/"):
            self.handle_ui_post()
            return
        if not self.path.startswith("/v1/chat/completions"):
            log(f"ignored request: POST {self.path}")
            self.send(404, "application/json", '{"error":{"message":"not found"}}')
            return
        try:
            self.complete(self._read_json())
        except Exception as e:  # noqa: BLE001 - any failure goes back to OS3 as a readable 500
            log(f"error: {e}")
            record_event(f"error: {e}", "500", ok=False)
            self.send(500, "application/json", json.dumps({"error": {"message": f"bridge: {e}"}}))

    def handle_ui_post(self):
        global LOCAL_RELAY
        try:
            body = self._read_json()
        except Exception:
            self.send(400, "application/json", '{"error":"bad json"}')
            return
        if self.path == "/ui/select":
            with STATE_LOCK:
                if LOCAL_RELAY is None:
                    self.send(403, "application/json", '{"error":"pane selection is only available in local mode"}')
                    return
                pane = str(body.get("pane") or "").strip()
                if not pane:
                    self.send(400, "application/json", '{"error":"missing pane"}')
                    return
                LOCAL_RELAY = (LOCAL_RELAY[0], pane)
            log(f"UI switched target pane -> {pane}")
            record_event(f"Switched target agent to {pane}", "UI")
            self.send(200, "application/json", json.dumps({"ok": True, "pane": pane}))
            return
        if self.path == "/ui/test":
            text = str(body.get("text") or "").strip()
            if not text:
                self.send(400, "application/json", '{"error":"empty prompt"}')
                return
            t0 = time.time()
            try:
                reply = call_relay({"action": "direct", "texte": text, "attente": OPTS.wait}).get("reponse") or ""
                dt = round(time.time() - t0, 1)
                record_event(f"[test] {text}", f"{dt} s")
                self.send(200, "application/json", json.dumps({"reply": reply, "seconds": dt}, ensure_ascii=False))
            except Exception as e:  # noqa: BLE001
                record_event(f"[test] {text}", f"err: {e}", ok=False)
                self.send(500, "application/json", json.dumps({"error": str(e)}))
            return
        self.send(404, "application/json", '{"error":"not found"}')

    def from_relay(self, rel, msgs, offered, rid, lang):
        """Turn a relay answer into (spoken reply, OpenAI tool call or None)."""
        reply = (rel.get("reponse") or "").strip()
        tc = rel.get("tool_call")
        if not tc:
            return reply or "The bridge got no answer.", None
        name, args = tc.get("name"), tc.get("arguments")
        err = r1_tools.check_call(name, args, offered)
        if not err and r1_tools.calls_since_user(msgs) >= r1_tools.MAX_CHAIN:
            err = f"more than {r1_tools.MAX_CHAIN} r1 tools in a row"
        if err:
            log(f"r1 tool refused: {err}")
            record_event(f"r1 tool refused: {name}", "refused", ok=False)
            return (reply + " " if reply else "") + say("tool_refused", lang), None
        cid = "call_" + rid[7:]
        now = time.time()
        with STATE_LOCK:
            for k in [k for k, v in PENDING.items() if now - v["t"] > PENDING_TTL]:
                del PENDING[k]
            PENDING[cid] = {"name": name, "say": reply, "t": now}
        log(f"r1 tool: returned a call to {name} {json.dumps(args, ensure_ascii=False)[:200]}")
        return None, {"id": cid, "type": "function",
                      "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}

    def after_r1_tool(self, answered, msgs, offered, rid, lang):
        """OS3 ran an r1 tool we asked for: say the agent's text, or give the result back to it."""
        cid, name, _ = answered
        content = r1_tools.result_text(msgs[-1].get("content"))
        with STATE_LOCK:
            pending = PENDING.pop(cid, None)
        failed = re.search(r"(?i)\b(error|erreur|failed|échec|denied|refused)\b", content or "")
        log(f"r1 tool result: {name} ({len(content)} characters{', looks like a failure' if failed else ''})")
        if pending and pending["say"] and name not in r1_tools.READ_TOOLS and not failed:
            return pending["say"], None
        rel = call_relay({"action": "direct", "texte": "", "attente": OPTS.wait,
                          "resultat_outil": {"name": name, "content": content}})
        return self.from_relay(rel, msgs, offered, rid, lang)

    def complete(self, body):
        msgs = body.get("messages") or []
        trailing_context = len(msgs) - len(r1_tools.without_context(msgs))
        msgs = r1_tools.without_context(msgs)  # OS3's context-only messages are not the user speaking
        users = [m for m in msgs if m.get("role") == "user"]
        sentence = text_of(users[-1].get("content")) if users else ""
        offered = body.get("tools") or []
        tools = r1_tools.tool_names(offered)
        stream = bool(body.get("stream"))
        log(f"request: {len(msgs)} messages (last: {msgs[-1].get('role') if msgs else '-'}"
            f"{f', +{trailing_context} context-only' if trailing_context else ''}), "
            f"tools [{','.join(tools) or '-'}], stream={stream}, last sentence: {sentence[:160]}")
        ping_tool = next((n for n in tools if "ping" in n.lower()), None)
        rid = "bridge-" + uuid.uuid4().hex[:12]
        created, t0 = int(time.time()), time.time()
        call, reply, has_photo, memory_job = None, None, False, False
        lang = guess_lang(re.sub(r"<[^>]+>", " ", sentence))
        is_result = bool(msgs) and msgs[-1].get("role") == "tool"
        answered = r1_tools.call_of_result(msgs) if is_result else None
        last_call = (msgs[-1].get("tool_calls") or [{}])[0] if msgs and msgs[-1].get("role") == "assistant" else {}
        last_name = (last_call.get("function") or {}).get("name")
        if is_result and answered and answered[1] in r1_tools.ALLOWED:
            reply, call = self.after_r1_tool(answered, msgs, offered, rid, lang)
        elif last_name in r1_tools.ALLOWED:
            # OS3 ran the tool but sent no result: say the assistant's text (or "done") rather than relay context
            with STATE_LOCK:
                pending = PENDING.pop(last_call.get("id"), None)
            reply = (pending or {}).get("say") or say("tool_done", lang)
            log(f"r1 tool {last_name}: no result message from OS3, said the assistant's text")
        elif trailing_context and not is_result:
            # OS3 context with no r1 tool just before: never re-send the user's previous sentence
            reply = ""
            log("OS3 context-only message: answered without the relay")
        elif not is_result and is_memory_job(sentence):
            memory_job, reply = True, ""  # no facts to add; never disturb the agent for it
            log(f"OS3 memory job: answered empty without the relay (response_format: "
                f"{(body.get('response_format') or {}).get('type', '-')})")
        elif is_result:
            reply = "ok"
            log("OS3 check: tool result received, answered \"ok\" without the relay")
        elif ping_tool and "ping" in sentence.lower():
            call = {"id": "call_" + rid[7:], "type": "function", "function": {"name": ping_tool, "arguments": "{}"}}
            log(f"OS3 check: returned a call to {ping_tool} without the relay")
        else:
            payload = {"action": "direct", "texte": sentence, "attente": OPTS.wait}
            photo = find_photo(users[-1].get("content") if users else None, sentence)
            if photo:
                has_photo = True
                payload["image_b64"] = photo["b64"]
                log(f"photo: {photo['size'] // 1024} KB, from {photo['source']}")
            reply, call = self.from_relay(call_relay(payload), msgs, offered, rid, lang)
        kind = ("memory job" if memory_job else "tool result" if is_result else "ping check" if ping_tool and "ping" in sentence.lower()
                else "background job" if sentence.lstrip().startswith("[") else "conversation")
        finish = "tool_calls" if call else "stop"
        if stream:
            delta = ({"role": "assistant", "tool_calls": [dict(index=0, **call)]} if call
                     else {"role": "assistant", "content": reply})

            def chunk(d, f):
                return json.dumps({"id": rid, "object": "chat.completion.chunk", "created": created, "model": MODEL,
                                   "choices": [{"index": 0, "delta": d, "finish_reason": f}]}, ensure_ascii=False)
            self.send(200, "text/event-stream",
                      f"data: {chunk(delta, None)}\n\ndata: {chunk({}, finish)}\n\ndata: [DONE]\n\n")
        else:
            message = ({"role": "assistant", "content": None, "tool_calls": [call]} if call
                       else {"role": "assistant", "content": reply})
            self.send(200, "application/json", json.dumps({
                "id": rid, "object": "chat.completion", "created": created, "model": MODEL,
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}, ensure_ascii=False))
        elapsed = time.time() - t0
        record_shape(body, kind, self.headers.get("User-Agent") or "")  # after the answer: no added delay
        what = f"call to {call['function']['name']}" if call else f"{len(reply)} characters"
        log(f"answer: {what} in {elapsed:.1f} s")
        if call and call["function"]["name"] in r1_tools.ALLOWED:
            record_event(f"r1 tool: {call['function']['name']}", f"{elapsed:.1f} s")
        elif call:
            record_event("OS3 ping check", "ok")
        elif memory_job:
            record_event("OS3 memory job", "not relayed")
        elif is_result:
            pass
        else:
            clean_preview = re.sub(r"<[^>]+>", " ", sentence).strip()
            record_event(clean_preview or "(empty)", f"{elapsed:.1f} s", photo=has_photo)


def main():
    global OPTS, LOCAL_RELAY
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("--pane", default=os.environ.get("MESSAGER_PANE"),
                   help="local herdr pane id (e.g. w8:p2) for single-machine mode without SSH")
    a.add_argument("--host", default=os.environ.get("MESSAGER_HOST"),
                   help="user@machine running herdr_relay.py over SSH (sandboxed / two-machine mode)")
    a.add_argument("--key", default=os.environ.get("MESSAGER_SSH_KEY", str(Path.home() / ".ssh/messager_r1")),
                   help="SSH private key for --host mode")
    a.add_argument("--port", type=int, default=int(os.environ.get("BRIDGE_PORT", 8091)))
    a.add_argument("--wait", type=int, default=40, help="seconds the relay may wait for the agent")
    a.add_argument("--open", action="store_true", help="open the local web UI in your browser on startup")
    a.add_argument("--no-ui", action="store_true", help="disable the local web UI (API only)")
    a.add_argument("--dry-run", action="store_true", help="answer without calling herdr or SSH")
    OPTS = a.parse_args()

    if OPTS.dry_run:
        mode = "dry run"
    elif OPTS.host:
        mode = f"SSH -> {OPTS.host}"
    else:
        herdr_relay, agent = pick_local_agent(OPTS.pane)
        LOCAL_RELAY = (herdr_relay, agent["pane"])
        mode = f"local herdr pane {agent['pane']} ({agent['name'] or agent['type']})"

    server = ThreadingHTTPServer(("127.0.0.1", OPTS.port), Bridge)
    url = f"http://127.0.0.1:{OPTS.port}"
    banner = f"r1 bridge listening on {url}/v1 (model: {MODEL}) [{mode}]"
    print(banner, flush=True)
    if not OPTS.no_ui:
        print(f"Web UI: {url}/", flush=True)
        if OPTS.open:
            webbrowser.open(url + "/")
    log(banner)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
