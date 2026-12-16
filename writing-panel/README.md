# Writing Panel

Writing Panel is a Claude Code skill that reviews a piece of writing with a
small panel of AI readers. It starts from the purpose of the piece, gives no
scores, and never edits. The authoritative agent instructions are in
[`SKILL.md`](SKILL.md). Release history is in [`CHANGELOG.md`](CHANGELOG.md).

It was built after two failures of free-form AI review panels on a long white
paper:

- **The panels judged the text and never the purpose.** Six-seat panels scored
  the paper and passed it. Human readers then asked what no seat had asked:
  who is this for, what do I gain, why does this page exist.
- **The score became the target.** Each round rewrote the text toward whatever
  raised the number, and the writing got stranger as the score rose.

## How it works

| Mode | What happens | Agents |
| --- | --- | --- |
| Setup | You and Claude write the document's panel file, starting with a half-page purpose page | 0 |
| Review | Three or four cold readers and one rule checker read a frozen copy of the text, once | 4 or 5 |
| Compare | After an edit, one fresh reader sees old and new wording unlabelled and picks one, or says "no difference" | 1 |
| Learn | A human reader's point that the panel missed becomes a question every later run asks | 0 |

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

Word counts, term checks, the check that every quoted sentence really is in the
text, and the blind pairing of old and new wording are done by
[`scripts/panel.py`](scripts/panel.py) and use no model.

## Why three or four readers

More readers of the same kind add little. Readers on one model share blind
spots, so a fourth mostly repeats the first, and with many readers almost any
remark is raised twice, which defeats rule 4. The seats are spent on
differences: the main reader, the same side on other models, and the reader
with most to lose. A panel file can pin a seat to `fable`, `opus`, `sonnet` or
`haiku`, or send it to a named Gemini or Codex model through the delegator
skills (for example `gemini-4-neon` for one seat and `gemini-4-carbon` for
another), so that a shared finding was reached by two models. A fourth reader
earns its place only when it brings a model and a stake the other three lack.

Every seat and the rule checker run at `high` thinking effort by default, set
in the workflow and not inherited from the session, so two runs are comparable
and there is nothing to tune. A seat can override it in the panel file. For a long document the panel runs
chapter by chapter.

## The panel file

Each document has one panel file in its own repository, for example
`knowledge/<document>/panel.md`. It holds the purpose page, the house rules,
the open points, a table of what people caught and the panel missed, and one
JSON block with the seats and the checkable rules. Start from
[`assets/panel-template.md`](assets/panel-template.md). The skill itself holds
nothing about any one document.

## Requirements

- Claude Code with the Workflow tool. Without it the skill falls back to plain
  subagents with the same prompts.
- Python 3.9 or later, standard library only.
- Optional: [`gemini-delegator`](../gemini-delegator/) or
  [`codex-delegator`](../codex-delegator/) for a seat on another model. Text
  given to such a seat is sent to that provider.

## Install

Copy this folder to `~/.claude/skills/writing-panel/`, or to
`.claude/skills/writing-panel/` in a repository. Then ask Claude Code to review
a document, or type `/writing-panel`.

## Tests

```sh
python3 -m unittest discover -s tests
```

The tests cover the script. The workflow in
[`workflows/panel.js`](workflows/panel.js) has been run against stand-in agents
only; see the changelog for what has and has not been verified.

## Limits

- The readers are AI readers. None is the real reader, and the panel is a
  filter before a person reads the page, not a replacement for one.
- A say-back can be satisfied by repeating the message in every paragraph. The
  blind comparison and the word count are there to catch that, and the owner's
  own reading is the last check.
- The skill reviews. It does not draft or rewrite.
