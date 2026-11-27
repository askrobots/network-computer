#!/usr/bin/env python3
"""Checks of nc-voice's plans (requests typed in Rolltop's assistant panel), its
events and its helper socket, with no desk, no object server and no network:

    python3 -I provision/test_nc_voice.py

nc-voice is loaded from provision/files/usr/local/bin/nc-voice as it is. The
model's replies are scripted; the desk's commands (nc-desk, nc-as-user ...) are
recorded, not run. Standard library only, like nc-voice."""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp(prefix="ncv")
os.environ.update(NC_VOICE_USAGE=os.path.join(TMP, "usage.json"), NC_HOST_SOCKET=os.path.join(TMP, "no-host.sock"),
                  NC_HELPER_SOCKET=os.path.join(TMP, "h.sock"), NC_VOICE_TTS="openai",
                  NC_VOICE_MODEL="anthropic:claude-sonnet-5", DBBASIC_ADMIN_TOKEN="")
_loader = importlib.machinery.SourceFileLoader("nc_voice", os.path.join(HERE, "files/usr/local/bin/nc-voice"))
nv = importlib.util.module_from_spec(importlib.util.spec_from_loader("nc_voice", _loader))
_loader.exec_module(nv)
nv.log = lambda *a: None
REAL_SLEEP = time.sleep


class Model:
    """The object server's AI, scripted: each chat takes the next reply."""
    def __init__(self):
        self.replies, self.asked, self.logged, self.token = [], [], [], "t"

    def chat(self, message, history, system, attachments=None, model=None, tools=None, role=""):
        self.asked.append({"message": message, "history": list(history), "system": system, "role": role,
                           "attachments": attachments})
        if role == "check":
            return json.dumps(self.check(message))
        nv.record("meta", "", role=role, model="claude-sonnet-5", where="cloud", cents=0.4)
        r = self.replies.pop(0)
        return r if isinstance(r, str) else json.dumps(r)

    def check(self, message):   # the second look at click, type, keys: "ok" unless a test says otherwise
        return {"verdict": "ok", "reason": ""}

    def log_action(self, request, done):
        self.logged.append(done)

    def upload(self, name, data, ctype):
        return "file-1"

    def delete_file(self, file_id):
        pass


class Case(unittest.TestCase):
    def setUp(self):
        nv.EVENTS.clear()
        nv.EVENT_SEQ[0] = 0
        nv.APP_EFFECTS.clear()
        nv.APP_STATE.clear()
        nv.APP_EFFECTS.update({("writer", "get_text"): "read", ("writer", "insert_text"): "edit",
                               ("writer", "save_as"): "file", ("draw", "new_canvas"): "edit", ("draw", "undo"): "edit"})
        self.desk_calls, self.app_calls, self.spoken = [], [], []
        self.desk_answers = {}   # "rolltop-bar undo" -> (returncode, stdout)

        def desk(*cmd, timeout=10):
            self.desk_calls.append(list(cmd))
            code, out = self.desk_answers.get(" ".join(cmd[:2]), (0, ""))
            return types.SimpleNamespace(returncode=code, stdout=out, stderr="")

        def nc_desk(*args, timeout=30):
            self.app_calls.append([str(a) for a in args])
            if args[0] == "ls":
                return {"ok": True, "path": args[1], "items": [{"name": "a.pdf", "dir": False}], "more": 0}
            if args[0] == "mkdir":
                return {"ok": True, "made": args[1]}
            if args[0] == "move":
                return {"ok": True, "moved": [[args[1], args[-1]]]}
            if args[0] == "trash":
                return {"ok": True, "trashed": list(args[1:])}
            return {"ok": True, "result": {"done": True}}

        self.saved = {k: getattr(nv, k) for k in ("desk", "nc_desk", "open_windows", "context", "has_rolltop", "screenshot", "launch", "raise_app", "find_app")}
        nv.desk, nv.nc_desk = desk, nc_desk
        nv.open_windows = lambda: ["Letter - Writer"]
        nv.context = lambda: "[Desktop right now: a test]"
        nv.has_rolltop = lambda: True
        nv.screenshot = lambda: (b"jpg", 1.5, (1280, 720))
        nv.find_app = lambda name: name
        nv.raise_app = lambda app: False
        nv.launch = lambda app: self.desk_calls.append(["gtk-launch", app])
        nv.APPS.update({"firefox": "Firefox", "writer": "Writer"})
        nv.time.sleep = lambda s: None
        self.v = v = nv.Voice()
        self.m = v.obj = Model()
        v.speak = lambda text, mark=None, on_start=lambda: None: (self.spoken.append(text), on_start())
        v.start = lambda once=False: None

    def tearDown(self):
        for k, f in self.saved.items():
            setattr(nv, k, f)
        nv.time.sleep = REAL_SLEEP

    def kinds(self, *only):
        return [(e["kind"], e["text"]) for e in nv.EVENTS if not only or e["kind"] in only]

    def plans(self):
        return [e["plan"] for e in nv.EVENTS if e["kind"] == "plan"]

    def ask(self, text, *replies):
        self.m.replies += list(replies)
        self.v.typed(text, plan=True, tag="t1")

    PLAN = {"say": "I would open Firefox and write the letter.", "plan": "Start the letter", "actions": [
        {"do": "open_app", "app": "firefox"},
        {"do": "app", "app": "writer", "action": "insert_text", "args": {"text": "Dear Tom"}}]}


