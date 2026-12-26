"""Numbered and bulleted lists, for an exact copy of one Doc's blocks into another (sync_doc.py).

What Google allows, tried on 26 December 2026:
- text typed next to a list item belongs to the same list at the same level; nothing else puts a paragraph into
  an existing list below its first level;
- a list made in one request gets its levels from the tabs in front of its paragraphs (the tabs go);
- making bullets over a paragraph that is in a list already changes the look of that whole list.
So a paragraph of a list that goes on through the document, such as numbered headings, is typed next to one of the
same level (`split`, `fit`); any other list is made again in one piece (`plan`).
"""
import collections, itertools, sys

HEAD = 'HEADING_'


def engine(s): return sys.modules[type(s).__module__]       # sync_doc, also when it runs as a script

def bullet(e): return e.get('paragraph', {}).get('bullet') if e else None


def level(b): return b.get('nestingLevel', 0)


def look(lists, b):
    """'number', 'bullet' or 'check'."""
    x = lists[b['listId']]['listProperties']['nestingLevels'][level(b)]
    return 'bullet' if x.get('glyphSymbol') else 'check' if x.get('glyphType') in (None, 'NONE', 'GLYPH_TYPE_UNSPECIFIED') else 'number'


def preset(lists, name):
    ls = lists[name]['listProperties']['nestingLevels']
    k = look(lists, {'listId': name})
    if k != 'number': return 'BULLET_CHECKBOX' if k == 'check' else 'BULLET_DISC_CIRCLE_SQUARE'
    if len(ls) > 1 and '%0' in ls[1].get('glyphFormat', ''): return 'NUMBERED_DECIMAL_NESTED'
    if ls[0].get('glyphFormat', '').endswith(')'): return 'NUMBERED_DECIMAL_ALPHA_ROMAN_PARENS'
    return {'UPPER_ALPHA': 'NUMBERED_UPPERALPHA_ALPHA_ROMAN', 'UPPER_ROMAN': 'NUMBERED_UPPERROMAN_UPPERALPHA_DECIMAL',
            'ZERO_DECIMAL': 'NUMBERED_ZERODECIMAL_ALPHA_ROMAN'}.get(ls[0].get('glyphType'), 'NUMBERED_DECIMAL_ALPHA_ROMAN')


# ---------------------------------------------------------------- which live paragraph stays for which

def know(s, pairs):
    """Which live list each source list is, and which source lists go on through the document."""
    votes = collections.defaultdict(collections.Counter)
    for li, si in pairs:
        a, b = bullet(s.LU[li]) if li is not None else None, bullet(s.SU[si]) if si is not None else None
        if a and b: votes[b['listId']][a['listId']] += 1
    s.same_list = {k: c.most_common(1)[0][0] for k, c in votes.items()}
    s.outline = set()
    for e in s.SU:
        b = bullet(e)
        if not b or b['listId'] not in s.same_list or look(s.S['lists'], b) != 'number': continue
        form = s.S['lists'][b['listId']]['listProperties']['nestingLevels'][level(b)].get('glyphFormat', '')
        if form.count('%') > 1 or e['paragraph']['paragraphStyle'].get('namedStyleType', '').startswith(HEAD): s.outline.add(b['listId'])


def fits(s, S, L):
    """Whether text typed next to the live block L is in the list that the source block S is in."""
    a, b = bullet(L), bullet(S)
    if not a or not b: return not a and not b
    return s.same_list.get(b['listId']) == a['listId'] and level(a) == level(b)


def split(s, pending, prev, nxt):
    """How many of the new blocks are typed at the end of the block before them; the others go in front of the next."""
    if nxt is None or 'paragraph' not in nxt: return len(pending)
    if prev is None or 'paragraph' not in prev: return 0
    def worth(e, at): return (100 if bullet(e) and bullet(e)['listId'] in s.outline else 1) * fits(s, e, at)
    best, at = None, 0
    for n in range(len(pending) + 1):
        if n and ('paragraph' not in pending[n - 1] or (n < len(pending) and 'paragraph' not in pending[n])): continue
        v = sum(worth(e, prev) for e in pending[:n]) + sum(worth(e, nxt) for e in pending[n:])
        if best is None or v > best: best, at = v, n
    return at


