"""The project folder: which folders spacesuit accepts, and which secret files in a
project it hides from agy."""
from __future__ import annotations

import collections
import fnmatch
import os
from pathlib import Path

from .errors import AgyError

# Secret files inside the project folder: hidden before each agy run (AGY_MCP_PROJECT_HIDE).
DEFAULT_PROJECT_HIDE = [".env", ".env.*", ".envrc", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks",
                        "*.keystore", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".netrc",
                        ".npmrc", ".pypirc", ".git-credentials", "credentials.json"]


# Folders where agy finds workspace hooks, plugins and MCP servers. A hook runs a command
# when agy starts, so an untrusted repository could run code in the sandbox through it.
# Hidden unless AGY_MCP_WORKSPACE_AGENTS=1.
AGENT_DIRS = [".agents", ".agent", "_agents", "_agent"]


# ...except these, which are examples or public keys (AGY_MCP_PROJECT_KEEP).
DEFAULT_PROJECT_KEEP = [".env.example", ".env.sample", ".env.template", ".env.dist", "*.pub"]


# Folders that the search does not enter: large, generated, or git's own.
PROJECT_PRUNE = {".git", "node_modules", ".venv", "venv", "__pycache__", "target", "build", "dist",
                 "vendor", ".next", ".nuxt", ".tox", ".mypy_cache", ".pytest_cache", ".cache"}


PROJECT_MAX_DEPTH = 6


PROJECT_MAX_ENTRIES = 20_000


PROJECT_MAX_HIDDEN = 200


def resolve_cwd(cfg: SandboxConfig, cwd: str | None) -> Path:
    p = Path(os.path.realpath(os.path.expanduser(cwd) if cwd else os.getcwd()))
    if not p.is_dir():
        raise AgyError(f"cwd is not a directory: {p}")
    check_workspace(cfg, p)
    return p


def check_workspace(cfg: SandboxConfig, p: Path) -> None:
    """Refuse a project folder that would undo the sandbox when it is mounted."""
    def related(a: Path, b: Path) -> bool:
        return a == b or a in b.parents or b in a.parents
    if p == Path("/"):
        raise AgyError("cwd cannot be the root folder. Use a project folder.")
    for r in cfg.masked_roots():
        if p == r or p in r.parents:
            raise AgyError(f"cwd {p} is or contains the home folder {r}. Use a project folder.")
    for q in [*cfg.state_readonly, *cfg.writable, *cfg.protected]:
        if related(p, q):
            raise AgyError(f"cwd {p} overlaps agy's own folder {q}. Use a project folder.")
    for h in cfg.hidden:
        if p == h or p in h.parents or h in p.parents:
            raise AgyError(f"cwd {p} overlaps the hidden path {h}. Use a project folder.")


def find_project_hidden(cfg: SandboxConfig, cwd: Path) -> tuple[list[Path], bool]:
    """Secret files and folders in the project, to hide from agy.

    A breadth-first search, sorted in each folder, so the result is the same on each run
    and files near the top are found first. It does not enter PROJECT_PRUNE folders or
    follow symlinked folders. Returns (paths, truncated): truncated is True when a limit
    stopped the search, so some deep files may be visible."""
    if not cfg.project_hide:
        return [], False

    def matches(name: str, patterns: list[str]) -> bool:
        return any(fnmatch.fnmatchcase(name, pat) for pat in patterns)

    found: dict[Path, None] = {}   # ordered, and no duplicates
    truncated = False
    seen = 0
    queue = collections.deque([(cwd, 0)])
    while queue:
        folder, depth = queue.popleft()
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            seen += 1
            if seen > PROJECT_MAX_ENTRIES:
                return _outermost(found), True
            path = Path(e.path)
            try:
                if matches(e.name, cfg.project_hide) and not matches(e.name, cfg.project_keep):
                    if e.is_symlink():
                        # A link to a file or folder in the project: hide what it points to.
                        # A link to a place outside the project: the rules for that place apply.
                        target = path.resolve()
                        if cwd in target.parents and (target.is_file() or target.is_dir()):
                            found[target] = None
                    elif e.is_dir(follow_symlinks=False) or e.is_file(follow_symlinks=False):
                        found[path] = None  # FIFOs, sockets and devices stay as they are
                    if len(found) >= PROJECT_MAX_HIDDEN:
                        return _outermost(found), True
                    continue  # never search inside a hidden folder
                if e.is_dir(follow_symlinks=False) and e.name not in PROJECT_PRUNE:
                    if depth + 1 >= PROJECT_MAX_DEPTH:
                        truncated = True  # skip only this deep branch
                    else:
                        queue.append((path, depth + 1))
            except (OSError, RuntimeError):
                # A symlink loop (RuntimeError on Python 3.11 and 3.12, OSError later), or an
                # entry that disappeared.
                continue
    return _outermost(found), truncated


def _outermost(found) -> list[Path]:
    """Drop paths inside another hidden folder: that folder is empty already, and a mount
    inside it would show the name of the hidden file."""
    paths = list(found)
    return [p for p in paths if not any(q in p.parents for q in paths)]
