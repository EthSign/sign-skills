"""Google access for the other scripts: the home folder with key and settings, a signed-in session, and patient calls.

Everything personal is kept outside the skill, in ~/.google-doc-editor (or the folder named in GOOGLE_DOC_EDITOR_HOME):

  service-account.json    the key; or name another file in GOOGLE_DOC_EDITOR_KEY
  google-cloud.json       the names of the project and the account when `setup --new-key` made them
  settings.json           optional, see SETTINGS
  env/                    the private Python environment that `google_doc.py setup` makes
  docs/                   the opened Docs as text
  runs/                   what the tool read and exported, to compare the next run with
"""
import functools, json, os, sys, time, warnings
from pathlib import Path

HOME = Path(os.environ.get('GOOGLE_DOC_EDITOR_HOME', '~/.google-doc-editor')).expanduser()
KEY = Path(os.environ.get('GOOGLE_DOC_EDITOR_KEY', HOME / 'service-account.json')).expanduser()
SCOPES = ['https://www.googleapis.com/auth/documents', 'https://www.googleapis.com/auth/drive']
SETTINGS = {
    'originalFolders': ['[Internal]'],   # a Doc below a folder whose name starts like this is an original
    'sharedFolders': ['[External]'],     # below one of these it is the copy that other people read
    'archiveFolder': 'Archive',          # the folder beside a shared copy that keeps its old versions
    'ignoreInTitles': [],                # words that only one of the two titles has, such as a customer's name
    'pictureDoc': '',                    # ID of an empty Doc the tool may overwrite; needed for new pictures only
    'keepOut': {},                       # {ID of a Doc: what to use for it instead}; save and share refuse it
}


def settings():
    f = HOME / 'settings.json'
    mine = json.loads(f.read_text(encoding='utf-8')) if f.exists() else {}
    unknown = set(mine) - set(SETTINGS)
    if unknown: sys.exit(f'{f}: unknown settings {", ".join(sorted(unknown))}; known are {", ".join(SETTINGS)}')
    return dict(SETTINGS, **mine)


def python():
    """The Python of the private environment."""
    return HOME / 'env' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def use_private_env():
    """Run on with the private environment, so that a plain `python3` is enough."""
    if python().exists() and Path(sys.prefix).resolve() != (HOME / 'env').resolve():
        os.execv(str(python()), [str(python()), '-W', 'ignore', *sys.argv])


def account():
    """The address that Docs are shared with."""
    return json.loads(KEY.read_text(encoding='utf-8'))['client_email']


def session(write=True):
    """A signed-in session; write=False can only read, whatever the caller does with it."""
    warnings.filterwarnings('ignore', category=FutureWarning)
    if not KEY.exists(): sys.exit(f'No service-account key at {KEY}. See SETUP.md of this skill.')
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import AuthorizedSession
    except ImportError: sys.exit('The private Python environment is missing: run "google_doc.py setup" first.')
    creds = service_account.Credentials.from_service_account_file(str(KEY), scopes=SCOPES if write else [x + '.readonly' for x in SCOPES])

    class Session(AuthorizedSession):
        def request(self, method, url, **kw):
            go = super().request
            if method.upper() != 'GET': return go(method, url, **kw)       # a write is never repeated blindly: it may have arrived
            kw.pop('timeout', None)
            return patient(lambda wait: go(method, url, timeout=wait, **kw))
    sign_in(creds)
    return Session(creds)


def sign_in(creds, waits=(2, 4, 8, 16, 30)):
    """Get the token now; nothing has been sent yet, so it can always be tried again. Some of Google's servers know
    a new key minutes before the others, and a connection can drop."""
    from google.auth.exceptions import RefreshError, TransportError
    from google.auth.transport.requests import Request
    request = functools.partial(Request(), timeout=20)
    for wait in (*waits, None):
        try: return creds.refresh(request)
        except TransportError as e:
            if wait is None: sys.exit(f'No connection to Google: {str(e)[:300]}')
            print('  the connection to Google dropped; trying again', file=sys.stderr, flush=True)
            time.sleep(min(wait, 4))
        except RefreshError as e:
            if wait is None or 'Invalid JWT Signature' not in str(e):
                sys.exit(f'Google does not accept the key at {KEY}: {e.args[0] if e.args else e}\nIf it was made a few minutes ago, try again a little later. Else the key or its account was deleted: see SETUP.md.')
            print('  Google does not know this key everywhere yet; trying again', file=sys.stderr, flush=True)
            time.sleep(wait)


def patient(get, waits=(45, 120, 300)):
    """Something that only reads, tried again when the connection drops or stays silent."""
    import requests
    for n, wait in enumerate(waits):
        try: return get((10, wait))
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout, requests.exceptions.ChunkedEncodingError):
            if n == len(waits) - 1: raise
            print('  the connection to Google dropped; trying again', file=sys.stderr, flush=True)
            time.sleep(n + 1)


def call(s, method, url, **kw):
    for attempt in range(5):
        r = s.request(method, url, timeout=300, **kw)
        if r.status_code in (429, 500, 502, 503) and attempt < 4:
            print(f'  Google is busy ({r.status_code}); trying again', file=sys.stderr, flush=True)
            time.sleep(2 ** attempt * 2); continue
        if r.status_code >= 400:
            sys.exit(f'{method} {url} -> {r.status_code}\n{r.text[:2000]}')
        return r


def batches(reqs, limit):
    out, cur, n = [], [], 0
    for q in reqs:
        b = len(json.dumps(q, ensure_ascii=False))
        if cur and n + b > limit: out.append(cur); cur, n = [], 0
        cur.append(q); n += b
    if cur: out.append(cur)
    return out
