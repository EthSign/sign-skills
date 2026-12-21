---
name: writing-panel
description: Review and polish a piece of writing (white paper, executive summary, one-pager, deck text, proposal, announcement) with a small panel of cold AI readers. It starts from the piece's purpose, gives no scores, tests every proposed edit blind, and never changes the document itself. Use whenever the user asks to review, panel, round-table, stress-test or get reader feedback on a document, asks whether an edit actually improved it, says reviews keep chasing a score, brings feedback from a human reader that earlier reviews missed, or says the text has flow problems, is hard to follow, reads like AI or needs its language polished. Also use to set up the purpose page for a new document before it is drafted or reviewed. It does not draft.
---

# Writing panel

A fixed, small process for writing that has to work on a real reader. It exists because three things went wrong with free-form AI review panels:

- **Reviewers judged the text and never the purpose.** They were handed the reader as a fact and scored the prose. Human readers then asked what no seat had asked: who is this for, what do I gain, why does this page exist.
- **Scores became the target.** Each round rewrote the text toward whatever raised the number, and the writing got stranger while the score rose.
- **The language was left to the owner.** Text that passed review still had sentences a person had to read twice, and a person spent days fixing them by hand.

So the panel starts from an agreed purpose page, asks readers what came across before asking about wording, gives no scores, and stops after one pass. Language is a separate, later stage in which every proposed edit has to win a blind read against the original. The person who owns the document decides what to change, and makes the change.

## The stages, in order

| Stage | What it settles | Who does it |
| --- | --- | --- |
| 1. Setup | What the piece is for: the purpose page | The owner, with you |
| 2. Draft | A text that tries to keep the promise | The owner or you, as ordinary writing. The skill does not draft |
| 3. Review | Whether the page does its job for its reader | Cold readers and a rule checker, once |
| 4. Revise | Which findings to act on, and the edits | The owner decides; you edit as ordinary work; Compare tests the edits |
| 5. Polish | How it reads, once what it says is settled | Markers, one editor, one blind judge |
| Learn | What a human reader caught that the panel did not | You, at any point |

Content comes before language. Polishing sentences that may still be cut is wasted work, and smooth sentences make a reviewer kinder to a weak argument. Do not run Polish on a text whose content the owner has not called settled, and do not mix language marks into a Review.

## The rules, and why they hold

1. **Purpose first.** No reader runs until the owner has agreed the purpose page in the panel file. A panel that guesses the purpose reviews the wrong thing.
2. **No scores, grades or rankings out of ten**, in prompts or in the report. A number invites optimising the number.
3. **Readers read cold.** A reader gets its seat and the text. It does not get the purpose page, earlier findings, other readers' answers or this conversation, because a reader who knows what the page is meant to say will find it there.
4. **A finding counts when two readers raise it independently, or the rule checker does.** Everything else is reported as one reader's view. Acting on every single remark is how text drifts.
5. **The panel never changes the document and never starts another round.** It reports once per stage. Review reports findings. Polish proposes wording and writes a polished copy in the run folder. The owner applies what they accept, and a second pass happens only when the owner asks.
6. **Edits are tested blind.** A fresh reader sees old and new wording unlabelled and picks one or says "no difference". An edit that does not win goes back. This holds for the owner's edits after a review and for every edit the language editor proposes.
7. **Human readers outrank the panel.** When a person catches what the panel missed, add it to the panel file so every later run asks about it.
8. **Four models read every piece.** Readers on one model share blind spots, so the panel sits on four: Fable, Opus, Gemini Carbon and Gemini Neon, all four in every review and every polish. A shared finding is worth most when the readers who raised it ran on models from different makers. Sonnet and Haiku are not in the lineup: a smaller model from a maker already seated adds a voice to the count and no new view. Add a fifth reader only for a stake the four seats do not cover.
9. **Stay small.** Four readers and one rule checker for a review; four markers, one editor and one judge for a polish. Word counts, term checks, the spelling check, quote checks, repeated phrases, the pairing of old and new wording and the applying of edits are done by script and cost no tokens.
10. **Language edits do not change what the text says.** The editor may not add, cut or soften a claim. The blind judge is asked whether the meaning differs, and an edit it flags is held for the owner and not applied.