class VoiceAsBefore(Case):
    def test_a_spoken_request_runs_safe_actions_at_once_and_is_spoken(self):
        self.m.replies = [{"say": "Opening Firefox.", "actions": [{"do": "open_app", "app": "firefox"}]}]
        self.v.task("open firefox", lambda name: None)
        self.assertIn(["gtk-launch", "firefox"], self.desk_calls)
        self.assertEqual(self.spoken, ["Opening Firefox."])
        self.assertEqual(self.plans(), [])
        self.assertEqual(self.kinds("said", "did"), [("said", "Opening Firefox."), ("did", "opened Firefox")])
        self.assertEqual(self.v.history[-2:], [{"role": "user", "content": "open firefox"},
                                               {"role": "assistant", "content": json.dumps({"say": "Opening Firefox."})}])
        self.assertNotIn("assistant panel", self.m.asked[0]["system"])

    def test_a_typed_request_without_the_plan_flag_is_a_spoken_one(self):
        self.m.replies = [{"say": "Opening Firefox.", "actions": [{"do": "open_app", "app": "firefox"}]}]
        self.v.typed("open firefox")
        self.assertIn(["gtk-launch", "firefox"], self.desk_calls)
        self.assertEqual(self.spoken, ["Opening Firefox."])

    def test_trash_is_still_asked_out_loud_and_yes_does_it(self):
        self.m.replies = [{"say": "", "actions": [{"do": "trash", "paths": ["~/old.txt"]}]}]
        self.v.task("bin old.txt", lambda name: None)
        self.assertEqual(self.app_calls, [])
        self.assertIn("Should I move to Trash: ~/old.txt?", self.v.pending["question"])
        self.assertEqual(self.spoken, [self.v.pending["question"]])
        self.v.answer("yes")
        self.assertEqual(self.app_calls, [["trash", "~/old.txt"]])
        self.assertIsNone(self.v.pending)

    def test_look_then_more_rounds(self):
        self.m.replies = [{"say": "", "actions": [{"do": "look"}]}, {"say": "A letter.", "actions": []}]
        self.v.task("what is on the screen", lambda name: None)
        self.assertEqual(len(self.m.asked), 2)
        self.assertEqual(self.m.asked[1]["attachments"], ["file-1"])
        self.assertTrue(self.m.asked[1]["message"].startswith("[Results: none]"))
        self.assertEqual(self.spoken, ["A letter."])

    def test_it_stops_after_eight_rounds(self):
        self.m.replies = [{"say": "", "actions": [{"do": "ls", "path": "~"}], "more": True}] * 9
        self.v.task("loop", lambda name: None)
        self.assertEqual(len(self.m.asked), nv.MAX_STEPS)
        self.assertIn(("error", f"stopped after {nv.MAX_STEPS} steps"), self.kinds("error"))


