# Changelog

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
