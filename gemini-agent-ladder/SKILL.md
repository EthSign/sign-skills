---
name: gemini-agent-ladder
description: Automatically route substantial Antigravity codebase research, parallel implementation, debugging, and clean-context review across tiered subagents (ladder-scout, ladder-worker, ladder-deep-worker, ladder-verifier) with Orchestrator-aware delegation, bounded escalation, and independent verification. Also install, update, verify, customize, or remove gemini-agent-ladder as an Antigravity plugin.
---

# Gemini Agent Ladder

Apply this routing policy automatically to substantial work within its description; no separate delegation request is needed. Zero subagents is a normal outcome, including for small lookups, single-file edits, or tightly coupled work where delegation would cost more than it helps. The four roles are optional entry points, not stages every task must traverse. These instructions request beneficial delegation within the user's task, subject to Antigravity's permissions, sandbox rules, and available tools.

## Coordinate with Orchestrator

Antigravity's built-in **Orchestrator** mode already pairs a frontier planner (Gemini 4 Neon or Carbon) with Gemini 4 Hydrogen for sequential single-thread execution. Do not duplicate what Orchestrator already handles:

- **When running in Orchestrator mode:** Keep sequential single-slice edits and routine single-thread test loops in the main session so Orchestrator executes them directly on Hydrogen. Use the ladder for what Orchestrator does not do: context-isolated read-only scouting (`ladder-scout`), **parallel** disjoint implementation slices (`ladder-worker`), isolated deep debugging/migrations (`ladder-deep-worker`), and clean-context adversarial verification (`ladder-verifier` pinned to `pro`—never `inherit`, because an `inherit` subagent spawned during a Hydrogen execution turn inherits Hydrogen and reviews its own edits).
- **When running on a pinned frontier model** (such as Gemini 4 Neon or Gemini 4 Carbon without Orchestrator): There is no automatic executor down-shifting, so delegate both bounded read-only lookups (`ladder-scout`) and scoped routine edits/tests (`ladder-worker`) whenever the quota or latency benefit exceeds startup cost.
- **When running on Gemini 4 Hydrogen** (or plans where `pro` is unavailable): Use `ladder-scout` (`flash_lite`) for context isolation and parallel searches. Escalate genuinely hard reasoning or verification to `pro` when available on the active plan. If `pro` is unavailable, disclose the limitation and continue hard reasoning on `inherit` or locally, but do verification only locally.

## Route work

| Role | Default tier | Delegate when |
| --- | --- | --- |
| `ladder-scout` | `flash_lite` | A bounded, read-only lookup, search, or doc check can return concise evidence without filling the main context with raw search output. |
| `ladder-worker` | `flash` | Scoped implementation has a clear goal, established patterns, and disjoint file ownership—especially for parallel slices or non-Orchestrator sessions. |
| `ladder-deep-worker` | `pro` | Ambiguous debugging, complex multi-file design, migrations, or tasks escalated from `ladder-worker` need deeper reasoning. |
| `ladder-verifier` | `pro` | A consequential or complex change benefits from clean-context adversarial review of actual source and behavior before reporting completion. |

Antigravity's `invoke_subagent`, `run_workflow`, and custom-agent frontmatter expose coarse model tiers (`flash_lite`, `flash`, `pro`, `inherit`) rather than raw Gemini 4 model IDs or per-subagent thinking-effort overrides:

- Start at the lightest tier likely to finish correctly, factoring in verification and retry cost.
- For `ladder-scout`, step up to `Model: "flash"` if a search spans complex cross-module wiring where `flash_lite` would miss nuance.
- For `ladder-deep-worker`, default to `Model: "pro"`. When the parent is already pinned to a stronger direct model (such as Gemini 4 Carbon or Neon XHigh, **not** Orchestrator) and the task warrants it, `Model: "inherit"` may be used intentionally.
- For `ladder-verifier`, always use `Model: "pro"`, never `inherit`, in every session type. If `pro` is unavailable, review in the main session and say that no independent verification took place.
- Plan and integrate in the main agent. Launch independent read-only scouts or disjoint workers concurrently in one turn. Start with up to two workers; add more only when each has a distinct, bounded slice and the speedup or isolation justifies the overhead.
- Give concurrent writers disjoint file ownership. Use `Workspace: "share"` (or `"branch"` when a full clone is needed) when concurrent edits or builds would collide in the shared working copy. Remember that `manage_subagents(action="kill")` deletes `share`/`branch` workspaces immediately, so merge or extract edits before killing a worker.
- Keep delegation one level deep: the main agent coordinates, and the four ladder roles return results without spawning children.

### Dynamic workflows and swarms

