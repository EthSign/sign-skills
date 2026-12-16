# Changelog

## 0.1.0 — 2026-12-15

First version.

### Added

- `SKILL.md`: the stage order (setup, draft, review, revise, polish), the five modes (setup, review, compare, polish, learn), the rules, and the report forms.
- `scripts/panel.py`: `config`, `freeze`, `checks`, `reader-prompt`, `answer`, `quotes`, `pairs` and `unblind` for the review; `style`, `marker-prompt`, `marks`, `edits` and `polished` for the language stage; `args`, which prints the workflow's arguments for each mode.
- `workflows/panel.js`: four modes. Review (one cold reader per seat and one rule checker), mark (one language marker per entry), edit (one language editor) and compare (one reader, blind).
- The language stage: markers say where the reading stumbled, one editor proposes wording, and every proposed edit is tested blind against the original. Only edits that win, and that the judge does not flag for a change of meaning, reach the polished copy.
- `assets/panel-template.md`: the panel file a document starts from.
- The standard lineup: every review and every polish reads on four models, `fable`, `opus`, `gemini-4-carbon` and `gemini-4-neon`. The template starts with it, and `panel.py config` and `panel.py args` print a note when a panel file leaves a model out, seats one outside the lineup, or leaves a seat on `claude` (the session's model). `sonnet`, `haiku` and `codex` are still accepted and are not in the lineup.
- The Gemini seats run without asking before each run. The owner is told once, at Setup, that those seats send the whole text to Google, and keeping them in the panel file is the standing yes. A review that ran without them says so in its report.
- A seat's `effort` defaults to `high` and is set by the workflow, not inherited from the session.

### Verified

- `scripts/panel.py` by its test suite (18 tests), and on two drafts of about 2,000 words for the review steps and one for the language steps.
- `workflows/panel.js` against stand-in agents, in all four modes: it builds the prompts, runs every agent with its model and effort, and returns the expected shape.
- A review, once, with real readers on a 1,800-word executive summary: two readers and the rule checker on two Claude models through the Workflow tool, and two readers on `gemini-4-neon` and `gemini-4-carbon` through `gemini-delegator` 1.2.0 with `--answer-schema`. All four answers came back in the reader's fields, `panel.py answer` copied the Gemini answers in, and all 58 quoted sentences were found in the text. The Gemini calls took about 2 and 6 minutes at `high` effort. The run led to four changes: the workflow script is copied into the run folder because the Workflow tool reads a script only from inside the project; `reader-prompt` and `marker-prompt` write the answer schema and print the delegator call; `answer` copies a finished answer in; and a panel whose seats all sit on another model still runs its rule checker.
- `pairs` on a revision that rewrote eleven of nineteen paragraphs. It had split long rewritten paragraphs into a removal and an addition, because the similarity check ran with `autojunk` on; it now runs with it off, and a block with as many new paragraphs as old ones is paired in place.
- A second review, of a 1,100-word summary, with five Claude seats and no Gemini seat: the session held the Gemini seats back for want of a fresh yes, and all the readers came from one maker. That run is why the lineup and the standing yes above were added.
- The language stage's prompts, once, with real readers run as plain subagents and not through the Workflow tool: two markers on two Claude models, one editor and one blind judge on a 2,000-word draft. The markers marked 19 sentences, 10 of them both; the editor proposed 14 edits, all found in the text, and left 5 marks alone as questions of content or order; the judge preferred 12 edits and saw no difference in 2. The trial led to two changes: the judge now gets the paragraph before as context, and two winning edits in one paragraph are both applied.

### Not yet verified

- The mark and edit modes through the Workflow tool with real models. Compare has run there twice, with one judge on Opus and one on the session's model, on seven pairs each.
- A marker on Gemini, and any seat or marker on Codex. `codex-delegator` has no `--answer-schema` yet.
- Whether the readers' findings hold up: in the one review, the two readers who repeated one of the page's two claims were both on Gemini and both in central-bank seats, so the run cannot say whether the seat or the model made the difference.
- Whether the blind judge is too easy on the editor. In the one trial it preferred 12 of 14 edits; the owner's reading of the polished copy is the check on that.