def stay(s, pairs):
    """Before a table, a break or the end, Google keeps the last paragraph: let it become the last new one."""
    out, gone, new = [], [], []
    def close(wall):
        if wall and gone and new and 'paragraph' in s.LU[gone[-1]] and 'paragraph' in s.SU[new[-1]]: last = [(gone.pop(), new.pop())]
        else: last = []
        out.extend([(g, None) for g in gone] + [(None, n) for n in new] + last); gone.clear(); new.clear()
    for li, si in pairs:
        if si is None: gone.append(li)
        elif li is None: new.append(si)
        else: close('paragraph' not in s.LU[li]); out.append((li, si))
    close(True)
    return out


def homeless(s, pairs):
    """Source blocks of a continuing list that would not be typed next to a paragraph of their level."""
    out, pending, kept = [], [], None
    def flush(nxt):
        n = split(s, [s.SU[i] for i in pending], kept, nxt) if pending else 0
        out.extend(i for k, i in enumerate(pending) if of_outline(s, i) and not fits(s, s.SU[i], kept if k < n else nxt)); pending.clear()
    for li, si in pairs:
        if li is None: pending.append(si)
        elif si is not None:
            flush(s.LU[li]); kept = s.LU[li]
            if of_outline(s, si) and not fits(s, s.SU[si], kept): out.append(si)
    flush(None)
    return out


def of_outline(s, si): return bullet(s.SU[si]) is not None and bullet(s.SU[si])['listId'] in s.outline


def loosen(s, pairs):
    """Type the text between a homeless paragraph and the nearest one of its level again, so that they are neighbours."""
    bad = homeless(s, pairs)
    while bad:
        found = []
        for j in bad:
            at = next(k for k, p in enumerate(pairs) if p[1] == j)
            for way in (-1, 1):
                k = at + way
                while 0 <= k < len(pairs):
                    li, si = pairs[k]
                    if li is not None and si is not None:
                        if fits(s, s.SU[j], s.LU[li]): break
                        if of_outline(s, si): k = -1; break
                    k += way
                if not 0 <= k < len(pairs): continue
                a, b = sorted((k, at)); inner = pairs[a + 1:b]
                loose = [(li, None) for li, _ in inner if li is not None] + [(None, si) for _, si in inner if si is not None]
                new = stay(s, pairs[:a + 1] + loose + pairs[b:]); now = homeless(s, new)
                if len(now) < len(bad): found.append((len(now), len(inner), new, now))
        if not found: break
        _, _, pairs, bad = min(found, key=lambda x: x[:2])
    return pairs, bad