class Plans(Case):
    def test_nothing_that_changes_anything_runs_before_go(self):
        self.ask("start a letter to Tom", self.PLAN)
        self.assertEqual((self.desk_calls, self.app_calls), ([], []))
        self.assertEqual(self.spoken, [], "the panel is read, not spoken to")
        self.assertIn("assistant panel", self.m.asked[0]["system"])
        p = self.plans()[-1]
        self.assertEqual((p["id"], p["title"], p["state"]), ("p1", "Start the letter", "wait"))
        self.assertEqual([(s["n"], s["text"], s["tool"], s["verdict"], s["undo"]) for s in p["steps"]], [
            (1, "Open firefox", "open_app", "run", ""),
            (2, "Writer: insert text", "writer.insert_text", "run", "")])   # Writer declares no undo: said before Go
        self.assertEqual(p["steps"][1]["arg"], '{"text": "Dear Tom"}')
        self.assertEqual(self.kinds("heard", "said"), [("heard", "start a letter to Tom"), ("said", self.PLAN["say"])])
        self.assertEqual([e for e in nv.EVENTS if e["kind"] == "heard"][0]["tag"], "t1")
        self.assertEqual(self.v.history, [], "the request isn't finished")

    def test_reading_and_looking_run_without_go(self):
        self.ask("tidy my desktop",
                 {"say": "", "actions": [{"do": "ls", "path": "~/Desktop"}, {"do": "app", "app": "writer", "action": "get_text"}], "more": True},
                 {"say": "I would file the PDF.", "actions": [{"do": "mkdir", "path": "~/Documents/PDFs"},
                                                               {"do": "move", "from": ["~/Desktop/a.pdf"], "to": "~/Documents/PDFs"}]})
        self.assertEqual(self.app_calls, [["ls", "~/Desktop", "*"], ["app", "writer", "get_text", "{}"]])
        self.assertIn("~/Desktop: a.pdf", self.m.asked[1]["message"])
        p = self.plans()[-1]
        self.assertEqual([s["text"] for s in p["steps"]], ["Make the folder ~/Documents/PDFs", "Move ~/Desktop/a.pdf to ~/Documents/PDFs"])
        self.assertEqual(p["title"], "tidy my desktop", "no name from the model: the request")

    def test_a_read_after_a_change_waits_with_it(self):
        self.ask("make a folder and show me", {"say": "", "actions": [{"do": "mkdir", "path": "~/x"}, {"do": "ls", "path": "~"}, {"do": "look"}]})
        self.assertEqual(self.app_calls, [])
        p = self.plans()[-1]
        self.assertEqual([(s["text"], s["reads"]) for s in p["steps"]], [("Make the folder ~/x", False), ("List ~", True)])

    def test_go_runs_the_steps_in_order_and_ticks_them(self):
        self.ask("start a letter to Tom", self.PLAN)
        self.v.go("p1")
        self.assertEqual(self.desk_calls, [["gtk-launch", "firefox"]])
        self.assertEqual(self.app_calls, [["app", "writer", "insert_text", '{"text": "Dear Tom"}']])
        states = [(p["state"], [s["state"] for s in p["steps"]]) for p in self.plans()]
        self.assertEqual(states, [("wait", ["", ""]), ("run", ["", ""]), ("run", ["run", ""]), ("run", ["done", ""]),
                                  ("run", ["done", "run"]), ("run", ["done", "done"]), ("done", ["done", "done"])])
        did = [e for e in nv.EVENTS if e["kind"] == "did"]
        self.assertEqual([(e["text"], e["plan"], e["step"]) for e in did], [("opened Firefox", "p1", 1), ('writer insert_text: {"done": true}', "p1", 2)])
        self.assertEqual(self.m.logged[0], "opened Firefox (you pressed Go)")
        self.assertIsNone(self.v.held)
        self.assertEqual(self.v.history[-2]["content"], "start a letter to Tom")
        self.assertEqual(self.spoken, [])

    def test_go_twice_does_it_once_and_go_on_nothing_does_nothing(self):
        self.ask("start a letter to Tom", self.PLAN)
        self.v.go("p1")
        self.v.go("p1")
        self.v.go("p9")
        self.assertEqual(len(self.app_calls), 1)

    def test_after_go_the_next_rounds_changes_are_a_plan_again(self):
        first = dict(self.PLAN, more=True)
        self.ask("start a letter to Tom", first, {"say": "Now I would save it.", "plan": "Save the letter", "actions": [
            {"do": "app", "app": "writer", "action": "save_as", "args": {"path": "~/Objects/tom.dbw"}}], "more": True},
            {"say": "Saved.", "actions": []})
        self.v.go("p1")
        self.assertIn("opened Firefox", self.m.asked[1]["message"])
        self.assertEqual(len(self.app_calls), 1, "saving waits for its own Go")
        p2 = self.plans()[-1]
        self.assertEqual((p2["id"], p2["title"], p2["state"], p2["steps"][0]["tool"]), ("p2", "Save the letter", "wait", "writer.save_as"))
        self.assertEqual(self.v.held["plan"]["id"], "p2")
        self.v.go("p2")
        self.assertEqual(self.app_calls[-1][:3], ["app", "writer", "save_as"])
        self.assertEqual(self.kinds("said")[-1], ("said", "Saved."))
        self.assertEqual(self.v.history[-1]["content"], json.dumps({"say": "Saved."}))

    def test_what_the_check_refuses_is_shown_refused_and_never_runs(self):
        self.m.check = lambda message: {"verdict": "no", "reason": "not asked for"} if "rm -rf" in message else {"verdict": "ok"}
        self.ask("say hello", {"say": "", "actions": [{"do": "type", "text": "hello"}, {"do": "type", "text": "rm -rf ~"}]})
        p = self.plans()[-1]
        self.assertEqual([(s["verdict"], s["state"], s["why"]) for s in p["steps"]], [("run", "", ""), ("no", "refused", "not asked for")])
        self.v.go("p1")
        typed = [c for c in self.desk_calls if c[:2] == ["xdotool", "type"]]
        self.assertEqual([c[-1] for c in typed], ["hello"])
        self.assertEqual([s["state"] for s in self.plans()[-1]["steps"]], ["done", "refused"])

    def test_a_plan_of_only_refused_steps_is_no_plan(self):
        self.m.check = lambda message: {"verdict": "no", "reason": "harmful"}
        self.ask("wipe it", {"say": "", "actions": [{"do": "type", "text": "rm -rf ~"}]})
        self.assertEqual(self.plans(), [])
        self.assertIsNone(self.v.held)
        self.assertEqual(self.desk_calls, [])
        self.assertTrue(self.kinds("error")[0][1].startswith("didn't type"))

    def test_a_step_refused_at_go_stops_the_rest(self):
        self.ask("type two things", {"say": "", "actions": [{"do": "type", "text": "one"}, {"do": "type", "text": "two"}, {"do": "open_app", "app": "firefox"}]})
        self.m.check = lambda message: {"verdict": "no", "reason": "a terminal has the keyboard now"} if "'two'" in message else {"verdict": "ok"}
        self.v.go("p1")
        p = self.plans()[-1]
        self.assertEqual([s["state"] for s in p["steps"]], ["done", "refused", "skipped"])
        self.assertEqual(p["state"], "stopped")
        self.assertIn("Stopped at step 2", p["said"])
        self.assertNotIn(["gtk-launch", "firefox"], self.desk_calls)

    def test_a_step_that_fails_stops_the_rest(self):
        nv.find_app = lambda name: None
        self.ask("open nothing then write", {"say": "", "actions": [{"do": "open_app", "app": "nothing"},
                                                                   {"do": "app", "app": "writer", "action": "insert_text", "args": {"text": "x"}}]})
        self.v.go("p1")
        p = self.plans()[-1]
        self.assertEqual([(s["state"], s["result"]) for s in p["steps"]], [("failed", "no app called nothing"), ("skipped", "")])
        self.assertEqual(self.app_calls, [])
        self.assertEqual(p["said"], "Stopped at step 1: no app called nothing.")

    def test_a_step_that_needs_asking_only_at_go_is_planned_again(self):
        self.ask("write over it", {"say": "", "actions": [{"do": "open_app", "app": "writer"}, {"do": "type", "text": "x"}]})
        self.assertEqual([s["verdict"] for s in self.plans()[-1]["steps"]], ["run", "run"])
        self.m.check = lambda message: {"verdict": "ask", "reason": "a terminal has the keyboard"}
        self.v.go("p1")
        first, again = [p for p in self.plans() if p["id"] == "p1"][-1], self.plans()[-1]
        self.assertEqual((first["state"], [s["state"] for s in first["steps"]]), ("stopped", ["done", "skipped"]))
        self.assertIn("Stopped before step 2: it needs your OK now", first["said"])
        self.assertEqual((again["id"], again["state"], again["steps"][0]["verdict"], again["steps"][0]["why"]),
                         ("p2", "wait", "ask", "a terminal has the keyboard"))
        self.assertFalse(any(c[:2] == ["xdotool", "type"] for c in self.desk_calls))
        self.v.go("p2")   # they saw it asked about, and said Go
        self.assertTrue(any(c[:2] == ["xdotool", "type"] for c in self.desk_calls))

    def test_a_step_shown_as_asked_about_runs_on_go(self):
        self.ask("bin it", {"say": "", "actions": [{"do": "trash", "paths": ["~/old.txt"]}]})
        self.assertEqual(self.plans()[-1]["steps"][0]["verdict"], "ask")
        self.assertIsNone(self.v.pending, "no question out loud: the plan is the question")
        self.v.go("p1")
        self.assertEqual(self.app_calls, [["trash", "~/old.txt"]])

    def test_cancel_changes_nothing(self):
        self.ask("start a letter to Tom", self.PLAN)
        self.v.cancel("p1")
        self.assertEqual((self.desk_calls, self.app_calls), ([], []))
        self.assertEqual((self.plans()[-1]["state"], self.plans()[-1]["said"]), ("cancelled", "Cancelled. Nothing was changed."))
        self.assertIsNone(self.v.held)
        self.assertIn("cancelled it", self.v.history[-2]["content"])
        self.v.go("p1")
        self.assertEqual(self.app_calls, [])

    def test_a_new_request_drops_the_plan_that_was_waiting(self):
        self.ask("start a letter to Tom", self.PLAN)
        self.ask("what time is it", {"say": "Ten past four.", "actions": []})
        p1 = [p for p in self.plans() if p["id"] == "p1"][-1]
        self.assertEqual((p1["state"], p1["said"]), ("cancelled", "Cancelled: you asked for something else. Nothing was changed."))
        self.assertEqual(self.app_calls, [])

    def test_yes_typed_is_go_and_cancel_typed_is_cancel(self):
        self.ask("start a letter to Tom", self.PLAN)
        self.m.replies = [{"say": "A grid then?", "actions": []}]
        self.v.typed("ok but put them in a grid", plan=True)
        self.assertEqual(len(self.m.asked), 2, "more than a yes: a new request")
        self.assertEqual(self.app_calls, [])
        self.m.replies, self.m.asked = [], []
        self.ask("start a letter to Tom", self.PLAN)
        self.v.typed("Yes, go ahead.", plan=True)
        self.assertEqual(len(self.app_calls), 1)
        self.assertEqual(len(self.m.asked), 1, "a yes isn't sent to the model")
        self.ask("start a letter to Tom", self.PLAN)
        self.v.typed("cancel", plan=True)
        self.assertEqual(self.plans()[-1]["state"], "cancelled")
        self.assertEqual(len(self.app_calls), 1)


