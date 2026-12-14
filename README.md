# spacesuit

spacesuit (formerly agy-mcp) is an MCP server. MCP (Model Context Protocol) is a standard way to give tools to coding agents such as Claude Code, Codex, and OpenCode. With spacesuit, your coding agent can ask Antigravity (agy) models for plans, code reviews, and code changes. spacesuit uses your own Antigravity subscription, so your agent does not need a second subscription. agy runs in a sandbox, a closed area where agy can read your project but cannot change your files.

For tips on requests and models, read [docs/GUIDE.md](docs/GUIDE.md). For the details of the sandbox and the installer, read [docs/DESIGN.md](docs/DESIGN.md).

## Install

spacesuit works only on Linux. There are two ways to install it: with uv (recommended) or with git. Both ways need the programs in step 1, step 2, and step 3.

1. Install these programs with the package manager of your system. uv cannot install them, because they are system programs, not Python packages.
   - `bwrap`: the sandbox program, in the `bubblewrap` package.
   - `xdg-dbus-proxy`: the filter for desktop messages.
   - `git`: spacesuit uses it to read the changes in your project, and uv uses it to get spacesuit from GitHub.

   Debian or Ubuntu: `sudo apt install bubblewrap xdg-dbus-proxy git`

   Fedora: `sudo dnf install bubblewrap xdg-dbus-proxy git`
2. Install the Antigravity command-line tool (`agy`). The instructions are at https://antigravity.google/docs.
3. Run `agy` one time in a terminal and sign in.

The repository is private at the moment. For both ways, git must be able to read it, for example after `gh auth login`.

If you use distrobox, do all of the steps in the same distrobox container. Then agy, spacesuit, and your agent use the same home folder and the same agy login.

### With uv

uv is a tool that installs Python programs. uv also gets a Python for spacesuit: if your computer has no Python 3.11 or later, uv downloads one. You do not install Python yourself.

1. Install uv: `curl -LsSf https://astral.sh/uv/install.sh | sh`. Other ways are at https://docs.astral.sh/uv/.
2. Install spacesuit: `uv tool install git+https://github.com/holden093/spacesuit`
3. Add spacesuit to your coding agents: `spacesuit-mcp install`
4. Restart your coding agents.

### With git

This way needs `python3` 3.11 or later from your system (`sudo apt install python3` or `sudo dnf install python3`). Your agents run spacesuit from the folder of the clone, so keep that folder.

1. Get spacesuit: `git clone https://github.com/holden093/spacesuit.git`
2. Add spacesuit to your coding agents: `python3 spacesuit/agy_mcp.py install`
3. Restart your coding agents.

### Test the connection

Open your agent in a project folder and ask: "Which agy models can I use?". If the agent shows your models, spacesuit works.

The installer first tests the sandbox on your computer. If a test fails, the installer stops and changes nothing. Then it adds spacesuit to Claude Code, Codex, and OpenCode, if they are on your computer. For Claude Code and OpenCode, it also adds:

- the agy-reviewer subagent, a helper agent that sends your request to agy.
- rules that block a direct `agy` command, so that agy always runs in the sandbox.

The installer never removes your own servers or rules. It saves a backup of each file that it edits itself. To see the changes first, add `--dry-run` to the install command.

For a different agent, add an MCP server with these settings:

- Command: `/path/to/spacesuit-mcp serve` (uv: `command -v spacesuit-mcp` shows the path), or `python3 /path/to/spacesuit/agy_mcp.py serve` (git)
- Connection type: `stdio` (standard input and output)
- Time limit for one tool call: 15 minutes

## Use

Ask your agent in normal words, and include the word "agy". For example:

- "Have agy review my uncommitted changes."
- "Ask agy (model gemini-4-neon-high) for a plan to split `server.py` into modules."
- "Have agy review the whole project in the background."
- "Have agy implement input validation in `api.py`. Then review its patch and apply it if it is good."

The agent then uses one of these tools:

| Tool | What it does |
| --- | --- |
| `agy_ask` | Answers a question about planning, design, or research. agy reads the project files itself. |
| `agy_review` | Reviews files, a git diff (a list of code changes), or both. For the diff, give `WORKING` for uncommitted changes, or a git name such as `main` or `main...HEAD`. agy sorts the findings by severity, and sends them as text and as data. |
| `agy_implement` | agy changes a scratch copy of the project, and your agent gets the change as a patch (a file that lists the changed lines). Your agent reviews the patch, and applies it only if it is good. The project itself does not change. |
| `agy_job` | Shows the progress or the answer of a background job, or stops the job. |
| `agy_models` | Lists your models, your remaining quota (the use that your Antigravity plan permits), and the default model of each tool. |

An agy call takes from 10 seconds to some minutes, and it uses your quota. For a long task, say "in the background". The agent then gets a job ID at once and asks for the answer later.

You can also use spacesuit in a terminal. Run these commands in a project folder, not in your home folder. With git, use `python3 /path/to/spacesuit/agy_mcp.py` instead of `spacesuit-mcp`.

