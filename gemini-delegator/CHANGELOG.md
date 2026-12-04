# Changelog

## 1.1.0 — 2026-12-03

A restructuring with `codex-delegator`: the two runners now share one core, snapshots no longer touch the source repository, and `result.json` alone tells a caller whether a review completed. Flags, stderr markers, and artifact names are unchanged, and so is everything that keeps the review read-only.

### Changed

- The runner is split into a shared core, `scripts/delegator_core.py`, and a provider adapter, `scripts/invoke-gemini.py`. The core owns run-directory claiming, snapshots, artifact publication, signal handling, bounded process capture, and review validation; the adapter keeps `agy` preflight and model resolution, the per-run reviewer agent and session settings, the launch command, stream validation, and conversation cleanup. `codex-delegator` vendors a byte-identical copy of the core, so each skill directory still works when copied on its own, and each suite fails while the two copies differ.
- Snapshots no longer use `git worktree add` and patch replay. Every mode reduces to a head tree and an optional base: the working tree is staged into a private index and object directory under the wrapper's temporary root (the source's objects are a read-only alternate) and written as a tree, and the snapshot is checked out from that tree. The source repository is never written. Earlier versions registered a linked worktree in it for the length of the run, which a killed wrapper left behind, and each working-tree review left loose objects in its object store.
- `source_fingerprint` is now the ID of the frozen tree. Before launch the source is read again and the snapshot is read back, and both must give that tree; after the run a different tree or a moved HEAD reports `source_changed`.
- In working-tree mode `diff.patch` is the difference between HEAD and the frozen tree, so untracked files appear in it as additions instead of only being listed in the prompt. `untracked_files` in the metadata is unchanged. Committed-range patches are byte-identical to earlier versions.
- `result.json` is the single authoritative terminal record. It gains `status`, is written last and exactly once, after `metadata.json` and `status.json`, and is never replaced: a review is complete only if it exists with `status` `complete` and `complete` `true`. `status.json` keeps its live and crash-recovery role and `metadata.json` holds the diagnostics. No file or field was removed, so the earlier three-file check still gives the same answer. When `result.json` itself cannot be written it is now absent rather than present with `complete` `false`.
- Metadata gains `core_version`.
- The file manifest is read from the frozen tree rather than from a linked worktree's index; its contents are the same. The snapshot is a plain directory with no `.git`.

### Removed

- The worktree registration check and the locked-worktree cleanup path, which have nothing left to clean up. Cleanup is deleting the owned temporary root; the deletion also handles the read-only object files Git writes there on Windows (not yet run on Windows).

### Fixed

- A signal the launcher set to ignored stays ignored. In 1.0.0, which carried the code over from `codex-delegator` 1.1.1, the entry point installed its handler for SIGINT, SIGTERM, and SIGHUP unconditionally, which replaced an inherited ignore: a review started under `nohup`, or by any launcher that ignores SIGHUP on purpose, ended as `interrupted` and `agy` was stopped when the terminal closed. The handler is now installed only for signals that were not ignored at launch. A signal left at its default still ends the run as `interrupted` and stops `agy`. Reported by a Gemini review of `codex-delegator` 1.1.1 and reproduced there before the fix.
- Found and fixed while building the new snapshot, and never released: a private copy of the index carries a new timestamp, which made Git trust its cached file stats and miss a same-size edit made in the second the index was written. The copy now keeps the index's own timestamp, with a regression test.

### Unchanged

- Every CLI flag, both stderr markers, every artifact name, the exit codes, and the limits (64 MiB, 250 untracked files). A staged addition deleted from disk, an untracked symlink or nested repository, and submodules are still refused, with the same messages.
- The read-only controls, moved verbatim from 1.0.0: the per-run reviewer agent granted only `read_file` and `finish`, the session-only deny rules, the home-directory read rule, the agent and settings preflight, model resolution, and stream validation of the agent, model, and tools.

### Validation

