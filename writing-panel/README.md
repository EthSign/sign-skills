# Writing Panel

Writing Panel is a Claude Code skill that reviews a piece of writing, and then
polishes its language, with a small panel of AI readers. It starts from the
purpose of the piece, gives no scores, tests every proposed edit blind, and
never changes the document itself. The authoritative agent instructions are in
[`SKILL.md`](SKILL.md). Release history is in [`CHANGELOG.md`](CHANGELOG.md).

It was built after three failures of free-form AI review panels on a long white
paper:

- **The panels judged the text and never the purpose.** Six-seat panels scored
  the paper and passed it. Human readers then asked what no seat had asked:
  who is this for, what do I gain, why does this page exist.
- **The score became the target.** Each round rewrote the text toward whatever
  raised the number, and the writing got stranger as the score rose.
- **The language was left to the owner.** Text that passed review still had
  sentences a person had to read twice, and a person fixed them by hand.

## How it works

| Mode | What happens | Agents |
| --- | --- | --- |
| Setup | You and Claude write the document's panel file, starting with a half-page purpose page | 0 |
| Review | Four cold readers, one on each model of the lineup, and one rule checker read a frozen copy of the text, once | 5 |
| Compare | After an edit, one fresh reader sees old and new wording unlabelled and picks one, or says "no difference" | 1 |
| Polish | Once the content is settled: four readers mark where the reading stumbled, one editor proposes wording, and one fresh reader judges each edit blind | 6 |
| Learn | A human reader's point that the panel missed becomes a question every later run asks, or a setting the script checks | 0 |

The rules it holds to:

1. **Purpose first.** No reader runs until the owner has agreed the purpose
   page: the one main reader, what they believe coming in, how much they read,
   what they should do afterwards, and what you want from the piece.
2. **No scores.** Readers say back what came across, who the page seems written
   for, what it asks of them and which questions it left unanswered. The
   moderator compares that with the promise on the purpose page.
3. **Readers read cold.** A reader gets a seat and the text, and nothing about
   what the page is meant to say.
4. **A finding counts when two readers raise it independently, or the rule
   checker does.** The rest is reported as one reader's view.
5. **One pass, no edits.** The panel reports and stops. The owner decides what
   to change.
6. **Edits are tested blind.** An edit that does not win a side-by-side read
   goes back.
7. **People outrank the panel.** What a human catches is added to the panel
   file.
8. **Content before language.** The language stage runs only after the owner
   calls the content settled, and its edits may not change what the text says.
   An edit that does not win its blind read, or that the judge says changes
   the meaning, is not applied.

The stages run in order: set up the purpose page, draft, review, revise,
polish. Drafting and revising are ordinary writing by the owner or by Claude
in the session; the skill does not draft. The polish writes a polished copy
beside the report, and the owner decides what goes into the document.

Word counts, term checks, the spelling check, repeated phrases, the check that
every quoted sentence really is in the text, the blind pairing of old and new
wording and the applying of the edits that won are done by
[`scripts/panel.py`](scripts/panel.py) and use no model.

The spelling check is one line in the panel file: `"spelling": "american"` or
`"british"`. Every run then lists the words spelled the other way and the
dates written in the other order, marks the ones that may be a name or a
title, and tells the language editor which spelling to write in. It was added
after a colleague had to ask for one spelling on a page two AI editing passes
had already been over.

## Why four readers on four models

More readers of the same kind add little. Readers on one model share blind
spots, so a second reader on it mostly repeats the first, and with many
readers almost any remark is raised twice, which defeats rule 4. So every
review and every polish sits on the same four models: Fable, Opus, Gemini
Carbon and Gemini Neon. Two makers, two models each, and a shared finding is
worth most when it was reached on both sides. Sonnet and Haiku are left out:
a smaller model from a maker already seated adds a voice to the count and no
new view. The roles are spent on differences too: the main reader on models
from both makers, and the reader with most to lose. A fifth reader earns its
place only when it brings a stake the four lack.

The two Gemini seats send the whole text to Google under the owner's account.
The owner agrees to that once, when the panel file is set up, and the skill
does not ask again before each run. A text that must not leave the machine
gets a panel file without those seats, and its report says the lineup was
short.

Every seat and the rule checker run at `high` thinking effort by default, set
in the workflow and not inherited from the session, so two runs are comparable
and there is nothing to tune. A seat can override it in the panel file. For a long document the panel runs
chapter by chapter.

## The panel file

Each document has one panel file in its own repository, for example
`knowledge/<document>/panel.md`. It holds the purpose page, the house rules,
the open points, a table of what people caught and the panel missed, and one
JSON block with the seats, the checkable rules, the spelling and the settings
of the language stage. Start from
[`assets/panel-template.md`](assets/panel-template.md). The skill itself holds
nothing about any one document.

## Requirements

- Claude Code with the Workflow tool. Without it the skill falls back to plain
  subagents with the same prompts.
- Python 3.9 or later, standard library only.
- [`gemini-delegator`](../gemini-delegator/) 1.2.0 or later, for the two
  Gemini seats of the standard lineup; it needs that version's
  `--answer-schema` so the answer comes back in the panel's fields. Without
  it those seats stay empty and the report says so.
  [`codex-delegator`](../codex-delegator/) has no such option yet.

## Install

Copy this folder to `~/.claude/skills/writing-panel/`, or to
`.claude/skills/writing-panel/` in a repository. Then ask Claude Code to review
a document, or type `/writing-panel`.

## Tests

```sh
python3 -m unittest discover -s tests
```

The tests cover the script, and check (where `node` is installed) that the
answer schemas handed to a delegator match the workflow's. The workflow in
[`workflows/panel.js`](workflows/panel.js) has run real reviews and one whole
language stage (mark, edit and compare) with readers on all four models. See
the changelog for what that showed and for what has not been verified.

## Limits

- The readers are AI readers. None is the real reader, and the panel is a
  filter before a person reads the page, not a replacement for one.
- A say-back can be satisfied by repeating the message in every paragraph. The
  blind comparison and the word count are there to catch that, and the owner's
  own reading is the last check.
- The skill reviews and polishes. It does not draft, and it does not write
  into the document.
- An AI judge can prefer prose that only sounds smooth. In two trials it
  preferred 30 of the editor's 33 edits and rejected none. The polish report
  shows every kept edit as before and after so that the owner can overrule it.
- Markers read at a reader's pace. They find sentences that have to be read
  twice, and they miss a wrong linking word or a set phrase that is slightly
  off. Those reach the page through the panel file's `style_rules`, which is
  where a person's corrections should be written down.
