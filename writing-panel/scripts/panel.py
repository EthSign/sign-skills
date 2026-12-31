#!/usr/bin/env python3
"""Script side of the writing-panel skill: everything that needs no model.

Subcommands:
  config         print the settings block of a panel file as JSON
  freeze         copy the text under review into a run folder, with its hash
  checks         word count, term occurrences and spelling variety for the frozen text
  reader-prompt  write the prompt for a seat that runs on another model
  quotes         check that every quote in results.json is in the frozen text
  pairs          build blind old/new pairs for the compare mode
  unblind        join the compare verdicts with the key
  style          repeated phrases and long sentences, as leads for the language editor
  marker-prompt  write the prompt for a language marker that runs on another model
  marks          check the markers' quotes and group marks that fall in one sentence
  edits          check the editor's proposed edits and build one blind pair per edit
  polished       apply the edits that won the blind comparison
  args           print the workflow's arguments for one mode, ready to pass

Standard library only.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import random
import re
import sys
import tempfile
import textwrap
import unicodedata
from pathlib import Path

REQUIRED_KEYS = ("document", "seats")
SEAT_KEYS = ("name", "who")
# "claude" runs on the session's model; a tier name pins that Claude model for the seat.
CLAUDE_MODELS = ("claude", "fable", "opus", "sonnet", "haiku")
OTHER_MODELS = ("gemini", "codex")
MODELS = CLAUDE_MODELS + OTHER_MODELS
# The standard lineup: every review and every polish reads on these four models, two from
# each maker. A model is named as (model, variant). Change it here and in the panel files
# together when a newer model replaces one of the four.
LINEUP = (("fable", None), ("opus", None), ("gemini", "gemini-4-carbon"), ("gemini", "gemini-4-neon"))
# How hard a seat thinks. Every seat defaults to "high": enough to read with care, and the
# same on every run whatever effort the session happens to be set to.
EFFORTS = ("low", "medium", "high", "xhigh", "max")
DEFAULT_EFFORT = "high"
# The spelling a document keeps to. Optional in the panel file; "checks" lists what departs from it.
SPELLINGS = ("american", "british")


def fail(message: str) -> "NoReturn":  # type: ignore[name-defined]
    print(f"panel.py: {message}", file=sys.stderr)
    sys.exit(2)


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        fail(f"cannot read {path}: {error}")


# ------------------------------------------------------------------ config


def load_config(panel_path: Path) -> dict:
    text = read(panel_path)
    blocks = re.findall(r"```json\s*\n(.*?)\n```", text, flags=re.S)
    if not blocks:
        fail(f"{panel_path} has no ```json settings block")
    if len(blocks) > 1:
        fail(f"{panel_path} has {len(blocks)} ```json blocks; keep one")
    try:
        config = json.loads(blocks[0])
    except json.JSONDecodeError as error:
        fail(f"the settings block in {panel_path} is not valid JSON: {error}")
    for key in REQUIRED_KEYS:
        if key not in config:
            fail(f"the settings block has no \"{key}\"")
    names = set()
    for seat in config["seats"]:
        for key in SEAT_KEYS:
            if not seat.get(key):
                fail(f"a seat has no \"{key}\": {seat}")
        check_member(seat, f"seat {seat['name']}")
        if seat["name"] in names:
            fail(f"two seats are named {seat['name']}")
        names.add(seat["name"])
    for key in ("extra_questions", "rules", "rule_files", "terms", "say_back"):
        config.setdefault(key, [])
    config.setdefault("word_limit", None)
    config.setdefault("spelling", None)
    if config["spelling"] not in (None,) + SPELLINGS:
        fail("\"spelling\" must be \"american\" or \"british\", or left out")
    base = panel_path.resolve().parent
    config["rule_files"] = [str((base / f).resolve()) if not Path(f).is_absolute() else f for f in config["rule_files"]]
    missing = [f for f in config["rule_files"] if not Path(f).exists()]
    if missing:
        fail("rule_files not found: " + ", ".join(missing))
    config["panel_path"] = str(panel_path.resolve())
    if config.get("polish") is not None:
        check_polish(config, base)
    return config


def check_member(member: dict, label: str) -> None:
    """Fill in and check the model, variant and effort of a seat, marker, editor or judge."""
    member.setdefault("model", "claude")
    if member["model"] not in MODELS:
        fail(f"{label}: model must be one of {', '.join(MODELS)}")
    member.setdefault("effort", DEFAULT_EFFORT)
    if member["effort"] not in EFFORTS:
        fail(f"{label}: effort must be one of {', '.join(EFFORTS)}")
    if member["effort"] == "max" and member["model"] in OTHER_MODELS:
        fail(f"{label}: effort \"max\" is for Claude seats; the delegators stop at xhigh")
    if member.get("variant") and member["model"] in CLAUDE_MODELS:
        fail(f"{label}: \"variant\" names a Gemini or Codex model; pin a Claude model with \"model\"")


def lineup_notes(members: list[dict], what: str) -> list[str]:
    """Say where a set of seats or markers departs from the standard lineup."""
    notes = []
    seated = {(m["model"], m.get("variant") if m["model"] in OTHER_MODELS else None) for m in members}
    missing = [variant or model for model, variant in LINEUP if (model, variant) not in seated]
    if missing:
        notes.append(f"lineup: no {what} runs on {', '.join(missing)}; the standard lineup is "
                     + ", ".join(variant or model for model, variant in LINEUP))
    for member in members:
        if member["model"] == "claude":
            notes.append(f"lineup: {what} {member['name']} runs on whatever model the session uses; pin fable or opus")
        elif (member["model"], member.get("variant") if member["model"] in OTHER_MODELS else None) not in LINEUP:
            notes.append(f"lineup: {what} {member['name']} runs on {member.get('variant') or member['model']}, which is not in the standard lineup")
    return notes


def check_polish(config: dict, base: Path) -> None:
    polish = config["polish"]
    seat_names = [seat["name"] for seat in config["seats"]]
    polish.setdefault("reader", seat_names[0])
    if polish["reader"] not in seat_names:
        fail(f"polish.reader names no seat: {polish['reader']}")
    polish.setdefault("markers", [{"name": "marker"}])
    names = set()
    for marker in polish["markers"]:
        if not marker.get("name"):
            fail(f"a polish marker has no \"name\": {marker}")
        check_member(marker, f"polish marker {marker['name']}")
        if marker["name"] in names:
            fail(f"two polish markers are named {marker['name']}")
        names.add(marker["name"])
    for role in ("editor", "judge"):
        polish.setdefault(role, {})
        check_member(polish[role], f"polish.{role}")
        if polish[role]["model"] in OTHER_MODELS:
            fail(f"polish.{role} must run on a Claude model: its answer comes back through the workflow in a fixed form")
    polish.setdefault("style_rules", [])
    polish.setdefault("max_edits", 25)
    files = []
    for name in polish.get("style_files", []):
        path = Path(name).expanduser()
        files.append(str(path if path.is_absolute() else (base / path).resolve()))
    polish["style_files"] = [f for f in files if Path(f).exists()]
    polish["style_files_missing"] = [f for f in files if not Path(f).exists()]


def cmd_config(args: argparse.Namespace) -> None:
    config = load_config(Path(args.panel))
    print(json.dumps(config, ensure_ascii=False, indent=2))
    notes = lineup_notes(config["seats"], "seat")
    if config.get("polish"):
        notes += lineup_notes(config["polish"]["markers"], "marker")
    for note in notes:
        print("note: " + note, file=sys.stderr)


# ------------------------------------------------------------------ freeze


def cut(text: str, start: str | None, end: str | None) -> str:
    lines = text.splitlines()
    first, last = 0, len(lines)
    if start:
        hits = [i for i, line in enumerate(lines) if line.strip() == start.strip()]
        if len(hits) != 1:
            fail(f"--from-heading matched {len(hits)} lines, need exactly 1: {start!r}")
        first = hits[0] + 1
    if end:
        hits = [i for i, line in enumerate(lines) if line.strip() == end.strip() and i >= first]
        if len(hits) != 1:
            fail(f"--until-heading matched {len(hits)} lines after the start, need exactly 1: {end!r}")
        last = hits[0]
    body = lines[first:last]
    while body and body[-1].strip() in ("", "---", "***", "___"):
        body.pop()  # a rule that only separated the text from what follows
    while body and body[0].strip() in ("", "---", "***", "___"):
        body.pop(0)
    return "\n".join(body) + "\n"


def count_words(text: str) -> int:
    """Latin-script words plus one per CJK character, so both editions count sensibly."""
    plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # keep link text, drop the address
    plain = re.sub(r"[#>*_`|]", " ", plain)
    cjk = sum(1 for ch in plain if "一" <= ch <= "鿿" or "㐀" <= ch <= "䶿")
    latin = re.sub(r"[㐀-䶿一-鿿]", " ", plain)
    return cjk + len(re.findall(r"[^\W_]+(?:['’\-.,][^\W_]+)*", latin))


def cmd_freeze(args: argparse.Namespace) -> None:
    source = Path(args.text)
    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    target = run_dir / "text.md"
    if target.exists() and not args.force:
        fail(f"{target} exists; a run folder holds one frozen text (use --force to replace it)")
    text = cut(read(source), args.from_heading, args.until_heading)
    if not text.strip():
        fail("the text to freeze is empty")
    target.write_text(text, encoding="utf-8")
    # The run folder sits in the document's repository and may be committed, so it does not
    # record where on this machine the source was: a path from the run folder when the two are
    # close, and otherwise the file's name.
    where = os.path.relpath(source.resolve(), run_dir.resolve())
    if where.split(os.sep).count("..") > 4:
        where = source.name
    info = {
        "source": where,
        "from_heading": args.from_heading,
        "until_heading": args.until_heading,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "words": count_words(text),
    }
    (run_dir / "freeze.json").write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False, indent=2))


# ------------------------------------------------------------------ checks


def frozen(run_dir: Path) -> str:
    return read(run_dir / "text.md")


# ---------------------------------------------------------------- spelling

# British form -> American form, for words that differ by more than a regular ending.
BRITISH_WORDS = {
    "centre": "center", "centres": "centers", "centred": "centered", "centring": "centering",
    "metre": "meter", "metres": "meters", "kilometre": "kilometer", "kilometres": "kilometers",
    "litre": "liter", "litres": "liters", "fibre": "fiber", "fibres": "fibers",
    "theatre": "theater", "theatres": "theaters",
    "programme": "program", "programmes": "programs",
    "cheque": "check", "cheques": "checks", "grey": "gray",
    "licence": "license", "licences": "licenses", "defence": "defense", "defences": "defenses",
    "offence": "offense", "offences": "offenses", "pretence": "pretense",
    "analogue": "analog", "ageing": "aging", "judgement": "judgment", "judgements": "judgments",
    "acknowledgement": "acknowledgment", "acknowledgements": "acknowledgments",
    "whilst": "while", "amongst": "among", "learnt": "learned",
    "enrol": "enroll", "enrols": "enrolls", "enrolment": "enrollment",
    "fulfil": "fulfill", "fulfils": "fulfills", "fulfilment": "fulfillment",
    "instalment": "installment", "instalments": "installments", "skilful": "skillful", "wilful": "willful",
    "sceptic": "skeptic", "sceptics": "skeptics", "sceptical": "skeptical", "scepticism": "skepticism",
    "mould": "mold", "aluminium": "aluminum", "manoeuvre": "maneuver", "manoeuvres": "maneuvers",
    "artefact": "artifact", "artefacts": "artifacts", "storey": "story", "tyre": "tire", "tyres": "tires",
    "kerb": "curb", "plough": "plow", "cosy": "cozy", "jewellery": "jewelry",
    "counsellor": "counselor", "counsellors": "counselors", "marvellous": "marvelous",
    "traveller": "traveler", "travellers": "travelers", "modeller": "modeler", "modellers": "modelers",
}
# American forms that a British text would spell differently. Words that British English also
# uses in another sense (check, meter, license, practice, story, tire, curb) are left out.
AMERICAN_WORDS = {
    american: british for british, american in BRITISH_WORDS.items()
    if american not in ("check", "checks", "meter", "meters", "license", "licenses", "while", "among",
                        "learned", "story", "tire", "tires", "curb", "judgment", "judgments",
                        "acknowledgment", "acknowledgments", "artifact", "artifacts", "mold")
}
# Stems spelled -our in British and -or in American, and the endings they take.
OUR_STEMS = ("colour", "favour", "behaviour", "labour", "honour", "neighbour", "harbour", "endeavour",
             "flavour", "humour", "rumour", "vigour", "rigour", "savour", "odour", "armour", "candour",
             "clamour", "demeanour", "fervour", "parlour", "rancour", "saviour", "splendour", "tumour",
             "valour", "vapour")
OUR_ENDINGS = ("", "s", "ed", "ing", "able", "ably", "al", "ally", "ful", "less", "ite", "ites", "er", "ers",
               "hood", "hoods", "ly", "y")
# Verbs that double the l before an ending in British and not in American.
L_STEMS = ("travel", "model", "label", "cancel", "channel", "fuel", "signal", "level", "total", "dial",
           "tunnel", "pencil", "panel", "quarrel", "initial", "equal", "rival", "unravel", "funnel",
           "counsel", "marshal", "marvel", "trial", "pedal")
# Words that end in -ise in both spellings, so they say nothing about the variety.
ISE_SHARED = set("""advise supervise revise comprise compromise exercise promise otherwise precise imprecise
    concise enterprise franchise enfranchise disfranchise merchandise surprise devise disguise expertise
    premise arise rise sunrise uprise raise praise appraise likewise noise poise treatise paradise demise
    despise excise incise improvise televise chastise advertise apprise surmise guise anise cruise bruise
    liaise reprise braise malaise mortise circumcise exorcise porpoise tortoise turquoise valise cerise
    chemise marquise mayonnaise counterpoise equipoise kaise""".split())
ISE_SHARED_ENDINGS = ("raise", "wise", "noise", "poise", "guise", "prise", "vertise", "franchise", "advise",
                      "supervise", "revise", "devise", "televise", "improvise", "promise", "exercise",
                      "merchandise", "precise", "concise", "excise", "incise", "despise", "chastise",
                      "cruise", "bruise", "liaise", "premise", "demise")
# Words that end in -ize in both spellings.
IZE_SHARED = set("size resize downsize upsize oversize undersize outsize midsize supersize rightsize capsize prize seize maize baize assize".split())
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
VERB_FORM = re.compile(r"^(.{2,})(is|iz)(e|es|ed|ing|er|ers|ation|ations|ational)$")
YS_FORM = re.compile(r"^(anal|paral|catal|hydrol|dial|electrol)y([sz])(e|ed|ing|er|ers)$")


def spelling_of(word: str) -> tuple[str, str] | None:
    """Say whether one lower-case word is a British or an American form, and give the other form."""
    if word in BRITISH_WORDS:
        return "british", BRITISH_WORDS[word]
    if word in AMERICAN_WORDS:
        return "american", AMERICAN_WORDS[word]
    for stem in OUR_STEMS:
        if word.startswith(stem) and word[len(stem):] in OUR_ENDINGS:
            return "british", stem[:-3] + "or" + word[len(stem):]
        short = stem[:-3] + "or"
        if word.startswith(short) and word[len(short):] in OUR_ENDINGS:
            return "american", stem + word[len(short):]
    for stem in L_STEMS:
        for ending in ("ed", "ing"):
            if word == stem + "l" + ending:
                return "british", stem + ending
            if word == stem + ending:
                return "american", stem + "l" + ending
    match = YS_FORM.match(word)
    if match:
        stem, letter, ending = match.groups()
        return ("british", f"{stem}yz{ending}") if letter == "s" else ("american", f"{stem}ys{ending}")
    match = VERB_FORM.match(word)
    if match:
        stem, letter, ending = match.groups()
        if letter == "is":
            base = stem + "ise"
            if base in ISE_SHARED or base.endswith(ISE_SHARED_ENDINGS):
                return None
            return "british", f"{stem}iz{ending}"
        if stem + "ize" in IZE_SHARED:
            return None
        return "american", f"{stem}is{ending}"
    return None


def spelling_scan(text: str) -> dict:
    """List the British and the American forms in a text, and how its dates are written.

    These are leads. A name, the title of a publication and a quotation keep their own
    spelling, and the script cannot tell them from the writer's own words, so each hit
    says whether it is capitalised or set in italics.
    """
    found: dict[str, list[dict]] = {"british": [], "american": []}
    dates: dict[str, list[dict]] = {"day_month_year": [], "month_day_year": []}
    for number, line in enumerate(text.splitlines(), start=1):
        italics = [m.span() for m in re.finditer(r"\*[^*\n]+\*|<i>.*?</i>|(?<![A-Za-z0-9])_[^_\n]+_(?![A-Za-z0-9])", line)]
        heading = line.lstrip().startswith("#")
        for match in re.finditer(r"[A-Za-z]+", line):
            hit = spelling_of(match.group().lower())
            if hit is None:
                continue
            variety, other = hit
            found[variety].append({
                "word": match.group(), "other_form": other, "line": number,
                "capitalised": match.group()[0].isupper() and not heading,
                "in_italics": any(a <= match.start() < b for a, b in italics),
                "text": line.strip()[:200],
            })
        for match in re.finditer(r"(?i)\bper cent\b", line):
            found["british"].append({"word": match.group(), "other_form": "percent", "line": number,
                                     "capitalised": False, "in_italics": False, "text": line.strip()[:200]})
        for match in re.finditer(rf"\b\d{{1,2}} (?:{MONTHS}) \d{{4}}\b", line):
            dates["day_month_year"].append({"date": match.group(), "line": number})
        for match in re.finditer(rf"\b(?:{MONTHS}) \d{{1,2}}, \d{{4}}\b", line):
            dates["month_day_year"].append({"date": match.group(), "line": number})
    return {"british": found["british"], "american": found["american"], "dates": dates}


def spelling_summary(scan: dict, declared: str | None) -> list[str]:
    """The lines "checks" prints about spelling, and the verdict it stores."""
    def tally(hits: list[dict]) -> str:
        counts: dict[str, int] = {}
        for hit in hits:
            counts[hit["word"].lower()] = counts.get(hit["word"].lower(), 0) + 1
        return ", ".join(f"{word} ({count})" if count > 1 else word for word, count in sorted(counts.items()))

    british, american = scan["british"], scan["american"]
    dmy, mdy = scan["dates"]["day_month_year"], scan["dates"]["month_day_year"]
    lines = []
    if declared:
        other = british if declared == "american" else american
        other_name = "British" if declared == "american" else "American"
        if other:
            maybe = sum(1 for hit in other if hit["capitalised"] or hit["in_italics"])
            lines.append(f"spelling: {declared} declared; {len(other)} {other_name} form(s) to check: {tally(other)}")
            if maybe:
                lines.append(f"  {maybe} of them capitalised or in italics: a name, a title or a quotation keeps its own spelling")
            scan["verdict"] = "departs from the declared spelling"
        else:
            lines.append(f"spelling: {declared} declared; no {other_name} form found")
            scan["verdict"] = "keeps to the declared spelling"
        wrong_dates = dmy if declared == "american" else mdy
        if wrong_dates:
            style = "day-month-year" if declared == "american" else "month-day-year"
            lines.append(f"dates: {len(wrong_dates)} written {style}: " + "; ".join(d["date"] for d in wrong_dates[:8]))
    else:
        # A name or a title keeps its own spelling, so only the writer's own words settle the variety.
        own_british = [hit for hit in british if not (hit["capitalised"] or hit["in_italics"])]
        own_american = [hit for hit in american if not (hit["capitalised"] or hit["in_italics"])]
        if own_british and own_american:
            lines.append(f"spelling: mixed. British: {tally(own_british)}. American: {tally(own_american)}. "
                         "Settle one and set \"spelling\" in the panel file")
            scan["verdict"] = "mixed"
        elif own_british or own_american:
            name = "British" if own_british else "American"
            lines.append(f"spelling: reads as {name} ({tally(own_british or own_american)}); "
                         "\"spelling\" is not set in the panel file, so nothing is checked against it")
            scan["verdict"] = "one variety, not declared"
        else:
            lines.append("spelling: no British or American form found")
            scan["verdict"] = "nothing to tell"
    if not declared and dmy and mdy:
        lines.append(f"dates: mixed, {len(dmy)} day-month-year and {len(mdy)} month-day-year")
    scan["declared"] = declared
    return lines


def cmd_checks(args: argparse.Namespace) -> None:
    config = load_config(Path(args.panel))
    run_dir = Path(args.run_dir)
    text = frozen(run_dir)
    words = count_words(text)
    limit = config.get("word_limit")
    occurrences = []
    lines = text.splitlines()
    for term in config["terms"]:
        pattern = re.compile(r"(?<![A-Za-z])" + re.escape(term["term"]) + r"(?![A-Za-z])", flags=re.I)
        for number, line in enumerate(lines, start=1):
            if pattern.search(line):
                first_para = number == next((i for i, l in enumerate(lines, start=1) if l.strip() and not l.startswith("#")), 0)
                occurrences.append({
                    "term": term["term"],
                    "rule": term.get("rule", ""),
                    "line": number,
                    "in_heading": line.lstrip().startswith("#"),
                    "in_first_paragraph": first_para,
                    "text": line.strip()[:300],
                })
    out = {
        "words": words,
        "word_limit": limit,
        "over_limit": bool(limit and words > limit),
        "term_occurrences": occurrences,
    }
    spelling = spelling_scan(text)
    spelling_lines = spelling_summary(spelling, config["spelling"])
    out["spelling"] = spelling
    (run_dir / "checks.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"words: {words}" + (f" (limit {limit}{', OVER' if out['over_limit'] else ''})" if limit else " (no limit set)"))
    if not config["terms"]:
        print("terms: none listed in the panel file")
    for term in config["terms"]:
        hits = [o for o in occurrences if o["term"] == term["term"]]
        print(f"term {term['term']!r}: {len(hits)} occurrence(s)")
        for hit in hits:
            where = "heading" if hit["in_heading"] else ("first paragraph" if hit["in_first_paragraph"] else "body")
            print(f"  line {hit['line']} ({where}): {hit['text'][:120]}")
    for line in spelling_lines:
        print(line)


# ----------------------------------------------------------- reader prompt

# Keep in step with readerPrompt() in workflows/panel.js. This copy is for a
# seat that runs on another model through a delegator, which gets no file
# access, so the text is pasted into the prompt.
READER_PROMPT = """You are reading one document as one particular reader. Stay in that seat: answer as that person would, from what the page says. Do not answer as a writing reviewer, and do not fill gaps with what you happen to know about the subject.

