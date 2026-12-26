"""A Google Doc tab as text that can be edited, and the edited text as the tab it should become.

One line is one paragraph, a list item or a table row; empty lines do not count. What a line does not show
(fonts, colours, spacing, cell shading) is not lost: a block whose line did not change is taken over from the
Doc as it is, a changed one keeps the look of the words around the change, and a new one looks like the
nearest block of its kind.

  ## Heading          <title> …  <subtitle> …        **bold**  *italic*  `code font`  <mark>highlight</mark>
  - item   1. step    two spaces per level           [words](https://…)
  | a | b |           a table; <p> starts a new paragraph in a cell
  <br>                a line break inside a paragraph
  <empty>             an empty paragraph             <new page> …     the paragraph starts a page
  <page break>  <section break portrait>  <section break landscape>  <contents list>
  <image ID>          a picture of the Doc           <image /path/new.png width=400>   a new one (points)
  <number 3>          a figure number that counts by itself; the digit is only shown
  <object …>          something text cannot show; it can be kept or removed
  <header> …  <footer> …                             at the top of the file
A backslash takes the meaning from the next sign: \\* \\| 1\\. \\#
"""
import collections, copy, difflib, hashlib, json, re

import lists as li
import sync_doc as sync
from sync_doc import OBJ, TOK, Problem

LIGHT = {'color': {'rgbColor': sync.HIGHLIGHT['light']}}
MONO = {'Roboto Mono', 'Courier New', 'Consolas', 'Menlo', 'Source Code Pro', 'JetBrains Mono', 'Courier'}
STYLE = dict({f'HEADING_{n}': '#' * n + ' ' for n in range(1, 7)}, TITLE='<title> ', SUBTITLE='<subtitle> ')
SIGN = {'number': '1. ', 'bullet': '- ', 'check': '- [ ] '}
TAG = re.compile(r'<(?:/?mark|br|p|empty|new page|page break|title|subtitle|header|footer|contents list|section break (?:portrait|landscape)|image [^<>]+|number(?: \d+)?|object [^<>]+)>')
TOKEN = re.compile(r'\\(.)|(\*\*|\*|`|</?mark>)|(<br>|<number(?: \d+)?>)|(<page break>|<image [^<>]+>|<object [^<>]+>)|(\[)|\]\(((?:\\.|[^()\\])*)\)|(.)', re.S)
FLAG = {'**': 'b', '*': 'i', '`': 'c', '<mark>': 'm', '</mark>': 'm'}
ORDER = [('c', '`', '`'), ('i', '*', '*'), ('b', '**', '**'), ('m', '<mark>', '</mark>')]

NUMBER = '\ue907'
Atom = collections.namedtuple('Atom', 'text flags link style')      # text: one character, or (key,) for a picture or object


def digest(x):
    def bare(v):
        if isinstance(v, dict): return {k: bare(w) for k, w in v.items() if k not in ('startIndex', 'endIndex')}
        return [bare(w) for w in v] if isinstance(v, list) else v
    return hashlib.sha1(json.dumps(bare(x), sort_keys=True).encode()).hexdigest()[:8]


def link_text(link):
    if 'url' in link: return re.sub(r'([()\\])', r'\\\1', link['url'])
    kind, v = next(iter(sorted(link.items())))
    return '#' + kind + ':' + (v if isinstance(v, str) else v.get('id', '') + ('@' + v['tabId'] if v.get('tabId') else ''))