class Undo(Case):
    PLAN = {"say": "", "actions": [
        {"do": "app", "app": "draw", "action": "new_canvas"},
        {"do": "open_app", "app": "firefox"},
        {"do": "windows", "action": "arrange", "layout": "side_by_side"}]}

    def test_the_plan_says_what_can_be_undone_before_go(self):
        self.ask("clear and arrange", self.PLAN)
        self.assertEqual([(s["text"], s["undo"]) for s in self.plans()[-1]["steps"]],
                         [("Draw: new canvas", "app"), ("Open firefox", ""), ("Arrange the windows: side by side", "windows")])

    def test_undo_takes_back_what_it_can_last_first_and_names_the_rest(self):
        self.desk_answers["rolltop-bar arrange"] = (0, "Side by side: 3 windows arranged")
        self.desk_answers["rolltop-bar undo"] = (0, "Undone: it is back as it was.")
        self.ask("clear and arrange", self.PLAN)
        self.v.go("p1")
        self.assertEqual(self.plans()[-1]["said"], "Done. Undo takes back steps 1 and 3; not step 2.")
        self.assertEqual(self.plans()[-1]["steps"][2]["result"], "Side by side: 3 windows arranged")
        self.desk_calls.clear()
        self.app_calls.clear()
        self.v.undo("p1")
        self.assertEqual(self.desk_calls, [["rolltop-bar", "undo"]])
        self.assertEqual(self.app_calls, [["app", "draw", "undo", "{}"]])
        p = self.plans()[-1]
        self.assertEqual((p["state"], [s["state"] for s in p["steps"]]), ("undone", ["undone", "done", "undone"]))
        self.assertEqual(p["said"], "Undone: steps 1 and 3. Can't be undone: step 2.")
        self.assertEqual([e["text"] for e in nv.EVENTS if e["kind"] == "did"][-2:], ["undid: Arrange the windows: side by side", "undid: Draw: new canvas"])
        self.v.undo("p1")   # once
        self.assertEqual(len(self.app_calls), 1)

    def test_all_of_it_undone_says_so(self):
        self.ask("arrange", {"say": "", "actions": [{"do": "windows", "action": "arrange", "layout": "grid"}]})
        self.v.go("p1")
        self.assertEqual(self.plans()[-1]["said"], "Done.")
        self.v.undo("p1")
        self.assertEqual(self.plans()[-1]["said"], "Undone: it is back as it was.")

    def test_nothing_undoable_is_said_before_and_after(self):
        self.ask("open firefox", {"say": "", "actions": [{"do": "open_app", "app": "firefox"}]})
        self.assertEqual(self.plans()[-1]["steps"][0]["undo"], "")
        self.v.go("p1")
        self.assertEqual(self.plans()[-1]["said"], "Done. This can't be undone from here.")
        self.v.undo("p1")
        self.assertEqual((self.plans()[-1]["state"], self.plans()[-1]["said"]), ("done", "Nothing here could be undone."))

    def test_an_undo_rolltop_no_longer_has_is_said(self):
        self.ask("arrange", {"say": "", "actions": [{"do": "windows", "action": "arrange", "layout": "grid"}]})
        self.v.go("p1")
        self.desk_answers["rolltop-bar undo"] = (3, "Nothing to undo.")
        self.v.undo("p1")
        p = self.plans()[-1]
        self.assertEqual((p["state"], p["said"], p["steps"][0]["result"]), ("done", "Nothing here could be undone.", "couldn't undo it: Nothing to undo."))

    def test_only_the_last_layout_of_a_plan_can_be_undone(self):
        self.ask("arrange twice", {"say": "", "actions": [{"do": "windows", "action": "arrange", "layout": "grid"},
                                                         {"do": "windows", "action": "arrange", "layout": "focus"}]})
        self.assertEqual([s["undo"] for s in self.plans()[-1]["steps"]], ["", "windows"])

    def test_an_edit_in_an_app_without_an_undo_action_cant_be_undone(self):
        self.assertEqual(nv.undo_of({"do": "app", "app": "writer", "action": "insert_text"}), "")
        self.assertEqual(nv.undo_of({"do": "app", "app": "draw", "action": "new_canvas"}), "app")
        self.assertEqual(nv.undo_of({"do": "app", "app": "draw", "action": "undo"}), "")
        self.assertEqual(nv.undo_of({"do": "windows", "action": "snap", "to": "left"}), "")


