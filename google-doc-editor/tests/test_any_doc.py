#!/usr/bin/env python3
"""Offline tests for doc_text.py, lists.py and any_doc.py.

They need only Python: no Google access and no key. The Doc below is a small hand-made copy of the
Docs API's JSON with a heading, lists, a table, captions, a picture and a link.
"""
import argparse
import copy
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
os.environ['GOOGLE_DOC_EDITOR_HOME'] = str(Path(tempfile.gettempdir()) / 'google-doc-editor-tests-have-no-home')      # never the real key or settings
import any_doc as A
import doc_text as D
import gdoc
import lists as L
import sync_doc as S

BLUE = {'foregroundColor': {'color': {'rgbColor': {'blue': 1}}}}
LEVELS = [{'glyphType': 'DECIMAL', 'glyphFormat': f'%{n}.', 'startNumber': 1} for n in range(3)]


def run(text, **style): return {'textRun': {'content': text, 'textStyle': style}}


def para(*runs, name='NORMAL_TEXT', bullet=None, **ps):
    p = {'paragraphStyle': dict({'namedStyleType': name}, **ps), 'elements': [run(r) if isinstance(r, str) else r for r in runs]}
    last = p['elements'][-1]
    if 'textRun' in last: last['textRun']['content'] += '\n'
    else: p['elements'].append(run('\n'))
    if bullet: p['bullet'] = {'listId': bullet[0], **({'nestingLevel': bullet[1]} if bullet[1] else {})}
    return {'paragraph': p}


def table(rows, header={'backgroundColor': {'color': {'rgbColor': {'red': 0.9}}}}):
    return {'table': {'rows': len(rows), 'columns': len(rows[0]), 'tableStyle': {'tableColumnProperties': [{'widthType': 'EVENLY_DISTRIBUTED'}] * len(rows[0])},
                      'tableRows': [{'tableRowStyle': {}, 'tableCells': [{'tableCellStyle': dict(header) if not n else {}, 'content': [para(c)]} for c in row]} for n, row in enumerate(rows)]}}


def count(e, at):
    """Give a block the positions Google gives it; returns where the next one starts."""
    e['startIndex'] = at
    if 'table' in e:
        at += 1
        for r in e['table']['tableRows']:
            r['startIndex'] = at; at += 1
            for c in r['tableCells']:
                c['startIndex'] = at; at += 1
                for p in c['content']: at = count(p, at)
                c['endIndex'] = at
            r['endIndex'] = at
        at += 1
    elif 'sectionBreak' in e: at += 1
    else:
        for r in e['paragraph']['elements']:
            r['startIndex'] = at; at += S.u16(r['textRun']['content']) if 'textRun' in r else 1; r['endIndex'] = at
    e['endIndex'] = at
    return at


def tab(*blocks, title='English', i='t.0'):
    body = [{'sectionBreak': {'sectionStyle': {}}}, *copy.deepcopy(blocks)]; at = 0
    for e in body: at = count(e, at)
    del body[0]['startIndex']
    return {'tabProperties': {'tabId': i, 'title': title}, 'documentTab': {
        'body': {'content': body}, 'namedStyles': {'styles': [{'namedStyleType': 'NORMAL_TEXT', 'textStyle': {}}]},
        'lists': {k: {'listProperties': {'nestingLevels': copy.deepcopy(LEVELS)}} for k in ('steps', 'more')},
        'inlineObjects': {'kix.pic': {'inlineObjectProperties': {'embeddedObject': {'size': {'width': {'magnitude': 300, 'unit': 'PT'}, 'height': {'magnitude': 200, 'unit': 'PT'}},
                                                                                  'imageProperties': {'contentUri': 'https://example.org/p'}}}}}}}


