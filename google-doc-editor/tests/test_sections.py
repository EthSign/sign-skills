#!/usr/bin/env python3
"""Offline tests for sections.py. Python only."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import sections as M

A = """# Guide

## 1. First {#first}

One, with `# no heading`.

```bash
# not a heading
run --it
```

### 1.1 Below {#below}

| Item | Count |
| --- | --- |
| Disks | 4 |

![Sites](../assets/sites.svg)

## 2. Second {#second}

- A point
- Another <mark>point</mark>
"""


class Move(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); r = Path(d.name).resolve()
        for x in ('a/en', 'a/assets', 'b/en'): (r / x).mkdir(parents=True)
        (r / 'a/assets/sites.svg').write_text('x')
        self.a, self.b = r / 'a/en/a.md', r / 'b/en/b.md'
        self.a.write_bytes(A.encode()); self.b.write_bytes(b'# Other\r\n\r\n## 1. There {#there}\r\n\r\nText.\r\n')

    def test_a_section_comes_whole_with_what_is_below_it(self):
        files, notes = M.transfer(self.a, '#first', self.b, after='#there', move=True)
        there = files[self.b].replace('\r\n', '\n')
        self.assertIn(A[A.index('## 1.'):A.index('![')], there)
        self.assertIn('![Sites](../../a/assets/sites.svg)', there)                       # the link still finds its picture
        self.assertNotIn('\n', files[self.b].replace('\r\n', ''))                          # the file keeps its own line ends
        self.assertEqual(files[self.a], A[:A.index('## 1.')] + A[A.index('## 2.'):])

    def test_order_changes_within_a_file(self):
        files, _ = M.transfer(self.a, '#second', self.a, before='#first', move=True)
        i = A.index('## 1.'); j = A.index('## 2.')
        self.assertEqual(files[self.a], A[:i] + A[j:] + '\n' + A[i:j].rstrip('\n') + '\n')
        with self.assertRaises(M.Problem): M.transfer(self.a, '#first', self.a, before='#below', move=True)

    def test_a_copy_leaves_the_original(self):
        files, _ = M.transfer(self.a, '#second', self.b, before='#there')
        self.assertEqual(list(files), [self.b]); self.assertIn('- Another <mark>point</mark>', files[self.b])

    def test_a_section_takes_the_level_of_its_neighbour(self):
        files, notes = M.transfer(self.a, '#second', self.a, after='#below', move=True)
        self.assertIn('### 2. Second {#second}', files[self.a]); self.assertIn('# not a heading', files[self.a])
        self.assertTrue(any('+1' in n for n in notes))

    def test_a_heading_that_starts_a_page_is_a_heading(self):
        text = '# One\n\nA.\n\n<new page> # Two\n\nB.\n\n# Three\n'
        self.a.write_bytes(text.encode())
        self.assertEqual([h[2] for h in M.headings(M.lines_of(text))], ['One', 'Two', 'Three'])
        files, _ = M.transfer(self.a, 'One', self.a, after='Two', move=True)
        self.assertEqual(files[self.a], '<new page> # Two\n\nB.\n\n# One\n\nA.\n\n# Three\n')

    def test_unclear_names_are_refused(self):
        with self.assertRaises(M.Problem): M.transfer(self.a, '#nowhere', self.b, after='#there')
        with self.assertRaises(M.Problem): M.transfer(self.a, '1.', self.a, after='#second', move=True)


class Lost(unittest.TestCase):
    def gone(self, new, old=A): return M.compare(M.pieces(old), M.pieces(new))

    def test_moving_and_renumbering_loses_nothing(self):
        i, j = A.index('## 1.'), A.index('## 2.')
        self.assertEqual(self.gone(A[:i] + A[j:].replace('2. Second', '1. Second') + '\n' + A[i:j].replace('1. First', '2. First'))[1:], ([], []))
        self.assertEqual(self.gone('Table 5. Lines.\n', 'Table 34. Lines.\n')[1:], ([], []))

    def test_a_row_a_code_line_and_a_picture_are_missed(self):
        new = A.replace('| Disks | 4 |\n', '').replace('run --it\n', '').replace('![Sites](../assets/sites.svg)\n', '')
        self.assertEqual(self.gone(new)[2], ['run --it', 'Disks | 4', '![Sites](sites.svg)'])

    def test_a_word_that_went_is_named(self):
        same, changed, gone = self.gone('Two fans and redundant power supplies.', 'Two fans, two cables and redundant power supplies.')
        self.assertEqual((changed[0][2], gone), (['two cables'], []))

    def test_the_same_line_twice_counts_twice(self):
        self.assertEqual(self.gone('Yes.\n', 'Yes.\n\nYes.\n')[2], ['Yes.'])

    def test_a_split_paragraph_is_not_lost(self):
        old = 'The array stays on until both copies are equal and the Supplier has checked them twice. Then it goes.'
        self.assertEqual(self.gone(old.replace('twice. ', 'twice.\n\n'), old)[2], [])


if __name__ == '__main__':
    unittest.main()