class Windows(Case):
    def test_the_words_rolltop_is_given(self):
        self.desk_answers["rolltop-bar arrange"] = (0, "Grid: 4 windows arranged")
        self.assertEqual(nv.act({"do": "windows", "action": "arrange", "layout": "grid"}), "Grid: 4 windows arranged")
        nv.act({"do": "windows", "action": "snap", "to": "left"})
        nv.act({"do": "windows", "action": "snap", "to": "back"})
        nv.act({"do": "windows", "action": "undo"})
        self.assertEqual(self.desk_calls, [["rolltop-bar", "arrange", "grid"], ["rolltop-bar", "snap", "left-half"],
                                           ["rolltop-bar", "snap", "back"], ["rolltop-bar", "undo"]])

    def test_what_rolltop_refuses_is_an_error_with_its_words(self):
        self.desk_answers["rolltop-bar arrange"] = (3, "No windows on Writing to arrange.")
        with self.assertRaisesRegex(RuntimeError, "No windows on Writing"):
            nv.act({"do": "windows", "action": "arrange", "layout": "grid"})
        with self.assertRaisesRegex(RuntimeError, "side_by_side"):
            nv.act({"do": "windows", "action": "arrange", "layout": "diagonal"})
        with self.assertRaisesRegex(RuntimeError, "left"):
            nv.act({"do": "windows", "action": "snap", "to": "up"})

    def test_it_runs_at_once_by_voice_and_is_in_the_prompt_only_with_rolltop(self):
        self.assertEqual(self.v.approve("x", {"do": "windows", "action": "arrange", "layout": "grid"}, ""), ("run", ""))
        nv.STYLE_CACHE.update(at=time.monotonic(), text="")
        self.assertIn('"do": "windows"', nv.style())
        nv.has_rolltop = lambda: False
        self.assertEqual(nv.style(), nv.SYSTEM)

    def test_rolltops_own_windows_are_not_listed(self):
        nv.open_windows = self.saved["open_windows"]
        nv.desk = lambda *cmd, timeout=10: types.SimpleNamespace(returncode=0, stderr="", stdout=(
            "0x1 -1 desk Rolltop top bar\n0x2 -1 desk Rolltop dock\n0x3  0 desk Letter - Writer\n0x4 0 desk Rolltop assistant\n0x5 -1 desk Desktop\n"))
        self.assertEqual(nv.open_windows(), ["Letter - Writer"])


