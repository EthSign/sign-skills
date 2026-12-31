## Automatic Gemini Agent Ladder

Apply the `gemini-agent-ladder` skill automatically to substantial Antigravity codebase research, parallel implementation, debugging, and verification tasks. Read the skill's `SKILL.md` and follow its Orchestrator-aware routing, waiting, and escalation rules when applicable.

- Keep small lookups, dependent steps, and sequential single-slice edits under Orchestrator in the main session.
- Use `ladder-scout` (`flash_lite`) for context-isolated read-only research, `ladder-worker` (`flash`) for parallel disjoint slices or non-Orchestrator routine edits, `ladder-deep-worker` (`pro`) for ambiguous debugging or complex migrations, and `ladder-verifier` (`pro`, never `inherit`) for clean-context adversarial verification of integrated changes.
- Respect Antigravity's permissions, sandbox boundaries, concurrency limits, and any more specific user or project instructions.