def by_level(s, align, pairs):
    """Pair the paragraphs of the continuing lists by level, whatever they say, so that every other one of them can be
    typed next to one of its level: after a paired one come new ones of its level, then new ones of the level of the
    next paired one. Of all such pairings, the one that keeps most words. None when there is none."""
    live = {v for k, v in s.same_list.items() if k in s.outline}
    A = [i for i, e in enumerate(s.LU) if bullet(e) and bullet(e)['listId'] in live]
    B = [j for j in range(len(s.SU)) if of_outline(s, j)]
    kept, sim = {si: li for li, si in pairs if li is not None and si is not None}, engine(s).sim
    kind = lambda b: (s.same_list[b['listId']], level(b)) if b['listId'] in s.same_list else (b['listId'], level(b))
    KA, KB = [(bullet(s.LU[i])['listId'], level(bullet(s.LU[i]))) for i in A], [kind(bullet(s.SU[j])) for j in B]

    def reach(x, y):                                  # whether the new ones between B[x] and B[y] can be typed
        run = KB[x + 1:y]; left = KB[x] if x >= 0 else None; right = KB[y] if y < len(B) else None
        n = 0
        while n < len(run) and run[n] == left: n += 1
        return all(k == right for k in run[n:])
    best = {(-1, -1): (0, None)}                      # {(place in A, place in B) of the last paired one: (worth, the one before)}
    for y in range(len(B)):
        near = [x for x in range(-1, y) if reach(x, y)]
        for i in range(len(A)):
            if KA[i] != KB[y]: continue
            before = [(best[p][0], p) for p in best if p[1] in near and p[0] < i]
            if before:
                w, p = max(before); same = kept.get(B[y]) == A[i]
                best[(i, y)] = (w + (3 if same else 1 + sim(s.LU[A[i]], s.SU[B[y]])), p)
    ends = [(v[0], p) for p, v in best.items() if reach(p[1], len(B))]
    if not ends: return None
    chain, p = [], max(ends)[1]
    while p != (-1, -1): chain.insert(0, p); p = best[p][1]
    out = []

    def between(la, lb, sa, sb, left, right):
        """The blocks between two paired ones: what stands next to a new one of the list is typed with it."""
        new = [j for j in range(sa, sb) if of_outline(s, j)]
        n = 0
        while n < len(new) and fits(s, s.SU[new[n]], left): n += 1
        x, y = new[n - 1] + 1 if n else sa, new[n] if n < len(new) else sb
        out.extend((None, j) for j in range(sa, x))
        out.extend((None if a is None else la + a, None if b is None else x + b) for a, b in align(s.LU[la:lb], s.SU[x:y]))
        out.extend((None, j) for j in range(y, sb))
    la = sa = 0; left = None
    for i, y in chain:
        between(la, A[i], sa, B[y], left, s.LU[A[i]]); out.append((A[i], B[y])); la, sa, left = A[i] + 1, B[y] + 1, s.LU[A[i]]
    between(la, len(s.LU), sa, len(s.SU), left, None)
    return out


def fit(s, pairs):
    sync_doc = engine(s)
    know(s, pairs)
    pairs = stay(s, pairs)
    if not s.outline: return pairs
    pairs, bad = loosen(s, pairs)
    if bad:
        again = by_level(s, s.align, pairs)
        if again: pairs, bad = loosen(s, stay(s, again))
    if bad:
        raise sync_doc.Problem(f'{s.name}: Google\'s interface cannot add this numbered heading here, because no other of its level is near: '
                               + '; '.join(sync_doc.short(s.SU[j], 60) for j in bad[:3]) + '. Add an empty one in the Doc by hand (copy a heading of that level), then run this again')
    return pairs


# ---------------------------------------------------------------- the lists themselves

def entries(s):
    """[(live paragraph, source paragraph, where)] of the whole part, table cells included."""
    out = []
    for n, (L, S) in enumerate(zip(s.LU, s.SU)):
        if 'paragraph' in L: out.append((L, S, 'body'))
        elif 'table' in L:
            for r, (x, y) in enumerate(zip(L['table']['tableRows'], S['table']['tableRows'])):
                for c, (a, b) in enumerate(zip(x['tableCells'], y['tableCells'])):
                    out += [(p, q, (n, r, c)) for p, q in zip(a['content'], b['content']) if 'paragraph' in p and 'paragraph' in q]
    return out


def numbers(lists, paragraphs):
    """The number each paragraph shows, as a tuple over the levels; None without one."""
    at, out = collections.defaultdict(list), []
    for p in paragraphs:
        b = bullet(p)
        if not b or look(lists, b) != 'number': out.append(None); continue
        c, n = at[b['listId']], level(b)
        del c[n + 1:]; c.extend([0] * (n + 1 - len(c))); c[n] += 1
        out.append(tuple(max(1, x) for x in c))
    return out


