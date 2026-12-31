# Google Doc Editor

Google Doc Editor is a skill for Claude Code and Codex that changes existing
Google Docs quickly and safely. The agent edits a Doc as a text file, and a
script brings only the difference into the Doc, as one edit, and checks the
result. The authoritative agent instructions are in [`SKILL.md`](SKILL.md).
Release history is in [`CHANGELOG.md`](CHANGELOG.md).

It was built because editing long Docs through an agent had three problems:

- **It was slow.** The words were ready in a minute, and bringing them into the
  Doc took many small calls or a script written for that one Doc.
- **Things got lost.** A section that was read and typed again at another place
  came back shorter, or without its table or its figure.
- **It was different for every document.** What worked for one Doc did not work
  for the next.

## How it works

```text
open  →  edit the text  →  preview  →  save  →  you look at it  →  share
```

| Command | What it does |
| --- | --- |
| `setup` | Makes the private Python environment and says what is still missing; `setup --new-key` makes the service account |
| `list` | Shows every Doc the tool can open, originals with their shared copies |
| `open DOC` | Writes the Doc as text files, one per tab |
| `preview DOC` | Changes nothing; lists what `save` would change |
| `save DOC` | Brings the edited text into the Doc and checks the result |
| `share DOC` | Makes the shared copy equal to the original, with the same link |
| `sections …` | Moves or copies whole sections between the text files by exact copy |

DOC is a link, an ID or words of the title. Nothing has to be prepared for a
Doc: every Doc works the same way.

What it holds to:

1. **Only the difference is sent.** Text that did not change is not touched, so
   comments, links and bookmarks on it stay.
2. **All or nothing.** The changes go out as one edit that Google applies whole
   or not at all, and only if nobody edited the Doc since it was read.
3. **The result is checked.** The tool reads the Doc again and compares text,
   formatting and pictures, corrects figure and table numbers and the contents
   list, and looks at the pages of a PDF export.
4. **Moving is copying.** A section moves with its tables, figures and
   formatting. Before anything is sent, a list says which text is gone.
5. **Other people's edits survive.** Edits made in the Doc meanwhile are joined
   with yours. Where both touch the same words, the tool stops and shows both.
6. **The shared copy waits.** The tool refuses to edit the copy that other people
   read unless it is told so explicitly.

## Requirements