class Events(Case):
    def test_they_are_numbered_and_asked_for_by_number(self):
        for i in range(5):
            nv.event("did", f"n{i}")
        events, last = nv.events_since(3)
        self.assertEqual(([e["text"] for e in events], last), (["n3", "n4"], 5))
        self.assertEqual([e["id"] for e in nv.events_since(0)[0]], [1, 2, 3, 4, 5])
        self.assertEqual(nv.events_since(5), ([], 5))

    def test_the_last_200_are_kept_and_a_number_from_before_a_restart_gets_them_all(self):
        for i in range(230):
            nv.record("did", str(i))
        events, last = nv.events_since(0)
        self.assertEqual((len(events), events[0]["id"], last), (200, 31, 230))
        self.assertEqual(len(nv.events_since(5000)[0]), 200)

    def test_waiting_ends_when_something_happens(self):
        threading.Timer(0.05, lambda: nv.record("said", "hello")).start()
        t = time.monotonic()
        events, last = nv.events_since(0, wait=5)
        self.assertLess(time.monotonic() - t, 2)
        self.assertEqual([e["text"] for e in events], ["hello"])
        t = time.monotonic()
        self.assertEqual(nv.events_since(last, wait=0.1), ([], last))
        self.assertGreaterEqual(time.monotonic() - t, 0.09)

    def test_state_is_remembered_and_extra_fields_are_kept(self):
        nv.event("state", "thinking")
        nv.event("did", "x", plan="p1", step=2)
        self.assertEqual(nv.STATE["state"], "thinking")
        self.assertEqual((nv.EVENTS[-1]["plan"], nv.EVENTS[-1]["step"]), ("p1", 2))

    def test_each_reply_tells_its_model_where_it_ran_and_its_cost(self):
        o = nv.ObjectServer()
        o.token = "t"
        answers = [{"reply": "{}", "model": "claude-sonnet-5", "usage": {"cost_cents": 0.42}}, {"reply": "{}", "usage": {}}, {"reply": "{}"}]
        o.call = lambda path, body, ctype, timeout=60, retry=True: (json.dumps(answers.pop(0)).encode(), "application/json")
        o.chat("hi", [], "sys", role="reply")
        o.chat("check", [], "sys", model="ollama:qwen2.5", role="check")
        o.chat("eyes", [], "sys")
        meta = [e for e in nv.EVENTS if e["kind"] == "meta"]
        self.assertEqual([(e["role"], e["model"], e["where"], e["cents"]) for e in meta],
                         [("reply", "claude-sonnet-5", "cloud", 0.42), ("check", "qwen2.5", "local", None)])
        self.assertEqual(nv.usage_today()["calls"], 3)

    def test_where_a_model_runs(self):
        self.assertEqual([nv.where_runs(m) for m in ("anthropic:claude-haiku-5-5", "openai:gpt-5", "ollama:llama3", "claude-sonnet-5")],
                         ["cloud", "cloud", "local", "cloud"])


NO_AI_KEY = "This desk has no AI key yet, so the assistant can't answer. Add one in the desk's settings."


class PlainErrors(Case):
    """What the object server answers is written for whoever runs it; a person is told in plain words."""
    RAW = "No anthropic key stored. Set one with PUT /identity/users/user/service-keys."

    def test_no_ai_key_is_said_plainly_and_the_log_keeps_what_the_server_said(self):
        import io
        import urllib.error
        o = nv.ObjectServer()
        o.token = "t"
        answer = json.dumps({"status": "error", "error": self.RAW}).encode()

        def refuse(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(answer))

        logged, was_open, was_log = [], nv.urllib.request.urlopen, nv.log
        nv.urllib.request.urlopen, nv.log = refuse, lambda *a: logged.append(" ".join(str(x) for x in a))
        try:
            with self.assertRaises(RuntimeError) as failed:
                o.chat("hi", [], "sys", role="reply")
            raw = str(failed.exception)
            self.assertEqual(raw, "/api/ai/chat: " + self.RAW)
            nv.event("error", raw)   # as the worker does with whatever went wrong
        finally:
            nv.urllib.request.urlopen, nv.log = was_open, was_log
        self.assertEqual(self.kinds("error"), [("error", NO_AI_KEY)])
        self.assertEqual(logged, ["error: " + raw])

    def test_other_missing_keys(self):
        self.assertEqual(nv.plain_error("/api/ai/chat: No openai key stored. Set one with PUT /identity/users/7/service-keys."), NO_AI_KEY)
        hear = nv.plain_error("/api/stt: No openai key stored. Set one with PUT /identity/users/user/service-keys.")
        self.assertEqual(hear, "This desk has no key for understanding speech yet, so the assistant can't hear what is said. Add one in the desk's settings.")
        speak = nv.plain_error("/api/tts: No openai key stored. Set one with PUT /identity/users/user/service-keys.")
        self.assertIn("no key for speaking yet", speak)
        self.assertEqual(nv.plain_error("/api/read: No brave key stored. Set one with PUT /identity/users/user/service-keys."),
                         "This desk has no brave key yet, so that can't be done. Add one in the desk's settings.")
        for told in (hear, speak):
            self.assertNotIn("/", told)

    def test_other_errors_keep_their_words_and_lose_only_the_servers_path(self):
        self.assertEqual(nv.plain_error("/api/ai/chat: The model is overloaded, try again."), "The model is overloaded, try again.")
        self.assertEqual(nv.plain_error("/api/read: HTTP 502"), "HTTP 502")
        for ours in ("didn't hear anything", "no app called nothing", "stopped after 8 steps",
                     "didn't open ~/a.txt: No key stored for that service",
                     "couldn't read /api/notes: it is a folder", "No anthropic key stored.", "/api/ai/chat: ", ""):
            self.assertEqual(nv.plain_error(ours), ours)

    def test_only_errors_are_reworded(self):
        nv.event("said", "/api/ai/chat: No anthropic key stored. Set one.")
        nv.event("did", "/api/read: done")
        self.assertEqual(self.kinds("said", "did"), [("said", "/api/ai/chat: No anthropic key stored. Set one."), ("did", "/api/read: done")])

    def test_a_plans_step_that_failed_at_the_server_says_it_plainly_on_its_card(self):
        def fail(*args, timeout=30):
            raise RuntimeError("/api/files: " + self.RAW.replace("anthropic", "storage"))
        self.ask("write it", {"say": "", "actions": [{"do": "app", "app": "writer", "action": "insert_text", "args": {"text": "x"}}]})
        nv.nc_desk = fail
        self.v.go("p1")
        p = self.plans()[-1]
        told = "This desk has no storage key yet, so that can't be done. Add one in the desk's settings."
        self.assertEqual((p["steps"][0]["state"], p["steps"][0]["result"]), ("failed", told))
        self.assertEqual(p["said"].split(":", 1)[0], "Stopped at step 1")
        self.assertIn(told, p["said"])
        self.assertEqual(self.kinds("error"), [("error", told)])


