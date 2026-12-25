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
BUILDER = "herdr-builder"  # second model name, for OS3's "background" setting (its memory digests): never relayed
SUBMIT = "submit_package"  # the studio's own request to its model: answered by the herdr "builder" agent
BUILD_WAIT = 900
REVIEW = "You check the screens of a small program"   # start of the studio's request to look at the result
STUDIO = "capability_studio"  # tool only offered to the worker that makes a program; it runs on the "main" model
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "messager-r1"
LOG = STATE / "r1-bridge.log"
OS3_TOOLS = STATE / "os3-tools.json"  # definitions of the tools OS3 offers in a conversation
SAMPLES = STATE / "builder-samples"  # full requests of the program worker, readable by this account only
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


def call_relay(payload, timeout=None):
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
        if payload.get("action") == "build":
            return herdr_relay.build(payload)
        from messenger import list_agents
        agent = next((a for a in list_agents() if a["pane"] == pane_id), None)
        return herdr_relay.direct_to_agent(agent, payload)
    timeout = timeout or OPTS.wait + 20
    cmd = ["ssh", "-T", "-i", OPTS.key, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
           "-o", "StrictHostKeyChecking=accept-new", OPTS.host]
    try:
        p = subprocess.run(cmd, input=json.dumps(payload).encode(), capture_output=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"relay: no answer within {timeout} s")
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


def studio_call(sentence, offered, rid):
    """The one call OS3's program worker is told to make: hand the user's words to capability_studio.

    New programs only. Returns (call or None, reason when None). Nothing else the worker holds is ever used."""
    task = re.search(r"<task>(.*?)(</task>|\Z)", sentence, re.S)
    task = (task.group(1) if task else sentence).strip()
    task = re.split(r"\s*Pictures the user sent with this request\b", task)[0]  # they name files on a computer: left out
    said = re.search(r"The user said:\s*(.+)", task, re.S)
    words = (said.group(1) if said else task).strip()[:3000]
    known = re.search(r"\bcap_[a-z0-9]{6,32}\b", task)
    if known:
        args = {"action": "revise", "capabilityId": known.group(0), "change": words, "said": words}
    else:
        args = {"action": "make", "request": words}
    schema = next((t["function"].get("parameters") or {} for t in offered
                   if (t.get("function") or {}).get("name") == STUDIO), {})
    action = (schema.get("properties") or {}).get("action") or {}
    if not words or args["action"] not in action.get("enum", [args["action"]]):
        return None, "OS3 changed its program studio"
    return {"id": "call_" + rid[7:], "type": "function",
            "function": {"name": STUDIO, "arguments": json.dumps(args, ensure_ascii=False)}}, None


def build_payload(body):
    """The studio's request as text for the builder agent: rules, then the exchange so far, then the answer's schema."""
    talk, system = [], []
    for m in body.get("messages") or []:
        text = text_of(m.get("content"))
        if m.get("role") in ("system", "developer"):
            system.append(text)
            continue
        for c in m.get("tool_calls") or []:
            text += "\n" + str((c.get("function") or {}).get("arguments") or "")
        who = {"assistant": "Your previous package", "tool": "The studio's answer to it"}.get(m.get("role"), "The studio")
        talk.append(f"# {who}\n\n{text.strip()}")
    schema = next(((t["function"].get("parameters") or {}) for t in body.get("tools") or []
                   if (t.get("function") or {}).get("name") == SUBMIT), {})
    return {"action": "build", "system": "\n\n".join(system), "conversation": "\n\n".join(talk), "schema": schema}


def review_payload(body):
    """The studio's request to look at the program's screens, or None if this is not one."""
    d = build_payload(body)
    if body.get("tools") or not d["system"].startswith(REVIEW):
        return None
    urls = [((p.get("image_url") or {}).get("url") or "") for m in body.get("messages") or []
            if isinstance(m.get("content"), list) for p in m["content"] if p.get("type") == "image_url"]
    images = [u.split(",", 1)[1] for u in urls if re.match(r"data:image/(png|jpe?g);base64,", u)]
    if not images or len(images) != len(urls):
        return None
    lists = {"type": "array", "items": {"type": "string"}}
    return {**d, "kind": "review", "images": images,
            "schema": {"type": "object", "properties": {"problems": lists, "advice": lists}, "required": ["problems", "advice"]}}


def declined(schema, why, instead):
    """A package that builds nothing and says why, in the shape the studio asks for."""
    empty = {"string": "", "array": [], "integer": 0, "number": 0, "boolean": False, "object": {}}
    props = schema.get("properties") or {}
    d = {k: empty.get((props.get(k) or {}).get("type"), "") for k in schema.get("required") or []}
    d.update(checksJson="[]", cannotBuild=why, canBuildInstead=instead)
    return d


