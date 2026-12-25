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

    def test_marker_wrapped_by_the_terminal(self):
        text = ('Je lance la fabrication.\n     R1_TOOL {"name": "manage_reminder", "arguments": {"action": "set",\n'
                '     "title": "Appeler la\n     boulangerie", "time": 900}}\n\nMerci.')
        spoken, call, err = r1_tools.parse_marker(text)
        self.assertIsNone(err)
        self.assertEqual(call["arguments"]["title"], "Appeler la boulangerie")
        self.assertEqual(spoken, "Je lance la fabrication.\n\nMerci.")
        spoken, call, err = r1_tools.parse_marker('Bon.\nR1_TOOL {"name": "manage_timer",\n"oops\n\nFin.')
        self.assertEqual((spoken, call), ("Bon.\n\nFin.", None))
        self.assertIsNotNone(err)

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


class Screen(unittest.TestCase):
    def test_key_hints_never_reach_the_r1(self):
        import herdr_relay as r
        for hints in ("Tab/→:accept suggestion  │  Shift+Tab:mode  │  Ctrl+.:shortcuts", "Shift+Tab:mode  │  Ctrl+c:cancel",
                      "Ctrl+l:add to chat  │  Ctrl+e:expand thinking  │  Space:prompt  │  Ctrl+.:shortcuts", "Esc:back"):
            self.assertEqual(r.strip_tui(f"C'est transmis.\n{hints}"), "C'est transmis.", hints)
        for said in ("Tab: c'est la touche à gauche.", "Enter: 14 h 30", "Le choix : Ctrl ou Alt ?"):
            self.assertEqual(r.strip_tui(said), said)


class Notify(unittest.TestCase):
    ASK = '<directive channel="r1" occurredAt="x">The user\'s gateway "n" sent context entry {}. Read the entry with read_context.</directive>'

    def setUp(self):
        import tempfile
        import herdr_relay
        import r1_notify
        self.n, self.r, self.prompts, self.status = r1_notify, herdr_relay, [], "idle"
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "n.json")
        self.answer = {"fini": True, "reponse": "Le planner te demande : on commence ?"}
        for p in (mock.patch.object(r1_notify, "NOTICES", path), mock.patch.object(herdr_relay, "NOTICES", path),
                  mock.patch.object(herdr_relay, "LAST_SENT", os.path.join(d.name, "l.json")),
                  mock.patch.object(herdr_relay, "log", lambda line: None),
                  mock.patch.object(herdr_relay, "status_of", lambda pane: self.status),
                  mock.patch.object(herdr_relay, "herdr", lambda *a: self.prompts.append(a[-1])),
                  mock.patch.object(herdr_relay, "wait_for_reply", lambda a, w: self.answer),
                  mock.patch("builtins.print")):
            p.start()
            self.addCleanup(p.stop)

    def ring(self, entry="abc1", agent=True):
        a = {"pane": "p", "name": "assistant", "type": "x"} if agent else None
        return self.r.direct_to_agent(a, {"texte": self.ASK.format(entry)})["reponse"]

    def test_assistant_says_the_notice(self):
        self.n.save([{"text": "On commence ?", "from": "planner", "t": 0, "id": "abc1"}])
        self.assertEqual(self.ring(), "Le planner te demande : on commence ?")
        self.assertIn('from planner: "On commence ?"', self.prompts[0])
        self.answer = {"fini": True, "reponse": 'Voici.\nR1_TOOL {"name": "manage_timer", "arguments": {"action": "read"}}'}
        self.assertEqual(self.ring(), "Voici.")

    def test_plain_words_when_the_assistant_cannot(self):
        self.n.save([{"text": "On commence ?", "from": "planner", "t": 0, "id": "abc1"}])
        plain = "planner : On commence ?"
        self.assertEqual(self.ring(agent=False), plain)
        self.answer = {"fini": False, "reponse": "..."}
        self.assertEqual(self.ring(), plain)
        self.status = "working"
        self.assertEqual(self.ring(), plain)

    def test_only_our_own_notices(self):
        self.assertIsNone(self.r.own_notice(self.ASK.format("abc1")))
        self.n.save([{"text": "x", "from": "p", "t": time.time(), "id": None}])
        self.assertEqual(self.r.own_notice(self.ASK.format("abc1"))["text"], "x")   # OS3 was faster than its own answer
        self.n.save([{"text": "x", "from": "p", "t": time.time(), "id": "abc1"}])
        self.assertIsNone(self.r.own_notice(self.ASK.format("other9")))
        self.assertIsNone(self.r.own_notice("What is a context entry abc1?"))

    def test_one_wake_in_five_minutes(self):
        now, waits, answers = [1000.0], [], [("e1", True, None), ("e2", False, None), ("e3", True, None)]
        with mock.patch.object(self.n.time, "time", lambda: now[0]), \
                mock.patch.object(self.n.time, "sleep", lambda s: (waits.append(s), now.__setitem__(0, now[0] + s))), \
                mock.patch.object(self.n, "post", lambda text, sender: answers.pop(0)):
            self.assertIsNone(self.n.notify("a", "planner"))
            self.assertIsNone(self.n.notify("b", "planner"))
        self.assertEqual(waits, [305.0, 305.0])
        self.assertEqual([n["id"] for n in self.n.notices()], ["e1", "e2", "e3"])

    def test_no_key(self):
        with mock.patch.object(self.n, "KEY", "/nonexistent/key"):
            self.assertIn("--set-key", self.n.notify("x", "planner"))


