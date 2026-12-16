---
name: writing-panel
description: Review a piece of writing (white paper, executive summary, one-pager, deck text, proposal, announcement) with a small panel of cold AI readers that starts from the piece's purpose, gives no scores, and never edits. Use whenever the user asks to review, panel, round-table, stress-test or get reader feedback on a document, asks whether an edit actually improved it, says reviews keep chasing a score, or brings feedback from a human reader that earlier reviews missed. Also use to set up the purpose page for a new document before it is drafted or reviewed. Not for rewriting or line editing; use the humanizer skills for that.
---

# Writing panel

A fixed, small review for writing that has to work on a real reader. It exists because two things went wrong with free-form AI review panels:

- **Reviewers judged the text and never the purpose.** They were handed the reader as a fact and scored the prose. Human readers then asked what no seat had asked: who is this for, what do I gain, why does this page exist.
- **Scores became the target.** Each round rewrote the text toward whatever raised the number, and the writing got stranger while the score rose.

So this panel starts from an agreed purpose page, asks readers what came across before asking about wording, gives no scores, and stops after one pass. The person who owns the document decides what to change.

## The rules, and why they hold

1. **Purpose first.** No reader runs until the owner has agreed the purpose page in the panel file. A panel that guesses the purpose reviews the wrong thing.
2. **No scores, grades or rankings out of ten**, in prompts or in the report. A number invites optimising the number.
3. **Readers read cold.** A reader gets its seat and the text. It does not get the purpose page, earlier findings, other readers' answers or this conversation, because a reader who knows what the page is meant to say will find it there.
4. **A finding counts when two readers raise it independently, or the rule checker does.** Everything else is reported as one reader's view. Acting on every single remark is how text drifts.
5. **The panel never edits and never starts another round.** It reports once. Editing is separate work, and a second review happens only when the owner asks.
6. **Edits are tested blind.** After an edit, a fresh reader sees old and new wording unlabelled and picks one or says "no difference". An edit that does not win goes back.
7. **Human readers outrank the panel.** When a person catches what the panel missed, add it to the panel file so every later run asks about it.
8. **Differences beat headcount.** Readers on one model share blind spots, so a fourth reader of the same kind mostly repeats the first. Add a reader only when it brings a different model and a different stake. A shared finding is worth most when the two readers who raised it ran on different models.
9. **Stay small.** Three or four readers and one rule checker for a page. Word counts, term checks and quote checks are done by script and cost no tokens.

## The panel file

Each document has one panel file, kept in its own repository beside the document's working notes (for example `knowledge/<document>/panel.md`). It holds the purpose page, the seats, the rules, and the list of what human readers caught. Copy `assets/panel-template.md` to start one; the template explains each part. The skill holds the method and nothing about any one document.

If the user names no panel file, look for a `panel.md` near the document. If there is none, you are in **Setup**.

## Which mode

| The user wants | Mode |
| --- | --- |
| A first review of a document that has no panel file, or to "set up" a document | Setup |
| Reader feedback on a text | Review |
| To know whether an edit made it better | Compare |
| To pass on what a human reader said | Learn |

`scripts/panel.py` and `workflows/panel.js` are in this skill's folder. Resolve their paths from where this skill was loaded.

## Setup

Write the panel file with the owner. Fill what you can from the repository's decisions and notes, mark each line **Settled** (cite where) or **Proposed** (yours), and ask the owner only about the Proposed lines. Keep the purpose page to about half a page. Do not run readers in the same step: the owner agrees the purpose page first.

The hard part is the main reader. One named kind of person, what they already believe, how much they read and how fast, and what they should do afterwards. "Policymakers and the public" is two documents.

## Review

1. **Freeze the text.** Reviewers and the record must see the same words.
   ```sh
   python3 SKILL_DIR/scripts/panel.py freeze --text PATH --run-dir RUN_DIR [--from-heading "## The text" --until-heading "## Notes"]
   ```
   `RUN_DIR` is `<panel file folder>/panel-runs/YYYY-MM-DD-<short-name>/`. If the text lives outside the repository (Notion, a Google Doc), export it to a file first and say in the report when it was read.
2. **Run the script checks.**
   ```sh
   python3 SKILL_DIR/scripts/panel.py checks --panel PANEL.md --run-dir RUN_DIR
   ```
3. **Run the readers and the rule checker.** Get the settings with `panel.py config --panel PANEL.md`, then call the Workflow tool with `scriptPath: SKILL_DIR/workflows/panel.js` and `args`:
   ```json
   {"mode": "review", "text_path": "RUN_DIR/text.md", "panel_path": "PANEL.md",
    "seats": [...seats on a Claude model...], "extra_questions": [...],
    "rules": [...], "rule_files": [...], "terms": [...], "say_back": [...]}
   ```
   Pass absolute paths, and pass each seat as `config` printed it, with its `model` and `effort`. A seat whose model is `claude` runs on the session's model; `fable`, `opus`, `sonnet` or `haiku` pins that model for the seat. Every seat and the rule checker run at `high` effort unless the seat says otherwise, so a run does not depend on how the session happens to be set and the user has nothing to tune. Invoking this skill is the user's request for this workflow. If the Workflow tool is not available, start one subagent per seat and one rule checker with the prompts built in `workflows/panel.js`, all in one message.