def is_internal(body, sentence):
    """An OS3 request that is not the conversation with the user: no r1 tool offered, yet a long system prompt."""
    if any(n in r1_tools.ALLOWED for n in r1_tools.tool_names(body.get("tools"))):
        return False
    system = sum(len(text_of(m.get("content"))) for m in body.get("messages") or []
                 if m.get("role") in ("system", "developer"))
    return system > 1000 and "<user" not in sentence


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


def record_sample(body):
    """Keep the last full requests of the program worker, to learn how OS3 has programs built (--keep-samples only:
    they hold the user's words and OS3's memory of them)."""
    if not getattr(OPTS, "keep_samples", False):
        return
    try:
        SAMPLES.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = SAMPLES / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}.json"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False)
        for old in sorted(SAMPLES.glob("*.json"))[:-40]:
            old.unlink()
        log(f"builder request kept: {path.name}")
    except Exception as e:  # noqa: BLE001
        log(f"builder request not kept: {e}")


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
                {"object": "list", "data": [{"id": m, "object": "model", "owned_by": "local"} for m in (MODEL, BUILDER)]}))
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
            if self.path == "/ui/os3/builder":
                known = [{"file": p.name, "request": json.loads(p.read_text(encoding="utf-8"))}
                         for p in sorted(SAMPLES.glob("*.json"))]
                self.send(200, "application/json", json.dumps(known, ensure_ascii=False))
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

    def studio_model(self, body, payload):
        """Answer OS3's program studio with the builder agent's package (or review). Takes minutes: keep the stream alive."""
        review = payload.get("kind") == "review"
        rid, created, t0 = "bridge-" + uuid.uuid4().hex[:12], int(time.time()), time.time()
        box = {}

        def work():
            try:
                box["r"] = call_relay(payload, timeout=BUILD_WAIT)
            except Exception as e:  # noqa: BLE001 - told to the user as a refusal below
                box["r"] = {"erreur": str(e)}
        log(f"studio: {'review' if review else 'package'} asked, {len(payload['system'])} characters of rules, stream={bool(body.get('stream'))}")
        t = threading.Thread(target=work, daemon=True)
        t.start()
        stream = bool(body.get("stream"))

        def chunk(delta, finish=None, **more):
            d = {"id": rid, "object": "chat.completion.chunk", "created": created, "model": body.get("model") or MODEL,
                 "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            d.update(more)
            self.wfile.write(f"data: {json.dumps(d, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()
        if stream:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            chunk({"role": "assistant", "content": ""})
        while t.is_alive():
            t.join(8)
            if stream and t.is_alive():
                try:
                    chunk({"content": ""})
                except OSError:
                    log(f"studio: OS3 hung up after {time.time() - t0:.0f} s; the builder may still finish")
                    record_event("OS3 program studio", "hung up", ok=False)
                    return
        package = box["r"].get("package")
        ok = isinstance(package, dict)
        if not ok:
            log(f"studio: no answer: {box['r'].get('erreur')}")
            fr = "French" in payload["conversation"]
            package = declined(payload["schema"],
                               "Le fabricant local n'a pas pu écrire le programme." if fr else "The local builder could not write the program.",
                               "Tu peux redemander dans un moment." if fr else "You can ask again in a moment.")
        call = {"id": "call_" + rid[7:], "type": "function",
                "function": {"name": SUBMIT, "arguments": json.dumps(package, ensure_ascii=False)}}
        text = json.dumps(package, ensure_ascii=False) if ok else ""  # no review: say nothing rather than "all fine"
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        if stream:
            chunk({"content": text} if review else {"tool_calls": [dict(index=0, **call)]})
            chunk({}, "stop" if review else "tool_calls")
            if (body.get("stream_options") or {}).get("include_usage"):
                chunk({}, None, choices=[], usage=usage)
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.send(200, "application/json", json.dumps({
                "id": rid, "object": "chat.completion", "created": created, "model": body.get("model") or MODEL,
                "choices": [{"index": 0, "finish_reason": "stop" if review else "tool_calls",
                             "message": {"role": "assistant", "content": text} if review
                             else {"role": "assistant", "content": None, "tool_calls": [call]}}],
                "usage": usage}, ensure_ascii=False))
        record_shape(body, "studio review" if review else "studio", self.headers.get("User-Agent") or "")
        log(f"studio: {'answer' if ok else 'refusal'} sent in {time.time() - t0:.0f} s")
        record_event("OS3 program studio", f"{('review' if review else 'package') if ok else 'no answer'}, {time.time() - t0:.0f} s", ok=ok)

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
        if SUBMIT in r1_tools.tool_names(body.get("tools")):
            record_sample(body)
            self.studio_model(body, build_payload(body))
            return
        review = review_payload(body)
        if review:
            record_sample(body)
            self.studio_model(body, review)
            return
        studio = STUDIO in r1_tools.tool_names(body.get("tools"))
        builder = studio or body.get("model") == BUILDER
        if studio:
            record_sample(body)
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
        internal = (not builder and not ping_tool and not is_memory_job(sentence)
                    and not any(n.startswith("save_") for n in tools) and is_internal(body, sentence))
        if internal:
            record_sample(body)
        rid = "bridge-" + uuid.uuid4().hex[:12]
        created, t0 = int(time.time()), time.time()
        call, reply, has_photo, memory_job = None, None, False, False
        lang = guess_lang(re.sub(r"<[^>]+>", " ", sentence))
        is_result = bool(msgs) and msgs[-1].get("role") == "tool"
        answered = r1_tools.call_of_result(msgs) if is_result else None
        last_call = (msgs[-1].get("tool_calls") or [{}])[0] if msgs and msgs[-1].get("role") == "assistant" else {}
        last_name = (last_call.get("function") or {}).get("name")
        if studio:
            if is_result:
                reply = "## Result\n" + (r1_tools.result_text(msgs[-1].get("content")) or "No result.")
                log(f"program worker: studio answered: {reply[10:300]}")
            else:
                call, why = studio_call(sentence, offered, rid)
                reply = None if call else f"## Result\nNot made: {why}."
                log("program worker: request handed to the studio" if call else f"program worker: {why}")
        elif internal:
            reply = ""
            log("OS3 internal request: answered empty without the relay")
        elif is_result and answered and answered[1] in r1_tools.ALLOWED:
            reply, call = self.after_r1_tool(answered, msgs, offered, rid, lang)
        elif last_name in r1_tools.ALLOWED:
            # OS3 ran the tool but sent no result: say the assistant's text (or "done") rather than relay context
            with STATE_LOCK:
                pending = PENDING.pop(last_call.get("id"), None)
            reply = (pending or {}).get("say") or say("tool_done", lang)
            log(f"r1 tool {last_name}: no result message from OS3, said the assistant's text")
        elif trailing_context and not is_result and not builder:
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
        elif builder:
            reply = ""
            log("OS3 background job: answered empty without the relay")
        else:
            payload = {"action": "direct", "texte": sentence, "attente": OPTS.wait}
            photo = find_photo(users[-1].get("content") if users else None, sentence)
            if photo:
                has_photo = True
                payload["image_b64"] = photo["b64"]
                log(f"photo: {photo['size'] // 1024} KB, from {photo['source']}")
            reply, call = self.from_relay(call_relay(payload), msgs, offered, rid, lang)
        kind = ("program worker" if studio else "internal" if internal else "background job" if builder else "memory job" if memory_job else "tool result" if is_result else "ping check" if ping_tool and "ping" in sentence.lower()
                else "background job" if sentence.lstrip().startswith("[") else "conversation")
        finish = "tool_calls" if call else "stop"
        if stream:
            delta = ({"role": "assistant", "tool_calls": [dict(index=0, **call)]} if call
                     else {"role": "assistant", "content": reply})

            def chunk(d, f):
                return json.dumps({"id": rid, "object": "chat.completion.chunk", "created": created, "model": body.get("model") or MODEL,
                                   "choices": [{"index": 0, "delta": d, "finish_reason": f}]}, ensure_ascii=False)
            self.send(200, "text/event-stream",
                      f"data: {chunk(delta, None)}\n\ndata: {chunk({}, finish)}\n\ndata: [DONE]\n\n")
        else:
            message = ({"role": "assistant", "content": None, "tool_calls": [call]} if call
                       else {"role": "assistant", "content": reply})
            self.send(200, "application/json", json.dumps({
                "id": rid, "object": "chat.completion", "created": created, "model": body.get("model") or MODEL,
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}, ensure_ascii=False))
        elapsed = time.time() - t0
        record_shape(body, kind, self.headers.get("User-Agent") or "")  # after the answer: no added delay
        what = f"call to {call['function']['name']}" if call else f"{len(reply)} characters"
        log(f"answer: {what} in {elapsed:.1f} s")
        if call and call["function"]["name"] in r1_tools.ALLOWED:
            record_event(f"r1 tool: {call['function']['name']}", f"{elapsed:.1f} s")
        elif call and not studio:
            record_event("OS3 ping check", "ok")
        elif builder or internal:
            record_event("OS3 program worker" if studio else "OS3 internal request" if internal else "OS3 background job",
                         f"{elapsed:.1f} s" if studio else "not relayed")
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
    a.add_argument("--keep-samples", action="store_true",
                   help="keep OS3's full program requests on disk, for debugging (they hold personal text)")
    a.add_argument("--dry-run", action="store_true", help="answer without calling herdr or SSH")
    OPTS = a.parse_args()

    if not OPTS.keep_samples and SAMPLES.is_dir():  # left by an earlier version or a debugging session
        for old in SAMPLES.glob("*.json"):
            old.unlink()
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
