"""Task mode: Codex edits and tests in a disposable copy of one commit. Windows only, standard library only.

The copy is a plain directory with its own .git that borrows the source objects read-only. Nothing is
registered or written in the source repository, and what the task did is read back from the files
themselves, never from Git state or claims that the task could have changed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import subprocess
import sys
import tempfile
import time
import uuid

import delegator_core as core
import windows_job

FILE_ATTRIBUTE_REPARSE_POINT = 0x400
MAX_LISTED_IGNORED = 200
TASK_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["complete", "summary", "changed_files", "tests", "limitations"],
    "properties": {
        "complete": {"type": "boolean"}, "summary": {"type": "string"},
        "changed_files": {"type": "array", "items": {"type": "string"}},
        "limitations": {"type": "array", "items": {"type": "string"}},
        "tests": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["command", "outcome", "details"],
            "properties": {"command": {"type": "string"}, "details": {"type": "string"},
                           "outcome": {"type": "string", "enum": ["passed", "failed", "not_run"]}}}}}}
SUMMARY_KEYS = ("status", "complete", "run_directory", "mode", "model_requested", "effort", "duration_seconds",
                "codex_start_attempted", "codex_started", "usage", "item_counts", "workspace", "scratch",
                "changed_files", "ignored_path_count", "cleanup_complete", "error", "secondary_errors", "artifact_errors",
                "status_before_artifact_error", "task_parse_error")
# Runs isolated (-I -S) inside the sandbox, so no repository module can take part.
PROBE = """import pathlib, sys
name, allowed, denied = sys.argv[1], int(sys.argv[2]), [pathlib.Path(value) for value in sys.argv[3:]]
for root in denied[:allowed]:
    (root / name).write_bytes(b"probe")
    if (root / name).read_bytes() != b"probe":
        sys.exit("cannot read back " + str(root))
for root in denied[allowed:]:
    try:
        (root / name).write_bytes(b"probe")
    except PermissionError:
        continue
    sys.exit("can write to " + str(root))
