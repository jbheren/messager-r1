#!/usr/bin/env python3
"""r1_tools.py - the rabbit r1 device tools the assistant may trigger, and how it asks for them.

OS3 offers its main model ~50 tools. Most act on computers (shell, files), the cloud or OS3 itself:
those are never returned by the bridge. Only the device tools below, which act on the r1 in the user's
hand (timer, alarm, volume, music...), may be called, and only with checked arguments.

The assistant asks for one by writing, on a line of its own in its final answer:
    R1_TOOL {"name": "manage_timer", "arguments": {...}}
The rest of its answer is what the r1 says once OS3 has run the tool. With no other text, or for a
tool that reads something (location), OS3's result is passed back to the assistant, which answers.

The same allowlist is enforced three times: the relay (herdr_relay.py) only hands back allowed calls,
the bridge (r1_bridge.py, windows/r1-bridge.ps1) checks them again against the tools OS3 actually
offered in the current request, and OS3 only runs tools it declared. Keep windows/r1-bridge.ps1 in step.
Standard library only (Python 3.8+).
"""
import json
import re

# Tools whose result the assistant needs in order to answer (always passed back to it).
READ_TOOLS = {"get_current_location"}

# name -> argument policy. "deny_args": arguments refused even though OS3 offers them (they could cut
# the r1 off its network, or switch it to a mode nobody has tested); "fractions": object arguments
# {"operation": set|increase|decrease, "value": 0.0-1.0}. Schemas: OS3 as of 16/12/2026.
ALLOWED = {
    "change_device_settings": {"deny_args": ("wifi", "cellular", "roaming", "terminal_mode"),
                               "fractions": ("volume", "brightness")},
    # "r1 rebirth" (24/12/2026) split the volume and brightness out of change_device_settings
    "manage_volume": {},
    "manage_brightness": {},
    "manage_alarm": {},
    "manage_timer": {},
    "manage_reminder": {},
    "play_music": {},
    "control_music": {},
    "open_photos": {},
    "start_meeting_assistant": {},
    "get_current_location": {},
    "save_note_in_journal": {},
    # Starts OS3's builder of small programs for the r1. No pictures: they could name files on a computer.
    "make_capability": {"deny_args": ("pictures",)},
}
# Offered by OS3 but kept out on purpose: open_device_menu (security / PIN and power-off screens).

MAX_CHAIN = 3          # tool calls in a row without a new user sentence
MARKER = re.compile(r"^[ \t>*`]*R1_TOOL[ \t]*:?[ \t]*(?=\{)", re.M)


def _json_lines(text, start):
    """Read the JSON after a marker, which a terminal may have wrapped over several lines.

    Returns (value or None, position after it). Unreadable: everything up to the next blank line is skipped."""
    lines, end = [], start
    for raw in text[start:].splitlines(keepends=True)[:40]:
        if lines and not raw.strip():
            break
        lines.append(raw.strip())
        end += len(raw)
        try:
            return json.loads(" ".join(lines).strip("` \t")), end
        except ValueError:
            continue
    return None, end


def parse_marker(text):
    """Split an assistant answer into (spoken text, call or None, error or None).

    A call is {"name": str, "arguments": dict}. Only the last marker counts; every marker line is
    removed from the spoken text either way, so it is never read aloud.
    """
    text = text or ""
    spoken, d, pos, seen = "", None, 0, False
    while True:
        m = MARKER.search(text, pos)
        if not m:
            break
        seen = True
        spoken += text[pos:m.start()]
        d, pos = _json_lines(text, m.end())
    if not seen:
        return text.strip(), None, None
    spoken = re.sub(r"\n{3,}", "\n\n", spoken + text[pos:]).strip()
    if d is None:
        return spoken, None, "unreadable R1_TOOL line (not JSON)"
    if not isinstance(d, dict):
        return spoken, None, "R1_TOOL must be a JSON object"
    name, args = d.get("name"), d.get("arguments", {})
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except ValueError:
            return spoken, None, "R1_TOOL arguments are not JSON"
    if not isinstance(name, str) or not isinstance(args, dict):
        return spoken, None, "R1_TOOL needs a name and an arguments object"
    err = check_call(name, args)
    if err:
        return spoken, None, err
    return spoken, {"name": name, "arguments": args}, None


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


