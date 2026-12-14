"""The bwrap sandbox that agy runs in: what it shows, hides and allows to write.

This part knows nothing about agy. It must never import the agy modules
(agy, config, review, implement, server, cli)."""
from __future__ import annotations

import atexit
import os
import shutil
import signal
import subprocess
import tempfile
import threading
from pathlib import Path

from .dbus import dbus_filter
from .errors import AgyError
from .project import AGENT_DIRS, DEFAULT_PROJECT_HIDE, DEFAULT_PROJECT_KEEP

# Every home folder and removable-media folder is hidden behind an empty tmpfs.
# agy then sees only what is listed below, plus the project folder.
DEFAULT_HOME_ROOTS = ["/home", "/var/home", "/root", "/mnt", "/media", "/run/media", "/run/user", "~"]


# agy's state: visible read-only as a whole, so agy reads its login and configuration...
DEFAULT_STATE_READONLY = ["~/.gemini"]


# ...and writable only where it keeps conversations, logs, caches and its login token.
DEFAULT_WRITABLE = ["~/.gemini/antigravity-cli", "~/.gemini/antigravity-unified-session",
                    "~/.config/antigravity", "~/.cache/antigravity"]


# Inside the writable folders, these hold settings and code that agy loads on its next run
# (also outside the sandbox). They stay read-only, so one run cannot change the next.
DEFAULT_PROTECTED = ["~/.gemini/antigravity-cli/settings.json", "~/.gemini/antigravity-cli/builtin",
                     "~/.gemini/antigravity-cli/bin", "~/.gemini/antigravity-cli/updater"]


# Hidden last, in case a home root above is removed from the list.
DEFAULT_HIDDEN = [
    "~/.ssh", "~/.gnupg", "~/.aws", "~/.azure", "~/.kube", "~/.docker",
    "~/.config/gh", "~/.config/gcloud", "~/.password-store",
    "~/.local/share/keyrings", "~/.netrc", "~/.git-credentials", "~/.pypirc", "~/.npmrc",
    "/run/docker.sock", "/var/run/docker.sock", "/run/podman",
]


DBUS_MODES = ("filter", "keyring", "open", "off")


# Only these environment variables reach agy (plus LC_* and AGY_MCP_PASS_ENV).
ENV_KEEP = ["PATH", "HOME", "USER", "LOGNAME", "LANG", "LANGUAGE", "TERM", "TZ",
            "http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
            "SSL_CERT_FILE", "SSL_CERT_DIR"]


# Git settings forced for every git command in the sandbox: a repository cannot use
# core.fsmonitor to run a program when git reads the working tree.
GIT_SAFE_CONFIG = [("core.fsmonitor", "false"), ("core.hooksPath", "/dev/null")]


def _patterns(name: str, default: list[str]) -> list[str]:
    """Comma-separated file name patterns. An empty value means none."""
    raw = os.environ.get(name)
    items = raw.split(",") if raw is not None else default
    return [x.strip() for x in items if x.strip()]


def _paths(name: str, default: list[str]) -> list[Path]:
    raw = os.environ.get(name)
    items = raw.split(":") if raw is not None else default
    return [Path(os.path.expanduser(p)).resolve() for p in items if p.strip()]


