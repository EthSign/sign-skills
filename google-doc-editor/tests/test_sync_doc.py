#!/usr/bin/env python3
"""Offline tests for sync_doc.py. They need only Python: no Google access and no key.

Documents here are small hand-made copies of the Docs API's JSON, with paragraphs only. The text
requests a plan produces are applied by a small stand-in for the API, and the result is compared.
Tables, contents lists and page checks need a live Doc (see "Verified" in CHANGELOG.md), and so does
comparing two pictures: here a picture is a letter, and only the bookkeeping is tested.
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
import sync_doc as S

YELLOW = {'backgroundColor': {'color': {'rgbColor': {'red': 1, 'green': 1}}}}


def doc(paras, tab='t.0'):
    """paras: text, or (text, paragraph style, text style), or '<break>' for a section break."""
    content, i = [{'endIndex': 1, 'sectionBreak': {}}], 1
    for p in paras:
        if p == '<break>':
            content.append({'startIndex': i, 'endIndex': i + 1, 'sectionBreak': {}}); i += 1
            continue
        text, ps, ts = (p, {}, {}) if isinstance(p, str) else p
        n = S.u16(text) + 1
        style = dict({'namedStyleType': 'HEADING_1' if text[:1].isdigit() else 'NORMAL_TEXT'}, **ps)
        content.append({'startIndex': i, 'endIndex': i + n, 'paragraph': {'paragraphStyle': style, 'elements': [
            {'startIndex': i, 'endIndex': i + n, 'textRun': {'content': text + '\n', 'textStyle': dict(ts)}}]}})
        i += n
    return {'revisionId': 'r', 'tabs': [{'tabProperties': {'tabId': tab, 'title': 'Tab'},
            'documentTab': {'body': {'content': content}, 'namedStyles': {'styles': []}}}]}


def texts(d):
    return [S.ptext(e)[:-1] for e in d['tabs'][0]['documentTab']['body']['content'] if 'paragraph' in e]


def apply_text(d, reqs):
    """Apply insertText and deleteContentRange the way the API does, in order; rebuild the paragraphs."""
    body = d['tabs'][0]['documentTab']['body']['content']
    s = '\x00' + ''.join(S.ptext(e) for e in body if 'paragraph' in e)   # index 0 is the first section break
    for q in reqs:
        if 'insertText' in q:
            i = q['insertText']['location']['index']; s = s[:i] + q['insertText']['text'] + s[i:]
        elif 'deleteContentRange' in q:
            r = q['deleteContentRange']['range']; s = s[:r['startIndex']] + s[r['endIndex']:]
        elif not any(k in q for k in ('updateParagraphStyle', 'updateTextStyle')):
            raise AssertionError('the stand-in does not know ' + next(iter(q)))
    assert s.endswith('\n'), 'the last newline of a tab cannot be deleted'
    return doc(s[1:-1].split('\n'))


def sync_text(live, scratch, cfg):
    """Run the text phase the way Job.run does: plan, apply, read, up to twice."""
    for _ in (1, 2):
        sec = S.Section(cfg, live, scratch, 'light', None)
        reqs = sec.plan_text()
        if not reqs: break
        live = apply_text(live, reqs)
    return live, S.Section(cfg, live, scratch, 'light', None)


BASE = ['Part 1. Guide', '1. First', 'One a.', 'One b.', '2. Second', 'Two a.', 'Two b.', '3. Third', 'Three a.']


class Blocks(unittest.TestCase):
    def test_section_break_and_its_paragraph_are_left_out(self):
        d = doc(['1. First', 'Text.', '', '<break>', 'Wide page.'])
        got = [S.ptext(e) for e in S.units(d['tabs'][0]['documentTab']['body']['content'])]
        self.assertEqual(got, ['1. First\n', 'Text.\n', 'Wide page.\n'])

    def test_a_heading_wins_over_text_with_the_same_start(self):
        els = S.units(doc(['See 2. Second for more.', '2. Second mention in text', '2. Second'])['tabs'][0]['documentTab']['body']['content'])
        els[1]['paragraph']['paragraphStyle']['namedStyleType'] = 'NORMAL_TEXT'
        self.assertEqual(S.find_unit(els, '2. Second', 0, 'x'), 2)

    def test_a_path_finds_the_heading_inside_its_part(self):
        els = S.units(doc(['Part 1. A', '1. First', 'Part 2. B', '1. First'])['tabs'][0]['documentTab']['body']['content'])
        self.assertEqual(S.find_unit(els, ['Part 2. ', '1. First'], 0, 'x'), 3)
        with self.assertRaises(S.Problem):
            S.find_unit(els, ['Part 3. ', '1. First'], 0, 'x')


class TextPhase(unittest.TestCase):
    def test_equal_parts_need_nothing(self):
        sec = S.Section({'tab': 't.0', 'liveFrom': '1. First', 'liveTo': '2. Second', 'scratchFrom': '1. First', 'scratchTo': '2. Second'},
                        doc(BASE), doc(BASE), 'light', None)
        self.assertEqual(sec.changes(), [])
        self.assertEqual(sec.plan_text(), [])

    def test_a_part_in_the_middle_of_a_tab(self):
        new = ['Part 1. Guide', '1. First', 'One a.', 'One b.', '2. Second', 'Two a, reworded.', 'Added.', '3. Third', 'Three a.']
        cfg = {'tab': 't.0', 'liveFrom': '2. Second', 'liveTo': '3. Third', 'scratchFrom': '2. Second', 'scratchTo': '3. Third'}
        plan = S.Section(cfg, doc(BASE), doc(new), 'light', None)
        self.assertEqual(sorted(t for t, _ in plan.changes()), ['add', 'edit', 'remove'])
        live, sec = sync_text(doc(BASE), doc(new), cfg)
        self.assertTrue(sec.text_equal())
        self.assertEqual(texts(live), new)

    def test_only_the_named_part_changes(self):
        # the scratch differs in chapters 1 and 3 too; the job names chapter 2 only
        new = ['Part 1. Guide', '1. First', 'CHANGED.', '2. Second', 'Two a.', 'Two c.', '3. Third', 'CHANGED.']
        cfg = {'tab': 't.0', 'liveFrom': '2. Second', 'liveTo': '3. Third', 'scratchFrom': '2. Second', 'scratchTo': '3. Third'}
        live, _ = sync_text(doc(BASE), doc(new), cfg)
        self.assertEqual(texts(live), ['Part 1. Guide', '1. First', 'One a.', 'One b.', '2. Second', 'Two a.', 'Two c.', '3. Third', 'Three a.'])

    def test_a_part_that_runs_to_the_end_of_the_tab(self):
        new = BASE[:-1] + ['Three a.', 'A new last line.']
        cfg = {'tab': 't.0', 'liveFrom': '3. Third', 'scratchFrom': '3. Third'}
        live, sec = sync_text(doc(BASE), doc(new), cfg)
        self.assertTrue(sec.text_equal())
        self.assertEqual(texts(live), new)

    def test_the_last_paragraphs_of_a_tab_can_go(self):
        cfg = {'tab': 't.0', 'liveFrom': '2. Second', 'scratchFrom': '2. Second'}
        new = BASE[:6]
        live, sec = sync_text(doc(BASE), doc(new), cfg)
        self.assertTrue(sec.text_equal())
        self.assertEqual(texts(live), new)

    def test_two_parts_of_one_tab_do_not_overlap(self):
        new = ['Part 1. Guide', '1. First', 'One a, reworded.', '2. Second', 'Two a.', 'Two b.', '3. Third', 'Three a.', 'Three b.']
        live = doc(BASE)
        # bottom-up, as Job.sections orders them
        for a, b in (('3. Third', None), ('1. First', '2. Second')):
            cfg = {'tab': 't.0', 'liveFrom': a, 'scratchFrom': a, **({'liveTo': b, 'scratchTo': b} if b else {})}
            live, _ = sync_text(live, doc(new), cfg)
        self.assertEqual(texts(live), new)


class StylePhase(unittest.TestCase):
    CFG = {'tab': 't.0', 'liveFrom': '1. First', 'scratchFrom': '1. First'}

    def fields(self, reqs, kind, text, live):
        body = live['tabs'][0]['documentTab']['body']['content']
        e = next(x for x in body if 'paragraph' in x and S.ptext(x).startswith(text))
        return [q[kind]['fields'] for q in reqs if kind in q and q[kind]['range']['startIndex'] == e['startIndex']]

    def test_a_hand_set_page_break_stays_on_a_renumbered_caption(self):
        pre = doc(['1. First', ('Table 2. Lines.', {'pageBreakBefore': True}, {}), 'After.'])
        live = doc(['1. First', ('Table 3. Lines.', {'pageBreakBefore': True}, {}), 'After.'])
        scratch = doc(['1. First', 'Table 3. Lines.', 'After.'])
        reqs, diffs = S.Section(self.CFG, live, scratch, 'light', pre).plan_style()
        self.assertFalse(any('pageBreakBefore' in f for f in self.fields(reqs, 'updateParagraphStyle', 'Table 3.', live)))
        self.assertNotIn('paragraph.pageBreakBefore', diffs)

    def test_unchanged_text_gets_its_earlier_formatting_back(self):
        # "After." was bold before the run; the scratch has it plain. It did not change, so bold stays.
        pre = doc(['1. First', 'Old.', ('After.', {}, {'bold': True})])
        live = doc(['1. First', 'New.', ('After.', {}, {'bold': True})])
        scratch = doc(['1. First', 'New.', 'After.'])
        reqs, _ = S.Section(self.CFG, live, scratch, 'light', pre).plan_style()
        self.assertEqual(self.fields(reqs, 'updateTextStyle', 'After.', live), [])

    def test_a_mark_in_the_source_becomes_the_job_colour(self):
        pre = doc(['1. First', 'Old.'])
        live = doc(['1. First', 'New.'])
        scratch = doc(['1. First', ('New.', {}, YELLOW)])
        reqs, _ = S.Section(self.CFG, live, scratch, 'light', pre).plan_style()
        colours = [q['updateTextStyle']['textStyle']['backgroundColor']['color']['rgbColor'] for q in reqs
                   if 'updateTextStyle' in q and 'backgroundColor' in q['updateTextStyle']['textStyle']]
        self.assertTrue(colours)
        self.assertTrue(all(c == S.HIGHLIGHT['light'] for c in colours))


# ---------------------------------------------------------------- whole runs against a stand-in for Google

class Reply:
    def __init__(self, status, body): self.status_code, self.body, self.ok = status, body, status < 400
    headers = {'content-type': 'application/json'}
    text = property(lambda self: json.dumps(self.body))
    def json(self): return copy.deepcopy(self.body)


class Google:
    """One Doc with paragraphs, its revision, comments and folders."""

    def __init__(self, paras):
        self.doc, self.rev, self.posts, self.reads, self.fail_at, self.meddle = doc(paras), 1, 0, 0, None, None
        self.folder = '[Internal] Documents'

    def edit(self, paras): self.doc = doc(paras); self.rev += 1        # somebody else edits the Doc

    def request(self, method, url, timeout=None, json=None, params=None, **_):
        if 'batchUpdate' in url:
            self.posts += 1
            if self.meddle: self.edit(self.meddle); self.meddle = None
            if self.fail_at and self.posts >= self.fail_at: return Reply(503, {'error': {'message': 'busy'}})
            if json['writeControl']['requiredRevisionId'] != f'r{self.rev}':
                return Reply(400, {'error': {'message': 'The required revision ID does not match the latest revision.'}})
            self.doc = apply_text(self.doc, json['requests']); self.rev += 1
            return Reply(200, {'writeControl': {'requiredRevisionId': f'r{self.rev}'}})
        if '/comments' in url: return Reply(200, {'comments': []})
        if '/drive/' in url: return Reply(200, {'name': self.folder})
        if (params or {}).get('fields') == 'revisionId': return Reply(200, {'revisionId': f'r{self.rev}'})
        self.reads += 1
        return Reply(200, dict(copy.deepcopy(self.doc), revisionId=f'r{self.rev}'))

    def get(self, url, **kw): return self.request('GET', url, **kw)


class WholeRun(unittest.TestCase):
    NEW = ['Part 1. Guide', '1. First', 'One a, reworded.', '2. Second', 'Two a.', 'A new one.', '3. Third', 'Three a.']

    def setUp(self):
        self.g, self.dir = Google(BASE), tempfile.TemporaryDirectory()
        for name, new in (('session', lambda write=True: self.g), ('call', lambda s, m, url, **kw: s.request(m, url, **kw))):
            p = unittest.mock.patch.object(S.gdoc, name, new); p.start(); self.addCleanup(p.stop)
        p = unittest.mock.patch.object(S.time, 'sleep', lambda s: None); p.start(); self.addCleanup(p.stop)
        self.addCleanup(self.dir.cleanup)

    def run_it(self, new, cmd='apply', cfg={}, **flags):
        args = argparse.Namespace(**dict(dict(cmd=cmd, all=False, no_pages=True, pre=None, work=self.dir.name, shared=False, careful=False, overwrite=False), **flags))
        job = dict({'doc': 'D', 'sections': [{'tab': 't.0', 'scratch': 'new'}], 'built': {'new': doc(new)}, 'pictures': False}, **cfg)
        ok, lines = S.run_job(job, args)
        return ok, '\n'.join(lines)

    def test_text_goes_in_with_one_edit(self):
        ok, said = self.run_it(self.NEW)
        self.assertTrue(ok, said)
        self.assertEqual((texts(self.g.doc), self.g.posts, self.g.reads), (self.NEW, 1, 2))

    def test_the_careful_way_ends_the_same(self):
        ok, said = self.run_it(self.NEW, careful=True)
        self.assertTrue(ok, said)
        self.assertEqual(texts(self.g.doc), self.NEW)

    def test_a_run_that_stopped_is_finished_by_the_next(self):
        with unittest.mock.patch.object(S.gdoc, 'batches', lambda reqs, size: [[q] for q in reqs]):
            self.g.fail_at = 3
            ok, said = self.run_it(self.NEW)
            self.assertFalse(ok); self.assertIn('Run the same command again', said)
            self.assertNotEqual(texts(self.g.doc), BASE)
            pre = json.loads((Path(self.dir.name) / 'D' / 'unfinished.json').read_text())['pre']
            self.g.fail_at = None
            ok, said = self.run_it(self.NEW)
        self.assertTrue(ok, said); self.assertIn('this one finishes it', said)
        self.assertEqual(texts(self.g.doc), self.NEW)
        self.assertEqual(texts(json.loads(Path(pre).read_text())['content']), BASE)     # the read from before both runs is still there
        self.assertFalse((Path(self.dir.name) / 'D' / 'unfinished.json').exists())

    def test_an_edit_during_the_run_stops_it(self):
        self.g.meddle = BASE + ['Typed by somebody.']
        ok, said = self.run_it(self.NEW)
        self.assertFalse(ok); self.assertIn('somebody edited the Doc during this run', said)
        self.assertEqual(texts(self.g.doc), BASE + ['Typed by somebody.'])

    def test_a_kept_read_is_used_until_the_doc_changes(self):
        cfg = {'baseline': True, 'reuseRead': True}
        self.run_it(BASE, 'plan', cfg); self.assertEqual(self.g.reads, 1)
        ok, said = self.run_it(self.NEW, cfg=cfg)
        self.assertTrue(ok, said); self.assertEqual(self.g.reads, 2)           # only the one that checks the result

    def test_an_edit_by_somebody_since_the_last_run_stops_it(self):
        cfg = {'baseline': True, 'reuseRead': True}
        self.run_it(BASE, 'plan', cfg)
        theirs = [('Two a, corrected by hand.' if x == 'Two a.' else x) for x in BASE]
        self.g.edit(theirs)
        for cmd in ('plan', 'apply', 'apply'):       # a preview in between must not make their edit the new baseline
            _, said = self.run_it(self.NEW, cmd, cfg)
            self.assertIn('EDITED BY SOMEBODY since the last run', said); self.assertIn('corrected by hand', said)
        self.assertEqual(texts(self.g.doc), theirs)
        ok, said = self.run_it(self.NEW, cfg=cfg, overwrite=True)
        self.assertTrue(ok, said); self.assertEqual(texts(self.g.doc), self.NEW)

    def test_the_first_run_is_a_preview(self):
        ok, said = self.run_it(self.NEW, cfg={'baseline': True})
        self.assertFalse(ok); self.assertIn('run the preview first', said); self.assertEqual(self.g.posts, 0)

    def test_a_waiting_suggestion_stops_the_run(self):
        for e in self.g.doc['tabs'][0]['documentTab']['body']['content']:
            if 'paragraph' in e and S.ptext(e) == 'One a.\n': e['paragraph']['elements'][0]['textRun']['suggestedInsertionIds'] = ['x']
        ok, said = self.run_it(self.NEW)
        self.assertFalse(ok); self.assertIn('SUGGESTION WAITING', said); self.assertEqual(self.g.posts, 0)

    def test_a_shared_copy_needs_the_go_ahead(self):
        self.g.folder = '[External] Documents'
        ok, said = self.run_it(self.NEW)
        self.assertFalse(ok); self.assertIn('--shared', said); self.assertEqual(self.g.posts, 0)
        self.assertTrue(self.run_it(self.NEW, shared=True)[0])

    def test_pages_that_were_not_checked_are_not_ok(self):
        with unittest.mock.patch.object(S.shutil, 'which', lambda x: x), unittest.mock.patch.object(S.Job, 'pdfs', lambda self, tabs, rev: {t: None for t in tabs}):
            ok, said = self.run_it(self.NEW, no_pages=False)
        self.assertFalse(ok); self.assertIn('PAGES NOT CHECKED', said)


def with_picture(d, name, link):
    """The Doc with two more paragraphs at the end of its first tab: a picture under this ID, and a line below it."""
    t = d['tabs'][0]['documentTab']; i = t['body']['content'][-1]['endIndex']; para = lambda a, b, els: {'startIndex': a, 'endIndex': b, 'paragraph': {'paragraphStyle': {'namedStyleType': 'NORMAL_TEXT'}, 'elements': els}}
    t['body']['content'] += [para(i, i + 2, [{'startIndex': i, 'endIndex': i + 1, 'inlineObjectElement': {'inlineObjectId': name, 'textStyle': {}}},
                                             {'startIndex': i + 1, 'endIndex': i + 2, 'textRun': {'content': '\n', 'textStyle': {}}}]),
                             para(i + 2, i + 9, [{'startIndex': i + 2, 'endIndex': i + 9, 'textRun': {'content': 'Below.\n', 'textStyle': {}}}])]
    t.setdefault('inlineObjects', {})[name] = {'inlineObjectProperties': {'embeddedObject': {'imageProperties': {'contentUri': link}, 'size': {}}}}
    return d


class PicturesOfTwoTabs(unittest.TestCase):
    """A tab made with "Duplicate" in the Docs page has the picture IDs of its source tab, and the two tabs show
    different pictures: screenshots in two languages. What a link shows is a letter here; no picture is read."""
    SHOWS = {'live/en': 'A', 'scratch/en.png': 'A', 'live/ru': 'B', 'scratch/ru.png': 'B'}

    def setUp(self):
        self.g, self.dir, self.fetched = Google([]), tempfile.TemporaryDirectory(), []
        en, ru = (with_picture(doc(['1. Screen', 'Text.'], t), 'kix.1', f'live/{l}') for l, t in (('en', 't.en'), ('ru', 't.ru')))
        self.g.doc = dict(en, tabs=en['tabs'] + ru['tabs'])
        self.built = {l: with_picture(doc(['1. Screen', 'Text.']), f'{l}.png', f'scratch/{l}.png') for l in ('en', 'ru')}
        for where, name, new in ((S.gdoc, 'session', lambda write=True: self.g), (S.gdoc, 'call', lambda s, m, url, **kw: s.request(m, url, **kw)),
                                 (S, 'picture', lambda link: self.fetched.append(link) or ((4, 3), self.SHOWS[link])), (S, 'pictures_differ', lambda a, b: a != b)):
            p = unittest.mock.patch.object(where, name, new); p.start(); self.addCleanup(p.stop)
        p = unittest.mock.patch.dict(sys.modules, {'PIL': unittest.mock.Mock()}); p.start(); self.addCleanup(p.stop)
        self.addCleanup(self.dir.cleanup)

    def preview(self, known):
        """One preview; the memory comes back the way a caller keeps it between runs, as JSON."""
        args = argparse.Namespace(cmd='plan', all=False, no_pages=True, pre=None, work=self.dir.name, shared=False, careful=False, overwrite=False)
        job = {'doc': 'D', 'sections': [{'tab': 't.en', 'scratch': 'en'}, {'tab': 't.ru', 'scratch': 'ru'}], 'built': copy.deepcopy(self.built), 'knownPictures': known}
        ok, lines = S.run_job(job, args)
        return ok, '\n'.join(lines), json.loads(json.dumps(job['knownPictures']))

    def test_the_same_ids_in_two_tabs_are_two_pictures(self):
        ok, said, known = self.preview({})
        self.assertTrue(ok, said); self.assertIn('Nothing to do.', said); self.assertEqual(len(self.fetched), 4)       # compared by what they show, once
        for _ in range(2):
            self.fetched.clear()
            ok, said, known = self.preview(known)
            self.assertTrue(ok, said); self.assertIn('Nothing to do.', said); self.assertNotIn('changed', said)
            self.assertEqual(self.fetched, [])                                                                         # both are known now
        self.assertEqual(known, {'t.en/kix.1': 'en.png', 't.ru/kix.1': 'ru.png'})

    def test_a_picture_that_changed_in_one_tab_is_found_there_only(self):
        _, _, known = self.preview({})
        self.built['ru'] = with_picture(doc(['1. Screen', 'Text.']), 'ru-2.png', 'scratch/ru-2.png')
        with unittest.mock.patch.dict(self.SHOWS, {'scratch/ru-2.png': 'C'}): ok, said, _ = self.preview(known)
        self.assertFalse(ok); self.assertEqual(said.count(' changed'), 1); self.assertIn('t.ru: picture above', said)

    def test_memory_from_before_tabs_were_told_apart_is_not_used(self):
        ok, said, known = self.preview({'kix.1': 'ru.png'})
        self.assertTrue(ok, said); self.assertEqual(len(self.fetched), 4)
        self.assertEqual(known, {'t.en/kix.1': 'en.png', 't.ru/kix.1': 'ru.png'})


class Highlights(unittest.TestCase):
    CFG = {'tab': 't.0'}

    def places(self, live, new, keep):
        s = S.Section(self.CFG, live, new, 'light', live); s.keep = keep
        return [q['updateTextStyle'] for q in s.plan_style()[0] if 'updateTextStyle' in q]

    def test_a_highlight_the_source_does_not_have_goes_only_with_a_new_version(self):
        live, new = doc(['1. First', ('Marked in the Doc.', {}, YELLOW)]), doc(['1. First', 'Marked in the Doc.'])
        self.assertEqual(self.places(live, new, True), [])
        self.assertEqual(self.places(live, new, False)[0]['textStyle'], {})

    def test_words_that_stay_in_an_edited_paragraph_keep_theirs(self):
        pre, new = doc([('Old marked words here.', {}, YELLOW)]), doc(['Old marked words there.'])
        s = S.Section(self.CFG, new, new, 'light', pre); s.keep = True
        done = [q['updateTextStyle'] for q in s.plan_style()[0] if 'updateTextStyle' in q]
        self.assertEqual([(q['range']['startIndex'], q['range']['endIndex']) for q in done if q['textStyle'].get('backgroundColor')], [(1, 18), (23, 25)])

    def test_bold_follows_the_source_only_when_the_source_changed(self):
        live, new = doc([('Same words.', {}, {'bold': True})]), doc(['Same words.'])
        for seen, reqs in ((None, 0), (set(), 1)):
            s = S.Section(self.CFG, live, new, 'light', live); s.seen = seen
            self.assertEqual(len(s.plan_style()[0]), reqs)
        s.seen = s.emphasis_marks()                  # the source was plain at the last run too: set by hand, it stays
        self.assertEqual(s.plan_style()[0], []); self.assertEqual(len(s.by_hand), 1)


class WholePdf(unittest.TestCase):
    PAGES = [['Cover'], ['Text', 'V1 | 2'], ['Part 2. Next', 'V1 | 1'], ['Text', 'V1 | 2'], ['Обложка'], ['Текст', 'V1 | 2']]

    def test_tabs_are_told_apart(self): self.assertEqual(S.tab_starts(self.PAGES, ['Cover\n', 'Part 2. Next\n', 'Обложка\n']), [0, 2, 4])
    def test_no_guess_when_the_words_do_not_fit(self): self.assertIsNone(S.tab_starts(self.PAGES, ['Cover\n', 'Part 3.\n', 'Обложка\n']))
    def test_no_guess_when_the_count_does_not_fit(self): self.assertIsNone(S.tab_starts(self.PAGES, ['Cover\n', 'Part 2. Next\n']))


if __name__ == '__main__':
    unittest.main()
