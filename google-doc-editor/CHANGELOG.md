# Changelog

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
