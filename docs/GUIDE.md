# Tips for everyday use

This guide adds tips to [README.md](../README.md). Read the README first: it explains the install, the tools, the safety, and the settings.

## How to picture spacesuit

Think of agy as an advisor behind a glass wall. The advisor can see the files of your project and can give advice. The advisor cannot touch the files, and cannot see your other folders, for example your SSH keys or your other projects. The glass wall is the sandbox. We tested the wall: we told agy to change files, and each attempt failed.

With `agy_implement`, the advisor gets a copy of your project on its side of the wall. The advisor changes the copy, and passes the changes back as a patch (a file that lists the changed lines). Your agent or you decide if the patch goes into the real project.

## Good requests

- "Use the agy-reviewer subagent to review my uncommitted changes."
- "Ask agy (model gemini-4-neon-high) to review `src/auth/` for security problems."
- "Ask agy for a plan to split `server.py` into modules. Do not change anything yet."
- "Ask agy a follow-up question in the same conversation: what about error handling?"
- "Have agy implement input validation in `api.py`. Review the patch. If it has problems, send them back to agy in the same work."

Use the agy-reviewer subagent to keep long reviews out of your main conversation. The installer adds no subagent to Codex, so in Codex, ask the main agent.

A follow-up works because each answer of agy has a conversation ID. Your agent gives that ID to the next call, and agy then remembers the earlier questions. For `agy_implement`, the work ID does the same: agy continues in the same scratch copy.

## Long tasks

Some agents stop a tool call after a time limit. A background job avoids this limit for a large review or an implementation. If your agent shows progress, you also see each step of agy, for example "read_file app.py".

## Pick a model

Put the model name in your request, for example "...with gemini-4-carbon-medium". The model names change over time. To see the current list and your remaining quota, ask "Which agy models can I use?".

| Model | When to use it |
| --- | --- |
| `gemini-4-carbon-low`, `gemini-4-carbon-medium` | Quick reviews. These models are fast and use little quota. |
| `gemini-4-neon-high`, `gemini-4-hydrogen-high` | Careful reviews and implementations. These models are slower and more thorough. |
| `claude-opus-5-5-*`, `claude-sonnet-5-5-*` | Claude models through Antigravity. These models use a separate quota. |

To give each tool its own default model, set `AGY_MCP_TOOL_MODELS` (see the Configuration part of the README).

In OpenCode, put the agy model name in your request. Do not set the model option of the subagent. That option accepts only OpenCode models.
