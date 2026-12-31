# Installation and maintenance

## Skill-only installation via the Agent Skills CLI

Install with the open Agent Skills CLI:

```sh
npx skills add EthSign/sign-skills --skill gemini-agent-ladder --agent antigravity --global --yes
```

Omit `--global` to install into the current project's `.agents/skills/gemini-agent-ladder/` directory. You can also copy `gemini-agent-ladder/` manually into `.agents/skills/gemini-agent-ladder/` or `~/.gemini/config/skills/gemini-agent-ladder/`.

In skill-only mode, Antigravity loads the skill on demand and delegates via the fallback path in [SKILL.md](../SKILL.md#spawn-a-role) (`research`, `define_subagent`, or `self` using the bundled prompts in `assets/subagents/`). Do not run `scripts/install.py` when the user asks for skill-only installation. Keep `SKILL.md`, `agents/`, `assets/`, `references/`, and `scripts/` together if you plan to run the plugin installer later.

## Native Antigravity plugin installation

Requires Python 3.9+ (standard library only). Installing as a native Antigravity plugin packages the skill, all four custom subagents, and the always-on routing rule into one toggleable unit without modifying your personal `AGENTS.md` or `GEMINI.md`.

Resolve `scripts/install.py` relative to this skill and run:

```sh
python3 /path/to/gemini-agent-ladder/scripts/install.py --dry-run
python3 /path/to/gemini-agent-ladder/scripts/install.py
python3 /path/to/gemini-agent-ladder/scripts/install.py --verify
```

Default personal installation writes into `~/.gemini/config/`:

- `~/.gemini/config/plugins/gemini-agent-ladder/plugin.json`: plugin manifest.
- `~/.gemini/config/plugins/gemini-agent-ladder/rules/AGENTS.md`: always-on automatic routing rule (active only while the plugin is enabled).
- `~/.gemini/config/plugins/gemini-agent-ladder/agents/ladder-*.md`: four custom subagent definitions (`ladder-scout`, `ladder-worker`, `ladder-deep-worker`, `ladder-verifier`).
- `~/.gemini/config/plugins/gemini-agent-ladder/skills/gemini-agent-ladder/`: discoverable skill and bundled resources.
- `~/.gemini/config/gemini-agent-ladder.manifest.json`: ownership hashes (stored outside the plugin directory so `agy plugin validate --strict` stays clean).

Targeting options (mutually exclusive):

- Default: `~/.gemini/config/` (personal global Antigravity config).
- `--config-dir PATH`: target an alternate global Antigravity config directory.
- `--project PATH`: install into an existing repository at `PATH/.agents/plugins/gemini-agent-ladder/` with manifest at `PATH/.agents/gemini-agent-ladder.manifest.json`.

Antigravity discovers newly created local plugins that need no setup automatically on the next turn. If the desktop **Plugins** UI has not cached the new directory yet, refresh the UI or restart the desktop app. Toggle the plugin anytime in Antigravity **Plugins** settings or with `agy plugin disable gemini-agent-ladder` / `agy plugin enable gemini-agent-ladder`.

If `agy` is installed, you can also validate the installed plugin directly against Antigravity's loader:

```sh
agy plugin validate --strict ~/.gemini/config/plugins/gemini-agent-ladder
```

## Updates and conflicts

Rerun `scripts/install.py` from an updated copy of the package to upgrade. Running the installed copy cannot upgrade anything; it reports files edited in place as customized and keeps them. The installer replaces files only when their current SHA-256 matches the last managed version recorded in the manifest. Pre-existing identical files created outside the installer are accepted without taking ownership. Locally edited or conflicting files are skipped and reported.

Exit codes:

- `0`: operation completed, or `--verify` matched this package.
- `1`: conflicts, differences, or a pending interrupted transaction require attention (non-conflicting changes still record ownership).
- `2`: invalid source package, invalid agent frontmatter, invalid manifest, unsafe path/symlink, or another error.

Use `--force` only when the user authorizes replacing conflicting files (install/update only). Before overwriting a conflict, `--force` writes a uniquely named `.bak` copy next to the target. The installer never follows destination symlinks or Windows junctions, even with `--force`, and refuses a configuration directory that is itself a link. If a file changes while the installer is working, or another installer is already working on the same target, it stops with exit code `2`; rerun the same command.

`--dry-run` prints planned changes without writing. `--verify` checks installed plugin files against this package without making model calls or modifying files.

## Customize

Each shipped custom agent sets an Antigravity model tier in YAML frontmatter:

| Agent | Shipped `model` tier |
| --- | --- |
| `ladder-scout` | `flash_lite` |
| `ladder-worker` | `flash` |
| `ladder-deep-worker` | `pro` |
| `ladder-verifier` | `pro` |

Antigravity's custom-agent loader accepts only the tier keywords `inherit`, `flash_lite`, `flash`, and `pro` (raw Gemini 4 model IDs such as `gemini-4-neon` are rejected by the loader and by `scripts/install.py` during preflight). Keep `ladder-verifier` on `pro`, never `inherit`, so Hydrogen execution turns do not inherit Hydrogen to review their own edits.

To customize a role for one machine, edit the installed agent file under `plugins/gemini-agent-ladder/agents/`; future updates preserve edited files and report them as conflicts. To customize for a team, edit `assets/subagents/` or `assets/routing.md` in your copy of the skill and rerun `scripts/install.py`.

Read-only roles (`ladder-scout` and `ladder-verifier`) omit explicit tool allowlists so they work portably across Antigravity App, `agy` CLI, and IDE tool naming. They inherit parent permissions and enforce read-only behavior by instruction (use built-in `research` when you want a read-only sandbox for pure lookups).

## Interrupted operations

Before mutating files, the installer writes `gemini-agent-ladder.transaction.json` beside the manifest. If an install, update, or uninstall is interrupted, rerun the command for the same target to reconcile ownership against the bytes actually present on disk. Recovery never replays writes over later user edits and never claims pre-existing unowned files.

`--dry-run` and `--verify` report a pending transaction journal and exit `1` without modifying it. Do not delete a pending journal manually.

## Remove

```sh
python3 /path/to/gemini-agent-ladder/scripts/install.py --uninstall --dry-run
python3 /path/to/gemini-agent-ladder/scripts/install.py --uninstall
```

Removal deletes only manifest-owned unmodified files and removes the directories that held them once they are empty. Other directories are left alone. Customized files and `.bak` backups remain intact. Pass the same `--project` or `--config-dir` target used during installation.

## Validation

Run the installer test suite (standard library only):

```sh
python3 -m unittest discover -s /path/to/gemini-agent-ladder/tests -v
```

When `agy` is available on `PATH`, the test suite also validates an installed plugin with `agy plugin validate --strict`.

Runtime routing verification is a separate model-consuming check. When requested, delegate a tiny read-only fixture to `ladder-scout` and `ladder-verifier` and confirm both appear and complete cleanly in Antigravity's subagent view.