def plan(s, diffs):
    """Requests that give each live paragraph the bullet or number of its source. They leave all positions as they are."""
    sync_doc = engine(s)
    know(s, [(i, i) for i in range(len(s.SU))])
    es, reqs, TL, SL = entries(s), [], s.T.get('lists', {}), s.S.get('lists', {})
    votes = collections.defaultdict(collections.Counter)
    for L, S, _ in es:
        if bullet(L) and bullet(S) and '_force' not in L: votes[bullet(S)['listId']][bullet(L)['listId']] += 1
    same = {}                                         # a live list stands for one source list only, the one it shares most with
    for n, k, a in sorted(((n, k, a) for k, c in votes.items() for a, n in c.items()), key=lambda x: -x[0]):
        if k not in same and a not in same.values(): same[k] = a
    members = collections.defaultdict(list)
    for i, (L, S, _) in enumerate(es):
        if bullet(S): members[bullet(S)['listId']].append(i)

    def right(i):
        a, b = bullet(es[i][0]), bullet(es[i][1])
        if not a or look(TL, a) != look(SL, b): return False
        return look(SL, b) != 'number' or (level(a) == level(b) and same.get(b['listId']) == a['listId'])

    def mine(i): es[i][0]['_force'] = 'all'            # its indents are not what they were
    lost, drop = {i for m in members.values() for i in m if not right(i)}, {i for i, (L, S, _) in enumerate(es) if bullet(L) and not bullet(S)}

    def make(name, m, span):
        """One request over the whole span; what stands between the items loses its bullet again."""
        nonlocal lost, drop
        for i in span:
            b = bullet(es[i][1])
            if b and b['listId'] != name:
                if not set(members[b['listId']]) <= set(span): raise sync_doc.Problem(f'{s.name}: two lists are mixed at {sync_doc.short(es[i][1], 60)}; change that place in the Doc by hand')
                lost.add(i)
            if sync_doc.ptext(es[i][0]).startswith('\t'): raise sync_doc.Problem(f'{s.name}: a paragraph between list items starts with a tab: {sync_doc.short(es[i][1], 60)}')
            mine(i)
        first, last, tabs = es[span[0]][0]['startIndex'], es[span[-1]][0]['endIndex'], sum(level(bullet(es[i][1])) for i in m)
        reqs.append({'deleteParagraphBullets': {'range': s.rng(first, last - 1)}} if last - 1 > first else {'deleteParagraphBullets': {'range': s.rng(first, last)}})
        reqs.extend({'insertText': {'location': s.loc(es[i][0]['startIndex']), 'text': '\t' * level(bullet(es[i][1]))}} for i in reversed(m) if level(bullet(es[i][1])))
        reqs.append({'createParagraphBullets': {'range': s.rng(first, max(first + 1, last + tabs - 1)), 'bulletPreset': preset(SL, name)}})
        for i in span:
            if i not in m: reqs.append({'deleteParagraphBullets': {'range': s.rng(es[i][0]['startIndex'], es[i][0]['endIndex'])}})
        diffs['list'] += len(m); lost -= set(m); drop -= set(span)

    size = lambda name: members[name][-1] - members[name][0]
    for name in sorted(members, key=lambda x: -size(x)):
        m = members[name]
        if not lost & set(m): continue
        if name in s.outline and any(i not in lost for i in m):
            raise sync_doc.Problem(f'{s.name}: the numbering of {sync_doc.short(es[min(lost & set(m))][1], 60)} cannot be set through Google\'s interface')
        if look(SL, bullet(es[m[0]][1])) == 'number':
            for where, g in itertools.groupby(m, key=lambda i: es[i][2]):
                g = list(g)
                if lost & set(g): make(name, g, list(range(g[0], g[-1] + 1)))
        else:
            run = []
            for i in m + [None]:
                if run and (i is None or i != run[-1] + 1 or es[i][2] != es[run[0]][2]):
                    if lost & set(run): make(name, run, run)
                    run = []
                if i is not None: run.append(i)
    for i in sorted(drop):
        L = es[i][0]; mine(i); diffs['list'] += 1
        reqs.append({'deleteParagraphBullets': {'range': s.rng(L['startIndex'], L['endIndex'])}})
    if not reqs:
        a, b = numbers(TL, [e[0] for e in es]), numbers(SL, [e[1] for e in es])
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                diffs['list number'] += 1
                if len(s.samples) < 40: s.samples.append(f'number {x} instead of {y}: {sync_doc.short(es[i][1], 50)}')
    return reqs
