# Changelog

## 1.1.1 — 2026-12-29

### Fixed

- Pictures in a tab that was made with "Duplicate" in the Docs page. Such a tab has the picture IDs of the tab it was copied from, and the tool remembered which picture a picture of the Doc shows by that ID alone. When the two tabs show different pictures, such as screenshots in two languages, every `preview` listed the pictures of one of the tabs as changed and every run put the same pictures in again. The text and the pictures in the Doc were right all the time. A picture is now remembered by its tab and its ID.
- What was remembered before this version is not used and is taken out of the memory at the next run. That run compares each picture once by what it shows, which takes a few seconds, and changes nothing in the Doc.

### For callers of `sync_doc.py`

- The keys of `knownPictures` are now `sync_doc.picture_key(tab, id)`, which is `TAB/ID`. A caller that only keeps the dict between runs needs no change. A caller that fills it itself uses that function.

### Verified

- Live: a Doc with an English and a Russian tab, the second made by duplicating the first, nine pictures in each under the same IDs. Three previews in a row ended with "Nothing to do"; the first compared the 18 pictures, the others none. Before, every preview listed nine pictures as changed.
- 85 offline tests. The three new ones use two tabs with the same picture ID and different pictures; two of them fail on 1.1.0.

## 1.1.0 — 2026-12-25

An agent can now do the whole set-up. Before, the user had to make the service account by hand in the Google Cloud console.

### Added

- `SETUP.md`, the set-up as steps for the agent: the programs, the sign-in, the service account, sharing the Docs, a check, and the folder names. The user signs in, says yes to the list of what will be made, and shares a folder.
- `setup --new-key` shows which project, service account and key would be made, and with which Google account. With `--yes` it makes them with gcloud, puts the key into the home folder without printing it, and waits until Google accepts it. `--project` uses a project that exists, `--account` another signed-in account. A stopped run goes on where it stopped.
- Plain words and the next step when Google refuses: keys blocked by the organisation, terms not accepted, no right to make a project, too many projects, sign-in run out.

### Fixed

- A key made moments ago is known to some of Google's servers and not yet to others. Such a refusal is tried again for up to a minute instead of ending in an error, and so is a connection that drops during the sign-in.
- A Doc that is not shared with the service account is reported in one sentence with the address to share it with.
- `list` says that Docs shared a moment ago are listed later, and that their link works at once.

### Verified

- Live on macOS with a personal Google account that had gcloud signed in: a new project, service account and key in 15 s, then a folder shared with the account, a Doc opened, edited, saved and listed. A lost key was made again in the same project. The project, the keys and the Doc were deleted afterwards.
- An agent that had not seen the skill followed `SETUP.md` up to the point where something would be made.
- 82 offline tests, with a stand-in for gcloud.

### Not yet verified

- A Google Cloud organisation that blocks keys or projects, a first use of Google Cloud, and a sign-in that has run out. Their messages were tested with the stand-in only.

## 1.0.0 — 2026-12-25

First version. An agent edits any existing Google Doc as text files, and a script brings only the difference into the Doc, checks the result, and later brings it to the copy that other people read.

### Added

- `scripts/google_doc.py` with `setup`, `list`, `open`, `preview`, `save`, `share` and `sections`. A Doc is named by a link, an ID or words of its title; nothing is prepared per document.
- Text form of a tab (`doc_text.py`, `lists.py`): headings, lists, tables, captions, links, highlights, pictures, headers and footers. What text cannot show stays with its paragraph.
- One edit per run (`sync_doc.py`), guarded by the revision of the read before it, then a comparison of text, formatting and pictures, the contents list, figure and table numbers, and the pages of a PDF export.
- `sections` moves or copies whole sections by exact copy and refuses when a piece of text would be missing afterwards.
- A new version of a shared copy: checks and files the archive copy, updates the Doc under its old link, renames it.
- Settings for the folders of originals and shared copies, the archive folder, words to ignore in titles, the Doc used for new pictures, and Docs that must not be edited with this tool. Without settings, a pair is named once with `--to`.

### Verified

- 69 offline tests on macOS with Python 3.9, with no Google access and no key.
- Live on temporary copies of an 8-page Doc with two tabs, checks included: a changed sentence, a new table row and a moved section with a table and a figure took 9 s in the original and 8 s in the shared copy. Saving into the shared copy without `--shared` was refused.
- Live, both tabs edited: a section with a table and a figure copied from a 180-page Doc, a new picture in each tab, and a new version with its archive copy.
- The same engine, before it was separated into this skill, on temporary copies of longer Docs: one sentence in two languages of a 180-page Doc took 20 s, and a chapter with eight figures moved in it took 88 s.

### Not yet verified

- Linux and Windows. The code avoids macOS-only calls, but nothing was run there.
- Docs in languages other than English and Russian. The text is handled the same way; captions are counted again in these two languages only.
- Docs with more than 20 tabs, and right-to-left text.
