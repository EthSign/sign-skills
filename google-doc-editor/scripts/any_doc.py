"""The steps behind google_doc.py: open a Doc as text, save the edited text into it, bring it to its shared copy.

Nothing has to be set up for a Doc: a link, an ID or some words of its title are enough. doc_text.py turns a tab into
text and back, sync_doc.py makes the edits.
"""
import argparse, collections, concurrent.futures, difflib, io, json, re, subprocess, tempfile, time, unicodedata, zipfile
from pathlib import Path
from xml.etree import ElementTree

import gdoc
import doc_text
import sync_doc as sync
from sync_doc import Problem, load, store, walk_tabs

WORK = gdoc.HOME / 'docs'
RUNS = gdoc.HOME / 'runs'
SET = gdoc.settings()
DRIVE = 'https://www.googleapis.com/drive/v3/files'
DOC, FOLDER = 'application/vnd.google-apps.document', 'application/vnd.google-apps.folder'
VERSION = re.compile(r'\b[Vv]?\d+(?:\.\d+)+\b')


def tell(*a): print(*a, flush=True)


# ---------------------------------------------------------------- which Doc

def catalog(s):
    """Every Doc the service account can open: {id: name, folders from the top down}."""
    out, token = [], None
    while True:
        r = gdoc.call(s, 'GET', DRIVE, params=dict({'q': f"trashed=false and (mimeType='{DOC}' or mimeType='{FOLDER}')", 'pageSize': 1000, 'fields': 'nextPageToken,files(id,name,mimeType,parents)',
                                                    'supportsAllDrives': 'true', 'includeItemsFromAllDrives': 'true'}, **({'pageToken': token} if token else {}))).json()
        out += r.get('files', []); token = r.get('nextPageToken')
        if not token: break
    by = {f['id']: f for f in out}
    def path(f):
        p = []
        while f.get('parents') and f['parents'][0] in by and len(p) < 12: f = by[f['parents'][0]]; p.insert(0, f['name'])
        return p
    return {f['id']: dict(f, path=path(f)) for f in out if f['mimeType'] == DOC}


def pairs(): return load(WORK / 'pairs.json') if (WORK / 'pairs.json').exists() else {}


def side(f):
    """'shared' for the copy that other people read, 'original' for the Doc it is made from, else None."""
    for k, names in (('shared', SET['sharedFolders']), ('original', SET['originalFolders'])):
        if any(p.lower().startswith(n.lower()) for p in f['path'] for n in names): return k
    known = pairs()
    return 'shared' if f['id'] in known.values() else 'original' if f['id'] in known else None


def archived(f): return any(p.lower() == SET['archiveFolder'].lower() for p in f['path'])


def plain_name(name):
    """A title without what differs between the original and the shared copy."""
    n = VERSION.sub(' ', re.sub(r'\((?:internal draft|internal|draft|original)\)|\[[^\]]*\]', ' ', name, flags=re.I))
    for w in SET['ignoreInTitles']: n = re.sub(rf'(?<!\w){re.escape(w)}(?!\w)', ' ', n, flags=re.I)
    return ' '.join(re.findall(r'\w+', n.lower()))


def fetch(s, i):
    """A Doc by its ID; the listing misses files of the last minutes."""
    get = lambda x: gdoc.call(s, 'GET', f'{DRIVE}/{x}', params={'fields': 'id,name,mimeType,parents', 'supportsAllDrives': 'true'}).json()
    first = s.get(f'{DRIVE}/{i}', params={'fields': 'id', 'supportsAllDrives': 'true'})
    if first.status_code in (403, 404): raise Problem(f'this Doc cannot be opened: {i}\nEither the link is wrong or the Doc is not shared with {gdoc.account()}. Share it, or its folder, with that address as Editor')
    f = g = get(i); path = []
    while g.get('parents') and len(path) < 12: g = get(g['parents'][0]); path.insert(0, g['name'])
    return dict(f, path=path)


