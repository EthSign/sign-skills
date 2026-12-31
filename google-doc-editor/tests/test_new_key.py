"""Offline tests for new_key.py and the set-up command, with a stand-in for gcloud. Nothing is made in Google Cloud."""
import contextlib, io, json, os, stat, sys, tempfile, types, unittest, unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import gdoc
import new_key as N

FAKE = f'''#!{sys.executable}
import json, os, sys
from pathlib import Path
box = Path(os.environ['FAKE_GCLOUD']); a = sys.argv[1:]; state = json.loads((box / 'state.json').read_text())
(box / 'log').open('a').write(' '.join(a) + chr(10))
for words, answer in state.get('fail', []):
    if words in ' '.join(a): sys.exit(answer)
def done(kind): state['made'].append(kind); (box / 'state.json').write_text(json.dumps(state))
if a[:2] == ['auth', 'list']: print(chr(10).join(state['accounts']))
elif a[:2] == ['projects', 'describe']: print(a[2]) if 'project' in state['made'] else sys.exit('NOT_FOUND')
elif a[:2] == ['projects', 'create']: done('project')
elif a[:3] == ['iam', 'service-accounts', 'describe']: print(a[3]) if 'account' in state['made'] else sys.exit('NOT_FOUND')
elif a[:3] == ['iam', 'service-accounts', 'create']: done('account')
elif a[:4] == ['iam', 'service-accounts', 'keys', 'create']: Path(a[4]).write_text('SECRET'); print('created key SECRET', file=sys.stderr); done('key')
'''


