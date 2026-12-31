# Changelog

All notable changes to Gemini Agent Ladder are documented here.

## 1.0.0 - 2026-12-18

### Added

- Four Antigravity-native custom subagent profiles using valid Antigravity model tiers: `ladder-scout` (`flash_lite`), `ladder-worker` (`flash`), `ladder-deep-worker` (`pro`), and `ladder-verifier` (`pro`, explicitly avoiding `inherit` so Orchestrator Hydrogen turns do not self-review).
- Orchestrator-aware routing instructions in `SKILL.md` and `assets/routing.md` covering direct frontier sessions, Orchestrator coexistence, reactive waiting without polling, `run_workflow` high-fan-out delegation, and opt-in `/swarm` model/effort assignment.
- Python 3.9+ standard-library installer (`scripts/install.py`) that packages and manages `gemini-agent-ladder` as a native Antigravity plugin (global or `--project`) with preflight validation, atomic writes, ownership tracking, conflict protection with `--force` backups, interrupted-transaction recovery, static verification, and clean uninstall. It refuses linked configuration directories and empty target arguments, leaves files that change while it runs, and allows one installer per target at a time.
- Unit test suite (`tests/test_install.py`), including live `agy plugin validate --strict` verification when `agy` is installed.