class Words(unittest.TestCase):
    def test_a_steps_words(self):
        for a, text in [
            ({"do": "switch", "window": "Firefox"}, "Switch to Firefox"),
            ({"do": "type", "text": "hello"}, 'Type "hello"'),
            ({"do": "keys", "keys": "ctrl+s"}, "Press ctrl+s"),
            ({"do": "trash", "paths": ["~/a", "~/b"]}, "Move to Trash: ~/a, ~/b"),
            ({"do": "windows", "action": "snap", "to": "top-left"}, "Snap the window in front: top left"),
            ({"do": "windows", "action": "undo"}, "Put the windows back where they were"),
            ({"do": "radio", "stop": True}, "Stop the radio"),
            ({"do": "stream_end", "name": "phone"}, "End the broadcast of phone (a goodbye slate, then the relays stop)"),
        ]:
            self.assertEqual(nv.label(a), text)

    def test_a_steps_small_print(self):
        self.assertEqual(nv.tool_of({"do": "open_app", "app": "firefox"}), ("open_app", "firefox"))
        self.assertEqual(nv.tool_of({"do": "windows", "action": "arrange", "layout": "grid"}), ("windows.arrange", "grid"))
        self.assertEqual(nv.tool_of({"do": "windows", "action": "undo"}), ("windows.undo", ""))
        self.assertEqual(nv.tool_of({"do": "move", "from": ["a"], "to": "b"}), ("move", '{"from": ["a"], "to": "b"}'))

    def test_the_plans_name(self):
        self.assertEqual(nv.plan_name('{"say": "x", "plan": "Set up \\"Writing\\"", "actions": []}'), 'Set up "Writing"')
        self.assertEqual(nv.plan_name('{"say": "x"}'), "")

    def test_yes_and_no_alone(self):
        self.assertEqual([nv.plan_word(t) for t in ("Yes.", "go ahead", "OK please", "No", "cancel", "don't", "ok but use three columns", "go to the shops", "", "Yes, go ahead.", "no thanks")],
                         ["go", "go", "go", "cancel", "cancel", "cancel", None, None, None, "go", "cancel"])

    def test_step_lists(self):
        st = lambda *ns: [{"n": n} for n in ns]
        self.assertEqual([nv.step_list(st(2)), nv.step_list(st(1, 3)), nv.step_list(st(1, 2, 4))], ["step 2", "steps 1 and 3", "steps 1, 2 and 4"])

    def test_what_changes_something(self):
        nv.APP_EFFECTS.update({("writer", "get_text"): "read", ("writer", "insert_text"): "edit"})
        yes = [{"do": "open_app"}, {"do": "type"}, {"do": "weather", "place": "Lisbon"}, {"do": "app", "app": "writer", "action": "insert_text"},
               {"do": "app", "app": "writer", "action": "never_heard_of"}, {"do": "windows"}, {"do": "note"}, {"do": "scroll"}]
        no = [{"do": "look"}, {"do": "ls"}, {"do": "find"}, {"do": "read_page"}, {"do": "weather"}, {"do": "news"},
              {"do": "app", "app": "Writer", "action": "get_text"}]
        self.assertEqual(([nv.changes(a) for a in yes], [nv.changes(a) for a in no]), ([True] * len(yes), [False] * len(no)))


