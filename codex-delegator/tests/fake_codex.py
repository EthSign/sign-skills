"""Offline Codex CLI fixture, invoked only by test_runner.py; never calls a model."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HELP = ("--ignore-user-config --ignore-rules --ephemeral --output-schema --json --strict-config "
        "--sandbox --output-last-message --skip-git-repo-check")
mode = os.environ.get("DELEGATOR_TEST_MODE", "success")
args = sys.argv[1:]
if args == ["exec", "--help"]:
    print(HELP)
    sys.exit(0)
if args == ["--version"]:
    if mode == "preflight_hang":
        # A grandchild inheriting stdout must not extend the bounded preflight.
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        time.sleep(30)
    print("codex-cli 0.0.0-offline")
    sys.exit(0)
if args == ["login", "status"]:
    sys.exit(0 if os.environ.get("DELEGATOR_TEST_AUTH", "1") == "1" else 1)
if args[0] == "app-server":
    assert not list(Path(os.environ["CODEX_HOME"]).iterdir())  # No user configuration, as in the run.
    # Task mode asks twice: once with its permission profile left undefined, once with it defined.
    settings = dict(value.split("=", 1) for flag, value in zip(args, args[1:]) if flag == "-c")
    profile = json.loads(settings["default_permissions"])
    defined = any(key.startswith(f"permissions.{profile}.") for key in settings)
    if mode == "profile_unstructured":
        print("unknown option")
        sys.exit(1)
    if not defined and mode != "profile_ignored":
        print(json.dumps({"error": {"data": {"detail": f"default_permissions refers to undefined profile `{profile}`"}}}))
        sys.exit(1)
    if defined and mode == "profile_rejected":
        print(json.dumps({"error": {"data": {"detail": "unsupported"}}}))
        sys.exit(1)
    print(json.dumps({"configRequirements": {}}))
    sys.exit(0)
if args[0] == "sandbox" and "--permission-profile" in args:
    if mode == "task_sandbox_blocked":
        print("blocked by policy", file=sys.stderr)
        sys.exit(1)
    if mode == "task_sandbox_open":
        # No sandbox at all: run the real probe, which must notice.
        sys.exit(subprocess.run(args[args.index("--") + 1:]).returncode)
    print("SANDBOX_PROBE_OK")
    sys.exit(0)
if args[0] == "sandbox":
    # Stands in for the sandboxed shell that the Windows preflight runs in its own directory.
    if mode == "sandbox_blocked":
        print("rejected: blocked by policy", file=sys.stderr)
        sys.exit(1)
    if mode == "sandbox_hang":
        time.sleep(30)
    if mode == "sandbox_writable":
        Path("written.txt").write_text("x", encoding="utf-8")
    if mode != "sandbox_silent":
        print(Path("evidence.txt").read_text(encoding="ascii"))
        print({"sandbox_writable": "written", "sandbox_write_error": "failed: disk full"}.get(mode, "denied"))
    sys.exit(0)
assert args[0] == "exec", args
if mode == "no_stdin":
    time.sleep(30)
sys.stdin.reconfigure(encoding="utf-8")  # The wrapper sends UTF-8; Windows defaults to the ANSI code page.
prompt = sys.stdin.read()
if os.environ.get("DELEGATOR_TEST_PROMPT_COPY"):
    Path(os.environ["DELEGATOR_TEST_PROMPT_COPY"]).write_text(prompt, encoding="utf-8")
print(json.dumps({"type": "thread.started", "thread_id": "offline-fixture"}), flush=True)
task = any(value.startswith("default_permissions=") for value in args)
if task:
    here = Path.cwd()
    assert here == Path(args[args.index("-C") + 1])
    assert not [name for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE") if name in os.environ]
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    if mode == "task_rename":
        (here / "a.txt").rename(here / "renamed.txt")
    else:
        (here / "a.txt").write_text("implemented\n", encoding="utf-8")
        (here / "new 测试.bin").write_bytes(b"\x00\xffnew\n")
    if mode == "task_case":
        (here / "Sub").rename(here / "sub")
        (here / "sub" / "Widget.txt").rename(here / "sub" / "widget.txt")
    if mode == "task_junction":
        (here / ".gitignore").write_text("linked\n", encoding="utf-8")
        subprocess.run(["cmd", "/c", "mklink", "/J", "linked", os.environ["DELEGATOR_TEST_OUTSIDE"]],
                       check=True, stdout=subprocess.DEVNULL)
    if mode == "task_ignored":
        (here / ".gitignore").write_text("hidden*\n", encoding="utf-8")
        (here / "hidden.txt").write_text("not in the patch", encoding="utf-8")
    if mode == "task_git_state":
        # Everything a task could do to its own Git state to hide an edit.
        subprocess.run([*git, "update-index", "--assume-unchanged", "a.txt"], check=True)
        subprocess.run([*git, "commit", "--quiet", "--allow-empty", "-m", "moved"], check=True)
        with (here / ".git" / "info" / "exclude").open("a", encoding="utf-8") as exclude:
            exclude.write("new*\n")
    if mode == "task_nested":
        (here / "inner").mkdir()
        subprocess.run([*git, "init", "--quiet", "inner"], check=True)
    if mode == "task_filter":
        (here / ".gitattributes").write_text("* filter=trap\n", encoding="utf-8")
    if mode == "task_background":
        # The parent exits at once, so the parent chain to this writer is broken.
        writer = ("import time, pathlib\nfor i in range(200):\n"
                  "    pathlib.Path('ticks.txt').write_text(str(i)); time.sleep(0.05)")
        subprocess.run([sys.executable, "-c", "import subprocess, sys; "
                        f"subprocess.Popen([sys.executable, '-c', {writer!r}])"], check=True)
        while not (here / "ticks.txt").exists():
            time.sleep(0.05)
    print(json.dumps({"type": "item.completed", "item": {"type": "file_change"}}), flush=True)
    if mode == "task_timeout":
        time.sleep(30)
if mode == "review_file_change":
    print(json.dumps({"type": "item.completed", "item": {"type": "file_change"}}), flush=True)
if mode == "timeout_partial":
    destination = Path(sys.argv[sys.argv.index("--output-last-message") + 1])
    destination.write_text(json.dumps({"complete": False, "summary": "Partial evidence",
                                      "findings": [], "limitations": ["Not finished"]}), encoding="utf-8")
    print('{"type":', end="", flush=True)
if mode in ("timeout", "timeout_partial"):
    time.sleep(30)
if mode == "held":
    # Stays running until the test releases it, then succeeds.
    release, deadline = Path(os.environ["DELEGATOR_TEST_RELEASE"]), time.monotonic() + 30
    while not release.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
if mode == "malformed":
    print("not JSON", flush=True)
if mode == "null_item":
    print(json.dumps({"type": "item.completed", "item": None}), flush=True)
if mode == "failed":
    print(json.dumps({"type": "turn.failed", "error": {"message": "fixture failure"}}))
if mode == "unexpected":
    print(json.dumps({"type": "item.completed", "item": {"type": "mcp_tool_call"}}))
print(json.dumps({"type": "item.completed", "item": {"type": "command_execution"}}))
if mode != "missing_turn":
    print(json.dumps({"type": "turn.completed", "usage": {
        "input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 0 if mode == "zero_usage" else 50}}))
if mode == "source_changed":
    Path(os.environ["DELEGATOR_TEST_SOURCE"]).write_text("changed during review", encoding="utf-8")
if mode == "source_committed":
    # HEAD moves while the working tree's content stays exactly as it was frozen.
    for command in (["add", "--all"], ["commit", "--quiet", "-m", "committed during review"]):
        subprocess.run(["git", "-C", os.environ["DELEGATOR_TEST_COMMIT"], *command], check=True)
if mode != "missing_final":
    result = {"complete": mode != "partial", "summary": "Offline fixture", "findings": [], "limitations": []}
    if task:
        result = {"complete": mode != "partial", "summary": "Offline task", "changed_files": ["a.txt"], "limitations": [],
                  "tests": [{"command": "fixture", "outcome": "passed", "details": ""}]}
    if mode == "many_findings":
        result["findings"] = [{"priority": "P2", "file": "a.txt", "line": i + 1,
                               "title": "Fixture", "body": "Fixture only"} for i in range(12)]
    if mode == "read_snapshot":
        # Report what the code-grounded snapshot actually contains.
        snapshot = next(line.split(": ", 1)[1] for line in prompt.splitlines() if line.startswith("Snapshot: "))
        result["summary"] = (Path(snapshot) / "a.txt").read_text(encoding="utf-8")
    if mode in ("list_snapshot", "git_in_snapshot"):
        snapshot = Path(next(line.split(": ", 1)[1] for line in prompt.splitlines() if line.startswith("Snapshot: ")))
    if mode == "list_snapshot":
        files = [path for path in sorted(snapshot.rglob("*")) if path.is_file() and ".git" not in path.relative_to(snapshot).parts]
        result["summary"] = json.dumps({
            "files": {path.relative_to(snapshot).as_posix(): path.read_text(encoding="utf-8") for path in files},
            "executable": [path.relative_to(snapshot).as_posix() for path in files if path.stat().st_mode & 0o100]})
    if mode == "git_in_snapshot":
        # What a sandboxed reviewer can learn by running read-only Git inside the snapshot.
        def inspect(*command):
            return subprocess.run(["git", "-C", str(snapshot), *command], check=True, capture_output=True, text=True).stdout
        result["summary"] = json.dumps({
            "log": inspect("log", "--format=%s").splitlines(),
            "status": inspect("status", "--short").splitlines(),
            "show_base": inspect("show", "HEAD~1:a.txt"),
            "remotes": inspect("remote").splitlines(),
            "refs": inspect("for-each-ref", "--format=%(refname)").splitlines(),
            "git_directory_inside_snapshot": Path(inspect("rev-parse", "--absolute-git-dir").strip()).resolve()
                                             == (snapshot / ".git").resolve()})
    if mode == "surrogate":
        # A lone surrogate is valid JSON but cannot be encoded as UTF-8 text.
        result["summary"] = "looks fine \ud83d"
    if mode == "git_environment":
        result["summary"] = ",".join(sorted(key for key in os.environ if key in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE")))
    if mode == "document_finding":
        result["findings"] = [
            {"priority": "P2", "file": "", "line": 0, "title": "Document claim", "body": "No code location"},
            {"priority": "P3", "file": "a.txt", "line": 1, "title": "Code evidence", "body": "Fixture only"}]
    destination = Path(sys.argv[sys.argv.index("--output-last-message") + 1])
    destination.write_text("{}" if mode == "invalid_final" else json.dumps(result), encoding="utf-8")
sys.exit(4 if mode == "nonzero" else 0)
