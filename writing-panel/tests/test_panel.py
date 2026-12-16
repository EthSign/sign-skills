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

    def test_reader_prompt_carries_seat_text_and_questions(self):
        path = Path(run("reader-prompt", "--panel", self.panel, "--run-dir", self.run_dir, "--seat", "other").stdout.strip())
        prompt = path.read_text(encoding="utf-8")
        self.assertIn("Your seat: A third.", prompt)
        self.assertIn("Which sentence did you read twice?", prompt)
        self.assertIn("Third paragraph stays the same.", prompt)
        self.assertNotIn("score of", prompt)


if __name__ == "__main__":
    unittest.main()