def check_call(name, args, offered=None):
    """Return None if the call may go to OS3, else the reason it is refused.

    offered: the `tools` list of the current OS3 request (OpenAI format). When given, the tool must be
    in it and the arguments must fit its JSON schema (required keys, types, enums, no unknown keys
    when the schema forbids them).
    """
    if name not in ALLOWED:
        return f"tool {name!r} is not an allowed r1 device tool"
    if not isinstance(args, dict):
        return "arguments must be a JSON object"
    if len(json.dumps(args)) > 4000:
        return "arguments too long"
    policy = ALLOWED[name]
    for k in args:
        if k in policy.get("deny_args", ()):
            return f"{name}: {k!r} is refused on purpose (see ALLOWED in r1_tools.py)"
    for k in policy.get("fractions", ()):
        if k not in args:
            continue
        v = args[k]
        if not isinstance(v, dict) or v.get("operation") not in ("set", "increase", "decrease"):
            return f"{name}: {k!r} needs an operation set/increase/decrease"
        x = v.get("value")
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 <= x <= 1:
            return f"{name}: {k!r} value must be a number between 0.0 and 1.0"
    if offered is None:
        return None
    schema = None
    for t in offered or []:
        f = (t or {}).get("function") or {}
        if f.get("name") == name:
            schema = f.get("parameters") or {}
            break
    if schema is None:
        return f"tool {name!r} is not offered by OS3 in this request"
    props = schema.get("properties") or {}
    for req in schema.get("required") or []:
        if req not in args:
            return f"{name}: missing argument {req!r}"
    for k, v in args.items():
        p = props.get(k)
        if p is None:
            if schema.get("additionalProperties") is False:
                return f"{name}: unknown argument {k!r}"
            continue
        want = p.get("type")
        want = want if isinstance(want, list) else [want] if want else []
        if want and v is not None:
            ok = any(isinstance(v, _TYPES[w]) and not (w in ("integer", "number") and isinstance(v, bool))
                     for w in want if w in _TYPES)
            if not ok and any(w in _TYPES for w in want):
                return f"{name}: argument {k!r} should be {'/'.join(want)}"
        if "enum" in p and v not in p["enum"]:
            return f"{name}: {k!r} must be one of {p['enum']}"
    return None


CONTEXT = re.compile(r"<supplementary-context>.*?(</supplementary-context>|\Z)", re.S)


def _text(content):
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return content if isinstance(content, str) else ""


def is_context_only(m):
    """A user message that carries only OS3's own context (time, task snapshot), no sentence from the user.

    OS3 appends one after running a tool; it must not be taken for something the user said."""
    if m.get("role") != "user":
        return False
    t = _text(m.get("content"))
    return "<supplementary-context>" in t and not CONTEXT.sub("", t).strip()


def without_context(messages):
    """The conversation without the trailing context-only user messages OS3 adds."""
    msgs = list(messages or [])
    while msgs and is_context_only(msgs[-1]):
        msgs.pop()
    return msgs


def tool_names(offered):
    return [((t or {}).get("function") or {}).get("name", "") for t in offered or []]


def calls_since_user(messages):
    """How many assistant tool-call turns came after the user's last sentence."""
    n = 0
    for m in reversed(without_context(messages)):
        if m.get("role") == "user":
            break
        if m.get("role") == "assistant" and m.get("tool_calls"):
            n += 1
    return n


def call_of_result(messages):
    """For a conversation ending with role=tool, the (id, name, arguments) of the call it answers."""
    messages = without_context(messages)
    if not messages or messages[-1].get("role") != "tool":
        return None
    tid = messages[-1].get("tool_call_id")
    for m in reversed(messages[:-1]):
        for c in m.get("tool_calls") or []:
            if tid is None or c.get("id") == tid:
                f = c.get("function") or {}
                return c.get("id"), f.get("name") or messages[-1].get("name"), f.get("arguments")
    return tid, messages[-1].get("name"), None


def result_text(content, limit=1500):
    if isinstance(content, list):
        content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False)
    return content.strip()[:limit]