## The panel file

Each document has one panel file, kept in its own repository beside the document's working notes (for example `knowledge/<document>/panel.md`). It holds where the document stands, the purpose page, the seats, the rules, the language settings, and the list of what human readers caught. Copy `assets/panel-template.md` to start one; the template explains each part. The skill holds the method and nothing about any one document.

If the user names no panel file, look for a `panel.md` near the document. If there is none, you are in **Setup**.

## The lineup, and text that leaves the machine

The seats and the markers in the panel file name the models. The standard lineup is `fable`, `opus`, and `gemini` twice, with `variant` `gemini-4-carbon` and `gemini-4-neon`. The template starts with it, and `panel.py config` and `panel.py args` print a note on stderr when a panel file departs from it. Pin `fable` and `opus` by name: `claude` means whatever model the session runs on, so the lineup would change with the session. When a newer model replaces one of the four, change the panel file and `LINEUP` in `scripts/panel.py` together.

A Gemini seat sends the whole text to Google under the user's account. The owner agrees to that once, at Setup, by keeping those seats in the panel file. From then on the seats are the owner's standing yes: do not ask before a run. Say in one line that two readers are on Gemini, and start them. Leave a Gemini seat out only when the user or the repository's rules say this text must not leave the machine, and then say in the report that the lineup was short and which models read.

## Which mode

| The user wants | Mode |
| --- | --- |
| A first review of a document that has no panel file, or to "set up" a document | Setup |
| Reader feedback on a text | Review |
| To know whether an edit made it better | Compare |
| The language fixed: flow, hard-to-follow sentences, AI-sounding prose | Polish |
| To pass on what a human reader said | Learn |

If the user asks for a polish and the panel file does not say the content is settled, say so and ask whether they want a Review first or want to call the content settled. If they ask for "a full pass", that is Review now and Polish later, never both in one run.

`scripts/panel.py` and `workflows/panel.js` are in this skill's folder. Resolve their paths from where this skill was loaded. For every workflow call, get the arguments from `panel.py args --panel PANEL.md --run-dir RUN_DIR --mode MODE` and pass what it prints as the Workflow tool's `args`. The Workflow tool reads a script only from inside the project, so copy `SKILL_DIR/workflows/panel.js` to `RUN_DIR/panel-workflow.js` once per run and pass that copy as `scriptPath`. Its notes on stderr list what runs on another model and has to go through a delegator. Invoking this skill is the user's request for these workflows. If the Workflow tool is not available, start one subagent per agent with the prompts built in `workflows/panel.js`, all in one message.

## Setup

Write the panel file with the owner. Fill what you can from the repository's decisions and notes, mark each line **Settled** (cite where) or **Proposed** (yours), and ask the owner only about the Proposed lines. Keep the purpose page to about half a page. Do not run readers in the same step: the owner agrees the purpose page first.

The hard part is the main reader. One named kind of person, what they already believe, how much they read and how fast, and what they should do afterwards. "Policymakers and the public" is two documents.

Settle the spelling, American or British, and set `spelling` in the settings block. A document that belongs with others takes theirs: read one of them and say which you found. Leave it `null` only for a text not in English.

Seat the standard lineup unless the owner wants another. Spread the roles over the four models so that the main reader sits on at least two models from different makers; a seat's role is a judgment about the piece, its model is not. Tell the owner here, once, that the two Gemini seats send the whole text to Google under their account. A text that must not leave the machine gets a panel file without them.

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
   It counts the words, finds the panel file's terms, and lists every word spelled the other way from the panel file's `spelling` and every date written in the other order (`checks.json` has the lines). These are leads: a name, the title of a publication and a quotation keep their own spelling, and the script marks the hits that are capitalised or in italics. If `spelling` is not set and the text mixes the two, say so in the report and ask the owner which it is.
