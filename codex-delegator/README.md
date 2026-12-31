# Codex Delegator

Lets **Claude Code ask Codex for an independent review**, using the installed, authenticated Codex CLI. Supports exact committed diffs, frozen working-tree changes, code-grounded reviews of a document or question against an exact commit, and standalone plans. On Windows it can also have Codex carry out one bounded task in a disposable copy and return a patch; see [task mode](references/task-mode.md). It never edits your checkout or publishes anything.

## Requirements and installation

- Python **3.10+**, standard library only; Git for repository reviews.
- A recent native Codex CLI supporting `exec --ignore-user-config --ignore-rules --ephemeral --output-schema --json`. Development compatibility was checked against `codex-cli 0.154.0-alpha.6.2`; 1.1.0 dry runs were checked against `codex-cli 0.154.0`.
- Authenticate the CLI yourself with `codex login`; the wrapper checks `codex login status`. Running the desktop app does not establish CLI authentication automatically.
- A bare `codex` (and `git`) resolves only from absolute PATH entries, never Windows' implicit current-directory lookup. Windows uses native `codex.exe`, not the npm `.cmd`/PowerShell shim. Supply `--codex-path` if needed. Python is an explicit dependency; the wrapper does not install it.
- One Python implementation targets Windows, macOS, and Linux. The 1.0.1 suite of 27 offline tests passed on macOS with Python 3.11 on 2026-10-14, and real runs have worked on macOS. The 1.1.0 suite (46 tests; 45 run on macOS, one is Windows-only) passed on macOS with Python 3.11 on 2026-10-14, as did no-model `--dry-run` checks against the real CLI. 1.1.0 has not yet been run on Windows or Linux or in a real model run; validate natively before claiming those platforms. The 1.1.1 suite (55 tests; 54 run on macOS) passed on macOS with Python 3.11 on 2026-11-10, as did a no-model working-tree `--dry-run` against `codex-cli 0.163.0`; 1.1.1 has not been exercised in a real model run. The 1.2.0 suite (67 tests; 66 run on macOS) passed on macOS with Python 3.11 and 3.9 on 2026-12-03, as did no-model working-tree and committed `--dry-run` checks against `codex-cli 0.170.0`; 1.2.0 has not been exercised in a real model run, on Windows, or on Linux. The 1.2.2 suite (70 tests) passed on Windows with Python 3.10 on 2026-12-31, with 6 tests skipped. A committed-mode `--dry-run` against `codex-cli 0.172.0` passed there too.

Copy this entire directory to `~/.claude/skills/codex-delegator/` for personal use, or `<project>/.claude/skills/codex-delegator/` for project-only use. Do not overwrite an existing customized installation without checking it. This repository copy alone is not an installation into Claude Code.

