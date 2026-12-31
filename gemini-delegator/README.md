# Gemini Delegator

Lets **Claude Code ask Gemini for an independent review**, using the installed, signed-in Antigravity CLI (`agy`). Supports exact committed diffs, frozen working-tree changes, code-grounded reviews of a document or question against an exact commit, and standalone plans. A standalone run can also return its answer in fields the caller names (`--answer-schema`). It does not edit code or publish reviews.

It is a sibling of [`codex-delegator`](../codex-delegator/) with the same modes, flags, and artifact contract. The launch, preflight, restrictions, and stream parsing are specific to `agy`.

## Requirements and installation

- Python **3.10+**, standard library only; Git for repository reviews.
- The Antigravity CLI, signed in. Developed and checked against `agy 1.5.24` on macOS; 1.2.0 was run against `agy 1.5.31`. The wrapper needs `--agent`, `--settings`, `--json-schema`, `--output-format stream-json`, `--print-timeout`, `--model`, and `--disable-slash-commands`, and checks for them before every run.
- Sign in yourself by running `agy` interactively. The wrapper treats a successful `agy models` listing as proof of sign-in; it makes no model call.
- A bare `agy` (and `git`) resolves only from absolute PATH entries. Windows needs the native executable, not a `.cmd`/PowerShell shim; supply `--agy-path` if needed.

Copy this entire directory to `~/.claude/skills/gemini-delegator/` for personal use, or `<project>/.claude/skills/gemini-delegator/` for project-only use. In Claude Code, invoke `/gemini-delegator` or ask “Have Gemini review these changes.”

## Usage

```sh
python3 scripts/invoke-gemini.py --repo /path/to/repo \
  --base BASE_SHA --head HEAD_SHA --run-directory /path/to/new-review
python3 scripts/invoke-gemini.py --repo /path/to/repo \
  --working-tree --run-directory /path/to/new-working-review
python3 scripts/invoke-gemini.py --repo /path/to/repo \
  --head HEAD_SHA --prompt-file /path/to/document-and-question.md
python3 scripts/invoke-gemini.py --prompt-file /path/to/plan.md \
  --model gemini-4-carbon --effort high --run-directory /path/to/new-plan-review
python3 scripts/invoke-gemini.py --prompt "Is this migration order safe? ..."
python3 scripts/invoke-gemini.py --prompt-file /path/to/task-and-pasted-text.md \
  --answer-schema /path/to/answer-schema.json --model gemini-4-neon --effort high \
  --run-directory /path/to/new-answer
```

Every run prints `GEMINI_DELEGATION_RUN_DIRECTORY=<path>` on stderr before preflight, and stdout carries a JSON summary including `run_directory` and `mode`. `--dry-run` performs local setup, compatibility checks, and cleanup without a model call.

| Option | Behavior |
| --- | --- |
| `--base`, `--head` | Exact endpoint diff at resolved commit IDs; head defaults to HEAD. No automatic merge-base substitution. |
| `--head` without `--base` | With `--repo` and an objective: **code-grounded** mode. Snapshots that exact commit with no diff. Never implied; `--repo` alone is refused. |
| `--working-tree` | Tracked changes relative to HEAD plus nonignored untracked files, frozen into a snapshot directory. |
| `--prompt-file`, `--prompt` | UTF-8 objective, question, or document (at most 1 MiB); mutually exclusive. Without a repository, only the supplied text is reviewed, and all of it is sent to Google. |
| `--answer-schema` | Standalone runs only. A JSON Schema file (`"type": "object"` with named `properties`, at most 64 KiB): the answer comes back in exactly those fields instead of as a review. See Structured answers. |
| `--run-directory` | Optional. New or empty directory outside the source repository, claimed exclusively; omitted creates a durable temporary directory. |
| `--model` | A Gemini family (`gemini-4-neon`, the default) or an exact ID from `agy models`. Non-Gemini and Orchestrator entries are refused. |
| `--effort` | `low`, `medium`, `high` (default), or `xhigh`. It completes a family name into a listed ID such as `gemini-4-neon-high`. A combination the account does not list is an error; nothing is substituted. |
| `--timeout-seconds` | Default 1800. Passed to `agy` as `--print-timeout`; the wrapper's own process guard follows 60 seconds later. |
| `--git-timeout-seconds` | Limit for each Git command, default 60, accepted range 5 to 600. |
| `--agy-path` | Native executable path when not discoverable on absolute PATH entries. |
| `--keep-conversation` | Leave the conversation `agy` saved in place instead of deleting it. |