def find(s, docs, given):
    m = re.search(r'/d/([\w-]{20,})', given) or re.fullmatch(r'([\w-]{25,})', given.strip())
    if m:
        if m.group(1) not in docs: docs[m.group(1)] = fetch(s, m.group(1))
        return docs[m.group(1)]
    words = re.findall(r'\w+', given.lower())
    hits = [f for f in docs.values() if not archived(f) and all(w in f['name'].lower() for w in words)]
    names = {plain_name(f['name']) for f in hits}
    if len(names) > 1 and plain_name(given) in names: hits = [f for f in hits if plain_name(f['name']) == plain_name(given)]; names = {plain_name(given)}
    ours = [f for f in hits if side(f) != 'shared'] or hits
    if len(names) == 1 and len(ours) == 1: return ours[0]
    raise Problem(f'{len(hits)} Docs match "{given}"' + ('; give the link of one:' + ''.join(f'\n  {f["name"]}  ({" / ".join(f["path"][-2:])})  {f["id"]}' for f in hits[:12]) if hits else '. A Doc that was made or shared a moment ago is listed late: give its link. Else share it with ' + gdoc.account()))


def tab_ids(s, doc): return [t['tabProperties']['tabId'] for t in walk_tabs(gdoc.call(s, 'GET', f'https://docs.googleapis.com/v1/documents/{doc}', params={
    'includeTabsContent': 'true', 'fields': 'tabs(tabProperties(tabId),childTabs(tabProperties(tabId),childTabs(tabProperties(tabId))))'}).json()['tabs'])]


def twin(s, docs, f):
    """The copy of this Doc on the other side: the same title and the same tabs, which only a copy has."""
    known = pairs(); known.update({b: a for a, b in known.items()})
    if known.get(f['id']) in docs: return docs[known[f['id']]]
    other = {'original': 'shared', 'shared': 'original'}.get(side(f))
    near = [g for g in docs.values() if other and side(g) == other and not archived(g) and plain_name(g['name']) == plain_name(f['name'])]
    if near:
        mine = tab_ids(s, f['id'])
        near = [g for g in near if tab_ids(s, g['id']) == mine]
    if len(near) > 1: raise Problem('more than one Doc could be the other copy: ' + ', '.join(f'{g["name"]} ({g["id"]})' for g in near) + '. Say which with --to ID')
    if near: pair(*((f, near[0]) if other == 'shared' else (near[0], f)))
    return near[0] if near else None


def pair(original, shared):
    WORK.mkdir(parents=True, exist_ok=True)
    store(WORK / 'pairs.json', dict({a: b for a, b in pairs().items() if shared['id'] not in (a, b)}, **{original['id']: shared['id']}))


def read(s, doc): return gdoc.call(s, 'GET', f'https://docs.googleapis.com/v1/documents/{doc}', params={'includeTabsContent': 'true', 'prettyPrint': 'false'}).json()


# ---------------------------------------------------------------- the text files

