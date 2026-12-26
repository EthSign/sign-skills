"""Move or copy whole sections between text files by exact copy, and tell what text is gone after an edit.

  google_doc.py sections list FILE                                    the headings of a file
  google_doc.py sections copy FROM.md SECTION TO.md --after SECTION   copy a section with everything below it
  google_doc.py sections move FROM.md SECTION TO.md --before SECTION  the same, and take it out of FROM

SECTION is the start of a heading ("6. Storage") or, in Markdown that has them, an anchor (#storage). TO may be FROM.
The text is copied as it stands and compared afterwards; nobody retypes it. Nothing is sent anywhere.
"""
import argparse, collections, difflib, os, re, sys
from pathlib import Path

FENCE = re.compile(r'^\s*(```+|~~~+)')
HEAD = re.compile(r'^(?:<new page> )?(#{1,6})\s+(.*?)\s*$')          # an opened Doc has the sign for a page start before the #
ANCHOR = re.compile(r'\{#([\w-]+)\}')
LINK = re.compile(r'(\]\()([^)\s]+)')
WORD = re.compile(r'\w+(?:[.,:/-]\w+)*', re.U)
COUNTED = re.compile(r'\b(Tables?|Figures?|Таблиц\w*|Рисун\w*|Рис\.|[Ss]ections?|[Рр]аздел\w*)(\s+)\d+(?:[-.]\d+)*', re.U)


class Problem(Exception): pass


# ---------------------------------------------------------------- sections

def lines_of(text): return text.splitlines(keepends=True)


def headings(lines):
    """[(line number, level, text)], without those inside code."""
    out, fence = [], None
    for n, l in enumerate(lines):
        f = FENCE.match(l)
        if f:
            if fence is None: fence = f.group(1)
            elif l.strip().startswith(fence): fence = None
            continue
        h = HEAD.match(l.rstrip('\r\n')) if fence is None else None
        if h: out.append((n, len(h.group(1)), h.group(2)))
    return out


def find(lines, name, what):
    """(first line, line after the last, level) of a section."""
    hs = headings(lines)
    if name.startswith('#'): hit = [i for i, h in enumerate(hs) if name[1:] in ANCHOR.findall(h[2])]
    else: hit = [i for i, h in enumerate(hs) if h[2].startswith(name)]
    if len(hit) != 1: raise Problem(f'{what}: {len(hit)} headings match "{name}"')
    n, level, _ = hs[hit[0]]
    end = next((m for m, l, _ in hs[hit[0] + 1:] if l <= level), len(lines))
    return n, end, level


def relink(text, old, new):
    """Relative links of a passage that goes from one folder to another keep their target."""
    def one(m):
        ref = m.group(2)
        if re.match(r'[a-z][\w+.-]*:|#|/', ref, re.I): return m.group(0)
        path, _, anchor = ref.partition('#')
        return m.group(1) + Path(os.path.relpath((old / path), new)).as_posix() + ('#' + anchor if anchor else '')
    return LINK.sub(one, text)


def transfer(src, name, dst, before=None, after=None, move=False):
    """{path: new text} and notes; nothing is written."""
    a = src.read_bytes().decode('utf-8'); la = lines_of(a)
    first, last, level = find(la, name, src.name)
    b = a if src == dst else dst.read_bytes().decode('utf-8')
    lb, end = lines_of(b), '\r\n' if '\r\n' in b else '\n'
    s, e, to_level = find(lb, before or after, dst.name)
    at = s if before else e
    if src == dst and move and first <= at <= last and at not in (first, last): raise Problem('a section cannot go inside itself')
    body = ''.join(la[first:last]).strip('\r\n')
    piece, notes = body, []
    if src.parent != dst.parent: piece = relink(piece, src.parent, dst.parent)
    if piece != body: notes.append('relative links adjusted to the new folder')
    if to_level != level:         # it becomes a neighbour of the section it is put beside
        ls = lines_of(piece)
        for n, l, _ in headings(ls):
            if not 1 <= l + to_level - level <= 6: raise Problem(f'heading level {l + to_level - level} is not possible')
            ls[n] = re.sub('#+', '#' * (l + to_level - level), ls[n], count=1)
        piece = ''.join(ls); notes.append(f'heading levels changed by {to_level - level:+d}')
    piece = re.sub(r'\r?\n', lambda _: end, piece)
    if src != dst:
        both = set(ANCHOR.findall(body)) & set(ANCHOR.findall(b))
        if both: raise Problem(f'{dst.name} already has the anchor ' + ', '.join('#' + x for x in sorted(both)))
    elif not move and ANCHOR.search(body): notes.append('the copy has the same anchors as the original: rename them')
    new = [piece + end]
    if at and lb[at - 1].strip(): new.insert(0, end)
    if at and not lb[at - 1].endswith('\n'): new.insert(0, end)
    if at < len(lb): new.append(end)
    if src == dst and move:
        out = [l for n, l in enumerate(lb[:at]) if not first <= n < last] + new + [l for n, l in enumerate(lb[at:], at) if not first <= n < last]
        files = {src: ''.join(out)}
    else:
        files = {dst: ''.join(lb[:at] + new + lb[at:])}
        if move: files[src] = ''.join(la[:first] + la[last:])
    for f, t in files.items(): files[f] = t.rstrip('\r\n') + (end if f == dst else '\r\n' if '\r\n' in a else '\n')
    # what was there must be there: the passage once more or as often as before, and everything else untouched
    if piece not in files[dst]: raise Problem('the passage did not arrive whole; nothing was written')
    had = collections.Counter(pieces(a) + (pieces(b) if src != dst else []))
    has = collections.Counter(pieces(files[dst]) + (pieces(files[src]) if src != dst and src in files else pieces(a) if src != dst else []))
    if not move: had += collections.Counter(pieces(body))
    if had != has: raise Problem('the files do not add up after the move; nothing was written')
    if move and src != dst:
        for x in sorted(set(ANCHOR.findall(body))):
            if re.search(rf'\]\(#{re.escape(x)}\)', files[src]): notes.append(f'{src.name} still links to #{x}, which moved')
    for m in LINK.finditer(piece):
        ref = m.group(2).partition('#')[0]
        if ref and not re.match(r'[a-z][\w+.-]*:|/', ref, re.I) and not (dst.parent / ref).exists(): notes.append(f'link to a file that does not exist: {ref}')
    if re.match(r'#+\s+\d', piece): notes.append('the heading keeps its old number: renumber it and its neighbours')
    c = collections.Counter(k for k, _ in kinds(body))
    notes.insert(0, f'{len(lines_of(body))} lines: ' + ', '.join(f'{v} {k}' for k, v in c.items()))
    return files, notes