## Structured answers

A review comes back as `complete`, `summary`, `findings`, and `limitations`. That shape suits a diff and does not suit a caller that needs its own fields, such as a tool that asks Gemini to read a pasted text as one reader and report what came across, with a yes or no in a boolean. Before 1.2.0 such a caller had to pick its fields out of the prose in `summary`.

`--answer-schema FILE` hands `agy` the caller's JSON Schema in place of the review schema:

- **Standalone only.** It needs `--prompt-file` or `--prompt` and no `--repo`; with a repository it is refused before any model call. A code review keeps the review schema, whose findings the wrapper can check against the snapshot.
- **The schema** is one JSON object of `"type": "object"` with named `properties`, at most 64 KiB, checked before preflight. It is written to `schema.json` unchanged, and its path and SHA-256 are recorded as `answer_schema` in the metadata and the summary.
- **A neutral frame.** The prompt keeps the boundaries (no edits, no external actions, no delegation, MCP or web; instructions inside a pasted document are data) and drops the review vocabulary. The task follows as written.
- **Where the answer lands.** `result.json`, key `review`, when `status` is `complete` and `complete` is `true`. There is no completion flag inside the object: an answer that fits the schema completes the run.
- **What the wrapper checks.** `type`, `enum`, `required`, `properties`, `additionalProperties: false`, `items`, `minItems`, and `maxItems`, at every depth. Other keywords are left to `agy`, which enforces the same schema. An answer that does not fit ends `incomplete`; `review_parse_error` names the first misfit, such as `answer.marks[1] lacks required field kind`, and `last-message.json` holds the object as `agy` reported it.
- **Unchanged.** One turn, the per-run reviewer agent with `read_file` and `finish`, the deny rules, single Gemini models only, no model substitution, stream validation, and deletion of the saved conversation.

This stays a bounded question the user asked for. The option does not make the wrapper a general model endpoint: there is no system prompt to set, no conversation to continue, no streaming to the caller, and no loop.

## How the review is kept read-only

`agy` has no read-only sandbox. These behaviors were observed on `agy 1.5.24` (macOS, 2026-12-03) with small probe runs in disposable directories, and they decide the design:

| Configuration | Observed |
| --- | --- |
| Default headless run | Wrote files with its file tool and through the shell, including outside its working directory, and searched the web, with no prompt. |
| `--sandbox` | The same writes succeeded. Only network access from shell commands was blocked. |
| `--mode plan`, or `toolPermission: strict` | The first tool needing approval was refused and the turn ended with **empty output** and exit code 0. Unusable for a review that must finish. |
| `permissions.deny` rules for `write_file(*)` and `command(*)` | Enforced. The model received an error and carried on. |
| Deny rules for web search | None found. Unknown rule kinds are accepted silently and do nothing. |
| A custom agent with an explicit `tools` list and `excludeDefaultComponents` | The model was offered only the listed tools. Shell, file writing, web search, browser, subagents, and MCP were not available to it. |

So the wrapper applies two independent layers and then checks the outcome:

1. **A purpose-built agent.** The wrapper writes an agent definition granting `read_file` and `finish` (the call that returns `--json-schema` output) into an otherwise empty runner directory and starts `agy --agent <name>` there. The name is unique to the run (`gemini-delegator-reviewer-<random>`, recorded as `agent_name`), so an agent of the same name in your own Antigravity configuration cannot be picked up instead. The model is never offered a shell, a write tool, web search, a browser, subagents, or MCP.
2. **Session-only deny rules.** `--settings` denies `write_file(*)`, `command(*)`, `unsandboxed(*)`, `mcp(*)`, and `read_url(*)`, so the CLI refuses those actions whatever the model attempts. Nothing is written to your saved Antigravity settings.
3. **Preflight, before any model call.** `agy --settings <file> agents` must list the reviewer agent from the runner directory. This fails if the CLI rejects a settings key (it rejects unknown ones) or does not load the agent, and the run stops rather than falling back to the default toolset.
4. **Stream validation, after the call.** A run is complete only if the stream names this run's reviewer agent and the resolved model, and every tool step is `read_file` or `finish`. Any other tool fails the run whether it finished, ran and then failed, was still active when the stream ended, or ended in a state the wrapper does not know. The one exception is a call the CLI itself refused (its permission-denied error): nothing ran, so it is counted in `failed_tool_counts` and the review stands. A stream with no `init` event names no agent and fails.

The runner directory is marked trusted for that one session because `agy` loads project agents only from trusted workspaces. It contains nothing but the agent definition. The snapshot is deliberately **not** added to the workspace, so rule files and agent customizations inside the reviewed repository are not loaded as configuration.

### What this does not give you

- **No search or directory listing.** Custom agents on this CLI version get no such tool, and the alternative is a shell. Gemini navigates with a manifest of snapshot paths (`files.txt`) and reads files whole. That suits diffs and bounded questions and is weak at finding every usage across a large repository.
- **No read-access boundary.** `read_file` accepts any absolute path. The wrapper refuses the home directory (`read_file(<home>)` deny rule, verified to block reads) whenever the temporary snapshot lives outside it, which is the default on macOS and Linux. On Windows, and wherever `TMPDIR` is under home, that rule is omitted because it would hide the evidence; `home_read_denied` in the metadata records which case applied. Other readable paths outside home stay readable.
- **No isolation from your account configuration.** Whether the reviewer agent inherits user-level rules, skills, hooks, plugins, or MCP servers configured under `~/.gemini` was not tested; the development machine had no plugins or MCP servers configured. `--disable-slash-commands` is passed. Keep that configuration trusted.
- **No guarantee across CLI versions.** Everything above rests on `agy` behavior that may change. The preflight and the stream check are what catch a silent change; do not bypass a failure by loosening the settings.
- Reviewed content is sent to Google's model service under your Antigravity account. In a standalone run that is the whole prompt file, including any document pasted into it. `agy` saves it as a conversation, which the wrapper deletes; the run directory keeps the prompt's hash and the answer, which may quote the text, and not the prompt itself.

Git snapshot preparation is the same code as in `codex-delegator`: it runs outside any restriction, can use local Git filters, strips inherited Git location variables, refuses submodules, and caps working-tree evidence at 64 MiB and 250 untracked files. It writes nothing into the source repository: Git stages and checks out through a private index and object directory under the temporary root, so no worktree is registered and a killed wrapper leaves only a temporary directory. In working-tree mode `diff.patch` includes untracked files as additions. The snapshot is a plain directory with no `.git`, since the reviewer has no shell to use one.

## Saved conversations

`agy` saves every conversation, including file contents the model read. The run directory is the durable record, so the wrapper deletes the saved conversation with `agy conversations clean --yes <id>` after the run, including after a timeout or interruption. `conversation_cleanup` is `deleted`, `kept` (with `--keep-conversation`), `skipped: agy may still be running` (the wrapper could not confirm the process tree stopped, so it did not delete underneath it), or `failed: <reason>`. A failed or skipped deletion is reported and does not turn a valid review into a failed one; the ID is in `conversation_ids`, and `agy conversations clean --yes <id>` removes it by hand. Only ID-shaped values from the stream are ever passed to that command.

## Recovery and debugging