PICTURE = {'inlineObjectElement': {'inlineObjectId': 'kix.pic', 'textStyle': {}}}
GUIDE = tab(para('Network', name='HEADING_1'),
            para('The ', run('server', bold=True), ' needs ', run('two', **BLUE), ' disks.'),
            para('Open the page.', bullet=('steps', 0)), para('Select Save.', bullet=('steps', 0)),
            para(PICTURE), para('Figure 1. The page.'),
            para('Storage', name='HEADING_1'),
            para('See Figure 2 and ', run('the site', link={'url': 'https://example.org/a_(b)'}), '. 1 | 2'),
            table([['Item', 'Value'], ['Disk', '2 TB'], ['Memory', '64 GB']]),
            para('Figure 2. The disk.'), para('Last words.'))


def edit(change, doc=GUIDE, mark=False, **more):
    """The tab after `change` was made to its text, the way `save` builds it."""
    old = D.Tab(doc); frames, lines = D.units_of(change(old.text()))
    new, told = D.renumber(old.lines, list(lines))
    built = D.Builder(old, mark, more.get('pictures', {}), more.get('others', [])).build(frames, new, lines)
    return D.Tab(built), told


def styles(t, words): return [r['textRun']['textStyle'] for e in t.units for p in D.paragraphs(e) for r in p['paragraph']['elements'] if words in r.get('textRun', {}).get('content', '')]


