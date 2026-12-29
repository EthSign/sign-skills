"""The engine: bring parts of a live Google Doc in line with a wanted form of them, in place and in one run.

Job(cfg, args) compares the wanted blocks with the live ones, plans the text and formatting edits as one batch that
Google applies whole or not at all, sends it only if nobody edited the Doc since it was read, reads the result back and
compares it, corrects the contents list and checks the pages of a PDF export. Text that did not change is left alone,
so comments, links and bookmarks on it stay.

A section of the job with 'exact': True becomes equal to the wanted form in every respect; google_doc.py uses only this.
Without it, the wanted form is a file converted from elsewhere, and what people set in the live Doc by hand is kept.
Page checks need Poppler (pdftotext, pdftoppm).
"""
import collections, concurrent.futures, copy, difflib, hashlib, html, io, itertools, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gdoc
import lists
import sections as md

TS = ['bold', 'italic', 'underline', 'strikethrough', 'smallCaps', 'baselineOffset', 'fontSize',
      'weightedFontFamily', 'foregroundColor', 'backgroundColor']
LIGHT = ['bold', 'italic', 'backgroundColor', 'weightedFontFamily', 'fontSize']
PSF = ['namedStyleType', 'alignment', 'lineSpacing', 'direction', 'spacingMode', 'spaceAbove', 'spaceBelow',
       'borderBetween', 'borderTop', 'borderBottom', 'borderLeft', 'borderRight', 'indentFirstLine',
       'indentStart', 'indentEnd', 'keepLinesTogether', 'keepWithNext', 'avoidWidowAndOrphan', 'shading',
       'pageBreakBefore']
CSF = ['backgroundColor', 'borderLeft', 'borderRight', 'borderTop', 'borderBottom', 'paddingLeft',
       'paddingRight', 'paddingTop', 'paddingBottom', 'contentAlignment']
PAGE = ['flipPageOrientation', 'marginTop', 'marginBottom', 'marginLeft', 'marginRight', 'marginHeader', 'marginFooter']
PADDING = ['paddingTop', 'paddingBottom', 'paddingLeft', 'paddingRight']
HIGHLIGHT = {'pure': {'red': 1, 'green': 1}, 'light': {'red': 1, 'green': 0.949, 'blue': 0.8}}
OBJ = '￼'
TOK = re.compile(r'\w+|\s+|[^\w\s]', re.U)
CAPTION = re.compile(r'(Table|Таблица) \d+\. ')


def load(path): return json.loads(Path(path).read_text(encoding='utf-8'))


def store(path, what):
    """Write beside the file and swap it in, so that a stop in the middle leaves the old one whole."""
    new = Path(str(path) + '.new'); new.write_text(json.dumps(what, ensure_ascii=False), encoding='utf-8'); os.replace(new, path)


class Problem(Exception):
    """Something this tool cannot do safely; nothing further is sent."""


class Field(Problem):
    """A number that Word counts by itself would have to be typed; Google drops that character."""


class Unsure(Problem):
    """The outcome cannot be worked out in advance: go step by step, with a read after each step."""


UNKNOWN = {'?': True}   # the style of text a planned request types: whatever it lands in, so always set it


FIELD = re.compile('[\ue000-\uf8ff]')          # what is left of a Word field; Google drops it from text that is typed


def u16(s): return len(s.encode('utf-16-le')) // 2


def walk_tabs(tabs):
    for t in tabs:
        yield t
        yield from walk_tabs(t.get('childTabs', []))


def tab_of(doc, tab_id=None):
    tabs = list(walk_tabs(doc['tabs']))
    if tab_id is None: return tabs[0]
    for t in tabs:
        if t['tabProperties']['tabId'] == tab_id: return t
    raise Problem(f'no tab {tab_id}; the Doc has ' + ', '.join(t['tabProperties']['tabId'] for t in tabs))


def ptext(p):
    return ''.join(r['textRun']['content'] if 'textRun' in r else OBJ * (r['endIndex'] - r.get('startIndex', 0))
                   for r in p['paragraph']['elements'])


def cell_text(cell): return ''.join(ptext(p) for p in cell['content'] if 'paragraph' in p)


def named(p): return p['paragraph']['paragraphStyle'].get('namedStyleType', '')


def key(e):
    if 'paragraph' in e: return 'p:' + ptext(e)
    if 'table' in e:
        head = '|'.join(cell_text(c).strip() for c in e['table']['tableRows'][0]['tableCells'])
        return 't:%d:%s' % (e['table']['columns'], head)
    if 'tableOfContents' in e: return 'toc'
    return 'x:' + ','.join(sorted(k for k in e if not k.endswith('Index') and k[0] != '_'))


def full_key(e):
    if 'table' in e:
        return 't:' + '\x1f'.join(cell_text(c) for r in e['table']['tableRows'] for c in r['tableCells'])
    return key(e)


def short(e, n=86):
    return key(e)[:n].replace('\n', '⏎').replace('\x0b', '⏎')


def is_blank(e): return 'paragraph' in e and ptext(e).strip(OBJ + '\n\x0b\x0c ') == ''


def doc_pieces(blocks):
    """The words of some blocks piece by piece (paragraphs and table rows), as sections.py compares them."""
    out = []
    for e in blocks:
        if 'table' in e: out += [' | '.join(cell_text(c).strip() for c in r['tableCells']) for r in e['table']['tableRows']]
        elif 'paragraph' in e:
            t = ptext(e).replace(OBJ, '').strip()
            out.append(re.sub(r'^\d+(?:\.\d+)*\.?\s+', '', t) if named(e).startswith('HEADING_') else t)
    return [p for p in map(md.plain, out) if p]


def units(content, exact=False):
    """The blocks this tool compares: everything but section breaks and the empty paragraph that carries
    one (a landscape page is page layout, which stays as the live Doc has it). For an exact copy: all blocks."""
    if exact: return [e for e in content if 'startIndex' in e]          # the first section break has no position
    return [e for n, e in enumerate(content) if 'sectionBreak' not in e
            and not (is_blank(e) and n + 1 < len(content) and 'sectionBreak' in content[n + 1])]


def find_unit(els, prefix, after, what):
    """Index of the paragraph that starts with `prefix`; a heading wins over other text. A list of
    prefixes is a path: each is looked for after the one before, as in ["Part 2. ", "1.3 "]."""
    n = after
    for step in ([prefix] if isinstance(prefix, str) else prefix):
        hits = [k for k, e in enumerate(els) if k >= n and 'paragraph' in e and ptext(e).startswith(step)]
        if not hits: raise Problem(f'{what}: no paragraph starts with {step!r}')
        heads = [k for k in hits if named(els[k]).startswith(('HEADING', 'TITLE'))]
        n = (heads or hits)[0]
    return n


def region(els, start, stop, what):
    """Units from the paragraph that starts with `start` up to the one that starts with `stop`.
    Returns (units, index of the first unit, whether the region runs to the end of the tab)."""
    i = find_unit(els, start, 0, what) if start else 0
    j = find_unit(els, stop, i + 1, what) if stop else len(els)
    return els[i:j], i, j == len(els)


def trim(units):
    # A part ends with empty paragraphs and a page break before the next part: leave them out.
    while units and is_blank(units[-1]) and not (len(units) > 1 and 'table' in units[-2]):
        units = units[:-1]
    return units


def norm(v):
    if isinstance(v, float): return round(v, 3)
    if isinstance(v, dict): return {k: norm(x) for k, x in v.items() if x not in ({}, None)}
    if isinstance(v, list): return [norm(x) for x in v]
    return v


def cell_look(cell):
    """The settings of a table cell. No setting means text at the top and no shading, so both spellings count as equal."""
    out = {x: norm(v) for x, v in cell['tableCellStyle'].items() if x in CSF}
    if not out.get('backgroundColor'): out.pop('backgroundColor', None)
    out.setdefault('contentAlignment', 'TOP')
    return out


def yellowish(st):
    c = st.get('backgroundColor', {}).get('color', {}).get('rgbColor')
    return bool(c) and c.get('red', 0) > 0.9 and c.get('green', 0) > 0.9 and c.get('blue', 0) < 0.9


def clean_ps(ps):
    out = {}
    for k in PSF:
        v = ps.get(k)
        if v in (None, {}): continue
        if k.startswith('border'):
            if not v.get('width', {}).get('magnitude'): continue
            v = {kk: vv for kk, vv in v.items() if vv not in ({}, None)}
        if k == 'shading' and not v.get('backgroundColor', {}).get('color'): continue
        if k in ('spaceAbove', 'spaceBelow', 'indentFirstLine', 'indentStart', 'indentEnd') and not v.get('magnitude'):
            v = {'magnitude': 0, 'unit': 'PT'}
        if k == 'pageBreakBefore' and not v: continue
        out[k] = norm(v)
    # 0 pt below a paragraph can render as 6 pt; live Docs use 0.01 pt
    if out.get('spaceBelow', {}).get('magnitude') in (0, 0.01): out['spaceBelow'] = {'magnitude': 0.01, 'unit': 'PT'}
    return out


# ---------------------------------------------------------------- positions
# A Doc numbers its characters. Knowing how, the tool can work out where everything will be after its own
# edits, and send text and formatting as one request instead of reading the whole Doc in between.

def shift(x, by):
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ('startIndex', 'endIndex'): x[k] = v + by
            else: shift(v, by)
    elif isinstance(x, list):
        for v in x: shift(v, by)


def place(e, at):
    """Number a block, and all in it, from `at`; returns the position after it."""
    if 'table' in e:
        e['startIndex'] = at; p = at + 1
        for r in e['table']['tableRows']:
            r['startIndex'] = p; p += 1
            for c in r['tableCells']:
                c['startIndex'] = p; p += 1
                for q in c['content']: p = place(q, p)
                c['endIndex'] = p
            r['endIndex'] = p
        e['endIndex'] = p + 1
    elif 'paragraph' in e:
        p = at
        for r in e['paragraph']['elements']:
            n = r['endIndex'] - r.get('startIndex', 0)
            r['startIndex'], r['endIndex'] = p, p + n; p += n
        e['startIndex'], e['endIndex'] = at, p
    elif 'startIndex' in e: shift(e, at - e['startIndex'])
    return e['endIndex']


def place_all(content):
    at = 0
    for e in content: at = place(e, at)
    return content


def with_content(doc, contents):
    """The Doc with the body of some tabs replaced: {tab ID: content}. The Doc passed in is not changed."""
    def tab(t):
        t = dict(t)
        if t['tabProperties']['tabId'] in contents:
            t['documentTab'] = dict(t['documentTab'], body=dict(t['documentTab']['body'], content=contents[t['tabProperties']['tabId']]))
        if 'childTabs' in t: t['childTabs'] = [tab(x) for x in t['childTabs']]
        return t
    return dict(doc, tabs=[tab(t) for t in doc['tabs']])


def force(e, how):
    """Mark a paragraph whose style after the edits is not known: 'text' (its characters) or 'all'."""
    e['_force'] = how
    if how == 'all': e['paragraph']['paragraphStyle'].pop('headingId', None)
    return e


def take_bullet(e, like):
    """A paragraph typed next to another one, or joined to it, is in the same list at the same level."""
    if 'paragraph' not in e: return e
    e['paragraph'].pop('bullet', None)
    if 'bullet' in like.get('paragraph', {}): e['paragraph']['bullet'] = copy.deepcopy(like['paragraph']['bullet'])
    return e


def blank_cell(like):
    par = {'elements': [{'startIndex': 0, 'endIndex': 1, 'textRun': {'content': '\n', 'textStyle': {}}}],
           'paragraphStyle': copy.deepcopy(next((p['paragraph']['paragraphStyle'] for p in like['content'] if 'paragraph' in p), {}))}
    return {'startIndex': 0, 'endIndex': 2, '_new': True, 'tableCellStyle': copy.deepcopy(like.get('tableCellStyle', {})),
            'content': [force({'startIndex': 0, 'endIndex': 1, 'paragraph': par}, 'all')]}


def linked_bookmarks(x):
    if isinstance(x, dict): return ({x['link']['bookmark']['id']} if 'bookmark' in (x.get('link') or {}) else set()).union(*map(linked_bookmarks, x.values()))
    return set().union(*map(linked_bookmarks, x)) if isinstance(x, list) else set()


def plain_words(t): return re.sub(r'[\W\d\ue000-\uf8ff]+', '', t)


def fresh(S):
    """A scratch block as it is right after being typed into the live Doc, before any formatting."""
    e = copy.deepcopy(S)
    if 'paragraph' in e: return force(e, 'all')
    if 'sectionBreak' in e: e['_new'] = True; return e
    t = e['table']
    t['tableStyle'] = {'tableColumnProperties': [{} for _ in range(t['columns'])]}
    for r in t['tableRows']:
        r['tableRowStyle'] = {}
        for c in r['tableCells']:
            c['tableCellStyle'] = {x: {'magnitude': 5, 'unit': 'PT'} for x in PADDING}   # what insertTable gives
            for p in c['content']:
                if 'paragraph' in p: force(p, 'all')['paragraph'].pop('bullet', None)
    return e


def suggestions(e):
    """Whether a block holds a suggested edit that nobody has accepted or rejected yet."""
    if isinstance(e, dict): return any((k.startswith('suggested') and bool(v)) or suggestions(v) for k, v in e.items())
    if isinstance(e, list): return any(suggestions(v) for v in e)
    return False