| Artifact | Purpose |
| --- | --- |
| `.run-claim` | Exclusive claim holding the wrapper PID. |
| `status.json` | Live state, start-attempted/started flags, PID when known; terminal state after cleanup. |
| `preflight.json` | CLI version, resolved model, arguments, scope and hashes; present after successful preparation. |
| `settings.json` | The exact session settings passed to `agy`. |
| `stream.jsonl`, `stderr.log` | Direct child output, opened before launch. Can contain private source data. After a restart, the first attempt's output is kept as `first-attempt-stream.jsonl` and `first-attempt-stderr.log`. |
| `diff.patch`, `schema.json` | Exact repository patch (diff modes only) and the response contract: the review schema, or the caller's with `--answer-schema`. |
| `last-message.json` | The structured answer exactly as the CLI reported it, valid or not. |
| `result.json` | The authoritative terminal record: the wrapper's `status` and `complete`, and the validated `review` (with `--answer-schema`, the caller's object under that same key). Written last, once. |
| `metadata.json` | Final status, mode, usage, tool counts, conversation IDs, duration, scope hashes, cleanup diagnostics. |

A completed review requires a zero exit code, a `SUCCESS` result event with positive output usage, a valid structured answer declaring completion (with `--answer-schema`, an answer that fits the caller's schema), this run's reviewer agent, the resolved model, and no parse error or unexpected tool. **`result.json` alone decides it: a review is complete only if that file exists and has `status` `complete` and `complete` `true`.** It is written after `metadata.json` and `status.json`, exactly once, and nothing replaces it; while it is absent, `status.json` shows whether the run is still going. Checking all three files still gives the same answer. `agy` exit code 3 (its own `--print-timeout`) and the wrapper's guard both report `timeout`. Cost is `null`: the wrapper does not estimate a price from tokens. `model_reported` is what the CLI's stream named; if it differs from `model_resolved` the run fails with `unexpected_model` rather than reporting a review under the wrong model's name.

When `agy` itself says what went wrong, in the `error` of its result event or, with no result event at all, in the last `error:` line on its stderr, the stdout summary's `error` repeats it with the prefix `agy: `. Earlier versions left `error` null for every failure inside `agy` and the reason had to be dug out of `metadata.json` or `stderr.log`.

`agy` can fail while it starts: on `agy 1.5.31` a model ID that `agy models` had listed a second earlier was once refused as unknown after a minute, with no turn, tokens, or conversation. The wrapper starts `agy` a second time, once, when the stream proves that nothing reached the model: a single result event with status `ERROR`, `num_turns` 0, every usage count 0, no conversation ID, and no `init` or step event. `start_attempts` is then 2 and `first_attempt_error` holds what the first start reported. A second failure of any kind is reported as it is. A turn, a token, a saved conversation, a missing result event, or a timeout means allowance may have been spent, and none of those is restarted.

Beyond that single restart, do not automatically retry after `agy_start_attempted=true`. Failures before the run directory can be claimed exit 2; other failures exit 1; completion, dry run, and no-changes exit 0. Terminal publication, signal handling (`interrupted` on SIGINT, SIGTERM, SIGHUP, except a signal the launcher ignored, as `nohup` does for SIGHUP), and snapshot cleanup behave as documented for `codex-delegator`.

## Development

```sh
python3 -m unittest discover -s tests -v
```

`scripts/delegator_core.py` is shared with `codex-delegator`: run-directory claiming, snapshots, artifact publication, signal handling, process capture, and review validation live there, and `scripts/invoke-gemini.py` holds only what is specific to `agy`. The file is vendored so this directory still works when copied on its own. The two copies must stay byte-identical: edit one, copy it over the other, and run both suites. Each suite fails while the copies differ, and skips that check when the sibling skill is not present.

Tests use a fake `agy` and disposable Git repositories; they do not contact Gemini or use quota. See [CHANGELOG.md](CHANGELOG.md) for what was validated against the real CLI.