3. **Run the readers and the rule checker.** Call the workflow with the arguments from `panel.py args --mode review`. A seat whose model is `claude` runs on the session's model; `fable` or `opus` pins that model for the seat (`sonnet` and `haiku` are accepted and are not in the lineup). Every seat and the rule checker run at `high` effort unless the seat says otherwise, so a run does not depend on how the session happens to be set and the user has nothing to tune.
4. **Run any seat on another model yourself.** A seat with `"model": "gemini"` or `"codex"` goes through that delegator skill, once, while the workflow runs. Build its prompt, which carries the frozen text because the other model gets no file access:
   ```sh
   python3 SKILL_DIR/scripts/panel.py reader-prompt --panel PANEL.md --run-dir RUN_DIR --seat NAME
   ```
   It also writes `RUN_DIR/reader-schema.json`, the readers' answer fields, and prints on stderr the delegator call to make and the `panel.py answer` call that follows it. Make the call as a standalone run of the delegator (no repository), with the prompt file, `--answer-schema` (gemini-delegator 1.2.0 or later), the seat's `variant` as `--model`, its `effort` as `--effort`, and a new empty run directory outside the repository. Start it in the background: a Gemini reader at `high` effort can take several minutes. Two Gemini seats are two separate calls; start them together. Follow the delegator's own rules. Do not ask before these calls: the seats in the panel file are the owner's standing yes (see the lineup section above). Say in one line that these readers are on Gemini, and go on.

   When a call ends, copy its answer in. Save the workflow's return value to `RUN_DIR/results.json` first if it is not there yet (step 5), then:
   ```sh
   python3 SKILL_DIR/scripts/panel.py answer --run-dir RUN_DIR --kind reader --name NAME --result DELEGATOR_RUN_DIR/result.json
   ```
   It takes the answer only from a result marked complete, and records the model that answered. If the delegator is not installed, is too old for `--answer-schema`, or the call fails, say so in the report and leave the seat unanswered. Do not substitute a Claude reader silently: the second model is there because it disagrees with the first. A review that ran without its Gemini seats says so in the report's first lines and under "What this panel cannot tell you".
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
Rule checker results, term occurrences, word count, words spelled the other way from the document's spelling, and which say-back items the text does and does not state.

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

This writes `pairs.json` (each changed passage as versions A and B in a mixed order) and `key.json` (which is which). Call the workflow with the arguments from `panel.py args --mode compare`. They point the reader at a copy of the pairs in a temporary folder of its own, away from the run folder and the key, so the reader cannot look. If the reader cannot open files outside the project, add `--inline` and the pairs travel in the arguments instead. Save the return value as `RUN_DIR/verdicts.json`, then:

```sh
python3 SKILL_DIR/scripts/panel.py unblind --run-dir RUN_DIR
```

Report each passage as: the new wording won, the old wording won, or no difference. Recommend reverting what lost. For "no difference", recommend whichever is shorter. Flag any pair where the reader says the meaning changed: an edit that changes meaning was not a wording edit, and the owner should see it.

Compare uses one reader on purpose. It is a tie-breaker for wording, not a second review.

## Polish

The language stage. It answers one question, how the page reads, and it takes the content as fixed. Run it only when the panel file's status says the content is settled, in its own run folder (`.../panel-runs/YYYY-MM-DD-<short-name>-polish/`).

1. **Freeze and check**, as in Review, then list what a script can see:
   ```sh
   python3 SKILL_DIR/scripts/panel.py freeze --text PATH --run-dir RUN_DIR
   python3 SKILL_DIR/scripts/panel.py checks --panel PANEL.md --run-dir RUN_DIR
   python3 SKILL_DIR/scripts/panel.py style --run-dir RUN_DIR
   ```
   `style` writes repeated phrases and the longest sentences to `style.json`. They are leads for the editor, not faults: a repeated name is correct, and a long sentence that holds together stays. The spelling lines of `checks` do not go to the editor or the judge: a spelling is right or wrong by the panel file, and a blind reader has nothing to prefer. List them in the report for the owner.
