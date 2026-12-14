"""The self-check of the sandbox: probes that prove what the sandbox hides and blocks."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from .errors import AgyError
from .gitbox import run_git
from .project import find_project_hidden
from .sandbox import run_sandboxed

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

    name = ".spacesuit-write-probe"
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
    # The git sandbox of agy_implement: git must see no user or system configuration.
    label = "git sandbox: no user or system git configuration"
    try:
        out = run_git(cfg, cwd, ["config", "--list", "--show-scope"], check=False).decode()
        scopes = {line.split("\t", 1)[0] for line in out.splitlines()}
        results.append((True, label, "") if not scopes & {"system", "global"} else
                       (False, label, f"git still reads: {', '.join(sorted(scopes))}"))
    except AgyError as e:
        results.append((False, label, str(e)))
    return results
