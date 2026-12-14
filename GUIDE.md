# How to use spacesuit

This guide explains spacesuit in plain language. For setup and settings, read [README.md](README.md). For the technical details, read [docs/DESIGN.md](docs/DESIGN.md).

## What spacesuit does

Your coding agent, for example Claude Code or OpenCode, can ask a second AI for an opinion. spacesuit connects your agent to Antigravity (agy), the coding agent from Google. agy uses your Antigravity subscription. Your other agent does not need a second subscription for this.

Think of agy as an advisor behind a glass wall. The advisor can see the files of your project and can give advice. The advisor cannot touch the files, and cannot see your other folders, for example your SSH keys or your other projects. The glass wall is a sandbox: a closed area where a program can read files but cannot change them. We tested the wall: we told agy to change files, and each attempt failed.

MCP (Model Context Protocol) is the standard plug that coding agents use to connect to extra tools. spacesuit is an MCP server, which is a program that gives tools to an agent through this plug.

## What you can ask

You talk to your agent in normal words and include the word "agy". The agent then picks one of five tools. You do not call these tools yourself.

| Example request | Tool that the agent uses | What the tool does |
| --- | --- | --- |
| "Ask agy for a structure for the cache layer." | `agy_ask` | Answers questions, makes plans, and does research. |
| "Have agy review my uncommitted changes." | `agy_review` | Finds bugs in files or in a git diff, and sorts them from critical to low. |
| "Have agy implement input validation in `api.py`." | `agy_implement` | agy changes a copy of your project. Your agent gets the changes as a patch, checks them, and applies them only if they are good. |
| "Have agy review the whole project in the background." | `agy_job` | Shows the progress and the answer of a long task that runs in the background. |
| "Which agy models can I use, and how much quota remains?" | `agy_models` | Shows the model list and the remaining quota. |

The quota is the amount of use that your Antigravity plan permits.

## Set up spacesuit

spacesuit works only on Linux, because bwrap (the sandbox program) is a Linux program. spacesuit does not work on macOS or Windows.

Do these steps in order:

1. Install three programs with the package manager of your system: `bwrap` (the sandbox program, in the `bubblewrap` package), `xdg-dbus-proxy`, and `git`. On Debian or Ubuntu, run `sudo apt install bubblewrap xdg-dbus-proxy git`. On Fedora, run `sudo dnf install bubblewrap xdg-dbus-proxy git`. xdg-dbus-proxy is a filter. It lets agy read its login from the keyring, and it blocks the other desktop services. These are system programs, so uv cannot install them for you.
2. Install agy with the installer from the Antigravity documentation.
3. Run `agy` one time in a terminal and sign in. agy keeps its login in the keyring of your system, and spacesuit lets agy read it there.
4. Install uv, a tool that installs Python programs: `curl -LsSf https://astral.sh/uv/install.sh | sh`. uv also gets a Python for spacesuit, so you do not install Python yourself.
5. Install spacesuit: `uv tool install git+https://github.com/holden093/spacesuit`
6. Connect spacesuit to your coding agents: `spacesuit-mcp install`
7. Restart your coding agents.

If you prefer git to uv, read the "With git" part of [README.md](README.md). That way needs Python 3.11 or later on your system.

The installer first makes sure that the sandbox works. Then it connects spacesuit to Claude Code, Codex, and OpenCode, if they are on your computer. The installer only adds. It does not remove your other servers or rules, and it saves a backup of each file that it changes. To see the changes first, run `spacesuit-mcp install --dry-run`.

If the line "bwrap starts" fails, the system blocks the sandbox. Some Linux distributions block user namespaces, and bwrap needs them. A user namespace is a Linux feature that lets a normal user make a closed area. In this condition, spacesuit does not start agy at all.

If you use distrobox, do all of these steps in the same distrobox container. Then agy, spacesuit, and your agent use the same home folder and the same agy login.

## Update spacesuit

To get a new release, run `uv tool upgrade spacesuit-mcp`, then `spacesuit-mcp install`, then restart your coding agents. The installer updates the parts that it installed before. If you changed a part, for example the subagent file, the installer does not change that part, and it tells you so.

## Connect a different coding agent

Each agent that supports MCP can use spacesuit. Give the agent these three facts:

- The command: `python3 /path/to/spacesuit/agy_mcp.py serve`
- The connection type: standard input and output. Most agents call this type "stdio" or "local".
- The time limit for one tool call: 10 minutes or more, because agy can be slow.

The installer does this for Claude Code, Codex, and OpenCode. For a different agent, [docs/DESIGN.md](docs/DESIGN.md) shows the manual setup. After you add the server, restart the agent. Then ask the agent "Which agy models can I use?". If the agent shows the model list, the connection works.

## Everyday use

Ask your agent in normal words. These are some examples:

- "Use the agy-reviewer subagent to review my uncommitted changes."
- "Ask agy (model gemini-4-neon-high) to review `src/auth/` for security problems."
- "Ask agy for a plan to split `server.py` into modules. Do not change anything yet."
- "Ask agy a follow-up question in the same conversation: what about error handling?"

The agy-reviewer subagent is a helper agent with one job. It sends your request to agy and reports the answer. It keeps long reviews out of your main conversation. It cannot edit files.

## Long tasks

A large review can take some minutes. Some agents stop a tool call after a time limit. If you expect a long task, say "in the background" in your request. The agent then starts agy as a background job and asks for the answer later. If your agent shows progress, you also see each step of agy, for example "read_file app.py".

## Pick a model

Put the model name in your request, for example "...with gemini-4-carbon-medium".

| Model | When to use it |
| --- | --- |
| `gemini-4-carbon-low`, `gemini-4-carbon-medium` | Quick reviews. These models are fast and use little quota. |
| `gemini-4-neon-high`, `gemini-4-hydrogen-high` | Careful reviews. These models are slower and more thorough. |
| `claude-opus-5-5-*`, `claude-sonnet-5-5-*` | Claude models through Antigravity. These models use a separate quota. |

To see the current list and your remaining quota, ask "Which agy models can I use?".

In OpenCode, put the agy model name in your request. Do not set the model option of the subagent. That option accepts only OpenCode models.

## Facts to know

- Speed: one question takes from 10 seconds to some minutes.
- Cost: each question uses your Antigravity quota.
- Terms: spacesuit uses the official `agy` program in a way that the Antigravity terms permit. It never reads your login. Do not share your agy login with other people.
- Changes: spacesuit blocks all writes by agy. If agy suggests a change, your main agent or you must make the change.

## Problems and solutions

| Problem | Solution |
| --- | --- |
| The message "agy not found" | Run `agy` one time in a terminal. Make sure that `~/.local/bin/agy` exists. |
| The message "authentication required" | Run `agy` in a terminal and sign in again. |
| The message "agy returned no answer", with a notice about a permission | agy tried a command that is not on the read-only allow-list. Ask again in different words, or add the command to `ALLOWED_COMMANDS` in `agy_mcp.py`. |
| The message "Use a project folder" | Start your agent in a project folder, not in your home folder. spacesuit refuses folders that would make the sandbox weaker. |
| The check shows `warn` for D-Bus | Install `xdg-dbus-proxy`. Without it, agy can talk to all of the desktop services. |
| agy asks you to sign in, but only through spacesuit | Run `python3 agy_mcp.py check` and make sure that the D-Bus lines show `ok`. |
| You are not sure that the sandbox still works after an agy update | Run `python3 agy_mcp.py check` in the spacesuit folder. Make sure that each line shows `ok`. |

spacesuit writes one log line for each call to `~/.local/state/agy-mcp/calls.jsonl`. The log does not contain the text of your prompts.
