# Changelog

## 1.3.0 — 2026-12-31

### Added

- `--mode task`, on Windows only: Codex edits and tests in a disposable copy of one commit, and the wrapper returns `task.patch` with the files that really changed. The copy has its own `.git` and nothing is written to the source repository. Before any model call the wrapper checks that the sandbox allows writes only to the copy and its scratch directory. See [task mode](references/task-mode.md).

Reviews are unchanged.

### Validation

- Offline tests on Windows with Python 3.10: 90 tests, 83 passed and 7 skipped. The 20 task tests include an orphaned background process, inherited Git variables, hidden Git state, renames, junctions, and filters.
- Against `codex-cli 0.172.0` on Windows: real tasks with `gpt-6.3-astra` edited and tested a small repository and left its `.git` byte-identical. In the same sandbox, without a model, writes to the source repository, the run directory, the copy's `.git`, and the home directory were refused, network access was refused, and a background process was gone when the run ended.
- Not run for this version: macOS and Linux, where task mode refuses to start.

## 1.2.2 — 2026-12-31

### Fixed

- Reviews on Windows can read files again. `--ignore-user-config` also drops the user's `windows.sandbox` setting, and with no backend chosen Codex rejected every shell command under `approval_policy=never`, including reading the supplied patch. The run then ended `incomplete` after a paid call that had seen no code. The wrapper now selects the MXC backend itself. The read-only sandbox and every other control are unchanged, and so is the command on macOS and Linux.

### Added

- On Windows, preflight runs one command in that same sandbox before any model call: it must be able to read a file, and its attempt to write one must be refused with an access denial. If either check fails, or Codex or machine policy does not allow MXC, the run stops with the reason and no model is started. There is no fallback to another backend. `--dry-run` includes the check, and `windows_sandbox_verified` in the metadata records it. The check runs in the run's own temporary directory, so a failed cleanup is reported like any other.

### Validation

- 70 offline tests on Windows with Python 3.10: 64 passed and 6 were skipped. Two tests are new; they also run on macOS and Linux, where they have not been run yet. `test_inline_prompt_and_objective_validation` failed on Windows before this version because the test fixture read UTF-8 input in the system code page; the fixture is fixed.
- Against `codex-cli 0.172.0` on Windows, without a model: with MXC the read-only sandbox read files, including a review patch, and refused a write; a committed-mode `--dry-run` passed.
- Four real model reviews on Windows with `gpt-6.3-astra` completed and read their patches.
- Not run for this version: macOS and Linux.

## 1.2.1 — 2026-12-15

No change in behaviour. The vendored `scripts/delegator_core.py` moves to core 1.1.0 so that it stays byte-identical with the copy in `gemini-delegator` 1.2.0, and `core_version` in the metadata reads `1.1.0`.

- The core gained two things an adapter has to opt into, and this adapter opts into neither: a caller-supplied answer schema for standalone runs (`--answer-schema`, which this runner still rejects as an unknown argument), and one restart of a start that provably never reached the model. Flags, prompts, the review schema, artifacts, and exit codes are unchanged, and a failed run is still exactly one attempt.
- 68 offline tests (67 run on macOS; one is Windows-only) pass on macOS with Python 3.9 and 3.11. One is new and checks that both core options stay off here. No real Codex run was made for this version.

## 1.2.0 — 2026-12-03

A restructuring with `gemini-delegator`: the two runners now share one core, snapshots no longer touch the source repository, and `result.json` alone tells a caller whether a review completed. Flags, stderr markers, and artifact names are unchanged.

### Changed

- The runner is split into a shared core, `scripts/delegator_core.py`, and a provider adapter, `scripts/invoke-codex.py`. The core owns run-directory claiming, snapshots, artifact publication, signal handling, bounded process capture, and review validation; the adapter keeps Codex preflight, the `codex exec` command with its sandbox flags, and JSONL stream parsing. `gemini-delegator` vendors a byte-identical copy of the core, so each skill directory still works when copied on its own, and each suite fails while the two copies differ.
- Snapshots no longer use `git worktree add` and patch replay. Every mode reduces to a head tree and an optional base: the working tree is staged into a private index and object directory under the wrapper's temporary root (the source's objects are a read-only alternate) and written as a tree, and the snapshot is checked out from that tree. The source repository is never written. Earlier versions registered a linked worktree in it for the length of the run, which a killed wrapper left behind, and each working-tree review left loose objects in its object store.
- `source_fingerprint` is now the ID of the frozen tree. Before launch the source is read again and the snapshot is read back, and both must give that tree; after the run a different tree or a moved HEAD reports `source_changed`.
- In working-tree mode `diff.patch` is the difference between HEAD and the frozen tree, so untracked files appear in it as additions instead of only being listed in the prompt. `untracked_files` in the metadata is unchanged. Committed-range patches are byte-identical to earlier versions.
- `result.json` is the single authoritative terminal record. It gains `status`, is written last and exactly once, after `metadata.json` and `status.json`, and is never replaced: a review is complete only if it exists with `status` `complete` and `complete` `true`. `status.json` keeps its live and crash-recovery role and `metadata.json` holds the diagnostics. No file or field was removed, so the earlier three-file check still gives the same answer. When `result.json` itself cannot be written it is now absent rather than present with `complete` `false`.
- Metadata gains `core_version`.
- The snapshot carries its own `.git`, so `git log`, `git show`, `git blame`, and `git diff --cached` still work for Codex inside it. It borrows the source's objects through an alternates file and has none of the source's refs, remotes, stashes, or configuration, which the linked worktree used to expose. Where the source relies on a repository-local filter or line-ending setting, `git status` in the snapshot can show the affected files as modified.

