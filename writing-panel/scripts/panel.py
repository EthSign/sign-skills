#!/usr/bin/env python3
"""Script side of the writing-panel skill: everything that needs no model.

Subcommands:
  config         print the settings block of a panel file as JSON
  freeze         copy the text under review into a run folder, with its hash
  checks         word count and term occurrences for the frozen text
  reader-prompt  write the prompt for a seat that runs on another model
  quotes         check that every quote in results.json is in the frozen text
  pairs          build blind old/new pairs for the compare mode
  unblind        join the compare verdicts with the key

Standard library only.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import random
import re
import sys
import unicodedata
from pathlib import Path

REQUIRED_KEYS = ("document", "seats")
SEAT_KEYS = ("name", "who")
# "claude" runs on the session's model; a tier name pins that Claude model for the seat.
CLAUDE_MODELS = ("claude", "fable", "opus", "sonnet", "haiku")
OTHER_MODELS = ("gemini", "codex")
MODELS = CLAUDE_MODELS + OTHER_MODELS
# How hard a seat thinks. Every seat defaults to "high": enough to read with care, and the
# same on every run whatever effort the session happens to be set to.
EFFORTS = ("low", "medium", "high", "xhigh", "max")
DEFAULT_EFFORT = "high"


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
        seat.setdefault("model", "claude")
        if seat["model"] not in MODELS:
            fail(f"seat {seat['name']}: model must be one of {', '.join(MODELS)}")
        seat.setdefault("effort", DEFAULT_EFFORT)
        if seat["effort"] not in EFFORTS:
            fail(f"seat {seat['name']}: effort must be one of {', '.join(EFFORTS)}")
        if seat["effort"] == "max" and seat["model"] in OTHER_MODELS:
            fail(f"seat {seat['name']}: effort \"max\" is for Claude seats; the delegators stop at xhigh")
        if seat.get("variant") and seat["model"] in CLAUDE_MODELS:
            fail(f"seat {seat['name']}: \"variant\" names a Gemini or Codex model; pin a Claude model with \"model\"")
        if seat["name"] in names:
            fail(f"two seats are named {seat['name']}")
        names.add(seat["name"])
    for key in ("extra_questions", "rules", "rule_files", "terms", "say_back"):
        config.setdefault(key, [])
    config.setdefault("word_limit", None)
    base = panel_path.resolve().parent
    config["rule_files"] = [str((base / f).resolve()) if not Path(f).is_absolute() else f for f in config["rule_files"]]
    missing = [f for f in config["rule_files"] if not Path(f).exists()]
    if missing:
        fail("rule_files not found: " + ", ".join(missing))
    config["panel_path"] = str(panel_path.resolve())
    return config


def cmd_config(args: argparse.Namespace) -> None:
    print(json.dumps(load_config(Path(args.panel)), ensure_ascii=False, indent=2))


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
    info = {
        "source": str(source.resolve()),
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


def cmd_reader_prompt(args: argparse.Namespace) -> None:
    config = load_config(Path(args.panel))
    run_dir = Path(args.run_dir)
    seats = [s for s in config["seats"] if s["name"] == args.seat]
    if not seats:
        fail(f"no seat named {args.seat}; seats are: {', '.join(s['name'] for s in config['seats'])}")
    seat = seats[0]
    block = [f"Your seat: {seat['who']}"]
    if seat.get("believes"):
        block.append(f"What you believe coming in: {seat['believes']}")
    if seat.get("reads"):
        block.append(f"How you read it: {seat['reads']}")
    questions = config["extra_questions"]
    extra = "6. EXTRA QUESTIONS. Answer each as the same reader, repeating the question:\n" + "\n".join(f"   - {q}" for q in questions) if questions else ""
    prompt = READER_PROMPT.format(seat="\n".join(block), extra=extra, text=frozen(run_dir))
    out = run_dir / f"reader-prompt-{seat['name']}.md"
    out.write_text(prompt, encoding="utf-8")
    print(out)
    if seat["model"] in OTHER_MODELS:
        flags = (f"--model {seat['variant']} " if seat.get("variant") else "") + f"--effort {seat['effort']}"
        print(f"delegator: {seat['model']}-delegator, plan mode, --prompt-file {out} {flags}", file=sys.stderr)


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
        sentences.extend(part for part in re.split(r"(?<=[.!?。！？])\s+", flat) if part.strip())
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


def cmd_pairs(args: argparse.Namespace) -> None:
    old_text, new_text = read(Path(args.old)), read(Path(args.new))
    old, new = paragraphs(old_text), paragraphs(new_text)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    seed = args.seed if args.seed is not None else int(hashlib.sha256((old_text + "\0" + new_text).encode("utf-8")).hexdigest()[:12], 16)
    rng = random.Random(seed)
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
        new_is_a = rng.random() < 0.5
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
        # Pair each old paragraph with the most similar unused new one, in order.
        match: dict[int, int] = {}
        next_free = 0
        for a, old_para in enumerate(olds):
            best, score = None, 0.5
            for b in range(next_free, len(news)):
                ratio = difflib.SequenceMatcher(None, normalise(old_para), normalise(news[b])).ratio()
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
    print("Pass the pairs inline to the workflow. Do not give the reader the key or either file path.")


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

    p = sub.add_parser("checks", help="word count and term occurrences")
    p.add_argument("--panel", required=True)
    p.add_argument("--run-dir", required=True)
    p.set_defaults(func=cmd_checks)

    p = sub.add_parser("reader-prompt", help="write the prompt for a seat on another model")
    p.add_argument("--panel", required=True)
    p.add_argument("--run-dir", required=True)
    p.add_argument("--seat", required=True)
    p.set_defaults(func=cmd_reader_prompt)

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

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
