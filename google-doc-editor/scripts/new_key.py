"""Make the user's own Google service account with gcloud: a project, the Docs and Drive interfaces, the account and its key.

`google_doc.py setup --new-key` shows what would be made and changes nothing; with --yes it is made. The key goes
straight into the home folder and is never printed. A run that stopped half-way is finished by the same command:
the names it chose are kept in google-cloud.json. gcloud's own settings stay as they are.
"""
import json, os, re, secrets, shutil, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gdoc

APIS = ['docs.googleapis.com', 'drive.googleapis.com', 'iam.googleapis.com']
WAITS = (3, 6, 12, 24)
KEYS_BLOCKED = 'https://docs.cloud.google.com/iam/docs/troubleshoot-org-policies'
# What Google answers -> what to do about it. The first match counts.
ANSWERS = [
    (r'disableServiceAccountKeyCreation|key creation is not allowed',
     'Your organisation does not allow keys for service accounts. Everything else is made. Ask the administrator of your Google Cloud organisation\n'
     f'to exempt the project {{project}} from the policy "Disable service account key creation" ({KEYS_BLOCKED}),\nthen run the same command again.'),
    (r'terms of service', 'This Google account has not accepted the terms of Google Cloud yet. Only its owner can: open https://console.cloud.google.com/ with it, accept, then run the same command again.'),
    (r'exceeded your allotted project quota|project quota|quota.{0,40}project', 'This Google account cannot make another project. Use one it has: add --project PROJECT_ID.'),
    (r'reauthenticat|invalid_grant|gcloud auth login|not have a valid (?:access|refresh) token|refreshing your current auth', 'The sign-in has run out. The user signs in again in the browser: gcloud auth login. Then run the same command again.'),
    (r'resourcemanager\.projects\.create|permission.{0,60}create projects?', 'This Google account may not make projects. Ask the administrator for one, then add --project PROJECT_ID.'),
    (r'PERMISSION_DENIED|does not have permission', 'This Google account lacks the right to do that in the project {project}. Its owner can give it the roles "Service Usage Admin", "Service Account Admin" and "Service Account Key Admin", or name another project with --project.'),
]


class Problem(Exception): pass