4. **Run any seat on another model yourself.** A seat with `"model": "gemini"` or `"codex"` goes through that delegator skill, once, while the workflow runs. Build its prompt, which carries the frozen text because the other model gets no file access:
   ```sh
   python3 SKILL_DIR/scripts/panel.py reader-prompt --panel PANEL.md --run-dir RUN_DIR --seat NAME
   ```
   Pass the file it prints to the delegator as its prompt file, in the delegator's plan mode (no repository), with the seat's `variant` as `--model` when it has one (for example `gemini-4-carbon`) and the seat's `effort` as `--effort`. Two Gemini seats are two separate delegator calls; start them together. Follow the delegator's own rules, including telling the user what will be sent and to which service. Put the answer into `results.json` as one more entry under `readers`, with `"model"` set to the model that answered and the same fields as the other readers. If the delegator is not installed or fails, say so in the report and do not substitute a Claude reader silently: the second model is there because it disagrees with the first.
5. **Save and check the quotes.** Write the workflow's return value to `RUN_DIR/results.json`, then:
   ```sh
   python3 SKILL_DIR/scripts/panel.py quotes --run-dir RUN_DIR
   ```
   A finding whose quote is "not found" is dropped from the shared findings and listed as unverified. A "close" quote is a near miss (a typo, a dropped word): keep the finding and use the `nearest_text` the script recorded.
6. **Moderate.** This is your job and it is judgment, so do it yourself:
   - Compare each reader's say-back with the promise in the purpose page. Say plainly what came across and what did not.
   - Group findings that describe the same problem, even when readers quoted different sentences. Count independent readers per group.
   - Check every shared finding against the panel file's rules. A finding that asks for something the rules exclude is reported as "against a rule", not as a task.
7. **Write `RUN_DIR/report.md`** in the form below, tell the user where it is, and stop. Do not edit the document.

### Report form

```markdown
# Panel report — <document>, <date>

Text reviewed: <path>, <word count> words, sha256 <first 12>. Readers: <seat (model)>, ...

## What came across
The promise, then each reader's say-back in their own words, then one line on the gap.

## Who they thought it was for, and whether they would act
One line per reader.

## Questions readers arrived with and did not find answered
Grouped; note how many readers asked each.

## Shared findings
Raised by two or more readers, or by the rule checker. Each: the quoted sentence, what is wrong, who raised it. No fixes written out; a direction at most.

## One reader's view
Listed briefly. Not recommended for action unless the owner agrees with it.

## Rules and coverage
Rule checker results, term occurrences, word count, and which say-back items the text does and does not state.

## Against a rule, or unverified
Findings that ask for something the rules exclude; quotes not found in the text; things the checker could not check.

## What this panel cannot tell you
Always include: these are AI readers; none is the real reader; a say-back can be satisfied by repetition.
```

No scores anywhere. If a reader volunteers one, leave it out.

## Compare

Use after the text has been edited, to test the edit and not the whole page.

```sh
python3 SKILL_DIR/scripts/panel.py pairs --old OLD.md --new NEW.md --out RUN_DIR
```

This writes `pairs.json` (each changed passage as versions A and B in a mixed order) and `key.json` (which is which). Call the workflow with `{"mode": "compare", "seat": <the main reader's seat>, "pairs": <contents of pairs.json>}`. Pass the pairs inline and never the key, so the reader cannot look. Save the return value as `RUN_DIR/verdicts.json`, then:

```sh
python3 SKILL_DIR/scripts/panel.py unblind --run-dir RUN_DIR
```

Report each passage as: the new wording won, the old wording won, or no difference. Recommend reverting what lost. For "no difference", recommend whichever is shorter. Flag any pair where the reader says the meaning changed: an edit that changes meaning was not a wording edit, and the owner should see it.

Compare uses one reader on purpose. It is a tie-breaker for wording, not a second review.

## Learn

When the user brings feedback from a human reader:

1. Read the last panel report for that document, if there is one, and say which of the person's points the panel raised and which it missed.
2. For each missed point, add a row to "Caught by people, missed by the panel" in the panel file, and add a reader question or a rule that would have caught it. Word the question about the kind of problem, not the instance: "which questions did you arrive with that the page did not answer", not "does it explain why this was not built before".
3. If the feedback disputes something on the purpose page (the reader, the goal), do not settle it yourself. Put it to the owner; it changes what every later review tests.

## What to tell the user at the end

Where the report is, the gap between promise and say-back in one or two sentences, the shared findings by name, and what you did not or could not run. Then stop: what to change is their decision.
