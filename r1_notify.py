#!/usr/bin/env python3
"""r1_notify.py - let an agent reach the user on their r1, through the assistant.

    ./r1_notify.py --from planner "The plan is ready. Shall I start with the bookshelf?"

The assistant (the herdr agent that answers the r1) is the only one who speaks: OS3 wakes it, the relay gives it the
notice, it says it aloud on the r1, and it knows whom an answer is for. Meant for a question that blocks the work, or
something the user asked to be told. Run it in the background: OS3 allows one wake in 5 minutes, so it may wait.

Uses OS3's official user API (https://os3.rabbit.tech/api/v1/openapi.json). In OS3, settings > developer, make a key with
only "send context" and "wake rabbit", "tell me about a wake in" r1; then store it with ./r1_notify.py --set-key
(typed hidden, readable by this account only) and try ./r1_notify.py --test.

The words go through OS3 and are read aloud: keep them short, and leave out anything private.
Standard library only (Python 3.8+; macOS and Linux).
"""
import argparse
import fcntl
import getpass
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

import messenger

API = "https://os3.rabbit.tech/api/v1/context"
KEY = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "messager-r1", "os3-gateway-key")
KEY_SHAPE = re.compile(r"os3g_\w+_\S+$")
NOTICES = os.path.join(messenger.HERE, "notices.json")   # read by herdr_relay.py: OS3 only tells its model an id
WAKE_GAP = 305      # seconds between two wakes (OS3: one in 5 minutes)
MAX_WORDS = 300     # characters
TEST = {"fr": "Essai : ton r1 peut te prévenir.", "en": "Test: your r1 can notify you."}


def set_key():
    key = getpass.getpass("OS3 gateway key (hidden): ").strip()
    if not KEY_SHAPE.match(key):
        sys.exit("That does not look like a gateway key (os3g_...). Nothing stored.")
    os.makedirs(os.path.dirname(KEY), mode=0o700, exist_ok=True)
    fd = os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(key)
    print("Stored, readable by this account only.")


def notices():
    try:
        with open(NOTICES, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def save(known):
    tmp = NOTICES + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(known[-20:], f, ensure_ascii=False)
    os.replace(tmp, NOTICES)


def pause_needed(known, now):
    """Seconds to wait before OS3 accepts another wake."""
    return max(0, WAKE_GAP - (now - max((n.get("woke") or 0 for n in known), default=0)))


def post(text, sender):
    """Add one entry and ask OS3 to look at it now. Returns (entry id, woke, error)."""
    try:
        with open(KEY, encoding="utf-8") as f:
            key = f.read().strip()
    except OSError:
        return None, False, "no key: run ./r1_notify.py --set-key"
    req = urllib.request.Request(API, method="POST", data=json.dumps(
        {"title": f"{sender}: {text}"[:200], "body": text, "from": sender, "wake": True}).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Idempotency-Key": str(uuid.uuid4())})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.load(r)
        return d.get("entryId"), bool(d.get("woke")), None
    except urllib.error.HTTPError as e:
        try:
            code = json.load(e)["error"]["code"]
        except (ValueError, KeyError, TypeError):
            code = "?"
        return None, False, f"OS3 answered {e.code} {code}"
    except (OSError, ValueError) as e:
        return None, False, f"OS3 unreachable: {type(e).__name__}"


def notify(text, sender):
    """Send one notice, waiting for its turn. Returns an error or None."""
    with open(NOTICES + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for _ in range(3):
            wait = pause_needed(notices(), time.time())
            if wait:
                print(f"OS3 allows one wake in 5 minutes: waiting {wait:.0f} s.", flush=True)
                time.sleep(wait)
            note = {"text": text, "from": sender, "t": time.time(), "id": None, "woke": None}
            save(notices() + [note])     # before sending: OS3 may ask before its own answer gets here
            entry, woke, err = post(text, sender)
            # not woken: something else used this turn. Count from now, and try again.
            note.update(id=entry, woke=time.time() if not err else None)
            save(notices()[:-1] + [note])
            if err or woke:
                return err
        return "OS3 did not wake the assistant"


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("text", nargs="?", help="what the user should hear, in one or two sentences")
    p.add_argument("--from", dest="sender", default="", help="who is speaking, as the user calls them: planner, builder...")
    p.add_argument("--set-key", action="store_true")
    p.add_argument("--test", action="store_true")
    o = p.parse_args()
    if o.set_key:
        return set_key()
    text = TEST.get(messenger.CONFIG["lang"], TEST["en"]) if o.test else " ".join((o.text or "").split())
    sender = "messager-r1" if o.test else o.sender.strip()
    if not text or not sender:
        p.error('say who and what: --from planner "..."')
    if len(text) > MAX_WORDS:
        p.error(f"too long to be heard: {len(text)} characters, {MAX_WORDS} at most")
    err = notify(text, sender)
    if err:
        sys.exit(err)
    print("Sent to the r1.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
