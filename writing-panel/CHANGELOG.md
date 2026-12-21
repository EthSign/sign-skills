# Changelog

## 1.0.0 — 2026-12-20

The language stage has now run end to end with real readers on all four models, and a colleague's corrections to a page that two AI editing passes had been over were used to test it. See "Verified" and "What the trial showed".

### Added

- **A spelling check.** The panel file takes `"spelling": "american"` or `"british"`. `panel.py checks` then lists every word spelled the other way and every date written in the other order, says which hits are capitalised or in italics (a name, a title and a quotation keep their own spelling), and writes the list to `checks.json`. With no spelling set it says whether the text mixes the two. The language editor is told which spelling to write in, and `panel.py polished` reports any form the kept edits brought in. Verbs in -ize count as American, so a text in Oxford spelling leaves the setting out. No model is used.
- Setup asks which spelling the document keeps to. Learn says that a point a script can settle becomes a setting, not a question for a reader.
- `panel.py args --mode compare --inline`, for a reader that cannot open a file outside the project.

### Changed

- **The markers are asked about wording down to a single word** (a linking word that says the wrong relation between two clauses, a set phrase not in its usual form, several words where one would do) and to mark headings as well as sentences.
- **The editor and the blind reader open their input as files.** `args --mode edit` passes the paths of `marks-merged.json` and `style.json`, and `args --mode compare` writes the pairs to a temporary folder of their own, away from the run folder and the key, and passes that path. Before, the marks and the pairs travelled inside the workflow's arguments, which for a real page ran to tens of kilobytes copied by hand.
- **A footnote mark no longer joins two sentences.** `Cash is receding.[^6] As it goes…` was read as one sentence, so marks on different sentences were counted as agreement and the list of long sentences showed whole paragraphs. Chinese and Japanese sentences, which have no space between them, are now told apart as well.

- **The blind pairs are balanced between the two sides.** Each pair used to get a coin flip, and in the trial below the new wording landed on side A in 4 of 19 pairs. Every four pairs now hold two of each, in an order drawn afresh.

- **A run folder no longer records where files are on the machine.** `freeze.json` gave the source's absolute path, and the review's results repeated the path of the frozen text. Run folders sit in the document's repository and get committed, so `freeze` now writes a path from the run folder, or the file's name when the source is far away, and the review returns no path.

### Verified

- `scripts/panel.py` by its test suite, now 22 tests.
- **The language stage, end to end, through the Workflow tool with real models**, on a 1,700-word executive summary. Mark: two markers on Fable and Opus through the workflow, and two on `gemini-4-carbon` and `gemini-4-neon` through `gemini-delegator` 1.2.0 with `--answer-schema`; `panel.py answer --kind mark` copied both Gemini answers in. The four markers returned 47 marks, every quote was found in the text, and they fell on 24 sentences, 14 of them marked by two or more. Edit: one editor on Fable read the marks from the run folder and proposed 19 edits, all 19 found in the text, and left 6 marks alone as questions of content or settled terms. Compare: one judge on Opus read the 19 pairs from the blind copy, and its transcript shows it opened that file and no other. `polished` applied 17 edits. The Gemini markers took about 1.5 and 6 minutes at `high` effort.
- A marker on Gemini, which 0.1.0 listed as not verified.

### What the trial showed

The text was one a colleague had just corrected by hand in four places, so the trial could be set beside a person.

- **The script found the spelling, and the markers did not find the wording.** With the spelling set, `checks` listed all three British forms and all four day-first dates. Of the colleague's three points of wording (a wrong linking word, a set phrase in a heading, a phrase where one verb would do), no marker marked the first two and one marker of four marked the third, even with the sharper marker prompt above. A reader at reading pace notices where it stumbles, and does not notice a wrong word it reads straight through.
- **Style rules carry that kind of point.** Three style rules written from the colleague's comments were in the panel file, and the editor proposed all three corrections under them; the judge preferred each. So what a person catches in the wording belongs in `style_rules`, which is what Learn now says. This shows the rules work once someone has written them, not that the panel finds such points unprompted.
- **The judge is still easy on the editor.** It preferred the new wording in 18 of 19 pairs and saw no difference in one, after 12 of 14 in the earlier trial. It did flag a change of meaning in one pair, which was held back. The new wording won on side A all four times it sat there, so the result was not a lean to one side.

### Not yet verified

- Any seat or marker on Codex. `codex-delegator` has no `--answer-schema` yet.
- Whether the blind judge is too easy on the editor. Two trials, 30 of 33 edits preferred and none rejected. The owner's reading of the polished copy remains the check, and a second judge on another model is the obvious next test.
- Whether the readers' findings hold up against real readers, beyond the cases recorded in a panel file's table of what people caught.
- The language stage on a Chinese text. The script now tells Chinese sentences apart and counts Chinese characters, and no marker, editor or judge has read one.
- A blind reader that cannot open a file outside the project. `--inline` is there for it and has run only in the tests.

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
