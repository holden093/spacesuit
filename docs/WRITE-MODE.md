# Design: agy_implement (write mode)

Status: built in 0.7.0, after a review of this design by gemini-4-neon-high. The code is in `src/spacesuit/work.py`, `gitbox.py`, and `implement.py`.

## Goal

The calling agent (for example Claude Code) gives agy a task. agy changes the code in a scratch copy of the project. spacesuit returns the change as a patch. The calling agent reviews the patch and decides to apply it, to ask agy for fixes, or to throw it away. spacesuit never changes the real project.

## The tool

`agy_implement(task, base="HEAD", continue_from=None, model, effort, cwd, background)`

- `task`: what to build or fix, in words.
- `base`: one commit. spacesuit resolves it once to a commit ID with `git rev-parse --verify --end-of-options <base>^{commit}`. It refuses a range or a value that starts with `-`. Uncommitted changes are not in the copy.
- `continue_from`: the work ID of an earlier call. agy continues in the same scratch copy and the same agy conversation. The calling agent uses it to ask for fixes after its review.
- The result: the work ID, the summary of agy, a list of the changed files with warnings (see step 7), and the patch. A patch over 100 KB is only a file path, with a warning to read the whole file before `git apply`.

## Flow

1. Validate the input. A work ID is 12 hex characters. The work folder stores `meta.json` with the project path, the base commit, and the agy conversation ID. `continue_from` must name a work folder of the same project. A lock file stops two calls on one work folder at the same time.
2. Make `~/.cache/spacesuit/work/<id>/` with mode 0700 (only you can read and write it). It holds `tree/` (the copy that agy sees) and `repo.git` (the scratch git repository). `repo.git` is outside `tree/`, and agy never sees it.
3. Copy the project. In a git sandbox (see below), `git ls-tree -r -z <commit>` lists the files and `git cat-file --batch` reads them. spacesuit writes them into `tree/` itself. This ignores `.gitattributes` (no `export-ignore`, no filters), works on every Python 3.11, and keeps the exact file contents, so `git apply --3way` works. spacesuit:
   - accepts only plain files, executable files, and symlinks (links to another path), with the modes 100644, 100755, and 120000;
   - refuses an absolute path, a `..` part, or a `.git` part;
   - skips files that match the secret patterns and the agy customization folders (`.agents` and the others);
   - stops at 50,000 files or 500 MB.
4. Commit `tree/` as the baseline into `repo.git`, in the git sandbox, with `git add -f -A`.
5. Run agy in the sandbox:
   - The working folder is `tree/`, and it is writable. spacesuit does not mount the real project. If the real project is outside the home folders, a tmpfs (an empty folder in memory) covers it.
   - The mode is `--mode accept-edits`. agy changes files in the workspace without asking.
   - agy can run no commands. The `--settings` JSON has no allow rules for commands, and it has the deny rule `command(*)`. agy reads and searches with its own tools.
   - The prompt starts with a fixed note that does not start with `/`. The note says that agy works in a scratch copy, that it must not commit, and that it must end with a summary of the changes.
   - The secret search and the hiding of `.agents` folders run on `tree/` before each run, also for `continue_from`.
6. Make the patch in the git sandbox: `git --git-dir=repo.git --work-tree=tree add -f -A`, then `git diff --cached --no-ext-diff --no-textconv <baseline>`. No `--binary`.
7. Refuse the result, or show a warning, by what changed (from `git diff --cached --raw`):
   - Refuse: a `.git` file or folder anywhere in `tree/`, a new or changed agy customization folder (`.agents`, `.agent`, `_agents`, `_agent`), or a new file that matches the secret patterns.
   - Warn: a symlink, a new executable file, a binary file, and changes to agent or build configuration: `.claude/`, `.codex/`, `.opencode/`, `.mcp.json`, `.gitattributes`, `.gitmodules`, `.envrc`, `.vscode/`, `.github/workflows/`, and build scripts.
8. Keep the latest 20 work folders. Never delete a locked one.

## The git sandbox

Every git command of agy_implement (steps 3, 4, and 6) runs in a smaller sandbox than agy:

- no network (`--unshare-net`), no D-Bus, no `~/.gemini`, no agy state folders;
- `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_OPTIONAL_LOCKS=0`, and the safe settings of today (`core.fsmonitor=false`, `core.hooksPath=/dev/null`).

Then a file that agy writes into `tree/` cannot make git run a program, and git has nothing to send anywhere. The existing `diff_command()` of `agy_review` will use this sandbox too.

## Tests

agy does not run tests. Test code is project code, and it could be code that agy just wrote. In agy's sandbox, it would have the network and the `login` keyring collection.

The first version leaves the tests to the calling agent: it applies the patch, runs the tests, and sends the failures back with `continue_from`. A later version can run a test command that you configure, in the git sandbox (no network, no D-Bus), and give the output to agy on the next turn.

## Why it is safe

- agy writes only into `tree/`. The rest of the file system stays read-only.
- agy cannot run commands, so code that agy writes never runs during the call.
- agy never sees a git directory, so it cannot change git settings or hooks.
- Every git step runs without network, D-Bus, or user and system git config.
- Nothing reaches the real project until the calling agent, or you, run `git apply`. Step 7 points the review at the risky parts of a patch.
- spacesuit never adds `--dangerously-skip-permissions`.

## The Antigravity terms

agy runs unchanged, in a supported mode (`accept-edits`), through its supported headless interface, and it runs its own agent loop. Section 6 of the terms permits this. Section 4 makes you responsible for what an agent does. That is why spacesuit never applies the patch itself.

## Tests with the real agy (agy 1.5.30)

1. `--mode accept-edits` with `--print` works: agy changed the files in the workspace and did not stop to wait.
2. The deny rule `command(*)` works: agy reported "Permission denied ... Matches user-configured deny rule" for `python3 -m unittest`. A deny rule wins over an allow rule, so an allow rule in the settings of the user cannot undo it.
3. A write to `/tmp/outside.txt` "succeeded" for agy, but it went to the private `/tmp` of the sandbox. The file did not exist on the computer after the run.
4. agy's state folder `~/.gemini/antigravity-cli` is writable, because agy keeps its conversations there. A file that agy writes there with its write tool could change later runs. So the settings also deny `write_file` for each agy state folder. The test: the deny rule refused agy's write of a file into `~/.gemini/antigravity-cli`, and the edit in the scratch copy still worked. The read-only mode denies `write_file(*)`.

The global hooks, plugins, and MCP servers of agy are in `~/.gemini/config/`. The sandbox shows that folder read-only.

## Also found by the review, for the read-only mode

- Done in 0.6.1: `find`, `rg`, and `git grep` are off the allow-list, and the `.agents` folders are hidden.
- Done in 0.6.1: the check warns when a protected agy file does not exist yet. A better fix makes only the agy subfolders that need it writable, not all of `~/.gemini/antigravity-cli`.
- To do: `diff_command()` moves to the git sandbox.

## Not in the first version

- Uncommitted changes in the scratch copy.
- Test commands that spacesuit runs.
- Applying the patch automatically.
