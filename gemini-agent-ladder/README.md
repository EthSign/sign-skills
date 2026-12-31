# Gemini Agent Ladder

An Antigravity-native skill and plugin for Gemini 4 that routes substantial codebase research, parallel implementation, deep debugging, and clean-context verification across four subagent roles—designed to complement Antigravity's built-in **Orchestrator** rather than duplicate it.

Authoritative agent instructions live in [`SKILL.md`](SKILL.md). Detailed installation, customization, and recovery options live in [`references/installation.md`](references/installation.md). Release history is in [`CHANGELOG.md`](CHANGELOG.md).

## Why an Antigravity-native ladder

Antigravity's **Orchestrator** already pairs a frontier planner (Gemini 4 Neon or Carbon) with Gemini 4 Hydrogen for sequential single-thread execution, so this ladder does not route routine single-slice edits away from Orchestrator. Instead, it covers what Orchestrator does not do—and adds full tiered delegation when running directly on a pinned frontier model:

- **Context isolation (`ladder-scout` on `flash_lite`):** Keeps raw grep/file dumps out of the main conversation.
- **Parallel disjoint execution (`ladder-worker` on `flash`):** Fans out independent edits concurrently across disjoint files or isolated `share`/`branch` workspaces (and handles routine edits when running on a pinned Neon or Carbon session without Orchestrator).
- **Isolated deep work (`ladder-deep-worker` on `pro`):** Handles ambiguous debugging, complex migrations, and worker escalations in a focused context.
- **Clean-context verification (`ladder-verifier` on `pro`):** Reviews integrated changes independently and explicitly avoids `inherit`, preventing Orchestrator's Hydrogen execution turns from reviewing their own edits.

## Roles

| Role | Shipped tier | Purpose |
| --- | --- | --- |
| `ladder-scout` | `flash_lite` | Bounded read-only codebase and documentation lookups returning concise `path:line` evidence. |
| `ladder-worker` | `flash` | Scoped implementation following established patterns for parallel slices or non-Orchestrator sessions. |
| `ladder-deep-worker` | `pro` | Ambiguous debugging, complex refactors, migrations, and escalations from `ladder-worker`. |
| `ladder-verifier` | `pro` | Clean-context adversarial review of an integrated diff or consequential claim (never `inherit`). |

Antigravity's custom-agent frontmatter, `invoke_subagent`, and `run_workflow` expose coarse model tiers (`flash_lite`, `flash`, `pro`, `inherit`) rather than raw Gemini 4 IDs or per-subagent effort overrides. For large homogeneous fan-outs, `SKILL.md` routes to `run_workflow`; when the user explicitly runs `/swarm`, it guides exact per-worker Gemini 4 model and thinking-level selection via `swarm(action="models")`.

## Install

### Via the Agent Skills CLI (recommended)

Install `gemini-agent-ladder` for Antigravity globally using the open Agent Skills CLI:

```sh
npx skills add EthSign/sign-skills --skill gemini-agent-ladder --agent antigravity --global --yes
```

Omit `--global` for a project-only installation into `.agents/skills/gemini-agent-ladder/`.

This skill-only installation works immediately using Antigravity's built-in `research`, `define_subagent`, and `self` tools with the bundled role instructions in `assets/subagents/`.

### Native Antigravity plugin (custom agents + always-on routing)

Requires Python 3.9+ (standard library only). To also register the four custom subagents and an always-on `rules/AGENTS.md` as a toggleable Antigravity plugin (without touching your personal `AGENTS.md` or `GEMINI.md`), run the installer from the installed skill directory (or ask Antigravity to *"install the Gemini agent ladder plugin"*):

```sh
python3 ~/.gemini/config/skills/gemini-agent-ladder/scripts/install.py --dry-run
python3 ~/.gemini/config/skills/gemini-agent-ladder/scripts/install.py
python3 ~/.gemini/config/skills/gemini-agent-ladder/scripts/install.py --verify
```

Adjust the path if the skill landed in a project checkout (for example, `python3 gemini-agent-ladder/scripts/install.py` from a clone of this repository).

Default personal plugin target: `~/.gemini/config/plugins/gemini-agent-ladder/`.

Project-scoped plugin installation:

```sh
python3 ~/.gemini/config/skills/gemini-agent-ladder/scripts/install.py --project /path/to/repository
```

Toggle the plugin anytime from Antigravity's **Plugins** panel or via `agy plugin disable gemini-agent-ladder` / `agy plugin enable gemini-agent-ladder`.

## Maintain and remove

```sh
python3 gemini-agent-ladder/scripts/install.py --verify
python3 gemini-agent-ladder/scripts/install.py --uninstall --dry-run
python3 gemini-agent-ladder/scripts/install.py --uninstall
```

If `agy` is installed, you can validate the installed plugin directly:

```sh
agy plugin validate --strict ~/.gemini/config/plugins/gemini-agent-ladder
```

## Validation

```sh
python3 -m unittest discover -s gemini-agent-ladder/tests -v
```

The installer and test suite use only the Python standard library and run on Python 3.9+. Tests cover installation, idempotency, dry runs, static verification, conflict preservation, `--force` backups, frontmatter and manifest validation, interrupted-transaction recovery, symlink/junction protection, project-scoped installation, uninstall cleanup, and (when `agy` is on `PATH`) `agy plugin validate --strict`.

## Provenance

New local implementation inspired by Sign's `claude-agent-ladder` and `codex-agent-ladder` skills, redesigned around Antigravity's Orchestrator, plugin bundle format, subagent model tiers, reactive waiting model, `run_workflow`, and `/swarm`. See [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).
