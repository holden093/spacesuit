"""agy_sandbox: the bubblewrap sandbox that agy-mcp runs agy in.

It hides every home folder, shows the project read-only, lets the program write only to
its own state folders, clears the environment, filters D-Bus, and has its own PID, IPC
and UTS namespaces. It knows nothing about agy: agy_mcp.Config extends SandboxConfig.
"""
from __future__ import annotations

import atexit
import collections
import contextlib
import fnmatch
import os
import select
import shutil
import signal
import subprocess
import tempfile
import threading
from pathlib import Path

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

DBUS_MODES = ("filter", "keyring", "open", "off")

# Only these environment variables reach agy (plus LC_* and AGY_MCP_PASS_ENV).
ENV_KEEP = ["PATH", "HOME", "USER", "LOGNAME", "LANG", "LANGUAGE", "TERM", "TZ",
            "http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
            "SSL_CERT_FILE", "SSL_CERT_DIR"]
# Git settings forced for every git command in the sandbox: a repository cannot use
# core.fsmonitor to run a program when git reads the working tree.
GIT_SAFE_CONFIG = [("core.fsmonitor", "false"), ("core.hooksPath", "/dev/null")]

class AgyError(Exception):
    """An error worth showing to the calling agent as-is."""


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


# --------------------------------------------------------------------------- run in the sandbox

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
            fd, path = tempfile.mkstemp(prefix="agy-mcp-empty-")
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


# The keyring calls that agy makes to read its login, as seen with AGY_MCP_DBUS_LOG
# (agy 1.5.30): open a session, unlock, search the "login" collection, read an item,
# close the session. Only these pass the filter: no writes or deletes, no bulk
# Service.GetSecrets, and no other collection. The filter cannot see call arguments,
# so inside the "login" collection agy can still read any item.
SECRETS = "org.freedesktop.secrets"
_S = "/org/freedesktop/secrets"
DBUS_CALLS = [
    f"org.freedesktop.DBus.Peer.Ping@{_S}",
    f"org.freedesktop.DBus.Properties.Get@{_S}",
    f"org.freedesktop.Secret.Service.OpenSession@{_S}",
    f"org.freedesktop.Secret.Service.Unlock@{_S}",
    f"org.freedesktop.Secret.Session.Close@{_S}/session/*",
    f"org.freedesktop.Secret.Collection.SearchItems@{_S}/collection/login",
    f"org.freedesktop.Secret.Item.GetSecret@{_S}/collection/login/*",
]


def dbus_rules(mode: str) -> list[str]:
    """xdg-dbus-proxy rules. "filter": only DBUS_CALLS. "keyring": all of the Secret Service."""
    if mode == "keyring":
        return [f"--talk={SECRETS}"]
    return [f"--call={SECRETS}={rule}" for rule in DBUS_CALLS]


@contextlib.contextmanager
def dbus_filter(cfg: SandboxConfig):
    """Yield the socket to show as the session bus in the sandbox, or None.

    With xdg-dbus-proxy (the filter that Flatpak uses), agy reaches only the keyring.
    Without it, agy reaches the whole session bus, and check() warns about it."""
    if not cfg.dbus:
        yield None
        return
    if cfg.dbus_mode not in ("filter", "keyring"):
        yield cfg.dbus
        return
    tmp = Path(tempfile.mkdtemp(prefix="agy-mcp-bus-"))
    ready_r = ready_w = -1
    proxy = None
    try:
        sock = tmp / "bus"
        ready_r, ready_w = os.pipe()
        with open(cfg.dbus_log, "a") if cfg.dbus_log else open(os.devnull, "w") as log:
            proxy = subprocess.Popen(
                [cfg.dbus_proxy, f"--fd={ready_w}", f"unix:path={cfg.dbus}", str(sock), "--filter",
                 *dbus_rules(cfg.dbus_mode), *(["--log"] if cfg.dbus_log else [])],
                pass_fds=(ready_w,), stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, start_new_session=True)
        os.close(ready_w)
        ready_w = -1
        ok, _, _ = select.select([ready_r], [], [], 10)
        if not ok or not os.read(ready_r, 1):
            raise AgyError("xdg-dbus-proxy did not start. Set AGY_MCP_DBUS=open to run without "
                           "the filter, or AGY_MCP_DBUS=off to give agy no D-Bus access.")
        yield sock
    except OSError as e:
        raise AgyError(f"could not start the D-Bus filter: {e}") from e
    finally:
        for fd in (ready_w, ready_r):
            if fd >= 0:
                os.close(fd)  # the proxy stops when the read end closes
        if proxy is not None:
            try:
                proxy.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proxy.kill()
                proxy.wait()
        shutil.rmtree(tmp, ignore_errors=True)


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


# --------------------------------------------------------------------------- project folder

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


# --------------------------------------------------------------------------- self-check

def probe(sb: SandboxConfig, cwd: Path, label: str, script: str, *args: str,
          want_ok: bool = True, project_hidden=()) -> tuple:
    """Run a shell script in the sandbox. ok is True when its success matches want_ok."""
    try:
        rc, out, err = run_sandboxed(sb, ["sh", "-c", script, "probe", *args], cwd, 30,
                                     project_hidden=project_hidden)
    except AgyError as e:
        return (False, label, str(e))
    return ((rc == 0) == want_ok, label, (out + err).strip()[:200])


