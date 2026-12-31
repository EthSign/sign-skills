#!/usr/bin/env python3
"""Edit any Google Doc as text: open it, change the text, save it back, bring it to the copy that other people read.

  google_doc.py setup                        once: the private Python environment, and what is still missing
  google_doc.py setup --new-key [--yes]      the user's own service account and key, made with gcloud (see SETUP.md)
  google_doc.py list                         every Doc the service account can open
  google_doc.py open     DOC                 the Doc as text files, one per tab; edit these
  google_doc.py preview  DOC [--shared]      changes nothing: what `save` (or `share`) would change
  google_doc.py save     DOC                 the edited text into the Doc, then checks
  google_doc.py share    DOC [--to COPY]     the Doc into its shared copy, once its owner has said so
  google_doc.py sections list|copy|move …    move sections between the text files by exact copy

DOC is a link, an ID or words of the title. Only what changed is sent, as one edit that Google applies whole or not
at all, and the result is read back and compared. The exit code is 0 when all is done and equal, else 1.
"""
import argparse, os, shutil, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gdoc

NEEDS = ['google-auth>=2.30,<3', 'requests>=2.32,<3', 'Pillow>=10']


def tell(*a, **kw): print(*a, flush=True, **kw)


def setup(args=None):
    """Make what can be made, and say what is still missing."""
    if sys.version_info < (3, 9): sys.exit('Python 3.9 or newer is needed.')
    gdoc.HOME.mkdir(parents=True, exist_ok=True); os.chmod(gdoc.HOME, 0o700)
    if not gdoc.python().exists():
        tell(f'Making the private Python environment in {gdoc.HOME / "env"} …')
        subprocess.run([sys.executable, '-m', 'venv', str(gdoc.HOME / 'env')], check=True)
    subprocess.run([str(gdoc.python()), '-m', 'pip', 'install', '-q', '--disable-pip-version-check', *NEEDS], check=True)
    ok = True
    for name, why in (('git', 'joins your edit with one somebody else made meanwhile'), ('pdftotext', 'page checks and contents lists; part of Poppler'), ('pdftoppm', 'pictures of changed pages; part of Poppler')):
        if not shutil.which(name): ok = False; tell(f'MISSING: {name} ({why})')
    new = getattr(args, 'new_key', False) and not gdoc.KEY.exists()
    if getattr(args, 'new_key', False):
        import new_key
        tell('')
        try:
            if not new_key.make(tell, args.yes, args.project, args.account): return True
        except new_key.Problem as e: tell(f'STOPPED: {e}'); return False
    if not gdoc.KEY.exists(): tell(f'MISSING: the service-account key at {gdoc.KEY}. "setup --new-key" shows how it would be made; SETUP.md has all the steps.'); return False
    if new:
        tell('Waiting until Google knows the new key …')
        if subprocess.run([str(gdoc.python()), '-W', 'ignore', new_key.__file__]).returncode: ok = False; tell('Google does not let the new key in yet. This can take some minutes: run "list" a little later.')
    if os.name != 'nt' and gdoc.KEY.stat().st_mode & 0o077: tell(f'The key can be read by other users of this computer: chmod 600 "{gdoc.KEY}"')
    gdoc.settings()
    tell(f'Share the Docs, or the folder they are in, with this address as Editor:\n  {gdoc.account()}')
    return ok


def main():
    if sys.argv[1:2] == ['sections']:
        import sections
        return sections.main(sys.argv[2:])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True, metavar='COMMAND')
    a = sub.add_parser('setup'); sub.add_parser('list'); sub.add_parser('sections')
    a.add_argument('--new-key', action='store_true', help='make a service account and its key in Google Cloud; without --yes only say what would be made')
    a.add_argument('--yes', action='store_true', help='the user has seen the list and said yes')
    a.add_argument('--project', metavar='ID', help='use this Google Cloud project instead of a new one')
    a.add_argument('--account', metavar='EMAIL', help='the Google account to make it with, when several are signed in')
    for name in ('open', 'preview', 'save', 'share'):
        a = sub.add_parser(name); a.add_argument('doc', metavar='DOC', help='a link, an ID or words of the title')
        if name == 'open': a.add_argument('--again', action='store_true', help='drop edits of the text that were not saved'); continue
        a.add_argument('--all', action='store_true', help='list every changed block')
        a.add_argument('--careful', action='store_true', help='read the Doc again after every kind of edit (slower)')
        if name != 'share':
            g = a.add_mutually_exclusive_group()
            g.add_argument('--marks', action='store_true', help='highlight new words (the default when the Doc has a shared copy)')
            g.add_argument('--no-marks', action='store_true', help='do not highlight new words')
            a.add_argument('--clear-marks', action='store_true', help='take out the highlights that are in the Doc first')
            a.add_argument('--source-doc', metavar='DOC', help='the Doc that sections were copied from, for their pictures and formatting')
            a.add_argument('--shared', action='store_true', help={'preview': 'compare the shared copy with the Doc instead', 'save': 'the Doc is one that other people read, and its owner said that it may change'}[name])
        if name != 'save':
            a.add_argument('--to', metavar='COPY', help='the shared copy, when it is not found by its title')
            a.add_argument('--new-version', metavar='V0.2', help='keep the old version in the Archive folder and rename the shared copy')
        if name == 'share':
            a.add_argument('--archive-copy', metavar='ID', help='the copy of the present version, for a new version')
            a.add_argument('--overwrite', action='store_true', help='replace what somebody edited in the shared copy')
    args = ap.parse_args()
    if args.cmd == 'setup': sys.exit(0 if setup(args) else 1)
    gdoc.use_private_env()
    import any_doc
    for k in ('overwrite', 'marks', 'no_marks'): setattr(args, k, getattr(args, k, False))
    t = time.time()
    try: ok = {'list': any_doc.show, 'open': any_doc.open_doc, 'preview': any_doc.preview, 'save': any_doc.save, 'share': any_doc.share}[args.cmd](args)
    except any_doc.Problem as e: tell(f'STOPPED: {e}'); ok = False
    if args.cmd not in ('list', 'open'): tell(f'{args.cmd}: {"done" if ok else "not finished"} in {time.time() - t:.0f} s')
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
