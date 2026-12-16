# Changelog

## 0.1.0 — 2026-12-15

First version.

### Added

- `SKILL.md`: the four modes (setup, review, compare, learn), the rules, and the report form.
- `scripts/panel.py`: `config`, `freeze`, `checks`, `reader-prompt`, `quotes`, `pairs` and `unblind`.
- `workflows/panel.js`: the review workflow (one cold reader per seat and one rule checker) and the compare workflow (one reader, blind).
- `assets/panel-template.md`: the panel file a document starts from.
- A seat's `model` may be `claude` (the session's model), a pinned Claude model (`fable`, `opus`, `sonnet`, `haiku`), or `gemini` or `codex` through the delegator skills, with `variant` naming the Gemini or Codex model.
- A seat's `effort` defaults to `high` and is set by the workflow, not inherited from the session.

### Verified

- `scripts/panel.py` by its test suite and on a 2,000-word draft.
- `workflows/panel.js` against stand-in agents: it builds the prompts, runs every seat and the checker, and returns the expected shape.

### Not yet verified

- A review with real readers. No model has read a text through the workflow.
- A seat on Gemini or Codex through the delegator skills.
