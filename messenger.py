#!/usr/bin/env python3
"""Shared helpers for herdr_relay.py: settings, language detection, herdr lookup, role resolution.

Settings: config.json next to this file (see config.example.json), overridden by the environment:
    MESSAGER_USER   the user's name, as the assistant sees it ("Alex (r1): ...")   default "User"
    MESSAGER_LANG   default language for replies, "fr" or "en"                     default "en"
"""
import json
import os
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))


def _load_config():
    try:
        with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    return {
        "user": os.environ.get("MESSAGER_USER") or c.get("user") or "User",
        "lang": os.environ.get("MESSAGER_LANG") or c.get("lang") or "en",
        "review": c.get("review") is not False,  # the builder looks for glitches on its screens; taste is the user's
    }


CONFIG = _load_config()
USER = CONFIG["user"]

# --- Language -----------------------------------------------------------------------------
# Replies the user hears follow the language of what they said; CONFIG["lang"] breaks ties.

_FR = re.compile(
    r"[àâçéèêëîïôûùüœ]|\b(je|tu|il|est|que|qu|quoi|où|alors|le|la|les|des|une|un|pour|avec|dans|"
    r"pas|moi|mon|ma|mes|et|du|au|aux|demande|dis|oui|merci|quelle?|comment|ça)\b",
    re.I,
)
_EN = re.compile(
    r"\b(i|you|the|is|are|what|where|how|so|and|to|of|my|me|it|this|that|please|can|do|"
    r"ask|tell|yes|thanks|which|now|any|news|take|add|buy|an|for|with|at|on|in|from|there|who|when|why|time)\b",
    re.I,
)


def guess_lang(text):
    fr, en = len(_FR.findall(text or "")), len(_EN.findall(text or ""))
    if fr != en:
        return "fr" if fr > en else "en"
    return CONFIG["lang"] if CONFIG["lang"] in ("fr", "en") else "en"


MESSAGES = {
    "working": {
        "fr": "J'y travaille, ou j'attends la réponse d'un autre agent. Redemande-moi dans une minute : « alors ? ».",
        "en": "I'm on it, or waiting for another agent's answer. Ask me again in a minute: \"so?\".",
    },
    "finishing_previous": {
        "fr": "Je finissais ta demande précédente. ",
        "en": "I was finishing your previous request. ",
    },
    "done_nothing": {
        "fr": "C'est fini, mais je n'ai rien trouvé à te dire.",
        "en": "Done, but I have nothing to tell you.",
    },
    "no_assistant": {
        "fr": "Je ne trouve pas l'assistant dans herdr : son volet est peut-être fermé.",
        "en": "I can't find the assistant in herdr: its pane may be closed.",
    },
    "photo_failed": {
        "fr": "Je n'ai pas pu garder ta photo : {err}.",
        "en": "I couldn't keep your photo: {err}.",
    },
    "heard_nothing": {
        "fr": "Je n'ai rien entendu.",
        "en": "I didn't hear anything.",
    },
    "what_is_it": {
        "fr": "Qu'est-ce que c'est ?",
        "en": "What is it?",
    },
    "photo_attached": {
        "fr": "(photo jointe, prise avec le r1 : {path} ; regarde-la)",
        "en": "(photo attached, taken with the r1: {path}; look at it)",
    },
    "tool_result": {
        "fr": "résultat de l'outil r1 {name} : {content}",
        "en": "result of the r1 tool {name}: {content}",
    },
    "tool_refused": {
        "fr": "(Je n'ai pas pu agir sur le r1 : action non autorisée.)",
        "en": "(I couldn't act on the r1: action not allowed.)",
    },
    "tool_done": {"fr": "C'est fait.", "en": "Done."},
    "bad_base64": {"fr": "image illisible", "en": "unreadable image"},
    "too_big": {"fr": "image vide ou trop grosse (8 Mo au plus)", "en": "empty or too large image (8 MB max)"},
    "bad_format": {"fr": "format refusé (JPEG ou PNG seulement)", "en": "format refused (JPEG or PNG only)"},
}


def say(key, lang, **kw):
    return MESSAGES[key][lang if lang in ("fr", "en") else "en"].format(user=USER, **kw)


# --- herdr ----------------------------------------------------------------------------------

def herdr(*args):
    r = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=30)
    return r.stdout if r.returncode == 0 else r.stdout + r.stderr


def list_agents():
    data = json.loads(herdr("agent", "list"))
    return [{
        "pane": a["pane_id"],
        "name": a.get("name") or "",
        "type": a["agent"],
        "status": a["agent_status"],
        "folder": os.path.basename(a.get("cwd", "")),
    } for a in data["result"]["agents"]]


ROLES = os.path.join(HERE, "roles.json")


def role(spoken):
    """Look up a role ("assistant", "planner"...) in roles.json."""
    try:
        with open(ROLES, encoding="utf-8") as f:
            roles = json.load(f)
    except (OSError, ValueError):
        return None
    q = (spoken or "").lower()
    for name, r in roles.items():
        words = [name] + r.get("aliases", r.get("aussi", []))
        if any(re.search(r"\b" + re.escape(w.lower()) + r"\b", q) for w in words):
            return {"pane": r.get("pane", r.get("volet")), "who": r.get("who", r.get("qui", ""))}
    return None


def resolve_role(role_name):
    """Return the active herdr agent currently assigned to `role_name`, or None."""
    r = role(role_name)
    if not r:
        return None
    for a in list_agents():
        if a["pane"] == r["pane"]:
            return a
    return None


def clean(text, n=150):
    """Last n non-empty lines, without box-drawing borders."""
    lines = [l.rstrip() for l in text.splitlines()]
    lines = [l for l in lines if l.strip() and not re.fullmatch(r"[\s─│╭╮╰╯━]+", l)]
    return "\n".join(lines[-n:])