def check_sandbox(cfg: SandboxConfig, cwd: Path) -> list[tuple]:
    """Prove on this machine that the sandbox hides and blocks what it should.
    Returns (ok, label, detail) rows: ok is True, False, None (skipped) or "warn"."""
    results: list[tuple[bool | str | None, str, str]] = []

    def probe_(label: str, script: str, *args: str, want_ok: bool = True) -> None:
        results.append(probe(cfg, cwd, label, script, *args, want_ok=want_ok))

    name = ".agy-mcp-write-probe"
    write = 'echo x > "$1"'
    probe_("bwrap starts", "true")
    probe_(f"cannot write in the project ({cwd})", write, str(cwd / name), want_ok=False)
    if (cwd / name).exists():
        (cwd / name).unlink()

    shown = [*cfg.exposed(), *cfg.state_readonly, *cfg.writable, cwd, *([cfg.dbus] if cfg.dbus else [])]

    def private_entry(folder: Path, depth: int = 0) -> Path | None:
        """A real entry of folder that agy must not see. Goes down into folders that hold
        something we show, so /run/user/1000 gives for example /run/user/1000/pipewire-0."""
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            return None  # not readable by this user anyway
        for e in names:
            q = folder / e
            holds = [x for x in shown if x == q or q in x.parents]
            if not holds:
                return q
            if depth < 4 and q.is_dir() and q not in holds:
                found = private_entry(q, depth + 1)
                if found:
                    return found
        return None

    for root in cfg.masked_roots():
        entry = private_entry(root)
        if entry is not None:
            probe_(f"hidden: {entry}", '[ ! -e "$1" ]', str(entry))
    home = Path.home().resolve()
    probe_(f"writes to the home folder do not reach the disk ({home})", write, str(home / name))
    if (home / name).exists():
        results.append((False, "writes to the home folder do not reach the disk", "the probe file is on disk"))
        (home / name).unlink()

    for w in cfg.writable:
        if w.is_dir():
            probe_(f"can write agy state ({w})", 'echo x > "$1/' + name + '" && rm "$1/' + name + '"', str(w))
    for r in [*cfg.state_readonly, *cfg.protected]:
        if r.is_dir():
            probe_(f"agy cannot change {r}", write, str(r / name), want_ok=False)
            if (r / name).exists():
                (r / name).unlink()
        elif r.is_file():
            probe_(f"agy cannot change {r}", ': >> "$1"', str(r), want_ok=False)
        elif any(w in r.parents for w in cfg.writable):
            # A path that does not exist cannot be mounted read-only, so agy could create it.
            results.append(("warn", f"{r} does not exist yet, so agy can create it", ""))
    for h in cfg.hidden:
        try:
            if h.is_dir() and any(h.iterdir()):
                probe_(f"hidden: {h}", '[ -z "$(ls -A "$1")" ]', str(h))
            elif h.is_file() and h.stat().st_size > 0:
                probe_(f"hidden: {h}", '[ ! -s "$1" ]', str(h))
        except OSError:
            pass  # not readable by this user (for example a root-only socket folder), so not by agy

    os.environ["AGY_MCP_ENV_PROBE"] = "visible"
    try:
        probe_("environment variables are not passed on", '[ -z "${AGY_MCP_ENV_PROBE:-}" ]')
    finally:
        del os.environ["AGY_MCP_ENV_PROBE"]
    probe_("other processes are not visible", '[ "$(ls /proc | grep -c "^[0-9][0-9]*$")" -lt 10 ]')
    ping = ('dbus-send --session --print-reply --dest="$1" "$2" org.freedesktop.DBus.Peer.Ping'
            ' >/dev/null 2>&1')
    if cfg.dbus and cfg.dbus_mode in ("filter", "keyring"):
        if shutil.which("dbus-send"):
            probe_("D-Bus filter: the keyring can be reached", ping,
                  "org.freedesktop.secrets", "/org/freedesktop/secrets")
            probe_("D-Bus filter: systemd cannot be reached (no programs outside the sandbox)",
                  ping, "org.freedesktop.systemd1", "/org/freedesktop/systemd1", want_ok=False)
            if cfg.dbus_mode == "filter":
                # Lock with an empty list changes nothing, even if the filter lets it through.
                probe_("D-Bus filter: other keyring calls are blocked (for example Lock)",
                      'dbus-send --session --print-reply --dest=org.freedesktop.secrets '
                      '/org/freedesktop/secrets org.freedesktop.Secret.Service.Lock array:objpath: '
                      '>/dev/null 2>&1', want_ok=False)
        else:
            results.append((None, "D-Bus filter", "dbus-send is not installed, so it is not tested"))
        if cfg.dbus_mode == "keyring":
            results.append(("warn", "AGY_MCP_DBUS=keyring: agy can use all of the keyring",
                            "agy can read, change and delete any secret in an unlocked collection. "
                            "Use the default AGY_MCP_DBUS=filter if agy works with it."))
    elif cfg.dbus:
        results.append(("warn", f"D-Bus session bus is reachable, without a filter ({cfg.dbus})",
                         "agy needs it to read its login from the keyring. Through the bus, a "
                         "program can also ask the desktop to start programs outside the sandbox. "
                         "Install xdg-dbus-proxy to filter it."))
    hidden, truncated = find_project_hidden(cfg, cwd)
    if hidden:
        first = hidden[0]
        label = (f"secret files in the project are hidden ({len(hidden)}, for example "
                 f"{first.relative_to(cwd)})")
        test = '[ -z "$(ls -A "$1")" ]' if first.is_dir() else '[ ! -s "$1" ]'
        results.append(probe(cfg, cwd, label, test, str(first), project_hidden=hidden))
    if truncated:
        results.append(("warn", "the search for secret files in the project stopped at a limit",
                        "The project is very large or very deep, so some secret files deep in it "
                        "may be visible to agy."))
    return results
