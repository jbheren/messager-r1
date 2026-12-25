#!/usr/bin/env python3
"""herdr relay for messager-r1: the only command the bridge machine's SSH key may run.

Reads one JSON request on stdin, forwards the r1 sentence (and optional photo) to the herdr
agent holding the "assistant" role, returns its reply as JSON, and logs everything to
journal.log (shown in a herdr tab with `tail -F journal.log`).

Protocol (field names kept in French for wire compatibility with deployed bridges):
  {"action": "direct", "texte": "...", "image_b64"?: "...", "attente"?: 30,
   "resultat_outil"?: {"name": "<r1 tool>", "content": "<what OS3 returned>"}}
  -> {"reponse": "...", "fini": true|false, "tool_call"?: {"name": "...", "arguments": {...}}}
Errors come back as {"erreur": "..."}.

r1 device tools: when the assistant's answer holds an `R1_TOOL {...}` line (see r1_tools.py), the line
is removed from the spoken text and, if the tool is on the allowlist, handed back as `tool_call` for the
bridge to return to OS3. `resultat_outil` passes the result of such a call back to the assistant.

Programs for the r1: OS3's program studio asks its model for a package. The bridge passes the request here:
  {"action": "build", "system": "...", "conversation": "...", "schema": {...}} -> {"package": {...}}
It goes to the agent holding the "builder" role, as files in builder/jobs/ (see builder/AGENTS.md).
With "kind": "review" and "images": [base64 PNG or JPEG, ...], the builder looks at the program's screens instead
and answers {"package": {"problems": [...], "advice": []}}: real glitches only, how it looks is the user's choice
(`"review": false` in config.json turns this off).
"""
import base64
import datetime
import difflib
import json
import os
import re
import shutil
import stat
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from messenger import CONFIG, HERE, USER, clean, guess_lang, herdr, list_agents, resolve_role, say  # noqa: E402
import r1_tools  # noqa: E402

JOURNAL = os.path.join(HERE, "journal.log")
LAST_SENT = os.path.join(HERE, "last-sent.json")
PHOTOS = os.path.join(HERE, "photos")
DIRECT_WAIT = 30   # the r1 gives up around 60 s: hand back before that
PHOTO_MAX = 8 * 1024 * 1024
BUILDER = os.path.join(HERE, "builder")
BUILD_WAIT = 840    # seconds; OS3's studio allows 20 minutes for the whole program
BUILD_MAX = 4 * 1024 * 1024
REVIEW_WAIT = 240
OS3_PATIENCE = 290   # OS3 drops a request after 5 minutes, then asks again: a later answer reached nobody
REUSE = 3600         # a finished package nobody received is kept this long for the same request
BUILDS = os.path.join(HERE, "builds.json")
GLITCHES = ("Report ONLY real glitches: things that overlap or touch when they should not, text cut off or unreadable, "
            "something drawn off the screen, a part the user asked for that is missing. Nothing about taste: no size, "
            "shape, colour, sound, style or speed, even if the rules in sdk.md ask for it. The user decides those. "
            "When in doubt, leave it out. `advice` stays empty.")
NOTICES = os.path.join(HERE, "notices.json")     # written by r1_notify.py
PROGRAMS = os.path.join(HERE, "programs.json")   # programs made for the r1: {"cap_...": "name"}, for later changes


def log(line):
    with open(JOURNAL, "a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now():%H:%M:%S}  {line}\n")


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_json(path, d):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)


def label(a):
    return a["name"] or a["type"]


def status_of(pane):
    for a in list_agents():
        if a["pane"] == pane:
            return a["status"]
    return "unknown"


def wait_for_reply(a, wait):
    """Wait until the agent is idle (at most `wait` s), then return what it wrote after our prompt."""
    pane = a["pane"]
    sent = read_json(LAST_SENT).get(pane)
    start = time.time()
    time.sleep(2)
    calm = 0  # must look free 5 s in a row: between two tool calls, herdr can briefly report idle
    while calm < 5 and time.time() - start < wait:
        calm = 0 if status_of(pane) in ("working", "unknown") else calm + 1
        time.sleep(1)
    done = calm >= 5
    lines = herdr("pane", "read", pane, "--lines", "400", "--source", "recent-unwrapped").splitlines()
    if sent:
        key = sent["texte"][:40]
        idx = max((i for i, l in enumerate(lines) if key in l), default=-1)
        if idx >= 0:
            lines = lines[idx + 1:]
    reply = clean("\n".join(lines), n=150)[:8000]
    log(f"-> reply read in {pane} ({label(a)}){'' if done else ', agent still working'}")
    return {"fini": done, "reponse": reply}