### Removed

- The worktree registration check and the locked-worktree cleanup path, which have nothing left to clean up. Cleanup is deleting the owned temporary root; the deletion also handles the read-only object files Git writes there on Windows (not yet run on Windows).

### Fixed

- A signal the launcher set to ignored stays ignored. Since 1.1.1 the entry point installed its handler for SIGINT, SIGTERM, and SIGHUP unconditionally, which replaced an inherited ignore: a review started under `nohup`, or by any launcher that ignores SIGHUP on purpose, ended as `interrupted` and Codex was stopped when the terminal closed. The handler is now installed only for signals that were not ignored at launch. A signal left at its default still ends the run as `interrupted` and stops Codex. Reported by a Gemini review of `codex-delegator` 1.1.1 and reproduced there before the fix.
- Found and fixed while building the new snapshot, and never released: a private copy of the index carries a new timestamp, which made Git trust its cached file stats and miss a same-size edit made in the second the index was written. The copy now keeps the index's own timestamp, with a regression test.

### Unchanged

- Every CLI flag, both stderr markers, every artifact name, the exit codes, and the limits (64 MiB, 250 untracked files). A staged addition deleted from disk, an untracked symlink or nested repository, and submodules are still refused, with the same messages.
- The read-only controls: the `codex exec` command is built from the same flags and settings as 1.1.1 (read-only sandbox, `approval_policy=never`, ignored user config and rules, disabled web search, project instructions, hooks, plugins, apps, delegation, and host skill discovery), and the same reported items make a review incomplete.

### Validation

- 67 offline tests (66 run on macOS; one is Windows-only) pass on macOS with Python 3.11 and Python 3.9. Fourteen are new: the source `.git` is byte-identical after working-tree, committed, and code-grounded runs, including with a split index; the patch and snapshot hold the state on disk and the patch replays to it; read-only Git works in the snapshot without the source's remotes or refs; untracked symlinks and nested repositories are refused; a failed snapshot checkout cleans up without a call; drift while preparing, a corrupted snapshot, a moved HEAD, and a same-size edit in the second the index was written are caught; `result.json` is authoritative, written last, and never replaced; the two core copies match; and a SIGHUP the launcher ignored does not end the run while SIGTERM still interrupts it. Two tests of worktree registration cleanup were removed with the code they covered.
- Deliberate breakages that each fail a test: leaving a split index enabled (the source `.git` is then written), allowing an untracked symlink, rewriting `result.json` on the second publication pass, ignoring a moved HEAD in the drift check, dropping the index timestamp, installing the handler over an ignored SIGHUP, and letting the two core copies differ.
- Run against the core outside the suites, each passing: a linked worktree as the source, a sparse checkout (the snapshot is the full tree), `autocrlf` with `safecrlf`, a repository-local clean/smudge filter, a SHA-256 repository, a repository path containing a colon, a space and non-ASCII characters, a merge conflict in progress, an intent-to-add entry, a tracked symlink and a file changed into one, and a source that itself borrows objects through alternates.
- No-model `--dry-run` checks against `codex-cli 0.170.0` passed in working-tree and committed modes on this repository, with its `.git` byte-identical before and after.
- Not run: a real model review with this version, Windows, Linux, Git older than 2.54, a Git LFS repository, and a repository large enough to make staging slow (raise `--git-timeout-seconds` there).

## 1.1.1 — 2026-11-10

Fixes from a review of 1.1.0. Review modes, defaults, and the result contract are unchanged except where noted.

### Fixed

