---
name: gemini-delegator
description: Ask Gemini for an independent, read-only review from Claude Code through the installed Antigravity CLI (agy). Use when the user asks to ask Gemini, get a Gemini second opinion, or have Gemini review a code diff, a plan, or a document or question against the code at a commit. Not for editing, publishing, or autonomous review loops.
---

# Gemini Delegator

Use `scripts/invoke-gemini.py` relative to this skill directory. This launches an independent Gemini model through the Antigravity CLI (`agy`), not a tool server. Claude remains responsible for scope, verification, and the final answer.

## Workflow

1. Confirm the bounded review target and choose one mode.
   - **Committed:** resolve explicit base/head commits and verify the intended PR head locally. `--base` means the exact endpoint diff, not an implicit merge base.
   - **Working tree:** `--working-tree` reviews uncommitted work: tracked changes and nonignored untracked files.
   - **Code-grounded:** to review a document or answer a question against the code, pass `--repo` and `--head FULL_SHA` with an objective and no `--base`/`--working-tree`. Gemini reads a snapshot of that exact commit; there is no diff. Put the document text and any context excerpts in the `--prompt-file` (at most 1 MiB).
   - **Plan:** provide a concise UTF-8 objective without `--repo`.
2. Locate Python 3.10+ (`python`, `python3`, or a known full executable path), Git, and the native `agy` executable. The wrapper resolves bare `agy` and `git` names only from absolute PATH entries, never the current directory. On Windows a `.cmd`/`.ps1` shim is insufficient: use `--agy-path`. Do not install dependencies, change authentication, or loosen the wrapper's restrictions. The CLI must already be signed in; a running Antigravity desktop app does not establish that.
3. Tell the user the scope before starting. `--run-directory` is optional. If you supply one, use a fresh absolute path outside the source repository; the wrapper claims it exclusively and refuses a nonempty one. If you omit it, the wrapper creates a durable temporary directory. Either way it prints `GEMINI_DELEGATION_RUN_DIRECTORY=<path>` on stderr before preflight and `run_directory` in the final JSON; record that path. Use `--prompt` for a short inline objective or `--prompt-file` for long, quoted, or multiline text (not both). Do not paste the entire diff, repository, or chat: the wrapper materializes a snapshot, the exact patch (in working-tree mode it includes untracked files as additions), and a file manifest.
4. Run once. The default is `gemini-4-neon` at `high` effort. Respect an explicit user request with `--model` (a family such as `gemini-4-carbon`, or an exact ID from `agy models`) and `--effort`. The wrapper checks the resolved ID against the account's model list before any model call and never substitutes: an unavailable combination is an error to report, not to work around. Only single Gemini models are accepted; the Claude, GPT, and Orchestrator entries that `agy` also lists are refused. The default process timeout is 30 minutes.
5. Preserve the host's live shell/background-task handle and poll it until completion. A host tool returning early is not a failed run. If the handle is lost, read `status.json`, `stream.jsonl`, and `stderr.log` in the recorded run directory; do not start a second process.
6. Read `result.json`: the review is complete only if that file exists with `status` `complete` and `complete` `true`. It is the single authoritative terminal record, written last and once; `metadata.json` holds the diagnostics for the footer, and `status.json` shows live state while `result.json` is absent. A timeout, interruption, failed turn, malformed stream, missing structured answer, unexpected tool, agent, or model, source change, artifact error, or `review.complete=false` is incomplete, never clean. If writes fail, recover the `GEMINI_DELEGATION_METADATA=` record from the tracked command's stderr. Partial findings can be inspected but must be labeled partial. No automatic retry after `agy_start_attempted=true`, and none after an `interrupted` status; ask for approval with the reason and proposed scope/settings. A preflight failure with both start flags false can be corrected without spending a model call.
7. Independently reproduce actionable findings. Do not fix, commit, push, post comments, or mark a PR ready merely because Gemini suggested it. Those actions require the user's applicable authorization.
8. Finish with findings plus a short debug footer: status, mode, resolved model, exact base/head or code-grounded commit or other scope, diff hash (if any), elapsed time, reported token usage, tool counts, cleanup status, and artifact path. In code-grounded mode, the review `summary` carries the direct answer. A finding with an empty file and line 0 has no code location: it concerns the plan, objective, or supplied document. Do not invent a dollar cost.

## Commands

Substitute absolute paths and, when you choose one, a unique run directory. Resolve this skill's path from the loaded skill, not the caller's working directory.

```sh
python3 /path/to/gemini-delegator/scripts/invoke-gemini.py \
  --repo /path/to/repo --base FULL_BASE_SHA --head FULL_HEAD_SHA \
  --run-directory /path/outside/repo/review-unique

python3 /path/to/gemini-delegator/scripts/invoke-gemini.py \
  --repo /path/to/repo --working-tree \
  --model gemini-4-carbon --effort high --run-directory /path/outside/repo/review-unique

python3 /path/to/gemini-delegator/scripts/invoke-gemini.py \
  --repo /path/to/repo --head FULL_HEAD_SHA \
  --prompt-file /path/to/document-and-question.md

python3 /path/to/gemini-delegator/scripts/invoke-gemini.py \
  --prompt "Review this rollout plan for missing rollback steps: ..."
```

PowerShell uses the same arguments on one line. Use `--dry-run` for local preparation and compatibility checks without a model call; a dry run is not a review.

## Boundaries

- Gemini can read files and nothing else. The wrapper starts it as a purpose-built agent whose only tools are `read_file` and the `finish` call that returns the structured answer, and it passes session-only deny rules for file writes, shell commands, MCP, and URL reads. There is no shell, so do not expect command output, test runs, or `git` history from the review. Do not swap in `--dangerously-skip-permissions`, the default agent, or an edited settings file to get more out of it.
- Gemini has no search or directory-listing tool. It finds files through the manifest the wrapper writes and reads them whole. This suits diffs and bounded questions; it is weak at "find every usage" across a large repository, so narrow such objectives or name the files.
- This is not a read-access boundary. Gemini can read any absolute path the CLI permits, except the user's home directory, which is refused whenever the snapshot lives outside it (the usual case on macOS and Linux; see `home_read_denied` in the metadata). Reviewed content is sent to Google's model service. See [README.md](README.md) for what was verified and what was not.
- `agy` saves each conversation, including the source it read, under the user's Antigravity data. The wrapper deletes that conversation after the run and reports `conversation_cleanup`; pass `--keep-conversation` only when the user wants to open the run in Antigravity. A `failed:` or `skipped:` value means the conversation is still on disk: tell the user its ID.
- Snapshot preparation runs local Git under the caller's permissions, ignoring inherited `GIT_DIR`, `GIT_WORK_TREE`, and `GIT_INDEX_FILE`. It writes nothing into the source repository: no worktree registration, objects, or index changes. Git configuration and the installed executables must be trusted. Preflight and Git commands are time-bounded and their process trees are killed on timeout.
- Submodules are refused rather than silently omitted. Working evidence is limited to 64 MiB and 250 untracked files; untracked symlinks and out-of-tree paths are refused. Ignored files are not included. Do not broaden or silently truncate the scope to get past these gates.
- Artifacts can contain source, prompts, paths, and model output. Keep them private; do not upload them automatically. Temporary snapshots are cleaned up; ambiguous cleanup is reported and retained for inspection. SIGINT, SIGTERM, and SIGHUP end the run as `interrupted` and stop `agy`, except a signal the launcher ignored (as `nohup` does for SIGHUP), which stays ignored.
