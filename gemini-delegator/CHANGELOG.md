# Changelog

## 1.2.0 — 2026-12-15

A standalone run can return its answer in fields the caller names, `agy`'s own error reaches the stdout summary, and a start that provably never reached the model is restarted once. Reviews with a repository are unchanged, and so is everything that keeps a run read-only.

### Added

- `--answer-schema FILE` for standalone runs (`--prompt-file` or `--prompt`, no `--repo`). The file is a JSON Schema of `"type": "object"` with named `properties`, at most 64 KiB. `agy` is given that schema in place of the review schema, and the prompt uses a neutral frame: the same boundaries, no review vocabulary, then the task as written. The answer is the caller's object, in `result.json` under `review`. The schema's path and SHA-256 are recorded as `answer_schema`.
- The wrapper checks the answer against the caller's schema before calling the run complete: `type`, `enum`, `required`, `properties`, `additionalProperties: false`, `items`, `minItems`, and `maxItems`, at every depth. Other keywords are left to `agy`. An answer that does not fit ends `incomplete`, with the first misfit named in `review_parse_error` and the object as reported kept in `last-message.json`. A caller's object carries no `complete` flag: fitting the schema is the completion.
- `--answer-schema` is refused before preflight with `--repo` in any mode, and for a file that is unreadable, not JSON, not an object schema with named properties, or over the size limit. No model call is made.
- `start_attempts`, `first_attempt_error`, `first_attempt_exit_code`, and `failed_before_turn` in the metadata; the first two are also in the stdout summary.

### Changed

- The stdout summary's `error` now carries what `agy` itself reported, prefixed `agy: `: the `error` of a failed result event, or, when `agy` stopped without a result event, the last `error:` line on its stderr. In 1.1.0 the summary read `error: null` for every failure inside `agy`, and the reason was only in `metadata.json` (`event_errors`) and `stderr.log`. A failure `agy` did not describe still has no invented reason.
- One restart of a failed start. When the stream proves `agy` stopped before any turn (a single result event with status `ERROR`, `num_turns` 0, every usage count 0, no conversation ID, no `init` or step event), the wrapper starts it once more with the same command. The first attempt's output is kept as `first-attempt-stream.jsonl` and `first-attempt-stderr.log`. A second failure is reported as it is. Nothing else is ever restarted: a turn, a token, a saved conversation, a missing result event, or a timeout each end the run after one attempt, as before.
- `SKILL.md` and `README.md` say that a standalone run sends the whole prompt file, pasted text included, to Google under the user's Antigravity account. Step 3 of the workflow told the caller not to paste; that now applies to the repository modes, where the wrapper supplies the evidence, and plan mode says the opposite, because Gemini sees nothing but the prompt.
- The shared core is 1.1.0 (`core_version`). The schema loading, the answer check, the neutral frame, and the restart loop live there behind two provider switches, `answer_schema` and `unstarted`, both off by default. `codex-delegator` 1.2.1 vendors the same file and turns neither on.

### Why

- A caller that needed fixed fields, such as a panel asking Gemini to read a pasted text as one reader, got the wrapper's review object back: its answers as prose in `summary`, its points a second time in `findings` with invented priorities, and its booleans only as sentences. It then had to pick the fields out by hand.
- On `agy 1.5.31` one run in thirteen failed after 65 seconds with `invalid model selection ... is not recognized as a known model`, for a model ID that `agy models` had listed a second earlier and that worked before and after. It used no tokens and saved no conversation, and the rule against retrying after `agy_start_attempted=true` turned it into a question for the user.

### Unchanged

- Every existing flag, both stderr markers, every artifact name, and the exit codes. A run without `--answer-schema` sends the same schema and the same prompt as 1.1.0.
- The read-only controls: the per-run reviewer agent granted `read_file` and `finish`, the session-only deny rules, the home-directory read rule, the agent and settings preflight, model resolution without substitution, single Gemini models only, and stream validation of the agent, model, and tools. An answer-schema run goes through all of them.

### Validation

- 89 offline tests (88 run on macOS; one is Windows-only) pass on macOS with Python 3.9 and 3.11. Eight are new: the caller's object and the unchanged restrictions, answers that do not fit, refusals before any call, the answer check's keywords, the start-up error in the summary with exactly one restart, a restart that succeeds, the failures that must not be restarted, and what reaches the summary's `error`.
- Eighteen deliberate breakages each fail a test, and the seventeen that change behaviour each fail one besides the core-copy comparison: removing the restart cap, never restarting, ignoring tokens, a saved conversation, a turn or a begun session when deciding to restart, dropping `agy`'s error from the summary, taking the last stderr line instead of the last error line, not validating the answer, allowing the schema with a repository, keeping the review frame, sending the review schema, not checking the schema's shape or size, accepting `true` where an enum lists `1`, overwriting the first attempt's output, completing a review that says it is not complete, and letting the two core copies differ.
- Two real runs against `agy 1.5.31` on macOS with a made-up 341-word text, started together: a reader's answers in an eight-field schema on `gemini-4-neon-high` (64 s) and a language marker's in a two-field schema on `gemini-4-carbon-high` (162 s). Both completed on the first start, both objects fit their schemas with their booleans as booleans, and both conversations were deleted. Neither schema sets `additionalProperties`, and both use `description`, `enum`, and `maxItems`.
- Also against `agy 1.5.31`: a run cut off by `--timeout-seconds 8` ended `timeout` with `error` reading `agy: print timeout after 8s with the turn still in progress; the response is partial`, and `--answer-schema` with `--repo` was refused with no model call.
- Not run: the restart against the real CLI, since the start-up failure could not be reproduced on demand (the fixture replays the event `agy` wrote when it happened); a real answer that does not fit its schema; schemas using `$ref`, `anyOf`, or other keywords the wrapper does not check; Windows and Linux.

### Known and left for later

- `agy 1.5.31` warns on every run that the `unsandboxed(*)` deny rule is invalid and ignored, and names the user's saved settings file, though the rule comes from this wrapper's session settings and that file is not touched. The other deny rules still apply.
- Asked to list its tools on `agy 1.5.31`, the reviewer agent named four beyond `read_file` and `finish` (`call_mcp_tool`, `list_resources`, `read_resource`, `manage_task`). That is one low-effort model's own report, not a check of the CLI. `mcp(*)` is still denied and any such step still fails the stream check, but the README's table of observed behaviour describes `agy 1.5.24` and needs running again.
- A standalone run has no use for `read_file`; granting `finish` alone there would be tighter.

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