- 81 offline tests (80 run on macOS; one is Windows-only) pass on macOS with Python 3.11 and Python 3.9. Fourteen are new and mirror the `codex-delegator` 1.2.0 additions, with one difference: the Gemini snapshot is checked to contain no `.git`. Two tests of worktree registration cleanup were removed with the code they covered.
- Deliberate breakages that each fail a test: leaving a split index enabled (the source `.git` is then written), allowing an untracked symlink, rewriting `result.json` on the second publication pass, ignoring a moved HEAD in the drift check, dropping the index timestamp, installing the handler over an ignored SIGHUP, and letting the two core copies differ.
- Run against the core outside the suites, each passing: a linked worktree as the source, a sparse checkout (the snapshot is the full tree), `autocrlf` with `safecrlf`, a repository-local clean/smudge filter, a SHA-256 repository, a repository path containing a colon, a space and non-ASCII characters, a merge conflict in progress, an intent-to-add entry, a tracked symlink and a file changed into one, and a source that itself borrows objects through alternates.
- No-model `--dry-run` checks against `agy 1.5.24` passed in working-tree and code-grounded modes on this repository: the reviewer agent loaded under the session settings, the model resolved to `gemini-4-neon-high`, and the repository's `.git` was byte-identical before and after.
- Not run: a real model review with this version, Windows, Linux, Git older than 2.54, a Git LFS repository, and a repository large enough to make staging slow (raise `--git-timeout-seconds` there).

## 1.0.0 — 2026-12-03

First release. A sibling of `codex-delegator` 1.1.1 that asks Gemini through the Antigravity CLI (`agy`).

### Added

- The four `codex-delegator` review modes with the same flags and artifact contract: committed diff, working tree, code-grounded, and standalone plan. Snapshot preparation, run-directory claiming, terminal publication, signal handling, and cleanup are carried over unchanged.
- Read-only enforcement built for `agy`, which has no read-only sandbox: a purpose-built reviewer agent granted only `read_file` and `finish` under a name unique to each run, session-only deny rules for writes, shell commands, MCP, and URL reads, a no-model preflight that the CLI accepted the settings and loaded the agent, and stream validation that fails the run on any other tool step that was not refused by the CLI, a missing or different agent, or a different model.
- A file manifest (`files.txt`) and a copy of the patch beside the snapshot, because the reviewer has no shell, search, or directory-listing tool.
- A deny rule for reads under the home directory whenever the temporary snapshot lives outside it, reported as `home_read_denied`.
- Model resolution against `agy models` before any model call: a family name plus `--effort` becomes an exact listed ID, the default is `gemini-4-neon` at `high`, non-Gemini and Orchestrator entries are refused, and nothing is substituted.
- Deletion of the conversation `agy` saves for each run, reported as `conversation_cleanup`; `--keep-conversation` opts out. Deletion is skipped, and reported, when the wrapper cannot confirm `agy` has stopped.
- The prompt is fed on stdin from a file, so an objective of up to 1 MiB never reaches the command line.

### Differences from `codex-delegator`

- The reviewer cannot run shell commands at all, where Codex inspects through a read-only sandboxed shell.
- `--effort` selects among listed model IDs instead of setting a reasoning parameter, and defaults to `high`.
- Metadata uses `agy_start_attempted`, `agy_started`, `conversation_ids`, `failed_tool_counts`, `model_resolved`, and `model_reported`. Stderr markers are `GEMINI_DELEGATION_RUN_DIRECTORY=` and `GEMINI_DELEGATION_METADATA=`.

### Validation

- 69 offline tests (68 run on macOS; one is Windows-only) pass on macOS with Python 3.11 and Python 3.9. Twelve deliberate breakages of the restrictions each fail at least one test: the tool check, the agent check (including a stream with no `init` event), the model check, the refusal exemption, the deny rules, the agent preflight, the non-Gemini refusal, conversation cleanup, cleanup while `agy` may still be running, and the shape and location of conversation IDs.
- The restrictions were derived from probe runs against `agy 1.5.24` on macOS on 2026-12-03, summarized in the README.
- Real runs against `agy 1.5.24` on macOS: a working-tree `--dry-run`, and working-tree reviews of this repository with `gemini-4-hydrogen-low` that completed with only `read_file` calls, the per-run agent and resolved model confirmed in the stream, and the conversation deleted. A standalone run confirmed that a read under the home directory is refused.
- The skill was reviewed by itself before release: a working-tree review with `gemini-4-neon-high` returned seven findings (agent validation skipped when the stream had no `init` event, failed disallowed tools exempted too broadly, a fixed agent name that a user-level agent could shadow, model-resolution edge cases, conversation IDs missed or passed unchecked to the CLI, an unchecked reported model, and two documentation mismatches). All were reproduced and fixed, with a test for each. That run itself ended `source_changed` because the source was edited while it ran; its findings were used, and the final code was re-reviewed only by the cheaper `gemini-4-hydrogen-low` run above, which reported no findings.
- Not run: Windows, Linux, a machine where `agy` has no terminal sandbox, an account with user-level Antigravity rules, plugins, or MCP servers, and repositories large enough to strain a whole-file reviewer.