- Python 3.9 or newer and Git
- [Poppler](https://poppler.freedesktop.org/) for the page checks
  (`brew install poppler`, or `apt install poppler-utils`)
- A Google service account with a key, which the set-up makes for you with
  [gcloud](https://docs.cloud.google.com/sdk/docs/install) (below)

Tested on macOS. Linux should work and was not tested; Windows is not
supported yet.

## Install

Copy this entire directory to `~/.claude/skills/google-doc-editor/` for Claude
Code, or to `~/.codex/skills/google-doc-editor/` for Codex.

## Set up once

Ask your agent:

> Set up the Google Doc Editor.

It follows [`SETUP.md`](SETUP.md), runs the commands and tells you when it needs you. Your part is:

1. **Sign in** to Google in the browser.
2. **Say yes** to the list of what will be made: a Google Cloud project, a service account in it, and its key.
   No billing account is needed.
3. **Share** the folder with your Docs with the address it gives you, as Editor. The tool can open what is
   shared with that address and nothing else.

The key is kept at `~/.google-doc-editor/service-account.json`. Whoever has this file can edit every Doc shared
with the account: keep it out of Git, chats and shared folders. If it leaks, delete the key in the
[Google Cloud console](https://console.cloud.google.com/) and make a new one. Google Cloud organisations made since
May 2024 block such keys unless an administrator allows them; the set-up says so and what to ask for.

### By hand

1. In the [Google Cloud console](https://console.cloud.google.com/) create or choose a project, enable the
   **Google Docs API** and the **Google Drive API**, and create a service account under
   *IAM & Admin › Service accounts*. It needs no role in the project.
2. Make a key for it (*Keys › Add key › JSON*) and put the file at `~/.google-doc-editor/service-account.json`.
3. Run `python3 ~/.claude/skills/google-doc-editor/scripts/google_doc.py setup`. It installs `google-auth`,
   `requests` and `Pillow` into a private environment and prints the address of the service account.
4. Share the Docs with that address as **Editor**, one by one or as a whole folder.

### Settings (optional)

`~/.google-doc-editor/settings.json`. Every line is optional; these are the
defaults:

```json
{
  "originalFolders": ["[Internal]"],
  "sharedFolders": ["[External]"],
  "archiveFolder": "Archive",
  "ignoreInTitles": [],
  "pictureDoc": "",
  "keepOut": {}
}
```

- **Originals and shared copies.** Many teams keep a working original and a
  copy that customers or colleagues read. If the two are in folders whose names
  start with fixed words, name those words here, and the tool pairs the Docs by
  title and tabs. Without such folders, name the copy once:
  `preview DOC --shared --to COPY`. The tool remembers the pair and which way it goes.
- **`archiveFolder`** is the folder beside the shared copy that keeps old
  versions. It is needed only for `--new-version`.
- **`ignoreInTitles`** lists words that only one of the two titles has, such as a
  customer's name. "(internal draft)", "(original)" and versions such as `v0.2`
  are ignored anyway.
- **`pictureDoc`** is needed only to add new pictures. Google takes a picture only
  from a web address, so the tool first loads it into this Doc and uses the
  address Google gives it there. Make an empty Doc, share it with the service
  account and put its ID here. Its content is overwritten every time.

- **`keepOut`** protects Docs that are made another way, for example built from
  files in a repository, where an edit here would be lost or would undo that
  work: `{"DOC_ID": "change the files in docs/ and run make guide"}`. `save` and
  `share` refuse such a Doc and show the words; `open` still reads it.

`GOOGLE_DOC_EDITOR_HOME` names another folder than `~/.google-doc-editor`, and
`GOOGLE_DOC_EDITOR_KEY` another key file.

## A new version of a shared Doc

```sh
google_doc.py save  "user guide" --clear-marks           # the original, with only the new changes highlighted
google_doc.py share "user guide" --new-version V0.2      # says which file to copy to the archive folder
google_doc.py share "user guide" --new-version V0.2 --archive-copy ID
```

A service account has no storage of its own, so it cannot make files. The copy
is made by you or by a Drive connector. The tool checks that the copy has the
text of the present version, files it, changes the shared Doc and renames it.
The shared Doc keeps its link.

## What stops it

- **The first `share` of a pair on a computer.** Run `preview DOC --shared` first and
  read its list, because the tool cannot know yet what somebody typed into the
  shared copy.
- **Somebody edited the shared copy.** `share` lists their words. Bring them into
  the original, or replace them with `--overwrite`.
- **A suggestion is waiting** in a tab that changes. Accept or reject it first.
- **Somebody edits during the run.** Nothing lands at a wrong place. Run the same
  command again.
- **The Doc is in `keepOut`.** Use the way it names.
- **The two Docs have different tabs,** or hardly any text in common.

A run that was stopped half-way, for example by a lost connection, is finished
by the same command. An edit is never sent twice.

## Limits

- Tabs are added and removed by hand, and Docs are created and copied by hand or
  by a connector.
- Equations, drawings and tables with joined cells can be kept, moved or
  removed, not rebuilt from text.
- A numbered heading cannot be made where it would be the first of its level in
  a chapter. The tool stops and says where: copy such a heading there by hand
  once.
- Captions are counted again when they read "Figure 3." or "Table 3.", in English
  or in Russian. Other wording stays as you typed it.
- Figure numbers that count by themselves (from Word) become plain digits when
  their caption has to be typed again. The tool keeps counting them.
- A comment loses its place when its section moves.
- Page checks read the PDF export, which can break pages a little differently
  from the editor.

## Privacy

Everything runs on your computer and talks only to Google's Docs and Drive
interfaces. Opened Docs, reads, page pictures and PDF exports are kept in
`~/.google-doc-editor/` and are never uploaded. The agent reads the text files,
so their text goes to the model you use, as with any file.

## Tests

```sh
python3 -m unittest discover -s tests
```

They need only Python: no Google access and no key.