class HelperSocket(Case):
    """The helper socket itself, on a socket of the test's own: what the panel sends and gets."""
    def setUp(self):
        super().setUp()
        nv.time.sleep = REAL_SLEEP
        self.path = os.path.join(TMP, f"h{id(self) % 100000}.sock")
        self.srv = nv.UnixHTTPServer(self.path, nv.Helper)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.was = nv.ASKER
        nv.ASKER = self.v

    def tearDown(self):
        nv.ASKER = self.was
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, method, path, body=None, ctype="application/x-www-form-urlencoded"):
        c = nv.UnixHTTP(self.path, timeout=10)
        c.request(method, path, body, {"Content-Type": ctype} if body is not None else {})
        r = c.getresponse()
        data = r.read()
        c.close()
        try:
            return r.status, json.loads(data)
        except ValueError:
            return r.status, None

    def until(self, what, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if what():
                return
            REAL_SLEEP(0.01)
        self.fail("it never happened")

    def test_a_request_typed_in_the_panel_from_ask_to_undo(self):
        self.desk_answers["rolltop-bar arrange"] = (0, "Grid: 2 windows arranged")
        self.m.replies = [{"say": "I can put them in a grid.", "plan": "Grid", "actions": [{"do": "windows", "action": "arrange", "layout": "grid"}]}]
        self.assertEqual(self.call("POST", "/ask", "text=arrange+my+windows&plan=1&tag=a7"), (200, {"queued": True, "plan": True}))
        self.until(lambda: self.v.held)
        code, r = self.call("GET", "/events?since=0")
        self.assertEqual(code, 200)
        self.assertEqual([e["kind"] for e in r["events"] if e["kind"] != "state"], ["heard", "meta", "said", "plan"])
        self.assertEqual(r["events"][0], dict(r["events"][0], kind="state", text="thinking"))
        self.assertEqual((r["events"][1]["tag"], r["events"][1]["typed"], r["last"], r["boot"]), ("a7", True, r["events"][-1]["id"], nv.SESSION_ID))
        self.assertEqual((r["plan"]["id"], r["plan"]["state"], r["pending"]), ("p1", "wait", None))
        self.assertEqual(self.desk_calls, [])
        self.assertEqual(self.call("POST", "/undo", "id=p1")[0], 409, "nothing ran yet")
        self.assertEqual(self.call("POST", "/go", json.dumps({"id": "p1"}), "application/json"), (200, {"queued": True}))
        self.until(lambda: self.v.plans["p1"]["plan"]["state"] == "done")
        self.assertEqual(self.desk_calls, [["rolltop-bar", "arrange", "grid"]])
        self.assertEqual(self.call("POST", "/go", "id=p1"), (409, {"error": "that plan is done", "state": "done"}))
        self.assertEqual(self.call("POST", "/cancel", "id=p1")[0], 409)
        code, r = self.call("GET", f"/events?since={r['last']}")
        self.assertEqual(r["plan"], None)
        self.assertEqual([e["plan"]["state"] for e in r["events"] if e["kind"] == "plan"][-1], "done")
        self.assertEqual(self.call("POST", "/undo", "id=p1")[0], 200)
        self.until(lambda: self.v.plans["p1"]["plan"]["state"] == "undone")
        self.assertEqual(self.desk_calls[-1], ["rolltop-bar", "undo"])

    def test_what_it_refuses(self):
        self.assertEqual(self.call("POST", "/go", "id=p77"), (404, {"error": "no such plan"}))
        self.assertEqual(self.call("POST", "/cancel", "")[0], 404)
        self.assertEqual(self.call("POST", "/answer", "answer=yes"), (409, {"error": "nothing is waiting for an answer"}))
        self.assertEqual(self.call("POST", "/answer", "answer=maybe")[0], 400)
        self.assertEqual(self.call("POST", "/ask", "text=")[0], 400)
        self.assertEqual(self.call("GET", "/events?since=x")[0], 400)
        self.assertEqual(self.call("POST", "/nothing", "")[0], 404)

    def test_a_question_asked_out_loud_is_answered_with_a_button(self):
        self.m.replies = [{"say": "", "actions": [{"do": "trash", "paths": ["~/old.txt"]}]}]
        self.assertEqual(self.call("POST", "/ask", "text=bin+old.txt"), (200, {"queued": True, "plan": False}))
        self.until(lambda: self.v.pending)
        code, r = self.call("GET", "/events?since=0")
        self.assertIn("Should I move to Trash: ~/old.txt?", r["pending"]["question"])
        self.assertEqual(self.call("POST", "/answer", "answer=yes"), (200, {"queued": True}))
        self.until(lambda: self.app_calls)
        self.assertEqual(self.app_calls, [["trash", "~/old.txt"]])
        self.until(lambda: self.call("GET", "/events?since=0")[1]["pending"] is None)

    def test_with_no_ai_key_the_panel_is_told_in_plain_words(self):
        def no_key(*a, **k):
            raise RuntimeError("/api/ai/chat: No anthropic key stored. Set one with PUT /identity/users/user/service-keys.")
        self.m.chat = no_key
        self.assertEqual(self.call("POST", "/ask", "text=arrange+my+windows&plan=1&tag=a8")[0], 200)
        self.until(lambda: any(e["kind"] == "error" for e in nv.EVENTS))
        self.until(lambda: nv.STATE["state"] != "thinking")
        code, r = self.call("GET", "/events?since=0")
        self.assertEqual([e["text"] for e in r["events"] if e["kind"] == "error"], [NO_AI_KEY])
        self.assertFalse([e for e in r["events"] if "/api/" in e["text"] or "service-keys" in e["text"]])

    def test_events_can_be_waited_for(self):
        last = self.call("GET", "/events")[1]["last"]
        threading.Timer(0.1, lambda: nv.record("said", "here")).start()
        t = time.monotonic()
        code, r = self.call("GET", f"/events?since={last}&wait=8")
        self.assertLess(time.monotonic() - t, 4)
        self.assertEqual([e["text"] for e in r["events"]], ["here"])

    def test_status_says_where_the_model_runs(self):
        code, r = self.call("GET", "/status")
        self.assertEqual((code, r["model"], r["provider"], r["where"]), (200, "claude-sonnet-5", "anthropic", "cloud"))


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1, warnings="ignore")   # (nc-voice leaves a socket to a missing nc-host unclosed)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
