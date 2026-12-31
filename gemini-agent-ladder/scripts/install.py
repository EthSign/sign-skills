#!/usr/bin/env python3
"""Install gemini-agent-ladder as an Antigravity plugin. Python 3.9+, stdlib only."""

from __future__ import annotations

import argparse
import contextlib
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import uuid

NAME = "gemini-agent-ladder"
PROFILES = ("ladder-scout", "ladder-worker", "ladder-deep-worker", "ladder-verifier")
VALID_MODEL_TIERS = frozenset({"inherit", "flash_lite", "flash", "pro"})
RESOURCES = (
    "SKILL.md",
    "agents/openai.yaml",
    "references/installation.md",
    "scripts/install.py",
    "assets/plugin.json",
    "assets/routing.md",
    *(f"assets/subagents/{name}.md" for name in PROFILES),
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalized(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse_agent_markdown(text: str, expected_name: str) -> dict[str, object]:
    """Validate YAML frontmatter and body of an Antigravity custom agent file."""
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        raise ValueError(f"Missing YAML frontmatter in {expected_name}")
    closing = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            closing = idx
            break
    if closing is None:
        raise ValueError(f"Unclosed YAML frontmatter in {expected_name}")

    fields: dict[str, object] = {}
    current_list_key: str | None = None
    for raw in lines[1:closing]:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key is not None:
            items = fields[current_list_key]
            assert isinstance(items, list)
            item = stripped[2:].strip().strip("'\"")
            if not item:
                raise ValueError(f"Empty list entry in {expected_name}")
            items.append(item)
            continue
        current_list_key = None
        if ":" not in raw:
            raise ValueError(f"Malformed frontmatter line in {expected_name}: {raw!r}")
        key, value = raw.split(":", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise ValueError(f"Empty frontmatter key in {expected_name}")
        if not value:
            fields[key] = []
            current_list_key = key
        elif value in ("true", "false"):
            fields[key] = value == "true"
        elif value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            fields[key] = [item.strip().strip("'\"") for item in inner.split(",") if item.strip()] if inner else []
        else:
            if (len(value) >= 2) and (value[0] == value[-1]) and value[0] in ("'", '"'):
                value = value[1:-1]
            fields[key] = value

    body = "\n".join(lines[closing + 1:]).strip()
    if not body:
        raise ValueError(f"Missing prompt body in {expected_name}")
    if fields.get("name") != expected_name:
        raise ValueError(f"Invalid agent name in {expected_name}: {fields.get('name')!r}")
    description = fields.get("description")
    if not isinstance(description, str) or not description.strip():
        raise ValueError(f"Missing description in {expected_name}")
    model = fields.get("model")
    if model is not None and (not isinstance(model, str) or model not in VALID_MODEL_TIERS):
        raise ValueError(
            f"Invalid model tier in {expected_name}: {model!r} "
            f"(Antigravity custom agents accept only: {', '.join(sorted(VALID_MODEL_TIERS))})"
        )
    if fields.get("subagent") is not True:
        raise ValueError(f"Expected subagent: true in {expected_name}")
    if "mainAgent" in fields and not isinstance(fields["mainAgent"], bool):
        raise ValueError(f"Invalid mainAgent flag in {expected_name}: {fields['mainAgent']!r}")
    return fields


def validate_plugin_manifest(data: bytes) -> None:
    try:
        manifest = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid bundled plugin.json: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError("Bundled plugin.json must be a JSON object")
    if manifest.get("name") != NAME:
        raise ValueError(f"Bundled plugin.json name must be {NAME!r}")
    for field in ("version", "description"):
        val = manifest.get(field)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"Bundled plugin.json missing non-empty {field!r}")


def is_link(path: Path) -> bool:
    """True for a symlink or Windows junction; False when the path does not exist."""
    try:
        attributes = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(attributes.st_mode) or bool(
        getattr(attributes, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def lock_file(descriptor: int) -> None:
    """Take a non-blocking OS lock; the system releases it if this process dies."""
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextlib.contextmanager
def exclusive(root: Path):
    """Lock this target, so a second installer cannot take over a live journal."""
    created = [directory for directory in (root, *root.parents) if not directory.exists()]
    root.mkdir(parents=True, exist_ok=True)
    lock = root / f"{NAME}.lock"
    if is_link(lock):
        raise ValueError(f"Refusing destination link or junction: {lock}")
    descriptor = os.open(lock, os.O_RDWR | os.O_CREAT, 0o666)
    try:
        try:
            lock_file(descriptor)
            # The previous holder may have deleted the file between our open and our lock.
            current = os.path.samestat(os.fstat(descriptor), os.stat(lock))
        except OSError:
            current = False
        if not current:
            raise RuntimeError(f"Another installer is already working on {root}")
        try:
            yield
        finally:
            if os.name != "nt":
                lock.unlink(missing_ok=True)  # While still locked, so nobody can lock the deleted file unnoticed.
    finally:
        os.close(descriptor)
        if os.name == "nt":
            with contextlib.suppress(OSError):  # Windows refuses this while another process has it open.
                lock.unlink()
        for directory in created:
            with contextlib.suppress(OSError):
                directory.rmdir()


@dataclass
class Layout:
    root: Path
    plugin: Path
    skill: Path

    @classmethod
    def make(cls, config_dir: str | None, project: str | None) -> Layout:
        # An empty value is usually an unset shell variable; it must not fall back to the personal target.
        for option, value in (("--config-dir", config_dir), ("--project", project)):
            if value is not None and not value.strip():
                raise ValueError(f"{option} must not be empty")
        if project is not None:
            proj = Path(project).expanduser().resolve()
            if not proj.is_dir():
                raise ValueError("--project must name an existing directory")
            root = proj / ".agents"
            if is_link(root):
                raise ValueError(f"Refusing destination link or junction: {root}")
        else:
            chosen = Path(config_dir).expanduser() if config_dir is not None else Path.home() / ".gemini" / "config"
            # Resolving first would hide a linked root from check().
            if is_link(chosen):
                raise ValueError(f"Refusing destination link or junction: {chosen}")
            root = chosen.resolve()
        if root == Path(root.anchor):
            raise ValueError("Target configuration directory cannot be a filesystem root")
        plugin = root / "plugins" / NAME
        return cls(root=root, plugin=plugin, skill=plugin / "skills" / NAME)

    def key(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def check(self, path: Path) -> None:
        """Check lexical containment and reject symlinks or junctions along the destination."""
        path.relative_to(self.root)
        current = path
        while True:
            if is_link(current):
                raise ValueError(f"Refusing destination link or junction: {current}")
            if current == self.root:
                break
            current = current.parent
        if not path.resolve().is_relative_to(self.root.resolve()):
            raise ValueError(f"Destination escapes the selected directory: {path}")
        if path.exists() and not path.is_file():
            raise ValueError(f"Expected a file: {path}")

    def desired(self, source: Path) -> dict[Path, bytes]:
        files: dict[Path, bytes] = {}
        for relative in RESOURCES:
            original = source / relative
            if not original.is_file() or original.is_symlink():
                raise ValueError(f"Missing or linked package resource: {original}")
            data = normalized(original.read_text(encoding="utf-8-sig")).encode("utf-8")
            files[self.skill / relative] = data

        plugin_json = files[self.skill / "assets/plugin.json"]
        validate_plugin_manifest(plugin_json)
        files[self.plugin / "plugin.json"] = plugin_json

        routing = files[self.skill / "assets/routing.md"]
        if not routing.decode("utf-8").strip():
            raise ValueError("Bundled routing rule is empty")
        files[self.plugin / "rules" / "AGENTS.md"] = routing

        for name in PROFILES:
            data = files[self.skill / f"assets/subagents/{name}.md"]
            parse_agent_markdown(data.decode("utf-8"), name)
            files[self.plugin / "agents" / f"{name}.md"] = data

        for path in files:
            self.check(path)
        return files

    def removal_targets(self) -> dict[Path, bytes]:
        paths = [self.skill / relative for relative in RESOURCES]
        paths.append(self.plugin / "plugin.json")
        paths.append(self.plugin / "rules" / "AGENTS.md")
        paths.extend(self.plugin / "agents" / f"{name}.md" for name in PROFILES)
        for path in paths:
            self.check(path)
        return dict.fromkeys(paths, b"")


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8") if path.exists() else ""


def validate_manifest(record: object, layout: Layout, desired: dict[Path, bytes]) -> dict[str, object]:
    if not isinstance(record, dict) or record.get("schema") != 1 or not isinstance(record.get("files"), dict):
        raise ValueError("Invalid ladder manifest")
    allowed = {layout.key(p) for p in desired}
    for key, value in record["files"].items():
        if key not in allowed or not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError(f"Invalid manifest entry: {key!r}")
        layout.check(layout.root / key)
    return {"schema": 1, "files": dict(record["files"])}


def load_manifest(path: Path, layout: Layout, desired: dict[Path, bytes]) -> dict[str, object]:
    layout.check(path)
    if not path.exists():
        return {"schema": 1, "files": {}}
    try:
        parsed = json.loads(read_text(path).lstrip("\ufeff"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unreadable ladder manifest: {exc}") from exc
    return validate_manifest(parsed, layout, desired)


class FileChanged(RuntimeError):
    """A destination no longer holds what the plan was based on."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"File changed during the operation and was left alone: {path}; rerun the same command")
        self.pending: list[Change] = []


def require_unchanged(path: Path, before: bytes | None) -> None:
    if (path.read_bytes() if path.exists() else None) != before:
        raise FileChanged(path)


ANY = object()


def write_atomic(path: Path, data: bytes, before: object = ANY) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        if before is not ANY:
            require_unchanged(path, before)  # As late as possible: after any backup and staging.
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def recover_ownership(journal: Path, manifest: Path, layout: Layout, desired: dict[Path, bytes]) -> set[str]:
    """Reconcile ownership after an interrupted operation without overwriting user files; return what was owned before it."""
    try:
        record = json.loads(read_text(journal))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid ladder transaction journal: {exc}") from exc
    if not isinstance(record, dict) or record.get("schema") != 1:
        raise ValueError("Invalid ladder transaction journal")
    before = validate_manifest(record.get("before"), layout, desired)
    after = validate_manifest(record.get("after"), layout, desired)
    before_files: dict[str, str] = before["files"]  # type: ignore[assignment]
    after_files: dict[str, str] = after["files"]  # type: ignore[assignment]

    owned: dict[str, str] = {}
    for key in before_files.keys() | after_files.keys():
        path = layout.root / key
        if not path.exists():
            continue
        current = digest(path.read_bytes())
        if key in after_files and current == after_files[key]:
            owned[key] = after_files[key]
        elif key in before_files:
            owned[key] = before_files[key]

    recovered = {"schema": 1, "files": owned}
    if owned:
        write_atomic(manifest, (json.dumps(recovered, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    else:
        manifest.unlink(missing_ok=True)
    journal.unlink()
    print("recovered: ownership from interrupted operation; user files were not replayed")
    return set(before_files)


@dataclass
class Change:
    path: Path
    data: bytes | None
    action: str
    before: bytes | None  # Content the plan was based on; None means the file did not exist.
    backup: bool = False


def prune_empty_managed_dirs(layout: Layout, managed: set[str]) -> None:
    """Remove directories that held managed files and are now empty; never look at any other directory."""
    directories: set[Path] = set()
    for key in managed:
        directory = (layout.root / key).parent
        while directory != layout.plugin.parent:
            directories.add(directory)
            directory = directory.parent
    for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
        if not is_link(directory):
            with contextlib.suppress(OSError):
                directory.rmdir()


def execute(changes: list[Change], layout: Layout, dry_run: bool) -> None:
    for index, change in enumerate(changes):
        layout.check(change.path)
        print(f"{'would ' if dry_run else ''}{change.action}: {change.path}")
        if dry_run:
            continue
        try:
            require_unchanged(change.path, change.before)
            if change.backup and change.before is not None:
                backup = change.path.with_name(f"{change.path.name}.{uuid.uuid4().hex[:12]}.bak")
                layout.check(backup)
                write_atomic(backup, change.before)
                print(f"backup: {backup}")
            if change.data is None:
                change.path.unlink(missing_ok=True)
            else:
                write_atomic(change.path, change.data, change.before)
        except FileChanged as exc:
            exc.pending = changes[index:]
            raise


def maintain(
    source: Path,
    layout: Layout,
    *,
    dry_run: bool = False,
    force: bool = False,
    verify: bool = False,
    uninstall: bool = False,
) -> int:
    # Read-only modes take no lock: they change nothing.
    with contextlib.nullcontext() if dry_run or verify else exclusive(layout.root):
        return _maintain(source, layout, dry_run=dry_run, force=force, verify=verify, uninstall=uninstall)


def _maintain(source: Path, layout: Layout, *, dry_run: bool, force: bool, verify: bool, uninstall: bool) -> int:
    desired = layout.removal_targets() if uninstall else layout.desired(source)
    manifest_path = layout.root / f"{NAME}.manifest.json"
    journal_path = layout.root / f"{NAME}.transaction.json"
    layout.check(manifest_path)
    layout.check(journal_path)

    previously_owned: set[str] = set()
    if journal_path.exists():
        if dry_run or verify:
            print("pending interrupted operation: run install or uninstall to recover ownership")
            return 1
        previously_owned = recover_ownership(journal_path, manifest_path, layout, desired)

    manifest = load_manifest(manifest_path, layout, desired)
    owned: dict[str, str] = dict(manifest["files"])  # type: ignore[arg-type]
    previously_owned |= owned.keys()
    changes: list[Change] = []
    issues: list[str] = []

    if verify:
        for path, expected in desired.items():
            if not path.exists() or path.read_bytes() != expected:
                issues.append(f"missing or different: {path}")
        for issue in issues:
            print(issue)
        if not issues:
            print(f"verified: installed Antigravity plugin matches this package ({layout.plugin})")
        return int(bool(issues))

    installed_source = source.resolve() == layout.skill.resolve()

    def is_own_source(path: Path) -> bool:
        return installed_source and path.is_relative_to(layout.skill)

    for path, expected in desired.items():
        key = layout.key(path)
        existing = path.read_bytes() if path.exists() else None
        managed = key in owned
        if uninstall:
            if not managed:
                continue
            if existing is None:
                owned.pop(key)
            elif digest(existing) == owned[key]:
                changes.append(Change(path, None, "remove", existing))
                owned.pop(key)
            else:
                issues.append(f"preserved customized file: {path}")
        elif existing == expected and managed and digest(existing) != owned[key] and is_own_source(path):
            # Running from the installed copy: the file is its own source, so a match proves nothing.
            issues.append(f"preserved customized file: {path}")
        elif existing == expected:
            print(f"unchanged: {path}")
            if managed:
                owned[key] = digest(expected)
        elif existing is None or (managed and digest(existing) == owned[key]):
            changes.append(Change(path, expected, "create" if existing is None else "update", existing))
            owned[key] = digest(expected)
        elif force:
            changes.append(Change(path, expected, "replace", existing, backup=True))
            owned[key] = digest(expected)
        else:
            issues.append(f"skipped conflicting or customized file: {path}")

    new_manifest = {"schema": 1, "files": owned}
    recorded = manifest_path.read_bytes() if manifest_path.exists() else None
    if owned:
        data = (json.dumps(new_manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
        if recorded != data:
            changes.append(Change(manifest_path, data, "record ownership", recorded))
    elif recorded is not None:
        changes.append(Change(manifest_path, None, "remove manifest", recorded))
    if uninstall:
        # The installed copy may be the script now running; keep it until last so an interrupted run can be repeated.
        script = layout.skill / "scripts/install.py"
        changes.sort(key=lambda change: change.path == script)

    for issue in issues:
        print(issue)

    if changes and not dry_run:
        journal = {"schema": 1, "before": manifest, "after": new_manifest}
        write_atomic(journal_path, (json.dumps(journal, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    try:
        execute(changes, layout, dry_run)
    except FileChanged as exc:
        # Files this run never wrote must not count as ours later, even if their bytes match the package.
        for change in exc.pending:
            key = layout.key(change.path)
            if key not in manifest["files"]:
                owned.pop(key, None)
        write_atomic(journal_path, (json.dumps(journal, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        raise
    if uninstall and not dry_run:
        prune_empty_managed_dirs(layout, previously_owned)
    if changes and not dry_run:
        journal_path.unlink()
    if not changes and not issues:
        print("no changes needed")
    return int(bool(issues))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group()
    target.add_argument(
        "--config-dir",
        help="Personal Antigravity config directory; defaults to ~/.gemini/config",
    )
    target.add_argument(
        "--project",
        help="Existing repository root for a project-scoped plugin under <project>/.agents/plugins/",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--verify", action="store_true", help="Static read-only verification; no model calls")
    action.add_argument("--uninstall", action="store_true", help="Remove only unmodified managed resources")
    parser.add_argument("--dry-run", action="store_true", help="Print planned changes without writing")
    parser.add_argument("--force", action="store_true", help="Replace conflicts with backups; install/update only")
    args = parser.parse_args(argv)
    if args.force and (args.verify or args.uninstall):
        parser.error("--force applies only to installation or updates")
    try:
        layout = Layout.make(args.config_dir, args.project)
        return maintain(
            Path(__file__).resolve().parents[1],
            layout,
            dry_run=args.dry_run,
            force=args.force,
            verify=args.verify,
            uninstall=args.uninstall,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