class Tab:
    """What both directions need to know of a tab."""
    def __init__(self, tab):
        self.tab, self.doc = tab, tab['documentTab']
        self.lists = self.doc.get('lists', {})
        self.named = {x['namedStyleType']: x.get('textStyle', {}) for x in self.doc.get('namedStyles', {}).get('styles', [])}
        self.objects, self.links, self.count = {}, {}, counted(self.doc)
        self.units = sync.units(self.doc['body']['content'], True)
        self.lines = [self.unit(e) for e in self.units]
        self.frames = [(k, sid, n, p) for k in ('header', 'footer') for sid, seg in sorted(self.doc.get(k + 's', {}).items())
                       for n, p in enumerate(seg['content']) if 'paragraph' in p and sync.ptext(p).strip(OBJ + ' \n')]
        self.frame_lines = [f'<{k}> {self.inline(p)}' for k, _, _, p in self.frames]

    # ---- the Doc as text

    def atoms(self, p):
        """The characters and objects of a paragraph, its line end left out."""
        base = dict(self.named.get('NORMAL_TEXT', {}), **self.named.get(sync.named(p), {}))
        out = []
        for r in p['paragraph']['elements']:
            if 'textRun' in r:
                raw = r['textRun'].get('textStyle', {}); st = dict(base, **raw)
                fl = frozenset(f for f, on in (('b', st.get('bold')), ('i', st.get('italic')), ('m', sync.yellowish(st)),
                                               ('c', st.get('weightedFontFamily', {}).get('fontFamily') in MONO)) if on)
                l = raw.get('link'); name = link_text(l) if l else None
                if l: self.links[name] = l
                out += [Atom(ch, fl, name, raw) for ch in r['textRun']['content']]
            else:
                key = self.key(r); self.objects[key] = r
                out.append(Atom((key,), frozenset(), None, next(v for k, v in r.items() if not k.endswith('Index')).get('textStyle', {})))
        if out and out[-1].text == '\n': out.pop()
        if sync.named(p).startswith(('HEADING', 'TITLE')):              # a heading is bold anyway
            words = [a for a in out if isinstance(a.text, str) and a.text.strip()]
            if words and all('b' in a.flags for a in words): out = [a._replace(flags=a.flags - {'b'}) for a in out]
        return out

    def key(self, r):
        if 'inlineObjectElement' in r:
            i = r['inlineObjectElement']['inlineObjectId']
            size = self.doc.get('inlineObjects', {}).get(i, {}).get('inlineObjectProperties', {}).get('embeddedObject', {}).get('size', {})
            return f'<image {i}' + (f' {size["width"]["magnitude"]:.0f}x{size["height"]["magnitude"]:.0f}>' if size.get('width', {}).get('magnitude') else '>')
        if 'pageBreak' in r: return '<page break>'
        kind = next(k for k in r if not k.endswith('Index'))
        return f'<object {kind} {digest(r)}>'

    def inline(self, p): return spell(self.atoms(p), self.count.get(id(p), 0))

    def paragraph(self, p, cell=False):
        ps, b = p['paragraph']['paragraphStyle'], li.bullet(p)
        name = ps.get('namedStyleType', 'NORMAL_TEXT')
        text = self.inline(p)
        head = ('<new page> ' if ps.get('pageBreakBefore') and not cell else '') + STYLE.get(name, '')
        if b and not STYLE.get(name): head += '  ' * li.level(b) + SIGN[li.look(self.lists, b)]
        if not text: return (head + '<empty>') if head or not cell else ''
        if not text.strip(): text = '\\' + text                 # spaces only
        if not head: text = re.sub(r'^(\s*)(?=[-#]|<!--)' if cell else r'^(\s*)(?=[-#|]|<!--)', r'\1\\', re.sub(r'^(\s*\d+)(?=\. )', r'\1\\', text))
        return head + text

    def unit(self, e):
        if 'paragraph' in e: return self.paragraph(e)
        if 'sectionBreak' in e: return f'<section break {"landscape" if e["sectionBreak"]["sectionStyle"].get("flipPageOrientation") else "portrait"}>'
        if 'tableOfContents' in e: return '<contents list>'
        if 'table' not in e or any('paragraph' not in x for r in e['table']['tableRows'] for c in r['tableCells'] for x in c['content']):
            return f'<object {next(k for k in e if not k.endswith("Index"))} {digest(e)}>'
        rows = ['| ' + ' | '.join(self.cell(c) for c in r['tableCells']) + ' |' for r in e['table']['tableRows']]
        return '\n'.join([rows[0], '|' + '---|' * len(e['table']['tableRows'][0]['tableCells'])] + rows[1:])

    def cell(self, c): return '<p>'.join(self.paragraph(p, True).replace('|', '\\|') if '|' in sync.ptext(p) else self.paragraph(p, True) for p in c['content'])

    def text(self, title=''):
        out, last = [f'<!-- {title} -->'] if title else [], None
        out += self.frame_lines
        for l in self.lines:
            item = bool(re.match(r' *(?:- |\d+\. )', l))
            if not (item and last) and out: out.append('')
            out.append(l); last = item
        return '\n'.join(out) + '\n'


def counted(doc):
    """{id of a paragraph with a number that counts by itself: that number}. Each word before it has a count of its own."""
    out, at = {}, collections.Counter()
    for e in doc['body']['content']:
        for p in paragraphs(e):
            t = sync.ptext(p)
            if NUMBER in t: k = t[:t.index(NUMBER)].split()[-1:]; at[str(k)] += 1; out[id(p)] = at[str(k)]
    return out


def typed_numbers(tab):
    """The tab with those numbers as plain digits: text with such a number in it cannot be typed."""
    tab = copy.deepcopy(tab); at = counted(tab['documentTab'])
    for e in tab['documentTab']['body']['content']:
        for p in paragraphs(e):
            for r in p['paragraph']['elements'] if id(p) in at else ():
                if 'textRun' in r: r['textRun']['content'] = r['textRun']['content'].replace(NUMBER, str(at[id(p)])); r['endIndex'] = r['startIndex'] + sync.u16(r['textRun']['content'])
    sync.place_all(tab['documentTab']['body']['content'])
    return tab


SIGNS = r'(?:\*\*|\*|</?mark>)*'           # a number can be bold or highlighted by itself
CAPTION = re.compile(rf'^((?:<new page> )?(?:<mark>|\W)*(Figure|Table|Рисунок|Таблица) {SIGNS})(?:<number (\d+)>|(\d+))(?={SIGNS}[.:])')
NAMES = {'Figure': r'(?:Figures?|Fig\.)', 'Table': r'(?:Tables?)', 'Рисунок': r'(?:[Рр]исун\w+|[Рр]ис\.)', 'Таблица': r'(?:[Тт]аблиц\w*|[Тт]абл\.)'}