# "Tab/→:accept suggestion  │  Shift+Tab:mode  │  Ctrl+.:shortcuts": the key hints at the bottom of an agent's screen
KEY_HINTS = re.compile(r"(?:(?:Shift|Ctrl|Alt|Tab|Esc|Enter|Space)[^\s:│|]*:[a-z][\w ]*?\s*(?:[│|]\s*|$))+$")


def strip_tui(text):
    """Keep an agent's final answer, without its interface chrome (tool steps, frames, shortcuts, times)."""
    kept = []
    for l in text.splitlines():
        l = re.sub(r"\s+\d{1,2}:\d{2}\s?(AM|PM)?\s*$", "", l).strip()
        if not l or l[0] in "│┃╭╰─❯▾" or l.startswith(("Worked for", "Shift+Tab", "Enter:send", "Weekly limit")):
            continue
        if KEY_HINTS.match(l):
            continue
        if re.match(r"^[^\w\s]?\s*(Run|Tasks?)\b.*\s\d+s$", l) or re.match(r"^Tasks? \d+$", l):  # agent task list
            continue
        if l.startswith("◆ Recap"):  # Grok's end-of-session recap box: never part of the answer
            break
        if l[0] in "◆◈●⏺✻" or l.startswith(("Thought for", "Ran ", "Explored")):
            kept = []  # a tool step: only the answer written after the last one counts
            continue
        kept.append(l)
    return "\n".join(kept).strip()


def keep_photo(b64, lang):
    """Save a JPEG/PNG photo (8 MB max) in photos/; return (path, error)."""
    try:
        data = base64.b64decode(b64, validate=True)
    except (ValueError, TypeError):
        return None, say("bad_base64", lang)
    if not data or len(data) > PHOTO_MAX:
        return None, say("too_big", lang)
    if data[:3] == b"\xff\xd8\xff":
        ext = "jpg"
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        ext = "png"
    else:
        return None, say("bad_format", lang)
    os.makedirs(PHOTOS, exist_ok=True)
    path = os.path.join(PHOTOS, f"r1-{datetime.datetime.now():%Y%m%d-%H%M%S}.{ext}")
    with open(path, "xb") as f:
        f.write(data)
    return path, None


def with_tool_call(reply, lang):
    """Take an `R1_TOOL {...}` line out of the assistant's answer; hand it back if it is allowed."""
    spoken, call, err = r1_tools.parse_marker(reply)
    out = {"reponse": spoken, "fini": True}
    if err:
        log(f"-> r1 tool refused: {err}")
        out["reponse"] = (spoken + " " if spoken else "") + say("tool_refused", lang)
    elif call:
        log(f"-> r1 tool asked: {call['name']} {json.dumps(call['arguments'], ensure_ascii=False)[:200]}")
        out["tool_call"] = call
    return out