{seat}

The document is pasted below, after the line of dashes. Read it once, start to finish, the way that reader would. You are reading cold on purpose. Nobody has told you what the page is meant to say, and that is deliberate.

Then report what happened to you as that reader, under these numbered headings:

1. SAID BACK. Two or three sentences in your own words: what this is, and what you or your institution would gain. If you could not tell, say that.
2. WRITTEN FOR. Who the page seems written for, and what in the text makes you think so.
3. ASKS OF ME. What it asks you to do or decide, whether you would take that step (yes or no), and why.
4. UNANSWERED QUESTIONS. The questions you arrived with that the page did not answer, most pressing first.
5. FINDINGS. Up to eight places where the page lost you, where you stopped believing it, where something you needed is missing, where the wording reads oddly, or where a passage could go without loss. Most serious first. For each: the exact words quoted from the text, one of the labels (lost me / do not believe it / missing / reads oddly / could go), what goes wrong for you, and which way a fix lies in a few words. Your quotes are checked against the text by a script, and a quote that is not there is thrown out.
{extra}

Do not give a score, a grade or a rating. Do not rewrite passages. Fewer honest findings are better than eight stretched ones: if the page worked for you, say so.

----------------------------------------------------------------------

{text}"""


def delegator_note(member: dict, kind: str, prompt: Path, run_dir: Path) -> None:
    """For a seat or marker on another model: write its answer schema and print the delegator call."""
    if member["model"] not in OTHER_MODELS:
        return
    schemas = json.loads((Path(__file__).resolve().parent.parent / "assets" / "answer-schemas.json").read_text(encoding="utf-8"))
    schema = run_dir / f"{kind}-schema.json"
    schema.write_text(json.dumps(schemas[kind], indent=1) + "\n", encoding="utf-8")
    flags = (f"--model {member['variant']} " if member.get("variant") else "") + f"--effort {member['effort']}"
    note = (f"delegator: {member['model']}-delegator, standalone (no repository), one call, started in the background:\n"
            f"  --prompt-file {prompt.resolve()} --answer-schema {schema.resolve()} {flags} --run-directory NEW_EMPTY_DIR_OUTSIDE_THE_REPOSITORY\n"
            f"then: panel.py answer --run-dir {run_dir} --kind {kind} --name {member['name']} --result NEW_EMPTY_DIR/result.json")
    print(note, file=sys.stderr)


def cmd_reader_prompt(args: argparse.Namespace) -> None:
    config = load_config(Path(args.panel))
    run_dir = Path(args.run_dir)
    seats = [s for s in config["seats"] if s["name"] == args.seat]
    if not seats:
        fail(f"no seat named {args.seat}; seats are: {', '.join(s['name'] for s in config['seats'])}")
    seat = seats[0]
    questions = config["extra_questions"]
    extra = "6. EXTRA QUESTIONS. Answer each as the same reader, repeating the question:\n" + "\n".join(f"   - {q}" for q in questions) if questions else ""
    prompt = READER_PROMPT.format(seat=seat_block(seat), extra=extra, text=frozen(run_dir))
    out = run_dir / f"reader-prompt-{seat['name']}.md"
    out.write_text(prompt, encoding="utf-8")
    print(out)
    delegator_note(seat, "reader", out, run_dir)


def cmd_answer(args: argparse.Namespace) -> None:
    """Copy a delegator's finished answer into the run: a reader into results.json, a marker into marks.json."""
    result_path = Path(args.result)
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        fail(f"cannot read {result_path}: {exc}")
    if result.get("status") != "complete" or result.get("complete") is not True or not isinstance(result.get("review"), dict):
        fail(f"{result_path} is not a complete answer (status {result.get('status')!r}); "
             "report the seat as unanswered and do not substitute another model")
    model = args.model
    if not model:
        try:
            model = json.loads((result_path.parent / "metadata.json").read_text(encoding="utf-8")).get("model_resolved")
        except (OSError, ValueError):
            model = None
    if not model:
        fail("the model that answered is not in metadata.json next to the result; pass --model")
    run_dir = Path(args.run_dir)
    target, key, label = (run_dir / "results.json", "readers", "seat") if args.kind == "reader" else (run_dir / "marks.json", "markers", "name")
    try:
        data = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    except ValueError as exc:
        fail(f"cannot read {target}: {exc}")
    entries = [e for e in data.get(key, []) if e.get(label) != args.name]
    entries.append({label: args.name, "model": model, "result": result["review"]})
    data[key] = entries
    target.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{args.kind} {args.name} ({model}) added to {target}; {len(entries)} {key} in all")


