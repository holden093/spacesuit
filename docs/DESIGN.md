# How spacesuit works

This document explains the parts of spacesuit in detail: the sandbox, the tools, the installer, and the Antigravity terms. For setup and everyday use, read [README.md](../README.md).

## Parts

| File | What it does |
| --- | --- |
| `src/spacesuit/` | The code, one role per module. `AGENTS.md` lists the modules. |
| `errors.py`, `sandbox.py`, `dbus.py`, `gitbox.py`, `project.py`, `selfcheck.py`, `work.py` | The sandbox layer: the error type, the bubblewrap (bwrap) sandbox, the D-Bus filter (D-Bus is the message system of the Linux desktop), the git sandbox, the secret files of the project, the self-check, and the scratch copy of the write mode. These modules know nothing about agy. |
| `agy.py`, `config.py`, `review.py`, `implement.py`, `server.py`, `cli.py` | The agy layer: the agy command, the settings, the tools, the MCP server, and the terminal commands. |
| `installer.py`, `config_files.py` | The installer for Claude Code, Codex, and OpenCode. |
| `agy_mcp.py`, `install.py`, `install.sh` | Launchers at the root of a git checkout. After a git install, agent configurations start `agy_mcp.py`. After a uv install, they start the `spacesuit-mcp` command. |
| `src/spacesuit/integrations/` | The agy-reviewer subagents, the OpenCode configuration template, and `history.json` (the released versions of these files). |
| `pyproject.toml` | The package `spacesuit-mcp` for `uv tool install`. |
| `tests/` | The tests. `tests/fake_agy.py` acts as agy, so the tests need no account. |

spacesuit has no Python dependencies. It needs `bwrap`, `xdg-dbus-proxy`, `git`, and `agy`. It also needs Python 3.11 or later: uv gets it, and a git install uses the `python3` of the system.

## How agy runs

For each call, spacesuit starts `agy` in headless mode: one prompt, one answer, and no interactive screen. The command has these flags:

- `--print=<prompt>` and `--output-format stream-json`: spacesuit reads each step of agy as it occurs, and sends it on as a progress message.
- `--mode plan`: agy plans and reads. (`agy_implement` uses `--mode accept-edits` instead.) In agy 1.5.30, plan mode is a slash command. For this reason, spacesuit must never add `--disable-slash-commands`, because that flag turns plan mode off.
- `--settings=<json>`: a deny rule for agy's file-write tool, and an allow-list of read-only commands for this run, for example `git diff`, `git log`, `ls`, `cat`, and `grep`. A command that can start another program is never on the list, for example `find` (with `-exec`), `rg` (with `--pre`), and `git grep` (with `-O`). agy has its own tools to search files. In headless mode, agy cannot ask for approval. Thus agy refuses each other command, and then stops without an answer.
- `--json-schema=<schema>`: only for structured reviews. Each finding has a severity, a file, a line, the problem, the reason, and a fix.
- `--model`, `--effort`, and `--conversation`, if the call sets them.

spacesuit never uses `--dangerously-skip-permissions`.

A run fails if agy reports a status other than `SUCCESS`, if agy exits with an error code (also after it reported success), or if the answer is empty. The status `WAITING` means that agy stopped to wait for an approval, which nobody can give in headless mode.

The model of a call is the first of these: the model that the call names, the default of the tool in `AGY_MCP_TOOL_MODELS`, `AGY_MCP_DEFAULT_MODEL`, the first model in `AGY_MCP_MODELS`, or the default of agy.

Background jobs stay in the memory of the server process, and the server keeps the latest 20. If you cancel a job while it waits for a free slot, agy never starts.

## The write mode

`agy_implement` lets agy change a scratch copy of the project in `~/.cache/spacesuit/work/`. agy runs in `--mode accept-edits`, with a deny rule for every command. spacesuit returns the change as a patch, and the calling agent decides to apply it. [WRITE-MODE.md](WRITE-MODE.md) explains the design and its protections.

