# AGENTS.md

Instructions for coding agents that change this repository. For what agy-mcp is and how it works, read [README.md](README.md) and [docs/DESIGN.md](docs/DESIGN.md).

## Layout

- `agy_mcp.py`: the MCP server (stdio JSON-RPC, written by hand, no SDK), the terminal commands, and `VERSION`. `install.py` reads `VERSION` from this file.
- `agy_sandbox.py`: the bwrap sandbox, the D-Bus filter, the search for secret files in the project, and `check_sandbox()`. It must never import `agy_mcp`. `agy_mcp.Config` extends `SandboxConfig`.
- `install.py`: the installer. It must only add, or update its own unchanged entries.
- `integrations/`: the subagents and the OpenCode template. The installer finds older versions of these files in the git history, so do not rewrite that history.
- `tests/`: `test_agy_mcp.py`, `test_install.py`, and `fake_agy.py` (acts as agy).

There are no Python dependencies. Keep it that way. The minimum is Python 3.11.

## Test

```bash
python3 -m unittest discover -s tests
python3 agy_mcp.py check
```

- Run both before each commit. All tests must pass, and each `check` line must show `ok`.
- A fix needs a test that fails on the old code. Run the new test against the old code (for example in a copy with `git show HEAD:agy_mcp.py`) to prove it.
- The fake agy sees only the environment variables in `ENV_KEEP` and `AGY_MCP_PASS_ENV`. A new `FAKE_AGY_*` variable must also go into `AGY_MCP_PASS_ENV` in `tests/test_agy_mcp.py`.
- CI (`.github/workflows/ci.yml`) runs the tests on Ubuntu with Python 3.11 and 3.14, and tests the installer against a real Codex.

## Rules

- Never read, copy, or log the credentials of agy (the keyring item, files in `~/.gemini`). The Antigravity terms allow agy-mcp only because it starts the unchanged `agy` program. See "The Antigravity terms" in `docs/DESIGN.md`.
- Never run `agy` directly. Use `python3 agy_mcp.py ask|review|models|check`, so that agy runs in the sandbox. The installer adds deny rules that block a direct `agy` call.
- Never add `--disable-slash-commands` or `--dangerously-skip-permissions` to the agy command. The first flag turns plan mode off.
- The order of the mounts in `sandbox_argv()` matters: a later mount covers an earlier one. Read its docstring before you change it, and add a `check_sandbox()` probe for each new protection.
- The D-Bus filter allows only the keyring calls in `DBUS_CALLS`. Before you add a call, log the calls of agy with `AGY_MCP_DBUS_LOG` and `python3 agy_mcp.py models`.
- Do not put model names in tool descriptions or subagent files. Model names change. `model_defaults()` reports the configured defaults at run time.
- The installer must not remove or change an entry that the user changed. Use `Installer.ownership()` for each entry that it can update.

## Documentation

- Write `README.md`, `GUIDE.md`, and `docs/DESIGN.md` in Simple English: short sentences, active voice, no contractions, no em-dashes, and "can", "will", or "must" instead of "should", "may", or "might". Define each technical term at first use.
- `README.md` is for users: install, update, use, safety, configuration. Put details in `docs/DESIGN.md`.
- A new setting needs a row in the table in `README.md` (everyday settings) or `docs/DESIGN.md` (sandbox paths).

## Release

1. Increase `VERSION` in `agy_mcp.py`.
2. Add a section `## X.Y.Z` with the changes to `CHANGELOG.md`.
3. Commit, then add the tag `vX.Y.Z` and push it. CI makes sure that the tag, `VERSION`, and `CHANGELOG.md` agree.

Users update with `./install.sh --pull`.