- `spacesuit-mcp ask "question"`
- `spacesuit-mcp review FILE --diff WORKING`
- `spacesuit-mcp implement "task"`
- `spacesuit-mcp models`

## Update

To get a new release, run the commands for your way of install, then restart your agents.

With uv:

```bash
uv tool upgrade spacesuit-mcp
```

```bash
spacesuit-mcp install
```

With git:

```bash
python3 spacesuit/agy_mcp.py install --pull
```

The installer updates the parts that it installed before. If you changed a part yourself, the installer does not change that part, and it tells you so.

## Safety

In the sandbox:

- agy can read the project, but it cannot change it.
- With `agy_implement`, agy changes only a scratch copy, and it cannot run commands. Code that agy writes never runs during the call. Your agent applies the patch only after a review.
- agy cannot see your home folder, your SSH keys, the files of other agents, or your other projects.
- agy cannot see secret files in the project, for example `.env` files and private keys.
- agy cannot use hooks or plugins from the project, so an untrusted project cannot run code through agy.
- agy gets no tokens from your environment.
- agy can read the items in the `login` collection of your keyring (the password store of your desktop). agy needs this to read its own login. agy cannot change or delete keyring items, and it cannot read other collections.

To test the sandbox on your computer, run `spacesuit-mcp check` in a project folder (or `python3 agy_mcp.py check` in the `spacesuit` folder). No line can show `FAIL`. Read each `warn` line. A `skip` line means that agy or a test tool is not installed. Run the check again after each agy update.

spacesuit starts the official `agy` program and never reads the login of agy. The Antigravity terms permit this use. Do not share your agy login with other people. [docs/DESIGN.md](docs/DESIGN.md) explains the sandbox and the terms in full.

## Configuration

All settings are optional environment variables (named values that a program gets when it starts). Put them in the MCP server settings of your agent: the `env` field, or the `environment` field in OpenCode.

| Variable | Default | Meaning |
| --- | --- | --- |
| `AGY_MCP_TOOL_MODELS` | None | The default model of each tool (`ask`, `review`, or `implement`), for example `ask=gemini-4-carbon-medium,review=gemini-4-neon-high,implement=gemini-4-neon-high`. A model that the call names comes first. |
| `AGY_MCP_DEFAULT_MODEL` | The first model in `AGY_MCP_MODELS`, or else the agy default | The model for a call that names no model and has no tool default. |
| `AGY_MCP_MODELS` | All models | The only models that callers can use, separated by `,`. Each default model that you set must be in this list. |
| `AGY_MCP_TIMEOUT` | `600` | The maximum number of seconds for one agy run. |
| `AGY_MCP_MAX_CONCURRENT` | `2` | The maximum number of agy runs at the same time. This limit protects your quota. |
| `AGY_MCP_PROJECT_HIDE` | `.env`, keys, and similar files | File name patterns in the project that agy cannot read, separated by `,`. Your value replaces the default list. An empty value turns the hiding of secret files off. The `.agents` folders stay hidden (see `AGY_MCP_WORKSPACE_AGENTS` in [docs/DESIGN.md](docs/DESIGN.md)). |
| `AGY_MCP_PROJECT_KEEP` | `.env.example`, `*.pub`, and similar files | Patterns that stay readable even if they match `AGY_MCP_PROJECT_HIDE`. Your value replaces the default list. |
| `AGY_MCP_DBUS` | `filter` | Access to D-Bus, the message system of the Linux desktop. `filter`: agy can only read items in the `login` keyring collection. `keyring`: agy can use all of the keyring. `open`: all of D-Bus. `off`: no D-Bus. |
| `AGY_MCP_LOG` | `~/.local/state/agy-mcp/calls.jsonl` | The call log. It stores only call details, for example the time, the tool, and the model. It does not store your prompts. |

[docs/DESIGN.md](docs/DESIGN.md) lists the settings for the paths of the sandbox.

## Problems and solutions

| Problem | Solution |
| --- | --- |
| A line of `check` shows `FAIL` | Read the line. "bwrap starts" fails if your system blocks user namespaces (a Linux feature that bwrap needs). Allow user namespaces on your system, then run `check` again. |
| "agy not found" | Run `agy` one time in a terminal. Make sure that `~/.local/bin/agy` exists, or set `AGY_MCP_AGY` to the path of `agy`. |
| "authentication required" | Run `agy` in a terminal and sign in again. |
| The check shows `warn` for D-Bus | Install `xdg-dbus-proxy`. Without it, agy can talk to all of the desktop services. |
| agy asks you to sign in, but only through spacesuit | agy cannot get to the keyring. Run `check` and read the D-Bus lines. |
| "Use a project folder" | Start your agent in a project folder, not in your home folder. |
| "agy returned no answer", with "agy was refused these actions" | agy tried an action outside the allow-list (the list of read-only commands that agy can run). If the message names the refused command, ask again, and tell agy to avoid that command. |

## Development

Run the tests with `python3 -m unittest discover -s tests`. The code is in `src/spacesuit/`. The tests use a fake agy, so they need no account. [AGENTS.md](AGENTS.md) has the rules for changes, and [CHANGELOG.md](CHANGELOG.md) lists the releases.
