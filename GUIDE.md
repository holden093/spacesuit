# How to use agy-mcp

This guide explains agy-mcp in plain language. For the technical details, read [README.md](README.md).

## What agy-mcp does

Your coding agent, for example Claude Code or OpenCode, can ask a second AI for an opinion. agy-mcp connects your agent to Antigravity (agy), the coding agent from Google. agy uses your Antigravity subscription. Your other agent does not need a second subscription for this.

Think of agy as an advisor behind a glass wall. The advisor can see all of your files and can give advice. The advisor cannot touch the files. The glass wall is a sandbox: a closed area where a program can read files but cannot change them. We tested the wall: we told agy to change files, and each attempt failed.

MCP (Model Context Protocol) is the standard plug that coding agents use to connect to extra tools. agy-mcp is an MCP server, which is a program that gives tools to an agent through this plug.

## What you can ask

You talk to your agent in normal words and include the word "agy". The agent then picks one of four tools. You do not call these tools yourself.

| Example request | Tool that the agent uses | What the tool does |
| --- | --- | --- |
| "Ask agy for a structure for the cache layer." | `agy_ask` | Answers questions, makes plans, and does research. |
| "Have agy review my uncommitted changes." | `agy_review` | Finds bugs in files or in a git diff, and sorts them from critical to low. |
| "Have agy review the whole project in the background." | `agy_job` | Shows the progress and the answer of a long task that runs in the background. |
| "Which agy models can I use, and how much quota remains?" | `agy_models` | Shows the model list and the remaining quota. |

The quota is the amount of use that your Antigravity plan permits.

## Set up agy-mcp on this computer

The setup takes approximately two minutes. Do these steps in order:

1. Run this command to make sure that the sandbox works:
   ```bash
   python3 /var/home/kevin/distrobox/dev/GIT/agy-mcp/agy_mcp.py check
   ```
   Each line of the output must show `ok`.
2. Connect agy-mcp to your agents with the commands in the two sections below.
3. Restart each agent after you connect it.

### Claude Code

Run these two commands in a terminal. The first command connects the server. The second command installs the agy-reviewer subagent.

```bash
claude mcp add agy --scope user -- python3 /var/home/kevin/distrobox/dev/GIT/agy-mcp/agy_mcp.py serve
```

```bash
mkdir -p ~/.claude/agents && cp /var/home/kevin/distrobox/dev/GIT/agy-mcp/integrations/claude-code/agy-reviewer.md ~/.claude/agents/
```

### OpenCode

Run these two commands in a terminal. The first command makes the OpenCode configuration file. The second command installs the agy-reviewer subagent.

If `~/.config/opencode/opencode.jsonc` already exists, do not run the first command. The command replaces the file. Instead, copy the content of [integrations/opencode/opencode.jsonc](integrations/opencode/opencode.jsonc) into your file by hand.

```bash
sed "s#/ABS/PATH#/var/home/kevin/distrobox/dev/GIT/agy-mcp#" /var/home/kevin/distrobox/dev/GIT/agy-mcp/integrations/opencode/opencode.jsonc > ~/.config/opencode/opencode.jsonc
```

```bash
mkdir -p ~/.config/opencode/agents && cp /var/home/kevin/distrobox/dev/GIT/agy-mcp/integrations/opencode/agy-reviewer.md ~/.config/opencode/agents/
```

## Set up agy-mcp on a new computer

agy-mcp works only on Linux, because bwrap (the sandbox program) is a Linux program. agy-mcp does not work on macOS or Windows.

Do these steps in order:

1. Install `python3` (version 3.9 or later), `git`, and `bwrap`. On Fedora, bwrap is usually installed already. On Debian or Ubuntu, run `sudo apt install bubblewrap python3 git`.
2. Install agy with the installer from the Antigravity documentation.
3. Run `agy` one time in a terminal and sign in. agy keeps the login in `~/.gemini`, and agy-mcp uses it from there.
4. Copy the agy-mcp folder to the new computer. You can use `scp`, `rsync`, or a USB drive.
5. Run `python3 /path/to/agy-mcp/agy_mcp.py check`. Make sure that each line shows `ok`.
6. Connect your agents. Use the commands from the previous section, but with the new path.

If the line "bwrap starts" fails, the system blocks the sandbox. Some Linux distributions block user namespaces, and bwrap needs them. A user namespace is a Linux feature that lets a normal user make a closed area. In this condition, agy-mcp does not start agy at all.

If you use distrobox, do all of these steps in the same distrobox container. Then agy, agy-mcp, and your agent use the same home folder and the same agy login.

## Connect a different coding agent

Each agent that supports MCP can use agy-mcp. Give the agent these three facts:

- The command: `python3 /path/to/agy-mcp/agy_mcp.py serve`
- The connection type: standard input and output. Most agents call this type "stdio" or "local".
- The time limit for one tool call: 10 minutes or more, because agy can be slow.

For Codex, [README.md](README.md) shows the configuration block. After you add the server, restart the agent. Then ask the agent "Which agy models can I use?". If the agent shows the model list, the connection works.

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
- Terms: agy-mcp uses the official `agy` program in a way that the Antigravity terms permit. It never reads your login. Do not share your agy login with other people.
- Changes: agy-mcp blocks all writes by agy. If agy suggests a change, your main agent or you must make the change.

## Problems and solutions

| Problem | Solution |
| --- | --- |
| The message "agy not found" | Run `agy` one time in a terminal. Make sure that `~/.local/bin/agy` exists. |
| The message "authentication required" | Run `agy` in a terminal and sign in again. |
| The message "agy returned no answer", with a notice about a permission | agy tried a command that is not on the read-only allow-list. Ask again in different words, or add the command to `ALLOWED_COMMANDS` in `agy_mcp.py`. |
| You are not sure that the sandbox still works after an agy update | Run the `check` command from step 1 of the setup again. |

agy-mcp writes one log line for each call to `~/.local/state/agy-mcp/calls.jsonl`. The log does not contain the text of your prompts.