def direct_to_agent(a, d):
    """Forward an r1 request to a resolved herdr agent dict `a` and return its reply."""
    result = d.get("resultat_outil")
    if result is not None:  # what OS3 returned for an r1 tool the assistant asked for
        if not isinstance(result, dict) or result.get("name") not in r1_tools.ALLOWED:
            log("-> tool result refused: not an allowed r1 tool")
            return {"erreur": "tool result refused"}
        content = r1_tools.result_text(result.get("content"))
        lang = CONFIG["lang"]
        text = say("tool_result", lang, name=result["name"], content=content or "-")
        log(f"-> r1 tool result: {result['name']} ({len(content)} characters)")
    else:
        text = r1_tools.CONTEXT.sub("", d.get("texte") or "").strip()  # OS3's own context is not for the agent
        remember_program(text)
        notice = own_notice(text)
        if notice:
            return say_notice(a, notice, min(int(d.get("attente") or DIRECT_WAIT), DIRECT_WAIT))
        said = re.findall(r"<user\b[^>]*>(.*?)</user>", text, re.S)  # OS3 wraps the sentence with its own context
        if said:
            text = said[-1].strip()
        text = text[:1200]
        lang = guess_lang(text)
    if not a:
        log("-> direct refused: no assistant")
        return {"reponse": say("no_assistant", lang), "fini": True}
    if d.get("image_b64"):  # r1 photo: saved locally so the assistant can inspect it directly
        photo, perr = keep_photo(d["image_b64"], lang)
        if perr:
            log(f"-> photo refused: {perr}")
            return {"reponse": say("photo_failed", lang, err=perr), "fini": True}
        text = f"{text or say('what_is_it', lang)} {say('photo_attached', lang, path=photo)}"
    if not text or text.startswith("/"):
        return {"reponse": say("heard_nothing", lang), "fini": True}
    pane = a["pane"]
    busy = status_of(pane) in ("working", "unknown")
    sent = read_json(LAST_SENT)
    unfinished = sent.get(pane, {}).get("inacheve")
    if unfinished and not busy and len(text.split()) <= 4:
        # "so?" / "alors ?" after "still working": fetch the finished answer without prompting again
        log(f"-> direct: \"{text}\" = follow-up, reading {label(a)}'s finished answer")
        r = wait_for_reply(a, 5)
        sent[pane]["inacheve"] = False
        write_json(LAST_SENT, sent)
        out = with_tool_call(strip_tui(r["reponse"]), lang)
        if not out["reponse"] and "tool_call" not in out:
            out["reponse"] = say("done_nothing", lang)
        return out
    if busy:  # already working: don't stack prompts, wait for the answer in progress
        log(f"-> direct: {label(a)} already working, waiting for its current answer")
    else:
        prompt = f"{USER} (r1): {text}"
        herdr("agent", "prompt", pane, prompt)
        sent = read_json(LAST_SENT)
        sent[pane] = {"texte": prompt, "nom": label(a), "t": time.time()}
        write_json(LAST_SENT, sent)
        log(f"-> DIRECT to {pane} ({label(a)}): \"{text}\"")
    r = wait_for_reply(a, min(int(d.get("attente") or DIRECT_WAIT), DIRECT_WAIT))
    reply = strip_tui(r["reponse"])
    sent = read_json(LAST_SENT)
    if pane in sent:
        sent[pane]["inacheve"] = not r["fini"]
        write_json(LAST_SENT, sent)
    if not r["fini"]:  # avoid reading partial tool narration aloud
        reply = say("working", lang)
    if busy:
        reply = say("finishing_previous", lang) + reply
    if not r["fini"]:
        return {"reponse": reply, "fini": False}
    out = with_tool_call(reply, lang)
    if busy and "tool_call" in out:  # a call meant for the previous sentence: don't run it on this one
        log("-> r1 tool dropped: it answered the previous request")
        del out["tool_call"]
    return out


def direct(d):
    """SSH entry point: always targets the configured `assistant` role only (never a caller-supplied pane)."""
    return direct_to_agent(resolve_role("assistant"), d)


def own_notice(text):
    """OS3 wakes its model with "gateway ... sent context entry <id>. Read the entry". Return the notice if
    r1_notify.py sent it: OS3 gives the id only."""
    m = re.match(r"\s*<directive\b[^>]*>[^<]*\bsent context entry (\w+)\b", text)
    if not m:
        return None
    known = read_json(NOTICES)
    for n in reversed(known if isinstance(known, list) else []):
        if n.get("id") == m.group(1) or (not n.get("id") and time.time() - n.get("t", 0) < 60):
            return n
    return None