class Text(unittest.TestCase):
    def test_the_text_says_what_the_doc_says(self):
        text = D.Tab(GUIDE).text()
        for line in ('# Network', 'The **server** needs two disks.', '1. Open the page.', '| Disk | 2 TB |', 'Figure 1. The page.'): self.assertIn(line + '\n', text)
        self.assertIn('[the site](https://example.org/a_\\(b\\))', text)

    def test_text_that_was_not_edited_gives_the_same_doc(self):
        same, told = edit(lambda x: x)
        self.assertEqual(same.doc['body']['content'], D.Tab(GUIDE).doc['body']['content']); self.assertEqual(told, [])

    def test_signs_that_mean_something_in_the_text_survive(self):
        odd = tab(para('* star _ `tick` \\ <mark> [x](y) | 1. # -'), para('1. typed'), para('- typed'), para('# typed'), para('   '), para(''))
        old = D.Tab(odd); self.assertEqual(D.units_of(old.text())[1], old.lines)
        self.assertEqual(edit(lambda x: x, odd)[0].doc['body']['content'], old.doc['body']['content'])

    def test_new_words_look_like_the_words_around_them(self):
        t, _ = edit(lambda x: x.replace('needs two disks', 'needs two large disks'))
        self.assertIn('The **server** needs two large disks.', t.lines)
        self.assertEqual(styles(t, 'server')[0], {'bold': True}); self.assertIn(BLUE, styles(t, 'two'))

    def test_only_new_words_are_highlighted(self):
        t, _ = edit(lambda x: x.replace('Select Save.', 'Select Save twice.'), mark=True)
        self.assertTrue(any('<mark>' in l and 'twice' in l and 'Select' not in l.split('<mark>')[1] for l in t.lines), t.lines)

    def test_a_new_row_looks_like_the_row_before_it(self):
        t, _ = edit(lambda x: x.replace('| Memory |', '| Card | 25 GbE |\n| Memory |'))
        rows = next(e for e in t.units if 'table' in e)['table']['tableRows']
        self.assertEqual([S.cell_text(r['tableCells'][0]).strip() for r in rows], ['Item', 'Disk', 'Card', 'Memory'])
        self.assertEqual(rows[2]['tableCells'][0]['tableCellStyle'].get('backgroundColor'), None)

    def test_a_section_that_moves_is_carried_over_whole(self):
        def swap(x): i, j = x.index('# Network'), x.index('# Storage'); return x[:i] + x[j:] + '\n' + x[i:j]
        t, told = edit(swap, mark=True)
        plain = lambda ls: sorted(l.replace('<mark>', '').replace('</mark>', '').replace('2', '1') for l in ls)      # only figure numbers differ
        self.assertEqual(plain(t.lines), plain(D.Tab(GUIDE).lines))
        self.assertIn(BLUE, styles(t, 'two')); self.assertEqual(sum('<image' in l for l in t.lines), 1)
        self.assertTrue(told and told[0].startswith('Figure counted again: 1→2, 2→1'), told)
        self.assertFalse(any('<mark>' in l for l in t.lines if not l.startswith(('Figure', 'See'))), t.lines)

    def test_references_follow_when_figures_are_counted_again(self):
        t, told = edit(lambda x: x.replace('# Storage', '<image kix.pic 300x200>\n\nFigure 2. Another.\n\n# Storage'))
        self.assertIn('Figure 3. The disk.', t.lines); self.assertTrue(any(l.startswith('See Figure 3 and') for l in t.lines), t.lines)

    def test_a_highlighted_number_is_still_a_number(self):
        old = ['See Figure <mark>2</mark>.', '**Figure <mark>1</mark>. One.**', '<mark>**Figure 2. Two.**</mark>']
        new, told = D.renumber(old, [old[0], '**Figure 9. New.**', *old[1:]])
        self.assertEqual(new, ['See Figure <mark>3</mark>.', '**Figure 1. New.**', '**Figure <mark>2</mark>. One.**', '<mark>**Figure 3. Two.**</mark>'])
        self.assertEqual(len(told), 1)

    def test_references_in_a_copied_passage_follow_its_own_captions(self):
        old = ['Table 1. One.', 'See Table 1.', '<empty>', 'End.']
        new, told = D.renumber(old, [*old[:2], 'Copied.', 'See Table 12 and Table 1.', '<empty>', 'Table 12. Came along.', '<empty>', 'End.'])
        self.assertEqual(new[3:6], ['See Table 2 and Table 1.', '<empty>', 'Table 2. Came along.']); self.assertIn('12→2', told[0])

    def test_captions_from_another_doc_get_the_numbers_of_this_one(self):
        more = tab(para('Users', name='HEADING_1'), para('Look at Figure 8 before you add a user.'), para('Figure 8. The list of all users.'),
                   para('Look at Figure 9 before you remove a user.'), para('Figure \ue907. The list of removed users.'))
        for at in ('# Storage', None):
            text = D.Tab(more).text().replace('<number 1>', '<number 9>')
            t, told = edit(lambda x: x.replace(at, text + '\n' + at) if at else x + '\n' + text, others=[D.Tab(more)])
            a, b = (2, 3) if at else (3, 4)
            for l in (f'Look at Figure {a} before you add a user.', f'Figure {a}. The list of all users.', f'Look at Figure {b} before you remove a user.', f'Figure {b}. The list of removed users.'):
                self.assertIn(l, t.lines)
            self.assertIn('Figure 4. The disk.' if at else 'Figure 2. The disk.', t.lines)

    def test_a_number_that_counts_by_itself_keeps_counting_where_it_can(self):
        auto = tab(para('Figure \ue907. The first of them.'), para('Words.'), para('Figure \ue907. The second of them.'))
        t, _ = edit(lambda x: x.replace('Words.', 'Words.\n\nFigure 7. Typed.'), auto)
        self.assertEqual(t.lines, ['Figure <number 1>. The first of them.', 'Words.', 'Figure 2. Typed.', 'Figure 3. The second of them.'])

    def test_captions_nobody_counted_stay_as_typed(self):
        self.assertEqual(D.renumber(['Text.'], ['Text.', 'Table 4. New.']), (['Text.', 'Table 4. New.'], ['Table 4: numbers left as they are typed']))
        gaps = ['Table 2. Two.', 'Table 5. Five.']
        self.assertEqual(D.renumber(gaps, gaps[::-1]), (gaps[::-1], []))

    def test_numbers_that_count_by_themselves_are_shown_and_can_be_typed(self):
        auto = tab(para('Table \ue907. One.'), para('Figure \ue907. A.'), para('Figure \ue907. B.'))
        self.assertEqual(D.Tab(auto).lines, ['Table <number 1>. One.', 'Figure <number 1>. A.', 'Figure <number 2>. B.'])
        self.assertEqual(D.Tab(D.typed_numbers(auto)).lines, ['Table 1. One.', 'Figure 1. A.', 'Figure 2. B.'])

    def test_what_text_cannot_show_must_not_be_invented(self):
        with self.assertRaises(S.Problem): edit(lambda x: x + '\n<object equation 1234>\n')