class NewKey(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.box = Path(d.name)
        (self.box / 'bin').mkdir(); f = self.box / 'bin' / 'gcloud'; f.write_text(FAKE); f.chmod(0o700); self.home = self.box / 'home'; self.home.mkdir()
        self.key = self.home / 'service-account.json'; self.state(accounts=['other@example.org\t', 'me@example.org\t*'])
        for p in (unittest.mock.patch.object(gdoc, 'HOME', self.home), unittest.mock.patch.object(gdoc, 'KEY', self.key), unittest.mock.patch.object(N, 'WAITS', (0, 0)),
                  unittest.mock.patch.dict(os.environ, {'PATH': f'{self.box / "bin"}{os.pathsep}{os.environ["PATH"]}', 'FAKE_GCLOUD': str(self.box)})): p.start(); self.addCleanup(p.stop)

    def state(self, **kw):
        f = self.box / 'state.json'; now = json.loads(f.read_text()) if f.exists() else {'made': []}; f.write_text(json.dumps({**now, **kw}))

    def made(self): return json.loads((self.box / 'state.json').read_text())['made']

    def run_it(self, *a, **kw):
        said = []; ok = N.make(lambda *x, **k: said.append(k.get('sep', ' ').join(map(str, x))), *a, **kw); return ok, '\n'.join(said)

    def test_without_yes_nothing_is_made_and_the_names_stay(self):
        ok, said = self.run_it(); names = json.loads((self.home / 'google-cloud.json').read_text())
        self.assertFalse(ok); self.assertEqual(self.made(), []); self.assertIn('me@example.org', said); self.assertIn(names['project'], said); self.assertIn('Nothing was made yet', said)
        self.assertEqual((self.box / 'log').read_text().split('\n')[:-1], ['auth list --format=value(account,status) --quiet'])
        self.assertIn(names['project'], self.run_it(yes=True)[1])

    def test_with_yes_all_is_made_once_and_the_key_stays_private(self):
        ok, said = self.run_it(yes=True)
        self.assertTrue(ok); self.assertEqual(self.made(), ['project', 'account', 'key']); self.assertNotIn('SECRET', said)
        self.assertEqual(stat.S_IMODE(self.key.stat().st_mode), 0o600); self.assertEqual(sorted(p.name for p in self.home.iterdir()), ['google-cloud.json', 'service-account.json'])
        log = (self.box / 'log').read_text(); self.assertNotIn('config set', log); self.assertNotIn('set-as-default', log)
        self.assertTrue(all('--account=me@example.org' in x for x in log.splitlines()[1:]))
        self.assertIn('nothing was made', self.run_it(yes=True)[1]); self.assertEqual(self.made(), ['project', 'account', 'key'])

    def test_project_names_are_ones_that_google_takes(self):
        for _ in range(50):
            self.run_it(); f = self.home / 'google-cloud.json'; p = json.loads(f.read_text())['project']; f.unlink()
            self.assertRegex(p, r'^[a-z][a-z0-9-]{4,28}[a-z0-9]$'); self.assertNotIn('google', p)

    def test_a_project_of_the_user_is_not_made_again(self):
        ok, said = self.run_it(yes=True, project='team-tools')
        self.assertTrue(ok); self.assertEqual(self.made(), ['account', 'key']); self.assertIn('exists, stays as it is', said)

    def test_a_stopped_run_goes_on_where_it_stopped(self):
        blocked = 'ERROR: FAILED_PRECONDITION: Key creation is not allowed on this service account. constraints/iam.disableServiceAccountKeyCreation'
        self.state(fail=[['keys create', blocked]])
        with self.assertRaisesRegex(N.Problem, '(?s)administrator.*exempt the project doc-editor-'): self.run_it(yes=True)
        self.assertFalse(self.key.exists()); self.assertEqual(self.made(), ['project', 'account'])
        self.state(fail=[]); self.assertTrue(self.run_it(yes=True)[0]); self.assertEqual(self.made(), ['project', 'account', 'key'])

    def test_what_google_refuses_is_said_in_plain_words(self):
        for answer, words in (('Callers must accept Terms of Service', 'has not accepted the terms'), ('You have exceeded your allotted project quota.', 'cannot make another project'),
                              ('There was a problem refreshing your current auth tokens: Reauthentication failed', 'sign-in has run out'),
                              ("PERMISSION_DENIED: Permission 'resourcemanager.projects.create' denied", 'may not make projects'), ('something new', 'something new')):
            self.state(fail=[['projects create', answer]])
            with self.assertRaisesRegex(N.Problem, words): self.run_it(yes=True)
        self.assertEqual(self.made(), [])

    def test_nobody_signed_in_and_a_wrong_account(self):
        with self.assertRaisesRegex(N.Problem, 'gcloud auth login you@example.org'): self.run_it(account='you@example.org')
        self.assertIn('Google account:   other@example.org', self.run_it(account='other@example.org')[1])
        self.state(accounts=[])
        with self.assertRaisesRegex(N.Problem, 'nobody is signed in'): self.run_it()

    def test_without_gcloud(self):
        with unittest.mock.patch.dict(os.environ, {'PATH': str(self.home)}), self.assertRaisesRegex(N.Problem, 'gcloud-cli'): self.run_it()


class Answers(unittest.TestCase):
    def test_one_good_answer_is_not_enough(self):
        """Seen on a real key: the first sign-in worked and the next one was refused."""
        plan = iter([True, False, True, True, True, True]); seen = []
        class S:
            def get(self, url, **kw): return type('R', (), {'status_code': 404 if 'documents' in url else 200})
        def session(write): seen.append(next(plan)); return S() if seen[-1] else sys.exit('refused')
        with unittest.mock.patch.object(gdoc, 'session', session), unittest.mock.patch.object(N.time, 'sleep'): self.assertTrue(N.answers())
        self.assertEqual(len(seen), 6)

    def test_it_gives_up(self):
        with unittest.mock.patch.object(gdoc, 'session', lambda write: sys.exit('refused')), unittest.mock.patch.object(N.time, 'sleep'): self.assertFalse(N.answers(seconds=0.05))


class SignIn(unittest.TestCase):
    """google-auth is only in the private environment, so its two errors are stood in for."""
    def sign_in(self, *answers):
        class RefreshError(Exception): pass
        class TransportError(Exception): pass
        mods = {'google': types.ModuleType('google'), 'google.auth': types.ModuleType('google.auth'), 'google.auth.exceptions': types.SimpleNamespace(RefreshError=RefreshError, TransportError=TransportError),
                'google.auth.transport': types.ModuleType('google.auth.transport'), 'google.auth.transport.requests': types.SimpleNamespace(Request=lambda: lambda **kw: None)}
        plan = list(answers); tried = []
        class Creds:
            def refresh(self, request):
                tried.append(1); a = plan.pop(0) if len(plan) > 1 else plan[0]
                if a: raise {'key': RefreshError('invalid_grant: Invalid JWT Signature.'), 'gone': RefreshError('invalid_grant: account not found'), 'net': TransportError('EOF')}[a]
        with unittest.mock.patch.dict(sys.modules, mods), unittest.mock.patch.object(gdoc.time, 'sleep'), contextlib.redirect_stderr(io.StringIO()): gdoc.sign_in(Creds())
        return len(tried)

    def test_a_dropped_connection_and_a_new_key_are_tried_again(self): self.assertEqual(self.sign_in('net', 'key', 'net', None), 4)

    def test_a_deleted_account_is_said_at_once(self):
        with self.assertRaisesRegex(SystemExit, 'does not accept the key'): self.sign_in('gone')

    def test_it_gives_up_with_a_sentence(self):
        with self.assertRaisesRegex(SystemExit, 'No connection to Google'): self.sign_in('net')


if __name__ == '__main__': unittest.main()