class SandboxConfig:
    """Where the sandbox shows, hides and allows writes. Read from AGY_MCP_* variables."""

    def __init__(self) -> None:
        env = os.environ.get
        self.bwrap = env("AGY_MCP_BWRAP") or shutil.which("bwrap")
        self.home_roots = _paths("AGY_MCP_HOME_ROOTS", DEFAULT_HOME_ROOTS)
        self.state_readonly = _paths("AGY_MCP_STATE_READONLY", DEFAULT_STATE_READONLY)
        self.writable = _paths("AGY_MCP_WRITABLE", DEFAULT_WRITABLE)
        self.protected = _paths("AGY_MCP_PROTECTED", DEFAULT_PROTECTED)
        self.hidden = _paths("AGY_MCP_HIDE", DEFAULT_HIDDEN)
        self.expose = _paths("AGY_MCP_EXPOSE", [])
        # agy keeps its login in the system keyring and reads it over the D-Bus session bus.
        runtime = env("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        bus = Path(runtime) / "bus"
        self.dbus_mode = env("AGY_MCP_DBUS", "filter")
        if self.dbus_mode not in DBUS_MODES:
            # Never fall back to the open bus on a typo.
            raise AgyError(f"AGY_MCP_DBUS={self.dbus_mode!r} is not known. Use one of: "
                           f"{', '.join(DBUS_MODES)}.")
        self.dbus = bus if self.dbus_mode != "off" and bus.exists() else None
        self.dbus_proxy = env("AGY_MCP_DBUS_PROXY") or shutil.which("xdg-dbus-proxy")
        # Debug aid: a file where the filter writes each D-Bus message that agy sends.
        self.dbus_log = env("AGY_MCP_DBUS_LOG") or None
        if self.dbus and self.dbus_mode in ("filter", "keyring") and not self.dbus_proxy:
            self.dbus_mode = "open"  # no filter program: check() warns about it
        self.project_hide = _patterns("AGY_MCP_PROJECT_HIDE", DEFAULT_PROJECT_HIDE)
        if os.environ.get("AGY_MCP_WORKSPACE_AGENTS") != "1":
            self.project_hide += AGENT_DIRS
        self.project_keep = _patterns("AGY_MCP_PROJECT_KEEP", DEFAULT_PROJECT_KEEP)
        self.pass_env = [v.strip() for v in env("AGY_MCP_PASS_ENV", "").split(",") if v.strip()]

    def masked_roots(self) -> list[Path]:
        """Existing home roots, symlinks resolved, without roots nested in other roots."""
        roots = sorted({p for p in self.home_roots if p.is_dir() and p != Path("/")}, key=lambda p: len(p.parts))
        out: list[Path] = []
        for r in roots:
            if not any(r == o or o in r.parents for o in out):
                out.append(r)
        return out

    def extra_expose(self) -> list[Path]:
        """More paths to show read-only. A subclass adds the program that it runs."""
        return []

    def exposed(self) -> list[Path]:
        """Paths shown read-only inside the masked roots: AGY_MCP_EXPOSE and extra_expose()."""
        return [*self.expose, *self.extra_expose()]

    def sandbox_env(self) -> dict:
        keep = set(ENV_KEEP) | set(self.pass_env)
        env = {k: v for k, v in os.environ.items() if k in keep or k.startswith("LC_")}
        if self.dbus:
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={self.dbus}"
            env["XDG_RUNTIME_DIR"] = str(self.dbus.parent)
        env["GIT_CONFIG_COUNT"] = str(len(GIT_SAFE_CONFIG))
        for n, (key, value) in enumerate(GIT_SAFE_CONFIG):
            env[f"GIT_CONFIG_KEY_{n}"] = key
            env[f"GIT_CONFIG_VALUE_{n}"] = value
        return env


_empty_file: str | None = None


_empty_lock = threading.Lock()


def empty_file() -> str:
    """A private, empty, read-only file to mount over a hidden file. /dev/null does not
    work for this: mounts in the sandbox are nodev, so opening it fails."""
    global _empty_file
    with _empty_lock:
        try:
            usable = _empty_file is not None and os.stat(_empty_file).st_size == 0
        except OSError:
            usable = False  # removed, for example by a /tmp cleaner
        if not usable:
            fd, path = tempfile.mkstemp(prefix="spacesuit-empty-")
            os.close(fd)
            os.chmod(path, 0o400)
            atexit.register(lambda: os.path.exists(path) and os.unlink(path))
            _empty_file = path
        return _empty_file


def sandbox_argv(cfg: SandboxConfig, cwd: Path, cmd: list[str], bus: Path | None = None,
                 project_hidden=()) -> list[str]:
    """Wrap cmd in bwrap. Mount order matters: later mounts cover earlier ones.

    1. The whole system read-only, with private /tmp, /dev/shm, /proc and PID namespace.
    2. Every home and media folder replaced by an empty tmpfs.
    3. Read-only: agy itself, agy's state folders, the project.
    4. Writable: agy's conversation, log and cache folders.
    5. Read-only again: agy's settings and code inside those writable folders.
    6. Hidden: credential paths and container sockets, so nothing above shows them.
    7. Hidden: secret files in the project (find_project_hidden), last.
    """
    if not cfg.bwrap:
        raise AgyError("bwrap (bubblewrap) not found. Install it or set AGY_MCP_BWRAP.")
    a = [cfg.bwrap,
         "--ro-bind", "/", "/",
         "--dev", "/dev",
         "--proc", "/proc",
         "--tmpfs", "/tmp",
         "--tmpfs", "/dev/shm",
         "--unshare-pid", "--unshare-ipc", "--unshare-uts",
         "--die-with-parent",
         "--new-session"]
    for p in cfg.masked_roots():
        a += ["--tmpfs", str(p)]
    def by_depth(paths):  # parents before children, so a child mount is not covered
        return sorted(paths, key=lambda p: len(p.parts))
    shown = [*cfg.exposed(), *cfg.state_readonly, cwd]
    for p in by_depth(shown):
        if p.exists():
            a += ["--ro-bind", str(p), str(p)]
    for p in by_depth(cfg.writable):
        if p.exists():
            a += ["--bind", str(p), str(p)]
    for p in by_depth(cfg.protected):
        if p.exists():
            a += ["--ro-bind", str(p), str(p)]
    if bus and cfg.dbus:
        # The filtered (or, without a filter, the real) session bus at its usual place.
        a += ["--ro-bind", str(bus), str(cfg.dbus)]
    roots = cfg.masked_roots()
    for p in cfg.hidden:
        inside = lambda q: q == p or q in p.parents
        if any(inside(r) for r in roots) and not any(inside(x) for x in [*shown, *cfg.writable]):
            continue  # already hidden by an empty home root; a mount would only show it exists
        if p.is_dir():
            a += ["--tmpfs", str(p)]
        elif p.exists():
            a += ["--ro-bind", empty_file(), str(p)]
    # Secret files in the project (find_project_hidden): a folder becomes empty, a file
    # becomes an empty file.
    for p in project_hidden:
        a += ["--tmpfs", str(p)] if p.is_dir() else ["--ro-bind", empty_file(), str(p)]
    return a + ["--chdir", str(cwd), "--", *cmd]


def run_sandboxed(cfg: SandboxConfig, cmd: list[str], cwd: Path, timeout: int,
                  on_start=None, project_hidden=()) -> tuple[int, str, str]:
    with dbus_filter(cfg) as bus:
        return _run_sandboxed(cfg, cmd, cwd, timeout, on_start, bus, project_hidden)


def _run_sandboxed(cfg, cmd, cwd, timeout, on_start, bus, project_hidden=()) -> tuple[int, str, str]:
    argv = sandbox_argv(cfg, cwd, cmd, bus, project_hidden)
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True,
                            env=cfg.sandbox_env())
    if on_start:
        on_start(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill(proc)
        proc.communicate()
        raise AgyError(f"agy did not finish within {timeout}s and was stopped.")
    return proc.returncode, out, err


def run_streaming(cfg: SandboxConfig, cmd: list[str], cwd: Path, timeout: int,
                  on_start=None, on_line=None, project_hidden=()) -> tuple[int, str, str]:
    """Like run_sandboxed, but hands each stdout line to on_line as it arrives."""
    with dbus_filter(cfg) as bus:
        return _run_streaming(cfg, cmd, cwd, timeout, on_start, on_line, bus, project_hidden)


def _run_streaming(cfg, cmd, cwd, timeout, on_start, on_line, bus,
                   project_hidden=()) -> tuple[int, str, str]:
    argv = sandbox_argv(cfg, cwd, cmd, bus, project_hidden)
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True,
                            env=cfg.sandbox_env())
    if on_start:
        on_start(proc)
    timed_out = threading.Event()

    def expire():
        timed_out.set()
        kill(proc)

    timer = threading.Timer(timeout, expire)
    timer.daemon = True
    timer.start()
    err_parts: list[str] = []
    err_reader = threading.Thread(target=lambda: err_parts.append(proc.stderr.read()), daemon=True)
    err_reader.start()
    out_lines = []
    try:
        for line in proc.stdout:
            out_lines.append(line)
            if on_line:
                try:
                    on_line(line)
                except Exception:  # a progress callback must never break the run
                    pass
        proc.wait()
    finally:
        timer.cancel()
        err_reader.join(timeout=5)
    if timed_out.is_set():
        raise AgyError(f"agy did not finish within {timeout}s and was stopped.")
    return proc.returncode, "".join(out_lines), "".join(err_parts)


def kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
