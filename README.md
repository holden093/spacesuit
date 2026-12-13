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

The first layer is the bwrap sandbox, and it is the real guarantee. All of the file system is read-only. agy can write only to its own folders (`~/.gemini`, `~/.config/antigravity`, `~/.cache/antigravity`) and to a private `/tmp`. The private `/tmp` disappears when agy stops. agy cannot see credential folders, for example `~/.ssh`, `~/.gnupg`, `~/.aws`, and `~/.config/gh`. The network stays on because agy needs it.

The second layer is plan mode and a command allow-list. agy always starts with `--mode plan`, and agy-mcp never uses `--dangerously-skip-permissions`. Each run also gets an allow-list of read-only commands through `--settings`. Examples are `git diff`, `git log`, `ls`, `cat`, `grep`, `rg`, and `find`. This allow-list applies to that run only.

In headless mode, agy cannot ask you for approval. As a result, agy refuses each command that is not on the allow-list. Then agy stops without an answer. The tool reports this as an error, with the notice from agy.

The third layer is the narrow tools. A caller can fill in only the fields of the three tools. A caller cannot give flags to agy. An agent can still try to start `agy` directly from its shell. To prevent this in Claude Code, add `"permissions": {"deny": ["Bash(agy:*)"]}` to the Claude Code configuration file (`settings.json`).

The command `python3 agy_mcp.py check` tests the first layer on your computer. It does these tests:

- It tries to write to the project and to your home folder. Both attempts must fail.
- It writes to the state folders of agy. These writes must succeed.
- It makes sure that the hidden folders show as empty.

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

1. Install the Antigravity command-line tool. The instructions are at https://antigravity.google/docs.
2. Run `agy` one time in a terminal and sign in.
3. Run `python3 agy_mcp.py check`. Make sure that each line shows `ok`.
4. Ask a test question: `python3 agy_mcp.py ask "Outline how this project is structured" --cwd ~/some/repo`
5. Connect agy-mcp to your coding agents with the instructions below. In each command, use the absolute path to `agy_mcp.py`.

The server works in the folder where the agent starts it. A tool call can set a different folder with the `cwd` field.

### Claude Code

Run this command to connect the server:

```bash
claude mcp add agy --scope user -- python3 /ABS/PATH/agy_mcp.py serve
```

A subagent is a helper agent with its own conversation. The agy-reviewer subagent keeps long reviews out of your main conversation. To install it, copy its file:

```bash
cp integrations/claude-code/agy-reviewer.md ~/.claude/agents/
```

An agy call can take some minutes. If Claude Code stops a call too early, set `MCP_TOOL_TIMEOUT=900000`. The unit of this value is milliseconds.

### Codex

Add this block to `~/.codex/config.toml`:

```toml
[mcp_servers.agy]
command = "python3"
args = ["/ABS/PATH/agy_mcp.py", "serve"]
tool_timeout_sec = 900
```

The `tool_timeout_sec` value gives each agy call 15 minutes. Restart Codex after you change the file.

### OpenCode

These instructions are for the V2 configuration format of OpenCode. Do these steps:

1. Merge [integrations/opencode/opencode.jsonc](integrations/opencode/opencode.jsonc) into `~/.config/opencode/opencode.jsonc`. For one project only, merge it into the `opencode.jsonc` file of that project.
2. To install the agy-reviewer subagent, run `mkdir -p ~/.config/opencode/agents && cp integrations/opencode/agy-reviewer.md ~/.config/opencode/agents/`.
3. Restart OpenCode.
4. Ask OpenCode: "Use the agy-reviewer subagent to review my current changes."

The OpenCode file does two things. It shows the tools directly (`codemode: false`) with the names `agy_agy_ask`, `agy_agy_review`, and `agy_agy_models`. It also prevents agents from running `agy` in the shell. As a result, agents can get to agy only through the sandbox.

## Configuration

All environment variables are optional.

| Variable | Default | Meaning |
| --- | --- | --- |
| `AGY_MCP_AGY` | `agy` on the PATH, or else `~/.local/bin/agy` | The path to agy. |
| `AGY_MCP_BWRAP` | `bwrap` on the PATH | The path to bwrap. |
| `AGY_MCP_WRITABLE` | The three agy folders | Folders where agy can write, separated by `:`. These folders hold the login and the conversations of agy. |
| `AGY_MCP_HIDE` | Credential folders | Paths that agy cannot see, separated by `:`. |
| `AGY_MCP_TIMEOUT` | `600` | The maximum number of seconds for one agy run. |
| `AGY_MCP_MODELS` | All models | The models that callers can use, separated by `,`. |
| `AGY_MCP_DEFAULT_MODEL` | The agy default | The model for a call that names no model. |
| `AGY_MCP_MAX_CONCURRENT` | `2` | The maximum number of agy runs at the same time. This limit protects your quota. |
| `AGY_MCP_LOG` | `~/.local/state/agy-mcp/calls.jsonl` | The call log. It holds metadata only, not prompts. |

## Maintenance

agy changes often. agy-mcp uses only the flags from the official agy documentation. From the JSON output of agy, it reads only `response`, `status`, `conversation_id`, and `error`. After each agy update, run `python3 agy_mcp.py check` and one `ask`.

If agy shows the warning `--mode plan has no effect while slash command expansion is disabled`, plan mode is off. In agy 1.5.30, plan mode is a slash command. Do not add `--disable-slash-commands` to agy-mcp.

agy cannot update itself inside the sandbox. Run `agy update` yourself.

If agy fails because it writes to a new folder, add that folder to `AGY_MCP_WRITABLE`. A new cache folder is one example.

## Tests

Run the tests with this command:

```bash
python3 -m unittest discover -s tests
```

The tests use `tests/fake_agy.py`. This program acts as agy and tries to write to the project and to your home folder. As a result, the tests run without agy and without an account.