def slots(n, m, same, ratio, threshold):
    """Pair n live rows (or columns) with m scratch ones, in order: [(live or None, scratch or None)]."""
    pairs = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, same[0], same[1], autojunk=False).get_opcodes():
        if op == 'equal':
            pairs += [(i1 + k, j1 + k) for k in range(i2 - i1)]; continue
        used_a, used_b, chosen = set(), set(), []
        for r, a, b in sorted(((ratio(a, b), a, b) for a in range(i1, i2) for b in range(j1, j2)), reverse=True):
            if r < threshold or a in used_a or b in used_b: continue
            if any((a < a2) != (b < b2) for a2, b2 in chosen): continue
            chosen.append((a, b)); used_a.add(a); used_b.add(b)
        a, b = i1, j1
        for ca, cb in sorted(chosen) + [(i2, j2)]:
            pairs += [(x, None) for x in range(a, ca)] + [(None, y) for y in range(b, cb)]
            if (ca, cb) != (i2, j2): pairs.append((ca, cb))
            a, b = ca + 1, cb + 1
    return pairs


def slot_ops(pairs, n, insert, delete, what):
    """Requests that turn the n live rows (or columns) into the paired layout, last one first."""
    below, last, first = collections.defaultdict(int), -1, 0
    for li, si in pairs:
        if li is not None: last = li
        elif last < 0: first += 1
        else: below[last] += 1
    gone = {li for li, si in pairs if si is None}
    if len(gone) == n: raise Problem(f'{what}: every row or column of a table changes')
    if 0 in gone and first: raise Problem(f'{what}: a table gets a new first row or column in front of a removed one')
    reqs = []
    for k in range(n - 1, -1, -1):
        reqs += [insert(k, True)] * below[k]
        if k in gone: reqs.append(delete(k))
    return reqs + [insert(0, False)] * first


# ---------------------------------------------------------------- pairing

def emphasis(chars):
    """Bold and italic of each character; the line end does not count, nobody sees it."""
    return [None if x is None else (x.get('bold'), x.get('italic')) for x in chars[:-1]]


def emphasis_mark(chars, p, where):
    runs = [(k, len(list(g))) for k, g in itertools.groupby(emphasis(chars))]
    return hashlib.sha1(f'{where}|{ptext(p)}|{runs}'.encode()).hexdigest()[:12]


def sim(a, b):
    ka, kb = key(a), key(b)
    if ka[0] != kb[0]: return 0
    if ka[0] == 't':
        if ka == kb: return 1
        ta = ' '.join(cell_text(c) for r in a['table']['tableRows'] for c in r['tableCells'])
        tb = ' '.join(cell_text(c) for r in b['table']['tableRows'] for c in r['tableCells'])
        r = difflib.SequenceMatcher(None, ta, tb, autojunk=False).ratio()
        return r if a['table']['columns'] == b['table']['columns'] else (max(r, 0.5) if r > 0.5 else 0)
    if ka[0] != 'p': return 0
    sm = difflib.SequenceMatcher(None, ka, kb, autojunk=False)
    if sm.real_quick_ratio() < 0.5 or sm.quick_ratio() < 0.5: return 0
    return sm.ratio()


def pair_block(L, S, threshold=0.5, sim=sim):
    """Pair two runs of changed units in order, with the highest total similarity."""
    n, m = len(L), len(S)
    W = [[sim(L[i], S[j]) for j in range(m)] for i in range(n)]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            v = max(best[i + 1][j], best[i][j + 1])
            if W[i][j] >= threshold: v = max(v, W[i][j] + best[i + 1][j + 1])
            best[i][j] = v
    out, i, j = [], 0, 0
    while i < n and j < m:
        if W[i][j] >= threshold and abs(best[i][j] - (W[i][j] + best[i + 1][j + 1])) < 1e-9:
            out.append((i, j)); i += 1; j += 1
        elif best[i][j] == best[i + 1][j]:
            out.append((i, None)); i += 1
        else:
            out.append((None, j)); j += 1
    return out + [(k, None) for k in range(i, n)] + [(None, k) for k in range(j, m)]