def say_notice(a, n, wait):
    """Have the assistant tell the user: it is the only voice on the r1, and must know what an answer is about."""
    plain = {"reponse": f"{n['from']} : {n['text']}", "fini": True}   # the assistant can't: the words themselves
    if not a or status_of(a["pane"]) in ("working", "unknown"):
        log(f"-> notice from {n['from']}, said as is: {n['text']}")
        return plain
    prompt = (f"messager-r1: a notice for {USER}, from {n['from']}: \"{n['text']}\" {USER} has not said anything. "
              "Say it to them (AGENTS.md, \"Notices\").")
    herdr("agent", "prompt", a["pane"], prompt)
    sent = read_json(LAST_SENT)
    sent[a["pane"]] = {"texte": prompt, "nom": label(a), "t": time.time()}
    write_json(LAST_SENT, sent)
    log(f"-> NOTICE from {n['from']} to {a['pane']} ({label(a)}): {n['text']}")
    r = wait_for_reply(a, wait)
    spoken = r1_tools.parse_marker(strip_tui(r["reponse"]))[0]    # a notice never runs an r1 tool
    return {"reponse": spoken, "fini": True} if r["fini"] and spoken else plain


def remember_program(text):
    """Keep the id and name of a program OS3 says it published: a later change needs the id."""
    for report in re.findall(r"<worker-report>(.*?)</worker-report>", text, re.S):
        m = re.search(r'Published (cap_[a-z0-9]{6,32})@\d+: "([^"\n]{1,40})"', report)
        if m:
            known = read_json(PROGRAMS)
            known[m.group(1)] = m.group(2)
            write_json(PROGRAMS, known)
            log(f"-> program published: {m.group(2)} ({m.group(1)})")


def read_package(path, required):
    """Load the builder's answer. It is written by a confined agent: never follow a link out of its folder."""
    if os.path.realpath(path) != os.path.join(os.path.realpath(BUILDER), os.path.relpath(path, BUILDER)):
        return None, "package.json is not a plain file"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None, "package.json is missing"
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > BUILD_MAX:
            return None, "package.json is not a plain file of a reasonable size"
        raw = f.read()
    try:
        d = json.loads(raw.decode("utf-8"))
    except ValueError as e:
        return None, f"package.json is not valid JSON ({e})"
    missing = [k for k in required if not isinstance(d, dict) or k not in d]
    return (None, f"package.json lacks: {', '.join(missing)}") if missing else (d, None)


def same_request(talk):
    """The builder's job already started for this request (OS3 asks again after 5 minutes), or None."""
    def norm(t):
        return re.sub(r"\s*Your last answer could not be used:.*", "", t, flags=re.S).strip()

    def asked(t):
        return t.split("\n\nThe user's r1", 1)[0]
    talk, repair = norm(talk), "# Your previous package" in talk
    for job, b in sorted(read_json(BUILDS).items(), reverse=True):
        if b.get("state") in ("delivered", "review") or time.time() - b.get("t", 0) > REUSE:
            continue
        try:
            with open(os.path.join(BUILDER, "jobs", job, "request.md"), encoding="utf-8") as f:
                old = norm(f.read())
        except OSError:
            continue
        if old == talk or (not repair and "# Your previous package" not in old
                           and difflib.SequenceMatcher(None, asked(old), asked(talk), autojunk=False).ratio() > 0.9):
            return job
    return None


def prune_jobs(keep=20):
    """Requests hold the user's words: keep only the last ones."""
    jobs = os.path.join(BUILDER, "jobs")
    for name in sorted(os.listdir(jobs))[:-keep]:
        path = os.path.join(jobs, name)
        if re.match(r"\d{8}-\d{6}-\d+$", name) and os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)


def note_build(job, state):
    known = read_json(BUILDS)
    b = known.setdefault(job, {"t": time.time()})
    if b.get("state") != "delivered":
        b["state"] = state
    write_json(BUILDS, dict(sorted(known.items())[-30:]))


