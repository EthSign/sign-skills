"""Tests for the Antigravity-native gemini-agent-ladder plugin installer."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

PACKAGE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("gemini_ladder_install", PACKAGE / "scripts/install.py")
assert SPEC is not None and SPEC.loader is not None
installer = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = installer
SPEC.loader.exec_module(installer)


class InstallationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="gemini-ladder-test-")
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        shutil.copytree(PACKAGE, self.source, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self.target = self.root / "config"
        self.layout = installer.Layout.make(str(self.target), None)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def run_install(self, **kwargs) -> int:
        with contextlib.redirect_stdout(io.StringIO()):
            return installer.maintain(self.source, self.layout, **kwargs)

    def files(self) -> dict[str, bytes]:
        if not self.target.exists():
            return {}
        return {
            p.relative_to(self.target).as_posix(): p.read_bytes()
            for p in self.target.rglob("*")
            if p.is_file()
        }

    def manifest(self) -> dict:
        return json.loads((self.layout.root / f"{installer.NAME}.manifest.json").read_text(encoding="utf-8"))

    def worker(self) -> Path:
        return self.layout.plugin / "agents/ladder-worker.md"

    def verifier(self) -> Path:
        return self.layout.plugin / "agents/ladder-verifier.md"

    def test_install_verify_and_idempotency(self) -> None:
        self.assertEqual(self.run_install(), 0)
        self.assertTrue((self.layout.plugin / "plugin.json").is_file())
        self.assertTrue((self.layout.plugin / "rules/AGENTS.md").is_file())
        self.assertTrue((self.layout.skill / "SKILL.md").is_file())

        expected_tiers = {
            "ladder-scout": "flash_lite",
            "ladder-worker": "flash",
            "ladder-deep-worker": "pro",
            "ladder-verifier": "pro",
        }
        agents_dir = self.layout.plugin / "agents"
        found = {}
        for path in agents_dir.glob("*.md"):
            fields = installer.parse_agent_markdown(path.read_text(encoding="utf-8"), path.stem)
            self.assertFalse(fields.get("mainAgent"))
            found[fields["name"]] = fields["model"]
        self.assertEqual(found, expected_tiers)

        before = self.files()
        times = {p: p.stat().st_mtime_ns for p in self.target.rglob("*") if p.is_file()}
        self.assertEqual(self.run_install(), 0)
        self.assertEqual(before, self.files())
        self.assertEqual(times, {p: p.stat().st_mtime_ns for p in self.target.rglob("*") if p.is_file()})
        self.assertEqual(self.run_install(verify=True), 0)

    def test_dry_run_creates_nothing(self) -> None:
        self.assertEqual(self.run_install(dry_run=True), 0)
        self.assertFalse(self.target.exists())

    def test_unrelated_user_files_are_untouched(self) -> None:
        self.target.mkdir(parents=True)
        user_rules = b"# Personal rules\nAlways run pytest.\n"
        (self.target / "AGENTS.md").write_bytes(user_rules)
        user_config = b'{"plugins": {}}\n'
        (self.target / "config.json").write_bytes(user_config)
        self.assertEqual(self.run_install(), 0)
        self.assertEqual((self.target / "AGENTS.md").read_bytes(), user_rules)
        self.assertEqual((self.target / "config.json").read_bytes(), user_config)

    def test_unowned_conflict_is_skipped_and_preserved_on_uninstall(self) -> None:
        self.worker().parent.mkdir(parents=True)
        self.worker().write_text("my custom worker\n", encoding="utf-8")
        self.assertEqual(self.run_install(), 1)
        self.assertEqual(self.worker().read_text(encoding="utf-8"), "my custom worker\n")
        self.assertNotIn(self.layout.key(self.worker()), self.manifest()["files"])
        self.assertEqual(self.run_install(uninstall=True), 0)
        self.assertEqual(self.worker().read_text(encoding="utf-8"), "my custom worker\n")

    def test_identical_preexisting_file_is_not_claimed(self) -> None:
        self.worker().parent.mkdir(parents=True)
        data = installer.normalized(
            (self.source / "assets/subagents/ladder-worker.md").read_text(encoding="utf-8")
        ).encode("utf-8")
        self.worker().write_bytes(data)
        self.assertEqual(self.run_install(), 0)
        self.assertNotIn(self.layout.key(self.worker()), self.manifest()["files"])
        self.assertEqual(self.run_install(uninstall=True), 0)
        self.assertEqual(self.worker().read_bytes(), data)

    def test_owned_customization_survives_update_and_uninstall(self) -> None:
        self.assertEqual(self.run_install(), 0)
        custom = self.worker().read_bytes() + b"\n# customized\n"
        self.worker().write_bytes(custom)
        self.assertEqual(self.run_install(), 1)
        self.assertEqual(self.worker().read_bytes(), custom)
        self.assertEqual(self.run_install(uninstall=True), 1)
        self.assertEqual(self.worker().read_bytes(), custom)
        self.assertIn(self.layout.key(self.worker()), self.manifest()["files"])
        self.assertFalse((self.layout.plugin / "plugin.json").exists())

    def test_source_update_replaces_unmodified_owned_file(self) -> None:
        self.assertEqual(self.run_install(), 0)
        src_worker = self.source / "assets/subagents/ladder-worker.md"
        src_worker.write_text(
            src_worker.read_text(encoding="utf-8") + "\n- Extra team check.\n",
            encoding="utf-8",
        )
        self.assertEqual(self.run_install(), 0)
        self.assertIn("Extra team check.", self.worker().read_text(encoding="utf-8"))
        self.assertEqual(self.run_install(verify=True), 0)

    def test_force_preserves_conflicting_file_in_backup(self) -> None:
        self.worker().parent.mkdir(parents=True)
        custom = b"my unrelated agent\r\n"
        self.worker().write_bytes(custom)
        self.assertEqual(self.run_install(force=True), 0)
        backups = list(self.worker().parent.glob("ladder-worker.md.*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), custom)
        self.assertEqual(self.run_install(uninstall=True), 0)
        self.assertEqual(backups[0].read_bytes(), custom)

    def test_uninstall_removes_owned_files_manifest_and_empty_plugin_dir(self) -> None:
        self.assertEqual(self.run_install(), 0)
        self.assertEqual(self.run_install(uninstall=True), 0)
        self.assertFalse(self.layout.plugin.exists())
        self.assertFalse((self.layout.root / f"{installer.NAME}.manifest.json").exists())

    def test_raw_gemini_model_id_rejected_before_writes(self) -> None:
        src_verifier = self.source / "assets/subagents/ladder-verifier.md"
        src_verifier.write_text(
            src_verifier.read_text(encoding="utf-8").replace("model: pro", "model: gemini-4-neon"),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "Invalid model tier"):
            self.run_install()
        self.assertFalse(self.target.exists())

    def test_invalid_plugin_json_rejected_before_writes(self) -> None:
        (self.source / "assets/plugin.json").write_text('{"name": "wrong"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "plugin.json"):
            self.run_install()
        self.assertFalse(self.target.exists())

    def test_custom_tools_list_in_agent_frontmatter_is_accepted(self) -> None:
        src_scout = self.source / "assets/subagents/ladder-scout.md"
        text = src_scout.read_text(encoding="utf-8")
        updated = text.replace(
            "mainAgent: false\n---",
            "mainAgent: false\ntools:\n  - read_file\n  - run_command\n---",
        )
        src_scout.write_text(updated, encoding="utf-8")
        self.assertEqual(self.run_install(), 0)
        self.assertEqual(self.run_install(verify=True), 0)

    def test_crlf_source_installs_normalized_files(self) -> None:
        src_scout = self.source / "assets/subagents/ladder-scout.md"
        src_scout.write_bytes(src_scout.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(self.run_install(), 0)
        installed = self.layout.plugin / "agents/ladder-scout.md"
        self.assertNotIn(b"\r", installed.read_bytes())
        self.assertEqual(self.run_install(verify=True), 0)

    def interrupt_after(self, predicate, **kwargs) -> None:
        original_execute = installer.execute

        def interrupted(changes, layout, dry_run):
            for change in changes:
                original_execute([change], layout, dry_run)
                if predicate(change):
                    raise OSError("injected interruption")
            self.fail("Interruption point was not reached")

        with mock.patch.object(installer, "execute", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "injected interruption"):
                self.run_install(**kwargs)

    def test_interrupted_install_recovers_and_completes(self) -> None:
        self.interrupt_after(lambda change: change.path == self.layout.skill / "SKILL.md")
        before = self.files()
        self.assertEqual(self.run_install(verify=True), 1)
        self.assertEqual(self.run_install(dry_run=True), 1)
        self.assertEqual(self.files(), before)
        self.assertEqual(self.run_install(), 0)
        self.assertEqual(self.run_install(verify=True), 0)
        self.assertEqual(self.run_install(uninstall=True), 0)
        self.assertFalse(self.layout.plugin.exists())
        self.assertFalse((self.layout.root / f"{installer.NAME}.transaction.json").exists())

    def test_interrupted_force_before_backup_keeps_unowned_conflict_unowned(self) -> None:
        self.worker().parent.mkdir(parents=True)
        custom = b"user-authored worker\n"
        self.worker().write_bytes(custom)
        with mock.patch.object(installer, "execute", side_effect=OSError("before backup")):
            with self.assertRaisesRegex(OSError, "before backup"):
                self.run_install(force=True)
        self.assertEqual(self.run_install(uninstall=True), 0)
        self.assertEqual(self.worker().read_bytes(), custom)

    def test_interrupted_uninstall_from_installed_source_finishes(self) -> None:
        self.assertEqual(self.run_install(), 0)
        self.source = self.layout.skill
        self.interrupt_after(lambda change: change.path == self.source / "SKILL.md", uninstall=True)
        self.assertFalse((self.source / "SKILL.md").exists())
        script = self.source / "scripts/install.py"
        result = subprocess.run(
            [sys.executable, str(script), "--config-dir", str(self.target), "--uninstall"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.layout.plugin.exists())

    def test_manifest_traversal_is_rejected(self) -> None:
        self.assertEqual(self.run_install(), 0)
        manifest_path = self.layout.root / f"{installer.NAME}.manifest.json"
        data = self.manifest()
        data["files"]["../outside.txt"] = "0" * 64
        manifest_path.write_text(json.dumps(data), encoding="utf-8")
        before = self.files()
        with self.assertRaises(ValueError):
            self.run_install(uninstall=True)
        self.assertEqual(before, self.files())

    def test_symlinked_destination_is_never_followed(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (self.layout.plugin).mkdir(parents=True)
        try:
            (self.layout.plugin / "agents").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Creating symlinks requires elevated privileges on this OS")
        with self.assertRaises(ValueError):
            self.run_install(force=True)
        self.assertEqual(list(outside.iterdir()), [])

    def link_directory(self, link: Path, target: Path) -> None:
        if os.name == "nt":  # Junctions need no privilege, unlike symlinks.
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
        else:
            link.symlink_to(target, target_is_directory=True)

    def test_edit_in_installed_copy_is_not_claimed_by_rerunning_it(self) -> None:
        self.assertEqual(self.run_install(), 0)
        self.source = self.layout.skill
        skill = self.source / "SKILL.md"
        edited = skill.read_bytes() + b"\nMy local note.\n"
        skill.write_bytes(edited)
        self.assertEqual(self.run_install(), 1)
        self.assertEqual(self.run_install(uninstall=True), 1)
        self.assertEqual(skill.read_bytes(), edited)

    def test_uninstall_leaves_unrelated_directories_and_junction_targets(self) -> None:
        self.assertEqual(self.run_install(), 0)
        outside = self.root / "outside"
        (outside / "empty").mkdir(parents=True)
        (self.layout.plugin / "mine").mkdir()
        self.link_directory(self.layout.plugin / "linked", outside)
        self.assertEqual(self.run_install(uninstall=True), 0)
        self.assertTrue((outside / "empty").is_dir())
        self.assertTrue((self.layout.plugin / "mine").is_dir())
        self.assertTrue((self.layout.plugin / "linked" / "empty").is_dir())
        self.assertFalse(self.layout.skill.exists())

    def test_uninstall_without_an_installation_removes_nothing(self) -> None:
        (self.layout.plugin / "agents").mkdir(parents=True)
        self.assertEqual(self.run_install(uninstall=True), 0)
        self.assertTrue((self.layout.plugin / "agents").is_dir())

    def test_linked_config_root_is_refused(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        self.link_directory(self.target, outside)
        with self.assertRaisesRegex(ValueError, "link or junction"):
            installer.Layout.make(str(self.target), None)

    def test_linked_project_directory_is_refused_before_anything_is_touched(self) -> None:
        outside, project = self.root / "outside", self.root / "repository"
        outside.mkdir()
        project.mkdir()
        other_lock = outside / f"{installer.NAME}.lock"
        other_lock.write_text("not ours", encoding="utf-8")
        self.link_directory(project / ".agents", outside)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(installer.main(["--project", str(project)]), 2)
        self.assertIn("link or junction", err.getvalue())
        self.assertEqual(other_lock.read_text(encoding="utf-8"), "not ours")

    def test_empty_target_argument_is_refused(self) -> None:
        for option in ("--project", "--config-dir"):
            with self.subTest(option=option), contextlib.redirect_stderr(io.StringIO()) as err, \
                 mock.patch.object(installer, "maintain") as maintain:
                self.assertEqual(installer.main([option, "", "--uninstall"]), 2)
                self.assertIn("must not be empty", err.getvalue())
                maintain.assert_not_called()

    def test_file_edited_after_planning_is_left_alone(self) -> None:
        original = installer.execute
        custom = b"saved while the installer was running\n"

        def edit_then_execute(changes, layout, dry_run):
            self.worker().parent.mkdir(parents=True, exist_ok=True)
            self.worker().write_bytes(custom)
            original(changes, layout, dry_run)

        for kwargs in ({}, {"uninstall": True}):
            with self.subTest(**kwargs):
                if kwargs:
                    self.worker().unlink()
                    self.assertEqual(self.run_install(), 0)
                with mock.patch.object(installer, "execute", side_effect=edit_then_execute):
                    with self.assertRaisesRegex(RuntimeError, "changed during"):
                        self.run_install(**kwargs)
                self.assertEqual(self.worker().read_bytes(), custom)
                self.run_install(**kwargs)
                self.assertEqual(self.worker().read_bytes(), custom)

    def test_second_installer_on_the_same_target_is_refused(self) -> None:
        with installer.exclusive(self.layout.root):
            result = subprocess.run(
                [sys.executable, str(self.source / "scripts/install.py"), "--config-dir", str(self.target)],
                capture_output=True,
                text=True,
            )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("Another installer", result.stderr)
        self.assertFalse(self.target.exists())

    def test_lock_does_not_depend_on_the_temporary_directory(self) -> None:
        elsewhere = self.root / "other-temp"
        elsewhere.mkdir()
        environment = {**os.environ, **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(elsewhere))}
        with installer.exclusive(self.layout.root):
            result = subprocess.run(
                [sys.executable, str(self.source / "scripts/install.py"), "--config-dir", str(self.target)],
                capture_output=True, text=True, env=environment,
            )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(self.run_install(), 0)
        self.assertFalse((self.target / f"{installer.NAME}.lock").exists())

    def test_edit_saved_during_backup_is_not_overwritten(self) -> None:
        self.worker().parent.mkdir(parents=True)
        self.worker().write_bytes(b"first\n")
        original = installer.write_atomic

        def save_during_backup(path, data, *args):
            original(path, data, *args)
            if path.suffix == ".bak":
                self.worker().write_bytes(b"second\n")

        with mock.patch.object(installer, "write_atomic", side_effect=save_during_backup):
            with self.assertRaisesRegex(RuntimeError, "changed during"):
                self.run_install(force=True)
        self.assertEqual(self.worker().read_bytes(), b"second\n")

    def test_identical_file_created_by_someone_else_is_not_claimed_by_recovery(self) -> None:
        original = installer.execute
        data = self.layout.desired(self.source)[self.worker()]
        self.worker().parent.mkdir(parents=True)

        def create_then_execute(changes, layout, dry_run):
            self.worker().write_bytes(data)
            original(changes, layout, dry_run)

        for force in (False, True):
            with self.subTest(force=force):
                self.worker().unlink(missing_ok=True)
                if force:
                    self.worker().write_bytes(b"an unowned conflict\n")
                with mock.patch.object(installer, "execute", side_effect=create_then_execute):
                    with self.assertRaisesRegex(RuntimeError, "changed during"):
                        self.run_install(force=force)
                self.assertEqual(self.run_install(uninstall=True), 0)
                self.assertEqual(self.worker().read_bytes(), data)

    def test_uninstall_after_interrupted_install_keeps_a_directory_it_never_used(self) -> None:
        agents = self.layout.plugin / "agents"
        agents.mkdir(parents=True)
        self.interrupt_after(lambda change: change.path == self.layout.skill / "SKILL.md")
        self.assertEqual(self.run_install(uninstall=True), 0)
        self.assertTrue(agents.is_dir())
        self.assertFalse(self.layout.skill.exists())

    def test_uninstall_interrupted_near_the_end_can_be_repeated_from_the_installed_copy(self) -> None:
        self.assertEqual(self.run_install(), 0)
        self.source = self.layout.skill
        script = self.source / "scripts/install.py"
        self.interrupt_after(lambda change: change.action == "remove manifest", uninstall=True)
        self.assertTrue(script.exists())
        result = subprocess.run(
            [sys.executable, str(script), "--config-dir", str(self.target), "--uninstall"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.layout.plugin.exists())

    def test_verify_does_not_modify_files(self) -> None:
        self.assertEqual(self.run_install(), 0)
        self.worker().unlink()
        before = self.files()
        self.assertEqual(self.run_install(verify=True), 1)
        self.assertEqual(before, self.files())

    def test_project_layout_installs_under_dot_agents_plugins(self) -> None:
        project = self.root / "repository"
        project.mkdir()
        self.layout = installer.Layout.make(None, str(project))
        self.target = project / ".agents"
        self.assertEqual(self.run_install(), 0)
        self.assertTrue((project / ".agents/plugins/gemini-agent-ladder/plugin.json").is_file())
        self.assertTrue((project / ".agents/plugins/gemini-agent-ladder/rules/AGENTS.md").is_file())
        self.assertTrue((project / ".agents/plugins/gemini-agent-ladder/agents/ladder-verifier.md").is_file())
        self.assertTrue(
            (project / ".agents/plugins/gemini-agent-ladder/skills/gemini-agent-ladder/SKILL.md").is_file()
        )
        self.assertEqual(self.run_install(verify=True), 0)
        self.assertEqual(self.run_install(uninstall=True), 0)
        self.assertFalse((project / ".agents/plugins/gemini-agent-ladder").exists())

    @unittest.skipUnless(shutil.which("agy"), "agy CLI not available on PATH")
    def test_installed_plugin_passes_agy_plugin_validate_strict(self) -> None:
        self.assertEqual(self.run_install(), 0)
        result = subprocess.run(
            ["agy", "plugin", "validate", str(self.layout.plugin), "--strict", "--json"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["name"], installer.NAME)
        self.assertEqual(report["components"]["agents"], 4)
        self.assertEqual(report["components"]["rules"], 1)
        self.assertEqual(report["components"]["skills"], 1)

    @unittest.skipUnless(shutil.which("skills"), "skills CLI not available on PATH")
    def test_skills_cli_install_supports_plugin_installer(self) -> None:
        repo_root = PACKAGE.parent
        project = self.root / "skills-project"
        project.mkdir()
        add_result = subprocess.run(
            [
                "skills",
                "add",
                str(repo_root),
                "--skill",
                installer.NAME,
                "--agent",
                "antigravity",
                "--yes",
                "--json",
            ],
            cwd=str(project),
            capture_output=True,
            text=True,
        )
        self.assertEqual(add_result.returncode, 0, add_result.stdout + add_result.stderr)
        installed_skill = project / ".agents/skills" / installer.NAME
        self.assertTrue((installed_skill / "SKILL.md").is_file())
        script = installed_skill / "scripts/install.py"
        self.assertTrue(script.is_file())

        install_result = subprocess.run(
            [sys.executable, str(script), "--config-dir", str(self.target)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(install_result.returncode, 0, install_result.stdout + install_result.stderr)
        verify_result = subprocess.run(
            [sys.executable, str(script), "--config-dir", str(self.target), "--verify"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(verify_result.returncode, 0, verify_result.stdout + verify_result.stderr)


if __name__ == "__main__":
    unittest.main()