class Lists(unittest.TestCase):
    def test_numbers_as_the_reader_sees_them(self):
        ps = [para('a', bullet=('steps', 0)), para('b', bullet=('steps', 1)), para('words'), para('c', bullet=('steps', 1)), para('d', bullet=('steps', 0)), para('e', bullet=('more', 0))]
        shown = L.numbers(GUIDE['documentTab']['lists'], ps)
        self.assertEqual([n and n[-1] for n in shown], [1, 1, None, 2, 2, 1])

    def test_a_new_step_joins_the_list(self):
        t, _ = edit(lambda x: x.replace('1. Select Save.', '1. Check the value.\n1. Select Save.'))
        ids = [L.bullet(e)['listId'] for e in t.units if 'paragraph' in e and L.bullet(e)]
        self.assertEqual(ids, ['steps'] * 3)

    def test_contents_titles_carry_the_number_the_heading_shows(self):
        doc = tab(para('One', name='HEADING_1', bullet=('steps', 0), headingId='h.1'), para('Two', name='HEADING_1', bullet=('steps', 0), headingId='h.2'))
        self.assertEqual([x[2] for x in S.titles_of(doc)], ['1. One', '2. Two'])


class Pages(unittest.TestCase):
    def test_page_numbers_come_from_what_the_pages_print(self):
        self.assertEqual(S.page_offset({}, [['Cover'], ['x', 'Name | 1'], ['y', 'Name | 2'], ['z', 'Name | 3']]), -1)

    def test_equal_cell_settings_in_two_spellings(self):
        self.assertEqual(S.cell_look({'tableCellStyle': {'backgroundColor': {}, 'contentAlignment': 'TOP'}}), S.cell_look({'tableCellStyle': {}}))


