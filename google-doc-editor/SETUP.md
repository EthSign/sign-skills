# Set up the Google Doc Editor (for the agent)

Follow this when the user asks for the set-up, or when a command says that the key or the environment is missing. You run the commands. The user signs in, says yes, and shares a folder. Say at the start that these three things will come.

`GD` below stands for `python3 /path/to/google-doc-editor/scripts/google_doc.py`.

**Rules**

- Never open, print, copy, commit or upload the key file. Nothing here needs its content.
- Never sign in for the user, type their password, or accept terms for them.
- Make nothing in Google Cloud before the user has said yes to the list that step 3 prints. An earlier "set it up" is not that yes, because the list was not known then.
- Leave gcloud's own settings alone (no `gcloud config set`). The commands here do not need them.

## 1. The programs

Run `GD setup`. It makes a private Python environment and names what is missing.

- `git` or Poppler (`pdftotext`, `pdftoppm`) missing: on a Mac `brew install git poppler`, on Debian or Ubuntu `sudo apt install git poppler-utils`. Tell the user before you install something.
- If it prints an address to share with, there is a key already. Go to step 4.

Does the team have a service account for this already? If the user has its key file, ask them to put it at `~/.google-doc-editor/service-account.json` themselves, and go to step 4. Do not ask for a key in the chat.

## 2. The sign-in to Google Cloud

Run `gcloud auth list`.

- `gcloud` is not there: on a Mac `brew install --cask gcloud-cli`, else see https://docs.cloud.google.com/sdk/docs/install. Tell the user before you install it.
- Nobody is signed in: run `gcloud auth login`. It opens the browser, and the user signs in there. If your shell cannot wait for it, ask the user to run that line in a terminal.
- Somebody is signed in: do not take that account for granted. Step 3 shows it; when it is a personal one and the Docs are for work, or the other way round, ask which account to use. To add another without changing the one gcloud uses: `gcloud auth login --no-activate`, then `--account EMAIL` in step 3.

The account only owns the project and the key. It need not be the one that owns the Docs.

## 3. The service account and its key

```sh
GD setup --new-key          # makes nothing; prints what would be made, and with which Google account
GD setup --new-key --yes    # after the user's yes
```

Show the user the printed list and ask. `--account EMAIL` chooses another signed-in account, and `--project ID` uses a project they have instead of a new one.

If it says `STOPPED`, it also says what to do. Then run the same command again: it goes on where it stopped and makes nothing twice. Three stops need somebody else:

| It says | Who can help |
| --- | --- |
| The terms of Google Cloud are not accepted | The user, once, in the browser |
| The organisation does not allow keys | The administrator of the company's Google Cloud. This is the default for organisations made since May 2024. Give the user the text to send |
| The account may not make projects | The administrator, who can name a project for `--project` |

## 4. Share the Docs

`GD setup` prints the address of the service account. It can open what is shared with it and nothing else.

Ask the user which folder or Doc it should reach. They share it with that address as **Editor** (in Google Drive: *Share*, paste the address, *Editor*, no notification needed). If you have a Drive connector that can share, offer to do it, name the folder and the address, and wait for their yes. If Google refuses to share outside the company, the administrator has to allow that address.

## 5. Check that it works

Ask for the link of one Doc in that folder and run `GD open LINK`. It only reads. When it prints the paths of the text files, the set-up works. `GD list` shows everything the account can open; Docs that were shared a moment ago can be missing there for some minutes, and the link works at once.

## 6. Folders of originals and shared copies

Ask one question: do they keep a working original and a copy that customers or colleagues read? If yes, ask for the names of the two folders and of the folder with old versions, and write them into `~/.google-doc-editor/settings.json` (see [README.md](README.md#settings-optional)). If no, nothing has to be set.

Then tell the user in one or two sentences what they can ask for now, for example: "Change X in this Doc: LINK".

## Taking it away again

The user can stop sharing the folder with the address at any time. To remove everything that step 3 made, the names are in `~/.google-doc-editor/google-cloud.json`. After the user's yes:

- a project that was made for it (`"ownProject": true`): `gcloud projects delete PROJECT --account=EMAIL`
- a project that existed before: `gcloud iam service-accounts delete ADDRESS --project=PROJECT --account=EMAIL`

Both end the key. Then delete `service-account.json` and `google-cloud.json` in `~/.google-doc-editor`.
