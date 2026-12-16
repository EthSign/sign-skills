# Changelog

## 0.1.0 — 2026-12-15

First version.

### Added

- `SKILL.md`: the stage order (setup, draft, review, revise, polish), the five modes (setup, review, compare, polish, learn), the rules, and the report forms.
- `scripts/panel.py`: `config`, `freeze`, `checks`, `reader-prompt`, `quotes`, `pairs` and `unblind` for the review; `style`, `marker-prompt`, `marks`, `edits` and `polished` for the language stage; `args`, which prints the workflow's arguments for each mode.
- `workflows/panel.js`: four modes. Review (one cold reader per seat and one rule checker), mark (one language marker per entry), edit (one language editor) and compare (one reader, blind).
- The language stage: markers say where the reading stumbled, one editor proposes wording, and every proposed edit is tested blind against the original. Only edits that win, and that the judge does not flag for a change of meaning, reach the polished copy.
- `assets/panel-template.md`: the panel file a document starts from.
- A seat's `model` may be `claude` (the session's model), a pinned Claude model (`fable`, `opus`, `sonnet`, `haiku`), or `gemini` or `codex` through the delegator skills, with `variant` naming the Gemini or Codex model.
- A seat's `effort` defaults to `high` and is set by the workflow, not inherited from the session.

### Verified

- `scripts/panel.py` by its test suite, and on a 2,000-word draft for both the review steps and the language steps.
- `workflows/panel.js` against stand-in agents, in all four modes: it builds the prompts, runs every agent with its model and effort, and returns the expected shape.
- The language stage's prompts, once, with real readers run as plain subagents and not through the Workflow tool: two markers on two Claude models, one editor and one blind judge on a 2,000-word draft. The markers marked 19 sentences, 10 of them both; the editor proposed 14 edits, all found in the text, and left 5 marks alone as questions of content or order; the judge preferred 12 edits and saw no difference in 2. The trial led to two changes: the judge now gets the paragraph before as context, and two winning edits in one paragraph are both applied.

### Not yet verified

- Any mode through the Workflow tool with real models, where the answers come back in a fixed form.
- A review with real readers. No model has read a text as a seat.
- A seat or a marker on Gemini or Codex through the delegator skills.
- Whether the blind judge is too easy on the editor. In the one trial it preferred 12 of 14 edits; the owner's reading of the polished copy is the check on that.
