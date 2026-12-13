# agy-mcp

agy-mcp lets your coding agent ask Antigravity (agy) models for plans and code reviews. Claude Code, Codex, and OpenCode are examples of such agents. agy-mcp uses your own Antigravity subscription, so your agent does not need a second subscription. agy can read your project, but it cannot change your files.

If you are new to agy-mcp, read [GUIDE.md](GUIDE.md) first. It explains agy-mcp in plain language. For the details of the sandbox and the installer, read [docs/DESIGN.md](docs/DESIGN.md).

## Install

agy-mcp works only on Linux. Do these steps in order:

1. Install `python3` (3.11 or later), `git`, `bwrap`, and `xdg-dbus-proxy`.
   - Debian or Ubuntu: `sudo apt install python3 git bubblewrap xdg-dbus-proxy`
   - Fedora: `sudo dnf install python3 git bubblewrap xdg-dbus-proxy`
2. Install the Antigravity command-line tool (`agy`). The instructions are at https://antigravity.google/docs.
3. Run `agy` one time in a terminal and sign in.
4. Get agy-mcp: `git clone https://github.com/holden093/agy-mcp.git`
5. Run the installer: `./agy-mcp/install.sh`
6. Restart your coding agents.

The installer first tests the sandbox on your computer. If a test fails, the installer stops and changes nothing. Then it adds agy-mcp to Claude Code, Codex, and OpenCode, if they are on your computer. It also adds the agy-reviewer subagent, a helper agent that sends your request to agy. The installer never removes your own servers or rules, and it saves a backup of each file that it changes. To see the changes first, run `./agy-mcp/install.sh --dry-run`.

For a different agent, give it the command `python3 /path/to/agy-mcp/agy_mcp.py serve`, the connection type "stdio", and a time limit of 15 minutes for one tool call.

## Update

To get a new release, run this command, then restart your agents:

```bash
./agy-mcp/install.sh --pull
```

The installer gets the new version with git. Then it updates the parts that it installed before. If you changed a part yourself, the installer does not change that part, and it tells you so.

## Use

Ask your agent in normal words, and include the word "agy". For example:

- "Have agy review my uncommitted changes."
- "Ask agy (model gemini-4-neon-high) for a plan to split `server.py` into modules."
- "Have agy review the whole project in the background."

The agent then uses one of these tools:

| Tool | What it does |
| --- | --- |
| `agy_ask` | Answers a question about planning, design, or research. agy reads the project files itself. |
| `agy_review` | Reviews files, a git diff (`WORKING`, `main`, `main...HEAD`), or both. The findings come sorted by severity, as text and as data. |
| `agy_job` | Shows the progress or the answer of a background job, or stops the job. |
| `agy_models` | Lists your models, your remaining quota, and the default model of each tool. |

An agy call takes from 10 seconds to some minutes, and it uses your Antigravity quota. For a long task, say "in the background". The agent then gets a job ID at once and asks for the answer later.

You can also use agy-mcp in a terminal: `python3 agy_mcp.py ask "question"`, `review FILE --diff WORKING`, `models`, or `check`.

## Safety

agy runs in a sandbox, a closed area that the bwrap program makes. In the sandbox:

- agy can read the project, but it cannot change it.
- agy cannot see your home folder, your SSH keys, the files of other agents, or your other projects.
- agy cannot see secret files in the project, for example `.env` files and private keys.
- agy gets no tokens from your environment.
- agy can use the system keyring only to read its own login.

To test the sandbox on your computer, run `python3 agy_mcp.py check`. Each line must show `ok`. Run it again after each agy update.

agy-mcp starts the official `agy` program and never reads the login of agy. The Antigravity terms permit this use. Do not share your agy login with other people. [docs/DESIGN.md](docs/DESIGN.md) explains the sandbox and the terms in full.

## Configuration

All settings are optional environment variables. Put them in the configuration of the MCP server of your agent, for example in the `env` field.

| Variable | Default | Meaning |
| --- | --- | --- |
| `AGY_MCP_TOOL_MODELS` | None | The default model of each tool, for example `ask=gemini-4-carbon-medium,review=gemini-4-neon-high`. A model that the call names comes first. |
| `AGY_MCP_DEFAULT_MODEL` | The agy default | The model for a call that names no model and has no tool default. |
| `AGY_MCP_MODELS` | All models | The only models that callers can use, separated by `,`. |
| `AGY_MCP_TIMEOUT` | `600` | The maximum number of seconds for one agy run. |
| `AGY_MCP_MAX_CONCURRENT` | `2` | The maximum number of agy runs at the same time. This limit protects your quota. |
| `AGY_MCP_PROJECT_HIDE` | `.env`, keys, and similar files | File name patterns in the project that agy cannot see, separated by `,`. An empty value turns this off. |
| `AGY_MCP_PROJECT_KEEP` | `.env.example`, `*.pub`, and similar files | Patterns that stay visible, also if they match `AGY_MCP_PROJECT_HIDE`. |
| `AGY_MCP_DBUS` | `filter` | `filter`: agy can only read its login from the keyring. `keyring`: agy can use all of the keyring. `open`: all of D-Bus. `off`: no D-Bus. |
| `AGY_MCP_LOG` | `~/.local/state/agy-mcp/calls.jsonl` | The call log. It holds metadata only, not prompts. |

[docs/DESIGN.md](docs/DESIGN.md) lists the settings for the paths of the sandbox.

## Problems and solutions

| Problem | Solution |
| --- | --- |
| A line of `check` shows `FAIL` | Read the line. "bwrap starts" fails if your system blocks user namespaces, which bwrap needs. |
| "agy not found" | Run `agy` one time in a terminal. Make sure that `~/.local/bin/agy` exists. |
| agy asks you to sign in, but only through agy-mcp | agy cannot get to the keyring. Run `check` and read the D-Bus lines. |
| "Use a project folder" | Start your agent in a project folder, not in your home folder. |
| "agy returned no answer", with a notice about a permission | agy tried a command that is not on the read-only allow-list. The message names the command. Ask again, and tell agy to avoid that command. |

## Development

Run the tests with `python3 -m unittest discover -s tests`. The tests use a fake agy, so they need no account. [AGENTS.md](AGENTS.md) has the rules for changes, and [CHANGELOG.md](CHANGELOG.md) lists the releases.