2. **Mark.** The markers, one on each model of the lineup, read the text as the main reader and mark where the reading stumbled: read twice, lost the thread, odd wording, repeats, could be plainer. They propose no wording and say nothing about content. Call the workflow with `panel.py args --mode mark`. For a marker on another model, build its prompt with `panel.py marker-prompt --panel PANEL.md --run-dir RUN_DIR --marker NAME` and send it through the delegator as in Review, with the `mark-schema.json` it writes. Save the workflow's markers as `RUN_DIR/marks.json` in the workflow's shape, `{"markers": [{"name", "model", "result"}]}`, add each delegator answer with `panel.py answer --kind mark --name NAME --result DELEGATOR_RUN_DIR/result.json`, then:
   ```sh
   python3 SKILL_DIR/scripts/panel.py marks --run-dir RUN_DIR
   ```
   This throws out marks whose quote is not in the text and groups the rest by sentence in `marks-merged.json`. A sentence marked by two markers is the language stage's shared finding.
3. **Edit.** One editor reads the marks, the style rules and any style guides the panel file names, and proposes edits: an exact passage and its replacement, as small as fixes the stumble. It opens `marks-merged.json` and `style.json` in the run folder itself, so the arguments stay short. Call the workflow with `panel.py args --mode edit`, save the return value as `RUN_DIR/edits.json`, then:
   ```sh
   python3 SKILL_DIR/scripts/panel.py edits --run-dir RUN_DIR
   ```
   This sets aside any edit whose passage is not in the text, occurs twice or overlaps another, and builds one blind pair per remaining edit: the paragraph with the edit and without it.
4. **Judge.** One fresh reader in the main reader's seat sees each pair unlabelled. Call the workflow with `panel.py args --mode compare`, save the return value as `RUN_DIR/verdicts.json`, then:
   ```sh
   python3 SKILL_DIR/scripts/panel.py unblind --run-dir RUN_DIR
   python3 SKILL_DIR/scripts/panel.py polished --run-dir RUN_DIR
   ```
   `polished` applies only the edits that won and that the judge did not flag for a change of meaning, and writes `RUN_DIR/polished.md`. "No difference" keeps the original: an edit nobody can feel is churn.
5. **Read the result yourself, then report.** Read `polished.md` through once as the main reader. If a kept edit breaks a rule of the panel file, changes a name or a term, or reads worse in context than it did in its pair, take it out of your recommendation and say why. Write `RUN_DIR/polish-report.md`:
   - words spelled the other way from the document's spelling and dates in the other order, from `checks`, and any that `polished` says the kept edits brought in;
   - each kept edit as before and after, with what it fixes and who marked the sentence;
   - edits held because the judge saw a change of meaning, with the judge's note;
   - edits that lost or made no difference, in one line each;
   - marked sentences the editor left alone, and why;
   - marks that were really about content. These go back to the owner as findings for a review, and the polish does not touch them;
   - what the stage cannot tell you: the markers, the editor and the judge are AI readers, and a judge can prefer prose that merely sounds smooth.
6. **Stop.** Tell the user where `polished.md` and the report are. The owner reads the polished copy and says what to apply; then you apply it to the document, and to the document's other language editions if it has them. Do not start a second polish round on your own.

Give the editor and the judge different models where the panel file allows it, so the editor's taste is not marking its own work.

## Learn

When the user brings feedback from a human reader:

1. Read the last panel report for that document, if there is one, and say which of the person's points the panel raised and which it missed.
2. For each missed point, add a row to "Caught by people, missed by the panel" in the panel file, and add a reader question, a rule or, for a point about language, a style rule that would have caught it. A point a script can settle (a spelling, a term, a length) becomes a setting and not a question: no reader is spent on it. A small point of wording (a wrong linking word, a set phrase slightly off, a phrase where one word would do) always becomes a style rule: markers read at a reader's pace and pass over such things, and the editor applies the rules whether or not a marker stopped there. Word the question about the kind of problem, not the instance: "which questions did you arrive with that the page did not answer", not "does it explain why this was not built before".
3. If the feedback disputes something on the purpose page (the reader, the goal), do not settle it yourself. Put it to the owner; it changes what every later review tests.

## What to tell the user at the end

After a Review: where the report is, the gap between promise and say-back in one or two sentences, the shared findings by name, and what you did not or could not run. After a Polish: where the polished copy and the report are, how many edits were kept, held and dropped, the two or three that change the page most, and what you did not or could not run. Then stop: what to change is their decision.