def gcloud(*args, ok_to_fail=False, project='', again=()):
    """One gcloud call as the chosen account; what it prints is returned, never shown, because it can name the key.
    `again` holds the seconds to wait when Google does not know a new account yet; it then has made nothing."""
    for wait in (*again, None):
        r = subprocess.run(['gcloud', *args, '--quiet'], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
        if r.returncode == 0: return r.stdout.strip()
        if ok_to_fail: return None
        if wait is None or not re.search(r'NOT_FOUND|does not exist|PERMISSION_DENIED', r.stderr) or re.search(ANSWERS[0][0], r.stderr, re.I): break
        time.sleep(wait)
    for pattern, advice in ANSWERS:
        if re.search(pattern, r.stderr, re.I | re.S): raise Problem(advice.format(project=project))
    raise Problem(f'gcloud {" ".join(args[:4])} did not work:\n' + '\n'.join(r.stderr.strip().splitlines()[-6:]))


def signed_in():
    """The Google accounts gcloud knows, the active one first."""
    rows = [x.split('\t') for x in (gcloud('auth', 'list', '--format=value(account,status)') or '').splitlines() if x.strip()]
    return [r[0] for r in sorted(rows, key=lambda r: len(r) < 2 or r[1].strip() != '*')]


def make(tell, yes=False, project=None, account=None):
    """The plan, or with yes=True all of it. Returns whether there is a key now."""
    if gdoc.KEY.is_symlink() and not gdoc.KEY.exists(): raise Problem(f'{gdoc.KEY} is a link to a file that is not there. Remove the link or bring the file back first.')
    if gdoc.KEY.exists(): tell(f'There is a key already ({gdoc.KEY}); nothing was made.'); return True
    if not shutil.which('gcloud'):
        raise Problem('gcloud, the command line of Google Cloud, is not installed. On a Mac: brew install --cask gcloud-cli\nElse: https://docs.cloud.google.com/sdk/docs/install. Then run the same command again.')
    known = signed_in()
    if not known: raise Problem('nobody is signed in to Google Cloud. The user signs in, in the browser: gcloud auth login. Then run the same command again.')
    if account and account not in known: raise Problem(f'{account} is not signed in: gcloud auth login {account} --no-activate')
    state = gdoc.HOME / 'google-cloud.json'; names = json.loads(state.read_text(encoding='utf-8')) if state.exists() else {}
    if (project and names.get('project') != project) or (account and names.get('account') != account): names = {}
    if not names:
        new = 'doc-editor-' + secrets.token_hex(4)               # Google refuses the word "google" in a project ID
        names = {'account': account or known[0], 'project': project or new, 'ownProject': not project, 'name': new}
    who, where, name = names['account'], names['project'], names['name']; mail = f'{name}@{where}.iam.gserviceaccount.com'
    tell(f'Google account:   {who}' + (f'   (also signed in: {", ".join(x for x in known if x != who)}; choose with --account)' if len(known) > 1 else ''),
         f'Project:          {where}' + ('   (new)' if names['ownProject'] else '   (exists, stays as it is)'),
         '  switched on:    Google Docs API, Google Drive API, IAM API',
         f'Service account:  {mail}   (new; it has no rights in the project and sees only the Docs that are shared with it)',
         f'Key:              {gdoc.KEY}   (new; readable by you only)', 'No billing account is needed. Nothing else in Google Cloud changes.', sep='\n')
    state.write_text(json.dumps(names, indent=2) + '\n', encoding='utf-8')      # the user says yes to these names, so the next run keeps them
    if not yes: tell('\nNothing was made yet. With the user\'s yes to this list, run the same command with --yes.'); return False
    if who not in known: raise Problem(f'{who} is not signed in any more: gcloud auth login {who}')
    run = lambda *a, **kw: gcloud(*a, f'--account={who}', project=where, **kw); at = f'--project={where}'
    if names['ownProject'] and run('projects', 'describe', where, '--format=value(projectId)', ok_to_fail=True) != where:
        run('projects', 'create', where, '--name=Doc Editor', '--no-enable-cloud-apis'); tell('made: the project')
    run('services', 'enable', *APIS, at); tell('switched on: the interfaces')
    if run('iam', 'service-accounts', 'describe', mail, at, '--format=value(email)', ok_to_fail=True) != mail:
        run('iam', 'service-accounts', 'create', name, '--display-name=Google Doc Editor', at); tell('made: the service account')
    gdoc.KEY.parent.mkdir(parents=True, exist_ok=True); new = gdoc.KEY.with_name(gdoc.KEY.name + '.new'); new.unlink(missing_ok=True)
    try:
        run('iam', 'service-accounts', 'keys', 'create', str(new), f'--iam-account={mail}', at, again=WAITS)
        os.chmod(new, 0o600); os.replace(new, gdoc.KEY)
    finally: new.unlink(missing_ok=True)
    tell('made: the key')
    return True


def answers(seconds=150, in_a_row=4):
    """Whether Google lets the new account in, several times one after the other: its servers learn of a new key,
    and of the interfaces that were switched on, at different moments."""
    good, end = 0, time.time() + seconds
    while good < in_a_row:
        if time.time() > end: return False
        try:
            s = gdoc.session(write=False)                        # a new sign-in every time
            fine = s.get('https://www.googleapis.com/drive/v3/files', params={'pageSize': 1}).status_code == 200 and s.get('https://docs.googleapis.com/v1/documents/none').status_code in (400, 404)
        except SystemExit: fine = False
        good = good + 1 if fine else 0
        time.sleep(1 if fine else 5)
    return True


if __name__ == '__main__': sys.exit(0 if answers() else 1)      # run by `setup` with the private Python environment
