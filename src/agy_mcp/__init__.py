"""agy-mcp: a bridge from other coding agents to the Antigravity CLI (agy).

Every agy run happens in the bubblewrap sandbox (sandbox.py): agy sees only the
project (read-only) and its own state folders, and reaches D-Bus only for its keyring
login. agy also starts in plan mode, but the sandbox is what enforces read-only.
In write mode (agy_implement), agy changes only a scratch copy and runs no commands.

Needs python3 (3.11+), bwrap, xdg-dbus-proxy and agy. No Python packages.

Usage:
    agy_mcp.py serve                      # MCP server over stdio
    agy_mcp.py ask "question" [--model M]
    agy_mcp.py review src/a.py --diff main...HEAD [--focus "error handling"] [--no-structured]
    agy_mcp.py implement "task" [--base REF] [--continue WORK_ID]
    agy_mcp.py models
    agy_mcp.py check                      # verify the sandbox on this machine
    agy_mcp.py install [--pull]           # add agy-mcp to your coding agents

Configuration: optional AGY_MCP_* environment variables, listed in README.md."""

VERSION = "0.7.0"
