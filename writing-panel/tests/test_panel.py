"""Tests for scripts/panel.py. Run: python3 -m unittest discover -s tests"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "panel.py"

PANEL = """# Panel file

```json
{"document": "Test", "seats": [
  {"name": "reader", "who": "A reader."},
  {"name": "second", "who": "Another reader.", "model": "opus"},
  {"name": "other", "who": "A third.", "model": "gemini", "variant": "gemini-4-carbon", "effort": "xhigh"}],
 "terms": [{"term": "widget", "rule": "never in a heading"}],
 "extra_questions": ["Which sentence did you read twice?"], "word_limit": 20}
```
"""

TEXT = """# Draft

## The text

> The quick brown fox jumps
> over the lazy dog.

A widget is a thing. It costs “nothing” to run.

Third paragraph stays the same.

---

## Notes

Not part of the text.
"""


def run(*args, ok=True):
    done = subprocess.run([sys.executable, "-I", str(SCRIPT), *map(str, args)], capture_output=True, text=True)
    if ok and done.returncode != 0:
        raise AssertionError(done.stderr)
    return done


class PanelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.panel = self.dir / "panel.md"
        self.panel.write_text(PANEL, encoding="utf-8")
        self.source = self.dir / "draft.md"
        self.source.write_text(TEXT, encoding="utf-8")
        self.run_dir = self.dir / "run"
        run("freeze", "--text", self.source, "--run-dir", self.run_dir,
            "--from-heading", "## The text", "--until-heading", "## Notes")

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_defaults_and_rejects_unknown_model(self):
        config = json.loads(run("config", "--panel", self.panel).stdout)
        self.assertEqual([s["model"] for s in config["seats"]], ["claude", "opus", "gemini"])
        self.assertEqual([s["effort"] for s in config["seats"]], ["high", "high", "xhigh"])
        self.assertEqual(config["seats"][2]["variant"], "gemini-4-carbon")
        self.assertEqual(config["rules"], [])
        for bad in ('"effort": "max"}],', '"effort": "extreme"}],'):
            self.panel.write_text(PANEL.replace('"effort": "xhigh"}],', bad), encoding="utf-8")
            self.assertNotEqual(run("config", "--panel", self.panel, ok=False).returncode, 0)
        self.panel.write_text(PANEL.replace('"opus"', '"gpt"'), encoding="utf-8")
        self.assertNotEqual(run("config", "--panel", self.panel, ok=False).returncode, 0)

    def test_lineup_notes_name_what_is_missing_and_what_is_not_pinned(self):
        notes = run("config", "--panel", self.panel).stderr
        self.assertIn("no seat runs on fable, gemini-4-neon", notes)
        self.assertIn("seat reader runs on whatever model the session uses", notes)
        full = PANEL.replace('{"name": "reader", "who": "A reader."}', '{"name": "reader", "who": "A reader.", "model": "fable"}')
        full = full.replace('"effort": "xhigh"}]', '"effort": "xhigh"},\n  {"name": "neon", "who": "A fourth.", "model": "gemini", "variant": "gemini-4-neon"}]')
        self.panel.write_text(full, encoding="utf-8")
        self.assertNotIn("lineup:", run("config", "--panel", self.panel).stderr)
        self.panel.write_text(full.replace('"model": "opus"', '"model": "sonnet"'), encoding="utf-8")
        notes = run("config", "--panel", self.panel).stderr
        self.assertIn("no seat runs on opus", notes)
        self.assertIn("seat second runs on sonnet, which is not in the standard lineup", notes)

    def test_freeze_cuts_to_the_text_and_refuses_to_overwrite(self):
        text = (self.run_dir / "text.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("> The quick brown fox"))
        self.assertTrue(text.rstrip().endswith("Third paragraph stays the same."))
        self.assertNotIn("Notes", text)
        again = run("freeze", "--text", self.source, "--run-dir", self.run_dir, ok=False)
        self.assertNotEqual(again.returncode, 0)

    def test_checks_count_words_and_find_terms(self):
        out = run("checks", "--panel", self.panel, "--run-dir", self.run_dir).stdout
        checks = json.loads((self.run_dir / "checks.json").read_text(encoding="utf-8"))
        self.assertEqual(checks["words"], 24)
        self.assertTrue(checks["over_limit"])
        self.assertEqual(len(checks["term_occurrences"]), 1)
        self.assertIn("OVER", out)

    def test_quotes_found_close_and_not_found(self):
        findings = [
            {"quote": "The quick brown fox jumps over the lazy dog."},   # across a blockquote line break
            {"quote": 'It costs "nothing" to run.'},                      # straight for curly quotes
            {"quote": "The quick brown fox jumped over the lazy dog."},  # near miss
            {"quote": "Widgets are guaranteed to save forty percent."},  # invented
            {"quote": ""},
        ]
        results = {"readers": [{"seat": "reader", "result": {"findings": findings}}], "checker": None}
        (self.run_dir / "results.json").write_text(json.dumps(results), encoding="utf-8")
        run("quotes", "--run-dir", self.run_dir)
        marked = json.loads((self.run_dir / "results.json").read_text(encoding="utf-8"))
        status = [f["quote_check"] for f in marked["readers"][0]["result"]["findings"]]
        self.assertEqual(status, ["found", "found", "close", "not found", "empty"])

    def test_pairs_are_blind_and_unblind_gives_advice(self):
        old = self.run_dir / "text.md"
        new = self.dir / "new.md"
        new.write_text(old.read_text(encoding="utf-8")
                       .replace("A widget is a thing. It costs “nothing” to run.", "A widget is a thing.")
                       + "\nA new closing paragraph.\n", encoding="utf-8")
        run("pairs", "--old", old, "--new", new, "--out", self.run_dir)
        pairs = json.loads((self.run_dir / "pairs.json").read_text(encoding="utf-8"))
        key = json.loads((self.run_dir / "key.json").read_text(encoding="utf-8"))
        self.assertEqual([key[p["id"]]["kind"] for p in pairs], ["reworded", "added"])
        self.assertTrue(all(set(p) <= {"id", "a", "b", "context"} for p in pairs))
        verdicts = [{"id": p["id"], "pick": "B" if key[p["id"]]["new"] == "A" else "A", "why": "plainer",
                     "meaning_differs": False, "meaning_note": ""} for p in pairs]
        (self.run_dir / "verdicts.json").write_text(json.dumps({"verdicts": verdicts}), encoding="utf-8")
        out = run("unblind", "--run-dir", self.run_dir).stdout
        self.assertIn("old wording won: 2", out)
        self.assertEqual(out.count("revert"), 2)

    def test_long_rewritten_paragraphs_are_paired_and_not_split(self):
        long_a = "The state pays for this too. " + "Every bank and payment company keeps its own records, so money is passed along. " * 4
        long_b = "Money kept on many private books is passed along. " + "Every bank and payment company keeps its own records, so money is passed along. " * 3
        other_a = "Cash has always done a quiet job for the currency, and as it fades the guarantee fades with it. " * 3
        other_b = "Banknotes are the only money the public holds that the central bank itself issues, and they are receding. " * 3
        (self.dir / "o.md").write_text(f"Same first paragraph.\n\n{long_a}\n\n{other_a}\n\nSame last paragraph.\n", encoding="utf-8")
        (self.dir / "n.md").write_text(f"Same first paragraph.\n\n{long_b}\n\n{other_b}\n\nSame last paragraph.\n", encoding="utf-8")
        out = self.dir / "cmp2"
        run("pairs", "--old", self.dir / "o.md", "--new", self.dir / "n.md", "--out", out)
        key = json.loads((out / "key.json").read_text(encoding="utf-8"))
        self.assertEqual([entry["kind"] for entry in key.values()], ["reworded", "reworded"])

    def test_reader_prompt_carries_seat_text_and_questions(self):
        path = Path(run("reader-prompt", "--panel", self.panel, "--run-dir", self.run_dir, "--seat", "other").stdout.strip())
        prompt = path.read_text(encoding="utf-8")
        self.assertIn("Your seat: A third.", prompt)
        self.assertIn("Which sentence did you read twice?", prompt)
        self.assertIn("Third paragraph stays the same.", prompt)
        self.assertNotIn("score of", prompt)

    def test_other_model_seat_gets_a_schema_file_and_the_delegator_call(self):
        done = run("reader-prompt", "--panel", self.panel, "--run-dir", self.run_dir, "--seat", "other")
        schema = json.loads((self.run_dir / "reader-schema.json").read_text())
        self.assertEqual(schema["type"], "object")
        self.assertIn("said_back", schema["properties"])
        self.assertIn("--answer-schema", done.stderr)
        self.assertIn("--model gemini-4-carbon --effort xhigh", done.stderr)
        self.assertIn("panel.py answer", done.stderr)
        # A seat on a Claude model runs in the workflow and needs neither.
        quiet = run("reader-prompt", "--panel", self.panel, "--run-dir", self.run_dir, "--seat", "second")
        self.assertEqual(quiet.stderr, "")

    def test_answer_copies_a_complete_delegator_result_and_refuses_an_incomplete_one(self):
        (self.run_dir / "results.json").write_text(json.dumps(
            {"mode": "review", "readers": [{"seat": "reader", "model": "session model", "result": {"said_back": "x"}}],
             "checker": None}))
        out = self.dir / "delegated"
        out.mkdir()
        (out / "metadata.json").write_text(json.dumps({"model_resolved": "gemini-4-carbon-high"}))
        (out / "result.json").write_text(json.dumps({"status": "complete", "complete": True, "review": {"said_back": "y"}}))
        run("answer", "--run-dir", self.run_dir, "--kind", "reader", "--name", "other", "--result", out / "result.json")
        run("answer", "--run-dir", self.run_dir, "--kind", "reader", "--name", "other", "--result", out / "result.json")
        readers = json.loads((self.run_dir / "results.json").read_text())["readers"]
        self.assertEqual([r["seat"] for r in readers], ["reader", "other"])
        self.assertEqual(readers[1]["model"], "gemini-4-carbon-high")
        self.assertEqual(readers[1]["result"], {"said_back": "y"})
        (out / "result.json").write_text(json.dumps({"status": "incomplete", "complete": False, "review": None}))
        refused = run("answer", "--run-dir", self.run_dir, "--kind", "reader", "--name", "other",
                      "--result", out / "result.json", ok=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("do not substitute", refused.stderr)

    def test_answer_schemas_match_the_workflow_script(self):
        import re
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed; the schemas cannot be read out of workflows/panel.js")
        root = SCRIPT.parent.parent
        source = (root / "workflows" / "panel.js").read_text(encoding="utf-8").replace("export const meta", "const meta", 1)
        first = re.search(r"(?m)^if \(A\.mode", source).start()
        source = (source[:first] + "console.log(JSON.stringify({reader: READER_SCHEMA, mark: MARK_SCHEMA})); return;\n"
                  + source[first:])
        stub = ("const args = {mode: 'none'}; const log = () => {}; const phase = () => {};\n"
                "const agent = async () => null; const parallel = async (ts) => Promise.all(ts.map((t) => t()));\n"
                "(async () => {\n" + source + "\n})();\n")
        script = self.dir / "schemas.js"
        script.write_text(stub, encoding="utf-8")
        printed = subprocess.run([node, str(script)], capture_output=True, text=True)
        self.assertEqual(printed.returncode, 0, printed.stderr)
        saved = json.loads((root / "assets" / "answer-schemas.json").read_text(encoding="utf-8"))
        self.assertEqual(json.loads(printed.stdout), saved)


POLISH_PANEL = PANEL.replace('"word_limit": 20}', """"word_limit": 20,
 "polish": {"markers": [{"name": "one"}, {"name": "two", "model": "gemini", "variant": "gemini-4-neon"}],
            "judge": {"model": "opus"}, "style_rules": ["Plain words."], "style_files": ["missing-guide.md"]}}""")

POLISH_TEXT = """## The text

