# Task mode

`--mode task` has Codex carry out one bounded change in a disposable copy of a commit, run the tests there, and hand back a patch. It never changes the user's checkout. **Windows only:** elsewhere the wrapper refuses, because the sandbox check and process cleanup have not been verified there.

## When to use it

Use it only when the user asked for Codex to implement, fix, or run something. "Investigate", "look into", and "what do you think" are reviews, even when they mention a failing test.

That request covers running the task. It does not cover applying the patch to the user's checkout, committing, pushing, or publishing: do those only if the user asked for them too.

## Before starting

1. The copy holds exactly the commit in `--head` (default `HEAD`). It has no uncommitted changes and no ignored files, so no `node_modules`, virtual environment, or `.env`. If the task depends on uncommitted work, tell the user and ask how to proceed; do not commit it for them.
2. Codex has no network access in the sandbox and is told not to install dependencies. Tests that need either will be reported as `not_run`.
3. Write the objective: the goal, which files may change, what counts as done, and the exact test commands. Codex does not see the conversation. The file scope is an instruction, not something the sandbox enforces.
4. Tell the user the scope, then run once.

```powershell
& 'C:\path\python.exe' 'C:\path\codex-delegator\scripts\invoke-codex.py' --mode task --repo 'C:\path\repo' --head FULL_SHA --prompt-file 'C:\path\task.md' --run-directory 'C:\path\outside\repo\task-unique'
```

`--run-directory` is required, because the changed files stay there. `--model`, `--effort`, `--timeout-seconds`, and `--dry-run` work as in a review. `--base` and `--working-tree` are refused, and so are repositories with submodules. Poll the running process as for a review, and never start a second one because the first is slow.

## Reading the result

Read `result.json` first. The run is complete only if it has `status` `complete` and `complete` `true`. Its `review` field holds Codex's own report: `summary`, `changed_files`, `tests` (each `passed`, `failed`, or `not_run`), and `limitations`. Those are claims. A complete run can include failed tests.

| In the run directory | What it is |
| --- | --- |
| `task.patch` | Every difference between the starting commit and the files on disk, new and binary files included. Read from the files, not from Codex's report or its Git state. |
| `task-evidence.json` | The paths that changed, and `ignored_paths`: files Git ignores, which are **not** in the patch. A rename appears as one deleted and one added path. |
| `workspace/`, `scratch/` | The edited copy and its temporary files. Kept after success, failure, timeout, and interruption. |

1. Read `task.patch` and compare it with the scope you gave. Check `ignored_paths` for anything the task needed.
2. Rerun the important tests yourself, in the workspace or after applying the patch.
3. If the user authorized integrating it, check that the checkout has not moved on, then run `git apply --binary task.patch` there. On Windows, Git refuses the whole patch, and changes nothing, if it renames a file only by letter case. In that case add `--exclude=OLD --exclude=NEW` for that file, run `git mv OLD NEW`, and copy its new content from `workspace/`.
4. Delete the run directory once the user no longer needs it. Nothing in the source repository refers to it.

`evidence_failed` means that the result could not be recorded, for example because the task created a nested Git repository or a directory junction, or changed more than 64 MiB. The workspace is still there to inspect. `cleanup_failed` with a `process_cleanup_error` means that a process may still be running: do not trust or reuse the workspace until that is settled. After a timeout, an interruption, or any run with `codex_start_attempted` `true`, do not start again without the user's approval. If it is `false`, no model was started and nothing was kept; fix the reported problem and run again.

## What holds it in

- **The source repository is not involved.** The copy is a plain directory with its own `.git`, which borrows the source's objects read-only. No worktree is registered and no ref, index, or object is written. Inherited variables such as `GIT_DIR` are ignored.
- **The sandbox is checked before every run.** Without calling a model, the wrapper confirms, with the same settings as the run and without the user's Codex configuration, that Codex uses its permission profile. It then runs a probe in that sandbox that must be able to write to the workspace and scratch directories, and must be refused in the run directory, the workspace's `.git`, the source repository, its Git directory, and the user's temporary directory. If any part fails, no model starts. There is no fallback to a weaker sandbox.
- **Everything the task started is stopped before the result is read.** Codex runs in a Windows job that counts its processes, including any whose parent has already exited.
- **Preparing the copy and reading the result run nothing.** Git clean, smudge, and process filters are switched off, so an attribute in the commit or written by the task cannot start a program outside the sandbox. Git LFS files therefore stay pointers in the copy.

It is not a container. Codex can read other files on the computer, and running tests runs the repository's code, so use it only with code the user trusts.
