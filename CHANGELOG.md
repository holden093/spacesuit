# Changelog

## 0.8.0

agy-mcp is now spacesuit. The GitHub repository is `holden093/spacesuit`; the old address redirects.

- Package install: `uv tool install git+https://github.com/holden093/spacesuit`, then `spacesuit-mcp install`. Update with `uv tool upgrade spacesuit-mcp`. The package has no runtime dependencies.
- The code is in `src/spacesuit/`, and the integration files are in `src/spacesuit/integrations/`. `integrations/history.json` holds the released versions of these files, so the installer recognizes what older releases wrote without git.
- In a package install, the installer writes the `spacesuit-mcp` command into the agent configurations. A git checkout keeps `python3 agy_mcp.py serve`, so existing configurations do not change.
- `install.sh` is deprecated: use `spacesuit-mcp install`, or `python3 agy_mcp.py install` in a git checkout. `install.py` stays for some releases, because older installers run it after `--pull`.
- Kept for compatibility: the server name `agy`, the tool names `agy_*`, the `AGY_MCP_*` settings, and the installer record in `~/.local/state/agy-mcp/`.
- Fixed: after `--pull`, the installer showed the old version number as the new one.

## 0.7.0

- New tool `agy_implement` (write mode): agy changes a scratch copy of the project, and agy-mcp returns the change as a patch. The calling agent reviews the patch and applies it with `git apply --3way`. The real project never changes. agy runs in `--mode accept-edits` and can run no commands, so code that agy writes never runs during the call. `continue_from` asks agy for fixes in the same copy. See `docs/WRITE-MODE.md`. The design was reviewed by an agy model before the build.
- The scratch copy holds only committed files, without secret files and agy customization folders. agy never sees a git folder. The patch is refused if agy makes a git folder, an agy customization folder, or a new secret file, and it gets warnings for symlinks, new executable files, binary files, and changes to agent, CI, or build configuration.
- Every git command of the write mode runs in a git sandbox: no network, no D-Bus, no agy state, and no user or system git configuration. The check tests it.
- agy cannot use its file-write tool in read-only mode, and in write mode it cannot write into its own state folders. A file written there could change later agy runs.
- The code moved to `src/agy_mcp/`, one role per module. `agy_mcp.py`, `install.py`, and `install.sh` stay at the root as launchers, so installed agent configurations and `--pull` from older releases keep working.

## 0.6.1

Security fixes, found by an agy review of the planned write mode.

- `find`, `rg`, and `git grep` are no longer on the command allow-list. With `-exec`, `--pre`, or `-O`, each can start any program, with no pipe or `&&`. A prompt injection in a project could use them to run code in the sandbox. agy searches with its own tools.
- The agy customization folders of the project (`.agents`, `.agent`, `_agents`, `_agent`) are hidden. agy runs the hooks in these folders, so an untrusted repository could run code in the sandbox. `AGY_MCP_WORKSPACE_AGENTS=1` shows them again.
- The check warns when a protected agy file does not exist yet, because agy could then create it.
- The README is shorter and easier to read for a new user.

## 0.6.0

- The D-Bus filter allows only the keyring calls that agy makes to read its login. Writes, deletes, `Service.GetSecrets`, and other collections are blocked. `AGY_MCP_DBUS=keyring` gives the old, wider access.
- Secret files in the project, for example `.env` and private keys, are hidden from agy (`AGY_MCP_PROJECT_HIDE`, `AGY_MCP_PROJECT_KEEP`).
- Hidden files show as empty files. Before, reading one failed with "Permission denied".
- Per-tool default models: `AGY_MCP_TOOL_MODELS="ask=...,review=..."`. The server instructions and `agy_models` show the defaults.
- The sandbox is in its own module, `agy_sandbox.py`.
- The check also tests the `models` and `usage` subcommands, the exit code of `agy --help`, and the keyring filter.
- The D-Bus bus path follows `XDG_RUNTIME_DIR`. `AGY_MCP_DBUS_LOG` logs the D-Bus calls of agy.
- A bad `AGY_MCP_*` setting gives a clear error at start, also for `serve`. An unknown `AGY_MCP_DBUS` value is an error, not an open bus. A default model that `AGY_MCP_MODELS` does not allow is an error.
- When agy refuses a command, the error names the command.
- The check does not stop at a hidden path that it cannot read, for example a root-only `/run/podman`.
- CI on GitHub Actions, with a test against a real Codex. New: `AGENTS.md`, `docs/DESIGN.md`, and a shorter `README.md`.
- The minimum Python version is 3.11.

## 0.5.0

- The installer updates the entries that it installed before, and keeps entries that you changed. `install.sh --pull` gets the new release first.

## 0.4.0

- A `WAITING` status, or an error exit after a success, is a failure.
- A job that you cancel while it waits for a slot never starts agy.
- The check compares `agy --help` with the flags of agy-mcp.
- Installer: private temporary files, symlinks kept, more deny rules.

## 0.3.0

- The sandbox hides every home folder, protects the configuration of agy, clears the environment, and filters D-Bus.
- A hostile repository cannot run code through `git diff`.
- The check fails when the sandbox is broken.

## 0.2.0

- Structured review results, progress updates, and background jobs.
- An installer for Claude Code, Codex, and OpenCode.

## 0.1.0

- First release: `agy_ask`, `agy_review`, and `agy_models` in a read-only bwrap sandbox.