def build(d):
    """Have the `builder` agent answer OS3's program studio, and return its package."""
    system, talk, schema = d.get("system"), d.get("conversation"), d.get("schema")
    if not (isinstance(system, str) and isinstance(talk, str) and isinstance(schema, dict)):
        return {"erreur": "build: system, conversation and schema are required"}
    if len(system) + len(talk) > BUILD_MAX:
        return {"erreur": "build: request too large"}
    review = d.get("kind") == "review"
    pictures = []
    for b64 in (d.get("images") or [])[:8] if review else []:
        try:
            data = base64.b64decode(b64, validate=True)
        except (ValueError, TypeError):
            data = b""
        ext = "png" if data.startswith(b"\x89PNG\r\n\x1a\n") else "jpg" if data.startswith(b"\xff\xd8\xff") else None
        if not ext or len(data) > PHOTO_MAX:
            return {"erreur": "build: unusable picture"}
        pictures.append((f"screen-{len(pictures) + 1}.{ext}", data))
    if d.get("kind") == "review" and not CONFIG.get("review"):
        log("-> review skipped: turned off")
        return {"erreur": "review is off"}
    a = resolve_role("builder")
    if not a:
        log("-> build refused: no builder")
        return {"erreur": "no agent holds the builder role in herdr"}
    pane = a["pane"]
    earlier = None if review else same_request(talk)
    if not earlier and status_of(pane) in ("working", "unknown"):
        log(f"-> build refused: {label(a)} is busy")
        return {"erreur": "the builder agent is busy"}
    job = earlier or f"{datetime.datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}"
    folder = os.path.join(BUILDER, "jobs", job)
    if os.path.realpath(os.path.join(BUILDER, "jobs")) != os.path.join(os.path.realpath(BUILDER), "jobs"):
        return {"erreur": "build: jobs is not a plain folder"}
    os.makedirs(folder, exist_ok=bool(earlier))
    prune_jobs()
    for name, text in () if earlier else (("sdk.md", system), ("request.md", talk), ("schema.json", json.dumps(schema, ensure_ascii=False, indent=1))):
        with open(os.path.join(folder, name), "x", encoding="utf-8") as f:
            f.write(text)
    for name, data in pictures:
        with open(os.path.join(folder, name), "xb") as f:
            f.write(data)
    out = os.path.join(folder, "package.json")
    if earlier:
        log(f"-> same request as jobs/{job}: waiting for its package")
    else:
        note_build(job, "review" if review else "running")
        herdr("agent", "prompt", pane, f"{'New review' if review else 'New job'}: jobs/{job}/ . "
                                       f"Follow AGENTS.md and write jobs/{job}/package.json."
                                       + (f" {GLITCHES}" if review else ""))
        log(f"-> {'REVIEW' if review else 'BUILD'} to {pane} ({label(a)}): jobs/{job}")
    start, calm, corrected, err = time.time(), 0, False, "no answer in time"
    time.sleep(1 if earlier else 5)
    while time.time() - start < (REVIEW_WAIT if review else BUILD_WAIT):
        calm = 0 if status_of(pane) in ("working", "unknown") else calm + 1
        if calm >= 5:
            package, err = read_package(out, schema.get("required") or [])
            if package is not None:
                if review:
                    package["advice"] = []
                    log(f"-> glitches found: {json.dumps(package.get('problems'), ensure_ascii=False)[:600]}")
                note_build(job, "delivered" if review or time.time() - start < OS3_PATIENCE else "late")
                log(f"-> {'reviewed' if review else 'built'} by {label(a)} in {time.time() - start:.0f} s: jobs/{job}")
                return {"package": package}
            if corrected:
                break
            corrected, calm = True, 0
            herdr("agent", "prompt", pane, f"jobs/{job}: {err}. Fix it and write the complete file again.")
            log(f"-> build: {err}, asked once more")
            time.sleep(5)
        time.sleep(1)
    log(f"-> build failed: {err}")
    return {"erreur": f"build: {err}"}


def handle(d):
    action = d.get("action")
    if action == "build":
        return build(d)
    if action == "direct":
        return direct(d)
    log(f"-> action refused: {action!r}")
    return {"erreur": "unknown action; allowed: direct, build"}


def main():
    try:
        d = json.loads(sys.stdin.read() or "{}")
        reply = handle(d if isinstance(d, dict) else {})
    except Exception as e:  # never leak a stack trace to the caller
        log(f"-> error: {type(e).__name__}")
        reply = {"erreur": "unreadable request"}
    print(json.dumps(reply, ensure_ascii=False))


if __name__ == "__main__":
    main()
