"""Offline tests of task mode; the Codex CLI is replaced by fake_codex.py."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_runner  # noqa: E402
from test_runner import FAKE, REAL_POPEN, core, runner  # noqa: E402

codex_task, windows_job = runner.codex_task, runner.codex_task.windows_job


class Harness(unittest.TestCase):
    setUp, tearDown = test_runner.RunnerTests.setUp, test_runner.RunnerTests.tearDown
    repository = test_runner.RunnerTests.repository
    git_directory = staticmethod(test_runner.RunnerTests.git_directory)

    def fake_popen(self, command, **kwargs):
        if command[0] != sys.executable or command[1] not in ("exec", "--version", "login", "sandbox", "app-server"):
            return REAL_POPEN(command, **kwargs)
        child = REAL_POPEN([sys.executable, str(FAKE), *command[1:]], **kwargs)
        if command[1] == "exec" and command[2] != "--help":
            self.commands.append(command)
            self.children.append(child)
            if self.interrupt:
                test_runner.RunnerTests.interrupt_first_wait(child)
        return child

    def task(self, mode="success", extra=(), name="run", env=None, repo=None):
        self.repo = repo or self.repository()[0]
        argv = ["--mode", "task", "--repo", str(self.repo), "--run-directory", str(self.root / name),
                "--prompt", "Implement the fixture.", *extra]
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(runner, "resolve_codex", return_value=sys.executable), \
             patch.object(core.subprocess, "Popen", side_effect=self.fake_popen), \
             patch.dict(os.environ, {"DELEGATOR_TEST_MODE": mode, **(env or {})}), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = runner.main(argv)
        self.stderr = errors.getvalue()
        directory = self.root / name
        return code, json.loads((directory / "metadata.json").read_text(encoding="utf-8")), directory

    def changes(self, meta):
        return {item["path"]: item["change"] for item in meta["changed_files"]}


class AnyPlatformTests(Harness):
    def refusal(self, *extra):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(runner.main(["--mode", "task", *extra]), 2)
        return errors.getvalue()

    @unittest.skipIf(os.name == "nt", "Task mode is supported here")
    def test_other_platforms_are_refused_before_anything_is_created(self):
        self.assertIn("only on Windows", self.refusal("--repo", str(self.root), "--prompt", "x",
                                                     "--run-directory", str(self.root / "run")))
        self.assertFalse((self.root / "run").exists())

    @unittest.skipUnless(os.name == "nt", "Refused earlier elsewhere")
    def test_incomplete_or_conflicting_arguments_are_refused(self):
        repo, where = ("--repo", str(self.root)), ("--run-directory", str(self.root / "run"))
        for extra, reason in (((*where, "--prompt", "x"), "requires --repo"), ((*repo, *where), "requires --repo"),
                              ((*repo, "--prompt", "x"), "requires --run-directory"),
                              ((*repo, *where, "--prompt", "x", "--base", "HEAD"), "cannot use --base"),
                              ((*repo, *where, "--prompt", "x", "--working-tree"), "cannot use --base")):
            with self.subTest(reason=reason):
                self.assertIn(reason, self.refusal(*extra))
        self.assertFalse((self.root / "run").exists())

    def test_report_validation(self):
        good = {"complete": True, "summary": "s", "changed_files": ["a/b.txt"], "limitations": [],
                "tests": [{"command": "c", "outcome": "passed", "details": ""}]}
        self.assertEqual(codex_task.validate_task(good), good)
        for change in ({"complete": 1}, {"changed_files": ["../x"]}, {"changed_files": ["C:/x"]}, {"limitations": "none"},
                       {"tests": [{"command": "c", "outcome": "maybe", "details": ""}]}, {"extra": 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                codex_task.validate_task({**good, **change})


@unittest.skipUnless(os.name == "nt", "Task mode is Windows only")
class TaskTests(Harness):
    def test_edits_stay_in_the_workspace_and_are_recorded(self):
        repo, head = self.repository()
        (repo / "uncommitted.txt").write_text("mine", encoding="utf-8")
        before = self.git_directory(repo)
        code, meta, directory = self.task(repo=repo)
        self.assertEqual(code, 0, meta)
        self.assertEqual(self.changes(meta), {"a.txt": "modified", "new 测试.bin": "added"})
        self.assertEqual((repo / "a.txt").read_text(encoding="utf-8"), "before\n")
        self.assertEqual(self.git_directory(repo), before)
        self.assertFalse((directory / "workspace" / "uncommitted.txt").exists())
        self.assertEqual(core.revision(directory / "workspace", "HEAD"), head)
        result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        self.assertTrue(result["complete"])
        self.assertEqual(result["review"]["tests"][0]["outcome"], "passed")
        # The patch reproduces the work, binary file included.
        core.git(repo, "apply", "--binary", str(directory / "task.patch"))
        self.assertEqual((repo / "new 测试.bin").read_bytes(), b"\x00\xffnew\n")

    def test_restrictions_are_on_the_command(self):
        _, meta, directory = self.task()
        command = self.commands[0]
        for expected in ('approval_policy="never"', 'windows.sandbox="mxc"', 'web_search="disabled"', "features.hooks=false",
                         "--strict-config", "--ignore-user-config"):
            self.assertIn(expected, command)
        self.assertTrue(any(value.endswith("network.enabled=false") for value in command))
        self.assertFalse(any("dangerously" in value or value == "--sandbox" for value in command))
        self.assertTrue(meta["sandbox_verified"])

    def test_inherited_git_variables_cannot_reach_another_repository(self):
        victim = self.root / "victim"
        victim.mkdir()
        core.git(victim, "init")
        (victim / "work.txt").write_text("uncommitted work", encoding="utf-8")
        core.git(victim, "add", "work.txt")
        before = self.git_directory(victim)
        code, meta, _ = self.task(env={"GIT_DIR": str(victim / ".git"), "GIT_WORK_TREE": str(victim),
                                       "GIT_INDEX_FILE": str(victim / ".git" / "index")})
        self.assertEqual(code, 0, meta)
        self.assertEqual(self.git_directory(victim), before)
        self.assertEqual((victim / "work.txt").read_text(encoding="utf-8"), "uncommitted work")

    def test_orphaned_background_writer_is_stopped_before_evidence(self):
        code, meta, directory = self.task("task_background")
        self.assertEqual(code, 0, meta)
        ticks = directory / "workspace" / "ticks.txt"
        last = ticks.read_text()
        time.sleep(0.5)
        self.assertEqual(ticks.read_text(), last)
        self.assertIn("+" + last, (directory / "task.patch").read_text(encoding="utf-8", errors="replace"))

    def test_timeout_and_interrupt_keep_the_work(self):
        repo, _ = self.repository()
        for mode, status in (("task_timeout", "timeout"), ("success", "interrupted")):
            with self.subTest(status=status):
                self.interrupt = status == "interrupted"
                code, meta, directory = self.task(mode, ["--timeout-seconds", "3"], name=status, repo=repo)
                self.assertEqual((code, meta["status"], meta["complete"]), (1, status, False))
                self.assertTrue((directory / "task.patch").exists())
                self.assertTrue((directory / "workspace").is_dir())
                self.assertIsNotNone(self.children[-1].poll())

    def test_failures_are_never_complete(self):
        repo, _ = self.repository()
        for mode in ("malformed", "failed", "unexpected", "missing_turn", "missing_final", "invalid_final", "partial", "nonzero"):
            with self.subTest(mode=mode):
                code, meta, directory = self.task(mode, name=mode, repo=repo)
                self.assertEqual((code, meta["status"]), (1, "incomplete"))
                self.assertFalse(json.loads((directory / "result.json").read_text(encoding="utf-8"))["complete"])
                self.assertIn("a.txt", self.changes(meta))

    def test_no_workspace_is_left_when_codex_never_ran(self):
        repo, _ = self.repository()
        for mode, extra, status, reason in (
                ("success", ["--dry-run"], "dry_run", None),
                ("profile_unstructured", [], "error", "cannot confirm"), ("profile_ignored", [], "error", "does not use"),
                ("profile_rejected", [], "error", "rejected"), ("task_sandbox_blocked", [], "error", "blocked by policy"),
                ("task_sandbox_open", [], "error", "can write to"), ("success", ["--head", "missing"], "error", "Git failed")):
            with self.subTest(mode=mode, reason=reason):
                name = f"{mode}-{status}-{len(extra)}"
                before = self.git_directory(repo)
                code, meta, directory = self.task(mode, extra, name=name, repo=repo)
                self.assertEqual((code, meta["status"]), (0 if status == "dry_run" else 1, status), meta)
                if reason:
                    self.assertIn(reason, meta["error"])
                self.assertFalse(meta["codex_start_attempted"])
                self.assertTrue(meta["cleanup_complete"])
                self.assertFalse((directory / "workspace").exists())
                self.assertEqual(self.git_directory(repo), before)
                self.assertEqual([path.name for path in repo.iterdir() if "probe" in path.name], [])
        self.assertEqual(self.commands, [])

    def test_rename_records_the_removed_path_too(self):
        repo, _ = self.repository()
        core.git(repo, "config", "diff.renames", "copies")
        _, meta, _ = self.task("task_rename", repo=repo)
        self.assertEqual(self.changes(meta), {"a.txt": "deleted", "renamed.txt": "added"})

    def test_task_git_state_cannot_hide_an_edit(self):
        _, meta, _ = self.task("task_git_state")
        self.assertEqual(self.changes(meta), {"a.txt": "modified", "new 测试.bin": "added"})

    def test_ignored_files_are_named(self):
        _, meta, directory = self.task("task_ignored")
        self.assertEqual(meta["ignored_path_count"], 1)
        evidence = json.loads((directory / "task-evidence.json").read_text(encoding="utf-8"))
        self.assertEqual(evidence["ignored_paths"], ["hidden.txt"])

    def test_nested_repository_makes_the_run_incomplete(self):
        code, meta, directory = self.task("task_nested")
        self.assertEqual((code, meta["status"], meta["complete"]), (1, "evidence_failed", False))
        self.assertIn("nested Git repository", meta["evidence_error"])
        self.assertTrue((directory / "workspace" / "inner").is_dir())

    def test_task_attributes_cannot_start_a_configured_filter(self):
        repo, _ = self.repository()
        marker = self.root / "filter-ran"
        core.git(repo, "config", "filter.trap.clean", f'echo ran > "{marker.as_posix()}"; cat')
        core.git(repo, "config", "filter.trap.required", "true")
        code, meta, _ = self.task("task_filter", repo=repo)
        self.assertEqual(code, 0, meta)
        self.assertFalse(marker.exists())

    def test_committed_attributes_cannot_start_a_filter_during_preparation(self):
        repo, _ = self.repository()
        (repo / ".gitattributes").write_text("* filter=trap\n", encoding="utf-8")
        core.git(repo, "add", ".")
        core.git(repo, "commit", "-m", "attributes")
        marker, settings = self.root / "filter-ran", self.root / "global-config"
        trap = f'echo ran > "{marker.as_posix()}"; cat'
        for name in ("clean", "smudge"):
            core.git(repo, "config", "--file", str(settings), f"filter.trap.{name}", trap)
        code, meta, _ = self.task(extra=["--dry-run"], repo=repo, env={"GIT_CONFIG_GLOBAL": str(settings)})
        self.assertEqual(code, 0, meta)
        self.assertFalse(marker.exists())

    def test_case_only_rename_is_recorded(self):
        repo, _ = self.repository()
        (repo / "Sub").mkdir()
        (repo / "Sub" / "Widget.txt").write_text("same\n", encoding="utf-8")
        core.git(repo, "add", ".")
        core.git(repo, "commit", "-m", "widget")
        _, meta, _ = self.task("task_case", repo=repo)
        changes = self.changes(meta)
        self.assertEqual((changes.get("Sub/Widget.txt"), changes.get("sub/widget.txt")), ("deleted", "added"))

    def test_junction_is_refused_even_where_git_ignores_it(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "private.txt").write_text("not ours", encoding="utf-8")
        code, meta, directory = self.task("task_junction", env={"DELEGATOR_TEST_OUTSIDE": str(outside)})
        self.assertEqual((code, meta["status"]), (1, "evidence_failed"))
        self.assertIn("junction", meta["evidence_error"])
        self.assertFalse((directory / "task.patch").exists())
        self.assertTrue((outside / "private.txt").exists())

    def test_unconfirmed_termination_withholds_the_evidence(self):
        real = windows_job.WindowsJob.terminate

        def unconfirmed(job, child):
            real(job, child)
            if self.commands:
                raise OSError("accounting unavailable")

        with patch.object(windows_job.WindowsJob, "terminate", unconfirmed):
            code, meta, directory = self.task()
        self.assertEqual((code, meta["status"]), (1, "cleanup_failed"))
        self.assertFalse(meta["cleanup_complete"])
        self.assertFalse((directory / "task.patch").exists())
        self.assertTrue((directory / "workspace").is_dir())
        core.remove_tree(Path(meta["retained_temp_directory"]))

    def test_process_that_cannot_join_the_job_never_runs(self):
        marker = self.root / "ran"
        with patch.object(windows_job.WindowsJob, "assign_and_resume", side_effect=OSError("refused")):
            with self.assertRaisesRegex(OSError, "refused"):
                windows_job.run_in_job([sys.executable, "-c", f"open({str(marker)!r}, 'w')"], timeout=5,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