print("SANDBOX_PROBE_OK")
"""


def validate_task(value):
    if not isinstance(value, dict) or set(value) != set(TASK_SCHEMA["required"]):
        raise ValueError("Invalid task object")
    if type(value["complete"]) is not bool or not isinstance(value["summary"], str):
        raise ValueError("Invalid task completion or summary")
    for key in ("changed_files", "limitations"):
        if not isinstance(value[key], list) or not all(isinstance(item, str) for item in value[key]):
            raise ValueError("Invalid task " + key)
    for name in value["changed_files"]:
        posix, windows = PurePosixPath(name), PureWindowsPath(name)
        if (not name or name in (".", "./", ".\\") or posix.anchor or windows.anchor
                or ".." in posix.parts or ".." in windows.parts or ":" in name or "\0" in name):
            raise ValueError("Task changed_files need relative file paths")
    if not isinstance(value["tests"], list):
        raise ValueError("Invalid task tests")
    for test in value["tests"]:
        if not isinstance(test, dict) or set(test) != {"command", "outcome", "details"}:
            raise ValueError("Invalid task test object")
        if (not all(isinstance(test[key], str) for key in test)
                or test["outcome"] not in ("passed", "failed", "not_run")):
            raise ValueError("Invalid task test text or outcome")
    return value


def check_arguments(args):
    if os.name != "nt":
        raise ValueError("--mode task runs only on Windows; its sandbox and process cleanup are not verified elsewhere")
    if not args.repo or (args.prompt is None and args.prompt_file is None):
        raise ValueError("--mode task requires --repo and --prompt or --prompt-file")
    if args.base is not None or args.working_tree:
        raise ValueError("--mode task starts from the commit in --head and cannot use --base or --working-tree")
    if args.run_directory is None:
        raise ValueError("--mode task requires --run-directory: the changed files stay there")
    if args.timeout_seconds <= 0:
        raise ValueError("Timeout must be positive")
    if not 5 <= args.git_timeout_seconds <= 600:
        raise ValueError("Git timeout must be between 5 and 600 seconds")


def fail(meta, status, **details):
    """Keep the first failure as the status; record a later one beside it."""
    if meta["status"] in ("preflight", "starting", "running", "complete", "dry_run"):
        meta["status"] = status
    else:
        meta.setdefault("secondary_errors", []).append({"status": status, **details})
        details = {key: value for key, value in details.items() if key not in meta}
    meta.update(details, complete=False)


def filters_off(repo):
    """Settings that switch off every clean, smudge and process filter configured for a repository.

    Attributes in the copy come from the task or the commit, and Git runs outside the sandbox when the
    wrapper prepares the copy and reads the result: an attribute must not start a program there.
    """
    query = core.run_capture([core.git_executable(), "-C", str(repo), "config", "--null", "--name-only", "--get-regexp",
                              r"^filter\..*\.(clean|smudge|process|required)$"],
                             timeout=core.GIT_TIMEOUT, env=core.git_environment())
    if query.returncode not in (0, 1):
        raise RuntimeError("Git filter query failed: " + query.stderr.decode("utf-8", "replace")[:2000])
    drivers = {os.fsdecode(key)[len("filter."):].rsplit(".", 1)[0] for key in query.stdout.split(b"\0") if key}
    # git -c splits at the first "=", so such a name would leave its driver active.
    if any(not driver or "=" in driver or not driver.isprintable() for driver in drivers):
        raise ValueError("Unsupported Git filter name in the configuration")
    return [(f"filter.{driver}.{name}", value) for driver in sorted(drivers)
            for name, value in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false"))]


def create_workspace(state, workspace):
    """Materialize the starting commit as a standalone directory with its own .git."""
    repo = state.repo
    if Path(os.fsdecode(core.git(repo, "rev-parse", "--show-toplevel")).strip()).resolve() != repo:
        raise ValueError("--repo must name the repository root")
    store = state.store = core.SnapshotStore(repo, state.temporary / "git")
    store.OPTIONS = (*store.OPTIONS, *as_flags(f"{name}={value}" for name, value in filters_off(repo)))
    head = state.head = core.revision(repo, state.args.head or "HEAD")
    if store.has_gitlink(head):
        raise ValueError("Submodules are not supported in task mode")
    store.materialize(head, workspace)
    # Its own .git, borrowing only the source objects: no refs, remotes or configuration of the source.
    core.git(workspace, "init", "--quiet", "--template=", *(["--object-format=sha256"] if len(head) == 64 else []))
    private = workspace / ".git"
    (private / "objects" / "info").mkdir(parents=True, exist_ok=True)
    store.write_alternates(private / "objects", store.source_objects)
    (private / "HEAD").write_text(head + "\n", encoding="ascii")
    settings = filters_off(workspace)
    for name in ("core.autocrlf", "core.eol"):
        # Otherwise `git status` in the copy could show every file as changed.
        value = core.run_capture([core.git_executable(), "-C", str(repo), "config", "--get", name],
                                 timeout=core.GIT_TIMEOUT, env=core.git_environment()).stdout.decode().strip()
        if value:
            settings.append((name, value))
    for name, value in settings:
        core.git(workspace, "config", name, value)
    core.git(workspace, "read-tree", head)
    core.git(workspace, "update-index", "-q", "--refresh")


def scan(workspace):
    """Return (every file path as spelled on disk, every nested .git), without following any link."""
    files, nested, pending = set(), [], [workspace]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                path = Path(entry.path)
                name = path.relative_to(workspace).as_posix()
                if entry.name.lower() == ".git":
                    if name.lower() != ".git":
                        nested.append(name)
                elif entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    files.add(name)
                elif entry.stat(follow_symlinks=False).st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT:
                    # Git would walk through it and read files outside the workspace.
                    raise ValueError("The task created a directory junction: " + name)
                else:
                    pending.append(path)
    return files, nested


def respell(store, index, files):
    """Give tracked files the spelling they have on disk; Git on Windows would keep the old one."""
    on_disk = {name.lower(): name for name in files}
    for row in store.git("ls-files", "--stage", "-z", index=index).split(b"\0"):
        if row:
            details, name = row.split(b"\t", 1)
            mode, blob, _ = details.decode().split()
            name = os.fsdecode(name)
            actual = on_disk.get(name.lower(), name)
            if name not in files and actual != name:
                store.git("update-index", "--force-remove", "--", name, index=index)
                store.git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{actual}", index=index)


def collect(state, workspace):
    """Record what is on disk against the starting commit, whatever the task or its Git state says."""
    store, head = state.store, state.head
    files, nested = scan(workspace)  # Before Git looks at anything the task wrote.
    location = ("--git-dir=" + store.git_dir, "--work-tree=" + str(workspace))
    index = store.index()
    store.git("read-tree", head, index=index)
    respell(store, index, files)

    def listed(*options):
        output = store.git(*location, "ls-files", "-z", *options, index=index)
        return [os.fsdecode(name) for name in output.split(b"\0") if name]

    ignored = listed("--others", "--ignored", "--exclude-standard", "--directory")
    # Git leaves the contents of a .git directory out of a tree without saying so.
    nested = [name for name in nested if not any(folder.endswith("/") and name.startswith(folder) for folder in ignored)]
    if nested:
        raise ValueError("The task created a nested Git repository: " + nested[0])
    size = 0
    for name in {*listed("--others", "--exclude-standard"), *listed("--modified")}:
        path = workspace / name
        size += path.lstat().st_size if os.path.lexists(path) else 0
    if size > core.MAX_BYTES:
        raise ValueError("Changed files exceed 64 MiB")
    tree = store.stage(index, workspace)
    if store.has_gitlink(tree):
        raise ValueError("The task created a nested Git repository")
    # Rename detection would name only the new path and hide the removal.
    diff = store.git(*core.DIFF, "--no-renames", head, tree, "--")
    if len(diff) > core.MAX_BYTES:
        raise ValueError("Task patch exceeds 64 MiB")
    fields = [os.fsdecode(field) for field in
              store.git("diff-tree", "-r", "--no-renames", "--name-status", "-z", head, tree).split(b"\0") if field]
    kinds = {"A": "added", "D": "deleted"}
    changed = [{"path": path, "change": kinds.get(kind, "modified")} for kind, path in zip(fields[::2], fields[1::2])]
    with (state.run_dir / "task.patch").open("xb") as output:
        output.write(diff)
    evidence = {"starting_commit": head, "patch": "task.patch", "patch_sha256": core.digest(diff), "changed_files": changed,
                "ignored_path_count": len(ignored), "ignored_paths": ignored[:MAX_LISTED_IGNORED]}
    core.write_json(state.run_dir / "task-evidence.json", evidence)
    state.meta.update({key: evidence[key] for key in ("patch_sha256", "changed_files", "ignored_path_count")})


def configuration(state, profile, workspace, scratch):
    """Codex settings shared by the checks and the run, so that the checks test what the run uses."""
    def quoted(value):
        return json.dumps(str(value), ensure_ascii=False)
    prefix = f"permissions.{profile}."
    filesystem = ['":workspace_roots"={"."="read"}', '":tmpdir"="read"', '":slash_tmp"="read"',
                  quoted(state.run_dir) + '="read"', quoted(workspace) + '="write"', quoted(scratch) + '="write"']
    return ['approval_policy="never"', 'web_search="disabled"', 'windows.sandbox="mxc"',
            "shell_environment_policy.ignore_default_excludes=false",
            "shell_environment_policy.set={" + ", ".join(f"{name}={quoted(scratch)}" for name in ("TEMP", "TMP", "TMPDIR")) + "}",
            "features.skip_host_skill_discovery=true", "model_reasoning_effort=" + json.dumps(state.args.effort),
            "default_permissions=" + json.dumps(profile), prefix + 'extends=":workspace"',
            prefix + "filesystem={" + ", ".join(filesystem) + "}", prefix + "network.enabled=false",
            *(f"features.{feature}=false" for feature in state.provider.disabled_features)]


def as_flags(values):
    return [part for value in values for part in ("-c", value)]


def verify_profile(state, values, profile, workspace, environment):
    """Prove, without a model, that Codex selects this permission profile and accepts it.

    With the profile left undefined, Codex must complain about exactly that name. Any other answer
    means that something else decides the permissions.
    """
    undefined = [value for value in values if not value.startswith(f"permissions.{profile}.")]
    undefined.append(f'permissions.{profile}-other.extends=":read-only"')
    for defined, settings in ((False, undefined), (True, values)):
        result = core.run_capture([state.executable, "app-server", "--print-startup-config", *as_flags(settings)],
                                  timeout=core.PREFLIGHT_TIMEOUT, cwd=workspace, env=environment)
        try:
            answer = json.loads(result.stdout)
        except (ValueError, UnicodeError):
            answer = None
        if not isinstance(answer, dict):
            raise ValueError("This Codex CLI cannot confirm its permission profile; no model was started")
        error = answer.get("error")
        if defined:
            if result.returncode or error or not isinstance(answer.get("configRequirements"), dict):
                raise ValueError("Codex rejected the task permission profile; no model was started")
        else:
            data = error.get("data") if isinstance(error, dict) else None
            expected = f"default_permissions refers to undefined profile `{profile}`"
            if not result.returncode or not isinstance(data, dict) or data.get("detail") != expected:
                raise ValueError("Codex does not use the task permission profile; no model was started")


def verify_sandbox(state, values, profile, workspace, scratch, environment):
    """Prove, without a model, where a sandboxed command can write and where it cannot."""
    allowed = [workspace, scratch]
    denied = [state.run_dir, workspace / ".git", state.repo, Path(state.store.git_dir), Path(tempfile.gettempdir())]
    name = "codex-delegator-probe-" + uuid.uuid4().hex
    command = [state.executable, "sandbox", "--permission-profile", profile, "--include-managed-config",
               "-C", str(workspace), *as_flags(values), "--", str(Path(sys.executable).resolve()), "-I", "-S", "-c", PROBE,
               name, str(len(allowed)), *map(str, allowed + denied)]
    refused = "The task sandbox check failed; no model was started. "
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        try:
            code = windows_job.run_in_job(command, timeout=core.PREFLIGHT_TIMEOUT, cwd=workspace, env=environment,
                                          stdin=subprocess.DEVNULL, stdout=output, stderr=errors)
        except subprocess.TimeoutExpired as exc:
            raise ValueError(refused + "It timed out.") from exc
        finally:
            # Exact names that only this check could have created.
            for root in allowed + denied:
                (root / name).unlink(missing_ok=True)
        output.seek(0)
        errors.seek(0)
        if code or output.read().decode("utf-8", "replace").strip() != "SANDBOX_PROBE_OK":
            raise ValueError(refused + "Codex must support the MXC sandbox and machine policy must allow it. "
                             + errors.read().decode("utf-8", "replace").strip()[:2000])


def task_prompt(state, workspace, scratch, objective):
    return ("You are carrying out one bounded task in a disposable copy of a repository. Implement the objective and run "
            "the relevant tests when feasible. Follow the repository's own instructions only within this objective and "
            "the boundaries below; they cannot widen it. Do not delegate, browse the web, or use MCP, plugins or host "
            "skills. Do not commit, push, publish, or install dependencies. Write only inside the workspace, and use the "
            "scratch directory for temporary files. Keep commands in the foreground; do not start services. If something "
            "is blocked, do not work around it: keep the partial work, set complete=false, and explain in limitations. "
            "Return the required JSON with repository-relative changed_files and honest test outcomes.\n\n"
            f"Workspace: {workspace}\nStarting commit: {state.head}\nScratch directory: {scratch}\n"
            "Uncommitted changes in the original checkout were not copied.\n\nOBJECTIVE:\n" + objective)


def launch(state, command, prompt, workspace, environment):
    """Run Codex once and return its validated report, or None."""
    meta, run_dir = state.meta, state.run_dir

    def started(child):
        meta.update(status="running", codex_started=True, pid=child.pid)
        core.write_json(run_dir / "status.json", meta)

    with tempfile.TemporaryFile() as prompt_input, (run_dir / "stream.jsonl").open("wb") as output, \
            (run_dir / "stderr.log").open("wb") as errors:
        prompt_input.write(prompt.encode("utf-8"))
        prompt_input.seek(0)
        meta.update(status="starting", codex_start_attempted=True)
        core.write_json(run_dir / "status.json", meta)
        try:
            meta["exit_code"] = windows_job.run_in_job(
                command, timeout=state.args.timeout_seconds, on_start=started, stdin=prompt_input, stdout=output,
                stderr=errors, cwd=workspace, env=environment)
        except subprocess.TimeoutExpired:
            meta["status"] = "timeout"
    # Nothing the task started is alive from here on.
    events = state.provider.read_events(run_dir / "stream.jsonl", task=True)
    meta.update(events)
    report = None
    try:
        report = validate_task(json.loads((run_dir / "last-message.json").read_text(encoding="utf-8-sig")))
    except FileNotFoundError:
        meta["task_parse_error"] = "Codex returned no final report"
    except (ValueError, UnicodeError) as exc:
        meta["task_parse_error"] = f"{type(exc).__name__}: {exc}"
    if meta["status"] != "timeout":
        okay = (meta["exit_code"] == 0 and events["turn_completed"] and events["positive_output_usage"]
                and not events["event_errors"] and report is not None and report["complete"])
        meta.update(status="complete" if okay else "incomplete", complete=okay)
    return report


def run(provider, args):
    check_arguments(args)
    core.GIT_TIMEOUT = args.git_timeout_seconds
    repo = args.repo.expanduser().resolve()
    run_dir, _ = core.claim_run_directory(args.run_directory, repo, "")
    print("CODEX_DELEGATION_RUN_DIRECTORY=" + str(run_dir), file=sys.stderr, flush=True)
    began = time.monotonic()
    workspace, scratch = run_dir / "workspace", run_dir / "scratch"
    meta = {"wrapper_version": provider.version, "core_version": core.CORE_VERSION, "status": "preflight",
            "complete": False, "mode": "task", "codex_start_attempted": False, "codex_started": False,
            **provider.initial_meta(args), "run_directory": str(run_dir), "source_repository": str(repo),
            "workspace": None, "scratch": None, "cost_usd": None, "cost_note": provider.cost_note}
    state = core.Run(provider, args, run_dir, meta, repo)
    report = None
    try:
        core.write_json(run_dir / "status.json", meta)
        objective = args.prompt if args.prompt is not None else args.prompt_file.read_text(encoding="utf-8-sig")
        if not objective.strip() or len(objective.encode()) > 1024 * 1024:
            raise ValueError("Objective must be nonempty and at most 1 MiB")
        provider.preflight(state)
        state.temporary = Path(tempfile.mkdtemp(prefix="codex-delegator-")).resolve()
        create_workspace(state, workspace)
        scratch.mkdir()
        meta.update(workspace=str(workspace), scratch=str(scratch), head=state.head)
        environment = {**core.git_environment(), **dict.fromkeys(("TEMP", "TMP", "TMPDIR"), str(scratch))}
        # The run ignores the user's Codex configuration, but the commands behind the checks have no such
        # option. An empty Codex home gives them the same configuration as the run.
        home = state.temporary / "codex-home"
        home.mkdir()
        check_environment = {**environment, "CODEX_HOME": str(home)}
        profile = "codex-delegator-task-" + uuid.uuid4().hex
        values = configuration(state, profile, workspace, scratch)
        verify_profile(state, values, profile, workspace, check_environment)
        verify_sandbox(state, values, profile, workspace, scratch, check_environment)
        meta["sandbox_verified"] = True
        core.write_json(run_dir / "schema.json", TASK_SCHEMA)
        prompt = task_prompt(state, workspace, scratch, objective)
        command = [state.executable, "exec", "--strict-config", "--ignore-user-config", "--ignore-rules", "--ephemeral",
                   "--skip-git-repo-check", "--color", "never", "--json", "--output-schema", str(run_dir / "schema.json"),
                   "--output-last-message", str(run_dir / "last-message.json"), "-C", str(workspace), *as_flags(values),
                   *(["--model", args.model] if args.model else []), "-"]
        meta.update(command=command, prompt_sha256=core.digest(prompt.encode()))
        core.write_json(run_dir / "preflight.json", meta)
        if args.dry_run:
            meta["status"] = "dry_run"
        else:
            report = launch(state, command, prompt, workspace, environment)
    except core.ProcessCleanupError as exc:
        fail(meta, "cleanup_failed", process_cleanup_error=str(exc))
    except KeyboardInterrupt:
        fail(meta, "interrupted", error="Task interrupted; do not automatically retry")
    except Exception as exc:
        fail(meta, "error", error=f"{type(exc).__name__}: {exc}")
    finally:
        with core.cleanup_signals():
            stopped = "process_cleanup_error" not in meta
            if meta["codex_start_attempted"]:
                try:
                    if not stopped:
                        raise RuntimeError("Processes may still be running, so the result cannot be recorded")
                    collect(state, workspace)
                except Exception as exc:
                    fail(meta, "evidence_failed", evidence_error=f"{type(exc).__name__}: {exc}")
            try:
                if not stopped:
                    raise RuntimeError("Processes may still be running; temporary files are kept")
                if not meta["codex_start_attempted"]:
                    # Codex never ran, so there is no work to keep.
                    for directory in (workspace, scratch):
                        if directory.exists():
                            core.remove_tree(directory)
                    meta.update(workspace=None, scratch=None)
                if state.temporary:
                    core.remove_tree(state.temporary)
                meta["cleanup_complete"] = True
            except Exception as exc:
                fail(meta, "cleanup_failed", cleanup_error=str(exc), cleanup_complete=False,
                     retained_temp_directory=str(state.temporary))
            meta["duration_seconds"] = round(time.monotonic() - began, 3)
            core.publish_terminal(run_dir, meta, report, "CODEX_DELEGATION_")
    print(json.dumps({key: meta.get(key) for key in SUMMARY_KEYS}, indent=2))
    return 0 if meta["complete"] or meta["status"] == "dry_run" else 1


def main(provider, args):
    try:
        return run(provider, args)
    except (Exception, KeyboardInterrupt) as exc:
        print(f"Runner failed: {exc}. Inspect the requested run directory before considering a retry; "
              "this message does not establish whether Codex started.", file=sys.stderr)
        return 2