def renumber(old, new):
    """(the edited lines with figures and tables counted again, what to tell about it).

    References follow on lines that were not edited. In a new passage they follow the captions that came with it."""
    words = lambda l: re.sub(SIGNS, '', l)
    caps = lambda ls: [(m.group(2), int(m.group(3) or m.group(4)), words(l[m.end():]), n) for n, l in enumerate(ls) for m in [CAPTION.match(l)] if m]
    was, now, to, told, same = caps(old), caps(new), {}, [], {words(l) for l in old}
    passage, n = [], 0                                  # for every line the number of the new passage it is in
    for l in new:
        if words(l) in same and l != '<empty>': n += 1; passage.append(0)
        else: passage.append(n + 1)
    for word in sorted({c[0] for c in now}):
        had = {rest: n for w, n, rest, _ in was if w == word}
        mine = [c for c in now if c[0] == word]
        if not had or [n for w, n, _, _ in was if w == word] != list(range(1, 1 + len(had))):       # numbers with gaps are somebody's choice
            typed = [str(n) for _, n, _, at in mine if passage[at]]
            if typed: told.append(f'{word} {", ".join(typed)}: numbers left as they are typed')
            continue
        own = {}                                        # {(new passage, number its caption came with): number it gets}
        for known in (True, False):                     # a caption with its old words first: a new one may have been given its number
            for k, (_, n, rest, at) in enumerate(mine, 1):
                if (rest in had) == known and had.get(rest, n) <= len(had): to.setdefault((word, had.get(rest, n)), k)
                if passage[at]: own.setdefault((passage[at], n), k)
        for k, (_, _, _, at) in enumerate(mine, 1):
            new[at] = CAPTION.sub(lambda m: m.group(1) + (f'<number {k}>' if m.group(3) else str(k)), new[at])
        moved = {n: k for (w, n), k in to.items() if w == word and n != k}
        came = {n: k for (_, n), k in own.items() if n != k and n not in moved}
        if not moved and not came: continue
        ref, hit = re.compile(f'({NAMES[word]}[ \xa0]{SIGNS})(\\d+)(?![\\d.]*\\d)'), 0
        for at, l in enumerate(new):
            if CAPTION.match(l): continue
            follow = {n: k for (p, n), k in own.items() if p == passage[at]} if passage[at] else moved
            new[at] = ref.sub(lambda m: m.group(1) + str(follow.get(int(m.group(2)), m.group(2))), l); hit += new[at] != l
        every = sorted({**came, **moved}.items())
        told.append(f'{word} counted again: ' + ', '.join(f'{n}→{k}' for n, k in every[:12]) + (' …' if len(every) > 12 else '') + f'; {hit} lines that name them follow')
    return new, told


def bare(line): return re.sub(r'<number \d+>', '<number>', line)          # which number it shows does not matter


def spell(atoms, number=0):
    """The characters of a paragraph with their signs."""
    plain = ''.join(a.text if isinstance(a.text, str) else OBJ for a in atoms)
    tags = {m.start() for m in TAG.finditer(plain)}
    out, on, link = [], frozenset(), None
    def turn(new, to):
        nonlocal on, link
        for f, _, end in ORDER:
            if f in on and f not in new: out.append(end)
        if link is not None and to != link: out.append(f']({link})')
        if to is not None and to != link: out.append('[')
        for f, start, _ in reversed(ORDER):
            if f in new and f not in on: out.append(start)
        on, link = new, to
    for n, a in enumerate(atoms):
        if isinstance(a.text, tuple): turn(on, None if link is None else a.link); out.append(a.text[0]); continue
        turn(a.flags, a.link); ch = a.text
        if ch == '\x0b': out.append('<br>')
        elif ch == NUMBER: out.append(f'<number {number}>')
        elif ch in '\\*`' or n in tags or (ch == '(' and n and plain[n - 1] == ']') or (ch == '[' and link is not None): out.append('\\' + ch)
        else: out.append(ch)
    turn(frozenset(), None)
    return ''.join(out)


def read_line(text, where):
    """The characters and objects of an edited line."""
    out, on, at, open_at = [], set(), 0, None
    while at < len(text):
        m = TOKEN.match(text, at); at = m.end()
        esc, sign, br, obj, bra, to, ch = m.groups()
        if esc is not None or ch is not None: out.append([esc or ch, frozenset(on), None])
        elif br: out.append(['\x0b' if br == '<br>' else NUMBER, frozenset(on), None])
        elif obj: out.append([(obj,), frozenset(), None])
        elif sign:
            f = FLAG[sign]
            if sign in ('<mark>', '</mark>') and (sign == '<mark>') == (f in on): raise Problem(f'{sign} twice in a row: {where[:90]}')
            on ^= {f}
        elif bra:
            if re.match(r'(?:\\.|<[^<>]*>|[^\[\]\\])*\]\(', text[at:]): open_at = len(out)
            else: out.append(['[', frozenset(on), None])
        elif open_at is None: at = m.start() + 1; out.append([']', frozenset(on), None])
        else:
            for x in out[open_at:]: x[2] = to
            open_at = None
    if on: raise Problem(f'a sign without its partner ({", ".join(k for k, f in FLAG.items() if f in on and k != "</mark>")}; write \\* for a plain star): {where[:90]}')
    return [Atom(t, f, l, None) for t, f, l in out]


HEAD = re.compile(r'(<new page> )?(?:(#{1,6}) |<(title|subtitle)> |( *)(- \[ \] |- |\d+\. ))?')
Line = collections.namedtuple('Line', 'page name look level text')