## The sandbox

The sandbox is the real protection. Plan mode and the allow-list are extra layers. The sandbox does these things, in this order:

1. All of the file system is read-only. `/tmp` and `/dev/shm` are private and empty. The sandbox has its own process, IPC (inter-process communication), and host-name namespaces. A namespace is a separate view of a system resource. Thus agy cannot see your other processes.
2. Each home folder and media folder is an empty folder: `/home`, `/var/home`, `/root`, `/mnt`, `/media`, `/run/media`, and `/run/user`. A write there goes into memory and disappears when agy stops.
3. These paths are visible again, read-only: the agy program, `~/.gemini` (the login and configuration of agy), and the project folder.
4. agy can write only to its conversation, log, and cache folders: `~/.gemini/antigravity-cli`, `~/.gemini/antigravity-unified-session`, `~/.config/antigravity`, and `~/.cache/antigravity`.
5. Inside those folders, the files that agy loads at start stay read-only: `settings.json`, `builtin`, `bin`, and `updater`. Thus one run cannot change the next run, also not a run of agy outside the sandbox.
6. Credential paths are hidden: `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.config/gh`, container sockets, and others.
7. Secret files in the project are hidden: `.env`, `.env.*`, `.envrc`, private keys, and similar files. `.env.example`, `*.pub`, and similar files stay visible. A hidden file shows as an empty file, and a hidden folder shows as an empty folder.
8. The agy customization folders in the project are hidden: `.agents`, `.agent`, `_agents`, and `_agent`. agy loads hooks, plugins, and MCP servers from these folders, and a hook runs a command when agy starts. Without this step, an untrusted repository could run code in the sandbox. To let agy use these folders, set `AGY_MCP_WORKSPACE_AGENTS=1`.

The network stays on, because agy needs it.

agy gets only a short list of environment variables, for example `PATH`, `HOME`, and `LANG`. Every git command in the sandbox runs with `core.fsmonitor=false` and `core.hooksPath=/dev/null`. spacesuit runs its own `git diff` inside the sandbox, without external diff programs or textconv programs (programs that convert a file to text for a diff). Thus a hostile repository cannot start a program on your computer.

spacesuit refuses a project folder that would make the sandbox weaker, for example `/`, your home folder, or a folder of agy.

### Secret files in the project

Before each agy run, spacesuit searches the project for secret files. The search goes level by level, and it does not enter folders such as `.git`, `node_modules`, `.venv`, and `build`. It stops at 6 levels, 20,000 entries, or 200 matches. If it stops early, spacesuit shows a warning, because a deep secret file can then be visible.

If a secret file is in git, agy can still read the committed version with `git show`. Remove secret files from git.

### The keyring

agy keeps its login in the system keyring (the password store of your desktop) and reads it over D-Bus. Through D-Bus, a program can also ask the desktop to start programs outside the sandbox. For this reason, spacesuit puts a filter in front of D-Bus: `xdg-dbus-proxy`, the filter that Flatpak uses.

With `AGY_MCP_DBUS=filter` (the default), only these calls to the keyring get through. They are the calls that agy 1.5.30 makes to read its login:

- `Service.OpenSession`, `Service.Unlock`, and `Properties.Get` on the service
- `Collection.SearchItems` on the `login` collection
- `Item.GetSecret` on the items of the `login` collection
- `Session.Close`

All other calls are blocked, for example writes, deletes, `Service.GetSecrets`, and calls to other collections. The filter cannot see the arguments of a call. Thus agy can still read any item in the `login` collection. To keep a secret away from agy, put it in a different collection.

To see the D-Bus calls of agy, set `AGY_MCP_DBUS_LOG` to a file path and run `spacesuit-mcp models` in a project folder (`python3 agy_mcp.py models` in a git checkout). If a new agy version needs more calls, `AGY_MCP_DBUS=keyring` gives agy all of the keyring, and the check shows a warning.