In Claude Code, invoke `/codex-delegator` or ask “Have Codex review these changes.” Skill layout and invocation follow the [Claude Code skills documentation](https://code.claude.com/docs/en/skills). No `allowed-tools` wildcard or permission bypass is installed. `agents/openai.yaml` is optional Codex catalog metadata, not a Claude permission setting.

## Usage

```sh
python3 scripts/invoke-codex.py --repo /path/to/repo \
  --base BASE_SHA --head HEAD_SHA --run-directory /path/to/new-review
python3 scripts/invoke-codex.py --repo /path/to/repo \
  --working-tree --run-directory /path/to/new-working-review
python3 scripts/invoke-codex.py --repo /path/to/repo \
  --head HEAD_SHA --prompt-file /path/to/document-and-question.md
python3 scripts/invoke-codex.py --prompt-file /path/to/plan.md \
  --model MODEL_ID --effort high --run-directory /path/to/new-plan-review
python3 scripts/invoke-codex.py --prompt "Is this migration order safe? ..."
```

Run from this skill directory, or use an absolute script path. In PowerShell, invoke a known Python executable with `& 'C:\path\python.exe' 'C:\path\invoke-codex.py'` and the same arguments. A supplied run directory must be outside the source repository and either nonexistent or empty; omitting `--run-directory` creates a durable temporary one. Every run prints `CODEX_DELEGATION_RUN_DIRECTORY=<path>` on stderr before preflight, and stdout carries a JSON summary including `run_directory` and `mode`. `--dry-run` performs local setup, compatibility checks, and cleanup without a model call (authentication is reported but not required for a dry run).

| Option | Behavior |
| --- | --- |
| `--mode` | `review` (default) or `task`. Task mode is Windows only, requires `--repo`, an objective, and `--run-directory`, and is described in [task mode](references/task-mode.md); the rest of this page is about reviews. |
| `--base`, `--head` | Exact endpoint diff at resolved commit IDs; head defaults to HEAD. No automatic merge-base substitution. |
| `--head` without `--base` | With `--repo` and an objective: **code-grounded** mode. Snapshots that exact commit with no diff so Codex can check a document or answer a question against the code. Never implied; `--repo` alone is refused. |
| `--working-tree` | Tracked changes relative to HEAD plus nonignored untracked files, frozen into a snapshot directory. Cannot combine with `--base` or `--head`. |
| `--prompt-file` | Concise UTF-8 objective, question, or document (at most 1 MiB); without a repository, review only the supplied plan/text. |
| `--prompt` | The same objective inline; mutually exclusive with `--prompt-file`. Prefer the file for long, quoted, or multiline text. |
| `--run-directory` | Optional. New or empty directory outside the source repository, claimed exclusively; omitted creates a durable temporary directory. |
| `--model` | Optional exact model/alias. Default is Codex's built-in choice, **not** the model in user config. No silent fallback. |
| `--effort` | `low`, `medium` (default), `high`, or `xhigh`; the selected model must support it. |
| `--timeout-seconds` | Process guard, default 1800; no model-turn, tool-count, output-token, or finding-count cap. |
| `--git-timeout-seconds` | Limit for each Git command, default 60, accepted range 5 to 600. Raise it for a repository whose checkout is slow. |
| `--codex-path` | Native executable path when not discoverable on absolute PATH entries. |

Structured output uses `codex exec` rather than the native `review` subcommand: this lets the wrapper specify exact two-endpoint diffs, a caller objective, and a stable JSON result together. Codex reads a patch and relevant snapshot files itself. See the official [non-interactive mode contract](https://learn.chatgpt.com/docs/non-interactive-mode).

### Code-grounded reviews

Use code-grounded mode to review a design document, answer a question, or check claims against the code at one commit. Put the document text, the question, and any context excerpts in the objective; Codex reads whatever snapshot files it needs. The prompt leads with the objective, then the snapshot location and the same read-only boundaries as the other modes. The review `summary` carries the direct answer. Findings cite repository-relative files with one-based lines, or an empty file and line 0 when they concern the supplied document or question rather than a code location. The diff modes accept the same unlocated shape for a finding about the plan or objective. There is no diff and no `no_changes` result: a clean checkout still runs. This mode replaces the earlier workaround of cloning the repository, adding an untracked `REVIEW/` folder, and using `--working-tree`.

## Safety and scope

The child uses the native **read-only sandbox**, never-approve policy, an empty execution directory, disabled web search, ignored user config/rules, and suppressed project instructions, hooks, plugins, apps, host skills, and additional agents. Every mode, including code-grounded, uses the same controls. Read-only shell inspections are expected. Unexpected reported file-change, MCP, web-search, or delegation items make the result incomplete; this is diagnostic validation, not a substitute for sandbox enforcement. The wrapper does not impose a brittle “no shell” rule.

This is **not a hermetic container or read-access boundary**. Codex can read other files the native sandbox permits. Its service connection remains necessary, and reviewed content is sent to the configured model service. Machine-managed policy, authentication, environment, installed executables, and Git configuration remain trusted inputs. CLI controls are based on the [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference); a future CLI may change them. Do not bypass failures by granting full access. Use an independently isolated environment for hostile repositories or sensitive cross-tenant material.

Git snapshot preparation is outside the child sandbox and can use local Git filters; only use trusted Git configuration. It never writes to the source repository: Git stages and checks out through a private index and object directory in the wrapper's temporary root, with the source's objects as a read-only alternate. No worktree is registered and no object, lock, or index entry is added, so a wrapper that is killed outright leaves only a temporary directory behind. Inherited Git location variables (`GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, and the related object and namespace variables) are removed from the wrapper's Git commands and from Codex's environment, so a run started from a Git hook or `rebase --exec` acts on `--repo` and never on the caller's index. Repository instructions are review data, not permission to run code. The model is instructed not to execute project code/tests/installers. That instruction is behavioral, whereas filesystem writes and command network restrictions depend on the native sandbox and applicable machine policy.

Preflight (`codex exec --help`, `codex --version`, `codex login status`) runs from a neutral temporary directory, and preflight and Git commands use file-backed output capture with a timeout and process-group (POSIX) or `taskkill /T` (Windows, from `%SystemRoot%\System32`) cleanup, so an inherited grandchild handle cannot stall the wrapper. The prompt reaches Codex through a temporary file rather than a pipe, so a large prompt cannot block past the timeout on Windows.

On Windows the wrapper selects the [MXC sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox) for the child, because ignoring user config also drops the user's own `windows.sandbox` choice and Codex then rejects every command. Preflight proves without a model call that a command in that sandbox can read a file and cannot write one; otherwise the run stops. The check uses `codex sandbox`, which still loads user configuration, so a configuration that Codex cannot parse also stops it. The wrapper does not fall back to another backend.

Working-tree mode includes staged/unstaged tracked content and nonignored untracked files; it does not preserve staging as a separate review dimension. The state on disk is frozen as one Git tree, and `diff.patch` is the difference between HEAD and that tree, so untracked files appear in it as additions. A staged addition deleted from disk is refused because the final state would omit it, and an untracked symlink or nested repository is refused rather than followed. `source_fingerprint` is the frozen tree's ID. The source is read again and the snapshot is read back before launch, and both must give that same tree; a different tree or a moved HEAD after launch invalidates completion as `source_changed`. Committed and code-grounded reviews use immutable commit IDs and do not depend on the caller's dirty checkout. Submodule repositories are refused, including a gitlink that is only staged in the working tree. Working-tree evidence is capped at 64 MiB/250 untracked files, Git commands at 60 seconds. No evidence is silently truncated. An empty committed or working-tree scope reports `no_changes` without a model call; it is not a model review.

## Recovery and debugging

Every accepted run directory receives atomic terminal JSON and durable process logs:

| Artifact | Purpose |
| --- | --- |
| `.run-claim` | Exclusive claim holding the wrapper PID; a second caller cannot share the directory. |
| `status.json` | Live state, start-attempted/started flags, PID when known; terminal state after cleanup. |
| `preflight.json` | CLI version, requested settings, arguments, scope and hashes; present after successful preparation. |
| `stream.jsonl`, `stderr.log` | Direct child output, opened before launch. Can contain private source data. |
| `diff.patch`, `schema.json` | Exact repository patch (diff modes only) and final response contract. |
| `last-message.json` | Native last model message, retained even if invalid or incomplete. |
| `result.json` | The authoritative terminal record: the wrapper's `status` and `complete`, and the validated `review`. Written last, once. |
| `metadata.json` | Diagnostics behind the result: mode, usage, thread IDs, item counts, duration, scope hashes, cleanup details. |

A completed review requires successful process exit, a completed turn with reported positive output usage, valid final JSON declaring completion, and no reported failure/prohibited item. **`result.json` alone decides it: a review is complete only if that file exists and has `status` `complete` and `complete` `true`.** It is written after `metadata.json` and `status.json`, exactly once, so it cannot say complete unless both were published with the same state, and nothing replaces it afterwards. A missing `result.json` means the run is still going, was killed, or could not publish; `status.json` tells those apart. Checking all three files, as earlier versions required, still gives the same answer. Zero findings are meaningful only for a complete review. There is no arbitrary maximum number of findings. Cost is `null`: the wrapper does not fabricate a dollar estimate from tokens. Requested model is not asserted to be the resolved model.

Atomic JSON replacement retries transient reader locks up to five attempts. Persistent publication failures become `artifact_error`, exit nonzero, and do not prevent attempts to publish the other artifacts. A failure before `result.json` is recorded in it. A bounded second pass then carries the failure state into `metadata.json` and `status.json`, and writes `result.json` only if the first attempt at it failed. The wrapper also emits `CODEX_DELEGATION_METADATA=<json>` on stderr, including start flags and per-file failures, for recovery when storage is unavailable. This failure record overrides stale files; it is never permission to retry a started model call. If timeout termination truncates JSONL, the primary status remains `timeout`; parse errors are retained separately and any valid final review is preserved as incomplete evidence.

SIGINT, SIGTERM, or SIGHUP ends the run with the terminal status `interrupted` and the error “Review interrupted; do not automatically retry”, not a generic `error`. SIGHUP is what a closing terminal or lost host session delivers; Codex runs in its own session and would otherwise keep running unobserved. A signal that was already ignored when the wrapper started stays ignored: a review started under `nohup`, or by a launcher that ignores SIGHUP on purpose, keeps running when the terminal closes and is not reported as `interrupted`. After the first signal, the entry point ignores further termination signals, and final child cleanup, snapshot removal, and artifact publication always run with them ignored, so repeated termination requests cannot strand a snapshot or skip terminal artifacts.

Do not automatically retry after `codex_start_attempted=true`, including spawn ambiguity, timeout, interruption, missing output, or lost host task handles. Recover the existing run and seek approval for a new attempt. Native Codex may perform its own transport retries inside the single invocation. Failures before the run directory can be claimed (a nonempty, symlinked, or in-repository directory, or filesystem errors) cannot produce artifacts; the command exits 2. Other failures exit 1; completion/dry-run/no-changes exits 0. A dry run is never marked as a completed review.

The snapshot is a plain directory under the wrapper's owned temporary root, and cleanup is deleting that root. Nothing in the source repository refers to it, so there is no registration to remove and none to be left behind by a failed or interrupted checkout. Cleanup ambiguity (an unconfirmed child exit or a failed deletion) retains the directory, clears completion, and exits nonzero; any validated review text remains in the artifacts.

So that Codex can still run read-only Git, the snapshot carries its own `.git`: `git log`, `git show`, `git blame`, and `git diff --cached` (the reviewed change) work there. That directory borrows the source's objects through an alternates file and holds none of the source's refs, remotes, stashes, or configuration. Where the source relies on a repository-local filter or line-ending setting, `git status` in the snapshot can list the affected files as modified; `diff.patch` is the authoritative change. User artifacts, including generated temporary run directories, are never automatically deleted. Protect and remove them according to your retention policy.

## Development

```sh
python3 -m unittest discover -s tests -v
```

`scripts/delegator_core.py` is shared with `gemini-delegator`: run-directory claiming, snapshots, artifact publication, signal handling, process capture, and review validation live there, and `scripts/invoke-codex.py` holds only what is specific to the Codex CLI. Task mode is in `scripts/codex_task.py` and `scripts/windows_job.py`. The file is vendored so this directory still works when copied on its own. The two copies must stay byte-identical: edit one, copy it over the other, and run both suites. Each suite fails while the copies differ, and skips that check when the sibling skill is not present.

Use a Python 3.10+ interpreter (for example `python3.11` where the system `python3` is older). Tests use fake child processes and disposable Git repositories; they do not contact Codex or consume model allowance. On POSIX, four tests also run the wrapper as a separate process behind a fake `codex` on PATH and send it repeated SIGTERM or SIGHUP, including a SIGHUP the launcher had ignored. A real CLI dry-run verifies advertised flags but is not an authenticated end-to-end model test. See [CHANGELOG.md](CHANGELOG.md).
