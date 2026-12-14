# AGENTS.md

Instructions for coding agents that change this repository. For what spacesuit is and how it works, read [README.md](README.md) and [docs/DESIGN.md](docs/DESIGN.md).

## Layout

The code is in `src/spacesuit/`, one role per module. `VERSION` is in `src/spacesuit/__init__.py`.

The sandbox layer works without agy. These modules must never import a module of the agy layer, and a test checks it:

- `errors.py`: `AgyError`.
- `sandbox.py`: `SandboxConfig`, `sandbox_argv()` (the bwrap mounts), and the runners.
- `dbus.py`: the D-Bus filter (`DBUS_CALLS`).
- `gitbox.py`: the git sandbox for the git commands of `agy_implement` (no network, no D-Bus, no user or system git config). `diff_command()` in `review.py` still runs `git diff` in the agy sandbox. Moving it to the git sandbox is a to-do.
- `project.py`: the project folder rules and the search for secret files.
- `selfcheck.py`: `check_sandbox()`, the probes of `check`.
- `work.py`: the scratch copy and the patch of `agy_implement`.

The agy layer:

- `config.py`: `Config` (extends `SandboxConfig`) and the choice of the model.
- `agy.py`: the agy command, its permission settings, and the parsing of its output.
- `review.py` and `implement.py`: the tools `agy_review` and `agy_implement`.
- `server.py`: the MCP server (stdio JSON-RPC, written by hand, no SDK), the tool list, and background jobs.
- `cli.py`: the terminal commands and `check`.
- `installer.py` and `config_files.py`: the installer. It must only add, or update its own unchanged entries.

Other files:

- `pyproject.toml`: the package `spacesuit-mcp` (`uv tool install`), with the command `spacesuit-mcp`. No runtime dependencies.
- `agy_mcp.py`, `install.py`, and `install.sh` at the root: launchers for a git checkout. `spacesuit-mcp install` is the installer; these run the same code.
  - `agy_mcp.py` must stay: the agent configurations of every git install start it.
  - `install.py` must stay for some releases: installers of 0.6.1 and older run it after `--pull`. Remove it only when a changelog entry has said so for at least two releases.
  - `install.sh` is deprecated. It can go one release after 0.8.0, with a changelog entry.
- `src/spacesuit/integrations/`: the subagents and the OpenCode template. `history.json` holds every released version of each file, so the installer recognizes what older releases wrote, also in a package install without git. When you change an integration file, add the new text to `history.json` in the same commit. A test checks it.
- `tests/`: `test_agy_mcp.py`, `test_install.py`, and `fake_agy.py` (acts as agy).
- `docs/DESIGN.md` explains how it works. `docs/WRITE-MODE.md` explains `agy_implement`.

There are no Python dependencies. Keep it that way. The minimum is Python 3.11.

## Test

```bash
python3 -m unittest discover -s tests
python3 agy_mcp.py check
```

- Run both before each commit. All tests must pass, and each `check` line must show `ok`.
- A fix needs a test that fails on the old code. Run the new test against the old code (for example in a copy with `git show HEAD:src/spacesuit/sandbox.py`) to prove it.
- The fake agy sees only the environment variables in `ENV_KEEP` and `AGY_MCP_PASS_ENV`. A new `FAKE_AGY_*` variable must also go into `AGY_MCP_PASS_ENV` in `tests/test_agy_mcp.py`.
- CI (`.github/workflows/ci.yml`) runs the tests on Ubuntu with Python 3.11 and 3.14, tests the installer against a real Codex, and tests a package install with uv.

## Rules

- Never read, copy, or log the credentials of agy (the keyring item, files in `~/.gemini`). The Antigravity terms allow spacesuit only because it starts the unchanged `agy` program. See "The Antigravity terms" in `docs/DESIGN.md`.
- Never run `agy` directly. Use `python3 agy_mcp.py ask|review|implement|models|check`, so that agy runs in the sandbox. The installer adds deny rules that block a direct `agy` call.
- Never add `--disable-slash-commands` or `--dangerously-skip-permissions` to the agy command. The first flag turns plan mode off.
- The order of the mounts in `sandbox_argv()` (`sandbox.py`) matters: a later mount covers an earlier one. Read its docstring before you change it, and add a `check_sandbox()` probe for each new protection.
- The D-Bus filter allows only the keyring calls in `DBUS_CALLS` (`dbus.py`). Before you add a call, log the calls of agy with `AGY_MCP_DBUS_LOG` and `python3 agy_mcp.py models`.
- In write mode (`agy_implement`), agy must run no command, and every git command runs in the git sandbox. Code that agy writes must never run during a call. spacesuit never applies the patch to the real project. Read `docs/WRITE-MODE.md` before you change it.
- Do not put model names in tool descriptions or subagent files. Model names change. `model_defaults()` reports the configured defaults at run time.
- The installer must not remove or change an entry that the user changed. Use `Installer.ownership()` for each entry that it can update.

## Documentation

- Write `README.md`, `docs/GUIDE.md`, `docs/DESIGN.md`, and `docs/WRITE-MODE.md` in Simple English: short sentences, active voice, no contractions, no em-dashes, and "can", "will", or "must" instead of "should", "may", or "might". Define each technical term at first use.
- `README.md` is for users: install, update, use, safety, configuration. `docs/GUIDE.md` has only tips that the README does not cover: do not repeat README content there. Put details in `docs/DESIGN.md`.
- A new setting needs a row in the table in `README.md` (everyday settings) or `docs/DESIGN.md` (sandbox paths).

## Release

1. Increase `VERSION` in `src/spacesuit/__init__.py`.
2. Add a section `## X.Y.Z` with the changes to `CHANGELOG.md`.
3. Commit, then add the tag `vX.Y.Z` and push it. CI makes sure that the tag, `VERSION`, and `CHANGELOG.md` agree.

Users update with `uv tool upgrade spacesuit-mcp` and `spacesuit-mcp install`, or in a git checkout with `python3 agy_mcp.py install --pull`.
