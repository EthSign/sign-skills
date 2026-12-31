# Panel file — <document name>

One file per document. It is what every review of this document starts from.
Mark each line of the purpose page **Settled** (and say where it was decided)
or **Proposed** (a suggestion nobody has agreed). No review runs while a line
the readers depend on is still Proposed.

## 0. Where this document stands

The stages run in order, and the skill reads these three lines to know what
may run. Each is filled by the owner's word, with the date.

- **Purpose page agreed:** no.
- **Content settled:** no. Until this says yes, the language stage does not run.
- **Language polished:** no.

## 1. Purpose page

Keep this to about half a page. It is for the owner and the moderator. Readers
on the panel never see it.

- **The piece:** what it is and where it sits (a page of a paper, a one-pager, a deck).
- **The main reader:** one kind of person. Their job, what they are busy with, what they know.
- **What they believe coming in:** their starting assumptions and worries about the subject.
- **How they read it:** how much of it, how fast, alone or with staff, in what setting.
- **Readers who may object:** who loses or fears losing if the main reader says yes.
- **What the reader should do afterwards:** one action.
- **What we want from the piece:** the outcome for us, in plain words.
- **The promise:** what the reader should be able to say back after one reading, in their own words.
- **What the piece must do to get there:** its job, in a sentence or two (for example: give the whole picture simply and leave detail to later chapters).

## 2. Rules

House rules the rule checker tests, each with where it was decided. Put the
checkable ones in the settings block as well.

## 3. Open points

Questions about this document that are not decided. A finding that touches one
is reported as open, not as a task.

## 4. Caught by people, missed by the panel

Every time a human reader raises something the panel did not, add a row, and
add the question or rule that would have caught it to the settings block.

| Date | Who | What they caught | What the panel now asks or checks |
| --- | --- | --- | --- |

## 5. Settings

One JSON block, read by the skill's script. Four seats on four models is the
design: `fable`, `opus`, and `gemini` twice, with `variant` `gemini-4-carbon`
and `gemini-4-neon`. Keep all four models and move the roles as the piece
needs: the main reader on models from both makers, and the reader most likely
to object. `claude` is also accepted and means the model of the session that
runs the panel, so it changes from run to run; pin a name. `effort` is
optional and defaults to `high` for every seat; raise or lower it for one seat
only with a reason.

The two Gemini seats send the whole text to Google under the owner's account.
Keeping them here is the owner's standing yes, and the skill does not ask
again before a run. Delete them for a text that must not leave the machine.
Paths in `rule_files` are relative to this file.

`spelling` is `"american"` or `"british"`: the spelling the document keeps
to, which for a document in a family is the family's. The script then lists
every word spelled the other way and every date written in the other order,
on each run and at no cost. They are leads: a name, the title of a publication
and a quotation keep their own spelling. Verbs in -ize count as American, so a
text in Oxford spelling leaves this `null`, as does a text not in English.

`polish` is for the language stage, which runs after the content is settled.
`reader` is the seat the markers and the judge read as, usually the main
reader. `markers` are four readers, one on each model of the lineup, who mark
where the reading stumbled; each takes `model`, `variant` and `effort` like a
seat.
`editor` proposes wording and `judge` compares each edit blind; both run on a
Claude model, and should not be the same one where you can avoid it.
`style_rules` are the house rules for prose, one sentence each. `style_files`
are style guides the editor reads, relative to this file or absolute.

```json
{
  "document": "<document name>",
  "seats": [
    {
      "name": "main-reader",
      "who": "<one person: role, institution, country or market>",
      "believes": "<what they assume and worry about before reading>",
      "reads": "<how much they read and how fast>",
      "model": "fable"
    },
    {
      "name": "main-reader-carbon",
      "who": "<the main reader again, in the same words>",
      "believes": "<the same>",
      "reads": "<the same>",
      "model": "gemini",
      "variant": "gemini-4-carbon"
    },
    {
      "name": "same-side",
      "who": "<someone beside the main reader: their staff, adviser or peer>",
      "believes": "<their starting position>",
      "reads": "<how they read it>",
      "model": "gemini",
      "variant": "gemini-4-neon"
    },
    {
      "name": "objector",
      "who": "<the reader with most to lose>",
      "believes": "<their starting position>",
      "reads": "<how they read it>",
      "model": "opus"
    }
  ],
  "say_back": [
    "<each thing the reader should be able to say after reading>"
  ],
  "extra_questions": [
    "<a question every reader answers, added from section 4>"
  ],
  "rules": [
    "<a rule the text must keep, stated so that a breach can be quoted>"
  ],
  "terms": [
    {"term": "<word>", "rule": "<where it may and may not appear>"}
  ],
  "rule_files": [],
  "word_limit": null,
  "spelling": null,
  "polish": {
    "reader": "main-reader",
    "markers": [
      {"name": "fable", "model": "fable"},
      {"name": "opus", "model": "opus"},
      {"name": "carbon", "model": "gemini", "variant": "gemini-4-carbon"},
      {"name": "neon", "model": "gemini", "variant": "gemini-4-neon"}
    ],
    "editor": {"model": "fable"},
    "judge": {"model": "opus"},
    "style_rules": [
      "<a rule for the prose, for example: a long sentence that reads well is not shortened>"
    ],
    "style_files": [],
    "max_edits": 25
  }
}
```