> The system arrives final, at once,
> on one record.

Money moves in layers. The layers cost money, and the layers hide money. Nobody likes the layers.

A grant cannot carry its purpose. It is paid and then it is gone.

The last paragraph is fine as it is.
"""



class PolishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.panel = self.dir / "panel.md"
        self.panel.write_text(POLISH_PANEL, encoding="utf-8")
        self.source = self.dir / "draft.md"
        self.source.write_text(POLISH_TEXT, encoding="utf-8")
        self.run_dir = self.dir / "run"
        run("freeze", "--text", self.source, "--run-dir", self.run_dir, "--from-heading", "## The text")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, value):
        (self.run_dir / name).write_text(json.dumps(value), encoding="utf-8")

    def load(self, name):
        return json.loads((self.run_dir / name).read_text(encoding="utf-8"))

    def test_polish_settings_are_filled_in_and_checked(self):
        polish = json.loads(run("config", "--panel", self.panel).stdout)["polish"]
        self.assertEqual(polish["reader"], "reader")
        self.assertEqual(polish["editor"], {"model": "claude", "effort": "high"})
        self.assertEqual(polish["judge"]["model"], "opus")
        self.assertEqual(polish["style_files"], [])
        self.assertEqual(len(polish["style_files_missing"]), 1)
        self.panel.write_text(POLISH_PANEL.replace('"judge": {"model": "opus"}', '"judge": {"model": "gemini"}'), encoding="utf-8")
        self.assertNotEqual(run("config", "--panel", self.panel, ok=False).returncode, 0)

    def test_style_lists_repeated_phrases(self):
        self.source.write_text("One for one, it converts. It is held one for one.\n\nIt is of the the of. "
                               "People swap it one for one, as they choose, whenever they like, at any bank branch.\n", encoding="utf-8")
        run("freeze", "--text", self.source, "--run-dir", self.run_dir, "--force")
        run("style", "--run-dir", self.run_dir, "--min-repeats", "3", "--long", "10")
        style = self.load("style.json")
        self.assertEqual(style["repeated_phrases"], [{"phrase": "one for one", "times": 3}])
        self.assertTrue(all(row["words"] > 10 for row in style["long_sentences"]))

    def test_marker_prompt_and_mark_args_split_by_model(self):
        out = run("marker-prompt", "--panel", self.panel, "--run-dir", self.run_dir, "--marker", "two")
        prompt = Path(out.stdout.strip()).read_text(encoding="utf-8")
        self.assertIn("Your seat: A reader.", prompt)
        self.assertIn("Nobody likes the layers.", prompt)
        self.assertIn("--model gemini-4-neon --effort high", out.stderr)
        done = run("args", "--panel", self.panel, "--run-dir", self.run_dir, "--mode", "mark")
        args = json.loads(done.stdout)
        self.assertEqual([m["name"] for m in args["markers"]], ["one"])
        self.assertEqual(args["seat"]["name"], "reader")
        self.assertIn("marker two runs on gemini-4-neon", done.stderr)

    def polish_through_edits(self):
        self.write("marks.json", {"markers": [
            {"name": "one", "result": {"marks": [
                {"quote": "arrives final, at once, on one record", "kind": "odd wording", "tripped": "stiff"},
                {"quote": "A grant cannot carry its purpose.", "kind": "odd wording", "tripped": "abstract"},
                {"quote": "this sentence is not in the text", "kind": "read twice", "tripped": "invented"}]}},
            {"name": "two", "result": {"marks": [
                {"quote": "The system arrives final", "kind": "read twice", "tripped": "what is final"}]}}]})
        run("marks", "--run-dir", self.run_dir)
        self.write("edits.json", {"edits": [
            {"quote": "The system arrives final, at once, on one record.", "replacement": "The system settles at once, on one record.", "reason": "stiff", "marks": ["m01"]},
            {"quote": "A grant cannot carry its purpose.", "replacement": "A grant cannot be tied to its purpose.", "reason": "abstract", "marks": ["m02"]},
            {"quote": "Nobody likes the layers.", "replacement": "The layers are unpopular and illegal.", "reason": "variety", "marks": []},
            {"quote": "the layers", "replacement": "the steps", "reason": "repeats", "marks": []},
            {"quote": "A sentence that is not there.", "replacement": "Something.", "reason": "none", "marks": []},
            {"quote": "carry its purpose. It is paid", "replacement": "carry a purpose. It is paid", "reason": "overlap", "marks": []}],
            "left_alone": []})
        return run("edits", "--run-dir", self.run_dir)

    def test_marks_are_checked_and_grouped_by_sentence(self):
        self.polish_through_edits()
        merged = self.load("marks-merged.json")
        self.assertEqual(len(merged["marks"]), 2)
        self.assertEqual(merged["marks"][0]["marked_by"], ["one", "two"])
        self.assertEqual(merged["marks"][0]["sentence"], "The system arrives final, at once, on one record.")
        self.assertEqual(len(merged["dropped"]), 1)

    def test_edits_are_checked_tested_blind_and_applied_only_when_they_win(self):
        self.polish_through_edits()
        checked = {row["id"]: row["status"] for row in self.load("edits-checked.json")}
        self.assertEqual(checked, {"01": "ready", "02": "ready", "03": "ready", "04": "quote occurs more than once",
                                   "05": "quote not found", "06": "overlaps an earlier edit"})
        pairs, key = self.load("pairs.json"), self.load("key.json")
        self.assertEqual([p["id"] for p in pairs], ["01", "02", "03"])
        first = pairs[0]
        new_side = first["a"] if key["01"]["new"] == "A" else first["b"]
        self.assertEqual(new_side, "The system settles at once, on one record.")
        self.assertNotIn("\n", first["a"] + first["b"])
        self.assertNotIn("context", first)
        self.assertEqual(pairs[2]["context"], "The system arrives final, at once, on one record.")
        args = json.loads(run("args", "--panel", self.panel, "--run-dir", self.run_dir, "--mode", "compare").stdout)
        self.assertEqual((args["seat"]["name"], args["seat"]["model"]), ("reader", "opus"))
        self.assertEqual(sorted(args["pairs"][0]), ["a", "b", "id"])
        self.write("verdicts.json", {"verdicts": [
            {"id": "01", "pick": key["01"]["new"], "why": "plainer", "meaning_differs": False, "meaning_note": ""},
            {"id": "02", "pick": "no difference", "why": "same", "meaning_differs": False, "meaning_note": ""},
            {"id": "03", "pick": key["03"]["new"], "why": "livelier", "meaning_differs": True, "meaning_note": "adds a claim of illegality"}]})
        run("unblind", "--run-dir", self.run_dir)
        run("polished", "--run-dir", self.run_dir)
        summary = self.load("polished.json")
        self.assertEqual(summary["kept"], ["01"])
        self.assertEqual(summary["reverted"], ["02"])
        self.assertEqual(summary["held_for_the_owner"][0]["id"], "03")
        polished = (self.run_dir / "polished.md").read_text(encoding="utf-8")
        self.assertIn("The system settles at once, on one record.", polished)
        self.assertIn("A grant cannot carry its purpose.", polished)
        self.assertIn("Nobody likes the layers.", polished)
        self.assertEqual((self.run_dir / "text.md").read_text(encoding="utf-8").count("arrives final"), 1)
        self.assertTrue(polished.startswith("> The system settles at once, on one record.\n"))

    def test_two_winning_edits_in_one_paragraph_are_both_applied(self):
        self.write("edits.json", {"edits": [
            {"quote": "Money moves in layers.", "replacement": "Money moves through layers.", "reason": "", "marks": []},
            {"quote": "Nobody likes the layers.", "replacement": "Nobody likes them.", "reason": "", "marks": []}]})
        run("edits", "--run-dir", self.run_dir)
        key = self.load("key.json")
        self.write("verdicts.json", {"verdicts": [
            {"id": i, "pick": key[i]["new"], "why": "", "meaning_differs": False, "meaning_note": ""} for i in ("01", "02")]})
        run("unblind", "--run-dir", self.run_dir)
        run("polished", "--run-dir", self.run_dir)
        polished = (self.run_dir / "polished.md").read_text(encoding="utf-8")
        self.assertIn("Money moves through layers. The layers cost money, and the layers hide money. Nobody likes them.\n\nA grant cannot carry its purpose.", polished)
        self.assertTrue(polished.rstrip().endswith("The last paragraph is fine as it is."))

    def test_review_args_carry_only_claude_seats(self):
        done = run("args", "--panel", self.panel, "--run-dir", self.run_dir, "--mode", "review")
        args = json.loads(done.stdout)
        self.assertEqual([s["name"] for s in args["seats"]], ["reader", "second"])
        self.assertIn("seat other runs on gemini-4-carbon", done.stderr)


if __name__ == "__main__":
    unittest.main()