class Build(unittest.TestCase):
    """herdr_relay.build with a simulated builder agent, which writes (or not) package.json."""

    def run_build(self, write, busy=False):
        import tempfile
        import herdr_relay as r
        prompts = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(r, "BUILDER", d), mock.patch.object(r, "log", lambda line: None), \
                mock.patch.object(r, "BUILDS", os.path.join(d, "builds.json")), \
                mock.patch.object(r, "resolve_role", lambda n: {"pane": "w0:p0", "name": "b", "type": "x"} if n == "builder" else None), \
                mock.patch.object(r, "status_of", lambda p: "working" if busy else "idle"), \
                mock.patch.object(r.time, "sleep", lambda s: None):
            os.makedirs(os.path.join(d, "jobs"))

            def herdr(*a):
                prompts.append(a[-1])
                job = os.listdir(os.path.join(d, "jobs"))[0]
                write(os.path.join(d, "jobs", job), len(prompts))
            with mock.patch.object(r, "herdr", herdr):
                out = r.build({"action": "build", "system": "S", "conversation": "C", "schema": {"required": ["mainJs"]}})
        return out, prompts

    @staticmethod
    def put(folder, text):
        with open(os.path.join(folder, "package.json"), "w", encoding="utf-8") as f:
            f.write(text)

    def test_package_returned(self):
        out, prompts = self.run_build(lambda d, n: self.put(d, '{"mainJs": "ok"}'))
        self.assertEqual((out, len(prompts)), ({"package": {"mainJs": "ok"}}, 1))

    def test_one_correction(self):
        out, prompts = self.run_build(lambda d, n: self.put(d, '{"mainJs": "ok"}' if n == 2 else "{oops"))
        self.assertEqual((out, len(prompts)), ({"package": {"mainJs": "ok"}}, 2))
        out, prompts = self.run_build(lambda d, n: self.put(d, '{"other": 1}'))
        self.assertIn("mainJs", out["erreur"])
        self.assertEqual(len(prompts), 2)

    def test_link_out_of_the_folder_refused(self):
        def link(d, n):
            if n == 1:
                with open(os.path.join(d, "..", "..", "secret.json"), "w", encoding="utf-8") as f:
                    f.write('{"mainJs": "secret"}')
                os.symlink(os.path.join(d, "..", "..", "secret.json"), os.path.join(d, "package.json"))
        self.assertIn("erreur", self.run_build(link)[0])

        def hard(d, n):
            if n == 1:
                with open(os.path.join(d, "..", "..", "secret.json"), "w", encoding="utf-8") as f:
                    f.write('{"mainJs": "secret"}')
                os.link(os.path.join(d, "..", "..", "secret.json"), os.path.join(d, "package.json"))
        self.assertIn("erreur", self.run_build(hard)[0])

    def test_asked_again_after_five_minutes(self):
        """OS3 drops the request after 5 minutes and asks again: same job, no second prompt, even if busy."""
        import tempfile
        import herdr_relay as r
        ask = "# The studio\n\nRequest: Un casse-briques avec cinq niveaux.\n\nThe user's r1 speaks French."
        with tempfile.TemporaryDirectory() as d, mock.patch.object(r, "BUILDER", d), \
                mock.patch.object(r, "BUILDS", os.path.join(d, "b.json")), mock.patch.object(r, "log", lambda line: None), \
                mock.patch.object(r, "resolve_role", lambda n: {"pane": "p", "name": "b", "type": "x"}), \
                mock.patch.object(r, "status_of", lambda p: states.pop(0) if states else "idle"), \
                mock.patch.object(r.time, "sleep", lambda s: None), \
                mock.patch.object(r, "herdr", lambda *a: prompts.append(a)):
            os.makedirs(os.path.join(d, "jobs", "j1"))
            with open(os.path.join(d, "jobs", "j1", "request.md"), "w", encoding="utf-8") as f:
                f.write(ask)
            self.put(os.path.join(d, "jobs", "j1"), '{"mainJs": "game"}')
            r.note_build("j1", "running")
            prompts, states = [], ["working", "working"]
            job = {"action": "build", "system": "S", "schema": {"required": ["mainJs"]}}
            again = ask + "\n\nYour last answer could not be used: the model did not answer within 5 minutes."
            self.assertEqual(r.build(dict(job, conversation=again)), {"package": {"mainJs": "game"}})
            self.assertEqual(prompts, [])
            states = ["working"]  # delivered once: the same words later are a new request
            self.assertIn("busy", r.build(dict(job, conversation=ask))["erreur"])
            r.write_json(r.BUILDS, {"j1": {"t": r.time.time(), "state": "late"}})
            self.assertIsNone(r.same_request("# The studio\n\nRequest: Un minuteur pour les pâtes.\n\nThe user's r1 speaks French."))
            self.assertIsNone(r.same_request(ask + "\n\n# Your previous package\n\n{}"))

    def test_program_remembered(self):
        import tempfile
        import herdr_relay as r
        with tempfile.TemporaryDirectory() as d, mock.patch.object(r, "PROGRAMS", os.path.join(d, "p.json")), \
                mock.patch.object(r, "log", lambda line: None):
            r.remember_program('Published cap_notareport1@1: "No"')
            self.assertEqual(r.read_json(r.PROGRAMS), {})
            r.remember_program('<worker-report>## Result\nPublished cap_c28fa82cd7a3@1: "Compteur" - x</worker-report>')
            self.assertEqual(r.read_json(r.PROGRAMS), {"cap_c28fa82cd7a3": "Compteur"})

    def test_review_can_be_turned_off(self):
        import herdr_relay as r
        d = {"action": "build", "kind": "review", "system": "S", "conversation": "C", "schema": {}}
        with mock.patch.object(r, "log", lambda line: None), mock.patch.object(r, "resolve_role", lambda n: None):
            with mock.patch.dict(r.CONFIG, {"review": False}):
                self.assertIn("off", r.build(d)["erreur"])
            with mock.patch.dict(r.CONFIG, {"review": True}):
                self.assertIn("builder role", r.build(d)["erreur"])

    def test_review_never_gives_advice(self):
        import base64
        import tempfile
        import herdr_relay as r
        prompts = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(r, "BUILDER", d), mock.patch.object(r, "log", lambda line: None), \
                mock.patch.object(r, "BUILDS", os.path.join(d, "b.json")), mock.patch.object(r.time, "sleep", lambda s: None), \
                mock.patch.object(r, "resolve_role", lambda n: {"pane": "p", "name": "b", "type": "x"}), \
                mock.patch.object(r, "status_of", lambda p: "idle"), mock.patch.dict(r.CONFIG, {"review": True}):
            os.makedirs(os.path.join(d, "jobs"))

            def herdr(*a):
                prompts.append(a[-1])
                self.put(os.path.join(d, "jobs", os.listdir(os.path.join(d, "jobs"))[0]),
                         '{"problems": ["Score touches lives."], "advice": ["Bigger ball."]}')
            with mock.patch.object(r, "herdr", herdr):
                out = r.build({"action": "build", "kind": "review", "system": "S", "conversation": "C",
                               "images": [base64.b64encode(b"\x89PNG\r\n\x1a\nx").decode()], "schema": {"required": ["problems"]}})
        self.assertEqual(out, {"package": {"problems": ["Score touches lives."], "advice": []}})
        self.assertIn("ONLY real glitches", prompts[0])

    def test_old_jobs_pruned(self):
        import tempfile
        import herdr_relay as r
        with tempfile.TemporaryDirectory() as d, mock.patch.object(r, "BUILDER", d):
            for i in range(25):
                os.makedirs(os.path.join(d, "jobs", f"20261225-1200{i:02d}-1", "ui"))
            os.makedirs(os.path.join(d, "jobs", "00-mine"))
            r.prune_jobs()
            left = os.listdir(os.path.join(d, "jobs"))
            self.assertIn("00-mine", left)
            self.assertIn("20261225-120024-1", left)
            self.assertNotIn("20261225-120000-1", left)

    def test_busy_builder(self):
        out, prompts = self.run_build(lambda d, n: None, busy=True)
        self.assertIn("busy", out["erreur"])
        self.assertEqual(prompts, [])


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
        r1_bridge.OPTS = SimpleNamespace(dry_run=True, wait=5, port=0, no_ui=True, host=None, key="", keep_samples=True)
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
            chunks = [c for c in chunks if c["choices"]]  # the usage chunk has none
            deltas = [c["choices"][0]["delta"] for c in chunks]
            text = [d["content"] for d in deltas if d.get("content") is not None]
            return {"content": "".join(text) if text else None,
                    "tool_calls": next((d["tool_calls"] for d in deltas if d.get("tool_calls")), None),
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

    def test_program_worker(self):
        """The worker only ever calls the studio, with the user's words; the assistant is never asked."""
        studio = [{"type": "function", "function": {"name": n, "parameters": {}}} for n in (self.b.STUDIO, "shell")]
        body = dict(self.convo("<task>Make a capability for the user's device. The user said: Un compteur.</task>"), tools=studio)
        seen, real = [], self.b.call_relay
        self.b.call_relay = lambda payload: seen.append(payload) or real(payload)
        try:
            for extra in ([], [{"role": "user", "content": CTX}]):
                tc = self.post(dict(body, messages=body["messages"] + extra))["tool_calls"]
                self.assertEqual([c["function"]["name"] for c in tc], [self.b.STUDIO])
                self.assertEqual(json.loads(tc[0]["function"]["arguments"]), {"action": "make", "request": "Un compteur."})
            call = {k: tc[0][k] for k in ("id", "type", "function")}
            body["messages"] += [{"role": "assistant", "content": None, "tool_calls": [call]},
                                 {"role": "tool", "tool_call_id": call["id"], "content": "Published Compteur."}]
            r = self.post(body)
            self.assertEqual((r["content"], r["tool_calls"]), ("## Result\nPublished Compteur.", None))
            change = dict(self.convo("<task>Change the user's capability cap_abc123def on their device. The user said: Plus gros. Pictures the user "
                                     "sent with this request (pass them): [{\"path\": \"/home/x/a.png\"}]</task>"), tools=studio)
            args = json.loads(self.post(change)["tool_calls"][0]["function"]["arguments"])
            self.assertEqual(args, {"action": "revise", "capabilityId": "cap_abc123def", "change": "Plus gros.", "said": "Plus gros."})
            old = [{"type": "function", "function": {"name": self.b.STUDIO, "parameters": {"properties": {"action": {"enum": ["new"]}}}}}]
            r = self.post(dict(change, tools=old))
            self.assertIsNone(r["tool_calls"])
            self.assertIn("Not made", r["content"])
            self.assertEqual(seen, [])
        finally:
            self.b.call_relay = real

    def test_studio_gets_the_builders_package(self):
        schema = {"type": "object", "required": ["mainJs", "cards", "cannotBuild", "canBuildInstead", "checksJson"],
                  "properties": {"mainJs": {"type": "string"}, "cards": {"type": "array"}, "cannotBuild": {"type": "string"}}}
        body = {"model": "herdr-assistant", "stream_options": {"include_usage": True},
                "tools": [{"type": "function", "function": {"name": self.b.SUBMIT, "parameters": schema}}],
                "messages": [{"role": "system", "content": "RULES"}, {"role": "user", "content": "A counter."},
                             {"role": "assistant", "content": None, "tool_calls": [
                                 {"id": "c", "type": "function", "function": {"name": self.b.SUBMIT, "arguments": "{\"old\": 1}"}}]},
                             {"role": "tool", "tool_call_id": "c", "content": "Line 3 fails."}]}
        package = {"mainJs": "x", "cards": [], "cannotBuild": "", "canBuildInstead": "", "checksJson": "[]"}
        seen, real = [], self.b.call_relay
        try:
            for stream in (False, True):
                self.b.call_relay = lambda payload, timeout=None: seen.append(payload) or {"package": package}
                r = self.post(dict(body, stream=stream))
                self.assertEqual(r["finish"], "tool_calls")
                self.assertEqual(json.loads(r["tool_calls"][0]["function"]["arguments"]), package)
            self.assertEqual((seen[0]["action"], seen[0]["system"], seen[0]["schema"]), ("build", "RULES", schema))
            for part in ("A counter.", '{"old": 1}', "Line 3 fails."):
                self.assertIn(part, seen[0]["conversation"])
            self.b.call_relay = lambda payload, timeout=None: {"erreur": "busy"}
            args = json.loads(self.post(dict(body, stream=True))["tool_calls"][0]["function"]["arguments"])
            self.assertEqual(set(args), set(schema["required"]))
            self.assertTrue(args["cannotBuild"])
        finally:
            self.b.call_relay = real

    def test_samples_are_opt_in(self):
        before = set(self.b.SAMPLES.glob("*.json"))
        with mock.patch.object(self.b, "OPTS", SimpleNamespace(keep_samples=False)):
            self.b.record_sample({"messages": [{"role": "user", "content": "private"}]})
        self.assertEqual(set(self.b.SAMPLES.glob("*.json")), before)

    def test_studio_review(self):
        body = {"model": "herdr-assistant", "messages": [
            {"role": "system", "content": self.b.REVIEW + " made for the rabbit r1."},
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
                                         {"type": "text", "text": "Request: a counter."}]}]}
        seen, real = [], self.b.call_relay
        try:
            for stream in (False, True):
                self.b.call_relay = lambda p, timeout=None: seen.append(p) or {"package": {"problems": ["Twice."], "advice": []}}
                r = self.post(dict(body, stream=stream))
                self.assertEqual((json.loads(r["content"])["problems"], r["finish"]), (["Twice."], "stop"))
            self.assertEqual((seen[0]["kind"], seen[0]["images"]), ("review", ["QUJD"]))
            self.b.call_relay = lambda p, timeout=None: {"erreur": "busy"}
            self.assertFalse(self.post(dict(body, stream=True))["content"])
        finally:
            self.b.call_relay = real

    def test_internal_requests_not_relayed(self):
        """A long system prompt and no r1 tool: OS3 talking to its model, not the user."""
        seen, real = [], self.b.call_relay
        self.b.call_relay = lambda payload: seen.append(payload) or real(payload)
        try:
            body = {"model": "herdr-assistant", "messages": [{"role": "system", "content": "SDK " * 500},
                                                             {"role": "user", "content": "Write the program."}]}
            self.assertFalse(self.post(body)["content"])
            self.assertEqual(seen, [])
            body["messages"][0]["content"] = "You are helpful."
            self.post(body)
            self.assertEqual(len(seen), 1)
        finally:
            self.b.call_relay = real

    def test_background_model_not_relayed(self):
        """The background model never reaches the assistant; worker requests are kept, digests are not."""
        seen, real = [], self.b.call_relay
        self.b.call_relay = lambda payload: seen.append(payload) or real(payload)
        try:
            body = self.convo("<task>Build a game.</task>")
            body["tools"] = body.get("tools", []) + [{"type": "function", "function": {"name": self.b.STUDIO, "parameters": {}}}]
            before = len(list(self.b.SAMPLES.glob("*.json")))
            for extra in ([], [{"role": "user", "content": CTX}]):
                r = self.post(dict(body, messages=body["messages"] + extra))
            self.assertEqual(seen, [])
            files = list(self.b.SAMPLES.glob("*.json"))
            self.assertGreaterEqual(len(files), min(40, before + 2))
            self.assertEqual({f.stat().st_mode & 0o077 for f in files}, {0})
            digest = dict(self.convo("[Task Response] Something the user said."), model=self.b.BUILDER)
            self.assertFalse(self.post(digest)["content"])
            self.assertEqual(seen, [])
            self.assertEqual(set(self.b.SAMPLES.glob("*.json")), set(files))  # personal digests are not kept
        finally:
            self.b.call_relay = real

    def test_make_capability(self):
        offered = [{"function": {"name": "make_capability", "parameters": {"type": "object", "properties": {
            "request": {"type": "string"}, "title": {"type": "string"}, "pictures": {"type": "array"}},
            "required": ["request", "title"], "additionalProperties": False}}}]
        ok = {"request": "A brick game", "title": "arkaRabbit"}
        self.assertIsNone(r1_tools.check_call("make_capability", ok, offered))
        self.assertIsNotNone(r1_tools.check_call("make_capability", {"title": "x"}, offered))
        self.assertIsNotNone(r1_tools.check_call("make_capability", dict(ok, pictures=[]), offered))

    def test_split_volume_tool(self):
        offered = [{"type": "function", "function": {"name": "manage_volume", "parameters": {
            "type": "object", "properties": {"level": {"type": "number"}}, "required": ["level"],
            "additionalProperties": False}}}]
        self.assertIsNone(r1_tools.check_call("manage_volume", {"level": 0.5}, offered))
        self.assertIsNotNone(r1_tools.check_call("manage_volume", {"volume": 0.5}, offered))
        self.assertIsNotNone(r1_tools.check_call("manage_volume", {"level": "x"}, offered))
        for name in ("install_app", "shell", "device_notices"):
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
