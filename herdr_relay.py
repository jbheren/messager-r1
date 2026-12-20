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
"""
import base64
import datetime
import json
import os
import re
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


def strip_tui(text):
    """Keep an agent's final answer, without its interface chrome (tool steps, frames, shortcuts, times)."""
    kept = []
    for l in text.splitlines():
        l = re.sub(r"\s+\d{1,2}:\d{2}\s?(AM|PM)?\s*$", "", l).strip()
        if not l or l[0] in "│┃╭╰─❯▾" or l.startswith(("Worked for", "Shift+Tab", "Enter:send", "Weekly limit")):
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


def handle(d):
    action = d.get("action")
    if action == "direct":
        return direct(d)
    log(f"-> action refused: {action!r}")
    return {"erreur": "unknown action; allowed: direct"}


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
