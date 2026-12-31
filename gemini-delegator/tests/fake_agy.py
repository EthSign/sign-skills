"""Offline Antigravity CLI (agy) fixture, invoked only by test_runner.py; never calls a model."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HELP = ("Usage of agy:\n  --agent  --settings  --json-schema  --output-format  --print-timeout  --model  "
        "--disable-slash-commands  --dangerously-skip-permissions")
MODELS = ("gemini-4-neon-high\tGemini 4 Neon (High)\ngemini-4-neon-medium\tGemini 4 Neon (Medium)\n"
          "gemini-4-carbon-high\tGemini 4 Carbon (High)\ngemini-4-hydrogen-low\tGemini 4 Hydrogen (Low)\n"
          "gemini-pro-orchestrator\tOrchestrator (Carbon)\nclaude-opus-5-5-high\tClaude Opus 5.5 (High)")
CONVERSATION = "offline-fixture-conversation"
mode = os.environ.get("DELEGATOR_TEST_MODE", "success")
args = sys.argv[1:]


def emit(kind, body, **extra):
    print(json.dumps({"event": kind, **extra, kind: body}), flush=True)


if args == ["--help"]:
    # The real CLI prints its usage on stderr.
    print(HELP, file=sys.stderr)
    sys.exit(0)
if args == ["--version"]:
    if mode == "preflight_hang":
        # A grandchild inheriting stdout must not extend the bounded preflight.
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        time.sleep(30)
    print("0.0.0-offline")
    sys.exit(0)
if args == ["models"]:
    print("Fetching available models...", file=sys.stderr)
    if os.environ.get("DELEGATOR_TEST_AUTH", "1") != "1":
        sys.exit(1)
    print(MODELS)
    sys.exit(0)
if args[:2] == ["conversations", "clean"]:
    assert args[2] == "--yes", args
    if os.environ.get("DELEGATOR_TEST_CLEAN_LOG"):
        with open(os.environ["DELEGATOR_TEST_CLEAN_LOG"], "a", encoding="utf-8") as log:
            log.write(" ".join(args[3:]) + "\n")
    if mode == "clean_fails":
        print('Error: conversation "' + args[3] + '" not found', file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
if len(args) == 3 and args[0] == "--settings" and args[2] == "agents":
    # Like the real CLI: unknown settings are rejected, and project agents load only in a trusted workspace.
    settings = json.loads(Path(args[1]).read_text(encoding="utf-8"))
    if mode == "settings_rejected" or set(settings) - {"trustedWorkspaces", "permissions"}:
        print('Error: --settings: unknown setting "fixture"', file=sys.stderr)
        sys.exit(1)
    trusted = [Path(entry).resolve() for entry in settings.get("trustedWorkspaces", [])]
    if mode != "agent_missing" and Path.cwd().resolve() in trusted:
        for definition in sorted(Path(".agents", "agents").glob("*.md")):
            front = definition.read_text(encoding="utf-8").split("---", 2)[1]
            print(next(line.split(": ", 1)[1] for line in front.splitlines() if line.startswith("name: ")))
    sys.exit(0)

assert "--agent" in args and "-p" not in args and "--print" not in args, args
option = lambda flag: args[args.index(flag) + 1]
assert option("--output-format") == "stream-json", args
schema = json.loads(Path(option("--json-schema")).read_text(encoding="utf-8"))
if mode == "no_stdin":
    time.sleep(30)
prompt = sys.stdin.read()
START_ERROR = ('invalid model selection (--model "fixture" --effort ""): model fixture is not recognized as a known '
               "model or custom model in settings")


def start_failure(**changes):
    # What agy 1.5.31 wrote when it failed while starting: one error result and nothing else.
    body = {"conversation_id": "", "status": "ERROR", "response": "", "error": START_ERROR, "duration_seconds": 0,
            "num_turns": 0, "finished_reason": "error",
            "usage": {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 0}}
    body.update(changes)
    emit("result", body)
    print("error: " + START_ERROR, file=sys.stderr)
    sys.exit(1)


if mode == "startup_error":
    # Fails every time, or only as often as the counter file says, so a restart can be seen to succeed.
    counter = os.environ.get("DELEGATOR_TEST_START_FAILURES")
    left = int(Path(counter).read_text(encoding="ascii")) if counter else 1
    if left > 0:
        if counter:
            Path(counter).write_text(str(left - 1), encoding="ascii")
        start_failure()
if mode == "startup_error_after_tokens":
    start_failure(usage={"input_tokens": 12, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 12})
if mode == "startup_error_with_conversation":
    start_failure(conversation_id=CONVERSATION)
if mode == "startup_error_after_a_turn":
    start_failure(num_turns=1)
if mode == "dies_without_result":
    print("warning: fixture noise\nerror: fixture crash before any event\nFix: unrelated advice", file=sys.stderr)
    sys.exit(1)
if os.environ.get("DELEGATOR_TEST_PROMPT_COPY"):
    Path(os.environ["DELEGATOR_TEST_PROMPT_COPY"]).write_text(prompt, encoding="utf-8")
if mode == "option_like_id":
    CONVERSATION = "--all"
if mode != "missing_init":
    emit("init", {"model": "claude-opus-5-5-high" if mode == "wrong_model" else option("--model") if "--model" in args else None,
                  "cwd": os.getcwd(), "agent": None if mode == "wrong_agent" else option("--agent"),
                  "tools": ["read_file", "run_command", "write_to_file", "search_web"],
                  "permission_mode": "request-review"}, conversation_id=CONVERSATION)
if mode == "startup_error_after_init":
    # The same error result, but a session had begun: it has an agent, a model and a conversation.
    start_failure()
emit("step_update", {"conversation_id": CONVERSATION, "step_index": 0, "state": "DONE", "step_type": "user_input"})


def labelled(name):
    return next(line.split(": ", 1)[1] for line in prompt.splitlines() if line.startswith(name + ": "))


result = {"complete": mode != "partial", "summary": "Offline fixture", "findings": [], "limitations": []}
if os.environ.get("DELEGATOR_TEST_ANSWER"):
    # The answer a caller's own schema asked for, fitting or not.
    result = json.loads(os.environ["DELEGATOR_TEST_ANSWER"])
if mode == "timeout_partial":
    # A result followed by a hang: the wrapper must keep the timeout and the partial evidence.
    emit("result", {"conversation_id": CONVERSATION, "status": "SUCCESS", "response": "", "num_turns": 1,
                    "structured_output": {"complete": False, "summary": "Partial evidence",
                                          "findings": [], "limitations": ["Not finished"]},
                    "usage": {"input_tokens": 100, "output_tokens": 50}})
    print('{"event":', end="", flush=True)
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
    print(json.dumps({"event": "step_update", "step_update": None}), flush=True)
if mode == "unexpected":
    emit("step_update", {"conversation_id": CONVERSATION, "step_index": 1, "state": "DONE", "step_type": "tool",
                         "tool_name": "run_command", "tool_info": {"name": "run_command"}})
if mode in ("dangling_tool", "unknown_state"):
    # A disallowed call with no reported error: still running when the stream ends, or in a state
    # the wrapper has never seen. Either may have taken effect.
    emit("step_update", {"conversation_id": CONVERSATION, "step_index": 1, "step_type": "tool", "tool_name": "run_command",
                         "state": "ACTIVE" if mode == "dangling_tool" else "COMPLETED", "tool_info": {"name": "run_command"}})
if mode == "denied_tool":
    emit("step_update", {"conversation_id": CONVERSATION, "step_index": 1, "state": "ACTIVE", "step_type": "tool",
                         "tool_name": "run_command", "tool_info": {"name": "run_command"}})
    emit("step_update", {"conversation_id": CONVERSATION, "step_index": 1, "state": "ERROR", "step_type": "tool",
                         "tool_name": "run_command",
                         "tool_info": {"name": "run_command", "error": {"type": "TOOL_ERROR", "message":
                             'permission check failed for command "touch x": Permission denied for command(touch x). '
                             "Matches user-configured deny rule."}}})
if mode == "ran_then_failed":
    # Not a refusal: the command started and exited nonzero, so it may have had effects.
    emit("step_update", {"conversation_id": CONVERSATION, "step_index": 1, "state": "ERROR", "step_type": "tool",
                         "tool_name": "run_command",
                         "tool_info": {"name": "run_command", "error": {"type": "TOOL_ERROR", "message": "Command exited with code 1."}}})
if mode == "failed_read":
    emit("step_update", {"conversation_id": CONVERSATION, "step_index": 1, "state": "ERROR", "step_type": "tool",
                         "tool_name": "read_file",
                         "tool_info": {"name": "read_file", "error": {"type": "TOOL_ERROR", "message": "path is a directory, not a file"}}})
for state in ("ACTIVE", "DONE"):
    emit("step_update", {"conversation_id": CONVERSATION, "step_index": 2, "state": state, "step_type": "tool",
                         "tool_name": "read_file", "tool_info": {"name": "read_file", "output": "1 lines, 7 bytes"}})
if mode == "source_changed":
    Path(os.environ["DELEGATOR_TEST_SOURCE"]).write_text("changed during review", encoding="utf-8")
if mode == "source_committed":
    # HEAD moves while the working tree's content stays exactly as it was frozen.
    for command in (["add", "--all"], ["commit", "--quiet", "-m", "committed during review"]):
        subprocess.run(["git", "-C", os.environ["DELEGATOR_TEST_COMMIT"], *command], check=True)
if mode == "list_snapshot":
    snapshot = Path(labelled("Snapshot"))
    files = [path for path in sorted(snapshot.rglob("*")) if path.is_file() and ".git" not in path.relative_to(snapshot).parts]
    result["summary"] = json.dumps({
        "git": (snapshot / ".git").exists(),
        "files": {path.relative_to(snapshot).as_posix(): path.read_text(encoding="utf-8") for path in files},
        "executable": [path.relative_to(snapshot).as_posix() for path in files if path.stat().st_mode & 0o100]})
if mode == "many_findings":
    result["findings"] = [{"priority": "P2", "file": "a.txt", "line": i + 1,
                           "title": "Fixture", "body": "Fixture only"} for i in range(12)]
if mode == "read_snapshot":
    # Report what the code-grounded snapshot actually contains.
    result["summary"] = (Path(labelled("Snapshot")) / "a.txt").read_text(encoding="utf-8")
if mode == "read_evidence":
    # Report the evidence the reviewer is pointed at: the manifest, and where the patch lives.
    manifest = Path(labelled("File manifest").split(" (", 1)[0])
    patch = Path(labelled("Exact patch"))
    result["summary"] = json.dumps({"manifest": manifest.read_text(encoding="utf-8").splitlines(),
                                    "patch_beside_manifest": patch.parent == manifest.parent,
                                    "patch_bytes": patch.stat().st_size})
if mode == "surrogate":
    # A lone surrogate is valid JSON but cannot be encoded as UTF-8 text.
    result["summary"] = "looks fine \ud83d"
if mode == "git_environment":
    result["summary"] = ",".join(sorted(key for key in os.environ if key in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE")))
if mode == "document_finding":
    result["findings"] = [
        {"priority": "P2", "file": "", "line": 0, "title": "Document claim", "body": "No code location"},
        {"priority": "P3", "file": "a.txt", "line": 1, "title": "Code evidence", "body": "Fixture only"}]
if mode != "missing_turn":
    final = {"conversation_id": CONVERSATION, "status": "ERROR" if mode in ("failed", "print_timeout") else "SUCCESS",
             "response": json.dumps(result), "num_turns": 1, "json_schema": schema,
             "usage": {"input_tokens": 100, "cache_read_tokens": 20, "thinking_tokens": 5,
                       "output_tokens": 0 if mode == "zero_usage" else 50}}
    if mode in ("failed", "print_timeout"):
        final["error"] = "fixture failure"
    if mode != "missing_final":
        final["structured_output"] = {} if mode == "invalid_final" else result
    emit("result", final)
sys.exit(4 if mode == "nonzero" else 3 if mode == "print_timeout" else 0)