class Docs(unittest.TestCase):
    INSIDE, OUTSIDE = ({'id': c * 30, 'name': n, 'path': p, 'parents': ['x']} for c, n, p in (
        ('a', 'ACME User Guide (internal draft)', ['[Internal] Work', 'Stage 1']), ('b', 'User Guide v0.1.1', ['[External] Work', 'Documents'])))

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.addCleanup(self.dir.cleanup)
        for name, value in (('WORK', Path(self.dir.name) / 'docs'), ('RUNS', Path(self.dir.name) / 'runs'), ('tab_ids', lambda s, i: ['t.0']), ('SET', dict(gdoc.SETTINGS, ignoreInTitles=['ACME']))):
            p = unittest.mock.patch.object(A, name, value); p.start(); self.addCleanup(p.stop)
        self.docs = {f['id']: f for f in (self.INSIDE, self.OUTSIDE)}

    def test_words_of_the_title_find_the_original(self):
        self.assertEqual(A.find(None, self.docs, 'user guide')['id'], 'a' * 30)
        self.assertEqual(A.find(None, self.docs, f'https://docs.google.com/document/d/{"b" * 30}/edit')['id'], 'b' * 30)

    def test_two_docs_that_match_are_never_guessed(self):
        self.docs['c' * 30] = dict(self.INSIDE, id='c' * 30, name='Other User Guide')
        with self.assertRaises(S.Problem): A.find(None, self.docs, 'guide')

    def test_the_shared_copy_is_found_by_title_and_tabs(self):
        self.assertEqual(A.twin(None, self.docs, self.INSIDE)['id'], 'b' * 30)
        with unittest.mock.patch.object(A, 'tab_ids', lambda s, i: [i]):
            (A.WORK / 'pairs.json').unlink(); self.assertIsNone(A.twin(None, self.docs, self.INSIDE))

    def share(self, first, second, here, there, **flags):
        """`share FIRST --to SECOND`, stopped where the edits would go out."""
        docs = {i * 30: {'id': i * 30, 'name': n, 'path': [], 'parents': ['x']} for i, n in (('d', 'Notes'), ('e', 'Notes for others'))}
        docs.update(self.docs); texts = {first['id'] if isinstance(first, dict) else first * 30: here, second * 30: there}; sent = []
        with unittest.mock.patch.multiple(A, start=lambda args: (None, docs, docs[first * 30]), read=lambda s, i: {'tabs': [texts[i]]}, run=lambda cfg, *a: sent.append(cfg['doc']) or True):
            A.share(argparse.Namespace(**dict(dict(doc='', to=second * 30, new_version=None, archive_copy=None, overwrite=False), **flags)))
        return sent

    def test_without_folders_the_pair_is_named_once(self):
        self.assertEqual(self.share('d', 'e', GUIDE, GUIDE), ['e' * 30])
        self.assertEqual(A.pairs(), {'d' * 30: 'e' * 30})
        self.assertEqual([A.side({'id': i * 30, 'path': []}) for i in 'dex'], ['original', 'shared', None])
        with self.assertRaisesRegex(S.Problem, 'name the original first'): self.share('e', 'd', GUIDE, GUIDE)

    def test_a_wrong_link_does_not_replace_another_document(self):
        other = tab(para('Minutes', name='HEADING_1'), para('Nobody came.'), para('Lunch was good.'))
        with self.assertRaisesRegex(S.Problem, 'hardly any text in common'): self.share('d', 'e', GUIDE, other)
        self.assertEqual(A.pairs(), {}); self.assertEqual(self.share('d', 'e', GUIDE, other, overwrite=True), ['e' * 30])

    def test_a_doc_with_another_way_is_refused(self):
        with unittest.mock.patch.dict(A.SET, {'keepOut': {'e' * 30: 'use "make guide"'}}):
            with self.assertRaisesRegex(S.Problem, 'make guide'): self.share('d', 'e', GUIDE, GUIDE)

    def test_the_exact_title_wins_over_longer_ones(self):
        self.docs['c' * 30] = dict(self.INSIDE, id='c' * 30, name='Panel User Guide (internal draft)')
        self.assertEqual(A.find(None, self.docs, 'ACME User Guide (internal draft)')['id'], 'a' * 30)

    def test_a_new_picture_needs_its_doc(self):
        with self.assertRaisesRegex(S.Problem, 'pictureDoc'): A.new_pictures(None, ['<image /tmp/x.png>'], {})

    def test_edits_of_two_people_are_both_kept_or_shown(self):
        base = '\n\n'.join(['one', 'two', 'three', 'four']) + '\n'
        both, met = A.merge(base, base.replace('one', 'ONE'), base.replace('four', 'FOUR'))
        self.assertFalse(met); self.assertEqual(both, base.replace('one', 'ONE').replace('four', 'FOUR'))
        both, met = A.merge(base, base.replace('two', 'mine'), base.replace('two', 'theirs'))
        self.assertTrue(met); self.assertIn('mine', both); self.assertIn('theirs', both)

    def test_the_archive_copy_is_compared_with_the_doc_before_a_stopped_run(self):
        folder = Path(self.dir.name) / 'runs' / 'D'; folder.mkdir(parents=True)
        self.assertEqual(A.before('D', {'now': 1}), {'now': 1})
        (folder / 'pre.json').write_text(json.dumps({'content': {'old': 1}})); (folder / 'unfinished.json').write_text(json.dumps({'pre': str(folder / 'pre.json')}))
        self.assertEqual(A.before('D', {'now': 1}), {'old': 1})


if __name__ == '__main__':
    unittest.main()