### The self-check

`spacesuit-mcp check` tests the sandbox on your computer (`python3 agy_mcp.py check` in a git checkout). Run it in a project folder, not in your home folder. It tests these things:

- A write to the project fails, and a write to the home folder does not get to the disk.
- One real entry of each home folder is not visible.
- agy can write to its state folders, and it cannot change its configuration.
- Credential paths and secret files in the project are hidden.
- Each protected agy file exists. A file that does not exist cannot be protected, so the check shows a warning.
- Environment variables and other processes are not visible.
- The D-Bus filter lets agy reach the keyring, and blocks systemd and other keyring calls.
- The git sandbox sees no user or system git configuration.
- agy runs in the sandbox (`agy --version`).
- `agy --help` lists every flag and subcommand that spacesuit uses.

A `skip` line means that agy or a test tool, for example `dbus-send`, is not installed.

If a line shows `FAIL`, the command ends with exit code 1, and the installer stops.

### Sandbox paths

| Variable | Default | Meaning |
| --- | --- | --- |
| `AGY_MCP_AGY` | `agy` on the PATH, or else `~/.local/bin/agy` | The path to agy. |
| `AGY_MCP_BWRAP` | `bwrap` on the PATH | The path to bwrap. |
| `AGY_MCP_HOME_ROOTS` | The home and media folders | Folders that agy sees as empty. |
| `AGY_MCP_EXPOSE` | Nothing | More paths that agy can read inside those folders. |
| `AGY_MCP_STATE_READONLY` | `~/.gemini` | agy folders that agy can read but not change. |
| `AGY_MCP_WRITABLE` | `~/.gemini/antigravity-cli`, `~/.gemini/antigravity-unified-session`, `~/.config/antigravity`, `~/.cache/antigravity` | Folders where agy can write. |
| `AGY_MCP_PROTECTED` | agy settings and code | Paths inside the writable folders that stay read-only. |
| `AGY_MCP_HIDE` | Credential paths | Paths that agy cannot see. |
| `AGY_MCP_PASS_ENV` | Nothing | More environment variables for agy, separated by `,`. |
| `AGY_MCP_DBUS_PROXY` | `xdg-dbus-proxy` on the PATH | The path to the D-Bus filter. |
| `AGY_MCP_DBUS_LOG` | Nothing | A file for a log of the D-Bus calls of agy. |
| `AGY_MCP_WORK` | `~/.cache/spacesuit/work` | The folder for the scratch copies of `agy_implement`. spacesuit keeps the latest 20. |
| `AGY_MCP_WORKSPACE_AGENTS` | Not set | Set to `1` to let agy use the `.agents` folders of the project. Do this only for projects that you trust. |

The path variables above (from `AGY_MCP_HOME_ROOTS` to `AGY_MCP_HIDE`) take paths separated by `:`. A value replaces the default list, and it does not add to it. Thus `AGY_MCP_PROTECTED=/x` makes the settings and code of agy writable again, and `AGY_MCP_HIDE=/x` shows container sockets such as `/run/docker.sock` again. To add a path, write the default paths and the new path. If agy fails because it writes to a new folder, set `AGY_MCP_WRITABLE` to the four default folders and the new folder. If agy fails because it cannot read a file in your home folder, add that path to `AGY_MCP_EXPOSE`. agy cannot update itself inside the sandbox: run `agy update` yourself.

## The installer

The installer makes these changes:

| Agent | Changes |
| --- | --- |
| Claude Code | It adds the `agy` server with `claude mcp add --scope user`, or in `~/.claude.json` if the `claude` command is not on the PATH. It copies the agy-reviewer subagent to `~/.claude/agents/`. It adds the deny rules `Bash(agy:*)`, `Bash(*/agy *)`, and `Bash(*/agy)` to `~/.claude/settings.json`. |
| Codex | It adds a `[mcp_servers.agy]` block to `~/.codex/config.toml`, with `tool_timeout_sec = 900`. |
| OpenCode | It adds the `agy` server and four deny rules to the OpenCode configuration file, or it makes `~/.config/opencode/opencode.jsonc`. It copies the agy-reviewer subagent to `~/.config/opencode/agents/`. |