def head(line):
    """How a line begins: (starts a page, named style, list sign, list level, the words)."""
    m = HEAD.match(line)
    name = f'HEADING_{len(m.group(2))}' if m.group(2) else m.group(3).upper() if m.group(3) else 'NORMAL_TEXT'
    look = m.group(5) and {'- [ ] ': 'check', '- ': 'bullet'}.get(m.group(5), 'number')
    text = line[m.end():]
    return Line(bool(m.group(1)), name, look, len(m.group(4) or '') // 2, '' if text == '<empty>' else text)


def cells_of(row):
    out, cur, at = [], '', 1
    row = row.rstrip()
    if not row.endswith('|') or row.endswith('\\|'): raise Problem(f'a table row must end with |: {row[:90]}')
    while at < len(row):
        if row[at] == '\\': cur += row[at:at + 2]; at += 2; continue
        if row[at] == '|': out.append(re.sub(r'^ | $', '', cur)); cur = ''
        else: cur += row[at]
        at += 1
    return [x.replace('\\|', '|') for x in out]


def units_of(text):
    """(header and footer lines, the blocks) of an edited file."""
    frames, out, rows = [], [], []
    def close():
        if rows:
            body = [r for r in rows if not re.fullmatch(r'[|:\s-]+', r) or '-' not in r]
            out.append('\n'.join([body[0], '|' + '---|' * len(cells_of(body[0]))] + body[1:])); rows.clear()
    for l in text.split('\n'):
        l = l.rstrip('\r')
        if l.startswith('|'): rows.append(l.rstrip()); continue
        close()
        if not l.strip() or l.startswith('<!--'): continue
        if re.match(r'(<<<<<<<|>>>>>>>|=======)', l): raise Problem(f'the text still has a place where two edits met: {l[:60]}')
        if l.startswith(('<header> ', '<footer> ')): frames.append(l)
        else: out.append(re.sub(r'^((?:<new page> )?\s*)\d+\. ', r'\g<1>1. ', l))
    close()
    return frames, out


# ---------------------------------------------------------------- edited text as Doc blocks

def words(atoms):
    """The characters as the pieces a change is told by: words, spaces, single signs, objects."""
    out, cur = [], ''
    def close():
        nonlocal cur
        out.extend((t, len(t)) for t in TOK.findall(cur)); cur = ''
    for a in atoms:
        if isinstance(a.text, str): cur += a.text
        else: close(); out.append((a.text[0], 1))
    close()
    return out


class Builder:
    def __init__(self, old, mark, pictures, others=()):
        """old: the Tab as the Doc has it. mark: highlight new words. pictures: {tag of a new picture: its inline object}.
        others: Tabs that blocks may have been taken from."""
        self.old, self.mark, self.pictures = old, mark, dict(pictures)
        self.elsewhere = {}                             # {line: (tab, block)}
        for o in others:
            for e, l in zip(o.units, o.lines): self.elsewhere.setdefault(bare(l), (o, e))
            for tag, r in o.objects.items():
                if tag.startswith('<image '): self.pictures.setdefault(tag, o.doc['inlineObjects'][r['inlineObjectElement']['inlineObjectId']])
        self.lists, self.new_lists, self.used = copy.deepcopy(old.lists), 0, {}
        self.moved = 0
        every = [p for e in old.units for p in paragraphs(e)]
        atoms = [a for p in every for a in old.atoms(p) if isinstance(a.text, str)]
        self.code = next((a.style for a in atoms if 'c' in a.flags), {'weightedFontFamily': {'fontFamily': 'Roboto Mono', 'weight': 400}})
        self.linked = next((a.style for a in atoms if a.link and 'm' not in a.flags), {'underline': True, 'foregroundColor': {'color': {'rgbColor': {'red': 0.067, 'green': 0.333, 'blue': 0.8}}}})

    # ---- one paragraph

    def style(self, src, a, new):
        """The text style of a character: that of its source, with what the line says differently."""
        st = copy.deepcopy(src.style)
        for f in src.flags ^ a.flags:
            on = f in a.flags
            if f == 'm': st.pop('backgroundColor', None); st.update({'backgroundColor': LIGHT} if on else {})
            elif f == 'c':
                st.pop('weightedFontFamily', None)
                if on: st.update({k: v for k, v in self.code.items() if k in ('weightedFontFamily', 'fontSize')})
            else: st['bold' if f == 'b' else 'italic'] = on
        if new and self.mark: st['backgroundColor'] = LIGHT
        if a.link != src.link:
            for k in ('link', 'underline', 'foregroundColor') if src.link else (): st.pop(k, None)
            if a.link:
                if a.link.startswith('#') and a.link not in self.old.links: raise Problem(f'the Doc has no place {a.link} to link to')
                st.update({k: v for k, v in self.linked.items() if k in ('underline', 'foregroundColor')})
                st['link'] = self.old.links.get(a.link) or {'url': re.sub(r'\\(.)', r'\1', a.link)}
        return st

    def elements(self, was, now, end):
        """The runs of a paragraph: `now` with the look of `was`; `end`: the style of its line end."""
        A, B = words(was), words(now)
        src, new, i, j = [None] * len(now), [False] * len(now), [0], [0]
        for _, n in A: i.append(i[-1] + n)
        for _, n in B: j.append(j[-1] + n)
        plain = [n for n, a in enumerate(was) if isinstance(a.text, str)]
        near = lambda n: was[min(plain, key=lambda x: (abs(x - n), x))] if plain else Atom('', frozenset(), None, end)
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [w for w, _ in A], [w for w, _ in B], autojunk=False).get_opcodes():
            for k, n in enumerate(range(j[j1], j[j2])):
                if op == 'equal': src[n] = was[i[i1] + k]
                else: src[n], new[n] = near(i[i1] if op == 'replace' else i[i1] - 1), True
        solid = [n for n, x in enumerate(new) if x and isinstance(now[n].text, str) and now[n].text.strip()]
        show = set(solid)
        for a, b in zip(solid, solid[1:]):              # a space between two new words belongs to them
            if all(isinstance(x.text, str) and not x.text.strip() for x in now[a + 1:b]): show |= set(range(a, b))
        out, at = [], 0
        for n, a in enumerate(now):
            if isinstance(a.text, tuple):
                r = copy.deepcopy(self.old.objects.get(a.text[0])) or self.picture(a.text[0]); size = r['endIndex'] - r.get('startIndex', 0)
                out.append(dict(r, startIndex=at, endIndex=at + size)); at += size; continue
            at = run(out, a.text, self.style(src[n], a, n in show), at)
        run(out, '\n', end, at)
        return out

    def picture(self, tag):
        if tag not in self.pictures: raise Problem(f'the Doc has no such object: {tag}')
        i = 'new ' + digest(tag); self.used[i] = self.pictures[tag]
        return {'startIndex': 0, 'endIndex': 1, 'inlineObjectElement': {'inlineObjectId': i, 'textStyle': {}}}

    def edit(self, p, line, new=False):
        """The paragraph p with the words of the line. new: p is only the example it should look like."""
        h, was = head(line), self.old.atoms(p)
        now, ps = read_line(h.text, line), copy.deepcopy(p['paragraph']['paragraphStyle'])
        had, b = ps.get('namedStyleType', 'NORMAL_TEXT'), li.bullet(p)
        end = copy.deepcopy(p['paragraph']['elements'][-1].get('textRun', {}).get('textStyle', {}))
        if new:
            plain = [a for a in was if isinstance(a.text, str) and a.text.strip()]
            calm = [a for a in plain if not a.flags and not a.link] or [a for a in plain if not a.link] or plain
            common = collections.Counter(json.dumps(a.style, sort_keys=True) for a in calm).most_common(1)
            was = [next(a for a in calm if json.dumps(a.style, sort_keys=True) == common[0][0])] if calm else [Atom('', frozenset(), None, end)]
            end = {k: v for k, v in end.items() if k not in ('link',) and not (k == 'backgroundColor' and sync.yellowish(end))}
            ps.pop('headingId', None)
        if h.name != had: ps, was, end = {'namedStyleType': h.name}, [Atom('', frozenset(), None, {})], {}
        ps.pop('pageBreakBefore', None)
        if h.page: ps['pageBreakBefore'] = True
        q = {'elements': self.elements(was, now, end), 'paragraphStyle': ps}
        if h.look or (b and STYLE.get(h.name) and h.name == had): q['bullet'] = self.bullet(b, h, ps)
        elif b and not STYLE.get(h.name):
            for k in ('indentStart', 'indentFirstLine'): ps.pop(k, None)
        size = q['elements'][-1]['endIndex']
        return {'startIndex': 0, 'endIndex': size, 'paragraph': q}

    def bullet(self, b, h, ps):
        if not h.look: return copy.deepcopy(b)
        if b and li.look(self.lists, b) == h.look:
            out = copy.deepcopy(b); step = 36 * (h.level - li.level(b))
            if step:
                out['nestingLevel'] = h.level
                for k in ('indentStart', 'indentFirstLine'): ps[k] = {'magnitude': max(0, ps.get(k, {}).get('magnitude', 0) + step), 'unit': 'PT'}
            return out
        self.new_lists += 1; name = f'new.{self.new_lists}'
        g = {'number': {'glyphType': 'DECIMAL', 'glyphFormat': '%0.'}, 'bullet': {'glyphSymbol': '●', 'glyphFormat': '%0'}, 'check': {'glyphType': 'GLYPH_TYPE_UNSPECIFIED'}}[h.look]
        self.lists[name] = {'listProperties': {'nestingLevels': [dict(g) for _ in range(9)]}}
        ps['indentStart'] = {'magnitude': 36 * (h.level + 1), 'unit': 'PT'}; ps['indentFirstLine'] = {'magnitude': 36 * (h.level + 1) - 18, 'unit': 'PT'}
        return dict({'listId': name}, **({'nestingLevel': h.level} if h.level else {}))

    def example(self, line, pool, at):
        """The nearest paragraph of the same kind, of a look that is common in the tab."""
        h = head(line); have = '' if not h.text else 'objects' if re.fullmatch(r'(<[^<>]+>)+', h.text) else 'words'
        bold = re.fullmatch(r'\*\*[^*]+\*\*', h.text) is not None
        def kind(p):
            b, ps = li.bullet(p), p['paragraph']['paragraphStyle']
            if ps.get('namedStyleType', 'NORMAL_TEXT') != h.name: return None
            if not STYLE.get(h.name) and (li.look(self.old.lists, b) if b else None) != h.look: return None
            text = sync.ptext(p).strip()
            if ('' if not text else 'objects' if set(text) <= {OBJ} else 'words') != have: return None
            words = [a for a in self.old.atoms(p) if isinstance(a.text, str) and a.text.strip()]
            whole = bool(words) and not STYLE.get(h.name) and all('b' in a.flags for a in words)
            return (whole == bold, json.dumps(sync.clean_ps(dict(ps, pageBreakBefore=False)), sort_keys=True), li.level(b) if b else 0)
        found = [(k, abs(n - at) + (0 if n < at else 0.5), p) for n, p in enumerate(pool) if p for k in [kind(p)] if k]
        if not found: return {'paragraph': {'elements': [{'startIndex': 0, 'endIndex': 1, 'textRun': {'content': '\n', 'textStyle': {}}}], 'paragraphStyle': {'namedStyleType': h.name}}}
        often = collections.Counter(k for k, _, _ in found); most = max(often.values())
        return min(found, key=lambda f: (not f[0][0], f[0][2] != h.level, often[f[0]] < min(3, most), f[1]))[2]

    # ---- tables

    def table(self, e, text):
        """The table e with the rows of the text."""
        rows = [cells_of(r) for n, r in enumerate(text.split('\n')) if n != 1]
        t = e['table']; have = [[self.old.cell(c) for c in r['tableCells']] for r in t['tableRows']]
        wide = {len(r) for r in rows}
        if any(c.get('tableCellStyle', {}).get(k, 1) > 1 for r in t['tableRows'] for c in r['tableCells'] for k in ('columnSpan', 'rowSpan')) or len({len(r) for r in have}) > 1:
            if [len(r) for r in rows] != [len(r) for r in have]: raise Problem(f'a table with joined cells can only change its words, not its rows or columns: {rows[0]}')
            cols = None
        elif len(wide) > 1: raise Problem('the rows of a table have different numbers of cells: ' + ' / '.join(' | '.join(r)[:60] for r in rows if len(r) != len(rows[0]))[:200])
        else:
            n, m = len(have[0]), len(rows[0]); ratio = lambda a, b: difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
            col = [['|'.join(r[c] for r in x) for c in range(len(x[0]))] for x in (have, rows)]
            cols = [(c, c) for c in range(n)] if n == m else sync.slots(n, m, [have[0], rows[0]], lambda a, b: max(ratio(have[0][a], rows[0][b]), ratio(col[0][a], col[1][b])), 0.45)
        flat = [['\x1f'.join(r) for r in x] for x in (have, rows)]
        if cols and len(have[0]) != len(rows[0]): flat[0] = ['\x1f'.join(r[l] if l is not None else '' for l, x in cols if x is not None) for r in have]
        pairs = [(k, k) for k in range(len(rows))] if cols is None else sync.slots(len(have), len(rows), flat, lambda a, b: difflib.SequenceMatcher(None, flat[0][a], flat[1][b], autojunk=False).ratio(), 0.4)
        top = next((n for n, r in enumerate(t['tableRows']) if not r.get('tableRowStyle', {}).get('tableHeader')), 1) or 1
        out = []
        for k, (l, x) in enumerate(pairs):
            if x is None: continue
            near = l if l is not None else next((a for a, _ in reversed(pairs[:k]) if a is not None and a >= top), None)
            if near is None: near = next((a for a, _ in pairs[k:] if a is not None and a >= top), len(have) - 1)
            like = t['tableRows'][near]; row = dict(copy.deepcopy(like), tableCells=[])
            for q, (lc, xc) in enumerate(cols if cols is not None else [(c, c) for c in range(len(rows[x]))]):
                if xc is None: continue
                at = lc if lc is not None else next((a for a, _ in reversed(cols[:q]) if a is not None), 0)
                cell = copy.deepcopy(like['tableCells'][at])
                if l is None or lc is None or have[l][lc] != rows[x][xc]: cell['content'] = self.cell(like['tableCells'][at], rows[x][xc], l is None or lc is None)
                row['tableCells'].append(cell)
            out.append(row)
        t2 = dict(copy.deepcopy({k: v for k, v in t.items() if k != 'tableRows'}), tableRows=out, rows=len(out), columns=len(out[0]['tableCells']) if cols else t['columns'])
        if cols and len(have[0]) != len(rows[0]): self.widths(t2, [next((a for a, _ in reversed(cols[:q + 1]) if a is not None), 0) for q, (_, x) in enumerate(cols) if x is not None])
        return {'startIndex': 0, 'endIndex': 0, 'table': t2}

    def widths(self, t, source):
        """Column widths after columns came or went: the table stays as wide as it was."""
        ps = t.get('tableStyle', {}).get('tableColumnProperties', [])
        if not ps or any('width' not in p for p in ps): t['tableStyle'] = dict(t.get('tableStyle', {}), tableColumnProperties=[{} for _ in source]); return
        new = [copy.deepcopy(ps[min(s, len(ps) - 1)]) for s in source]
        by = sum(p['width']['magnitude'] for p in ps) / sum(p['width']['magnitude'] for p in new)
        for p in new: p['width']['magnitude'] = round(p['width']['magnitude'] * by, 2)
        t['tableStyle']['tableColumnProperties'] = new

    def cell(self, like, text, new):
        ps, want = like['content'], re.split(r'(?<!\\)<p>', text)
        have = [self.old.paragraph(p, True) for p in ps]
        if new: return [self.edit(ps[min(n, len(ps) - 1)], w, True) for n, w in enumerate(want)]
        out = []
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, have, want, autojunk=False).get_opcodes():
            for k in range(j2 - j1):
                if op == 'equal': out.append(copy.deepcopy(ps[i1 + k]))
                elif i1 + k < i2: out.append(self.edit(ps[i1 + k], want[j1 + k]))
                else: out.append(self.edit(ps[min(max(i1 + k - 1, 0), len(ps) - 1)], want[j1 + k], True))
        return out

    def new_table(self, text, at):
        rows = [cells_of(r) for n, r in enumerate(text.split('\n')) if n != 1]
        ts = [(len(e['table']['tableRows'][0]['tableCells']) != len(rows[0]), abs(n - at), n) for n, e in enumerate(self.old.units) if 'table' in e and self.old.lines[n].startswith('|')
              and len({len(r['tableCells']) for r in e['table']['tableRows']}) == 1 and not any(c.get('tableCellStyle', {}).get(k, 1) > 1 for r in e['table']['tableRows'] for c in r['tableCells'] for k in ('columnSpan', 'rowSpan'))]
        if not ts:
            blank = {'startIndex': 0, 'endIndex': 2, 'tableCellStyle': {}, 'content': [{'startIndex': 0, 'endIndex': 1, 'paragraph': {'elements': [{'startIndex': 0, 'endIndex': 1, 'textRun': {'content': '\n', 'textStyle': {}}}], 'paragraphStyle': {'namedStyleType': 'NORMAL_TEXT'}}}]}
            like = {'rows': 1, 'columns': 1, 'tableStyle': {'tableColumnProperties': [{}]}, 'tableRows': [{'startIndex': 0, 'endIndex': 2, 'tableRowStyle': {}, 'tableCells': [blank]}]}
        else: like = self.old.units[min(ts)[2]]['table']
        src = like['tableRows']; n = len(src[0]['tableCells'])
        t = {'rows': len(rows), 'columns': len(rows[0]), 'tableStyle': copy.deepcopy(like.get('tableStyle', {})), 'tableRows': []}
        for r, row in enumerate(rows):
            if len(row) != len(rows[0]): raise Problem('the rows of a new table have different numbers of cells: ' + ' | '.join(row)[:90])
            s = src[min(r, 1, len(src) - 1)]
            t['tableRows'].append(dict(copy.deepcopy({k: v for k, v in s.items() if k != 'tableCells'}),
                                       tableCells=[dict(copy.deepcopy(s['tableCells'][min(c, n - 1)]), content=self.cell(s['tableCells'][min(c, n - 1)], x, True)) for c, x in enumerate(row)]))
        if n != len(rows[0]): self.widths(t, [0] * len(rows[0]))
        return {'startIndex': 0, 'endIndex': 0, 'table': t}

    # ---- the tab

    def build(self, frames, lines, before=None):
        """The tab with these lines. before: the same lines before `renumber`, by which old ones are recognised."""
        U, have, final, want = self.old.units, [bare(l) for l in self.old.lines], [bare(l) for l in lines], [bare(l) for l in before or lines]
        kinds = lambda l: 't' if l.startswith('|') else 'x' if TAG.fullmatch(l) and l != '<empty>' else 'p'
        def alike(a, b):
            if kinds(a) != kinds(b) or kinds(a) == 'x': return 0
            m = difflib.SequenceMatcher(None, a, b, autojunk=False)
            return m.ratio() if m.real_quick_ratio() >= 0.5 and m.quick_ratio() >= 0.5 else 0
        plan, gone = [], collections.defaultdict(list)       # plan: (source block or None, line, how)
        ops = difflib.SequenceMatcher(None, have, want, autojunk=False).get_opcodes()
        extra = collections.Counter(want[j] for op, _, _, j1, j2 in ops if op != 'equal' for j in range(j1, j2))
        for op, i1, i2, _, _ in ops:
            for i in range(i1, i2) if op != 'equal' else ():
                if len(gone[have[i]]) < extra[have[i]]: gone[have[i]].append(i)
        anywhere = {l: i for i, l in reversed(list(enumerate(have)))}
        for op, i1, i2, j1, j2 in ops:
            if op == 'equal': plan += [(i1 + k, want[j1 + k], 'kept') for k in range(i2 - i1)]; continue
            olds, news = [i for i in range(i1, i2) if i not in gone.get(have[i], [])], []
            for j in range(j1, j2):
                l = want[j]
                if gone.get(l): news.append((gone[l].pop(0), l, 'moved'))
                elif l in anywhere: news.append((anywhere[l], l, 'copied'))
                elif l in self.elsewhere and len(l) > 20: news.append((None, l, 'taken'))
                else: news.append((None, l, 'new'))
            todo = [n for n, x in enumerate(news) if x[2] == 'new']
            for a, b in sync.pair_block([have[i] for i in olds], [news[n][1] for n in todo], 0.4, alike) if todo and olds else []:
                if a is not None and b is not None: news[todo[b]] = (olds[a], news[todo[b]][1], 'edited')
            if len(olds) == len(todo) == 1 and news[todo[0]][2] == 'new' and kinds(have[olds[0]]) == kinds(news[todo[0]][1]) == 'p': news[todo[0]] = (olds[0], news[todo[0]][1], 'edited')
            plan += news
        pool = [e if 'paragraph' in e else None for e in U]
        content, at = copy.deepcopy(self.old.doc['body']['content'][:1]) if 'startIndex' not in self.old.doc['body']['content'][0] else [], 0
        for (i, l, how), now, line in zip(plan, final, lines):
            if how in ('kept', 'edited'): at = i
            if how in ('edited', 'new'): l = now
            if how in ('kept', 'moved', 'copied') and now != l:                       # only numbers in it changed
                e = self.table(U[i], now) if kinds(l) == 't' else self.edit(U[i], now); self.moved += how == 'moved' and len(l) > 20
                if how == 'copied': self.paint(e)
            elif how in ('kept', 'moved'): e = copy.deepcopy(U[i]); self.moved += how == 'moved' and len(l) > 20
            elif how in ('copied', 'taken'):
                e = self.taken(l) if how == 'taken' else copy.deepcopy(U[i])
                if now != l and '<image' not in l and '<object' not in l: e = self.table(e, now) if kinds(l) == 't' else self.edit(e, now)     # its numbers are counted here
                self.paint(e); self.moved += how == 'taken'
            elif kinds(l) == 't': e = self.table(U[i], l) if how == 'edited' else self.new_table(l, at)
            elif kinds(l) == 'x':
                tag = next((k for k, x in enumerate(have) if x.startswith('<section break')), None) if l.startswith('<section break') else None
                if l == '<page break>' or l.startswith('<image '): e = self.edit(self.example(l, pool, at), l, True)
                elif tag is not None: e = copy.deepcopy(U[tag]); e['sectionBreak']['sectionStyle']['flipPageOrientation'] = 'landscape' in l
                elif l.startswith('<section break'): e = {'startIndex': 0, 'endIndex': 1, 'sectionBreak': {'sectionStyle': {'sectionType': 'NEXT_PAGE', 'flipPageOrientation': 'landscape' in l}}}
                else: raise Problem(f'this cannot be made from text: {l}')
            elif how == 'edited' and same_kind(self.old, U[i], l): e = self.edit(U[i], l)
            else: e = self.edit(self.example(l, pool, at), l, True)
            e['_how'], e['_at'], e['_number'] = how, i, re.findall(r'<number (\d+)>', line)[:1]; content.append(e)
        # Google has a paragraph before every table and page layout break, and at the end of a tab
        wall, out = lambda e: 'table' in e or 'sectionBreak' in e, []
        for n, e in enumerate(content + [None]):
            before = content[n - 1] if n else None
            if before is not None and 'startIndex' in before and (wall(before) and (e is None or wall(e))) and not (e and before['_how'] == e['_how'] == 'kept' and e['startIndex'] == before['endIndex']):
                out.append(dict(self.edit(self.example('<empty>', pool, at), '<empty>', True), _how='new'))
            if e is not None: out.append(e)
        content = out
        self.name_lists(content)
        at = collections.Counter()              # a number that would count wrong at its new place becomes a plain digit
        for e in content:
            shows, t = e.pop('_number', None), sync.ptext(e) if 'paragraph' in e else ''
            if shows and NUMBER in t:
                word = str(t[:t.index(NUMBER)].split()[-1:]); at[word] += 1
                if at[word] != int(shows[0]):
                    at[word] -= 1
                    for r in e['paragraph']['elements']:
                        if 'textRun' in r: r['textRun']['content'] = r['textRun']['content'].replace(NUMBER, shows[0]); r['endIndex'] = r['startIndex'] + sync.u16(r['textRun']['content'])
        for e in content: e.pop('_how', None); e.pop('_at', None)
        doc = dict(self.old.doc, lists=self.lists, body={'content': sync.place_all(content)}, inlineObjects=dict(self.old.doc.get('inlineObjects', {}), **self.used))
        if frames != self.old.frame_lines: doc.update(self.frames(frames))
        return dict(self.old.tab, documentTab=doc)

    def taken(self, line):
        """A block of another tab, with its pictures and its list."""
        tab, e = self.elsewhere[line]; e = copy.deepcopy(e)
        for p in paragraphs(e):
            for r in p['paragraph']['elements']:
                if 'inlineObjectElement' in r: r['inlineObjectElement']['inlineObjectId'] = self.picture(tab.key(r))['inlineObjectElement']['inlineObjectId']
                l = r.get('textRun', {}).get('textStyle', {}).get('link')
                if l and 'url' not in l and link_text(l) not in self.old.links: del r['textRun']['textStyle']['link']      # a place in the other tab
            p['paragraph']['paragraphStyle'].pop('headingId', None)
            b = li.bullet(p)
            if b: self.lists.setdefault('from ' + b['listId'], tab.lists[b['listId']]); b['listId'] = 'from ' + b['listId']
        return e

    def paint(self, e):
        for p in paragraphs(e) if self.mark else ():
            for r in p['paragraph']['elements']:
                if r.get('textRun', {}).get('content', '').strip(): r['textRun']['textStyle'] = dict(r['textRun'].get('textStyle', {}), backgroundColor=LIGHT)

    def name_lists(self, content):
        """Neighbouring items are one list: that of the items that were there before, or one of their own."""
        kept = {li.bullet(e)['listId'] for e in content if li.bullet(e) and e['_how'] in ('kept', 'edited')}
        runs, fresh, end = {}, set(), {}                 # runs: the neighbouring items, by the sign they have; end: the last old item of a list since the last heading
        ended = {}
        def close():
            for run in runs.values():
                had = [li.bullet(e)['listId'] for e in run if e['_how'] in ('kept', 'edited')]
                own = li.bullet(run[0])['listId']; name = had[0] if had else own
                old = [e['_at'] for e in run if e['_how'] in ('kept', 'edited')]
                cut = had and ended.get(name) == old[0] - 1                 # one list before, now with a heading in the middle
                if had: end[name] = old[-1]
                if cut or not had and (own in kept or own in fresh):       # a new list, or a copy of one, counts on its own
                    self.new_lists += 1; name = f'new.{self.new_lists}'; self.lists[name] = copy.deepcopy(self.lists[own])
                if not had and any(e['_how'] in ('new', 'copied') for e in run): fresh.add(name)
                for e in run:
                    if cut or e['_how'] not in ('kept', 'edited'): li.bullet(e)['listId'] = name
            runs.clear()
        for e in content:
            b = li.bullet(e)
            if sync.named(e).startswith('HEADING') if 'paragraph' in e else False: close(); ended.update(end); end.clear()
            elif not b: close()
            else: runs.setdefault(li.look(self.lists, b), []).append(e)
        close()

    def frames(self, want):
        if len(want) != len(self.old.frame_lines): raise Problem('lines of a header or footer can be changed, not added or removed')
        out = {k + 's': copy.deepcopy(self.old.doc.get(k + 's', {})) for k in ('header', 'footer')}
        for (kind, sid, n, p), had, l in zip(self.old.frames, self.old.frame_lines, want):
            if had != l: out[kind + 's'][sid]['content'][n] = self.edit(p, l.split('> ', 1)[1])
        return out


def run(out, ch, st, at):
    """Add a character to the runs of a paragraph."""
    n = sync.u16(ch)
    if out and 'textRun' in out[-1] and out[-1]['textRun']['textStyle'] == st: out[-1]['textRun']['content'] += ch; out[-1]['endIndex'] += n
    else: out.append({'startIndex': at, 'endIndex': at + n, 'textRun': {'content': ch, 'textStyle': copy.deepcopy(st)}})
    return at + n


def same_kind(tab, e, line):
    h, b = head(line), li.bullet(e)
    return h.name == sync.named(e) and (bool(STYLE.get(h.name)) or (li.look(tab.lists, b) if b else None) == h.look)


def paragraphs(e):
    if 'paragraph' in e: return [e]
    return [p for r in e.get('table', {}).get('tableRows', []) for c in r['tableCells'] for p in c['content'] if 'paragraph' in p]
