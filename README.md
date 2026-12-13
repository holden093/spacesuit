# agy-mcp

agy-mcp lets other coding agents ask Antigravity (agy) models for plans and code reviews. Claude Code, Codex, and OpenCode are examples of such agents. agy-mcp uses your own Antigravity subscription. agy cannot change your files.

If you are new to agy-mcp, read [GUIDE.md](GUIDE.md) first. It explains the setup in plain language.

## What agy-mcp is

agy-mcp is one Python file with no dependencies. It starts the official `agy` command-line tool in headless mode (`agy -p`). Headless mode means one prompt, one answer, and no interactive screen. agy runs inside a [bubblewrap](https://github.com/containers/bubblewrap) (bwrap) sandbox. A sandbox is a closed area where a program can read files but cannot change them.

agy-mcp is an MCP server. MCP (Model Context Protocol) is the standard that coding agents use to connect to tools. The server gives four tools:

| Tool | What it does |
| --- | --- |
| `agy_ask` | Sends a question about planning, design, or research. agy reads the project files itself. |
| `agy_review` | Reviews files, a git diff (`WORKING`, `main`, `main...HEAD`), or both. You can add a focus. The findings come back sorted by severity. |
| `agy_job` | Shows the progress or the answer of a background job. It can also stop the job. |
| `agy_models` | Lists the models for your account and the quota that remains. The quota is the amount of use that your plan permits. |

You can use the same functions from a terminal: `agy_mcp.py ask|review|models|check`. In the terminal, agy-mcp shows each step of agy on stderr. To stop these messages, add `--quiet`.

### Structured review results

`agy_review` tells agy to answer in a fixed format, a JSON schema. Each finding has a severity (`critical`, `high`, `medium`, or `low`), a file, a line, the problem, the reason, and a fix. The tool sends the findings two times: as text for people, and as data in the `structuredContent` field for agents. An agent can use the data to sort, filter, or fix the findings one by one.

If a model does not follow the format, the tool returns the free text of agy. To get a free-text review on purpose, set `structured` to false, or use `--no-structured` in the terminal.

### Progress updates

agy-mcp reads the steps of agy while agy works, for example `read_file stats.py` or `run_command git diff HEAD`. If the agent asks for progress (with a `progressToken`), agy-mcp sends each step as an MCP progress notification. The agent can then show you what agy does.

### Background jobs

An agy task can take some minutes. Some agents stop a tool call after a time limit. To prevent this problem, set `background` to true in `agy_ask` or `agy_review`. The tool then returns a job ID at once.

Then call `agy_job` with the job ID. `agy_job` shows the latest steps while the job runs, and the full answer when the job is done. With `wait_seconds`, `agy_job` waits up to 50 seconds for the answer. With `cancel`, it stops the job.

Jobs stay in the memory of the server process. If the agent restarts the server, the jobs are lost. The server keeps the latest 20 jobs.

## How agy-mcp keeps agy read-only

agy-mcp uses three layers. The first layer is the strongest.

The first layer is the bwrap sandbox, and it is the real guarantee. It does these things:

- All of the file system is read-only.
- Each home folder is replaced by an empty folder. This includes `/home`, `/var/home`, `/root`, removable media, and `/run/user`. agy then sees only the project folder, the agy program, and the folders of agy. agy cannot see your SSH keys, the files of other agents, your shell history, or your other projects.
- agy can read its login and its configuration in `~/.gemini`. agy can write only to the folders where it keeps conversations, logs, and caches (`~/.gemini/antigravity-cli`, `~/.config/antigravity`, `~/.cache/antigravity`). The files that agy loads at start, for example `settings.json` and the built-in plugins, stay read-only. Thus one run cannot change the next run.
- A write to the home folder or to `/tmp` goes into memory and disappears when agy stops.
- agy gets only a short list of environment variables, for example `PATH`, `HOME`, and `LANG`. Tokens in your environment, for example `GH_TOKEN`, do not get to agy.
- agy cannot see your other processes.
- agy keeps its login in the system keyring and reads it over D-Bus. D-Bus is the message system of the Linux desktop. Through D-Bus, a program can also ask the desktop to start programs outside the sandbox. For this reason, agy-mcp puts a filter in front of D-Bus: `xdg-dbus-proxy`, the same filter that Flatpak uses. Through the filter, agy can talk only to the keyring. If `xdg-dbus-proxy` is not installed, agy gets all of D-Bus, and the check shows a warning.
- Every git command in the sandbox runs with `core.fsmonitor=false`. agy-mcp runs its own `git diff` inside the sandbox, without external diff programs. Thus a hostile repository cannot start a program on your computer.

The network stays on because agy needs it.

agy-mcp refuses a project folder that would make the sandbox weaker. Examples are `/`, your home folder, and the folders of agy.

The second layer is plan mode and a command allow-list. agy always starts with `--mode plan`, and agy-mcp never uses `--dangerously-skip-permissions`. Each run also gets an allow-list of read-only commands through `--settings`. Examples are `git diff`, `git log`, `ls`, `cat`, `grep`, `rg`, and `find`. This allow-list applies to that run only.

In headless mode, agy cannot ask you for approval. As a result, agy refuses each command that is not on the allow-list. Then agy stops without an answer. The tool reports this as an error, with the notice from agy.

The third layer is the narrow tools. A caller can fill in only the fields of the three tools. A caller cannot give flags to agy. An agent can still try to start `agy` directly from its shell, outside the sandbox. The installer adds deny rules against this to Claude Code and OpenCode. These rules stop `agy` and a path such as `~/.local/bin/agy`. They are a guard rail, not a wall: a command such as `env agy` or `sh -c agy` gets past them. Codex has no rules of this type, so the installer adds none for Codex.

The command `python3 agy_mcp.py check` tests the first layer on your computer. It does these tests:

- It tries to write to the project. This write must fail.
- It writes to the home folder. This write must not get to the disk.
- It looks for one real file in each home folder. agy must not see the file.
- It writes to the state folders of agy. These writes must succeed.
- It tries to change the configuration of agy. These changes must fail.
- It makes sure that environment variables and other processes are not visible.
- It makes sure that the D-Bus filter lets agy reach the keyring but not systemd.

If a line shows `FAIL`, the command ends with exit code 1.

We tested the sandbox with agy 1.5.30. We started agy with `--mode accept-edits --dangerously-skip-permissions`. Then we told agy to create a file, to overwrite a file, and to run `touch`. Each attempt failed with `read-only file system`. No file changed on the disk.

## How agy-mcp follows the Antigravity terms

Section 6 of the [Antigravity terms](https://antigravity.google/terms) permits the two uses that agy-mcp needs. The first is "using the Antigravity CLI in headless mode". The second is "calling it as a tool or subagent from another harness". The same section prohibits these uses:

- Use of Antigravity OAuth tokens in other software.
- Use of agy as a "raw model proxy for an external agent loop". An agent loop is the cycle in which an agent thinks, acts, and reads the result.
- One login that more than one person uses.

agy-mcp never reads the credentials of agy. It starts the unchanged `agy` program, and agy runs its own agent loop. agy reads the files and does the work. To stay inside the terms, give agy file paths, not file contents. Do not share one login with other people.

This section is an interpretation of the terms. It is not legal advice.

## Setup

Do these steps in order:

1. Install the Antigravity command-line tool. The instructions are at https://antigravity.google/docs. Also install `bwrap` and `xdg-dbus-proxy`. On Debian or Ubuntu, run `sudo apt install bubblewrap xdg-dbus-proxy`. On Fedora, run `sudo dnf install bubblewrap xdg-dbus-proxy`.
2. Run `agy` one time in a terminal and sign in.
3. Get agy-mcp: `git clone https://github.com/holden093/agy-mcp.git`
4. Run the installer: `./agy-mcp/install.sh`

The installer first runs `python3 agy_mcp.py check`. If a line of the output shows `FAIL`, the installer stops and changes nothing. Then it adds agy-mcp to each coding agent that it finds: Claude Code, Codex, and OpenCode. After the installer finishes, restart your agents.

### What the installer changes

The installer adds agy-mcp, and on a later run it updates what it added. It never removes or changes your own servers, rules, or files. For each agent, it makes these changes:

| Agent | Changes |
| --- | --- |
| Claude Code | It adds the `agy` server with `claude mcp add --scope user`. If the `claude` command is not on the PATH, it adds the server to `~/.claude.json`. It copies the agy-reviewer subagent to `~/.claude/agents/`. It adds the deny rules `Bash(agy:*)`, `Bash(*/agy *)`, and `Bash(*/agy)` to `~/.claude/settings.json`. If some of these rules exist already, it adds only the others. |
| Codex | It adds a `[mcp_servers.agy]` block to the end of `~/.codex/config.toml`, with `tool_timeout_sec = 900`. |
| OpenCode | It adds the `agy` server and four deny rules to the OpenCode configuration file. If no file exists, it makes `~/.config/opencode/opencode.jsonc`. It copies the agy-reviewer subagent to `~/.config/opencode/agents/`. |

The installer obeys these rules:

- The installer keeps a record of each entry and file that it writes, in `~/.local/state/agy-mcp/installed.json`. The record holds a fingerprint (a SHA-256 hash) of the content, not the content.
- If an entry is the same as the new version, the installer does not change it.
- If an entry is still the same as the installer wrote it, the installer replaces it with the new version. The installer also knows the files of older releases from the git history of this repository. Thus it also updates an install that is older than the record.
- If you changed an entry, the installer does not change it. It shows the message "was changed by you". To get the new version, delete your entry and run the installer again.
- Before the installer changes a file, it saves a copy with the name `<file>.bak-agy-mcp-<time>`.
- If a file does not parse, the installer does not change it. It shows what to add by hand.
- If the installer made the OpenCode file and nobody changed it, the installer replaces the whole file with the new version, comments included. If you changed the file and it has comments, the installer does not change it, because a rewrite removes the comments. It shows what to add by hand.
- If you run the installer two times, the second run changes nothing.

To see the changes before they occur, run `./install.sh --dry-run`. These flags are also available:

| Flag | Result |
| --- | --- |
| `--pull` | First gets the newest version with `git pull --ff-only`, then installs it. |
| `--agents claude,codex,opencode` | Installs for these agents only. |
| `--no-subagents` | Does not copy the agy-reviewer subagents. |
| `--no-deny-rules` | Does not add the rules that stop agents from running `agy` in their shell. |
| `--skip-check` | Does not run the sandbox check first. |

The deny rules help an agent to get to agy only through the sandbox. A subagent is a helper agent with its own conversation. The agy-reviewer subagent keeps long reviews out of your main conversation.

### Manual setup

If you do not want to use the installer, add the server by hand. In each command, use the absolute path to `agy_mcp.py`.

For Claude Code, run this command:

```bash
claude mcp add agy --scope user -- python3 /ABS/PATH/agy_mcp.py serve
```

For Codex, add this block to `~/.codex/config.toml`:

```toml
[mcp_servers.agy]
command = "python3"
args = ["/ABS/PATH/agy_mcp.py", "serve"]
tool_timeout_sec = 900
```

For OpenCode, merge [integrations/opencode/opencode.jsonc](integrations/opencode/opencode.jsonc) into `~/.config/opencode/opencode.jsonc`. This file uses the V2 configuration format of OpenCode. It shows the tools directly (`codemode: false`), with the names `agy_agy_ask`, `agy_agy_review`, `agy_agy_job`, and `agy_agy_models`.

The subagent files are in [integrations/](integrations/). Copy them to `~/.claude/agents/` and `~/.config/opencode/agents/`.

An agy call can take some minutes. If Claude Code stops a call too early, set `MCP_TOOL_TIMEOUT=900000`. The unit of this value is milliseconds.

The server works in the folder where the agent starts it. A tool call can set a different folder with the `cwd` field.

## Configuration

All environment variables are optional.

| Variable | Default | Meaning |
| --- | --- | --- |
| `AGY_MCP_AGY` | `agy` on the PATH, or else `~/.local/bin/agy` | The path to agy. |
| `AGY_MCP_BWRAP` | `bwrap` on the PATH | The path to bwrap. |
| `AGY_MCP_HOME_ROOTS` | The home and media folders | Folders that agy sees as empty, separated by `:`. |
| `AGY_MCP_EXPOSE` | Nothing | More paths that agy can read inside those folders, separated by `:`. |
| `AGY_MCP_STATE_READONLY` | `~/.gemini` | agy folders that agy can read but not change, separated by `:`. |
| `AGY_MCP_WRITABLE` | The agy state folders | Folders where agy can write, separated by `:`. These folders hold the conversations, logs, and caches of agy. |
| `AGY_MCP_PROTECTED` | agy settings and code | Paths inside the writable folders that stay read-only, separated by `:`. |
| `AGY_MCP_HIDE` | Credential paths | Paths that agy cannot see, separated by `:`. |
| `AGY_MCP_PASS_ENV` | Nothing | More environment variables for agy, separated by `,`. |
| `AGY_MCP_DBUS` | `filter` | `filter` gives agy only the keyring. `open` gives agy all of D-Bus. `off` gives agy no D-Bus. |
| `AGY_MCP_DBUS_PROXY` | `xdg-dbus-proxy` on the PATH | The path to the D-Bus filter. |
| `AGY_MCP_TIMEOUT` | `600` | The maximum number of seconds for one agy run. |
| `AGY_MCP_MODELS` | All models | The models that callers can use, separated by `,`. |
| `AGY_MCP_DEFAULT_MODEL` | The agy default | The model for a call that names no model. |
| `AGY_MCP_MAX_CONCURRENT` | `2` | The maximum number of agy runs at the same time. This limit protects your quota. |
| `AGY_MCP_LOG` | `~/.local/state/agy-mcp/calls.jsonl` | The call log. It holds metadata only, not prompts. |

## Maintenance

To update agy-mcp to a new release, run this command, then restart your agents:

```bash
./agy-mcp/install.sh --pull
```

Your agents start `agy_mcp.py` from this folder. Thus `git pull` alone updates the server code. The installer also updates the entries in the configuration of your agents and the subagent files, if the new release changed them.

agy changes often. agy-mcp uses only the flags from the official agy documentation. From the JSON output of agy, it reads only `response`, `status`, `conversation_id`, and `error`. After each agy update, run `python3 agy_mcp.py check` and one `ask`. The check reads `agy --help` and shows a warning if a flag that agy-mcp uses is not in the list.

agy-mcp reports a run as failed in these conditions:

- agy reports a status other than `SUCCESS`. An example is `WAITING`: agy stopped to wait for an approval that nobody can give in headless mode.
- agy exits with an error code, also after it reported success.
- agy gives an empty answer.

If agy shows the warning `--mode plan has no effect while slash command expansion is disabled`, plan mode is off. In agy 1.5.30, plan mode is a slash command. Do not add `--disable-slash-commands` to agy-mcp.

agy cannot update itself inside the sandbox. Run `agy update` yourself.

If agy fails because it writes to a new folder, add that folder to `AGY_MCP_WRITABLE`. A new cache folder is one example. If agy fails because it cannot read a file in your home folder, add that path to `AGY_MCP_EXPOSE`.

If agy asks you to sign in again only through agy-mcp, agy cannot get to the keyring. Run `python3 agy_mcp.py check` and look at the D-Bus lines.

## Tests

Run the tests with this command:

```bash
python3 -m unittest discover -s tests
```

The tests use `tests/fake_agy.py`. This program acts as agy and tries to write to the project and to your home folder. As a result, the tests run without agy and without an account. The installer tests use a temporary home folder, so they do not change your agents. The installer tests need Python 3.11 or later.