class Files:
    """The tabs of a Doc as text: <folder>/<n>-<tab>.md to edit, and below .doc/ the text as the Doc had it."""
    def __init__(self, f):
        self.f = f
        slug = re.sub(r'\W+', '-', plain_name(f['name'])).strip('-')[:40]
        self.folder = next(iter(sorted(WORK.glob(f'*{f["id"][:8]}'))), WORK / f'{slug}-{f["id"][:8]}')
        self.base = self.folder / '.doc'

    def names(self): return load(self.base / 'tabs.json') if (self.base / 'tabs.json').exists() else None

    def write(self, doc, only_base=False):
        """The Doc as text, in both places."""
        tabs, texts = list(walk_tabs(doc['tabs'])), {}
        self.base.mkdir(parents=True, exist_ok=True)
        names = {t['tabProperties']['tabId']: f'{n:02d}-' + (re.sub(r'\W+', '-', t['tabProperties'].get('title', '')).strip('-')[:40] or 'tab') + '.md' for n, t in enumerate(tabs, 1)}
        for t in tabs:
            i = t['tabProperties']['tabId']; texts[i] = self.render(t)
            (self.base / names[i]).write_text(texts[i], encoding='utf-8')
            if not only_base: (self.folder / names[i]).write_text(texts[i], encoding='utf-8')
        store(self.base / 'tabs.json', names)
        return names, texts

    def render(self, t): return doc_text.Tab(t).text(f'{self.f["name"]} · tab {t["tabProperties"].get("title", "")} · one line is one paragraph, see the README of google-doc-editor')

    def edited(self):
        """{tab: text} that was changed since the Doc was opened."""
        out = {}
        for i, n in (self.names() or {}).items():
            mine, base = (self.folder / n).read_text(encoding='utf-8'), (self.base / n).read_text(encoding='utf-8')
            if doc_text.units_of(mine) != doc_text.units_of(base): out[i] = mine
        return out


def merge(base, mine, live):
    """(text with both edits, whether they met in one place)."""
    with tempfile.TemporaryDirectory() as d:
        ps = [Path(d) / n for n in ('mine', 'base', 'live')]
        for p, x in zip(ps, (mine, base, live)): p.write_text(x, encoding='utf-8')
        r = subprocess.run(['git', 'merge-file', '-p', '--diff3', '-L', 'your edit', '-L', 'before', '-L', 'the Doc now', *map(str, ps)], capture_output=True)
        if r.returncode < 0 or r.returncode > 127: raise Problem(r.stderr.decode())
        return r.stdout.decode('utf-8'), r.returncode > 0


# ---------------------------------------------------------------- new pictures

PNG = re.compile(r'<image ((?:/|~|\.)[^<>]*?\.(?:png|jpe?g|gif))(?: width=(\d+))?>', re.I)


def convert(s, doc, data):
    """Load a Word file into the picture Doc and read what Google made of it."""
    run, edge = f'run-{time.time_ns()}', f'cut-{time.time_ns()}'
    word = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    body = (f'--{edge}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps({"appProperties": {"run": run}})}\r\n'
            f'--{edge}\r\nContent-Type: {word}\r\n\r\n').encode() + data + f'\r\n--{edge}--'.encode()
    gdoc.call(s, 'PATCH', f'https://www.googleapis.com/upload/drive/v3/files/{doc}', data=body, headers={'Content-Type': f'multipart/related; boundary={edge}'},
              params={'uploadType': 'multipart', 'supportsAllDrives': 'true', 'fields': 'id'})
    got = read(s, doc)
    now = gdoc.call(s, 'GET', f'{DRIVE}/{doc}', params={'fields': 'appProperties', 'supportsAllDrives': 'true'}).json()
    if now.get('appProperties', {}).get('run') != run: raise Problem('another run used the picture Doc at the same moment; run this again')
    return got['tabs'][0]['documentTab']


def pictures_in(x):
    """The picture elements of some blocks, in document order."""
    if isinstance(x, list): return [p for v in x for p in pictures_in(v)]
    if not isinstance(x, dict): return []
    return ([x['inlineObjectElement']] if 'inlineObjectElement' in x else []) + [p for v in x.values() for p in pictures_in(v)]