- Model output containing a lone surrogate no longer crashes terminal publication after a paid call. JSON artifacts are written with ASCII escapes through a uniquely named temporary file that is removed on failure, and encoding errors are handled like other artifact write failures.
- Git commands and the Codex child no longer inherit `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, or the related object and namespace variables. Started from a Git hook in a linked worktree, snapshot preparation previously staged files in the caller's real index. Read-only Git commands also run with `GIT_OPTIONAL_LOCKS=0`.
- Working-tree mode refuses a submodule that is only staged. The earlier check looked at the committed tree alone and silently omitted the submodule's content.
- A finding with an empty file and line 0 is accepted in committed and working-tree modes, as the prompt already requested for plan or objective findings. One such finding previously invalidated the whole review.
- A failed or timed-out `git worktree add` no longer leaves a locked worktree registered in the source repository. Cleanup always attempts a forced removal and retains the temporary root only when Git still lists the snapshot; a clean add failure now reports `error` rather than `cleanup_failed`.
- SIGHUP is handled like SIGINT and SIGTERM. A closed terminal previously killed the wrapper while Codex kept running with no terminal artifacts and a registered snapshot.

### Added

- `--git-timeout-seconds` (default 60, range 5 to 600) for repositories whose checkout exceeds the fixed limit.

### Validation

- 55 offline tests (54 run on macOS; one is Windows-only) pass on macOS with Python 3.11, and the suite also passes on Python 3.9. Each new regression test fails against the 1.1.0 runner. A no-model working-tree `--dry-run` passed against `codex-cli 0.163.0`. No real model run, Windows run, or Linux run was performed.

## 1.1.0 — 2026-10-14

Brings the process hardening and ergonomics of `claude-delegator` 8.x to this skill and adds code-grounded reviews. Collab mode and an executor helper are out of scope; the default model (Codex's built-in choice) and `medium` effort are unchanged.

### Added

- Code-grounded mode: `--repo PATH --head SHA` with an objective and no `--base`/`--working-tree` snapshots that exact commit with no diff and runs an objective-first prompt, so Codex can review a document or answer a question against the code read-only. It replaces the `git clone --local` plus untracked `REVIEW/` plus `--working-tree` workaround. Findings cite code locations, or an empty file and line 0 for the supplied document or question; the review `summary` carries the direct answer.
- `--prompt` for an inline objective, mutually exclusive with `--prompt-file`.
- Optional `--run-directory`. When omitted, the wrapper creates a durable temporary run directory. Every run prints `CODEX_DELEGATION_RUN_DIRECTORY=<path>` on stderr before preflight and includes `run_directory` and `mode` in the final JSON summary.

### Changed

- An existing empty run directory is accepted. Nonempty, symlinked, and in-repository run directories are refused, and a `.run-claim` file claims the directory exclusively.
- SIGINT/SIGTERM now publish a terminal `interrupted` status ("do not automatically retry") instead of a generic `error`. The entry point ignores repeated signals after the first, and final cleanup and artifact publication run with SIGINT/SIGTERM ignored.
- `codex` and `git` resolve only from absolute PATH entries, never Windows' implicit current-directory lookup. Windows `.cmd`/`.bat`/`.ps1` shims are still refused, and Windows process-tree cleanup uses `%SystemRoot%\System32\taskkill.exe`.
- Preflight (`codex exec --help`, `--version`, `login status`) and Git commands use file-backed capture with a timeout and process-group or process-tree kill instead of `subprocess.run`; preflight runs from a neutral temporary directory.
- The prompt reaches Codex from a temporary file instead of `communicate()` over a pipe, so a large prompt cannot block past the timeout on Windows.
- `--working-tree` rejects any explicit `--head`, matching the documented rule that it cannot combine with revision flags.

### Fixed

- A failed Windows `taskkill /T` is reported as uncertain cleanup even when the direct parent has already exited.
- POSIX cleanup no longer fails when the child's process group has already exited.

### Unchanged

- Read-only sandbox, `approval_policy=never`, suppressed user config, rules, project instructions, web search, hooks, plugins, apps, delegation and host skill discovery, no project code execution, the no-automatic-retry rule, and the `no_changes` path for committed and working-tree modes.

### Development

- The fake Codex child now also answers preflight calls. Nineteen new offline tests cover each change, including a real wrapper process that receives repeated SIGTERM. The suite has 46 tests: 45 passed on macOS with Python 3.11 on 2026-10-14 and one is Windows-only. No-model `--dry-run` checks against `codex-cli 0.154.0` also passed on macOS. Windows and Linux have not yet been validated for this release.

## 1.0.1 — 2026-09-16

- Pin Git patch prefixes so user diff formatting cannot break snapshot application.
- Resolve temporary roots before containment checks and reject rooted finding paths using both Windows and POSIX path semantics.
- Retry transient atomic-write locks, attempt all terminal artifacts after persistent failures, and emit recovery metadata without mislabeling a started run as preflight-only.
- Preserve timeout status and partial results when event output is truncated or malformed.
- Add regression coverage for all five confirmed review findings and related recovery cases.

## 1.0.0 — 2026-09-16

- Add Claude Code-to-Codex read-only review delegation for exact commit ranges, working-tree changes, and plans.
- Add model/effort selection, structured findings without count caps, native sandbox controls, and a configurable 30-minute process guard.
- Preserve atomic status/results, raw event logs, scope fingerprints, usage/debug metadata, and explicit no-blind-retry recovery.
- Add a shared Python standard-library runner and offline regression tests; no automatic installation, login, or publishing.
