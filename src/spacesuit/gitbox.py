"""The git sandbox: a smaller sandbox than agy's for the git commands of spacesuit.
No network, no D-Bus, no agy state, and no user or system git config."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .errors import AgyError
from .sandbox import GIT_SAFE_CONFIG, empty_file

# git settings for every git command that spacesuit runs itself: no system or user config,
# no program that a repository can name, no prompts, no lock files in a read-only repo.
GIT_SANDBOX_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_ATTR_NOSYSTEM": "1",
    "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat",
    "GIT_AUTHOR_NAME": "spacesuit", "GIT_AUTHOR_EMAIL": "spacesuit@localhost",
    "GIT_COMMITTER_NAME": "spacesuit", "GIT_COMMITTER_EMAIL": "spacesuit@localhost",
}


GIT_SANDBOX_CONFIG = [*GIT_SAFE_CONFIG, ("core.attributesFile", "/dev/null"),
                      ("diff.external", ""), ("commit.gpgSign", "false"), ("core.symlinks", "true")]


def git_argv(cfg: SandboxConfig, cwd: Path, cmd: list[str], readable=(), writable=()) -> list[str]:
    """Wrap a git command in a smaller sandbox than agy's: no network, no D-Bus, no agy
    state, and only the given folders visible (readable read-only, writable read-write)."""
    if not cfg.bwrap:
        raise AgyError("bwrap (bubblewrap) not found. Install it or set AGY_MCP_BWRAP.")
    a = [cfg.bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
         "--tmpfs", "/tmp", "--tmpfs", "/dev/shm",
         "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-net",
         "--die-with-parent", "--new-session"]
    for r in cfg.masked_roots():
        a += ["--tmpfs", str(r)]
    for q in sorted(readable, key=lambda q: len(Path(q).parts)):
        a += ["--ro-bind", str(q), str(q)]
    for q in sorted(writable, key=lambda q: len(Path(q).parts)):
        a += ["--bind", str(q), str(q)]
    for h in cfg.hidden:  # for folders outside the home roots, such as container sockets
        if h.is_dir():
            a += ["--tmpfs", str(h)]
        elif h.exists():
            a += ["--ro-bind", empty_file(), str(h)]
    return a + ["--chdir", str(cwd), "--", "git", *cmd]


def git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "TZ") or k.startswith("LC_")}
    env.update(GIT_SANDBOX_ENV, HOME="/tmp", GIT_CONFIG_COUNT=str(len(GIT_SANDBOX_CONFIG)))
    for n, (key, value) in enumerate(GIT_SANDBOX_CONFIG):
        env[f"GIT_CONFIG_KEY_{n}"] = key
        env[f"GIT_CONFIG_VALUE_{n}"] = value
    return env


def run_git(cfg: SandboxConfig, cwd: Path, cmd: list[str], *, readable=(), writable=(),
            input: bytes | None = None, timeout: int = 120, check: bool = True) -> bytes:
    """Run git in the git sandbox and return its stdout as bytes."""
    try:
        p = subprocess.run(git_argv(cfg, cwd, cmd, readable, writable), input=input,
                           capture_output=True, timeout=timeout, env=git_env(),
                           stdin=None if input is not None else subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise AgyError(f"git {cmd[0]} did not finish within {timeout}s")
    if check and p.returncode != 0:
        raise AgyError(f"git {' '.join(cmd[:2])} failed: "
                       f"{p.stderr.decode(errors='replace').strip()[-500:]}")
    return p.stdout