def new_pictures(s, texts, live):
    """{tag: inline object} for picture files named in the text. Google takes pictures from a link only: a temporary Doc hands them out."""
    tags = {m.group(0): m for t in texts for m in PNG.finditer(t)}
    if not tags: return {}
    if not SET['pictureDoc']: raise Problem(f'new pictures need "pictureDoc" in {gdoc.HOME / "settings.json"}: the ID of an empty Doc the tool may overwrite. Nothing was changed')
    from PIL import Image
    style = live['tabs'][0]['documentTab'].get('documentStyle', {}); mag = lambda k, d: style.get(k, {}).get('magnitude', d)
    room = style.get('pageSize', {}).get('width', {}).get('magnitude', 595) - mag('marginLeft', 72) - mag('marginRight', 72)
    files, body, rels, sizes = {}, '', '', []
    for n, m in enumerate(tags.values()):
        f = Path(m.group(1)).expanduser()
        if not f.is_absolute() or not f.exists(): raise Problem(f'picture not found (give the whole path): {m.group(1)}')
        w, h = Image.open(f).size; to = min(float(m.group(2) or 0) or min(room, w * 0.75), room); x, y = round(to * 12700), round(to * h / w * 12700)
        name = f'media/{n}{f.suffix.lower()}'; files['word/' + name] = f.read_bytes(); sizes.append((to, to * h / w))
        rels += f'<Relationship Id="r{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="{name}"/>'
        body += (f'<w:p><w:r><w:drawing><wp:inline><wp:extent cx="{x}" cy="{y}"/><wp:docPr id="{n + 1}" name="p{n}"/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic>'
                 f'<pic:nvPicPr><pic:cNvPr id="{n + 1}" name="p{n}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="r{n}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
                 f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{x}" cy="{y}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')
    x = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'; pk = 'http://schemas.openxmlformats.org/package/2006/'; od = 'http://schemas.openxmlformats.org/'
    files.update({'[Content_Types].xml': f'{x}<Types xmlns="{pk}content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                  '<Default Extension="png" ContentType="image/png"/><Default Extension="jpg" ContentType="image/jpeg"/><Default Extension="jpeg" ContentType="image/jpeg"/><Default Extension="gif" ContentType="image/gif"/>'
                  '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
                  '_rels/.rels': f'{x}<Relationships xmlns="{pk}relationships"><Relationship Id="d" Type="{od}officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
                  'word/_rels/document.xml.rels': f'{x}<Relationships xmlns="{pk}relationships">{rels}</Relationships>',
                  'word/document.xml': f'{x}<w:document xmlns:w="{od}wordprocessingml/2006/main" xmlns:r="{od}officeDocument/2006/relationships" xmlns:wp="{od}drawingml/2006/wordprocessingDrawing" '
                  f'xmlns:a="{od}drawingml/2006/main" xmlns:pic="{od}drawingml/2006/picture"><w:body>{body}<w:p/></w:body></w:document>'})
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for n, data in files.items(): z.writestr(n, data)
    tab = convert(s, SET['pictureDoc'], out.getvalue())
    got = [tab['inlineObjects'][e['inlineObjectId']] for e in pictures_in(tab['body']['content'])]
    if len(got) != len(tags): raise Problem(f'{len(tags)} pictures sent to Google, {len(got)} came back')
    for o, (w, h) in zip(got, sizes): o['inlineObjectProperties']['embeddedObject']['size'] = {'width': {'magnitude': w, 'unit': 'PT'}, 'height': {'magnitude': h, 'unit': 'PT'}}
    return dict(zip(tags, got))


# ---------------------------------------------------------------- the steps

def start(args, write=True):
    s = gdoc.session(write)
    docs = catalog(s)
    f = find(s, docs, args.doc)
    return s, docs, f


def open_doc(args):
    """The Doc as text files. Edits that are not saved yet stay, unless --again."""
    s, docs, f = start(args, False); files = Files(f)
    waiting = files.edited()
    if waiting and not args.again:
        tell('This Doc is open with edits that are not saved: ' + ', '.join(str(files.folder / files.names()[i]) for i in waiting) + '\nSave them with "save", or add --again to drop them.')
        return False
    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        t = ex.submit(twin, s, docs, f); names, _ = files.write(read(s, f['id'])); other = t.result()
    tell(f'{f["name"]} ({" / ".join(f["path"][-2:])})' + (f'\n  shared copy: {other["name"]}' if other and side(other) == 'shared' else ''))
    for n in names.values(): tell(f'  {files.folder / n}')
    return True


def run(cfg, args, cmd, shared):
    ns = argparse.Namespace(cmd=cmd, all=args.all, no_pages=False, pre=None, work=None, shared=shared, careful=args.careful, overwrite=args.overwrite)
    ok, lines = sync.run_job(cfg, ns)
    tell('\n'.join(lines))
    return ok


def ids(tab): return tab['documentTab'].get('inlineObjects', {})


def save(args, plan=False):
    """The edited text into the Doc it was opened from."""
    s, docs, f = start(args); files = Files(f); own_way(f)
    if files.names() is None: raise Problem(f'open the Doc first: google_doc.py open "{args.doc}"')
    with concurrent.futures.ThreadPoolExecutor(3) as ex:
        t, d = ex.submit(twin, s, docs, f), ex.submit(read, s, f['id'])
        extra = ex.submit(read, s, find(s, docs, args.source_doc)['id']) if args.source_doc else None
        other, live, extra = t.result(), d.result(), extra.result() if extra else None
    mine, names, met = files.edited(), files.names(), []
    start_doc = before(f['id'], live); half = start_doc is not live
    if half:                                  # an earlier run stopped half-way: build the same result again, from the Doc before it
        now = {t['tabProperties']['tabId']: t for t in walk_tabs(live['tabs'])}
        for t in walk_tabs(start_doc['tabs']): ids(t).update({k: v for k, v in ids(now[t['tabProperties']['tabId']]).items() if k in ids(t)})      # links that still work
    mark = args.marks or (not args.no_marks and 'shared' in (side(f), other and side(other)))
    if args.clear_marks: mine = {i: re.sub(r'(?<!\\)</?mark>', '', mine.get(i) or (files.folder / n).read_text(encoding='utf-8')) for i, n in names.items()}
    tabs = {t['tabProperties']['tabId']: doc_text.Tab(t) for t in walk_tabs(start_doc['tabs'])}
    if set(tabs) != set(names): raise Problem('tabs were added to the Doc or removed from it since it was opened; open it again')
    want = {}
    for i, text in mine.items():
        base, now = (files.base / names[i]).read_text(encoding='utf-8'), files.render(tabs[i].tab)
        if doc_text.units_of(now) != doc_text.units_of(base):
            text, both = merge(base, text, now)
            tell(f'  {names[i]}: somebody edited the Doc since it was opened; ' + ('both edits touch the same place' if both else 'both edits are kept'))
            if both: (files.folder / names[i]).write_text(text, encoding='utf-8'); (files.base / names[i]).write_text(now, encoding='utf-8'); met.append(names[i])
        want[i] = text
    if met: raise Problem('nothing was changed. Choose the right text between <<<<<<< and >>>>>>> in ' + ', '.join(str(files.folder / n) for n in met) + ', then run this again')
    want = {i: doc_text.units_of(x) for i, x in want.items()}
    want = {i: x for i, x in want.items() if x != (tabs[i].frame_lines, tabs[i].lines)}
    if not want:
        tell('Nothing to save: the text says what the Doc says.')
        if not plan and not mine: files.write(live)
        return True
    for i, (frames, lines) in want.items():
        new, told = doc_text.renumber(tabs[i].lines, list(lines)); want[i] = frames, new, lines
        for x in told: tell(f'  {tabs[i].tab["tabProperties"].get("title", i)}: {x}')
    pictures = new_pictures(s, ['\n'.join(x[1]) for x in want.values()], live)
    built, moved = {}, 0
    others = [t for t in tabs.values()] + [doc_text.Tab(t) for t in (walk_tabs(extra['tabs']) if extra else ())]
    for i, (frames, lines, had) in want.items():
        b = doc_text.Builder(tabs[i], mark, pictures, [t for t in others if t is not tabs[i]])
        built[i] = b.build(frames, lines, had); moved += b.moved
    if mark: tell('  New words are highlighted' + (f'; {moved} blocks that only moved are not' if moved else '') + '.')
    one_language(tabs, want)
    cfg = {'doc': f['id'], 'external': side(f) == 'shared', 'live': live, 'built': {'text': dict(live, tabs=list(built.values()))}, 'highlight': 'keep', 'frames': True, 'quiet': True,
           'sections': [{'name': tabs[i].tab['tabProperties'].get('title', i), 'tab': i, 'scratch': 'text', 'scratchTab': i, 'exact': True} for i in want],
           'knownPictures': {sync.picture_key(i, k): k for i in want for k in ids(tabs[i].tab)}, 'typeNumbers': doc_text.typed_numbers, 'marks': marks(s, f['id'], live)}
    args.overwrite = True                                   # what others edited was merged above
    ok = run(cfg, args, 'plan' if plan else 'apply', args.shared)
    if ok and not plan:
        files.write(load(RUNS / f['id'] / 'last.json')['content'])
        tell(f'Saved: https://docs.google.com/document/d/{f["id"]}/edit')
    return ok or plan


def one_language(tabs, want):
    """A Doc with the same text in two scripts, such as Latin and Cyrillic: say so when only one of them was edited."""
    def script(t):
        c = collections.Counter(unicodedata.name(ch, '?').split()[0] for ch in ' '.join(t.lines)[:4000] if ch.isalpha()); return c.most_common(1)[0][0] if c else None
    now, all_of = {script(tabs[i]) for i in want}, {script(t) for t in tabs.values()} - {None}
    if len(now) == 1 and len(all_of) > 1: tell(f'  Only text in {now.pop().capitalize()} script changed. If another tab says the same thing in another language, change it too.')


def bookmarks(s, doc, live, tab):
    """{bookmark: (words of its paragraph, heading at or above it)}. Only the Word export tells where a bookmark is."""
    r = s.get(f'https://docs.google.com/document/d/{doc}/export', params={'format': 'docx', 'tab': tab}, timeout=300)
    if r.status_code != 200: raise Problem(f'Google refused the Word export that tells where the bookmarks are ({r.status_code}); run this again in a minute')
    w = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    names, links, wait, heading = {}, [], [], ''
    t = next(t for t in walk_tabs(live['tabs']) if t['tabProperties']['tabId'] == tab)
    heads = {sync.plain_words(words): words for _, _, words in sync.headings(t)}
    for e in ElementTree.fromstring(zipfile.ZipFile(io.BytesIO(r.content)).read('word/document.xml')).iter():
        if e.tag == w + 'bookmarkStart': wait.append(e.get(w + 'name'))
        elif e.tag == w + 'p':
            text = ''.join(x.text or '' for x in e.iter(w + 't')); wait += [x.get(w + 'name') for x in e.iter(w + 'bookmarkStart')]
            style = e.find(f'{w}pPr/{w}pStyle')
            if style is not None and style.get(w + 'val', '').startswith('Heading') and text.strip(): heading = heads.get(sync.plain_words(text), text.strip())
            for n in wait: names.setdefault(n, (text, heading))
            wait = []
            links += [(''.join(x.text or '' for x in h.iter(w + 't')), h.get(w + 'anchor')) for h in e.iter(w + 'hyperlink') if h.get(w + 'anchor')]
    ours = []
    for e in t['documentTab']['body']['content']:
        for p in doc_text.paragraphs(e):
            last = None
            for run in p['paragraph']['elements']:
                l = run.get('textRun', {}).get('textStyle', {}).get('link', {}); l = l.get('bookmark') or l.get('heading')
                if l and l == last: ours[-1][0] += run['textRun']['content']
                elif l: ours.append([run['textRun']['content'], l['id']])
                last = l
    out = {}
    for m in difflib.SequenceMatcher(None, [x.strip() for x, _ in ours], [x.strip() for x, _ in links], autojunk=False).get_matching_blocks():
        for k in range(m.size):
            if links[m.b + k][1] in names: out[ours[m.a + k][1]] = names[links[m.b + k][1]]
    return out


def marks(s, doc, live):
    def all_of(tabs):
        out = {}
        for t in tabs: out.update(bookmarks(s, doc, live, t))
        return out
    return all_of


def own_way(*docs):
    """Stop for a Doc that is made another way, such as from a source elsewhere: an edit here would be lost, or undo that one's."""
    for f in docs:
        if f and f['id'] in SET['keepOut']: raise Problem(f'"{f["name"]}" is not edited with this tool: {SET["keepOut"][f["id"]]}. Nothing was changed')


def share(args, plan=False):
    """The original into the copy that other people read."""
    s, docs, f = start(args)
    other = docs.get(find(s, docs, args.to)['id']) if args.to else twin(s, docs, f)
    if args.to and (f['id'] == other['id'] or side(f) == 'shared' or side(other) == 'original'):
        raise Problem(f'name the original first and the shared copy after --to; here "{f["name"]}" would replace the text of "{other["name"]}". Nothing was changed')
    if other and side(f) == 'shared': f, other = other, f
    own_way(f, other)
    if not other:
        raise Problem(f'no shared copy of "{f["name"]}" was found. Name it with --to. For the first copy use a Drive connector or "File > Make a copy": the service account cannot make files. Nothing was changed')
    waiting = Files(f).edited()
    if waiting: raise Problem('the text has edits that are not in the original yet: run "save" first')
    with concurrent.futures.ThreadPoolExecutor(2) as ex: source, live = ex.map(lambda d: read(s, d), (f['id'], other['id']))
    a, b = ({t['tabProperties']['tabId']: t for t in walk_tabs(d['tabs'])} for d in (source, live))
    if set(a) != set(b): raise Problem('the two Docs do not have the same tabs: ' + ', '.join(t['tabProperties']['title'] for i, t in {**a, **b}.items() if (i in a) != (i in b)) + '. Add or remove the tab by hand first')
    if args.to and pairs().get(f['id']) != other['id']:            # a wrong link here would replace a whole other document
        there, here = ([x for t in words(d) for x in t if x.strip()] for d in (live, source))
        if there and len(set(there) & set(here)) < 0.3 * len(set(there)) and not (args.overwrite and not plan):
            raise Problem(f'"{other["name"]}" has hardly any text in common with "{f["name"]}". Nothing was changed. If it is the right Doc, run share with --overwrite')
        pair(f, other)
    name = other['name']
    if args.new_version:
        if not plan: name = keep_old(s, args, other, live)
        if not name: return False
    state = WORK / 'pictures.json'; known = load(state) if state.exists() else {}
    cfg = {'doc': other['id'], 'external': True, 'live': live, 'built': {'original': source}, 'highlight': 'keep', 'frames': True, 'quiet': True, 'baseline': True,
           'sections': [{'name': t['tabProperties'].get('title', i), 'tab': i, 'scratch': 'original', 'scratchTab': i, 'exact': True} for i, t in b.items()],
           'knownPictures': known.get(other['id'], {}), 'typeNumbers': doc_text.typed_numbers, 'marks': marks(s, f['id'], source)}
    ok = run(cfg, args, 'plan' if plan else 'apply', True)
    if ok or plan: store(state, dict(load(state) if state.exists() else {}, **{other['id']: cfg['knownPictures']}))
    if ok and not plan:
        if name != other['name']:
            gdoc.call(s, 'PATCH', f'{DRIVE}/{other["id"]}', json={'name': name}, params={'supportsAllDrives': 'true', 'fields': 'id'}); tell(f'Renamed: {other["name"]} -> {name}')
        tell(f'Shared Doc: https://docs.google.com/document/d/{other["id"]}/edit (same link as before)\n'
             'Still to do by hand: any page that names the version of this document.')
    return ok or plan


def keep_old(s, args, other, live):
    """Before a new version: a copy of the old one in the Archive. Returns the new name, or None when the copy is still to be made."""
    name = VERSION.sub(args.new_version, other['name'], 1) if VERSION.search(other['name']) else f'{other["name"]} {args.new_version}'
    parent, old_folder = other['parents'][0], SET['archiveFolder']
    found = gdoc.call(s, 'GET', DRIVE, params={'q': f"'{parent}' in parents and mimeType='{FOLDER}' and name='{old_folder}' and trashed=false", 'fields': 'files(id)', 'supportsAllDrives': 'true', 'includeItemsFromAllDrives': 'true'}).json()['files']
    if not found: raise Problem(f'the folder of {other["name"]} has no folder "{old_folder}"; make one first')
    return archive(s, args.archive_copy, other, before(other['id'], live), found[0]['id'], f'New version {args.new_version}') and name


def before(doc, live):
    """The Doc as it was before a run that stopped half-way; the Doc as it is when there is none."""
    state = RUNS / doc / 'unfinished.json'
    if not state.exists(): return live
    old = load(load(state)['pre']); return old.get('content', old)


def words(doc): return [[sync.full_key(e) for e in t['documentTab']['body']['content']] for t in walk_tabs(doc['tabs'])]


def archive(s, copy_id, other, live, folder, why):
    """Whether the Archive holds the version that is about to be replaced; says how to make the copy when it does not."""
    if not copy_id:
        tell(f'{why}; the shared Doc is still {other["name"]}. First keep a copy of it. The service account cannot make files, so use a Drive connector or "File > Make a copy":\n'
             f'  file {other["id"]}  title "{other["name"]}"  into folder {folder}\n'
             'Then run "share" again with --archive-copy and the ID of the copy. Nothing was changed.')
        return False
    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        kept, place = ex.submit(read, s, copy_id), ex.submit(lambda: gdoc.call(s, 'GET', f'{DRIVE}/{copy_id}', params={'fields': 'name,parents', 'supportsAllDrives': 'true'}).json())
        kept, place = kept.result(), place.result()
    if copy_id == other['id'] or words(kept) != words(live): raise Problem('the archive copy does not have the text of the shared Doc')
    if place['name'] != other['name'] or place.get('parents') != [folder]:
        gdoc.call(s, 'PATCH', f'{DRIVE}/{copy_id}', json={'name': other['name']}, params={'supportsAllDrives': 'true', 'fields': 'id', 'addParents': folder,
                  'removeParents': ','.join(p for p in place.get('parents', []) if p != folder)})
    tell(f'Archive: {other["name"]} kept, equal to the shared Doc')
    return True


def preview(args): return share(args, True) if args.shared else save(args, True)


def show(args):
    """Every Doc the account can open, originals with their shared copies."""
    docs = {i: f for i, f in catalog(gdoc.session(False)).items() if not archived(f) and i != SET['pictureDoc']}
    if not docs: tell(f'No Doc is listed for {gdoc.account()}. Share the Docs or their folder with it as Editor. After sharing, Google lists them some minutes late; "open LINK" works at once.'); return True
    known, shared, left = pairs(), [f for f in docs.values() if side(f) == 'shared'], []
    for f in sorted(docs.values(), key=lambda f: f['name'].lower()):
        if side(f) == 'shared': continue
        to = [g for g in shared if g['id'] == known.get(f['id'])] or [g for g in shared if side(f) and plain_name(g['name']) == plain_name(f['name'])]
        tell(f'{f["name"]}' + (f'  (not edited here: {SET["keepOut"][f["id"]]})' if f['id'] in SET['keepOut'] else '') + ''.join(f'  ->  {g["name"]}' for g in to)); left += [g['id'] for g in to]
    for g in sorted(shared, key=lambda f: f['name'].lower()):
        if g['id'] not in left: tell(f'(shared only)  {g["name"]}')
    return True