def align(L, S, key=key, sim=sim):
    """[(live index or None, scratch index or None)] in document order."""
    sm = difflib.SequenceMatcher(None, [key(e) for e in L], [key(e) for e in S], autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == 'equal':
            out += [(i1 + k, j1 + k) for k in range(i2 - i1)]
        else:
            out += [(None if a is None else i1 + a, None if b is None else j1 + b)
                    for a, b in pair_block(L[i1:i2], S[j1:j2], sim=sim)]
    return out


# ---------------------------------------------------------------- one section

def apply_moves(full, secs):
    """The blocks of a tab once the plan_text requests of its sections are in; not numbered yet."""
    before, behind, swap, gone = collections.defaultdict(list), collections.defaultdict(list), {}, set()
    for s in sorted(secs, key=lambda s: s.start): s.moves(before, behind, swap, gone)
    merged = {k: v for s in secs for k, v in s.merged.items()}
    out = []
    for e in full:
        out += before[id(e)]
        if id(e) in gone: continue
        x = swap.get(id(e), e)
        if id(e) in merged:
            x = copy.deepcopy(x); hid = x['paragraph']['paragraphStyle'].get('headingId'); force(x, 'all')
            if hid: x['paragraph']['paragraphStyle']['headingId'] = hid
            take_bullet(x, merged[id(e)])
        out.append(x)
        out += behind[id(e)]
    return out


class Section:
    def __init__(self, cfg, live, scratch, highlight, pre=None):
        self.cfg = cfg
        self.name = cfg.get('name') or cfg['tab']
        self.tab = cfg['tab']
        self.hl = highlight
        self.exact = bool(cfg.get('exact'))            # the live part becomes the same as the scratch in every respect
        self.fields = TS + ['link'] if self.exact else TS
        self.T = tab_of(live, self.tab)['documentTab']
        self.S = tab_of(scratch, cfg.get('scratchTab'))['documentTab']
        self.P = tab_of(pre, self.tab)['documentTab'] if pre is not None else None
        self.samples = []
        self.full = self.T['body']['content']
        els, sels = units(self.full, self.exact), units(self.S['body']['content'], self.exact)
        SU, _, whole = region(sels, cfg.get('scratchFrom'), cfg.get('scratchTo'), self.name + ' scratch')
        self.SU = SU if self.exact and whole else trim(SU)
        LU, i, self.to_end = region(els, cfg.get('liveFrom'), cfg.get('liveTo'), self.name + ' live')
        self.LU = LU if self.to_end else trim(LU)
        if not self.LU or not self.SU: raise Problem(f'{self.name}: an empty region')
        self.before = els[i - 1] if i else None
        self.after = els[i + len(self.LU)] if i + len(self.LU) < len(els) else None
        self.start, self.end = self.LU[0]['startIndex'], self.LU[-1]['endIndex']
        self.pos = {e.get('startIndex', 0): n for n, e in enumerate(self.full)}
        self.PU = None
        if pre is not None:
            pels = units(tab_of(pre, self.tab)['documentTab']['body']['content'], self.exact)
            PU, _, to_end = region(pels, cfg.get('liveFrom'), cfg.get('liveTo'), self.name + ' before')
            self.PU = PU if to_end else trim(PU)
        self._pairs, self.seen, self.emphasis, self.by_hand = None, None, [], []
        self.keep, self.kept_marks = False, 0          # keep highlights that the scratch does not have
        self.known = {}                                # {picture_key of a picture in the live Doc: the scratch picture it shows}
        self.aim = lambda link: link                   # where a link of the scratch leads in the live Doc

    def loc(self, i): return {'index': i, 'tabId': self.tab}
    def rng(self, a, b): return {'startIndex': a, 'endIndex': b, 'tabId': self.tab}

    def pairs(self):
        if self._pairs is None:
            LU, SU = self.LU, self.SU
            pairs = self.align(LU, SU) if self.exact else align(LU, SU)
            # The last paragraph of a tab cannot be deleted. When it is unpaired and the scratch part ends
            # with new units, pair it with the last of them, so they go in before it and it is edited.
            if self.to_end:
                last = next((k for k, (li, si) in enumerate(pairs) if li == len(LU) - 1), None)
                if (last is not None and pairs[last][1] is None and pairs[-1] == (None, len(SU) - 1)
                        and 'paragraph' in LU[-1] and 'paragraph' in SU[-1]):
                    pairs = pairs[:last] + pairs[last + 1:-1] + [(len(LU) - 1, len(SU) - 1)]
            if self.exact: pairs = lists.fit(self, pairs)
            self._pairs = pairs
        return self._pairs

    def align(self, L, S):
        """align, with each picture as a word of its own: the live one under the name of the source picture it shows."""
        names = lambda e: [r['inlineObjectElement']['inlineObjectId'] for r in e.get('paragraph', {}).get('elements', []) if 'inlineObjectElement' in r]
        live, mine = {id(e) for e in L}, lambda n: picture_key(self.tab, n)
        if any(mine(n) not in self.known for e in L for n in names(e)): return align(L, S)       # not known yet: pair by the words around them
        shown = lambda e: tuple(self.known[mine(n)] if id(e) in live else n for n in names(e))
        return align(L, S, lambda e: (key(e), shown(e)), lambda a, b: sim(a, b) if len(shown(a)) != len(shown(b)) or shown(a) == shown(b) or ptext(a).strip(OBJ + '\n') else 0)

    def text_equal(self):
        return [key(e) for e in self.LU] == [key(e) for e in self.SU]

    def changes(self):
        """[(tag, text)] for the units that differ, in document order."""
        out = []
        for li, si in self.pairs():
            if li is not None and si is not None:
                if full_key(self.LU[li]) == full_key(self.SU[si]): continue
                out.append(('edit', short(self.SU[si])))
            elif si is None: out.append(('remove', short(self.LU[li])))
            else: out.append(('add', short(self.SU[si])))
        return out

    # ---- columns and rows

    def table_pairs(self):
        p = [(self.LU[li], self.SU[si]) for li, si in self.pairs()
             if li is not None and si is not None and 'table' in self.LU[li]]
        return sorted(p, key=lambda x: -x[0]['startIndex'])

    def structure(self):
        """Rows and columns that come or go: (requests, {id of a live table: the table afterwards})."""
        reqs, after = [], {}
        for L, S in self.table_pairs():
            lt, st = L['table'], S['table']
            if lt['rows'] == st['rows'] and lt['columns'] == st['columns'] and key(L) == key(S): continue
            tsl, what = self.loc(L['startIndex']), f'{self.name}, table {short(L, 50)}'
            where = lambda r, c: {'tableStartLocation': tsl, 'rowIndex': r, 'columnIndex': c}
            T = copy.deepcopy(L); t = T['table']
            if lt['columns'] != st['columns']:
                if any(len(r['tableCells']) != lt['columns'] for r in lt['tableRows']): raise Problem(f'{what}: merged cells')
                col = lambda x, c: '|'.join(cell_text(r['tableCells'][c]) for r in x['tableRows'])
                heads = [[cell_text(c).strip() for c in x['tableRows'][0]['tableCells']] for x in (lt, st)]
                alike = lambda a, b: max(difflib.SequenceMatcher(None, heads[0][a], heads[1][b], autojunk=False).ratio(),
                                         difflib.SequenceMatcher(None, col(lt, a), col(st, b), autojunk=False).ratio())
                pairs = slots(lt['columns'], st['columns'], heads, alike, 0.45)
                reqs += slot_ops(pairs, lt['columns'], lambda c, right: {'insertTableColumn': {'tableCellLocation': where(0, c), 'insertRight': right}},
                                 lambda c: {'deleteTableColumn': {'tableCellLocation': where(0, c)}}, what)
                near = lambda i: next((l for l, _ in reversed(pairs[:i]) if l is not None), 0)
                for r in t['tableRows']:
                    r['tableCells'] = [blank_cell(r['tableCells'][near(i)]) if l is None else r['tableCells'][l] for i, (l, x) in enumerate(pairs) if x is not None]
                t['columns'] = st['columns']
                t['tableStyle'] = dict(t['tableStyle'], tableColumnProperties=[{} for _ in range(st['columns'])])
            keys = [['|'.join(cell_text(c) for c in r['tableCells']) for r in x['tableRows']] for x in (t, st)]
            if t['rows'] != st['rows'] or key(T) != key(S):
                pairs = slots(t['rows'], st['rows'], keys, lambda a, b: difflib.SequenceMatcher(None, keys[0][a], keys[1][b], autojunk=False).ratio(), 0.4)
                reqs += slot_ops(pairs, t['rows'], lambda r, below: {'insertTableRow': {'tableCellLocation': where(r, 0), 'insertBelow': below}},
                                 lambda r: {'deleteTableRow': {'tableCellLocation': where(r, 0)}}, what)
                near = lambda i: next((l for l, _ in reversed(pairs[:i]) if l is not None), 0)
                rows = t['tableRows']
                t['tableRows'] = [dict(copy.deepcopy(rows[near(i)]), tableCells=[blank_cell(c) for c in rows[near(i)]['tableCells']]) if l is None else rows[l]
                                  for i, (l, x) in enumerate(pairs) if x is not None]
                t['rows'] = st['rows']
            after[id(L)] = T
        return reqs, after

    # ---- text

    def char_ops(self, old, new, base):
        """Edits that turn old into new, as (position, rank, requests); None when an image would be typed."""
        ta, tb = TOK.findall(old), TOK.findall(new)
        oa = [0]; ob = [0]
        for t in ta: oa.append(oa[-1] + u16(t))
        for t in tb: ob.append(ob[-1] + len(t))
        ops = []
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
            if op == 'equal': continue
            a, b = base + oa[i1], base + oa[i2]
            text = new[ob[j1]:ob[j2]]
            if OBJ in text: return None
            if FIELD.search(text): raise Field(f'{self.name}: {text[:60]!r} has a number that counts by itself')
            reqs = []
            if b > a: reqs.append({'deleteContentRange': {'range': self.rng(a, b)}})
            if text: reqs.append({'insertText': {'location': self.loc(a), 'text': text}})
            ops.append((a, 0, reqs))
        return ops

    def pieces(self, e):
        out = []
        for r in e['paragraph']['elements']:
            if 'textRun' in r:
                if out and out[-1][0] == 'text': out[-1] = ('text', out[-1][1] + r['textRun']['content'])
                else: out.append(('text', r['textRun']['content']))
            elif 'inlineObjectElement' in r: out.append(('image', r['inlineObjectElement']['inlineObjectId']))
            elif 'pageBreak' in r: out.append(('break', None))
            else: raise Problem(f'{self.name}: cannot add a paragraph that holds ' + ', '.join(k for k in r if not k.endswith('Index')))
        return out

    def type_pieces(self, ps, anchor):
        """Requests that type the pieces of a paragraph at one index, last one first."""
        reqs = []
        for k, v in reversed(ps):
            if k == 'text' and FIELD.search(v): raise Field(f'{self.name}: {v[:60]!r} has a number that counts by itself')
            if k == 'text' and v: reqs.append({'insertText': {'location': self.loc(anchor), 'text': v}})
            elif k == 'image':
                emb = self.S['inlineObjects'][v]['inlineObjectProperties']['embeddedObject']
                reqs.append({'insertInlineImage': {'location': self.loc(anchor), 'uri': emb['imageProperties']['contentUri'],
                                                   'objectSize': {'width': emb['size']['width'], 'height': emb['size']['height']}}})
            elif k == 'break':              # Google adds a line end after it, which is one too many here
                reqs += [{'insertPageBreak': {'location': self.loc(anchor)}}, {'deleteContentRange': {'range': self.rng(anchor + 1, anchor + 2)}}]
        return reqs

    def insert_units(self, units, anchor, open_para):
        """Requests that put scratch units at one index, last unit first. open_para: a newline already
        follows the index and ends the last unit. Returns (requests, whether a newline is still owed)."""
        if self.exact: return self.type_run(units, anchor, open_para)
        reqs = []
        for e in reversed(units):
            if 'table' in e:
                if open_para: raise Problem(f'{self.name}: a new table has no paragraph after it: {short(e, 50)}')
                tb = e['table']; rows, cols = tb['rows'], tb['columns']
                reqs.append({'insertTable': {'location': self.loc(anchor), 'rows': rows, 'columns': cols}})
                ts = anchor + 1
                for r in reversed(range(rows)):
                    for c in reversed(range(cols)):
                        cell = tb['tableRows'][r]['tableCells'][c]
                        if OBJ in cell_text(cell): raise Problem(f'{self.name}: a new table holds an image: {short(e, 50)}')
                        t = cell_text(cell)[:-1]
                        if t: reqs.append({'insertText': {'location': self.loc(ts + 1 + r * (1 + 2 * cols) + 1 + 2 * c + 1), 'text': t}})
                open_para = True
            elif 'sectionBreak' in e:
                if open_para: raise Problem(f'{self.name}: a new page layout break has no paragraph after it')
                reqs.append({'insertSectionBreak': {'location': self.loc(anchor), 'sectionType': e['sectionBreak']['sectionStyle'].get('sectionType', 'NEXT_PAGE')}})
                open_para = True
            elif 'paragraph' in e:
                ps = self.pieces(e)
                if ps == [('break', None), ('text', '\n')] and not open_para:
                    reqs.append({'insertPageBreak': {'location': self.loc(anchor)}}); continue   # it adds its own newline
                if any(k == 'break' for k, _ in ps) and not self.exact: raise Problem(f'{self.name}: a page break inside a new paragraph: {short(e, 50)}')
                if open_para: ps[-1] = ('text', ps[-1][1][:-1])
                reqs += self.type_pieces(ps, anchor)
                open_para = False
            else:
                raise Problem(f'{self.name}: cannot add {short(e, 40)}')
        return reqs, open_para

    def type_run(self, units, anchor, open_para):
        """insert_units for an exact copy: all words in one piece, so that every paragraph is in the list of the one at
        the index (a break or a table in between would end it), then what stands between them, from the end."""
        text, at, things = '', 0, []
        for n, e in enumerate(units):
            nxt = units[n + 1] if n + 1 < len(units) else None
            if 'paragraph' in e:
                ps = self.pieces(e)
                # a table or break brings the line end of the paragraph before it
                if (nxt is None and open_para) or (nxt is not None and 'paragraph' not in nxt): ps[-1] = ('text', ps[-1][1][:-1])
                for k, v in ps:
                    if k == 'text':
                        if FIELD.search(v): raise Field(f'{self.name}: {v[:60]!r} has a number that counts by itself')
                        text += v; at += u16(v)
                    else: things.append((at, self.type_pieces([(k, v)], anchor + at)))
                continue
            if nxt is None and open_para or n and 'paragraph' not in units[n - 1]: raise Problem(f'{self.name}: no paragraph beside {short(e, 50)}')
            if 'sectionBreak' in e: q = [{'insertSectionBreak': {'location': self.loc(anchor + at), 'sectionType': e['sectionBreak']['sectionStyle'].get('sectionType', 'NEXT_PAGE')}}]
            elif 'table' in e:
                tb = e['table']; q = [{'insertTable': {'location': self.loc(anchor + at), 'rows': tb['rows'], 'columns': tb['columns']}}]
                for r in reversed(range(tb['rows'])):
                    for c in reversed(range(tb['columns'])):
                        cell, to = tb['tableRows'][r]['tableCells'][c], anchor + at + 2 + r * (1 + 2 * tb['columns']) + 2 + 2 * c
                        ps = [x for p in cell['content'] for x in self.pieces(p)]
                        if ps[-1][1] == '\n': ps.pop()
                        else: ps[-1] = ('text', ps[-1][1][:-1])
                        q += self.type_pieces(ps, to)
            else: raise Problem(f'{self.name}: cannot add {short(e, 40)}')
            things.append((at, q))
        return ([{'insertText': {'location': self.loc(anchor), 'text': text}}] if text else []) + [x for _, q in reversed(things) for x in q], 'paragraph' not in units[0]

    def plan_text(self):
        LU, SU = self.LU, self.SU
        pairs = list(self.pairs())
        # A paragraph that gains or loses an image is taken out and put in again.
        out = []
        for li, si in pairs if not self.exact else []:
            if (li is not None and si is not None and 'paragraph' in LU[li] and 'paragraph' in SU[si]
                    and ptext(LU[li]).count(OBJ) != ptext(SU[si]).count(OBJ)):
                out += [(li, None), (None, si)]
            else: out.append((li, si))
        if not self.exact: pairs = out
        # A new table needs a new paragraph before it: when a run of new units would start with a
        # table, take the paired paragraph before it out and put it in again together with the table.
        n = 0
        while n < len(pairs) and not self.exact:
            li, si = pairs[n]
            if li is None and 'table' in SU[si] and (n == 0 or pairs[n - 1][1] is None or pairs[n - 1][0] is not None):
                k = n - 1
                while k >= 0 and pairs[k][1] is None: k -= 1
                if k >= 0 and pairs[k][0] is not None:
                    l2, s2 = pairs[k]
                    if 'paragraph' not in LU[l2] or 'paragraph' not in SU[s2]:
                        raise Problem(f'{self.name}: a new table directly after another table: {short(SU[si], 50)}')
                    pairs[k] = (l2, None); pairs.insert(n, (None, s2)); n += 1
            n += 1
        gone = {LU[li]['startIndex'] for li, si in pairs if si is None}
        self.typed, self.merged = pairs, {}      # for apply_moves; merged: {id of a block: the block whose line end it gets}

        def next_kept(e):
            n = self.pos[e.get('startIndex', 0)] + 1
            while n < len(self.full) and self.full[n].get('startIndex') in gone: n += 1
            return self.full[n] if n < len(self.full) else None

        def delete(L):
            nxt = next_kept(L)
            if 'paragraph' in L and (nxt is None or 'paragraph' not in nxt):
                # its newline is the one before a table, a break or the end: take the newline before it instead
                n = self.pos[L['startIndex']]
                if n == 0 or 'paragraph' not in self.full[n - 1]:
                    raise Problem(f'{self.name}: cannot remove the only paragraph between two tables or breaks: {short(L, 50)}')
                while n and self.full[n - 1].get('startIndex') in gone: n -= 1
                self.merged[id(self.full[n - 1])] = L   # it ends up with the newline, and the style, of the removed one
                return (L['startIndex'] - 1, -2, [{'deleteContentRange': {'range': self.rng(L['startIndex'] - 1, L['endIndex'] - 1)}}])
            return (L['startIndex'], 0, [{'deleteContentRange': {'range': self.rng(L['startIndex'], L['endIndex'])}}])

        def delete_runs():
            """For an exact copy: blocks removed next to each other go in one piece, page layout breaks among them."""
            n, out = 0, []
            while n < len(self.full):
                if self.full[n].get('startIndex') not in gone: n += 1; continue
                m = n
                while m < len(self.full) and self.full[m].get('startIndex') in gone: m += 1
                first, last, prev, nxt = self.full[n], self.full[m - 1], self.full[n - 1], self.full[m] if m < len(self.full) else None
                a, b, to = first['startIndex'], last['endIndex'], nxt is not None and 'paragraph' in nxt
                if to and 'sectionBreak' not in first: out.append((a, 0, [{'deleteContentRange': {'range': self.rng(a, b)}}]))
                else:                       # the line end before a break or a table cannot go alone: take the one before the run
                    if 'paragraph' not in prev or not (to or 'paragraph' in last): raise Problem(f'{self.name}: cannot remove what stands between two tables or breaks: {short(first, 50)}')
                    out.append((a - 1, -2, [{'deleteContentRange': {'range': self.rng(a - 1, b if to else b - 1)}}]
                                + ([{'insertText': {'location': self.loc(a - 1), 'text': '\n'}}] if to else [])))
                    self.merged[id(prev)] = nxt if to else last
                n = m
            return out

        ops = delete_runs() if self.exact else []      # applied from the bottom of the tab up: descending position, then ascending rank
        pending = []  # new units waiting for the next unit that stays
        kept = None   # the last live unit that stays

        def flush(nxt):
            nonlocal pending
            if not pending: return
            prev = kept if kept is not None else self.before
            n = lists.split(self, pending, prev, nxt) if self.exact else 0 if nxt is not None and 'paragraph' in nxt else len(pending)
            if n < len(pending):
                reqs, owed = self.insert_units(pending[n:], nxt['startIndex'], False)
                ops.append((nxt['startIndex'], 1, reqs))
                if owed:                    # Google put a line end before the table or break: the paragraph before gives up its own
                    if not self.exact or n or prev is None or 'paragraph' not in prev: raise Problem(f'{self.name}: a new table has no paragraph before it: {short(pending[n], 50)}')
                    ops.append((prev['endIndex'] - 1, -1.5, [{'deleteContentRange': {'range': self.rng(prev['endIndex'] - 1, prev['endIndex'])}}]))
                    self.merged[id(prev)] = nxt
            if n:
                if prev is None or 'paragraph' not in prev:
                    raise Problem(f'{self.name}: no paragraph to add after, for {short(pending[0], 50)}')
                a = prev['endIndex'] - 1
                reqs, owed = self.insert_units(pending[:n], a, True)
                if not owed: reqs.append({'insertText': {'location': self.loc(a), 'text': '\n'}})
                ops.append((a, -1, reqs))
            pending = []

        for li, si in pairs:
            if li is None: pending.append(SU[si]); continue
            L = LU[li]
            if si is None:
                if not self.exact: ops.append(delete(L))
                continue
            flush(L)
            S = SU[si]
            if 'paragraph' in L:
                a, b = ptext(L), ptext(S)
                if a != b:
                    o = self.char_ops(a[:-1], b[:-1], L['startIndex']) if not self.exact or a.count(OBJ) == b.count(OBJ) else None
                    if o is None and self.exact:       # type the paragraph again, inside the same line end
                        x, y, ps = L['startIndex'], L['endIndex'] - 1, self.pieces(S)
                        ps[-1] = ('text', ps[-1][1][:-1])
                        o = [(x, 0, ([{'deleteContentRange': {'range': self.rng(x, y)}}] if y > x else []) + self.type_pieces(ps, x))]
                    if o is None: raise Problem(f'{self.name}: an image moves inside a paragraph: {short(S, 50)}')
                    ops += o
            elif 'table' in L:
                lt, st = L['table'], S['table']
                if lt['rows'] != st['rows'] or lt['columns'] != st['columns']:
                    raise Problem(f'{self.name}: rows or columns still differ in {short(L, 50)}')
                for r in range(lt['rows']):
                    for c in range(lt['columns']):
                        lc, sc = lt['tableRows'][r]['tableCells'][c], st['tableRows'][r]['tableCells'][c]
                        a, b = cell_text(lc), cell_text(sc)
                        if a != b:
                            o = self.char_ops(a[:-1], b[:-1], lc['content'][0]['startIndex'])
                            if o is None: raise Problem(f'{self.name}: an image is added inside a table cell: {short(S, 50)}')
                            ops += o
            kept = L
        flush(self.after)
        ops.sort(key=lambda o: (-o[0], o[1]))
        return [q for o in ops for q in o[2]]

    def moves(self, before, behind, swap, gone):
        """Note, by block, what plan_text's requests do to the tab: blocks typed before or behind a block,
        blocks replaced and blocks removed. `apply_moves` turns that into the new list of blocks."""
        LU, SU = self.LU, self.SU
        pending, kept = [], None

        def flush(nxt):
            nonlocal pending
            if pending:
                prev = kept if kept is not None else self.before
                n = lists.split(self, pending, prev, nxt) if self.exact else 0 if nxt is not None and 'paragraph' in nxt else len(pending)
                if n: behind[id(prev)] += [take_bullet(e, prev) for e in pending[:n]]
                if n < len(pending): before[id(nxt)] += [take_bullet(e, nxt) for e in pending[n:]]
            pending = []

        def typed(L, S):
            e = copy.deepcopy(S)
            e['paragraph']['paragraphStyle'] = copy.deepcopy(L['paragraph']['paragraphStyle'])
            return force(take_bullet(e, L), 'text')

        for li, si in self.typed:
            if li is None: pending.append(fresh(SU[si])); continue
            L = LU[li]
            if si is None: gone.add(id(L)); continue
            flush(L); S = SU[si]
            if full_key(L) != full_key(S):
                if 'paragraph' in L: swap[id(L)] = typed(L, S)
                else:
                    T = swap[id(L)] = copy.deepcopy(L)
                    for lr, sr in zip(T['table']['tableRows'], S['table']['tableRows']):
                        for lc, sc in zip(lr['tableCells'], sr['tableCells']):
                            if cell_text(lc) == cell_text(sc): continue
                            lps, whole = [p for p in lc['content'] if 'paragraph' in p], len(lc['content']) == len(sc['content']) and not lc.get('_new')
                            lc['content'] = [typed(lps[q], p) if whole else force(take_bullet(copy.deepcopy(p), lps[min(q, len(lps) - 1)]), 'all') for q, p in enumerate(sc['content'])]
            kept = L
        flush(self.after)

    # ---- styles

    def clean_ts(self, st, scratch=False, base=None):
        if base: st = dict(base, **st)
        if scratch and self.exact and st.get('link'): st = dict(st, link=self.aim(st['link']))
        y = yellowish(st)
        st = {k: st[k] for k in self.fields if k in st and st[k] not in ({}, None)}
        if 'backgroundColor' in st:
            if not st['backgroundColor'].get('color', {}).get('rgbColor'): st.pop('backgroundColor')
            elif scratch and y and self.hl in HIGHLIGHT: st['backgroundColor'] = {'color': {'rgbColor': HIGHLIGHT[self.hl]}}
        if 'foregroundColor' in st and not st['foregroundColor'].get('color', {}).get('rgbColor'): st.pop('foregroundColor')
        if 'weightedFontFamily' in st:
            st['weightedFontFamily'] = {'fontFamily': st['weightedFontFamily']['fontFamily'], 'weight': st['weightedFontFamily'].get('weight', 400)}
        for k in ('bold', 'italic', 'underline', 'strikethrough', 'smallCaps'):
            if st.get(k) is False: st.pop(k)
        if st.get('baselineOffset') == 'NONE': st.pop('baselineOffset')
        return norm(st)

    def chars(self, p, tab, scratch=False):
        """One text style per UTF-16 unit, as it shows: what the paragraph's named style gives, overlaid by
        what the run sets. None for an image or a break. A Doc drops a run's setting when it equals the
        named style, so only the result can be compared."""
        styles = {x['namedStyleType']: x.get('textStyle', {}) for x in tab.get('namedStyles', {}).get('styles', [])}
        base = dict(styles.get('NORMAL_TEXT', {}), **styles.get(named(p) or 'NORMAL_TEXT', {}))
        out = []
        for r in p['paragraph']['elements']:
            st = None if 'textRun' not in r else UNKNOWN if p.get('_force') else self.clean_ts(r['textRun'].get('textStyle', {}), scratch, base)
            out += [st] * (r['endIndex'] - r['startIndex'])
        return out

    def carry(self, before, S, sc):
        """The scratch characters, with the highlight that the same words had in the Doc before this run."""
        a, b = ptext(before), ptext(S)
        if OBJ in a + b: return sc
        bc, sc = self.chars(before, self.P), list(sc)
        ta, tb = TOK.findall(a), TOK.findall(b)
        oa, ob = [0], [0]
        for t in ta: oa.append(oa[-1] + u16(t))
        for t in tb: ob.append(ob[-1] + u16(t))
        for m in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_matching_blocks():
            for i in range(oa[m.a + m.size] - oa[m.a]):
                x, y = bc[oa[m.a] + i], sc[ob[m.b] + i]
                if x and y is not None and yellowish(x) and not yellowish(y):
                    sc[ob[m.b] + i] = dict(y, backgroundColor=x['backgroundColor']); self.kept_marks += 1
        return sc

    def cell_before(self, was, r, c, text):
        """The paragraphs of the cell this one was before the run: the same place, or the same words in the same column."""
        if was is None or 'table' not in was: return None
        rows = was['table']['tableRows']
        near = [x['tableCells'][c] for x in rows if c < len(x['tableCells'])]
        same = next((x for x in near if cell_text(x) == text), None)
        if r < len(near) and (same is None or cell_text(near[r]) == text): same = near[r]
        return same['content'] if same else None

    def emphasis_marks(self):
        """What is bold and italic in the scratch part now, to tell a later change in the wanted form from one in the Doc."""
        out = set()
        for S in self.SU:
            if 'paragraph' in S: out.add(emphasis_mark(self.chars(S, self.S, True), S, ''))
            elif 'table' in S:
                place = full_key(S)[:200]
                out |= {emphasis_mark(self.chars(p, self.S, True), p, place + f'{r},{c},{q}') for r, row in enumerate(S['table']['tableRows'])
                        for c, cell in enumerate(row['tableCells']) for q, p in enumerate(cell['content']) if 'paragraph' in p}
        return out

    def plan_style(self):
        """(paragraph, text and table requests; a count of what differs). Needs equal text."""
        if not self.text_equal(): raise Problem(f'{self.name}: the text still differs')
        if self.PU is None: raise Problem('plan_style needs the read from before the edits')
        LU, SU = self.LU, self.SU
        kind, old, was = ['new'] * len(SU), [None] * len(SU), [None] * len(SU)
        for li, si in align(self.PU, SU):
            if li is not None and si is not None:
                same = full_key(self.PU[li]) == full_key(SU[si])
                kind[si], old[si], was[si] = ('same' if same else 'edited'), (self.PU[li] if same else None), self.PU[li]
        for n, e in enumerate(SU):
            if 'paragraph' in e and CAPTION.match(ptext(e)) and kind[n] != 'same': kind[n] = 'new'
        P, TX, TB, LI = [], [], [], []
        diffs = collections.Counter()
        self.emphasis, self.by_hand = [], []         # unchanged words whose bold or italic changes, or was set in the Doc

        def runs(base, lc, want, fields, tag):
            i = 0
            while i < len(lc):
                if want[i] is None or lc[i] == want[i]: i += 1; continue
                j = i
                while j < len(lc) and want[j] == want[i] and lc[j] != want[j]: j += 1
                for k in (set(lc[i] or {}) | set(want[i])) - {'?'}:
                    if (lc[i] or {}).get(k) != want[i].get(k):
                        diffs[f'{tag}.{k}'] += 1
                        if len(self.samples) < 40: self.samples.append(f'{tag}.{k} at {base + i}: {json.dumps((lc[i] or {}).get(k))} -> {json.dumps(want[i].get(k))}')
                TX.append({'updateTextStyle': {'range': self.rng(base + i, base + j), 'textStyle': want[i], 'fields': ','.join(fields)}})
                i = j

        def par_style(L, want, skip=()):
            if L.get('_force') == 'all': changed = [k for k in PSF if k not in skip]
            else:
                lp = clean_ps(L['paragraph']['paragraphStyle'])
                changed = [k for k in PSF if lp.get(k) != want.get(k) and k not in skip]
            if changed:
                for k in changed: diffs['paragraph.' + k] += 1
                P.append({'updateParagraphStyle': {'range': self.rng(L['startIndex'], L['endIndex']),
                                                   'paragraphStyle': {k: want[k] for k in changed if k in want}, 'fields': ','.join(changed)}})

        def do_par(L, S, k, O=None, prior=None, where='', source=None):
            no_break = ('pageBreakBefore',) if where else ()   # Docs refuses the field inside a table
            lc, sc = self.chars(L, self.T), self.chars(S, self.S, True)
            if self.exact:
                if len(lc) != len(sc): raise Problem(f'{self.name}: lengths differ in {short(L, 50)}')
                par_style(L, clean_ps(S['paragraph']['paragraphStyle']), no_break)
                return runs(L['startIndex'], lc, sc, self.fields, 'text')
            if self.keep and source is not None: sc = self.carry(source, S, sc)
            if len(lc) != len(sc): raise Problem(f'{self.name}: lengths differ in {short(L, 50)}')
            oc = self.chars(O, self.P) if k == 'same' and O is not None else None
            if oc is not None and emphasis(oc) != emphasis(sc):
                # new in the wanted form since the last run: follow it. Otherwise somebody set it in the Doc: it stays.
                if self.seen is not None and emphasis_mark(sc, S, where) not in self.seen: oc = None; self.emphasis.append(short(L, 60))
                else: self.by_hand.append(short(L, 60))
            if oc is not None and len(oc) == len(lc):
                # unchanged text keeps the formatting it had; only its highlight follows the scratch Doc
                want = []
                for o, s in zip(oc, sc):
                    if o is None: want.append(None); continue
                    w = {x: v for x, v in o.items() if x != 'backgroundColor' or not yellowish(o)}
                    if s and yellowish(s): w['backgroundColor'] = s['backgroundColor']
                    want.append(w)
                only_bg = all(w is None or {x: v for x, v in w.items() if x != 'backgroundColor'} ==
                              {x: v for x, v in (l or {}).items() if x != 'backgroundColor'} for w, l in zip(want, lc))
                if only_bg:
                    want = [None if w is None else ({'backgroundColor': w['backgroundColor']} if 'backgroundColor' in w else {}) for w in want]
                    lc = [None if l is None else ({'backgroundColor': l['backgroundColor']} if 'backgroundColor' in l else {}) for l in lc]
                    runs(L['startIndex'], lc, want, ['backgroundColor'], 'highlight')
                else:
                    runs(L['startIndex'], lc, want, TS, 'restore')
                par_style(L, clean_ps(O['paragraph']['paragraphStyle']), no_break)
            elif k in ('same', 'edited') and L.get('_force') != 'all':
                cut = lambda a: [None if x is None else x if x is UNKNOWN else {f: x[f] for f in LIGHT if f in x} for x in a]
                runs(L['startIndex'], cut(lc), cut(sc), LIGHT, 'text')
            else:
                # a page break set by hand in the live Doc stays on a paragraph that was already there
                want = clean_ps(S['paragraph']['paragraphStyle'])
                if prior is not None:
                    want.pop('pageBreakBefore', None)
                    if prior['paragraph']['paragraphStyle'].get('pageBreakBefore'): want['pageBreakBefore'] = True
                par_style(L, want, no_break if prior is None or L.get('_force') == 'all' else ('pageBreakBefore',))
                runs(L['startIndex'], lc, sc, TS, 'text')

        def cells(t): return [c for r in t['table']['tableRows'] for c in r['tableCells']]

        if self.exact: LI = lists.plan(self, diffs)
        turned = self.exact and any(e.get('_new') for e in LU if 'sectionBreak' in e)
        for n, (L, S) in enumerate(zip(LU, SU)):
            k = kind[n]
            if 'sectionBreak' in L and self.exact:
                a, b = ({x: norm(e['sectionBreak']['sectionStyle'].get(x, False if x == 'flipPageOrientation' else None)) for x in PAGE} for e in (L, S))
                want = [x for x in PAGE if b[x] is not None and (turned or a[x] != b[x])]
                if want:
                    diffs['page layout'] += 1
                    TB.append({'updateSectionStyle': {'range': self.rng(L['endIndex'], L['endIndex'] + 1), 'fields': ','.join(want),
                                                      'sectionStyle': {x: S['sectionBreak']['sectionStyle'].get(x, False) for x in want}}})
                continue
            if 'paragraph' in L:
                prior = was[n] if was[n] is not None and 'paragraph' in was[n] else None; do_par(L, S, k, old[n], prior, source=prior); continue
            if 'table' not in L: continue
            lt, st = L['table'], S['table']
            tsl = self.loc(L['startIndex'])
            # an edited table keeps the column widths set in the live Doc, unless it lost a column
            full = k == 'new' or self.exact
            if full or (k == 'edited' and was[n]['table']['columns'] != lt['columns']):
                lw = [norm(x.get('width')) for x in lt['tableStyle']['tableColumnProperties']]
                sw = [norm(x.get('width')) for x in st['tableStyle']['tableColumnProperties']]
                for i, (a, b) in enumerate(zip(lw, sw)):
                    if a != b and b:
                        diffs['table.width'] += 1
                        TB.append({'updateTableColumnProperties': {'tableStartLocation': tsl, 'columnIndices': [i], 'fields': 'width,widthType',
                                   'tableColumnProperties': {'widthType': 'FIXED_WIDTH', 'width': st['tableStyle']['tableColumnProperties'][i]['width']}}})
            if full:
                top = [next((r for r, x in enumerate(t['tableRows']) if not x['tableRowStyle'].get('tableHeader')), t['rows']) for t in (lt, st)]
                if top[0] != top[1]:
                    diffs['table.header rows'] += 1
                    TB.append({'pinTableHeaderRows': {'tableStartLocation': tsl, 'pinnedHeaderRowsCount': top[1]}})
                keep = [r for r, (a, b) in enumerate(zip(lt['tableRows'], st['tableRows']))
                        if b['tableRowStyle'].get('preventOverflow') and not a['tableRowStyle'].get('preventOverflow')]
                if keep:
                    diffs['row.preventOverflow'] += len(keep)
                    TB.append({'updateTableRowStyle': {'tableStartLocation': tsl, 'rowIndices': keep, 'tableRowStyle': {'preventOverflow': True}, 'fields': 'preventOverflow'}})
            ocells, place = cells(old[n]) if k == 'same' and old[n] is not None else None, full_key(S)[:200]
            for m, (r, c) in enumerate((r, c) for r in range(lt['rows']) for c in range(lt['columns'])):
                lc, sc = lt['tableRows'][r]['tableCells'][c], st['tableRows'][r]['tableCells'][c]
                where = {'tableCellLocation': {'tableStartLocation': tsl, 'rowIndex': r, 'columnIndex': c}, 'rowSpan': 1, 'columnSpan': 1}
                if full:
                    a, b = cell_look(lc), cell_look(sc)
                    want = {x: sc['tableCellStyle'].get(x, b.get(x)) for x in CSF if a.get(x) != b.get(x) and x in b}
                    if self.exact and 'backgroundColor' in a and 'backgroundColor' not in b: want['backgroundColor'] = {}
                    # A table made through the API pads every cell by 5 pt. One imported from Word sets no padding
                    # and shows none above and below, and 5.4 pt at the sides: give a new table that look.
                    for x in PADDING:
                        v = 0 if x in ('paddingTop', 'paddingBottom') else 5.4
                        if x not in b and (x in a if self.exact else k == 'new') and round(a.get(x, {}).get('magnitude', 0), 1) != v: want[x] = {'magnitude': v, 'unit': 'PT'}
                    if want:
                        for x in want: diffs['cell.' + x] += 1
                        TB.append({'updateTableCellStyle': {'tableRange': where, 'tableCellStyle': want, 'fields': ','.join(want)}})
                elif k == 'edited':
                    # a row added below a header copies its shading: set the cell shading, nothing else
                    # an empty setting and no setting both mean no shading
                    a, b = norm(lc['tableCellStyle'].get('backgroundColor')) or None, norm(sc['tableCellStyle'].get('backgroundColor')) or None
                    if a != b or lc.get('_new'):
                        diffs['cell.backgroundColor'] += 1
                        TB.append({'updateTableCellStyle': {'tableRange': where, 'fields': 'backgroundColor',
                                   'tableCellStyle': {'backgroundColor': sc['tableCellStyle'].get('backgroundColor', {})}}})
                if len(lc['content']) != len(sc['content']): raise Problem(f'{self.name}: cell paragraphs differ in {short(L, 50)}')
                earlier = self.cell_before(was[n], r, c, cell_text(sc)) if self.keep else None
                oc = ocells[m]['content'] if ocells and len(ocells[m]['content']) == len(lc['content']) else None
                for q, (lp, sp) in enumerate(zip(lc['content'], sc['content'])):
                    if 'paragraph' in lp: do_par(lp, sp, k, oc[q] if oc else None, where=place + f'{r},{c},{q}',
                                                    source=earlier[q] if earlier and q < len(earlier) and 'paragraph' in earlier[q] else None)
        return LI + P + TX + TB, diffs


# ---------------------------------------------------------------- contents list and pages

def pdf_pages(path):
    out = subprocess.run(['pdftotext', '-layout', str(path), '-'], capture_output=True, text=True).stdout
    pages = out.split('\f')
    if pages and not pages[-1].strip(): pages.pop()
    return [[re.sub(r'\s+', ' ', l.replace(' ', ' ')).strip() for l in p.split('\n') if l.strip()] for p in pages]


def squash(s): return re.sub(r'\W+', '', s.replace(' ', ' '))


def link_id(st):
    l = st.get('link', {})
    return l.get('headingId') or l.get('heading', {}).get('id')


def toc_state(tab):
    """(contents element, [(paragraph, title, page text, heading id)]) or (None, [])."""
    for e in tab['documentTab']['body']['content']:
        if 'tableOfContents' in e:
            rows = []
            for p in e['tableOfContents']['content']:
                if 'paragraph' not in p or not ptext(p).strip(): continue
                t = ptext(p).rstrip('\n')
                title, _, page = t.rpartition('\t') if '\t' in t else (t, '', '')
                hid = next((link_id(r['textRun'].get('textStyle', {})) for r in p['paragraph']['elements'] if 'textRun' in r and link_id(r['textRun'].get('textStyle', {}))), None)
                rows.append((p, title, page, hid))
            return e, rows
    return None, []


def headings(tab, after=0):
    out = []
    for e in tab['documentTab']['body']['content']:
        if 'paragraph' in e and e.get('startIndex', 0) >= after and named(e).startswith('HEADING_') and ptext(e).strip():
            out.append((e['paragraph']['paragraphStyle'].get('headingId'), int(named(e)[-1]), ptext(e).strip().replace('\x0b', ' ')))
    return out


def titles_of(tab, after=0):
    """headings(), with the number in front that a heading of a numbered list shows."""
    body, ls = tab['documentTab']['body']['content'], tab['documentTab'].get('lists', {})
    ps = [e for e in body if 'paragraph' in e]
    shown = {id(e): n for e, n in zip(ps, lists.numbers(ls, ps)) if n}
    out = []
    for e in ps:
        if e.get('startIndex', 0) < after or not named(e).startswith('HEADING_') or not ptext(e).strip(): continue
        words, n = ptext(e).strip().replace('\x0b', ' '), shown.get(id(e))
        if n:
            b = lists.bullet(e); form = ls[b['listId']]['listProperties']['nestingLevels'][lists.level(b)].get('glyphFormat', '')
            words = re.sub(r'%(\d)', lambda m: str(n[int(m.group(1))]), form) + ' ' + words
        out.append((e['paragraph']['paragraphStyle'].get('headingId'), int(named(e)[-1]), words))
    return out


def on_pages(titles, pages):
    """The PDF page (from 0) of each heading, None when it is not found. The contents list itself fills the first
    pages; a heading is the first later line that starts with its title."""
    titles = [squash(t)[:38] for t in titles]
    def is_list_page(lines):
        hits = sum(1 for l in lines if re.search(r'\d$', l) and any(squash(l).startswith(t) for t in titles))
        return hits >= min(3, len(titles))
    at, found = max([n for n, lines in enumerate(pages) if is_list_page(lines)], default=-1) + 1, []
    for k in titles:
        n = next((n for n in range(at, len(pages)) if any(squash(x).startswith(k) for x in pages[n])), None)
        if n is not None: at = n
        found.append(n)
    return found


def page_offset(tab, pages):
    """What to add to a PDF page to get its number: as the pages print it at the bottom or top, else as most entries of
    the contents list have it."""
    shown = collections.Counter(int(m.group()) - n - 1 for n, lines in enumerate(pages) for l in {lines[0], lines[-1]} if lines for m in [re.search(r'\d+$', l)] if m)
    if shown and shown.most_common(1)[0][1] > 0.6 * len(pages): return shown.most_common(1)[0][0]
    rows = [(title.strip(), int(page)) for _, title, page, _ in toc_state(tab)[1] if page.strip().isdigit()]
    c = collections.Counter(page - n - 1 for (_, page), n in zip(rows, on_pages([x for x, _ in rows], pages)) if n is not None)
    return c.most_common(1)[0][0] if c else 0


def contents_plan(tab, pre_tab, pages, offset):
    """(requests, notes) that make the contents list match the headings and the pages of the tab's PDF."""
    tid = tab['tabProperties']['tabId']
    toc, rows = toc_state(tab)
    if toc is None or not rows: return [], []
    notes = []
    hs = titles_of(tab, toc['endIndex'])
    old_titles = {re.sub(r'\s+', ' ', x): h for h, _, x in reversed(titles_of(pre_tab if pre_tab is not None else tab))}
    rows = [(p, title, page, h or old_titles.get(re.sub(r'\s+', ' ', title.strip()))) for p, title, page, h in rows]      # linked to a bookmark, or not at all
    level = {h: l for h, l, _ in hs} | ({h: l for h, l, _ in titles_of(pre_tab)} if pre_tab is not None else {})
    listed = [h for _, _, _, h in rows]
    levels = {level[h] for h in listed if h in level} or {1, 2}
    was = {h for h, _, _ in headings(pre_tab)} if pre_tab is not None else set(level)
    want = [(h, l, t) for h, l, t in hs if h in listed or (h not in was and l in levels)]
    places = on_pages([t for _, _, t in want], pages)
    notes += [f'contents: heading not found in the PDF: {t[:50]}' for (_, _, t), n in zip(want, places) if n is None]
    found = [None if n is None else n + 1 + offset for n in places]
    cur = {h: (p, title, page) for p, title, page, h in rows}
    entries = [(h, l, t, str(found[n]) if found[n] is not None else cur.get(h, (None, '', ''))[2]) for n, (h, l, t) in enumerate(want)]
    same_set = [h for h, *_ in entries] == listed and all(cur[h][1].strip() == t for h, l, t, _ in entries)
    if same_set:
        reqs = []
        for h, l, t, page in reversed(entries):
            p, _, old = cur[h]
            if old == page or not old: continue
            a = p['endIndex'] - 1 - u16(old)
            reqs += [{'insertText': {'location': {'index': a + u16(old), 'tabId': tid}, 'text': page}},
                     {'deleteContentRange': {'range': {'startIndex': a, 'endIndex': a + u16(old), 'tabId': tid}}}]
        if reqs: notes.append(f'contents: {len(reqs) // 2} page numbers corrected')
        return reqs, notes
    # the entries themselves changed: write the list again, each entry styled like an existing one of its level
    PF = [k for k in PSF if k not in ('pageBreakBefore', 'shading') and not k.startswith('border')]
    TF = TS + ['link']
    sample = {}
    for p, title, page, h in rows:
        if h in level and level[h] not in sample:
            st = next(r['textRun'].get('textStyle', {}) for r in p['paragraph']['elements'] if 'textRun' in r)
            sample[level[h]] = ({k: v for k, v in p['paragraph']['paragraphStyle'].items() if k in PF},
                                {k: v for k, v in st.items() if k in TS and v not in ({}, None)})
    if not sample: return [], notes + ['contents: entries are not linked to headings; left as it is']
    content = [p for p in toc['tableOfContents']['content'] if 'paragraph' in p]
    S, E = content[0]['startIndex'], content[-1]['endIndex']
    lines = [f'{t}\t{page}' for h, l, t, page in entries]
    reqs = []
    # line by line, inside the paragraphs that are there: their tab stops cannot be set through the interface
    n, had = min(len(content), len(lines)), [ptext(p)[:-1] for p in content]
    end = content[n - 1]['endIndex'] - 1
    if len(content) > n: reqs.append({'deleteContentRange': {'range': {'startIndex': end, 'endIndex': E - 1, 'tabId': tid}}})
    if len(lines) > n: reqs.append({'insertText': {'location': {'index': end, 'tabId': tid}, 'text': ''.join('\n' + x for x in lines[n:])}})
    for p, old, line in reversed(list(zip(content, had, lines))):
        if old == line: continue
        reqs.append({'insertText': {'location': {'index': p['endIndex'] - 1, 'tabId': tid}, 'text': line}})
        if old: reqs.append({'deleteContentRange': {'range': {'startIndex': p['startIndex'], 'endIndex': p['endIndex'] - 1, 'tabId': tid}}})
    pos = S
    for line, (h, l, t, page) in zip(lines, entries):
        ps, ts = sample.get(l) or sample[min(sample, key=lambda x: abs(x - l))]
        n = u16(line)
        reqs.append({'updateParagraphStyle': {'range': {'startIndex': pos, 'endIndex': pos + n + 1, 'tabId': tid}, 'paragraphStyle': ps, 'fields': ','.join(PF)}})
        reqs.append({'updateTextStyle': {'range': {'startIndex': pos, 'endIndex': pos + n, 'tabId': tid},
                                         'textStyle': dict(ts, link={'heading': {'id': h, 'tabId': tid}}), 'fields': ','.join(TF)}})
        pos += n + 1
    notes.append(f'contents: list written again, {len(rows)} entries before, {len(entries)} now')
    return reqs, notes


Pdf = collections.namedtuple('Pdf', 'file first pages pictures')     # first: pages of the file before this tab


def first_words(tab): return next((ptext(e) for e in tab['documentTab']['body']['content'] if 'paragraph' in e and ptext(e).strip(OBJ + ' \n')), '')


def tab_starts(pages, firsts):
    """Where each tab begins in the PDF of a whole Doc, by the page number in the footer, which starts again in
    each tab (a cover has none), and by the tab's first words; None when that does not give one page per tab."""
    if len(firsts) == 1: return [0]
    last = [re.search(r'(\d+)$', p[-1]) if p else None for p in pages]
    num = [int(m.group(1)) if m else None for m in last]
    starts = [i for i, n in enumerate(num) if n == 1 or (n is None and i + 1 < len(num) and num[i + 1] == 2)]
    if len(starts) != len(firsts) or starts[0] != 0: return None
    if any(squash(w)[:30] not in squash(' '.join(pages[i])) for i, w in zip(starts, firsts)): return None
    return starts


def picture_pages(path):
    out = subprocess.run(['pdfimages', '-list', str(path)], capture_output=True, text=True).stdout
    return {int(l.split()[0]) for l in out.splitlines()[2:] if l.split() and l.split()[0].isdigit()}


def page_findings(tab, pages, pictures=()):
    """Mechanical page checks; returns a list of short findings."""
    out = []
    n = len(pages)
    if n < 2: return out
    def frame(pick):
        c = collections.Counter(re.sub(r'\d+', '#', pick(p)) for p in pages[1:] if p)
        k, v = c.most_common(1)[0] if c else ('', 0)
        return k if v >= 0.6 * (n - 1) else None
    head, foot = frame(lambda p: p[0]), frame(lambda p: p[-1])
    heads = {squash(t) for _, _, t in headings(tab)}
    for i, p in enumerate(pages):
        body = list(p)
        if i and body and head and re.sub(r'\d+', '#', body[0]) == head: body = body[1:]
        if i and body and foot and re.sub(r'\d+', '#', body[-1]) == foot: body = body[:-1]
        if 0 < i < n - 1 and len(body) < 3 and i + 1 not in pictures: out.append(f'page {i + 1} is nearly empty ({len(body)} lines)')
        if body and i < n - 1:
            last = body[-1]
            if squash(last) in heads: out.append(f'page {i + 1} ends with a heading: {last[:50]}')
            elif CAPTION.match(last): out.append(f'page {i + 1} ends with a table caption: {last[:50]}')
        stray = re.findall(r'</?mark>|\*\*|\{#[\w-]+\}', ' '.join(body))
        if stray: out.append(f'page {i + 1} shows markup: {" ".join(sorted(set(stray)))}')
    return out


# ---------------------------------------------------------------- headers, footers and pictures

def frame_words(tab):
    return ' '.join(ptext(p) for k in ('headers', 'footers') for f in tab['documentTab'].get(k, {}).values() for p in f['content'] if 'paragraph' in p)


def frame_plan(tab, scratch_tab):
    """Requests that bring the words of a tab's headers and footers (title, version) in line with the scratch Doc."""
    tid, reqs = tab['tabProperties']['tabId'], []
    line = lambda p: ''.join(r['textRun']['content'] if 'textRun' in r else OBJ for r in p['paragraph']['elements']).rstrip('\n')
    for kind in ('headers', 'footers'):
        want = [w for w in dict.fromkeys(line(p) for seg in scratch_tab['documentTab'].get(kind, {}).values()
                                         for p in seg['content'] if 'paragraph' in p) if w.strip(OBJ + ' ')]
        for sid, seg in tab['documentTab'].get(kind, {}).items():
            ops = []
            for p in seg['content']:
                if 'paragraph' not in p or not line(p).strip(OBJ + ' '): continue
                have = line(p)
                r, w = max(((difflib.SequenceMatcher(None, have.strip(), w.strip(), autojunk=False).ratio(), w) for w in want), default=(0, ''))
                if r < 0.6 or have.strip() == w.strip(): continue
                at = p.get('startIndex', 0) + u16(have[:len(have) - len(have.lstrip())])
                ta, tb = TOK.findall(have.strip()), TOK.findall(w.strip())
                for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
                    if op == 'equal': continue
                    i, old, text = at + u16(''.join(ta[:i1])), ''.join(ta[i1:i2]), ''.join(tb[j1:j2])
                    if OBJ in old + text: continue
                    one = [{'insertText': {'location': {'index': i + u16(old), 'segmentId': sid, 'tabId': tid}, 'text': text}}] if text else []
                    if old: one.append({'deleteContentRange': {'range': {'startIndex': i, 'endIndex': i + u16(old), 'segmentId': sid, 'tabId': tid}}})
                    ops.append((i, one))
            for _, one in sorted(ops, key=lambda o: -o[0]): reqs += one
    return reqs


def picture_key(tab, name):
    """Under what the memory of pictures ('knownPictures') keeps a picture of the live Doc. The ID of a picture is its own
    in one tab only: a tab made with "Duplicate" has the IDs of the tab it was copied from, and shows other pictures."""
    return f'{tab}/{name}'


def picture(uri):
    """(size, a small grey version) of a picture, to tell whether two show the same; None when the link no longer works."""
    import requests
    r = gdoc.patient(lambda wait: requests.get(uri, timeout=wait), (15, 30, 60))
    if r.status_code != 200: return None
    return picture_in(r.content)


def picture_in(data):
    from PIL import Image
    im = Image.open(io.BytesIO(data))
    size = im.size
    if im.mode in ('RGBA', 'LA', 'P'):
        im = im.convert('RGBA'); back = Image.new('RGBA', im.size, 'white'); back.alpha_composite(im); im = back
    return size, im.convert('L').resize((512, 512), Image.LANCZOS)


def pictures_differ(a, b):
    from PIL import Image, ImageChops
    if abs(a[0][0] / a[0][1] - b[0][0] / b[0][1]) > 0.02: return True
    # The mean difference of the worst 8 x 8 square. Two drawings of the same figure by different programs stay
    # under 23; a short label that changed gives 90. Swapping a picture that is the same does no harm.
    return max(ImageChops.difference(a[1], b[1]).resize((64, 64), Image.BOX).getdata()) > 24


# ---------------------------------------------------------------- one job

class Moved(Exception):
    """The Doc changed since it was read; nothing was applied."""


def revision(s, doc):
    """The Doc's revision now: it changes with every edit at once. (Drive's modification time lags by a minute.)"""
    return gdoc.call(s, 'GET', f'https://docs.googleapis.com/v1/documents/{doc}', params={'fields': 'revisionId'}).json()['revisionId']


class Job:
    def __init__(self, cfg, args):
        """cfg: the path of a job file, or the job itself as a dict."""
        self.path = None if isinstance(cfg, dict) else cfg
        self.cfg = cfg if isinstance(cfg, dict) else load(cfg)
        self.args = args
        self.doc = self.cfg['doc']
        self.hl = self.cfg.get('highlight', 'light')
        if self.hl not in ('pure', 'light', 'keep'): raise Problem('highlight is "pure", "light" or "keep"')
        self.work = Path(args.work or gdoc.HOME / 'runs') / self.doc
        self.work.mkdir(parents=True, exist_ok=True)
        self.lines = []
        self.sent = collections.Counter()
        self.reads = 0
        self.t0 = self.t1 = time.time()
        self.times = []
        self.touched, self.swapped, self.swap_words, self.small = [], set(), [], {}
        self.seen = set(self.cfg['knownEmphasis']) if self.cfg.get('knownEmphasis') is not None else None
        self.keep = False
        self.names, self.dead, self.marks, self.loose = {}, {}, {}, set()
        self.known = self.cfg.setdefault('knownPictures', {})     # {picture_key of a picture in the live Doc: the scratch picture it shows}
        for k in [k for k in self.known if '/' not in k]: del self.known[k]      # kept by ID alone before 1.1.1: which tab is not known, so they are compared again

    def say(self, *a): self.lines.append(' '.join(str(x) for x in a))

    def lap(self, what):
        self.times.append(f'{what} {time.time() - self.t1:.0f} s'); self.t1 = time.time()

    # ---- Google

    def read(self, doc):
        self.reads += 1
        if doc == self.doc: self.reused = False
        return gdoc.call(self.s, 'GET', f'https://docs.googleapis.com/v1/documents/{doc}',
                         params={'includeTabsContent': 'true', 'prettyPrint': 'false'}).json()

    def drive(self, path='', **params):
        return gdoc.call(self.s, 'GET', f'https://www.googleapis.com/drive/v3/files/{path}', params=dict(params, supportsAllDrives='true')).json()

    def read_live(self):
        """The live Doc; for a Doc of ours that nobody touched since the last run, the read kept from then."""
        self.reused, self.known_pages, self.last, kept = False, {}, None, self.work / 'last.json'
        if self.args.cmd == 'apply' and self.cfg.get('baseline') and not kept.exists() and not self.unfinished.exists():
            raise Problem('first run for this Doc on this computer: run the preview first and read its list, so that edits made in the Doc are not lost')
        if self.args.cmd != 'check' and kept.exists():
            d = load(kept)
            now = self.cfg['revision'].result() if self.cfg.get('revision') else revision(self.s, self.doc)
            if d['content']['revisionId'] == now:
                self.known_pages = d.get('pages', {})
                if self.cfg.get('reuseRead'): self.reused = True; return d['content']
            self.last = d['content']
        if self.cfg.get('live'): return self.cfg['live']     # read a moment ago by the caller
        return self.read(self.doc)

    def keep_live(self):
        store(self.work / 'last.json', {'content': self.live, 'pages': self.known_pages})

    def scratch(self, ref):
        if ref in self.cfg.get('built', {}): return self.cfg['built'][ref]
        if not str(ref).endswith('.json'): return self.read(ref)
        d = load(Path(self.path).parent / ref if self.path else ref)
        return d.get('content', d)

    def send(self, phase, reqs, read=True):
        """Send guarded by the revision of the last read. One batch is applied as a whole or not at all."""
        rev = self.live['revisionId']
        for b in gdoc.batches(reqs, 3000000):
            body = {'requests': b, 'writeControl': {'requiredRevisionId': rev}}
            url, busy = f'https://docs.googleapis.com/v1/documents/{self.doc}:batchUpdate', False
            for wait in (0, 4, 10):
                time.sleep(wait)
                try: r = self.s.request('POST', url, timeout=300, json=body)
                except IOError:                           # it may have arrived: never send it twice
                    if not self.sent: self.stopped_here()
                    raise Problem(f'the connection to Google dropped while the {phase} edits were on their way, so they may have gone in. Run the same command again: it looks first, then finishes')
                if r.status_code not in (429, 500, 502, 503): break
                busy = busy or r.status_code != 429
            if r.status_code >= 400:
                msg = r.json().get('error', {}).get('message', r.text[:400]) if r.headers.get('content-type', '').startswith('application/json') else r.text[:400]
                if 'revision' in msg.lower() and not busy and not self.sent: raise Moved(msg)
                bad = re.search(r'requests\[(\d+)\]', msg)
                detail = ' | request: ' + json.dumps(b[int(bad.group(1))], ensure_ascii=False)[:300] if bad else ''
                raise Problem(f'Google refused the {phase} edits ({r.status_code}): {msg}{detail}. '
                              + ('Google was busy first, so the batch may have gone in. ' if busy else 'That batch was not applied. ')
                              + 'Run the same command again: it finishes from where this one stopped.')
            rev = r.json()['writeControl']['requiredRevisionId']
            if not self.sent: self.stopped_here()
            self.sent[phase] += len(b)
        if read: self.live = self.read(self.doc)
        else: self.live = dict(self.live, revisionId=rev)

    def stopped_here(self):
        """What the next run needs, should this one not reach its end."""
        store(self.unfinished, {'pre': str(self.pre_file), 'dead': self.dead, 'marks': self.marks})

    def pdf_file(self, tab, rev): return self.work / f'{tab}-{hashlib.sha1(rev.encode()).hexdigest()[:12]}.pdf'

    def export(self, tab, rev, waits=(0, 5, 15, 30, 60)):
        """The PDF of one tab. Google refuses the fourth or so in a row for a while."""
        f = self.pdf_file(tab, rev)
        if f.exists(): return f
        for wait in waits:
            time.sleep(wait)
            r = self.s.get(f'https://docs.google.com/document/d/{self.doc}/export', params={'format': 'pdf', 'tab': tab}, timeout=300)
            if r.status_code == 200 and r.content[:4] == b'%PDF':
                f.write_bytes(r.content); return f
            if r.status_code not in (429, 500, 502, 503): break
        return None

    def whole(self, rev):
        """{tab: Pdf} from one PDF of the whole Doc; {} when Google refuses it or the tabs cannot be told apart."""
        f = self.pdf_file('all', rev)
        if not f.exists():
            r = self.s.get(f'https://www.googleapis.com/drive/v3/files/{self.doc}/export', params={'mimeType': 'application/pdf'}, timeout=300)
            if r.status_code != 200 or r.content[:4] != b'%PDF': return {}
            f.write_bytes(r.content)
        tabs, pages, pics = list(walk_tabs(self.live['tabs'])), pdf_pages(f), picture_pages(f)
        starts = tab_starts(pages, [first_words(t) for t in tabs])
        if starts is None: return {}
        return {t['tabProperties']['tabId']: Pdf(f, a, pages[a:b], {n - a for n in pics if a < n <= b}) for t, a, b in zip(tabs, starts, starts[1:] + [len(pages)])}

    def pdfs(self, tabs, rev):
        """{tab: Pdf, or None when Google refused}: one PDF for the whole Doc when more than two tabs are needed."""
        out = self.whole(rev) if len(tabs) > 2 else {}
        tried = len(tabs) > 2
        for t in tabs:
            if t in out: continue
            f = self.export(t, rev, (0,))
            if f is None and not tried: tried = True; out.update(self.whole(rev))
            if t in out: continue
            f = f or self.export(t, rev)
            out[t] = Pdf(f, 0, pdf_pages(f), picture_pages(f)) if f else None
        return {t: out[t] for t in tabs}

    def findings(self, tab, p): return [re.sub(r'page \d+ ', '', x) for x in page_findings(tab, p.pages, p.pictures)]

    # ---- planning

    def sections(self, live, pre=None, tabs=None):
        """The sections, per tab from the bottom up."""
        secs = [Section(c, live, self.scratches[c['scratch']], self.hl, pre) for c in self.cfg['sections'] if tabs is None or c['tab'] in tabs]
        by_tab = collections.defaultdict(list)
        for s in secs: s.seen, s.keep, s.known = self.seen, self.keep, self.known; by_tab[s.tab].append(s)
        if any(s.exact for s in secs):
            heads, self.loose = {}, set()
            for t in walk_tabs(live['tabs']):
                for i, _, words in headings(t):
                    if i: heads.setdefault((t['tabProperties']['tabId'], words), i)
            for s in secs: s.aim = lambda link, tab=s.tab: self.aim(link, heads, tab)
        for tab, ss in by_tab.items():
            ss.sort(key=lambda s: -s.start)
            for a, b in zip(ss, ss[1:]):
                if b.end > a.start: raise Problem(f'sections {b.name} and {a.name} overlap in tab {tab}')
        return [s for ss in by_tab.values() for s in ss]

    def aim(self, link, heads, tab):
        """Where a link leads in the live Doc. A heading that was typed again has a new ID, and a bookmark that stood in
        text typed again is gone: the link goes to the heading with those words. None while there is no such heading."""
        kind = next((k for k in ('heading', 'bookmark') if k in link), None)
        if not kind: return link
        i, tab = link[kind]['id'], link[kind].get('tabId', tab)
        if kind == 'heading' and i in heads.values() or kind == 'bookmark' and i not in self.dead: return link
        words = self.dead[i] if kind == 'bookmark' else self.names.get(i)
        if (tab, words) in heads: return {'heading': {'id': heads[(tab, words)], 'tabId': tab}}
        self.loose.add(words or i)

    def find_places(self, secs):
        """What `aim` needs: the words of every heading, and the bookmarks this run takes away with their text."""
        for doc in [self.live, *self.scratches.values()]:
            for t in walk_tabs(doc['tabs']): self.names.update({i: words for i, _, words in headings(t) if i})
        linked = {(s.cfg['scratch'], s.cfg.get('scratchTab'), i) for s in secs if s.exact for i in linked_bookmarks(s.SU)}
        gone = {plain_words(ptext(s.LU[li])) for s in secs if s.exact for li, si in s.pairs() if li is not None and si is None and 'paragraph' in s.LU[li]} - {''}
        if linked and gone and self.cfg.get('marks'):
            self.marks = dict(self.cfg['marks'](sorted({t for _, t, _ in linked})), **self.marks)      # {bookmark: (words of its paragraph, heading at or above it)}
            self.dead |= {i: self.marks[i][1] for _, _, i in linked if i in self.marks and plain_words(self.marks[i][0]) in gone}

    def body(self, doc, tab): return tab_of(doc, tab)['documentTab']['body']['content']

    def picture_pairs(self, secs):
        """[(section, live element, scratch name, place in the scratch)] for the pictures both sides have."""
        out = []
        for s in secs:
            for li, si in s.pairs():
                if li is None or si is None or 'paragraph' not in s.LU[li] or 'paragraph' not in s.SU[si]: continue
                a, b = ([r for r in e['paragraph']['elements'] if 'inlineObjectElement' in r] for e in (s.LU[li], s.SU[si]))
                if len(a) == len(b): out += [(s, x, y['inlineObjectElement']['inlineObjectId'], si) for x, y in zip(a, b)]
        return out

    def unknown_pictures(self, secs):
        return [t for t in self.picture_pairs(secs) if self.known.get(picture_key(t[0].tab, t[1]['inlineObjectElement']['inlineObjectId'])) != t[2]]

    def renew(self, secs, names):
        """Working links for the scratch pictures that are compared or put in."""
        for s in secs:
            for li, si in s.pairs():
                if si is None or 'paragraph' not in s.SU[si]: continue
                n = [r['inlineObjectElement']['inlineObjectId'] for r in s.SU[si]['paragraph']['elements'] if 'inlineObjectElement' in r]
                if li is None or ptext(s.LU[li]).count(OBJ) != len(n): names = names | set(n)
        if not names or not self.cfg.get('freshPictures'): return
        for now in (False, True):          # a link can stop working before its time: try each, and renew those that fail
            fresh = self.cfg['freshPictures'](names, now)
            for d in self.scratches.values(): d['tabs'][0]['documentTab']['inlineObjects'].update(fresh)
            links = {n: o['inlineObjectProperties']['embeddedObject']['imageProperties']['contentUri'] for n, o in fresh.items()}
            self.fetch(links.values())
            names = {n for n, u in links.items() if not self.small[u]}
            if not names: return
        raise Problem('Google does not hand out the new pictures; run this again in a minute')

    def fetch(self, links):
        links = [u for u in dict.fromkeys(links) if not self.small.get(u)]
        with concurrent.futures.ThreadPoolExecutor(8) as ex: self.small.update(zip(links, ex.map(picture, links)))

    def plan_pictures(self, secs, verify=False):
        """Requests that swap the pictures that changed: [(name, requests)]. A picture this tool put in or compared
        before is known by its file; the others, and all of them to verify, are compared by what they show."""
        name = lambda x: x['inlineObjectElement']['inlineObjectId']
        emb = lambda o: o['inlineObjectProperties']['embeddedObject']
        uri = lambda o: emb(o)['imageProperties']['contentUri']
        todo, changed = self.unknown_pictures(secs), []
        if todo:
            try: import PIL
            except ImportError: raise Problem('comparing pictures needs Pillow: run "google_doc.py setup"')
            self.fetch(uri(s.T['inlineObjects'][name(x)]) for s, x, _, _ in todo)
            local = self.cfg.get('pictureFile', lambda y: None)       # the file itself, where the caller has it
            for s, x, y, si in todo:
                if y not in self.small and local(y): self.small[y] = picture_in(local(y))
            self.fetch(uri(s.S['inlineObjects'][y]) for s, _, y, _ in todo if y not in self.small)
        for s, x, y, si in sorted(todo, key=lambda t: -t[1]['startIndex']):
            old, new = self.small[uri(s.T['inlineObjects'][name(x)])], self.small.get(y) or self.small[uri(s.S['inlineObjects'][y])]
            if not old or not new: raise Problem('Google does not hand out some of the pictures; run this again')
            k = picture_key(s.tab, name(x))
            if (verify or k not in self.known) and not pictures_differ(old, new): self.known[k] = y
            else: changed.append((s, x, y, si, old, new))
        if self.args.cmd == 'apply' and not verify: self.renew(secs, {t[2] for t in changed})
        out = []
        for s, x, y, si, old, new in changed:
            so = s.S['inlineObjects'][y]
            after = next((ptext(e).strip() for e in s.SU[si + 1:si + 4] if 'paragraph' in e and ptext(e).strip()), '')
            self.swapped.add(s.tab); self.swap_words.append((s.tab, after))
            label = f'{s.name}: picture above "{after[:50]}"'
            if abs(old[0][0] / old[0][1] - new[0][0] / new[0][1]) <= 0.02:
                out.append((label, [{'replaceImage': {'imageObjectId': name(x), 'uri': uri(so), 'imageReplaceMethod': 'CENTER_CROP', 'tabId': s.tab}}]))
            else:
                size = emb(so)['size']; i = x['startIndex']
                out.append((label + ' (new shape)', [{'insertInlineImage': {'location': s.loc(i), 'uri': uri(so), 'objectSize': {'width': size['width'], 'height': size['height']}}},
                                                     {'deleteContentRange': {'range': s.rng(i + 1, i + 2)}}]))
        return out

    def plan_frames(self):
        """Header and footer requests per tab, when the job asks for them."""
        out = {}
        if self.cfg.get('frames'):
            for c in self.cfg['sections']:
                if c['tab'] not in out:
                    out[c['tab']] = frame_plan(tab_of(self.live, c['tab']), tab_of(self.scratches[c['scratch']], c.get('scratchTab')))
        return {t: r for t, r in out.items() if r}

    def plan_all(self, secs, pre):
        """Text and formatting of these sections as one list of requests, and the Doc as it will be after them."""
        tabs = list(dict.fromkeys(s.tab for s in secs))
        start = {t: copy.deepcopy(self.body(self.live, t)) for t in tabs}
        for t in tabs:
            if place_all(copy.deepcopy(start[t])) != start[t]: raise Unsure(f'the positions in tab {t} do not follow the known pattern')
        reqs, doc = [], with_content(self.live, start)
        for t in tabs:
            after = {}
            for s in self.sections(doc, None, {t}):
                r, done = s.structure(); reqs += r; after.update(done)
            if after: start[t] = place_all([after.get(id(e), e) for e in start[t]])
        doc = with_content(self.live, start)
        end = {}
        for t in tabs:
            secs = self.sections(doc, None, {t})
            for s in secs: reqs += s.plan_text()
            end[t] = place_all([copy.deepcopy(e) for e in apply_moves(start[t], secs)])
        doc = with_content(self.live, end)
        for s in self.sections(doc, pre, set(tabs)):
            if not s.text_equal(): raise Unsure(f'{s.name}: the planned text does not come out equal')
            reqs += s.plan_style()[0]
        return reqs, doc

    def step_by_step(self, pre):
        """The careful way: read the Doc again after every kind of edit. Used when plan_all cannot."""
        for phase in ('structure', 'text', 'text'):
            secs = self.sections(self.live, pre)
            reqs = [q for s in secs for q in (s.structure()[0] if phase == 'structure' else s.plan_text())]
            if reqs: self.send(phase, reqs)
        left = [s.name for s in self.sections(self.live, pre) if not s.text_equal()]
        if left: raise Problem('text still differs after the edits in: ' + ', '.join(left))

    def outside(self, pre, tabs):
        """Blocks outside the sections that are not as before: there should be none."""
        out = []
        def bare(e):
            if isinstance(e, dict): return {k: bare(v) for k, v in e.items() if k not in ('startIndex', 'endIndex')}
            return [bare(v) for v in e] if isinstance(e, list) else e
        for t in walk_tabs(pre['tabs']):
            tid = t['tabProperties']['tabId']
            a, b = t['documentTab']['body']['content'], self.body(self.live, tid)
            if tid not in tabs:
                if bare(a) != bare(b): out.append(f'tab {t["tabProperties"]["title"]}')
                continue
            inside = [set(), set()]
            for s in self.sections(pre, None, {tid}): inside[0] |= {id(e) for e in s.full if s.start <= e.get('startIndex', 0) < s.end}
            for s in self.sections(self.live, None, {tid}): inside[1] |= {id(e) for e in s.full if s.start <= e.get('startIndex', 0) < s.end}
            rest = [[bare(e) for e in c if id(e) not in i and 'tableOfContents' not in e and not is_blank(e)] for c, i in zip((a, b), inside)]
            if rest[0] != rest[1]: out.append(f'tab {t["tabProperties"]["title"]}, outside the sections')
        return out

    def by_others(self, secs):
        """Blocks that somebody changed in the Doc since the last run and that this run would change back."""
        if not self.last: return []
        out, tabs = [], {t['tabProperties']['tabId'] for t in walk_tabs(self.last['tabs'])}
        for s in secs:
            if s.tab not in tabs: continue
            had, now = ({full_key(e) for e in self.body(d, s.tab)} for d in (self.last, self.live))
            for li, si in s.pairs():
                L, S = (s.LU[li] if li is not None else None), (s.SU[si] if si is not None else None)
                if L is not None and S is not None and full_key(L) == full_key(S): continue
                if L is not None and suggestions(L): continue              # reported as a suggestion
                if L is not None and not is_blank(L) and full_key(L) not in had: out.append(f'{s.name}: in the Doc now: {short(L)}')
                elif L is None and not is_blank(S) and full_key(S) in had - now: out.append(f'{s.name}: taken out of the Doc: {short(S)}')
        return out

    def comments_on(self, secs):
        """Open comments whose words are in a block that changes."""
        token, hit = None, []
        changed = [ptext(L) if 'paragraph' in L else full_key(L) for s in secs for li, si in s.pairs() if li is not None
                   for L in [s.LU[li]] if si is None or full_key(L) != full_key(s.SU[si])]
        while True:
            r = self.drive(f'{self.doc}/comments', pageSize=100, fields='nextPageToken,comments(resolved,author(displayName),content,quotedFileContent(value))',
                           **({'pageToken': token} if token else {}))
            for c in r.get('comments', []):
                q = html.unescape(c.get('quotedFileContent', {}).get('value', '')).strip()
                if not c.get('resolved') and q and any(q in x for x in changed): hit.append(f'{c["author"]["displayName"]}, on "{q[:50]}": {c["content"][:70]}')
            token = r.get('nextPageToken')
            if not token: return hit

    # ---- the run

    def run(self):
        mode = self.args.cmd
        self.s = gdoc.session(write=mode == 'apply')
        self.unfinished = self.work / 'unfinished.json'
        refs = sorted({str(c['scratch']) for c in self.cfg['sections']})
        for c in self.cfg['sections']: c['scratch'] = str(c['scratch'])
        with concurrent.futures.ThreadPoolExecutor(4) as ex:
            f_live = ex.submit(self.read_live)
            f_scr = {r: ex.submit(self.scratch, r) for r in refs}
            f_shared = ex.submit(self.read_by_others) if mode == 'apply' else None
            self.live = f_live.result()
            self.scratches = {r: f.result() for r, f in f_scr.items()}
            if f_shared and f_shared.result() and not (getattr(self.args, 'shared', False) or self.cfg.get('shared')):
                raise Problem('this is the copy that other people read. Add --shared once its owner has said that it may change')
        self.lap('read')
        self.say(f'Doc: {self.live.get("title")} ({self.doc})')
        try: return self.go(mode)
        except Moved:
            if not self.reused: raise Problem('somebody edited the Doc during this run. Nothing was changed; run it again')
            (self.work / 'last.json').unlink()             # the kept read was out of date: start again from a new one
            self.live = self.read(self.doc); self.reused = False
            self.lines = self.lines[:1]
            return self.go(mode)

    def read_by_others(self):
        if 'external' in self.cfg: return self.cfg['external']      # the caller has just listed the folders
        marks = [m.lower() for m in gdoc.settings()['sharedFolders']]
        at = self.doc
        for _ in range(12):
            f = self.drive(at, fields='name,parents')
            if any(f['name'].lower().startswith(m) for m in marks): return True
            if not f.get('parents'): return False
            at = f['parents'][0]
        return False

    def go(self, mode):
        self.pre_file = self.work / f'pre-{hashlib.sha1(self.live["revisionId"].encode()).hexdigest()[:12]}.json'
        given = self.args.pre
        if mode == 'apply' and not given and self.unfinished.exists():
            left = load(self.unfinished); given = left['pre']; self.dead, self.marks = left.get('dead', {}), left.get('marks', {})
            self.say('  An earlier run stopped half-way; this one finishes it.')
        if given:
            self.pre_file = Path(given)
            pre = load(given); pre = pre.get('content', pre)
        else:
            pre = self.live
            if mode == 'apply': store(self.pre_file, {'content': pre})
        tabs = list(dict.fromkeys(c['tab'] for c in self.cfg['sections']))
        self.keep = bool(self.cfg.get('version')) and self.cfg['version'] in frame_words(tab_of(pre, tabs[0]))
        secs = self.sections(self.live, pre)
        order = lambda ss: sorted(ss, key=lambda s: (tabs.index(s.tab), s.start))
        busy = {s.tab for s in secs if s.changes()}
        checks = not self.args.no_pages and bool(shutil.which('pdftotext'))
        if self.reused and self.cfg.get('pictures', True) and self.unknown_pictures(secs): raise Moved('the links to the pictures in a kept read no longer work')
        unknown = [t for t in tabs if t in busy and (t not in self.known_pages or len(self.known_pages[t]) < 3 and 'contentsPageOffset' not in self.cfg)]
        pool = concurrent.futures.ThreadPoolExecutor(2)
        before = pool.submit(self.pdfs, unknown, pre['revisionId']) if mode == 'apply' and checks and unknown and not given else None
        places = pool.submit(self.find_places, secs) if any(s.exact for s in secs) and mode == 'apply' else None
        frames = self.plan_frames()
        swaps = self.plan_pictures(secs) if self.cfg.get('pictures', True) else []
        limit = None if self.args.all else 12
        for s in order(secs):
            ch = s.changes()
            c = collections.Counter(t for t, _ in ch)
            if not ch and self.cfg.get('quiet'): continue
            self.say(f'  {s.name} [{s.tab}]: {len(s.SU)} blocks; {c["edit"]} edited, {c["add"]} added, {c["remove"]} removed')
            for t, x in ch[:limit]: self.say(f'    {t:6s} {x}')
            if limit and len(ch) > limit: self.say(f'    … {len(ch) - limit} more (--all lists them)')
        if busy and mode != 'check':
            said, gone = md.report([x for s in secs for x in doc_pieces(s.LU)], [x for s in secs for x in doc_pieces(s.SU)], words=False)
            for x in said: self.say('  ' + x)
        for name, _ in swaps: self.say(f'  {name} changed')
        if frames: self.say(f'  headers and footers change in {len(frames)} tabs')
        others = self.by_others(secs) if not given else []
        for x in others: self.say(f'  EDITED BY SOMEBODY since the last run, {x}')
        if others and mode == 'apply' and not getattr(self.args, 'overwrite', False):
            raise Problem('nothing was changed. Put these edits into the source first, or run with --overwrite to replace them')
        waiting = [short(s.LU[li], 60) for s in secs for li, si in s.pairs() if li is not None
                   and (si is None or full_key(s.LU[li]) != full_key(s.SU[si])) and suggestions(s.LU[li])]
        for x in waiting: self.say(f'  SUGGESTION WAITING in a block that would change: {x}')
        if waiting and mode == 'apply': raise Problem('accept or reject the suggested edits above first; this run would have removed them')
        if busy and mode != 'check':
            for x in self.comments_on([s for s in secs if s.changes()]): self.say(f'  open comment in changed text: {x}')

        styled, repaged = [], set()          # tabs where the words stay and only the formatting changes
        if mode == 'apply':
            for s in secs:
                if not s.text_equal() or s.exact and s.changes(): continue        # a heading can need typing again for its number
                reqs, diffs = s.plan_style(); s.samples = []
                if not reqs: continue
                styled.append(s)
                light = all(k.startswith('highlight.') for k in diffs)
                if not light: repaged.add(s.tab)
                for x in s.emphasis[:6]: self.say(f'  {s.name}: bold or italic changes in {x}')
                if not s.changes(): self.say(f'  {s.name} [{s.tab}]: only ' + ('highlights' if light else 'formatting') + f' change, in {sum(diffs.values())} places')
        pages_before, stale = {}, False
        if mode == 'apply':
            self.lap('plan')
            work = [s for s in secs if s.changes() and s not in styled]
            if before:
                for t, p in before.result().items():
                    if p: self.known_pages[t] = [len(p.pages), self.findings(tab_of(pre, t), p), page_offset(tab_of(pre, t), p.pages)]
                self.lap('PDF before')
            pages_before = dict(self.known_pages)
            extra = [q for _, r in swaps for q in r] + [q for r in frames.values() for q in r]
            planned = None
            if (work or styled) and not getattr(self.args, 'careful', False):
                try:
                    if places: places.result(); self.lap('links')
                    planned = self.plan_all(work + styled, pre)
                except Unsure as e:
                    if any(s.exact for s in secs): raise Problem(f'nothing was changed: {e}')
                    self.say(f'  going step by step: {e}')
            if planned:
                if extra + planned[0]:
                    try: self.send('text and formatting', extra + planned[0], read=False)
                    except Problem as e:                  # one more bookmark went with the text than expected
                        if 'bookmark ID' not in str(e) or not self.marks or self.sent: raise
                        self.dead = {i: w for i, (_, w) in self.marks.items()}
                        planned = self.plan_all(work + styled, pre); self.send('text and formatting', extra + planned[0], read=False)
                    stale = True
            else:
                if extra: self.send('pictures, headers and footers', extra)
                if work or styled: self.step_by_step(pre)
            self.lap('edit')
        paged = busy | repaged | self.swapped          # highlights alone do not move the text on the pages
        busy |= {s.tab for s in styled} | self.swapped
        self.touched = [t for t in tabs if t in busy]

        # contents list and pages, tab by tab
        ok, state, look = True, {}, [t for t in tabs if mode == 'check' or t in paged]
        if mode != 'plan' and not self.args.no_pages and look:
            if not shutil.which('pdftotext'):
                ok = False; self.say('  PAGES NOT CHECKED (pdftotext is not installed)')
            else:
                need = look
                for attempt in range(4):
                    p = pool.submit(self.pdfs, need, self.live['revisionId'])
                    if stale: self.live = self.read(self.doc); stale = False      # while Google makes the PDF
                    got, reqs, grew = p.result(), [], []
                    for t in need:
                        if got[t] is None: state[t] = None; continue
                        r, notes = contents_plan(tab_of(self.live, t), tab_of(pre, t), got[t].pages, self.offset(t))
                        told = state[t][1] if state.get(t) else []
                        state[t] = (got[t], told + [x for x in notes if x not in told])
                        reqs += r
                        if any('updateTextStyle' in q for q in r): grew.append(t)
                    if reqs and mode == 'check': ok = False
                    if not reqs or mode == 'check': break
                    self.send('contents list', reqs, read=False); stale = True
                    need = grew                             # page numbers only: the pages stay as they are
                    if not need: break
                else: ok = False
                self.lap('read back, PDF and contents list')
        if stale: self.live = self.read(self.doc); self.lap('last read')

        # compare with the scratch, and put right what differs
        checked = secs
        if mode == 'apply' and self.sent:
            for _ in (1, 2):
                checked = self.sections(self.live, pre, busy) if busy else []
                bad = [s.name for s in checked if not s.text_equal()]
                if bad: raise Problem('the text is not as planned in: ' + ', '.join(bad) + f'. The Doc before the run is in {self.pre_file}')
                reqs = [q for s in checked for q in s.plan_style()[0]]
                if not reqs: break
                self.send('formatting', reqs)
            for s in checked: s.samples = []
            wrong = self.outside(pre, busy)
            if wrong: ok = False; self.say('  CHANGED OUTSIDE THE PLAN: ' + '; '.join(wrong) + f'. The Doc before the run is in {self.pre_file}')
            if self.plan_frames(): ok = False; self.say('  headers or footers still differ')
            if self.dead: self.say(f'  {len(self.dead)} bookmarks went with text that was typed again; links to them lead to the headings now')
            if self.loose: self.say('  LINKS LEFT OUT, because no heading has these words: ' + ', '.join(sorted(map(str, self.loose))[:6]))
            if busy and self.cfg.get('pictures', True):
                for name, _ in self.plan_pictures(self.sections(self.live, None, busy), verify=True): ok = False; self.say(f'  {name}: STILL DIFFERS')
        for s in order(checked):
            if not s.text_equal():
                ok = False
                if mode != 'plan': self.say(f'  {s.name}: TEXT DIFFERS')
                continue
            _, diffs = s.plan_style()
            if diffs:
                ok = False
                self.say(f'  {s.name}: text equal; formatting differs: ' + ', '.join(f'{k} {v}' for k, v in sorted(diffs.items())))
                for x in s.samples[:None if self.args.all else 4]: self.say(f'    {x}')
            elif mode != 'plan' and not (self.cfg.get('quiet') and mode == 'check'): self.say(f'  {s.name}: text, formatting and highlights equal')
        for s in secs if mode == 'plan' else order(checked) + [s for s in styled if s not in checked and s.tab not in busy]:
            if s.by_hand: self.say(f'  {s.name}: bold or italic set in the Doc and not in the wanted form, or the other way round; left as it is in {len(s.by_hand)} places: ' + '; '.join(s.by_hand[:3]))
        if ok: self.cfg['builtEmphasis'] = sorted(set().union(*(s.emphasis_marks() for s in secs)))
        if mode == 'plan':
            ok = ok and not swaps and not frames
            self.say('Nothing to do.' if ok else 'Plan only; nothing was sent.')
            if self.cfg.get('baseline') and not self.reused and not others: self.keep_live()     # what later edits by others are told from
            self.lap('compare'); self.timing()
            return ok
        if swaps and mode == 'check': ok = False
        for t in look if state else []:
            title = tab_of(self.live, t)['tabProperties']['title'][:40]
            if state[t] is None: ok = False; self.say(f'  {title}: PAGES NOT CHECKED (Google refused the PDF export); run "check" later'); continue
            p, notes = state[t]; pages = p.pages
            for x in notes: self.say(f'  {title}: {x}')
            n0, old = pages_before.get(t, (len(pages), []))[:2]
            finds = [x + (' (also before this run)' if re.sub(r'page \d+ ', '', x) in old else '') for x in page_findings(tab_of(self.live, t), pages, p.pictures)]
            self.known_pages[t] = [len(pages), self.findings(tab_of(self.live, t), p), self.offset(t)]
            self.say(f'  {title}: {len(pages)} pages{f" (was {n0})" if n0 != len(pages) else ""}; ' + (f'{len(finds)} page findings' if finds else 'no page findings'))
            for x in finds[:10]: self.say(f'    {x}')
        if mode == 'apply':
            self.pages(state, secs)
            if ok: self.unfinished.unlink(missing_ok=True); self.keep_live()
            for f in sorted(self.work.glob('*.pdf'), key=lambda f: -f.stat().st_mtime)[12:]: f.unlink()
            for f in sorted(self.work.glob('pre-*.json'), key=lambda f: -f.stat().st_mtime)[5:]: f.unlink()
        if self.sent: self.say('  sent: ' + ', '.join(f'{k} {v}' for k, v in self.sent.items()) + f' requests; revision {self.live["revisionId"][-12:]}')
        self.lap('compare'); self.timing()
        self.say(('OK' if ok else 'DIFFERENCES REMAIN') + f' in {time.time() - self.t0:.0f} s, {self.reads} reads')
        return ok

    def offset(self, t):
        """What to add to a PDF page to get the page number the contents list prints."""
        known = self.known_pages.get(t, [])
        return self.cfg.get('contentsPageOffset', known[2] if len(known) > 2 else 0)

    def timing(self): self.say('  time: ' + ', '.join(self.times))

    def pages(self, state, secs):
        """Pictures of the pages that hold changed text, so that they can be looked at."""
        out = self.work / 'changed-pages'
        shutil.rmtree(out, ignore_errors=True)
        if not shutil.which('pdftoppm'): return
        jobs = []
        for t, st in state.items():
            if st is None: continue
            squashed, hit = [squash(' '.join(p)) for p in st[0].pages], set()
            for tab, words in self.swap_words:
                if tab == t and len(squash(words)) > 5: hit |= {n for n, p in enumerate(squashed) if squash(words)[:45] in p}
            for s in secs:
                if s.tab != t: continue
                for li, si in s.pairs():
                    if si is None or (li is not None and full_key(s.LU[li]) == full_key(s.SU[si])): continue
                    e = s.SU[si]
                    if 'sectionBreak' in e: continue
                    bits = [ptext(e)] if 'paragraph' in e else [cell_text(c) for r in e['table']['tableRows'] for c in r['tableCells']]
                    if li is not None and 'table' in e:
                        old = {cell_text(c) for r in s.LU[li]['table']['tableRows'] for c in r['tableCells']}
                        bits = [x for x in bits if x not in old]
                    for x in bits:
                        k = squash(x)[:45]
                        if len(k) > 5: hit |= {n for n, p in enumerate(squashed) if k in p}
            jobs += [(t, n + 1, st[0]) for n in sorted(hit)]
        if not jobs: return
        out.mkdir()
        def draw(job):
            t, n, p = job
            subprocess.run(['pdftoppm', '-r', '70', '-png', '-f', str(p.first + n), '-l', str(p.first + n), '-singlefile', str(p.file), str(out / f'{t}-page-{n:02d}')], capture_output=True)
        with concurrent.futures.ThreadPoolExecutor(4) as ex: list(ex.map(draw, jobs[:24]))
        self.say(f'  pages with changes: ' + ', '.join(f'{t} p. {n}' for t, n, _ in jobs[:24]) + (' …' if len(jobs) > 24 else '') + f'; pictures in {out}')


def run_job(cfg, args):
    job, again = None, isinstance(cfg, dict) and cfg.pop('typeNumbers', None)
    try:
        job = Job(cfg, args)
        try: ok = job.run()
        except Field:                         # nothing was sent yet: the plan is made before anything goes out
            if not again: raise
            for d in cfg['built'].values():
                for t in walk_tabs(d['tabs']): t['documentTab'] = again(t)['documentTab']
            job.say('  Figure numbers that counted by themselves become plain digits, because a caption has to be typed again.')
            lines, job = job.lines, Job(cfg, args); job.lines = lines[-1:]; ok = job.run()
    except (Problem, SystemExit) as e:
        ok = False
        if job and job.times: job.say('  time: ' + ', '.join(job.times + [f'then {time.time() - job.t1:.0f} s']))
        (job.say if job else print)(f'STOPPED: {e}')
    return ok, (job.lines if job else [])