The deny rules stop an agent from running `agy` in its own shell, outside the sandbox. They are a guard rail, not a wall: a command such as `env agy` gets past them. Codex has no rules of this type.

The installer obeys these rules:

- It keeps a record of a fingerprint (a SHA-256 hash) of each entry and file that it writes, in `~/.local/state/agy-mcp/installed.json`.
- If an entry is the same as the new version, it does not change the entry.
- If an entry is still the same as the installer wrote it, it replaces the entry with the new version. It also knows the files of older releases from `src/spacesuit/integrations/history.json`, also in a uv install without git.
- If you changed an entry, it does not change the entry, and it shows "was changed by you".
- Before it changes a file, it saves a copy with the name `<file>.bak-agy-mcp-<time>`. A symlinked file stays a symlink. A new file is readable only by you.
- If a file does not parse, or a rewrite would remove your comments, it does not change the file. It shows what to add by hand.
- A second run changes nothing.

| Flag | Result |
| --- | --- |
| `--pull` | Only in a git checkout: first gets the newest version with `git pull --ff-only`, then installs it. After a uv install, run `uv tool upgrade spacesuit-mcp`, then `spacesuit-mcp install`. |
| `--dry-run` | Shows the changes, and changes nothing. |
| `--agents claude,codex,opencode` | Installs for these agents only. |
| `--no-subagents` | Does not copy the subagents. |
| `--no-deny-rules` | Does not add the deny rules. |
| `--skip-check` | Does not run the sandbox check first. |

### Manual setup

The server command depends on the way of install. Use absolute paths, because an agent can start servers with a different PATH.

- uv: `/ABS/PATH/spacesuit-mcp serve`. To get the path, run `command -v spacesuit-mcp`. It is usually `~/.local/bin/spacesuit-mcp`.
- git: `python3 /ABS/PATH/agy_mcp.py serve`, with the path of the clone.

Claude Code (uv):

```bash
claude mcp add agy --scope user -- /ABS/PATH/spacesuit-mcp serve
```

Codex (uv), in `~/.codex/config.toml`:

```toml
[mcp_servers.agy]
command = "/ABS/PATH/spacesuit-mcp"
args = ["serve"]
tool_timeout_sec = 900
```

For git, use `python3 /ABS/PATH/agy_mcp.py serve` in Claude Code, and `command = "python3"` with `args = ["/ABS/PATH/agy_mcp.py", "serve"]` in Codex.

OpenCode: merge [opencode.jsonc](../src/spacesuit/integrations/opencode/opencode.jsonc) into `~/.config/opencode/opencode.jsonc`, and put your server command in `command`. In OpenCode, the tools have the names `agy_agy_ask`, `agy_agy_review`, `agy_agy_implement`, `agy_agy_job`, and `agy_agy_models`.

If Claude Code stops a call too early, set `MCP_TOOL_TIMEOUT=900000` (milliseconds).

## The Antigravity terms

Section 6 of the [Antigravity terms](https://antigravity.google/terms) permits "using the Antigravity CLI in headless mode" and "calling it as a tool or subagent from another harness". The same section prohibits these uses:

- Use of Antigravity OAuth tokens in other software.
- Use of agy as a "raw model proxy for an external agent loop".
- One login that more than one person uses.

spacesuit never reads the credentials of agy. It starts the unchanged `agy` program, and agy runs its own agent loop: agy reads the files and does the work. To stay inside the terms, give agy file paths, not file contents.

This section is an interpretation of the terms. It is not legal advice.
