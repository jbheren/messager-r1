#!/usr/bin/env python3
"""Tests for the r1 device tools: allowlist, relay, Python bridge. Standard library only.

    python3 -m unittest discover -s tests -v
"""
import json
import os
import sys
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("XDG_STATE_HOME", os.path.join(ROOT, "tests", ".state"))

import r1_tools  # noqa: E402

with open(os.path.join(ROOT, "tests", "os3_tools_sample.json"), encoding="utf-8") as f:
    OS3_TOOLS = json.load(f)


CTX = ("<supplementary-context>\n<current-time>\n2026-12-20 14:35:24 Sun (Europe/Paris)\n</current-time>\n"
       "<state-snapshot><worker state=\"completed\"><title>Old task</title></worker></state-snapshot>\n"
       "</supplementary-context>")


class Allowlist(unittest.TestCase):
    def test_marker_allowed(self):
        spoken, call, err = r1_tools.parse_marker(
            'Minuteur lancé pour une minute.\nR1_TOOL {"name": "manage_timer", "arguments": {"action": "set", "minutes": 1}}')
        self.assertIsNone(err)
        self.assertEqual(call, {"name": "manage_timer", "arguments": {"action": "set", "minutes": 1}})
        self.assertEqual(spoken, "Minuteur lancé pour une minute.")

    def test_marker_never_read_aloud(self):
        spoken, call, err = r1_tools.parse_marker('R1_TOOL {"name": "shell", "arguments": {"command": "dir"}}\nVoilà.')
        self.assertIsNone(call)
        self.assertIn("not an allowed", err)
        self.assertNotIn("R1_TOOL", spoken)

    def test_marker_variants(self):
        for line in ('`R1_TOOL {"name":"open_photos","arguments":{}}`', '  R1_TOOL: {"name":"open_photos"}',
                     '> R1_TOOL {"name":"open_photos","arguments":"{}"}'):
            _, call, err = r1_tools.parse_marker("ok\n" + line)
            self.assertIsNone(err, line)
            self.assertEqual(call["name"], "open_photos", line)

    def test_marker_bad_json(self):
        spoken, call, err = r1_tools.parse_marker("Oui.\nR1_TOOL {name: manage_timer}")
        self.assertIsNone(call)
        self.assertIn("JSON", err)
        self.assertEqual(spoken, "Oui.")

    def test_no_marker(self):
        self.assertEqual(r1_tools.parse_marker("Bonjour."), ("Bonjour.", None, None))

    def test_refused_tools(self):
        for name in ("shell", "file_read", "web_agent", "call_found_tool", "create_task", "open_device_menu", "ping"):
            self.assertIsNotNone(r1_tools.check_call(name, {}), name)

    def test_device_settings_policy(self):
        ok = {"volume": {"operation": "set", "value": 0.4}, "brightness": {"operation": "decrease", "value": 0.1},
              "bluetooth": True, "timezone": "Europe/Paris"}
        self.assertIsNone(r1_tools.check_call("change_device_settings", ok, OS3_TOOLS))
        for bad in ({"wifi": False}, {"cellular": False}, {"roaming": True}, {"terminal_mode": True},
                    {"volume": {"operation": "set", "value": 52}}, {"volume": {"operation": "mute", "value": 0}},
                    {"volume": 0.5}):
            self.assertIsNotNone(r1_tools.check_call("change_device_settings", bad, OS3_TOOLS), bad)

    def test_schema_checks(self):
        self.assertIsNone(r1_tools.check_call("manage_alarm", {"action": "set", "time": 730}, OS3_TOOLS))
        self.assertIn("missing", r1_tools.check_call("manage_alarm", {"time": 730}, OS3_TOOLS))
        self.assertIn("one of", r1_tools.check_call("manage_timer", {"action": "start"}, OS3_TOOLS))
        self.assertIn("integer", r1_tools.check_call("manage_alarm", {"action": "set", "time": "7h30"}, OS3_TOOLS))
        self.assertIn("integer", r1_tools.check_call("manage_alarm", {"action": "set", "time": True}, OS3_TOOLS))
        self.assertIn("unknown", r1_tools.check_call("manage_timer", {"action": "set", "days": 1}, OS3_TOOLS))
        self.assertIn("not offered", r1_tools.check_call("manage_timer", {"action": "read"}, OS3_TOOLS[:1]))

    def test_call_of_result_and_chain(self):
        msgs = [{"role": "user", "content": "x"},
                {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "call_a", "type": "function", "function": {"name": "manage_timer", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "call_a", "content": "ok"}]
        self.assertEqual(r1_tools.call_of_result(msgs)[:2], ("call_a", "manage_timer"))
        no_id = msgs[:2] + [{"role": "tool", "content": "ok"}]
        self.assertEqual(r1_tools.call_of_result(no_id)[1], "manage_timer")
        self.assertEqual(r1_tools.calls_since_user(msgs), 1)


class Relay(unittest.TestCase):
    """herdr_relay.direct_to_agent with herdr simulated: the agent's answer is set per test."""

    def setUp(self):
        import herdr_relay
        self.r = herdr_relay
        self.answer = ""
        self.prompts = []
        patches = [
            mock.patch.object(herdr_relay, "status_of", lambda pane: "idle"),
            mock.patch.object(herdr_relay, "herdr", lambda *a: self.prompts.append(a) or ""),
            mock.patch.object(herdr_relay, "wait_for_reply", lambda a, w: {"fini": True, "reponse": self.answer}),
            mock.patch.object(herdr_relay, "log", lambda line: None),
            mock.patch.object(herdr_relay, "read_json", lambda p: {}),
            mock.patch.object(herdr_relay, "write_json", lambda p, d: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.agent = {"pane": "w9:p9", "name": "assistant", "type": "grok", "status": "idle", "folder": ""}

    def test_plain_answer_unchanged(self):
        self.answer = "Il est midi."
        self.assertEqual(self.r.direct_to_agent(self.agent, {"texte": "quelle heure ?"}),
                         {"reponse": "Il est midi.", "fini": True})

    def test_allowed_tool(self):
        self.answer = 'Je lance un minuteur d\'une minute.\nR1_TOOL {"name":"manage_timer","arguments":{"action":"set","minutes":1}}'
        out = self.r.direct_to_agent(self.agent, {"texte": "lance un minuteur d'une minute"})
        self.assertEqual(out["tool_call"]["name"], "manage_timer")
        self.assertEqual(out["reponse"], "Je lance un minuteur d'une minute.")

    def test_forbidden_tool(self):
        self.answer = 'OK.\nR1_TOOL {"name":"shell","arguments":{"command":"whoami"}}'
        out = self.r.direct_to_agent(self.agent, {"texte": "lance whoami sur la tour"})
        self.assertNotIn("tool_call", out)
        self.assertNotIn("R1_TOOL", out["reponse"])

    def test_tool_result_goes_to_agent(self):
        self.answer = "Tu es près de la gare."
        out = self.r.direct_to_agent(self.agent, {"texte": "", "resultat_outil": {
            "name": "get_current_location", "content": "1 rue de la Gare"}})
        self.assertEqual(out["reponse"], "Tu es près de la gare.")
        self.assertIn("get_current_location", self.prompts[-1][-1])
        self.assertIn("1 rue de la Gare", self.prompts[-1][-1])

    def test_os3_context_never_forwarded(self):
        self.answer = "Bien."
        out = self.r.direct_to_agent(self.agent, {"texte": CTX})
        self.assertEqual(self.prompts, [])
        self.r.direct_to_agent(self.agent, {"texte": CTX + "<user>quelle heure ?</user>"})
        self.assertTrue(self.prompts[-1][-1].endswith("quelle heure ?"))
        self.assertNotIn("state-snapshot", self.prompts[-1][-1])

    def test_tool_result_for_forbidden_tool(self):
        out = self.r.direct_to_agent(self.agent, {"texte": "", "resultat_outil": {"name": "shell", "content": "x"}})
        self.assertIn("erreur", out)
        self.assertEqual(self.prompts, [])

    def test_ssh_entry_unknown_action(self):
        self.assertIn("erreur", self.r.handle({"action": "shell"}))


class Bridge(unittest.TestCase):
    """The Python bridge, really listening, in dry-run mode (relay answers faked with DRYRUN_RELAY)."""

    @classmethod
    def setUpClass(cls):
        import r1_bridge
        cls.b = r1_bridge
        r1_bridge.OPTS = SimpleNamespace(dry_run=True, wait=5, port=0, no_ui=True, host=None, key="")
        r1_bridge.log = lambda text: None
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), r1_bridge.Bridge)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def post(self, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/v1/chat/completions",
                                     data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read().decode()
        if body.get("stream"):
            chunks = [json.loads(l[6:]) for l in raw.split("\n") if l.startswith("data: {")]
            delta = chunks[0]["choices"][0]["delta"]
            return {"content": delta.get("content"), "tool_calls": delta.get("tool_calls"),
                    "finish": chunks[-1]["choices"][0]["finish_reason"]}
        m = json.loads(raw)["choices"][0]
        return {"content": m["message"].get("content"), "tool_calls": m["message"].get("tool_calls"),
                "finish": m["finish_reason"]}

    @staticmethod
    def relay_says(answer):
        return "DRYRUN_RELAY " + json.dumps(answer)

    def convo(self, user_text, stream=False):
        return {"model": "herdr-assistant", "stream": stream, "tools": OS3_TOOLS,
                "messages": [{"role": "system", "content": "..."}, {"role": "user", "content": user_text}]}

    def test_ping_unchanged(self):
        for stream in (False, True):
            r = self.post(self.convo("Now call the ping function", stream))
            self.assertEqual(r["tool_calls"][0]["function"]["name"], "ping")
            self.assertEqual(r["finish"], "tool_calls")
            call = {"id": r["tool_calls"][0]["id"], "type": "function", "function": {"name": "ping", "arguments": "{}"}}
            body = self.convo("Now call the ping function", stream)
            body["messages"] += [{"role": "assistant", "content": None, "tool_calls": [call]},
                                 {"role": "tool", "tool_call_id": call["id"], "content": "pong"}]
            r = self.post(body)
            self.assertEqual((r["content"], r["finish"]), ("ok", "stop"))

    def test_allowed_tool_round_trip(self):
        for stream in (False, True):
            body = self.convo(self.relay_says({"reponse": "Minuteur d'une minute lancé.", "fini": True,
                                               "tool_call": {"name": "manage_timer",
                                                             "arguments": {"action": "set", "minutes": 1}}}), stream)
            r = self.post(body)
            self.assertEqual(r["finish"], "tool_calls")
            self.assertIsNone(r["content"])
            tc = r["tool_calls"][0]
            self.assertEqual(tc["function"]["name"], "manage_timer")
            self.assertEqual(json.loads(tc["function"]["arguments"]), {"action": "set", "minutes": 1})
            call = {k: tc[k] for k in ("id", "type", "function")}
            body["messages"] += [{"role": "assistant", "content": None, "tool_calls": [call]},
                                 {"role": "tool", "tool_call_id": call["id"], "content": "Timer set for 1 minute."}]
            r = self.post(body)
            self.assertEqual((r["content"], r["finish"]), ("Minuteur d'une minute lancé.", "stop"))

    def test_tool_result_followed_by_os3_context(self):
        """Seen on the real r1 (20/12): OS3 appends a context-only user message after the tool result."""
        for with_result in (True, False):
            body = self.convo(self.relay_says({"reponse": "Minuteur lancé.", "fini": True, "tool_call": {
                "name": "manage_timer", "arguments": {"action": "set", "minutes": 1}}}))
            tc = self.post(body)["tool_calls"][0]
            body["messages"].append({"role": "assistant", "content": None,
                                     "tool_calls": [{k: tc[k] for k in ("id", "type", "function")}]})
            if with_result:
                body["messages"].append({"role": "tool", "tool_call_id": tc["id"], "content": "Timer set."})
            body["messages"].append({"role": "user", "content": CTX})
            r = self.post(body)
            self.assertEqual((r["content"], r["finish"]), ("Minuteur lancé.", "stop"), with_result)

    def test_context_only_not_relayed(self):
        """OS3 context with no r1 tool before it: the user's previous sentence is not sent again."""
        body = self.convo("DRYRUN_RELAY " + json.dumps({"reponse": "SHOULD NOT BE SENT"}))
        body["messages"] += [{"role": "assistant", "content": "Il est midi."}, {"role": "user", "content": CTX}]
        r = self.post(body)
        self.assertEqual((r["content"], r["finish"]), ("", "stop"))
        body["messages"] = [{"role": "user", "content": CTX}]
        self.assertEqual(self.post(body)["content"], "")

    def test_memory_job_not_relayed(self):
        job = "[Observation Time]\n2026-12-22 09:01 (UTC)\n\n[Recent Extracted Facts]\n- A fact. "
        seen, real = [], self.b.call_relay
        self.b.call_relay = lambda payload: seen.append(payload) or real(payload)
        try:
            for stream in (False, True):
                r = self.post(self.convo(job + self.relay_says({"reponse": "relayed"}), stream))
                self.assertFalse(r["content"])
                self.assertIsNone(r["tool_calls"])
            self.assertEqual(seen, [])
            self.post(self.convo("What does [Observation Time] mean?"))  # the user may say these words
            self.assertEqual(len(seen), 1)
        finally:
            self.b.call_relay = real

    def test_skills_job_not_relayed(self):
        job = "[Skills you already stored]\n- a-skill: Something.\n\n[Your notes as they stand]\n- A note. "
        seen, real = [], self.b.call_relay
        self.b.call_relay = lambda payload: seen.append(payload) or real(payload)
        try:
            self.assertFalse(self.post(self.convo(job))["content"])
            self.assertEqual(seen, [])
            self.post(self.convo("Which [Skills you already stored] do you have?"))
            self.assertEqual(len(seen), 1)
        finally:
            self.b.call_relay = real

    def test_split_volume_tool(self):
        offered = [{"type": "function", "function": {"name": "manage_volume", "parameters": {
            "type": "object", "properties": {"level": {"type": "number"}}, "required": ["level"],
            "additionalProperties": False}}}]
        self.assertIsNone(r1_tools.check_call("manage_volume", {"level": 0.5}, offered))
        self.assertIsNotNone(r1_tools.check_call("manage_volume", {"volume": 0.5}, offered))
        self.assertIsNotNone(r1_tools.check_call("manage_volume", {"level": "x"}, offered))
        for name in ("make_capability", "install_app", "shell", "device_notices"):
            self.assertIsNotNone(r1_tools.check_call(name, {}, [{"function": {"name": name}}]))

    def test_forbidden_tool_refused(self):
        r = self.post(self.convo(self.relay_says({"reponse": "OK.", "fini": True,
                                                  "tool_call": {"name": "shell", "arguments": {"command": "whoami"}}})))
        self.assertIsNone(r["tool_calls"])
        self.assertEqual(r["finish"], "stop")
        self.assertTrue(r["content"].startswith("OK."))

    def test_tool_not_offered_refused(self):
        body = self.convo(self.relay_says({"reponse": "Fait.", "fini": True,
                                           "tool_call": {"name": "manage_timer", "arguments": {"action": "read"}}}))
        body["tools"] = [t for t in OS3_TOOLS if t["function"]["name"] != "manage_timer"]
        self.assertIsNone(self.post(body)["tool_calls"])

    def test_bad_arguments_refused(self):
        r = self.post(self.convo(self.relay_says({"reponse": "Wifi coupé.", "fini": True, "tool_call": {
            "name": "change_device_settings", "arguments": {"wifi": False}}})))
        self.assertIsNone(r["tool_calls"])

    def test_read_tool_result_goes_back_to_agent(self):
        body = self.convo(self.relay_says({"reponse": "", "fini": True,
                                           "tool_call": {"name": "get_current_location", "arguments": {}}}))
        tc = self.post(body)["tool_calls"][0]
        body["messages"] += [{"role": "assistant", "content": None, "tool_calls": [{k: tc[k] for k in ("id", "type", "function")}]},
                             {"role": "tool", "tool_call_id": tc["id"], "content": "12 rue Exemple"}]
        r = self.post(body)
        self.assertIn("result of get_current_location: 12 rue Exemple", r["content"])

    def test_failed_action_goes_back_to_agent(self):
        body = self.convo(self.relay_says({"reponse": "Alarme réglée.", "fini": True,
                                           "tool_call": {"name": "manage_alarm", "arguments": {"action": "set", "time": 730}}}))
        tc = self.post(body)["tool_calls"][0]
        body["messages"] += [{"role": "assistant", "content": None, "tool_calls": [{k: tc[k] for k in ("id", "type", "function")}]},
                             {"role": "tool", "tool_call_id": tc["id"], "content": "Error: unsupported"}]
        self.assertIn("result of manage_alarm", self.post(body)["content"])

    def test_chain_limit(self):
        call = {"id": "call_x", "type": "function", "function": {"name": "control_music", "arguments": "{}"}}
        msgs = self.convo("musique suivante")["messages"]
        for _ in range(r1_tools.MAX_CHAIN):
            msgs += [{"role": "assistant", "content": None, "tool_calls": [call]},
                     {"role": "tool", "tool_call_id": "call_x", "content": "ok"}]
        rel = {"reponse": "Encore.", "tool_call": {"name": "control_music", "arguments": {"action": "next"}}}
        reply, call_out = self.b.Bridge.from_relay(None, rel, msgs, OS3_TOOLS, "bridge-abcdef123456", "fr")
        self.assertIsNone(call_out)
        self.assertTrue(reply.startswith("Encore."))


if __name__ == "__main__":
    unittest.main()
