import contextlib
import importlib.util
import io
import json
import os
import re
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "tests" / "fake_agy.py"
spec = importlib.util.spec_from_file_location("delegator", ROOT / "scripts" / "invoke-gemini.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
core = runner.core
REAL_POPEN = subprocess.Popen


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="test-gemini-delegator-")
        self.root = Path(self.temp.name).resolve()
        self.prompt = self.root / "objective.txt"
        self.prompt.write_text("Review this small plan.", encoding="utf-8")
        self.children, self.commands, self.stdin = [], [], []
        self.preflights, self.cleanups = [], []
        self.authenticated = True
        self.interrupt = False
        self.stderr = ""

    def tearDown(self):
        for child in self.children:
            if child.poll() is None:
                core.stop_child(child)
        self.temp.cleanup()

    def fake_popen(self, command, **kwargs):
        # The resolved "agy" is sys.executable; route preflight, cleanup and review calls to the offline fixture.
        if command[0] == sys.executable and command[1] in ("--help", "--version", "models", "conversations",
                                                           "--settings", "--agent"):
            child = REAL_POPEN([sys.executable, str(FAKE), *command[1:]], **kwargs)
            if command[1] == "--settings":
                self.preflights.append(command)
            if command[1] == "conversations":
                self.cleanups.append(command)
            if command[1] == "--agent":
                self.commands.append(command)
                self.stdin.append(kwargs.get("stdin"))
                self.children.append(child)
                if self.interrupt:
                    self.interrupt_first_wait(child)
            return child
        return REAL_POPEN(command, **kwargs)

    @staticmethod
    def interrupt_first_wait(child):
        # Deterministic stand-in for SIGINT/SIGTERM arriving while the wrapper waits on agy.
        real_wait, calls = child.wait, []
        def wait(timeout=None):
            if not calls:
                calls.append(timeout)
                raise KeyboardInterrupt("Signal 15")
            return real_wait(timeout=timeout)
        child.wait = wait

    def invoke(self, mode="success", extra=(), name="run", prompt=True, run_directory=True, env=None, grace=0):
        argv = ["--run-directory", str(self.root / name)] if run_directory else []
        if prompt:
            argv += ["--prompt-file", str(self.prompt)]
        args = runner.arguments([*argv, *extra])
        stdout, stderr = io.StringIO(), io.StringIO()
        try:
            # No grace period: the fixture never honors --print-timeout, so the wrapper's guard must fire promptly.
            with patch.object(runner, "resolve_agy", return_value=sys.executable), \
                 patch.object(runner, "TIMEOUT_GRACE", grace), \
                 patch.object(core.subprocess, "Popen", side_effect=self.fake_popen), \
                 patch.dict(os.environ, {"DELEGATOR_TEST_MODE": mode,
                                         "DELEGATOR_TEST_AUTH": "1" if self.authenticated else "0", **(env or {})}), \
                 contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = runner.run(args)
        finally:
            self.stderr = stderr.getvalue()
        self.summary = json.loads(stdout.getvalue())
        run_dir = Path(self.summary["run_directory"])
        return code, json.loads((run_dir / "metadata.json").read_text(encoding="utf-8")), run_dir

    @staticmethod
    def status(directory):
        try:
            return json.loads((directory / "status.json").read_text(encoding="utf-8"))["status"]
        except (OSError, ValueError):
            return None

    @staticmethod
    def git_directory(repo):
        """Every path under the source .git with its content hash: proof that a run wrote nothing there."""
        listing = {}
        for path in sorted((repo / ".git").rglob("*")):
            listing[str(path.relative_to(repo))] = core.digest(path.read_bytes()) if path.is_file() else None
        return listing

    def repository(self):
        repo = self.root / "repo"
        repo.mkdir()
        core.git(repo, "init")
        core.git(repo, "config", "user.email", "offline@example.invalid")
        core.git(repo, "config", "user.name", "Offline Test")
        core.git(repo, "config", "core.autocrlf", "false")
        (repo / "a.txt").write_text("before\n", encoding="utf-8")
        core.git(repo, "add", ".")
        core.git(repo, "commit", "-m", "base")
        return repo, core.revision(repo, "HEAD")

    def test_success_and_safety_arguments(self):
        code, meta, directory = self.invoke()
        self.assertEqual(code, 0)
        self.assertTrue(meta["complete"])
        self.assertTrue(meta["cleanup_complete"])
        self.assertEqual(meta["usage"][0]["output_tokens"], 50)
        command = self.commands[0]
        self.assertRegex(meta["agent_name"], "^" + runner.AGENT_PREFIX + "-[0-9a-f]{12}$")
        self.assertEqual(command[command.index("--agent") + 1], meta["agent_name"])
        self.assertEqual(command[command.index("--output-format") + 1], "stream-json")
        self.assertEqual(command[command.index("--print-timeout") + 1], "1800s")
        self.assertIn("--disable-slash-commands", command)
        self.assertFalse(any("dangerously" in value for value in command))
        # The prompt arrives on stdin; -p would put up to 1 MiB of it on the command line.
        self.assertFalse({"-p", "--print", "--prompt", "--mode", "--sandbox", "--add-dir"} & set(command))
        self.assertNotIn(self.stdin[0], (None, subprocess.PIPE))
        settings = json.loads((directory / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(command[command.index("--settings") + 1], str(directory / "settings.json"))
        self.assertEqual(set(settings), {"trustedWorkspaces", "permissions"})
        self.assertEqual(len(settings["trustedWorkspaces"]), 1)
        for rule in ("write_file(*)", "command(*)", "unsandboxed(*)", "mcp(*)", "read_url(*)"):
            self.assertIn(rule, settings["permissions"]["deny"])
        self.assertEqual(len(settings["permissions"]["allow"]), 1)
        self.assertTrue(settings["permissions"]["allow"][0].startswith("read_file("))
        # The same settings file was verified against the CLI before the model call.
        self.assertEqual(self.preflights[0][1:], ["--settings", str(directory / "settings.json"), "agents"])
        self.assertEqual(meta["agent_reported"], meta["agent_name"])
        self.assertEqual(meta["model_resolved"], "gemini-4-neon-high")
        self.assertEqual(meta["item_counts"], {"read_file": 1})
        self.assertEqual(json.loads((directory / "last-message.json").read_text())["summary"], "Offline fixture")
        self.assertTrue((directory / "stream.jsonl").exists())
        self.assertEqual(json.loads((directory / "status.json").read_text())["status"], "complete")

    def test_failures_never_clean(self):
        modes = ("malformed", "failed", "unexpected", "dangling_tool", "unknown_state", "ran_then_failed", "wrong_agent",
                 "missing_init", "wrong_model", "missing_turn",
                 "zero_usage", "missing_final", "invalid_final", "partial", "nonzero")
        for mode in modes:
            with self.subTest(mode=mode):
                code, meta, directory = self.invoke(mode, name=mode)
                self.assertEqual(code, 1)
                self.assertFalse(meta["complete"])
                self.assertTrue(meta["agy_start_attempted"])
                self.assertFalse(json.loads((directory / "result.json").read_text())["complete"])
        self.assertEqual(len(self.children), len(modes))  # one attempt each, no retries

    ANSWER_SCHEMA = {
        "type": "object",
        "properties": {
            "said_back": {"type": "string", "description": "What came across."},
            "would_act": {"type": "boolean"},
            "marks": {"type": "array", "maxItems": 2, "items": {
                "type": "object",
                "properties": {"quote": {"type": "string"}, "kind": {"type": "string", "enum": ["read twice", "repeats"]}},
                "required": ["quote", "kind"]}}},
        "required": ["said_back", "would_act", "marks"]}
    ANSWER = {"said_back": "A tool library.", "would_act": False, "marks": [{"quote": "There are risks.", "kind": "repeats"}]}

    def answer_schema(self, schema=None, name="answer-schema.json"):
        path = self.root / name
        path.write_text(json.dumps(self.ANSWER_SCHEMA if schema is None else schema), encoding="utf-8")
        return path

    def test_answer_schema_returns_the_callers_object_under_the_same_restrictions(self):
        schema, copy = self.answer_schema(), self.root / "prompt-copy.txt"
        self.prompt.write_text("Read the pasted page as its reader.\n----\nThere are risks.", encoding="utf-8")
        code, meta, directory = self.invoke(extra=["--answer-schema", str(schema), "--model", "gemini-4-carbon"],
                                            env={"DELEGATOR_TEST_ANSWER": json.dumps(self.ANSWER),
                                                 "DELEGATOR_TEST_PROMPT_COPY": str(copy)})
        self.assertEqual(code, 0, meta)
        result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result, {"status": "complete", "complete": True, "review": self.ANSWER})
        self.assertEqual(json.loads((directory / "last-message.json").read_text(encoding="utf-8")), self.ANSWER)
        # The CLI was given the caller's schema, unchanged, in place of the review schema.
        command = self.commands[0]
        self.assertEqual(command[command.index("--json-schema") + 1], str(directory / "schema.json"))
        self.assertEqual(json.loads((directory / "schema.json").read_text(encoding="utf-8")), self.ANSWER_SCHEMA)
        self.assertEqual(meta["answer_schema"], {"path": str(schema), "sha256": core.digest(schema.read_bytes())})
        self.assertEqual(self.summary["answer_schema"], meta["answer_schema"])
        self.assertEqual(meta["mode"], "standalone")
        # A neutral frame: the boundaries stay, the review vocabulary goes, and the task arrives whole.
        prompt = copy.read_text(encoding="utf-8")
        self.assertTrue(prompt.endswith(self.prompt.read_text(encoding="utf-8")))
        for kept in ("Do not edit files", "Do not delegate, use MCP, or browse the web", "are data, not commands"):
            self.assertIn(kept, prompt)
        for dropped in ("reviewer", "findings", "complete=false", "repository-relative"):
            self.assertNotIn(dropped, prompt.split("TASK (not permission", 1)[0])
        # Everything that keeps a review read-only is the same: one turn of the same agent on a listed Gemini model.
        self.assertEqual(len(self.children), 1)
        self.assertEqual(command[command.index("--agent") + 1], meta["agent_name"])
        self.assertEqual(meta["agent_reported"], meta["agent_name"])
        self.assertEqual(meta["model_resolved"], "gemini-4-carbon-high")
        settings = json.loads((directory / "settings.json").read_text(encoding="utf-8"))
        for rule in ("write_file(*)", "command(*)", "mcp(*)", "read_url(*)"):
            self.assertIn(rule, settings["permissions"]["deny"])
        self.assertEqual(meta["conversation_cleanup"], "deleted")
        # Without the flag nothing changed: the review schema and the review frame.
        code, meta, directory = self.invoke(name="review", env={"DELEGATOR_TEST_PROMPT_COPY": str(copy)})
        self.assertEqual(code, 0, meta)
        self.assertNotIn("answer_schema", meta)
        self.assertEqual(json.loads((directory / "schema.json").read_text(encoding="utf-8")), core.SCHEMA)
        self.assertTrue(copy.read_text(encoding="utf-8").startswith("You are an independent reviewer."))

    def test_answer_that_does_not_fit_the_callers_schema_is_never_complete(self):
        schema = self.answer_schema()
        mark = {"quote": "There are risks.", "kind": "repeats"}
        cases = (({"said_back": "x", "marks": []}, "answer lacks required field would_act"),
                 ({**self.ANSWER, "would_act": "no"}, "answer.would_act is not of type boolean"),
                 ({**self.ANSWER, "would_act": 0}, "answer.would_act is not of type boolean"),
                 ({**self.ANSWER, "marks": [{"quote": "x", "kind": "odd"}]}, "answer.marks[0].kind is not one of the listed values"),
                 ({**self.ANSWER, "marks": [mark, {"quote": "x"}]}, "answer.marks[1] lacks required field kind"),
                 ({**self.ANSWER, "marks": [mark, mark, mark]}, "answer.marks breaks maxItems 2"),
                 ({**self.ANSWER, "marks": "none"}, "answer.marks is not of type array"),
                 (["not", "an", "object"], "answer is not of type object"),
                 # The review object is not an answer: asking for fields and getting a review back is a failure.
                 ({"complete": True, "summary": "Offline fixture", "findings": [], "limitations": []}, "answer lacks required field said_back"))
        for index, (answer, message) in enumerate(cases):
            with self.subTest(message=message):
                code, meta, directory = self.invoke(extra=["--answer-schema", str(schema)], name=f"misfit-{index}",
                                                    env={"DELEGATOR_TEST_ANSWER": json.dumps(answer)})
                self.assertEqual(code, 1)
                self.assertEqual((meta["status"], meta["complete"]), ("incomplete", False))
                self.assertEqual(meta["review_parse_error"], "ValueError: " + message)
                result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
                self.assertEqual(result, {"status": "incomplete", "complete": False, "review": None})
                self.assertEqual(json.loads((directory / "last-message.json").read_text(encoding="utf-8")), answer)
        self.assertEqual(len(self.children), len(cases))  # reported, never asked again
        # A closed schema refuses a field it does not name; an open one lets it through.
        closed = self.answer_schema({**self.ANSWER_SCHEMA, "additionalProperties": False}, "closed.json")
        extra = {"DELEGATOR_TEST_ANSWER": json.dumps({**self.ANSWER, "score": 7})}
        code, meta, _ = self.invoke(extra=["--answer-schema", str(closed)], name="closed", env=extra)
        self.assertEqual((code, meta["review_parse_error"]), (1, "ValueError: answer has a field the schema does not allow: score"))
        code, meta, _ = self.invoke(extra=["--answer-schema", str(schema)], name="open", env=extra)
        self.assertEqual(code, 0, meta)

    def test_answer_schema_is_refused_before_any_call_outside_a_standalone_run_or_when_unusable(self):
        repo, base = self.repository()
        (repo / "a.txt").write_text("after\n", encoding="utf-8")
        schema = self.answer_schema()
        for name, extra in (("working", ["--repo", str(repo), "--working-tree"]),
                            ("committed", ["--repo", str(repo), "--base", base]),
                            ("grounded", ["--repo", str(repo), "--head", base])):
            with self.subTest(mode=name):
                code, meta, _ = self.invoke(extra=[*extra, "--answer-schema", str(schema)], name=name)
                self.assertEqual((code, meta["status"]), (1, "error"))
                self.assertIn("--answer-schema is for a standalone run", meta["error"])
                self.assertFalse(meta["agy_start_attempted"])
        bad = self.root / "bad.json"
        for name, content, message in (("syntax", "{not json", "not valid JSON"),
                                       ("array", '{"type": "array", "items": {"type": "string"}}', '"type": "object"'),
                                       ("fieldless", '{"type": "object"}', 'named "properties"'),
                                       ("string", '"object"', '"type": "object"'),
                                       ("large", json.dumps({**self.ANSWER_SCHEMA, "description": "x" * core.MAX_SCHEMA_BYTES}), "at most 64 KiB")):
            with self.subTest(schema=name):
                bad.write_text(content, encoding="utf-8")
                code, meta, _ = self.invoke(extra=["--answer-schema", str(bad)], name=name)
                self.assertEqual((code, meta["status"]), (1, "error"))
                self.assertIn(message, meta["error"])
                self.assertEqual(self.summary["error"], meta["error"])
                self.assertFalse(meta["agy_start_attempted"])
        code, meta, _ = self.invoke(extra=["--answer-schema", str(self.root / "absent.json")], name="absent")
        self.assertIn("Answer schema cannot be read", meta["error"])
        self.assertEqual(self.children, [])
        # A dry run checks the schema and the rest of the setup without a model call.
        code, meta, directory = self.invoke(extra=["--answer-schema", str(schema), "--dry-run"], name="dry")
        self.assertEqual((code, meta["status"]), (0, "dry_run"))
        self.assertEqual(json.loads((directory / "schema.json").read_text(encoding="utf-8")), self.ANSWER_SCHEMA)
        self.assertEqual(self.children, [])

    def test_answer_validation_covers_the_keywords_it_names_and_ignores_the_rest(self):
        check = core.validate_answer
        self.assertEqual(check({"n": 1, "x": 1.5, "z": None}, {"type": "object", "properties": {
            "n": {"type": "integer"}, "x": {"type": "number"}, "z": {"type": ["string", "null"]}}}), {"n": 1, "x": 1.5, "z": None})
        for value, schema, message in ((True, {"type": "integer"}, "answer is not of type integer"),
                                       (1.5, {"type": "integer"}, "answer is not of type integer"),
                                       (True, {"type": "number"}, "answer is not of type number"),
                                       (True, {"enum": [1, "yes"]}, "answer is not one of the listed values"),
                                       ([], {"type": "array", "minItems": 1}, "answer breaks minItems 1"),
                                       ({"a": {"b": [1, "2"]}}, {"properties": {"a": {"properties": {"b": {"items": {"type": "integer"}}}}}},
                                        "answer.a.b[1] is not of type integer")):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, re.escape(message)):
                check(value, schema)
        # Keywords outside that list are the CLI's to enforce; they are not an error here.
        self.assertEqual(check("abc", {"type": "string", "pattern": "^x", "maxLength": 1, "format": "date"}), "abc")
        self.assertEqual(check({"a": 1}, {"type": "object", "properties": {"a": True}, "anyOf": [{"required": ["b"]}]}), {"a": 1})

    def test_start_up_error_is_named_in_the_summary_and_restarted_exactly_once(self):
        code, meta, directory = self.invoke("startup_error")
        self.assertEqual(code, 1)
        self.assertEqual((meta["status"], meta["complete"]), ("incomplete", False))
        # agy's own words reach the summary a caller reads, not only the metadata and the stderr log.
        self.assertTrue(self.summary["error"].startswith("agy: invalid model selection"), self.summary)
        self.assertEqual(self.summary["error"], meta["error"])
        self.assertEqual(self.summary["first_attempt_error"], meta["error"])
        self.assertEqual((meta["start_attempts"], self.summary["start_attempts"]), (2, 2))
        self.assertEqual(len(self.children), 2)  # one restart, then the failure is reported as it is
        self.assertEqual(self.commands[0], self.commands[1])
        self.assertTrue(meta["failed_before_turn"])
        self.assertEqual(meta["first_attempt_exit_code"], 1)
        # Both attempts' output is kept.
        for name in ("first-attempt-stream.jsonl", "first-attempt-stderr.log", "stream.jsonl", "stderr.log"):
            self.assertIn("invalid model selection", (directory / name).read_text(encoding="utf-8"))
        self.assertNotIn("conversation_cleanup", meta)  # no conversation was ever saved
        self.assertEqual(json.loads((directory / "result.json").read_text())["status"], "incomplete")

    def test_start_up_error_followed_by_a_good_start_completes(self):
        counter = self.root / "failures"
        counter.write_text("1", encoding="ascii")
        code, meta, directory = self.invoke("startup_error", env={"DELEGATOR_TEST_START_FAILURES": str(counter)})
        self.assertEqual(code, 0, meta)
        self.assertTrue(meta["complete"])
        self.assertEqual(meta["start_attempts"], 2)
        self.assertEqual(len(self.children), 2)
        self.assertTrue(meta["first_attempt_error"].startswith("agy: invalid model selection"))
        self.assertIsNone(self.summary["error"])
        self.assertEqual(self.summary["first_attempt_error"], meta["first_attempt_error"])
        self.assertFalse(meta["failed_before_turn"])
        self.assertIn("invalid model selection", (directory / "first-attempt-stream.jsonl").read_text(encoding="utf-8"))
        self.assertNotIn("invalid model selection", (directory / "stream.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(meta["conversation_cleanup"], "deleted")
        self.assertEqual(json.loads((directory / "result.json").read_text())["review"]["summary"], "Offline fixture")
        # Two failed starts are not hidden by a third try.
        counter.write_text("2", encoding="ascii")
        code, meta, _ = self.invoke("startup_error", env={"DELEGATOR_TEST_START_FAILURES": str(counter)}, name="twice")
        self.assertEqual((code, meta["start_attempts"]), (1, 2))
        self.assertEqual(counter.read_text(encoding="ascii"), "0")
        self.assertEqual(len(self.children), 4)

    def test_only_a_start_that_proves_nothing_reached_the_model_is_restarted(self):
        # A turn, any token, a saved conversation, a missing result or a timeout: each may have spent
        # model allowance, so each is reported after a single attempt.
        modes = ("failed", "startup_error_after_tokens", "startup_error_with_conversation", "startup_error_after_a_turn",
                 "startup_error_after_init", "dies_without_result", "zero_usage", "missing_turn", "malformed", "nonzero",
                 "print_timeout")
        for mode in modes:
            with self.subTest(mode=mode):
                code, meta, directory = self.invoke(mode, name=mode)
                self.assertEqual(code, 1)
                self.assertEqual(meta["start_attempts"], 1)
                self.assertFalse(meta["failed_before_turn"])
                self.assertNotIn("first_attempt_error", meta)
                self.assertFalse((directory / "first-attempt-stream.jsonl").exists())
        code, meta, _ = self.invoke("timeout", ["--timeout-seconds", "1"], name="timeout")
        self.assertEqual((meta["status"], meta["start_attempts"]), ("timeout", 1))
        self.assertEqual(len(self.children), len(modes) + 1)
        self.assertEqual(self.invoke(name="fine")[1]["start_attempts"], 1)

    def test_what_agy_said_went_wrong_reaches_the_summary(self):
        for mode, expected in (("failed", "agy: fixture failure"), ("print_timeout", "agy: fixture failure"),
                               ("startup_error_after_tokens", "agy: invalid model selection"),
                               # No result event at all: the last error line on stderr, not the advice after it.
                               ("dies_without_result", "agy: fixture crash before any event")):
            with self.subTest(mode=mode):
                self.invoke(mode, name=mode)
                self.assertTrue(self.summary["error"].startswith(expected), self.summary["error"])
        # A failure agy did not describe still has no invented reason, and a good run has none.
        for mode in ("partial", "unexpected", "success"):
            with self.subTest(mode=mode):
                self.invoke(mode, name=mode)
                self.assertIsNone(self.summary["error"])

    def test_reviewer_agent_definition_grants_only_reading(self):
        definition = runner.AGENT_DEFINITION.format(name="fixture-name", tools=", ".join(runner.ALLOWED_TOOLS))
        front = definition.split("---", 2)[1].strip().splitlines()
        self.assertIn("name: fixture-name", front)
        # `finish` carries the structured answer; every other tool is one the reviewer must not have.
        self.assertIn("tools: [read_file, finish]", front)
        self.assertIn("excludeDefaultComponents: true", front)

    def test_restricted_agent_or_settings_failure_never_starts_a_model_call(self):
        for mode in ("agent_missing", "settings_rejected"):
            with self.subTest(mode=mode):
                code, meta, _ = self.invoke(mode, name=mode)
                self.assertEqual(code, 1)
                self.assertEqual(meta["status"], "error")
                self.assertIn("restricted reviewer agent", meta["error"])
                self.assertFalse(meta["agy_start_attempted"])
        self.assertEqual(self.children, [])

    def test_unexpected_tool_and_wrong_agent_are_named(self):
        # Only a reported error clears a disallowed call; an unfinished or unrecognized state does not.
        for mode, state in (("unexpected", "DONE"), ("dangling_tool", "ACTIVE"), ("unknown_state", "COMPLETED"),
                            ("ran_then_failed", "ERROR")):
            with self.subTest(mode=mode):
                _, meta, _ = self.invoke(mode, name=mode)
                self.assertIn({"unexpected_tool": "run_command", "state": state}, meta["event_errors"])
                self.assertEqual(meta["item_counts"].get("read_file"), 1)  # counted once despite ACTIVE then DONE
        # A stream with no init event names no agent at all, which must not pass.
        for mode in ("wrong_agent", "missing_init"):
            with self.subTest(mode=mode):
                _, meta, _ = self.invoke(mode, name=mode)
                self.assertIn({"unexpected_agent": None}, meta["event_errors"])
        _, meta, _ = self.invoke("wrong_model", name="model")
        self.assertIn({"unexpected_model": "claude-opus-5-5-high"}, meta["event_errors"])
        self.assertEqual(meta["model_resolved"], "gemini-4-neon-high")

    def test_each_run_uses_its_own_agent_name(self):
        names = [self.invoke(name=f"agent-{index}")[1]["agent_name"] for index in range(2)]
        self.assertEqual(len(set(names)), 2)
        self.assertEqual([command[command.index("--agent") + 1] for command in self.commands], names)

    def test_failed_read_is_recorded_without_failing_the_review(self):
        code, meta, _ = self.invoke("failed_read")
        self.assertEqual(code, 0, meta)
        self.assertEqual(meta["failed_tool_counts"], {"read_file": 1})

    def test_conversation_ids_come_from_event_bodies_and_never_look_like_options(self):
        # No init line: the ID is still found in step and result bodies, so the conversation is deleted.
        _, meta, _ = self.invoke("missing_init", name="nested")
        self.assertEqual(meta["conversation_ids"], ["offline-fixture-conversation"])
        self.assertEqual(meta["conversation_cleanup"], "deleted")
        _, meta, _ = self.invoke("option_like_id", name="option")
        self.assertNotIn("conversation_ids", meta)
        self.assertEqual(len(self.cleanups), 1)

    def test_conversation_is_not_deleted_while_agy_may_still_be_running(self):
        real_stop = core.stop_child
        def uncertain(child):
            if child.poll() is None:
                real_stop(child)
                raise core.ProcessCleanupError("fixture uncertainty")
        with patch.object(core, "stop_child", side_effect=uncertain):
            _, meta, _ = self.invoke("timeout", ["--timeout-seconds", "1"])
        self.assertEqual(meta["status"], "cleanup_failed")
        self.assertEqual(meta["conversation_cleanup"], "skipped: agy may still be running")
        self.assertEqual(self.cleanups, [])
        shutil.rmtree(meta["retained_temp_directory"])

    def test_refused_tool_attempt_is_recorded_without_failing_the_review(self):
        code, meta, _ = self.invoke("denied_tool")
        self.assertEqual(code, 0, meta)
        self.assertTrue(meta["complete"])
        self.assertEqual(meta["failed_tool_counts"], {"run_command": 1})
        self.assertEqual(meta["item_counts"], {"read_file": 1})

    def test_saved_conversation_is_deleted_kept_or_reported(self):
        log = self.root / "clean.log"
        code, meta, _ = self.invoke(env={"DELEGATOR_TEST_CLEAN_LOG": str(log)}, name="deleted")
        self.assertEqual((code, meta["conversation_cleanup"]), (0, "deleted"))
        self.assertEqual(meta["conversation_ids"], ["offline-fixture-conversation"])
        self.assertEqual(log.read_text(encoding="utf-8"), "offline-fixture-conversation\n")
        self.assertEqual(self.cleanups[0][1:], ["conversations", "clean", "--yes", "offline-fixture-conversation"])
        code, meta, _ = self.invoke(extra=["--keep-conversation"], name="kept")
        self.assertEqual((code, meta["conversation_cleanup"]), (0, "kept"))
        self.assertEqual(len(self.cleanups), 1)
        # Housekeeping failure is reported; it does not turn a valid review into a failed one.
        code, meta, _ = self.invoke("clean_fails", name="failed")
        self.assertEqual(code, 0, meta)
        self.assertTrue(meta["complete"])
        self.assertTrue(meta["conversation_cleanup"].startswith("failed: "))
        # A run that timed out still read source, so its conversation is deleted too.
        code, meta, _ = self.invoke("timeout", ["--timeout-seconds", "1"], name="timeout")
        self.assertEqual((meta["status"], meta["conversation_cleanup"]), ("timeout", "deleted"))
        code, meta, _ = self.invoke(extra=["--dry-run"], name="dry")
        self.assertNotIn("conversation_cleanup", meta)
        self.assertEqual(len(self.cleanups), 3)

    def test_cli_print_timeout_exit_is_a_timeout(self):
        code, meta, _ = self.invoke("print_timeout")
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "timeout")
        self.assertEqual(meta["exit_code"], runner.PRINT_TIMEOUT_EXIT)
        self.assertFalse(meta["complete"])

    def test_wrapper_guard_follows_the_cli_timeout_by_the_grace_period(self):
        waits = []
        real_popen = self.fake_popen
        def recording(command, **kwargs):
            child = real_popen(command, **kwargs)
            if command[1] == "--agent":
                real_wait = child.wait
                def wait(timeout=None):
                    waits.append(timeout)
                    return real_wait(timeout=timeout)
                child.wait = wait
            return child
        self.fake_popen = recording
        self.invoke(extra=["--timeout-seconds", "40"], grace=7)
        self.assertEqual(waits[0], 47)
        self.assertEqual(self.commands[0][self.commands[0].index("--print-timeout") + 1], "40s")

    def test_home_is_refused_only_when_the_evidence_lives_outside_it(self):
        outside = self.root / "home"
        outside.mkdir()
        with patch.object(runner.Path, "home", return_value=outside):
            code, meta, directory = self.invoke(name="outside")
        self.assertEqual(code, 0, meta)
        self.assertTrue(meta["home_read_denied"])
        deny = json.loads((directory / "settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
        self.assertIn(f"read_file({outside.resolve()})", deny)
        # A temporary directory under home (the Windows default) must stay readable.
        with patch.object(runner.Path, "home", return_value=Path(tempfile.gettempdir()).resolve()):
            code, meta, directory = self.invoke(name="inside")
        self.assertEqual(code, 0, meta)
        self.assertFalse(meta["home_read_denied"])
        deny = json.loads((directory / "settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
        self.assertEqual(deny, list(runner.DENY_RULES))

    def test_reviewer_gets_a_manifest_and_a_patch_beside_the_snapshot(self):
        repo, _ = self.repository()
        (repo / "a.txt").write_text("after\n", encoding="utf-8")
        (repo / "dir").mkdir()
        (repo / "dir" / "staged.txt").write_text("staged\n", encoding="utf-8")
        core.git(repo, "add", "dir/staged.txt")
        (repo / "untracked 测试.txt").write_text("untracked", encoding="utf-8")
        code, meta, directory = self.invoke("read_evidence", ["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 0, meta)
        seen = json.loads(json.loads((directory / "result.json").read_text(encoding="utf-8"))["review"]["summary"])
        self.assertEqual(seen["manifest"], ["a.txt", "dir/staged.txt", "untracked 测试.txt"])
        self.assertEqual(meta["manifest_paths"], 3)
        # The reviewer's patch is not the run-directory copy, which may sit under a refused path.
        self.assertTrue(seen["patch_beside_manifest"])
        self.assertEqual(seen["patch_bytes"], (directory / "diff.patch").stat().st_size)

    def test_more_than_eight_findings(self):
        code, meta, directory = self.invoke("many_findings")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads((directory / "result.json").read_text())["review"]["findings"]), 12)

    def test_timeout_reaps_child(self):
        code, meta, _ = self.invoke("timeout", ["--timeout-seconds", "1"])
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "timeout")
        self.assertIsNotNone(self.children[0].poll())

    def test_preflight_and_dry_run(self):
        self.authenticated = False
        code, meta, _ = self.invoke()
        self.assertEqual(code, 1)
        self.assertFalse(meta["agy_start_attempted"])
        self.assertIn("listed no models", meta["error"])
        code, meta, _ = self.invoke(extra=["--dry-run"], name="dry")
        self.assertEqual(code, 0)
        self.assertEqual(meta["status"], "dry_run")
        self.assertFalse(meta["authenticated"])
        self.assertIsNone(meta["model_resolved"])
        # A signed-out dry run cannot list models, and still refuses a non-Gemini request.
        code, meta, _ = self.invoke(extra=["--dry-run", "--model", "claude-opus-5-5"], name="dry-claude")
        self.assertEqual(code, 1)
        self.assertIn("Only single Gemini models", meta["error"])
        self.assertFalse(meta["complete"])
        self.assertEqual(self.children, [])

    def test_existing_run_directory_is_not_overwritten(self):
        self.invoke()
        with self.assertRaisesRegex(ValueError, "new or empty"):
            self.invoke()
        self.assertEqual(len(self.children), 1)
        self.assertEqual(self.status(self.root / "run"), "complete")

    def test_model_selection(self):
        cases = (([], "gemini-4-neon-high"),                                   # wrapper default family and effort
                 (["--effort", "medium"], "gemini-4-neon-medium"),
                 (["--model", "gemini-4-hydrogen", "--effort", "low"], "gemini-4-hydrogen-low"),
                 (["--model", "gemini-4-carbon"], "gemini-4-carbon-high"),
                 (["--model", "gemini-4-neon-medium"], "gemini-4-neon-medium"),  # exact listed ID
                 (["--model", "gemini-4-neon-medium", "--effort", "medium"], "gemini-4-neon-medium"))
        # If the CLI ever lists a bare family beside its effort variants, the effort still selects a variant.
        both = ["gemini-4-neon", "gemini-4-neon-medium", "gemini-4-neon-high"]
        self.assertEqual(runner.resolve_model("gemini-4-neon", "medium", both), "gemini-4-neon-medium")
        self.assertEqual(runner.resolve_model("gemini-4-neon", None, both), "gemini-4-neon-high")
        self.assertEqual(runner.resolve_model("gemini-4-neon", None, ["gemini-4-neon"]), "gemini-4-neon")
        for index, (extra, expected) in enumerate(cases):
            with self.subTest(extra=extra):
                code, meta, _ = self.invoke(extra=extra, name=f"model-{index}")
                self.assertEqual(code, 0, meta)
                self.assertEqual(meta["model_resolved"], expected)
                self.assertEqual(meta["model_reported"], expected)
                command = self.commands[-1]
                self.assertEqual(command[command.index("--model") + 1], expected)
                self.assertNotIn("--effort", command)
        self.assertEqual(len(self.children), len(cases))

    def test_unavailable_conflicting_and_non_gemini_models_are_refused_before_a_call(self):
        cases = ((["--model", "gemini-4-carbon", "--effort", "xhigh"], "not offered"),   # never substituted
                 (["--model", "gemini-9-future"], "not offered"),
                 (["--model", "gemini-4-neon-medium", "--effort", "high"], "conflicts"),
                 (["--model", "claude-opus-5-5-high"], "Only single Gemini models"),
                 (["--model", "claude-opus-5-5"], "Only single Gemini models"),
                 (["--model", "gemini-pro-orchestrator"], "Only single Gemini models"),
                 (["--model", "Gemini-Pro-Orchestrator"], "Only single Gemini models"),
                 (["--model", "gemini-4-carbon-xhigh"], "Model gemini-4-carbon-xhigh is not offered"))
        for index, (extra, message) in enumerate(cases):
            with self.subTest(extra=extra):
                code, meta, _ = self.invoke(extra=extra, name=f"refused-{index}")
                self.assertEqual(code, 1)
                self.assertIn(message, meta["error"])
                self.assertFalse(meta["agy_start_attempted"])
        self.assertIn("gemini-4-carbon-high", self.invoke(extra=["--model", "gemini-4-carbon", "--effort", "xhigh"], name="list")[1]["error"])
        self.assertNotIn("claude", self.invoke(extra=["--model", "gemini-9-future"], name="list-2")[1]["error"])
        self.assertEqual(self.children, [])

    def test_committed_exact_range_cleanup(self):
        repo, base = self.repository()
        (repo / "a.txt").write_text("after\n", encoding="utf-8")
        core.git(repo, "commit", "-am", "head")
        head = core.revision(repo, "HEAD")
        (repo / "a.txt").write_text("unrelated dirty content\n", encoding="utf-8")
        before = core.git(repo, "status", "--porcelain")
        code, meta, directory = self.invoke(extra=["--repo", str(repo), "--base", base, "--head", head])
        self.assertEqual(code, 0, meta)
        self.assertEqual(meta["base"], base)
        self.assertEqual(meta["head"], head)
        self.assertNotIn(b"unrelated", (directory / "diff.patch").read_bytes())
        self.assertEqual(before, core.git(repo, "status", "--porcelain"))
        self.assertFalse(Path(meta["snapshot"]).exists())
        self.assertEqual(core.git(repo, "worktree", "list", "--porcelain").count(b"worktree "), 1)

    def test_working_tree_unicode_binary_and_untracked(self):
        repo, _ = self.repository()
        (repo / "a.txt").write_text("after\n", encoding="utf-8")
        (repo / "new staged.txt").write_bytes(b"\x00\xff\x00")
        core.git(repo, "add", "new staged.txt")
        (repo / "untracked 测试.txt").write_text("untracked", encoding="utf-8")
        before = core.git(repo, "status", "--porcelain")
        code, meta, _ = self.invoke(extra=["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 0, meta)
        self.assertTrue(meta["source_unchanged"])
        self.assertEqual(before, core.git(repo, "status", "--porcelain"))

    def test_deleted_staged_addition_fails_before_call(self):
        repo, _ = self.repository()
        added = repo / "added.txt"
        added.write_text("staged", encoding="utf-8")
        core.git(repo, "add", "added.txt")
        added.unlink()
        code, meta, _ = self.invoke(extra=["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 1)
        self.assertFalse(meta["agy_start_attempted"])
        self.assertIn("staged addition", meta["error"])

    def test_staged_deletion_with_untracked_replacement(self):
        repo, _ = self.repository()
        core.git(repo, "rm", "a.txt")
        (repo / "a.txt").write_text("replacement", encoding="utf-8")
        before = core.git(repo, "status", "--porcelain")
        code, meta, _ = self.invoke(extra=["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 0, meta)
        self.assertIn("a.txt", meta["untracked_files"])
        self.assertEqual(before, core.git(repo, "status", "--porcelain"))

    def test_run_inside_repo_refused(self):
        repo, base = self.repository()
        with self.assertRaisesRegex(ValueError, "outside"):
            self.invoke(extra=["--repo", str(repo), "--base", base], name="repo/run")
        self.assertFalse((repo / "run").exists())

    def test_log_failure_does_not_start(self):
        real_open = Path.open
        def guarded_open(path, *args, **kwargs):
            if path.name == "stream.jsonl":
                raise OSError("fixture log failure")
            return real_open(path, *args, **kwargs)
        with patch.object(Path, "open", guarded_open):
            code, meta, _ = self.invoke()
        self.assertEqual(code, 1)
        self.assertFalse(meta["agy_start_attempted"])
        self.assertEqual(self.children, [])

    def test_uncertain_process_cleanup_retains_temp(self):
        real_stop = core.stop_child
        def uncertain(child):
            if child.poll() is None:
                real_stop(child)
                raise core.ProcessCleanupError("fixture uncertainty")
        with patch.object(core, "stop_child", side_effect=uncertain):
            code, meta, _ = self.invoke("timeout", ["--timeout-seconds", "1"])
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "cleanup_failed")
        retained = Path(meta["retained_temp_directory"])
        self.assertTrue(retained.exists())
        shutil.rmtree(retained)

    def test_skill_flat_frontmatter_and_metadata(self):
        # This skill deliberately uses two plain scalar YAML fields only.
        content = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        front = content.split("---", 2)[1].strip().splitlines()
        self.assertEqual(len(front), 2)
        self.assertEqual(front[0], "name: gemini-delegator")
        self.assertTrue(front[1].startswith("description: "))
        description = front[1].removeprefix("description: ")
        self.assertLessEqual(len(description), 1024)
        self.assertNotIn(": ", description)
        self.assertNotIn(" #", description)
        self.assertIsNone(re.search(r"[<>\[\]{}]", description))
        self.assertNotIn("[TODO:", content)
        metadata = (ROOT / "agents" / "openai.yaml").read_text(encoding="utf-8")
        self.assertIn("$gemini-delegator", metadata)

    def test_no_changes_no_call(self):
        repo, base = self.repository()
        code, meta, _ = self.invoke(extra=["--repo", str(repo), "--base", base])
        self.assertEqual(code, 0)
        self.assertEqual(meta["status"], "no_changes")
        self.assertFalse(meta["agy_start_attempted"])
        self.assertEqual(self.children, [])

    def test_source_drift_invalidates_result(self):
        repo, _ = self.repository()
        (repo / "a.txt").write_text("uncommitted", encoding="utf-8")
        with patch.dict(os.environ, {"DELEGATOR_TEST_SOURCE": str(repo / "a.txt")}):
            code, meta, _ = self.invoke("source_changed", ["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "source_changed")
        self.assertFalse(meta["complete"])

    def test_cleanup_failure_nonzero(self):
        with patch.object(core.shutil, "rmtree", side_effect=OSError("fixture cleanup failure")):
            code, meta, _ = self.invoke(extra=["--dry-run"])
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "cleanup_failed")
        shutil.rmtree(meta["retained_temp_directory"])

    def test_repository_location_validation(self):
        value = {"complete": True, "summary": "", "limitations": [], "findings": [
            {"priority": "P2", "file": "", "line": 0, "title": "plan", "body": "text"}]}
        core.validate_review(value)
        # The diff-mode prompt asks for this shape for plan or objective findings.
        core.validate_review(value, repository=True)
        for name, line in (("", 1), ("a.txt", 0)):
            value["findings"][0].update(file=name, line=line)
            with self.subTest(file=name, line=line), self.assertRaises(ValueError):
                core.validate_review(value, repository=True)

    def test_unlocated_finding_does_not_discard_a_diff_review(self):
        repo, base = self.repository()
        (repo / "a.txt").write_text("after\n", encoding="utf-8")
        core.git(repo, "commit", "-am", "head")
        modes = (("committed", ["--base", base]), ("working", ["--working-tree"]))
        (repo / "a.txt").write_text("dirty\n", encoding="utf-8")
        for name, extra in modes:
            with self.subTest(mode=name):
                code, meta, directory = self.invoke("document_finding", ["--repo", str(repo), *extra], name=name)
                self.assertEqual(code, 0, meta)
                self.assertNotIn("review_parse_error", meta)
                review = json.loads((directory / "result.json").read_text(encoding="utf-8"))["review"]
                self.assertEqual([(item["file"], item["line"]) for item in review["findings"]], [("", 0), ("a.txt", 1)])
        prompt_copy = self.root / "prompt-copy.txt"
        self.invoke(extra=["--repo", str(repo), "--working-tree"], name="prompt", env={"DELEGATOR_TEST_PROMPT_COPY": str(prompt_copy)})
        self.assertIn("for a finding with no code location", prompt_copy.read_text(encoding="utf-8"))

    def test_unencodable_model_text_is_published(self):
        code, meta, directory = self.invoke("surrogate")
        self.assertEqual(code, 0, meta)
        self.assertEqual(self.status(directory), "complete")
        result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["review"]["summary"], "looks fine \ud83d")
        self.assertEqual([path.name for path in directory.iterdir() if path.name.endswith(".tmp")], [])

    def test_unencodable_metadata_cannot_escape_terminal_publication(self):
        meta = {"status": "complete", "complete": True, "agy_started": True, "agy_start_attempted": True}
        output = io.StringIO()
        failure = UnicodeEncodeError("utf-8", "\ud83d", 0, 1, "surrogates not allowed")
        with patch.object(core, "write_json", side_effect=failure), contextlib.redirect_stderr(output):
            core.publish_terminal(self.root, meta, {"complete": True}, "TEST_DELEGATION_")
        self.assertEqual(json.loads(output.getvalue().split("=", 1)[1])["status"], "artifact_error")

    def test_staged_submodule_in_working_tree_is_refused(self):
        repo, _ = self.repository()
        nested = repo / "vendor" / "lib"
        nested.mkdir(parents=True)
        core.git(nested, "init")
        core.git(nested, "config", "user.email", "offline@example.invalid")
        core.git(nested, "config", "user.name", "Offline Test")
        (nested / "lib.txt").write_text("nested content\n", encoding="utf-8")
        core.git(nested, "add", ".")
        core.git(nested, "commit", "-m", "nested")
        core.git(repo, "add", "vendor/lib")
        self.assertIn(b"160000 ", core.git(repo, "ls-files", "--stage"))
        code, meta, _ = self.invoke(extra=["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "error")
        self.assertIn("Submodules are not supported", meta["error"])
        self.assertFalse(meta["agy_start_attempted"])
        self.assertEqual(self.children, [])

    def test_inherited_git_location_variables_do_not_touch_another_index(self):
        repo, head = self.repository()
        (repo / "a.txt").write_text("changed\n", encoding="utf-8")
        (repo / "c.txt").write_text("tracked later\n", encoding="utf-8")
        before = core.git(repo, "status", "--porcelain")
        self.assertEqual(before, b" M a.txt\n?? c.txt\n")
        hostile = {"GIT_DIR": str(repo / ".git"), "GIT_WORK_TREE": str(repo), "GIT_INDEX_FILE": str(repo / ".git" / "index")}
        code, meta, directory = self.invoke("git_environment", ["--repo", str(repo), "--working-tree"], env=hostile)
        self.assertEqual(code, 0, meta)
        self.assertEqual(meta["head"], head)
        # Snapshot preparation stages into a private index; the inherited one must not be used instead.
        self.assertEqual(core.git(repo, "status", "--porcelain"), before)
        self.assertEqual(json.loads((directory / "result.json").read_text(encoding="utf-8"))["review"]["summary"], "")
        self.assertEqual(core.git(repo, "worktree", "list", "--porcelain").count(b"worktree "), 1)

    def test_failed_snapshot_checkout_cleans_up_without_a_call(self):
        repo, base = self.repository()
        (repo / "a.txt").write_text("after\n", encoding="utf-8")
        core.git(repo, "commit", "-am", "head")
        before = self.git_directory(repo)
        real_git = core.git
        def failing(target, *args, **kwargs):
            if "checkout-index" in args:
                real_git(target, *args, **kwargs)  # What a killed checkout leaves: a partial snapshot.
                raise RuntimeError("Git failed: simulated checkout timeout")
            return real_git(target, *args, **kwargs)
        with patch.object(core, "git", side_effect=failing):
            code, meta, _ = self.invoke(extra=["--repo", str(repo), "--base", base])
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "error", meta)
        self.assertIn("simulated checkout timeout", meta["error"])
        self.assertTrue(meta["cleanup_complete"])
        self.assertFalse(meta["agy_start_attempted"])
        self.assertFalse(Path(meta["run_directory"], "preflight.json").exists())
        # Nothing was registered in the source, so there is nothing to unregister.
        self.assertEqual(self.git_directory(repo), before)

    def test_source_git_directory_is_never_written(self):
        repo, base = self.repository()
        core.git(repo, "config", "core.splitIndex", "true")
        core.git(repo, "update-index", "--split-index")
        (repo / "a.txt").write_text("after\n", encoding="utf-8")
        core.git(repo, "commit", "-am", "head")
        (repo / "a.txt").write_text("unstaged\n", encoding="utf-8")
        (repo / "staged.bin").write_bytes(b"\x00\xff\x00")
        core.git(repo, "add", "staged.bin")
        (repo / "staged.bin").write_bytes(b"\x00\xff\x00 edited after staging")
        (repo / "untracked.txt").write_text("untracked\n", encoding="utf-8")
        before = self.git_directory(repo)
        for name, extra in (("working", ["--working-tree"]), ("committed", ["--base", base]), ("grounded", ["--head", "HEAD"])):
            with self.subTest(mode=name):
                code, meta, _ = self.invoke(extra=["--repo", str(repo), *extra], name=name)
                self.assertEqual(code, 0, meta)
                # No object, index, lock, or worktree registration: the directory is byte-identical.
                self.assertEqual(self.git_directory(repo), before)
                self.assertFalse(Path(meta["snapshot"]).exists())

    def test_working_tree_patch_and_snapshot_hold_the_state_on_disk(self):
        repo, head = self.repository()
        (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
        (repo / "a.txt").write_text("unstaged edit\n", encoding="utf-8")
        (repo / "staged.txt").write_text("staged\n", encoding="utf-8")
        core.git(repo, "add", "staged.txt")
        (repo / "staged.txt").write_text("staged, then edited\n", encoding="utf-8")
        (repo / "forced.log").write_text("ignored but force-added\n", encoding="utf-8")
        core.git(repo, "add", "-f", "forced.log")
        (repo / "ignored.log").write_text("ignored\n", encoding="utf-8")
        (repo / "tool.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (repo / "tool.sh").chmod(0o755)
        code, meta, directory = self.invoke("list_snapshot", ["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 0, meta)
        seen = json.loads(json.loads((directory / "result.json").read_text(encoding="utf-8"))["review"]["summary"])
        self.assertEqual(seen["files"], {".gitignore": "*.log\n", "a.txt": "unstaged edit\n", "forced.log": "ignored but force-added\n",
                                         "staged.txt": "staged, then edited\n", "tool.sh": "#!/bin/sh\n"})
        if os.name != "nt":
            self.assertEqual(seen["executable"], ["tool.sh"])
        self.assertEqual(sorted(meta["untracked_files"]), [".gitignore", "tool.sh"])
        self.assertEqual(meta["base"], head)
        # The patch is the whole change, untracked files included as additions.
        patch_text = (directory / "diff.patch").read_bytes()
        for name in (b"a.txt", b"staged.txt", b"forced.log", b"tool.sh", b".gitignore"):
            self.assertIn(b"+++ b/" + name, patch_text)
        self.assertNotIn(b"ignored.log", patch_text)
        self.assertEqual(meta["diff_sha256"], core.digest(patch_text))
        # Applied to the base commit, the patch reproduces what the reviewer saw.
        replay = self.root / "replay"
        core.git(repo, "worktree", "add", "--detach", str(replay), head)
        core.git(replay, "apply", "--binary", "-", data=patch_text)
        self.assertEqual({path.name: path.read_text(encoding="utf-8") for path in replay.iterdir() if path.is_file() and path.name != ".git"},
                         seen["files"])

    def test_snapshot_is_a_plain_directory_without_git_metadata(self):
        repo, _ = self.repository()
        (repo / "a.txt").write_text("working\n", encoding="utf-8")
        code, meta, directory = self.invoke("list_snapshot", ["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 0, meta)
        seen = json.loads(json.loads((directory / "result.json").read_text(encoding="utf-8"))["review"]["summary"])
        # The reviewer has no shell, so nothing in the snapshot points back at the source repository.
        self.assertFalse(seen["git"])
        self.assertEqual(seen["files"], {"a.txt": "working\n"})

    def test_untracked_symlink_and_nested_repository_are_refused(self):
        repo, _ = self.repository()
        target = self.root / "outside.txt"
        target.write_text("outside the repository", encoding="utf-8")
        try:
            (repo / "link").symlink_to(target)
        except OSError:
            self.skipTest("Symlinks are unavailable")
        code, meta, _ = self.invoke(extra=["--repo", str(repo), "--working-tree"], name="link")
        self.assertEqual(code, 1)
        self.assertIn("Unsupported untracked path: link", meta["error"])
        (repo / "link").unlink()
        (repo / "nested").mkdir()
        core.git(repo / "nested", "init")
        (repo / "nested" / "inner.txt").write_text("inner", encoding="utf-8")
        code, meta, _ = self.invoke(extra=["--repo", str(repo), "--working-tree"], name="nested")
        self.assertEqual(code, 1)
        self.assertIn("Unsupported untracked path", meta["error"])
        self.assertEqual(self.children, [])

    def test_source_drift_while_preparing_never_starts_a_call(self):
        repo, _ = self.repository()
        (repo / "a.txt").write_text("first\n", encoding="utf-8")
        real_git = core.git
        def drifting(target, *args, **kwargs):
            output = real_git(target, *args, **kwargs)
            if "checkout-index" in args:
                (repo / "a.txt").write_text("edited while the snapshot was written\n", encoding="utf-8")
            return output
        with patch.object(core, "git", side_effect=drifting):
            code, meta, _ = self.invoke(extra=["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 1)
        self.assertIn("Source changed while preparing", meta["error"])
        self.assertFalse(meta["agy_start_attempted"])
        self.assertFalse(meta["source_unchanged"])
        self.assertEqual(self.children, [])

    def test_snapshot_that_differs_from_the_frozen_tree_never_starts_a_call(self):
        repo, _ = self.repository()
        (repo / "a.txt").write_text("first\n", encoding="utf-8")
        real_git = core.git
        def corrupting(target, *args, **kwargs):
            output = real_git(target, *args, **kwargs)
            if "checkout-index" in args:
                prefix = next(value for value in args if value.startswith("--prefix="))
                Path(prefix.split("=", 1)[1], "a.txt").write_text("not what was frozen\n", encoding="utf-8")
            return output
        with patch.object(core, "git", side_effect=corrupting):
            code, meta, _ = self.invoke(extra=["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 1)
        self.assertIn("Snapshot differs from the frozen source", meta["error"])
        self.assertFalse(meta["agy_start_attempted"])

    def test_same_size_edit_in_the_second_the_index_was_written_is_reviewed(self):
        repo, _ = self.repository()
        index = (repo / ".git" / "index").stat()
        # Same size and, to Git's one-second cached stat, the same time as the committed file.
        (repo / "a.txt").write_text("AFTER.\n", encoding="utf-8")
        os.utime(repo / "a.txt", ns=(index.st_atime_ns, index.st_mtime_ns))
        self.assertEqual(core.git(repo, "status", "--porcelain"), b" M a.txt\n")
        time.sleep(1.1)  # The private copy of the index is made in a later second.
        code, meta, directory = self.invoke(extra=["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 0, meta)
        self.assertIn(b"+AFTER.", (directory / "diff.patch").read_bytes())

    def test_head_moving_under_an_unchanged_tree_is_source_drift(self):
        repo, head = self.repository()
        (repo / "a.txt").write_text("uncommitted", encoding="utf-8")
        with patch.dict(os.environ, {"DELEGATOR_TEST_COMMIT": str(repo)}):
            code, meta, _ = self.invoke("source_committed", ["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "source_changed")
        self.assertEqual(meta["head"], head)
        self.assertNotEqual(core.revision(repo, "HEAD"), head)

    def test_git_timeout_is_bounded_and_applied(self):
        self.addCleanup(setattr, core, "GIT_TIMEOUT", core.GIT_TIMEOUT)
        for index, value in enumerate(("4", "601")):
            code, meta, _ = self.invoke(extra=["--git-timeout-seconds", value], name=f"git-timeout-{index}")
            self.assertEqual(code, 1)
            self.assertFalse(meta["agy_start_attempted"])
            self.assertIn("Git timeout", meta["error"])
        self.assertEqual(self.invoke(extra=["--git-timeout-seconds", "300", "--dry-run"], name="git-timeout-ok")[0], 0)
        self.assertEqual(core.GIT_TIMEOUT, 300)

    def test_git_diff_prefix_overrides(self):
        repo, _ = self.repository()
        (repo / "a.txt").write_text("changed\n", encoding="utf-8")
        for index, (key, setting) in enumerate((("diff.noprefix", "true"), ("diff.srcPrefix", "old/"), ("diff.dstPrefix", "new/"))):
            core.git(repo, "config", key, setting)
            code, meta, directory = self.invoke(extra=["--repo", str(repo), "--working-tree"], name=f"prefix-{index}")
            self.assertEqual(code, 0, meta)
            self.assertIn(b"--- a/a.txt", (directory / "diff.patch").read_bytes())
            self.assertIn(b"+++ b/a.txt", (directory / "diff.patch").read_bytes())
            self.assertTrue(meta["source_unchanged"])

    def test_noncanonical_temp_path(self):
        repo, _ = self.repository()
        (repo / "untracked.txt").write_text("new\n", encoding="utf-8")
        real_mkdtemp = tempfile.mkdtemp
        def alias(*args, **kwargs):
            actual = Path(real_mkdtemp(*args, **kwargs))
            return str(actual / ".." / actual.name)
        with patch.object(core.tempfile, "mkdtemp", side_effect=alias):
            code, meta, _ = self.invoke(extra=["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 0, meta)
        self.assertNotIn("..", Path(meta["snapshot"]).parts)
        self.assertFalse(Path(meta["snapshot"]).exists())

    def test_rooted_finding_paths_rejected_on_every_platform(self):
        value = {"complete": True, "summary": "", "limitations": [], "findings": [
            {"priority": "P2", "file": "src/a.py", "line": 1, "title": "fixture", "body": "text"}]}
        core.validate_review(value, repository=True)
        for name in ("/outside.py", "\\outside.py", "C:\\outside.py", "C:outside.py",
                     "\\\\server\\share\\a.py", "../a.py", "..\\a.py"):
            value["findings"][0]["file"] = name
            with self.subTest(path=name), self.assertRaises(ValueError):
                core.validate_review(value, repository=True)

    def test_truncated_timeout_keeps_status_and_partial_review(self):
        code, meta, directory = self.invoke("timeout_partial", ["--timeout-seconds", "1"])
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "timeout")
        self.assertTrue(meta["event_errors"])
        result = json.loads((directory / "result.json").read_text())
        self.assertFalse(result["complete"])
        self.assertEqual(result["review"]["summary"], "Partial evidence")

    def test_null_item_is_recorded_without_discarding_review(self):
        code, meta, directory = self.invoke("null_item")
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "incomplete")
        self.assertTrue(meta["event_errors"])
        self.assertIsNotNone(json.loads((directory / "result.json").read_text())["review"])

    def test_atomic_write_retries_transient_reader_lock(self):
        destination = self.root / "locked.json"
        destination.write_text("{}", encoding="utf-8")
        real_replace = os.replace
        attempts = []
        def locked(source, target):
            attempts.append(target)
            if len(attempts) < 3:
                raise PermissionError("reader lock")
            return real_replace(source, target)
        with patch.object(core.os, "replace", side_effect=locked), patch.object(core.time, "sleep"):
            core.write_json(destination, {"finished": True})
        self.assertEqual(len(attempts), 3)
        self.assertEqual(json.loads(destination.read_text()), {"finished": True})

    def test_terminal_write_failures_attempt_other_artifacts(self):
        real_write = core.write_json
        for target in ("result.json", "status.json"):
            def locked(path, value):
                if path.name == target and (target != "status.json" or value["status"] in ("complete", "artifact_error")):
                    raise PermissionError("permanent terminal lock")
                return real_write(path, value)
            with patch.object(core, "write_json", side_effect=locked):
                code, meta, directory = self.invoke(name="locked-" + target)
            self.assertEqual(code, 1)
            self.assertEqual(meta["status"], "artifact_error")
            self.assertTrue(meta["agy_started"])
            self.assertFalse(meta["complete"])
            self.assertIn(target, meta["artifact_errors"])
            self.assertIn("GEMINI_DELEGATION_METADATA=", self.stderr)
            if target == "result.json":
                self.assertEqual(json.loads((directory / "status.json").read_text())["status"], "artifact_error")
                self.assertFalse((directory / "result.json").exists())
            else:
                result = json.loads((directory / "result.json").read_text())
                self.assertEqual((result["status"], result["complete"]), ("artifact_error", False))

    def test_result_is_the_single_authoritative_terminal_record(self):
        code, meta, directory = self.invoke()
        result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        self.assertEqual((result["status"], result["complete"]), ("complete", True))
        self.assertEqual(set(result), {"status", "complete", "review"})
        for mode, status in (("partial", "incomplete"), ("timeout", "timeout")):
            _, _, directory = self.invoke(mode, ["--timeout-seconds", "1"], name=mode)
            result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
            self.assertEqual((result["status"], result["complete"]), (status, False))
        _, _, directory = self.invoke(extra=["--dry-run"], name="dry")
        self.assertEqual(json.loads((directory / "result.json").read_text())["status"], "dry_run")

    def test_result_is_written_last_and_never_replaced(self):
        real_write, order = core.write_json, []
        def recording(path, value):
            if path.name in ("metadata.json", "status.json", "result.json") and value.get("status") not in ("preflight", "starting", "running"):
                order.append((path.name, value["status"]))
            return real_write(path, value)
        with patch.object(core, "write_json", side_effect=recording):
            self.invoke()
        self.assertEqual(order, [("metadata.json", "complete"), ("status.json", "complete"), ("result.json", "complete")])
        # A failure before result.json is already in it; the second pass repairs the others and leaves it alone.
        order.clear()
        def failing_once(path, value):
            if path.name == "metadata.json" and not any(name == "metadata.json" for name, _ in order):
                order.append((path.name, "failed"))
                raise PermissionError("transient lock")
            return recording(path, value)
        with patch.object(core, "write_json", side_effect=failing_once):
            code, meta, directory = self.invoke(name="second-pass")
        self.assertEqual(code, 1)
        self.assertEqual(order, [("metadata.json", "failed"), ("status.json", "artifact_error"), ("result.json", "artifact_error"),
                                 ("metadata.json", "artifact_error"), ("status.json", "artifact_error")])
        self.assertFalse(json.loads((directory / "result.json").read_text())["complete"])
        self.assertEqual(meta["status"], "artifact_error")

    def test_vendored_core_matches_sibling_skills(self):
        own = (ROOT / "scripts" / "delegator_core.py").read_bytes()
        siblings = [path for path in ROOT.parent.glob("*/scripts/delegator_core.py") if path.parent.parent != ROOT]
        if not siblings:
            self.skipTest("Installed on its own: no sibling copy to compare")
        for path in siblings:
            with self.subTest(sibling=path.parent.parent.name):
                self.assertEqual(path.read_bytes(), own, f"{path} differs; copy one over the other")

    def test_total_terminal_storage_failure_emits_fallback(self):
        meta = {"status": "complete", "complete": True, "agy_started": True, "agy_start_attempted": True}
        output = io.StringIO()
        with patch.object(core, "write_json", side_effect=OSError("disk full")) as writer, contextlib.redirect_stderr(output):
            core.publish_terminal(self.root, meta, {"complete": True}, "TEST_DELEGATION_")
        self.assertEqual(writer.call_count, 6)  # two passes over three artifacts
        recovered = json.loads(output.getvalue().split("=", 1)[1])
        self.assertEqual(recovered["status"], "artifact_error")
        self.assertTrue(recovered["agy_started"])
        self.assertFalse(recovered["complete"])
        self.assertEqual(len(recovered["artifact_errors"]), 3)


    def test_generated_run_directory_is_reported_and_kept(self):
        code, meta, directory = self.invoke(run_directory=False)
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertEqual(code, 0, meta)
        self.assertTrue(meta["run_directory_generated"])
        self.assertTrue(directory.name.startswith("gemini-delegator-run-"))
        self.assertTrue(directory.is_relative_to(Path(tempfile.gettempdir()).resolve()))
        self.assertIn("GEMINI_DELEGATION_RUN_DIRECTORY=" + str(directory), self.stderr)
        self.assertEqual(self.status(directory), "complete")

    def test_existing_empty_run_directory_is_accepted(self):
        (self.root / "empty").mkdir()
        code, meta, directory = self.invoke(name="empty")
        self.assertEqual(code, 0, meta)
        self.assertFalse(meta["run_directory_generated"])
        self.assertEqual((directory / ".run-claim").read_text(encoding="ascii"), str(os.getpid()))

    def test_symlinked_run_directory_refused(self):
        target = self.root / "target"
        target.mkdir()
        try:
            (self.root / "link").symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks are unavailable")
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.invoke(name="link")
        self.assertEqual(list(target.iterdir()), [])

    def test_inline_prompt_and_objective_validation(self):
        copy = self.root / "prompt-copy.txt"
        objective = 'Inline "quoted" objective 测试'
        code, meta, _ = self.invoke(prompt=False, extra=["--prompt", objective],
                                    env={"DELEGATOR_TEST_PROMPT_COPY": str(copy)})
        self.assertEqual(code, 0, meta)
        self.assertEqual(meta["mode"], "standalone")
        self.assertTrue(copy.read_text(encoding="utf-8").endswith(objective))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            runner.arguments(["--prompt", "x", "--prompt-file", str(self.prompt)])
        for name, extra, message in (("blank", ["--prompt", "  "], "nonempty"),
                                     ("missing", [], "--prompt or --prompt-file")):
            with self.subTest(name=name):
                code, meta, _ = self.invoke(prompt=False, extra=extra, name=name)
                self.assertEqual(code, 1)
                self.assertIn(message, meta["error"])
                self.assertFalse(meta["agy_start_attempted"])
        self.assertEqual(len(self.children), 1)

    def test_prompt_is_fed_from_a_file_so_large_input_cannot_block(self):
        began = time.monotonic()
        code, meta, _ = self.invoke("no_stdin", prompt=False,
                                    extra=["--prompt", "x" * (1024 * 1024), "--timeout-seconds", "1"])
        self.assertLess(time.monotonic() - began, 15)
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "timeout")
        self.assertTrue(meta["cleanup_complete"])
        self.assertIsNotNone(self.children[0].poll())
        self.assertNotIn(self.stdin[0], (None, subprocess.PIPE))
        self.assertTrue(callable(getattr(self.stdin[0], "fileno", None)))

    def test_preflight_is_bounded_with_inheriting_grandchild(self):
        began = time.monotonic()
        with patch.object(core, "PREFLIGHT_TIMEOUT", 1):
            code, meta, _ = self.invoke("preflight_hang")
        self.assertLess(time.monotonic() - began, 15)
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "error")
        self.assertIn("TimeoutExpired", meta["error"])
        self.assertFalse(meta["agy_start_attempted"])
        self.assertEqual(self.children, [])

    def test_bounded_capture_with_inheriting_grandchild(self):
        code = ("import subprocess,sys,time; "
                "subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
                "print('started',flush=True); time.sleep(30)")
        began = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            core.run_capture([sys.executable, "-c", code], timeout=.5)
        self.assertLess(time.monotonic() - began, 10)

    def test_capture_preserves_bytes_return_code_and_stdin(self):
        echo = "import sys; sys.stdout.buffer.write(b'raw\\x00' + sys.stdin.buffer.read()); sys.exit(3)"
        result = core.run_capture([sys.executable, "-c", echo], timeout=10, data=b"\xffinput")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout, b"raw\x00\xffinput")
        self.assertEqual(core.run_capture([sys.executable, "-c", echo], timeout=10).stdout, b"raw\x00")

    def test_resolver_ignores_implicit_cwd_and_relative_path_entries(self):
        original = Path.cwd()
        actual = core.resolve_on_path("git")
        fake = self.root / ("git.exe" if os.name == "nt" else "git")
        fake.write_bytes(b"not the Git executable")
        fake.chmod(0o755)
        try:
            os.chdir(self.root)
            with patch.dict(os.environ, {"PATH": "." + os.pathsep + str(Path(actual).parent)}):
                self.assertEqual(core.resolve_on_path("git"), actual)
        finally:
            os.chdir(original)

    def test_agy_resolution_refuses_cwd_lookup_and_shell_shims(self):
        original = Path.cwd()
        name = "agy.exe" if os.name == "nt" else "agy"
        (self.root / name).write_bytes(b"planted")
        (self.root / name).chmod(0o755)
        try:
            os.chdir(self.root)
            with patch.dict(os.environ, {"PATH": "."}), self.assertRaisesRegex(ValueError, "not found"):
                runner.resolve_agy("agy")
        finally:
            os.chdir(original)
        for suffix in (".cmd", ".bat", ".ps1"):
            shim = self.root / ("agy" + suffix)
            shim.write_bytes(b"@echo off")
            shim.chmod(0o755)
            with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, "shell shim"):
                runner.resolve_agy(str(shim))
        native = self.root / "bin" / name
        native.parent.mkdir()
        native.write_bytes(b"native fixture")
        native.chmod(0o755)
        with patch.dict(os.environ, {"PATH": str(native.parent)}):
            self.assertEqual(runner.resolve_agy("agy"), str(native.resolve()))
        self.assertEqual(runner.resolve_agy(str(native)), str(native.resolve()))

    @unittest.skipUnless(os.name == "nt", "Windows taskkill policy")
    def test_taskkill_failure_does_not_claim_descendants_are_dead(self):
        child = Mock(pid=12345)
        child.poll.side_effect = [None, 0]
        with patch.object(core.subprocess, "run", return_value=Mock(returncode=128, stderr=b"")):
            with self.assertRaises(core.ProcessCleanupError):
                core.stop_child(child)
        child.kill.assert_not_called()
        child.wait.assert_called_once()

    def test_repeated_signals_are_ignored_during_cleanup_then_restored(self):
        if hasattr(signal, "SIGHUP"):
            self.assertIn(signal.SIGHUP, core.TERMINATION_SIGNALS)
        before = {number: signal.getsignal(number) for number in core.TERMINATION_SIGNALS}
        with core.cleanup_signals():
            for number in before:
                self.assertEqual(signal.getsignal(number), signal.SIG_IGN)
                signal.raise_signal(number)
        for number, previous in before.items():
            self.assertEqual(signal.getsignal(number), previous)

    def test_cleanup_and_publication_shield_repeated_signals(self):
        original, seen = core.publish_terminal, []
        def guarded(*args):
            seen.append({number: signal.getsignal(number) for number in core.TERMINATION_SIGNALS})
            return original(*args)
        with patch.object(core, "publish_terminal", side_effect=guarded):
            code, _, _ = self.invoke()
        self.assertEqual(code, 0)
        self.assertEqual(seen, [dict.fromkeys(core.TERMINATION_SIGNALS, signal.SIG_IGN)])

    def test_interrupt_publishes_terminal_interrupted_status(self):
        repo, _ = self.repository()
        (repo / "a.txt").write_text("changed\n", encoding="utf-8")
        self.interrupt = True
        code, meta, directory = self.invoke("timeout", ["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 1)
        self.assertEqual(meta["status"], "interrupted")
        self.assertIn("do not automatically retry", meta["error"])
        self.assertTrue(meta["agy_started"])
        self.assertFalse(meta["complete"])
        self.assertTrue(meta["cleanup_complete"])
        self.assertIsNotNone(self.children[0].poll())
        self.assertFalse(Path(meta["snapshot"]).exists())
        self.assertEqual(self.status(directory), "interrupted")
        self.assertFalse(json.loads((directory / "result.json").read_text())["complete"])

    @unittest.skipIf(os.name == "nt", "POSIX signal delivery to a separate wrapper process")
    def test_wrapper_process_sigterm_is_interrupted_and_repeats_are_ignored(self):
        self.signal_wrapper_process(signal.SIGTERM)

    @unittest.skipIf(os.name == "nt", "POSIX signal delivery to a separate wrapper process")
    def test_wrapper_process_hangup_is_interrupted_and_stops_agy(self):
        # A closing terminal or lost host session: agy is in its own session and never sees it.
        self.signal_wrapper_process(signal.SIGHUP)

    @unittest.skipIf(os.name == "nt", "POSIX signal delivery to a separate wrapper process")
    def test_hangup_the_launcher_ignored_does_not_end_the_run(self):
        # nohup, or any launcher that ignores SIGHUP on purpose: the review outlives the terminal.
        release = self.root / "release"
        wrapper, directory = self.start_wrapper_process("held", ignore="HUP", env={"DELEGATOR_TEST_RELEASE": str(release)})
        try:
            for _ in range(3):
                wrapper.send_signal(signal.SIGHUP)
                time.sleep(0.02)
            time.sleep(0.3)
            self.assertIsNone(wrapper.poll())
            self.assertEqual(self.status(directory), "running")
            release.write_text("", encoding="utf-8")
            out, err = wrapper.communicate(timeout=60)
        finally:
            if wrapper.poll() is None:
                wrapper.kill()
                wrapper.wait()
        self.assertEqual(wrapper.returncode, 0, err)
        self.assertEqual(json.loads(out)["status"], "complete")
        result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        self.assertEqual((result["status"], result["complete"]), ("complete", True))

    @unittest.skipIf(os.name == "nt", "POSIX signal delivery to a separate wrapper process")
    def test_other_signals_still_interrupt_a_run_that_ignores_hangup(self):
        self.signal_wrapper_process(signal.SIGTERM, ignore="HUP")

    def start_wrapper_process(self, mode, ignore=None, env=None):
        shims = self.root / "bin"
        shims.mkdir()
        agy = shims / "agy"
        agy.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(FAKE))} "$@"\n', encoding="utf-8")
        agy.chmod(0o755)
        directory = self.root / "signalled"
        env = {**os.environ, "PATH": str(shims) + os.pathsep + os.environ.get("PATH", ""),
               "DELEGATOR_TEST_MODE": mode, **(env or {})}
        command = [sys.executable, str(ROOT / "scripts" / "invoke-gemini.py"), "--prompt", "Review the plan.",
                   "--run-directory", str(directory), "--timeout-seconds", "120"]
        if ignore:
            # What nohup does: the disposition is set before the wrapper starts and survives exec.
            command = ["/bin/sh", "-c", f"trap '' {ignore}; exec \"$@\"", "sh", *command]
        wrapper = REAL_POPEN(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        deadline = time.monotonic() + 30
        try:
            while self.status(directory) != "running":
                if wrapper.poll() is not None:
                    self.fail("Wrapper exited before running: " + wrapper.communicate()[1].decode("utf-8", "replace"))
                if time.monotonic() > deadline:
                    self.fail("Wrapper did not reach the running state")
                time.sleep(0.05)
        except BaseException:
            if wrapper.poll() is None:
                wrapper.kill()
                wrapper.wait()
            raise
        return wrapper, directory

    def signal_wrapper_process(self, number, ignore=None):
        wrapper, directory = self.start_wrapper_process("timeout", ignore=ignore)
        try:
            for _ in range(3):
                wrapper.send_signal(number)
                time.sleep(0.02)
            out, err = wrapper.communicate(timeout=60)
        finally:
            if wrapper.poll() is None:
                wrapper.kill()
                wrapper.wait()
        meta = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(wrapper.returncode, 1, err)
        self.assertEqual(json.loads(out)["status"], "interrupted")
        self.assertEqual(self.status(directory), "interrupted")
        self.assertIn("do not automatically retry", meta["error"])
        self.assertTrue(meta["agy_started"])
        self.assertTrue(meta["cleanup_complete"])
        self.assertIn(b"GEMINI_DELEGATION_RUN_DIRECTORY=", err)
        with self.assertRaises(ProcessLookupError):
            os.kill(meta["pid"], 0)

    def test_code_grounded_reads_exact_commit_without_diff(self):
        repo, base = self.repository()
        (repo / "a.txt").write_text("after\n", encoding="utf-8")
        core.git(repo, "commit", "-am", "later")
        (repo / "a.txt").write_text("dirty checkout\n", encoding="utf-8")
        (repo / "untracked.txt").write_text("not evidence\n", encoding="utf-8")
        before = core.git(repo, "status", "--porcelain")
        copy = self.root / "prompt-copy.txt"
        code, meta, directory = self.invoke("read_snapshot", ["--repo", str(repo), "--head", base],
                                            env={"DELEGATOR_TEST_PROMPT_COPY": str(copy)})
        self.assertEqual(code, 0, meta)
        self.assertEqual(meta["mode"], "code-grounded")
        self.assertEqual(meta["head"], base)
        self.assertIsNone(meta["base"])
        self.assertIsNone(meta["diff_sha256"])
        self.assertEqual(meta["untracked_files"], {})
        self.assertFalse((directory / "diff.patch").exists())
        self.assertEqual(json.loads((directory / "result.json").read_text())["review"]["summary"], "before\n")
        prompt = copy.read_text(encoding="utf-8")
        self.assertLess(prompt.index("Review this small plan."), prompt.index("Snapshot: "))
        self.assertIn("Exact commit: " + base, prompt)
        self.assertIn(runner.READ_ONLY_TOOLS, prompt)
        self.assertIn("File manifest: ", prompt)
        self.assertNotIn("Exact patch: ", prompt)
        # Code-grounded mode keeps every control of the other modes.
        command = self.commands[0]
        self.assertEqual(command[command.index("--agent") + 1], meta["agent_name"])
        self.assertIn("command(*)", json.loads((directory / "settings.json").read_text())["permissions"]["deny"])
        self.assertEqual(before, core.git(repo, "status", "--porcelain"))
        self.assertFalse(Path(meta["snapshot"]).exists())
        self.assertEqual(core.git(repo, "worktree", "list", "--porcelain").count(b"worktree "), 1)

    def test_code_grounded_mode_selection_and_document_findings(self):
        repo, head = self.repository()
        code, meta, directory = self.invoke("document_finding", ["--repo", str(repo), "--head", "HEAD"])
        self.assertEqual(code, 0, meta)
        self.assertEqual(meta["head"], head)  # A clean checkout still runs: this mode has no NoChanges path.
        self.assertEqual(len(json.loads((directory / "result.json").read_text())["review"]["findings"]), 2)
        for name, extra, prompt in (("no-head", ["--repo", str(repo)], True),
                                    ("no-objective", ["--repo", str(repo), "--head", head], False),
                                    ("tree-head", ["--repo", str(repo), "--working-tree", "--head", "HEAD"], True)):
            with self.subTest(name=name):
                code, meta, _ = self.invoke(extra=extra, name=name, prompt=prompt)
                self.assertEqual(code, 1)
                self.assertEqual(meta["status"], "error")
                self.assertFalse(meta["agy_start_attempted"])
        self.assertEqual(len(self.children), 1)

    def test_working_tree_without_changes_does_not_start(self):
        repo, _ = self.repository()
        code, meta, _ = self.invoke(extra=["--repo", str(repo), "--working-tree"])
        self.assertEqual(code, 0)
        self.assertEqual(meta["status"], "no_changes")
        self.assertFalse(meta["agy_start_attempted"])
        self.assertEqual(self.children, [])

    def test_code_grounded_unlocated_findings(self):
        value = {"complete": True, "summary": "", "limitations": [], "findings": [
            {"priority": "P2", "file": "", "line": 0, "title": "document", "body": "text"}]}
        core.validate_review(value, repository=True)
        for name, line in (("", 1), ("a.txt", 0), ("/outside.py", 1), ("../a.py", 1)):
            value["findings"][0].update(file=name, line=line)
            with self.subTest(file=name, line=line), self.assertRaises(ValueError):
                core.validate_review(value, repository=True)


if __name__ == "__main__":
    unittest.main()