- **Many homogeneous slices (`run_workflow`):** When a task fans out across many independent items (such as 5+ files, modules, or review angles) or a staged pipeline, prefer `run_workflow` using `agent(..., type_name=..., model="flash_lite"|"flash"|"pro", schema=...)` instead of issuing many manual `invoke_subagent` calls. Note that `run_workflow` agents with `workspace="branch"` or `"share"` are deleted automatically when the agent exits, so return needed patches or findings via `finish` (or commit/export) before exiting.
- **Exact model and effort pinning (`/swarm`):** Do not call `swarm` unless the user explicitly invoked `/swarm` or requested a swarm. Inside an active `/swarm` session, inspect `swarm(action="models")` and assign exact Gemini 4 models and thinking levels per worker (for example, Hydrogen for routine workers, Neon for deep workers, and Carbon or high-effort Neon for verification) with `workspace: "share"` for concurrent writers.

## Spawn a role

Check `Available subagents` in the current session first:

1. **Native custom agent path (preferred):** When `ladder-scout`, `ladder-worker`, `ladder-deep-worker`, or `ladder-verifier` appears in `Available subagents` (from the installed plugin under `~/.gemini/config/plugins/gemini-agent-ladder/` or `<project>/.agents/plugins/gemini-agent-ladder/`), call `invoke_subagent` with that `TypeName`, a concise task-specific `Role`, and the intended `Model` tier (honoring any user customization pinned in the installed agent file).
2. **Skill-only / fallback path:** When native custom agents are not installed or not exposed in `Available subagents`:
   - For read-only codebase or doc scouting that does not require shell commands beyond read-only exploration, prefer built-in `research` with `Model: "flash_lite"` (or `"flash"`) and the instructions from [bundled role profiles](assets/subagents/).
   - For `ladder-worker`, `ladder-deep-worker`, or shell-capable `ladder-verifier`, register the role once per conversation with `define_subagent` (`EnableSubagentTools: false`; `EnableWriteTools: true` for workers and shell-running verifiers, `false` for non-shell read-only roles) using the matching prompt from [bundled role profiles](assets/subagents/), then call `invoke_subagent` with the target `Model`. If `define_subagent` is unavailable, invoke `self` (or `research` for read-only work) with the bundled role instructions in the prompt and the target `Model`.

Never silently override an explicit user model or agent requirement. If a requested tier is unavailable, disclose the substitution before continuing. Custom agents and fallback subagents inherit the parent's permissions and terminal sandbox unless run via built-in `research`; read-only roles that run shell commands avoid edits by instruction rather than a separate sandbox.

Give every delegated task:

- The concrete objective, relevant context, and acceptance criteria.
- Explicit scope, file ownership, user constraints, and required validation.
- For repository work: workspace path, relevant revision/diff or working-tree state, prior evidence, attempted approaches, and any completed checks so a replacement or verifier does not redo settled work.
- Expected output format: verdict/status first, changed files or findings with `path:line` evidence, checks run with actual results, and explicit uncertainties.

## Escalate, wait, and finish

Scouts and workers return `DONE`, `ESCALATE`, or `BLOCKED` with evidence. The verifier returns `PASS`, `FAIL`, or `UNCERTAIN`. Treat a reported success as a claim to validate.

- **Wait reactively, never poll:** Antigravity delivers subagent replies and background command completions automatically when you stop calling tools. After launching subagents or background commands, advance separate work in the parent or end your turn—never poll in a loop or run shell `sleep` timers.
- **Track long commands:** Pass `NotificationTimeoutSeconds` on long `run_command` calls and use `manage_task` to check or send input to an existing task ID. Never start a duplicate build or test suite because output is delayed.
- **Continue existing subagents:** When a worker returns an understood implementation or test failure, send a bounded repair request to that same subagent via `send_message` using its `conversationId` instead of spawning a duplicate worker.
- **Bounded escalation:** Classify failures before escalating. Allow one capability escalation per work item by default (for example, `flash` to `pro`, or handing an unresolved escalation back to the parent). A failing test command alone does not justify a heavier tier; escalate on unresolved reasoning, design ambiguity, or conflicting evidence.
- **Operational blockers:** Missing credentials, network restrictions, sandbox boundaries, or unavailable permissions are `BLOCKED`—a higher model tier does not grant access. Diagnose and surface the prerequisite.
- **Integrate and verify:** Inspect the integrated result in the main agent and run checks appropriate to the change. Reuse valid check output from the same snapshot; rerun only when files changed or evidence conflicts. A verifier `PASS` does not authorize committing, pushing, merging, deploying, or messaging others.

## Manage the installation

For plugin installation, updates, static verification, customization, or removal, read [installation.md](references/installation.md). Management requests do not require spawning subagents. Honor the user's chosen mode: if they want skill-only usage without installing the native plugin, do not run `scripts/install.py`. Explicit task instructions and project rules take precedence over these defaults.