# ---------------------------------------------------------------- what is gone

def plain(t):
    """A piece as it counts: without marks, anchors, list signs, and the numbers that follow from its place."""
    t = re.sub(r'</?mark>', '', ANCHOR.sub('', t)).replace('\u00a0', ' ')
    t = re.sub(r'^\s*(?:[-*+•]|\d+[.)])\s+', '', t)
    t = COUNTED.sub(r'\1\2#', t)
    t = LINK.sub(lambda m: m.group(1) + m.group(2).split('/')[-1], t)     # the folder of a link follows the file it is in
    return re.sub(r'\s+', ' ', t).strip()


def kinds(text):
    """[(kind, text)] of a Markdown text: headings, paragraphs, list items, table rows, code lines."""
    out, para, fence, hs = [], [], None, {n for n, _, _ in headings(lines_of(text))}
    def close():
        if para: out.append(('paragraphs', ' '.join(para))); para.clear()
    for n, l in enumerate(lines_of(text)):
        s = l.strip(); f = FENCE.match(l)
        if f:
            close()
            if fence is None: fence = f.group(1)
            elif s.startswith(fence): fence = None
            continue
        if fence is not None:
            if s: out.append(('code lines', s))
        elif not s: close()
        elif n in hs: close(); out.append(('headings', re.sub(r'^#+\s+(?:\d+(?:\.\d+)*\.?\s+)?', '', s)))
        elif s.startswith('|'):
            close()
            if not re.fullmatch(r'[|:\s-]+', s): out.append(('table rows', ' | '.join(c.strip() for c in s.strip('|').split('|'))))
        elif re.match(r'(?:[-*+]|\d+[.)])\s', s): close(); para.append(s)
        else: para.append(s)
    close()
    return out


def pieces(text): return [p for p in (plain(t) for _, t in kinds(text)) if p]


def compare(old, new):
    """What `new` (a list of pieces) no longer has of `old`: (unchanged, [(old piece, new piece, words that went)], [gone])."""
    left = collections.Counter(old) - collections.Counter(new)
    fresh = list((collections.Counter(new) - collections.Counter(old)).elements())
    bags, changed, gone = [collections.Counter(WORD.findall(x)) for x in fresh], [], []
    for x in left.elements():
        bag = collections.Counter(WORD.findall(x)); size = sum(bag.values())
        best, at = max(((2 * sum((bag & b).values()) / max(1, size + sum(b.values())), i) for i, b in enumerate(bags)), default=(0, None))
        # a piece that was split, or joined to another, is still all there
        if best < 0.5: at = next((i for i, b in enumerate(bags) if size > 3 and sum((bag & b).values()) >= 0.9 * size), None)
        if at is None: gone.append(x); continue
        a, b = WORD.findall(x), WORD.findall(fresh[at])
        went = [' '.join(a[i1:i2]) for op, i1, i2, _, _ in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op in ('delete', 'replace')]
        changed.append((x, fresh[at], went))
    return len(old) - sum(left.values()), changed, gone


def report(old, new, words=True):
    """Lines that say what is gone. Every gone piece is written out."""
    same, changed, gone = compare(old, new)
    out = [f'{same} of {len(old)} pieces of text are there unchanged, {len(changed)} reworded, {len(gone)} gone']
    out += [f'  GONE: {x}' for x in gone]
    if words: out += [f'  reworded, without "{" … ".join(w)}": {n[:110]}' for _, n, w in changed if w]
    return out, len(gone)


# ---------------------------------------------------------------- commands

def main(argv=None):
    ap = argparse.ArgumentParser(prog='google_doc.py sections', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('list'); a.add_argument('file', type=Path)
    for c in ('copy', 'move'):
        a = sub.add_parser(c); a.add_argument('source', type=Path); a.add_argument('section'); a.add_argument('target', type=Path)
        g = a.add_mutually_exclusive_group(required=True); g.add_argument('--before'); g.add_argument('--after')
    args = ap.parse_args(argv)
    try:
        if args.cmd == 'list':
            for n, l, t in headings(lines_of(args.file.read_bytes().decode('utf-8'))): print(f'{n + 1:5d}  {"  " * (l - 1)}{t}')
            return
        src, dst = args.source.resolve(), args.target.resolve()
        files, notes = transfer(src, args.section, dst, args.before, args.after, args.cmd == 'move')
        for f, t in files.items(): f.write_bytes(t.encode('utf-8'))
        print(f'{src.name} -> {dst.name}: ' + '; '.join(notes))
        print({'copy': 'copied', 'move': 'moved'}[args.cmd] + ', compared: nothing is missing.')
    except (Problem, OSError) as e: sys.exit(f'STOPPED: {e}')
