"""spacesuit (formerly agy-mcp): a bridge from other coding agents to the Antigravity CLI (agy).

Every agy run happens in the bubblewrap sandbox (sandbox.py): agy sees only the
project (read-only) and its own state folders, and reaches D-Bus only for its keyring
login. agy also starts in plan mode, but the sandbox is what enforces read-only.
In write mode (agy_implement), agy changes only a scratch copy and runs no commands.

Needs python3 (3.11+), bwrap, xdg-dbus-proxy and agy. No Python packages.

Usage (spacesuit-mcp after a package install, or python3 agy_mcp.py in a git checkout):
    spacesuit-mcp serve                      # MCP server over stdio
    spacesuit-mcp ask "question" [--model M]
    spacesuit-mcp review src/a.py --diff main...HEAD [--focus "error handling"] [--no-structured]
    spacesuit-mcp implement "task" [--base REF] [--continue WORK_ID]
    spacesuit-mcp models
    spacesuit-mcp check                      # verify the sandbox on this machine
    spacesuit-mcp install [--pull]           # add spacesuit to your coding agents

Configuration: optional AGY_MCP_* environment variables, listed in README.md."""

VERSION = "0.7.0"