# ------------------------------------------------------------------ quotes


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?m)^[ \t]*>[ \t]?|[ \t]>[ \t]*$", "", text)  # blockquote markers
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.translate(str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", "…": "..."}))
    text = re.sub(r"[*_`]", "", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def find_quote(quote: str, haystack: str, sentences: list[str]) -> tuple[str, str]:
    """Return (status, nearest) where status is found | close | not found | empty."""
    needle = normalise(quote).strip(' ."\'')
    if not needle:
        return "empty", ""
    if needle in haystack:
        return "found", ""
    best, score = "", 0.0
    for sentence in sentences:
        ratio = difflib.SequenceMatcher(None, needle, normalise(sentence)).ratio()
        if ratio > score:
            best, score = sentence, ratio
    if score >= 0.85:
        return "close", best.strip()
    return "not found", best.strip() if score >= 0.6 else ""


def cmd_quotes(args: argparse.Namespace) -> None:
    run_dir = Path(args.run_dir)
    text = frozen(run_dir)
    haystack = normalise(text)
    sentences = []
    for paragraph in paragraphs(text):
        flat = re.sub(r"\s+", " ", re.sub(r"(?m)^[ \t]*>[ \t]?|[ \t]>[ \t]*$", "", paragraph))
        sentences.extend(part for part in re.split(SENTENCE_BREAK, flat) if part.strip())
    results_path = run_dir / "results.json"
    results = json.loads(read(results_path))
    tally = {"found": 0, "close": 0, "not found": 0, "empty": 0}
    problems = []

    def mark(item: dict, owner: str) -> None:
        status, nearest = find_quote(item.get("quote", ""), haystack, sentences)
        item["quote_check"] = status
        if nearest:
            item["nearest_text"] = nearest
        tally[status] += 1
        if status in ("close", "not found"):
            problems.append((owner, status, item.get("quote", "")[:140]))

    for reader in results.get("readers", []):
        for finding in (reader.get("result") or {}).get("findings", []):
            mark(finding, reader.get("seat", "reader"))
    checker = results.get("checker") or {}
    for key in ("rule_findings", "source_findings"):
        for finding in checker.get(key, []):
            mark(finding, "rule checker")
    for item in checker.get("coverage", []):
        if item.get("stated"):
            mark(item, "rule checker (coverage)")

    results_path.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("quotes: " + ", ".join(f"{count} {name}" for name, count in tally.items()))
    for owner, status, quote in problems:
        print(f"  {status} ({owner}): {quote}")
    if tally["not found"]:
        print("Drop the 'not found' findings from the shared findings and list them as unverified.")


# ------------------------------------------------------------------- pairs


def paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def balanced_sides(rng: random.Random):
    """Say, pair after pair, whether the new wording goes on side A.

    A coin flip per pair can put the new wording on one side most of the time (4 of 19 in one
    real run), and a reader who leans to one side would then decide the result. Here every four
    pairs hold two of each, in an order drawn afresh.
    """
    while True:
        block = [True, True, False, False]
        rng.shuffle(block)
        yield from block


def cmd_pairs(args: argparse.Namespace) -> None:
    old_text, new_text = read(Path(args.old)), read(Path(args.new))
    old, new = paragraphs(old_text), paragraphs(new_text)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    seed = args.seed if args.seed is not None else int(hashlib.sha256((old_text + "\0" + new_text).encode("utf-8")).hexdigest()[:12], 16)
    sides = balanced_sides(random.Random(seed))
    absent = "(this passage is absent)"
    pairs, key = [], {}
    matcher = difflib.SequenceMatcher(None, [normalise(p) for p in old], [normalise(p) for p in new], autojunk=False)
    def emit(before: str, after: str, context: str) -> None:
        if before.lstrip().startswith("#") and after.lstrip().startswith("#"):
            kind = "heading"
        elif not before:
            kind = "added"
        elif not after:
            kind = "removed"
        else:
            kind = "reworded"
        new_is_a = next(sides)
        number = f"{len(pairs) + 1:02d}"
        shown_old, shown_new = before or absent, after or absent
        pair = {"id": number, "a": shown_new if new_is_a else shown_old, "b": shown_old if new_is_a else shown_new}
        if kind in ("removed", "added") and context:
            pair["context"] = context
        pairs.append(pair)
        key[number] = {"new": "A" if new_is_a else "B", "kind": kind,
                       "old_words": count_words(before) if before else 0,
                       "new_words": count_words(after) if after else 0}

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        olds, news = old[i1:i2], new[j1:j2]
        # Pair each old paragraph with the most similar unused new one, in order. A block with as
        # many new paragraphs as old ones is paired in place: a paragraph rewritten from end to
        # end is still the old and the new wording of one passage. autojunk is off because it
        # throws out common letters in a long paragraph and makes like passages look unlike.
        match: dict[int, int] = {}
        next_free = 0
        if len(olds) == len(news):
            match = {a: a for a in range(len(olds))}
        else:
            for a, old_para in enumerate(olds):
                best, score = None, 0.5
                for b in range(next_free, len(news)):
                    ratio = difflib.SequenceMatcher(None, normalise(old_para), normalise(news[b]), autojunk=False).ratio()
                    if ratio > score:
                        best, score = b, ratio
                if best is not None:
                    match[a] = best
                    next_free = best + 1
        context = old[i1 - 1] if i1 > 0 else ""
        b_done = 0
        for a, old_para in enumerate(olds):
            if a in match:
                for b in range(b_done, match[a]):
                    emit("", news[b], context)
                emit(old_para, news[match[a]], context)
                b_done = match[a] + 1
            else:
                emit(old_para, "", context)
            context = old_para
        for b in range(b_done, len(news)):
            emit("", news[b], context)
    (out_dir / "pairs.json").write_text(json.dumps(pairs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(pairs)} changed passage(s) written to {out_dir / 'pairs.json'}; the key is {out_dir / 'key.json'}.")
    print("Get the workflow's arguments from `args --mode compare`. Do not give the reader the key or the path of this folder.")


def cmd_unblind(args: argparse.Namespace) -> None:
    run_dir = Path(args.run_dir)
    key = json.loads(read(run_dir / "key.json"))
    data = json.loads(read(run_dir / "verdicts.json"))
    verdicts = data.get("verdicts") if isinstance(data, dict) else data
    if not verdicts:
        fail("verdicts.json holds no verdicts")
    seen = set()
    rows = []
    for verdict in verdicts:
        entry = key.get(verdict["id"])
        if entry is None:
            fail(f"verdict for unknown pair {verdict['id']}")
        seen.add(verdict["id"])
        if verdict["pick"] == "no difference":
            outcome = "no difference"
            if entry["kind"] == "edit":
                advice = "keep the original"  # a language edit nobody can feel is churn
            else:
                advice = "keep the shorter" + (" (new)" if entry["new_words"] <= entry["old_words"] else " (old: revert)")
        elif verdict["pick"] == entry["new"]:
            outcome, advice = "new wording won", "keep the edit"
        else:
            outcome, advice = "old wording won", "revert"
        rows.append({"id": verdict["id"], "kind": entry["kind"], "outcome": outcome, "advice": advice,
                     "why": verdict.get("why", ""), "meaning_differs": bool(verdict.get("meaning_differs")),
                     "meaning_note": verdict.get("meaning_note", ""),
                     "old_words": entry["old_words"], "new_words": entry["new_words"]})
    missing = sorted(set(key) - seen)
    (run_dir / "compare.json").write_text(json.dumps({"rows": rows, "no_verdict": missing}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for outcome in ("new wording won", "old wording won", "no difference"):
        print(f"{outcome}: {sum(1 for r in rows if r['outcome'] == outcome)}")
    for row in rows:
        flag = "  MEANING DIFFERS: " + row["meaning_note"] if row["meaning_differs"] else ""
        print(f"  {row['id']} ({row['kind']}, {row['old_words']} -> {row['new_words']} words): {row['outcome']}; {row['advice']}. {row['why']}{flag}")
    if missing:
        print("no verdict for: " + ", ".join(missing))


# ------------------------------------------------------------------ polish
#
# The language stage. Markers say where the reading stumbled, an editor proposes
# wording, and every proposed edit is tested blind against the original.

STOPWORDS = set("a an and are as at be been but by for from had has have in into is it its of on or that the their them then there these they this to was were which will with would".split())


def locate(quote: str, text: str) -> list[tuple[int, int]]:
    """Every place the quote occurs in the raw text, forgiving line breaks, blockquote
    marks, emphasis marks and straight-for-curly punctuation."""
    tokens = unicodedata.normalize("NFKC", quote).split()
    tokens = [t for t in (re.sub(r"^[*_`>]+|[*_`]+$", "", t) for t in tokens) if t]
    if not tokens:
        return []
    parts = []
    for token in tokens:
        out = ""
        for ch in token:
            if ch in "'’‘":
                out += "['’‘]"
            elif ch in '"“”':
                out += '["“”]'
            elif ch in "-–—":
                out += "[-–—]"
            else:
                out += re.escape(ch)
        parts.append(out)
    pattern = r"[*_`]*" + r"[*_`]*[\s>]+[*_`]*".join(parts) + r"[*_`]*"
    return [m.span() for m in re.finditer(pattern, text)]


def blocks(text: str) -> list[tuple[int, int]]:
    """Spans of the paragraphs: runs of lines with no blank line between them."""
    return [m.span() for m in re.finditer(r"[^\n]+(?:\n[^\n]+)*", text) if m.group().strip()]


# Where one sentence ends and the next begins. A footnote mark after the full stop belongs to
# the sentence it closes. Chinese and Japanese put no space between sentences.
FOOTNOTE = r"(?:\[\^[^\]\s]+\]|[⁰¹²³⁴-⁹])*"
SENTENCE_BREAK = (r"(?<=[.!?])[\"”’)\]*_]*" + FOOTNOTE + r"\s+"
                  r"|(?<=[。！？])[”’」』）]*" + FOOTNOTE + r"\s*")


def sentence_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    for start, end in blocks(text):
        cursor = start
        for m in re.finditer(SENTENCE_BREAK, text[start:end]):
            if start + m.end() >= end:
                break
            spans.append((cursor, start + m.start()))
            cursor = start + m.end()
        if cursor < end:
            spans.append((cursor, end))
    return spans


def flat(passage: str) -> str:
    """A passage as a reader sees it: no hard line breaks or blockquote marks."""
    return re.sub(r"\s+", " ", re.sub(r"(?m)^[ \t]*>[ \t]?", "", passage)).strip()


def cmd_style(args: argparse.Namespace) -> None:
    run_dir = Path(args.run_dir)
    text = frozen(run_dir)
    sentences = [flat(text[a:b]) for a, b in sentence_spans(text)]
    sentences = [x for x in sentences if x and not x.startswith("#")]
    counts: dict[tuple[str, ...], int] = {}
    for sentence in sentences:
        words = re.findall(r"[^\W_]+(?:['’-][^\W_]+)*", sentence.lower())
        for n in range(3, 7):
            for i in range(len(words) - n + 1):
                gram = tuple(words[i:i + n])
                if all(w in STOPWORDS for w in gram) or gram[0] in STOPWORDS and gram[-1] in STOPWORDS:
                    continue
                counts[gram] = counts.get(gram, 0) + 1
    repeated = {g: c for g, c in counts.items() if c >= args.min_repeats}
    kept = []
    for gram, count in sorted(repeated.items(), key=lambda item: (-len(item[0]), -item[1])):
        joined = " ".join(gram)
        if any(joined in longer and count <= longer_count for longer, longer_count in kept):
            continue  # already covered by a longer phrase repeated as often
        kept.append((joined, count))
    kept.sort(key=lambda item: (-item[1], -len(item[0])))
    long_sentences = [{"words": count_words(x), "text": x} for x in sentences if count_words(x) > args.long]
    long_sentences.sort(key=lambda item: -item["words"])
    out = {"repeated_phrases": [{"phrase": phrase, "times": count} for phrase, count in kept[:25]],
           "long_sentences": long_sentences[:15], "long_threshold": args.long}
    (run_dir / "style.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"repeated phrases ({args.min_repeats}+ times): {len(kept)}")
    for phrase, count in kept[:10]:
        print(f"  {count}x  {phrase}")
    print(f"sentences over {args.long} words: {len(long_sentences)} (listed for the editor to check they hold together; long is not a fault)")


# Keep in step with markPrompt() in workflows/panel.js.
MARK_PROMPT = """You are reading one document as one particular reader. This time the only question is how it reads, not whether you agree with it.

{seat}

The document is pasted below, after the line of dashes. Read it once, at that reader's pace.

Mark every place where the reading did not go smoothly:
- a sentence you had to read twice ("read twice")
- a place where you lost the thread between one sentence or paragraph and the next ("lost the thread")
- wording that sounds odd, stiff, translated or machine-written, down to a single word: a linking word that says the wrong relation between two clauses, a set phrase that is not in its usual form, several words where one ordinary word would do ("odd wording")
- a word or phrase repeated until you noticed it ("repeats")
- a sentence that could say the same thing more plainly ("could be plainer")

Headings are part of the text: mark them in the same way.

For each mark give: the exact words quoted from the text (a sentence or less), one of the five labels, and in a few words what tripped you. Up to fifteen marks, worst first. Your quotes are checked against the text by a script, and a quote that is not there is thrown out.

Do not propose new wording. Do not comment on the content, the claims or what is missing. Do not give a score. A long sentence that reads well is not a fault. If the page read smoothly, say so and return few marks.

----------------------------------------------------------------------

{text}"""


def seat_block(seat: dict) -> str:
    lines = [f"Your seat: {seat['who']}"]
    if seat.get("believes"):
        lines.append(f"What you believe coming in: {seat['believes']}")
    if seat.get("reads"):
        lines.append(f"How you read it: {seat['reads']}")
    return "\n".join(lines)


def polish_config(panel: str) -> dict:
    config = load_config(Path(panel))
    if config.get("polish") is None:
        fail("the panel file has no \"polish\" settings; add them from the template")
    return config


def cmd_marker_prompt(args: argparse.Namespace) -> None:
    config = polish_config(args.panel)
    polish = config["polish"]
    markers = [m for m in polish["markers"] if m["name"] == args.marker]
    if not markers:
        fail(f"no polish marker named {args.marker}; markers are: {', '.join(m['name'] for m in polish['markers'])}")
    marker = markers[0]
    seat = next(seat for seat in config["seats"] if seat["name"] == polish["reader"])
    run_dir = Path(args.run_dir)
    out = run_dir / f"marker-prompt-{marker['name']}.md"
    out.write_text(MARK_PROMPT.format(seat=seat_block(seat), text=frozen(run_dir)), encoding="utf-8")
    print(out)
    delegator_note(marker, "mark", out, run_dir)


def cmd_marks(args: argparse.Namespace) -> None:
    run_dir = Path(args.run_dir)
    text = frozen(run_dir)
    spans = sentence_spans(text)
    data = json.loads(read(run_dir / "marks.json"))
    grouped: dict[int, dict] = {}
    dropped = []
    for marker in data.get("markers", []):
        name = marker.get("name", "marker")
        for mark in (marker.get("result") or {}).get("marks", []):
            found = locate(mark.get("quote", ""), text)
            if not found:
                dropped.append({"marker": name, "quote": mark.get("quote", ""), "tripped": mark.get("tripped", "")})
                continue
            position = found[0][0]
            index = next((i for i, (a, b) in enumerate(spans) if a <= position < b), None)
            if index is None:
                dropped.append({"marker": name, "quote": mark.get("quote", ""), "tripped": mark.get("tripped", "")})
                continue
            group = grouped.setdefault(index, {"sentence": flat(text[spans[index][0]:spans[index][1]]), "marks": [], "marked_by": []})
            group["marks"].append({"marker": name, "kind": mark.get("kind", ""), "quote": mark.get("quote", ""), "tripped": mark.get("tripped", "")})
            if name not in group["marked_by"]:
                group["marked_by"].append(name)
    merged = []
    for number, index in enumerate(sorted(grouped, key=lambda i: (-len(grouped[i]["marked_by"]), i)), start=1):
        merged.append({"id": f"m{number:02d}", **grouped[index]})
    (run_dir / "marks-merged.json").write_text(json.dumps({"marks": merged, "dropped": dropped}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    shared = sum(1 for m in merged if len(m["marked_by"]) > 1)
    print(f"{len(merged)} marked sentence(s), {shared} marked by more than one reader; {len(dropped)} mark(s) dropped because the quote is not in the text")
    for mark in merged[:12]:
        print(f"  {mark['id']} ({', '.join(mark['marked_by'])}): {mark['sentence'][:110]}")


def located_edits(run_dir: Path) -> tuple[str, list[dict]]:
    """The editor's edits, each with where it applies or why it cannot."""
    text = frozen(run_dir)
    data = json.loads(read(run_dir / "edits.json"))
    edits = data.get("edits") if isinstance(data, dict) else data
    out = []
    taken: list[tuple[int, int]] = []
    for number, edit in enumerate(edits or [], start=1):
        row = {"id": f"{number:02d}", "quote": edit.get("quote", ""), "replacement": edit.get("replacement", ""),
               "reason": edit.get("reason", ""), "marks": edit.get("marks", [])}
        found = locate(row["quote"], text)
        if not row["quote"].strip() or not row["replacement"].strip():
            row["status"] = "empty"
        elif not found:
            row["status"] = "quote not found"
        elif len(found) > 1:
            row["status"] = "quote occurs more than once"
        elif flat(text[found[0][0]:found[0][1]]) == flat(row["replacement"]):
            row["status"] = "no change"
        elif any(a < found[0][1] and found[0][0] < b for a, b in taken):
            row["status"] = "overlaps an earlier edit"
        else:
            row["status"] = "ready"
            row["span"] = list(found[0])
            taken.append(found[0])
        out.append(row)
    return text, out


def cmd_edits(args: argparse.Namespace) -> None:
    run_dir = Path(args.run_dir)
    text, edits = located_edits(run_dir)
    ready = [e for e in edits if e["status"] == "ready"]
    seed = args.seed if args.seed is not None else int(hashlib.sha256((text + json.dumps([e["replacement"] for e in ready])).encode("utf-8")).hexdigest()[:12], 16)
    sides = balanced_sides(random.Random(seed))
    paragraphs_at = blocks(text)
    pairs, key = [], {}
    for edit in ready:
        start, end = edit["span"]
        a, b = next((a, b) for a, b in paragraphs_at if a <= start < b)
        b = max(b, end)
        before = flat(text[a:b])
        after = flat(text[a:start] + edit["replacement"] + text[end:b])
        new_is_a = next(sides)
        pair = {"id": edit["id"], "a": after if new_is_a else before, "b": before if new_is_a else after}
        earlier = [flat(text[c:d]) for c, d in paragraphs_at if d <= a]
        if earlier:
            pair["context"] = earlier[-1]  # the paragraph before, so a linking word can be judged
        pairs.append(pair)
        key[edit["id"]] = {"new": "A" if new_is_a else "B", "kind": "edit",
                           "old_words": count_words(text[start:end]), "new_words": count_words(edit["replacement"])}
    (run_dir / "edits-checked.json").write_text(json.dumps(edits, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (run_dir / "pairs.json").write_text(json.dumps(pairs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (run_dir / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(edits)} edit(s) proposed, {len(ready)} ready to test")
    for edit in edits:
        if edit["status"] != "ready":
            print(f"  {edit['id']} set aside ({edit['status']}): {edit['quote'][:100]}")
    print(f"Pairs are in {run_dir / 'pairs.json'}: each is one paragraph with and without one edit. Get the workflow's arguments from `args --mode compare`; the reader never gets the key.")


def rewrap(original: str, edited: str) -> str:
    """Wrap an edited paragraph the way the original was wrapped, so that a diff of the
    polished copy against the source shows the changed words and little else."""
    lines = original.split("\n")
    if len(lines) < 2:
        return edited
    quoted = all(re.match(r"[ \t]*>", line) for line in lines)
    prefix = "> " if quoted else ""
    width = max(60, max(len(line) for line in lines))
    body = flat(edited) if quoted else re.sub(r"\s+", " ", edited).strip()
    return textwrap.fill(body, width=width, initial_indent=prefix, subsequent_indent=prefix,
                         break_long_words=False, break_on_hyphens=False)


def cmd_polished(args: argparse.Namespace) -> None:
    run_dir = Path(args.run_dir)
    text, edits = located_edits(run_dir)
    compare = json.loads(read(run_dir / "compare.json"))
    rows = {row["id"]: row for row in compare["rows"]}
    kept, held, reverted = [], [], []
    for edit in edits:
        if edit["status"] != "ready":
            continue
        row = rows.get(edit["id"])
        if row is None or row["outcome"] != "new wording won":
            reverted.append(edit)
        elif row["meaning_differs"]:
            held.append({**edit, "meaning_note": row["meaning_note"]})
        else:
            kept.append(edit)
    out = text
    paragraphs_at = blocks(text)
    by_paragraph: dict[tuple[int, int], list[dict]] = {}
    for edit in kept:
        span = next((a, b) for a, b in paragraphs_at if a <= edit["span"][0] < b)
        by_paragraph.setdefault(span, []).append(edit)
    for (a, b), group in sorted(by_paragraph.items(), reverse=True):  # last paragraph first, so offsets hold
        b = max([b] + [edit["span"][1] for edit in group])
        edited = text[a:b]
        for edit in sorted(group, key=lambda e: -e["span"][0]):
            edited = edited[:edit["span"][0] - a] + edit["replacement"] + edited[edit["span"][1] - a:]
        out = out[:a] + rewrap(text[a:b], edited) + out[b:]
    (run_dir / "polished.md").write_text(out, encoding="utf-8")
    summary = {"kept": [e["id"] for e in kept], "held_for_the_owner": [{"id": e["id"], "meaning_note": e["meaning_note"]} for e in held],
               "reverted": [e["id"] for e in reverted], "set_aside": [{"id": e["id"], "status": e["status"]} for e in edits if e["status"] != "ready"],
               "words_before": count_words(text), "words_after": count_words(out)}
    declared = None
    if (run_dir / "checks.json").exists():
        declared = json.loads(read(run_dir / "checks.json")).get("spelling", {}).get("declared")
    brought_in = []
    if declared:
        other = "british" if declared == "american" else "american"
        before = [hit["word"].lower() for hit in spelling_scan(text)[other]]
        for hit in spelling_scan(out)[other]:
            if hit["word"].lower() in before:
                before.remove(hit["word"].lower())
            else:
                brought_in.append(hit["word"])
    summary["spelling_brought_in"] = brought_in
    (run_dir / "polished.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"kept {len(kept)}, reverted {len(reverted)}, held for the owner {len(held)} (the reader said the meaning changed)")
    print(f"words: {summary['words_before']} -> {summary['words_after']}")
    if brought_in:
        print(f"spelling: the kept edits bring in {len(brought_in)} form(s) that are not {declared}: {', '.join(brought_in)}")
    print(f"The text with the kept edits is {run_dir / 'polished.md'}. The source document is untouched.")


# -------------------------------------------------------------------- args


def cmd_args(args: argparse.Namespace) -> None:
    """Print the workflow's arguments for one mode, so nothing is assembled by hand."""
    config = load_config(Path(args.panel))
    run_dir = Path(args.run_dir).resolve()
    text_path = str(run_dir / "text.md")
    notes = []
    seats = {seat["name"]: seat for seat in config["seats"]}
    polish = config.get("polish")
    if args.mode == "review":
        frozen(run_dir)
        out = {"mode": "review", "text_path": text_path, "panel_path": config["panel_path"],
               "seats": [s for s in config["seats"] if s["model"] in CLAUDE_MODELS],
               "extra_questions": config["extra_questions"], "rules": config["rules"],
               "rule_files": config["rule_files"], "terms": config["terms"], "say_back": config["say_back"]}
        for seat in config["seats"]:
            if seat["model"] in OTHER_MODELS:
                notes.append(f"seat {seat['name']} runs on {seat.get('variant') or seat['model']}: build its prompt with reader-prompt and send it through the {seat['model']}-delegator")
        notes += lineup_notes(config["seats"], "seat")
    elif args.mode in ("mark", "edit"):
        if polish is None:
            fail("the panel file has no \"polish\" settings; add them from the template")
        frozen(run_dir)
        if args.mode == "mark":
            out = {"mode": "mark", "text_path": text_path, "seat": seats[polish["reader"]],
                   "markers": [m for m in polish["markers"] if m["model"] in CLAUDE_MODELS]}
            for marker in polish["markers"]:
                if marker["model"] in OTHER_MODELS:
                    notes.append(f"marker {marker['name']} runs on {marker.get('variant') or marker['model']}: build its prompt with marker-prompt and send it through the {marker['model']}-delegator")
            notes += lineup_notes(polish["markers"], "marker")
        else:
            json.loads(read(run_dir / "marks-merged.json"))  # fails here, not in the editor, if it is missing or broken
            out = {"mode": "edit", "text_path": text_path, "panel_path": config["panel_path"],
                   "editor": polish["editor"], "style_rules": polish["style_rules"], "style_files": polish["style_files"],
                   "max_edits": polish["max_edits"], "marks_path": str(run_dir / "marks-merged.json"),
                   "style_path": str(run_dir / "style.json") if (run_dir / "style.json").exists() else None,
                   "spelling": config["spelling"]}
            if polish["style_files_missing"]:
                notes.append("style guides not found and not used, say so in the report: " + ", ".join(polish["style_files_missing"]))
    else:  # compare
        pairs = json.loads(read(run_dir / "pairs.json"))
        key = json.loads(read(run_dir / "key.json"))
        name = args.seat or (polish["reader"] if polish else config["seats"][0]["name"])
        if name not in seats:
            fail(f"no seat named {name}")
        seat = dict(seats[name])
        if polish and key and all(entry["kind"] == "edit" for entry in key.values()):
            seat["model"], seat["effort"] = polish["judge"]["model"], polish["judge"]["effort"]
        if seat["model"] in OTHER_MODELS:
            seat["model"] = "claude"
            notes.append(f"seat {name} is on another model; the comparison runs on the session's model")
        seat.pop("variant", None)
        if args.inline:
            out = {"mode": "compare", "seat": seat, "pairs": pairs}
        else:
            # The reader gets a copy of the pairs in a folder of its own, so it is never told
            # where the run folder is, and the key is not beside what it reads.
            blind = Path(tempfile.mkdtemp(prefix="writing-panel-blind-")) / "pairs.json"
            blind.write_text(json.dumps(pairs, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            out = {"mode": "compare", "seat": seat, "pairs_path": str(blind), "pair_count": len(pairs)}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    for note in notes:
        print("note: " + note, file=sys.stderr)


# -------------------------------------------------------------------- main


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("config", help="print the panel file's settings as JSON")
    p.add_argument("--panel", required=True)
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("freeze", help="copy the text under review into the run folder")
    p.add_argument("--text", required=True)
    p.add_argument("--run-dir", required=True)
    p.add_argument("--from-heading", help="exact line after which the text starts")
    p.add_argument("--until-heading", help="exact line at which the text ends")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_freeze)

    p = sub.add_parser("checks", help="word count, term occurrences and spelling variety")
    p.add_argument("--panel", required=True)
    p.add_argument("--run-dir", required=True)
    p.set_defaults(func=cmd_checks)

    p = sub.add_parser("reader-prompt", help="write the prompt for a seat on another model")
    p.add_argument("--panel", required=True)
    p.add_argument("--run-dir", required=True)
    p.add_argument("--seat", required=True)
    p.set_defaults(func=cmd_reader_prompt)

    p = sub.add_parser("answer", help="copy a delegator's finished answer into results.json or marks.json")
    p.add_argument("--run-dir", required=True)
    p.add_argument("--kind", required=True, choices=("reader", "mark"))
    p.add_argument("--name", required=True, help="the seat's or the marker's name")
    p.add_argument("--result", required=True, help="the delegator run's result.json")
    p.add_argument("--model", help="the model that answered, if metadata.json is not beside the result")
    p.set_defaults(func=cmd_answer)

    p = sub.add_parser("quotes", help="check every quote in results.json against the frozen text")
    p.add_argument("--run-dir", required=True)
    p.set_defaults(func=cmd_quotes)

    p = sub.add_parser("pairs", help="build blind old/new pairs")
    p.add_argument("--old", required=True)
    p.add_argument("--new", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--seed", type=int)
    p.set_defaults(func=cmd_pairs)

    p = sub.add_parser("unblind", help="join verdicts.json with key.json")
    p.add_argument("--run-dir", required=True)
    p.set_defaults(func=cmd_unblind)

    p = sub.add_parser("style", help="repeated phrases and long sentences")
    p.add_argument("--run-dir", required=True)
    p.add_argument("--min-repeats", type=int, default=3)
    p.add_argument("--long", type=int, default=45, help="list sentences over this many words")
    p.set_defaults(func=cmd_style)

    p = sub.add_parser("marker-prompt", help="write the prompt for a language marker on another model")
    p.add_argument("--panel", required=True)
    p.add_argument("--run-dir", required=True)
    p.add_argument("--marker", required=True)
    p.set_defaults(func=cmd_marker_prompt)

    p = sub.add_parser("marks", help="check and group the markers' marks")
    p.add_argument("--run-dir", required=True)
    p.set_defaults(func=cmd_marks)

    p = sub.add_parser("edits", help="check the proposed edits and build one blind pair per edit")
    p.add_argument("--run-dir", required=True)
    p.add_argument("--seed", type=int)
    p.set_defaults(func=cmd_edits)

    p = sub.add_parser("polished", help="apply the edits that won the blind comparison")
    p.add_argument("--run-dir", required=True)
    p.set_defaults(func=cmd_polished)

    p = sub.add_parser("args", help="print the workflow's arguments for one mode")
    p.add_argument("--inline", action="store_true",
                   help="compare mode: put the pairs in the arguments instead of a file the reader opens")
    p.add_argument("--panel", required=True)
    p.add_argument("--run-dir", required=True)
    p.add_argument("--mode", required=True, choices=("review", "mark", "edit", "compare"))
    p.add_argument("--seat", help="compare: the seat that judges (default: the polish reader, or the first seat)")
    p.set_defaults(func=cmd_args)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
