#!/usr/bin/env python3
"""Add agy-mcp to the coding agents on this computer, or update what it added before:
Claude Code, Codex and OpenCode.

The installer never removes your servers, rules or files:
- It replaces only entries and files that it wrote itself and that nobody changed since.
  It knows them by its record (~/.local/state/agy-mcp/installed.json) and by the git
  history of this repository. Anything that you changed is left as it is.
- Before it changes a file, the installer saves a backup next to it
  (<name>.bak-agy-mcp-<time>).
- If it cannot change a file safely (the file does not parse, or rewriting it
  would drop comments), it changes nothing and prints what to add by hand.

Usage:
    python3 install.py [--pull] [--agents claude,codex,opencode] [--dry-run]
                       [--no-subagents] [--no-deny-rules] [--skip-check]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
JSON_HERE = json.dumps(str(HERE))[1:-1]  # the path, escaped for a JSON string
SERVER = HERE / "agy_mcp.py"
NAME = "agy"
COMMAND = ["python3", str(SERVER), "serve"]
AGENTS = ["claude", "codex", "opencode"]
# Stop Claude Code from running agy itself, outside the sandbox: by name, and by a path
# such as ~/.local/bin/agy. These rules are a guard rail, not a wall: `env agy` or
# `sh -c agy` still get past them. The sandbox is the real protection.
CLAUDE_DENY = ["Bash(agy:*)", "Bash(*/agy *)", "Bash(*/agy)"]
OPENCODE_CLI = "/opt/OpenCode/resources/opencode-cli"


def home() -> Path:
    return Path(os.environ.get("HOME") or Path.home())


def record_path() -> Path:
    state = Path(os.environ.get("XDG_STATE_HOME") or home() / ".local/state")
    return state / "agy-mcp" / "installed.json"


def version() -> str:
    m = re.search(r'(?m)^VERSION = "([^"]+)"', SERVER.read_text())
    return m.group(1) if m else "unknown"


def digest(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


_shipped_cache: dict[str, list[str]] = {}


def shipped(rel: str) -> list[str]:
    """Every version of a file of this repository, from its git history, newest first.
    The installer uses them to recognize what an older release installed."""
    if rel not in _shipped_cache:
        texts = []
        try:
            revs = subprocess.run(["git", "-C", str(HERE), "log", "--format=%H", "--", rel],
                                  capture_output=True, text=True, timeout=30).stdout.split()
            for rev in revs:
                show = subprocess.run(["git", "-C", str(HERE), "show", f"{rev}:{rel}"],
                                      capture_output=True, text=True, timeout=30)
                if show.returncode == 0:
                    texts.append(show.stdout)
        except (OSError, subprocess.SubprocessError):
            pass  # no git, or not a clone: only the records of the installer count
        _shipped_cache[rel] = texts
    return _shipped_cache[rel]


def render_opencode(template_text: str) -> str:
    return template_text.replace("/ABS/PATH", JSON_HERE)


def claude_server_shape(entry) -> dict | None:
    """The part of a Claude Code server entry that the installer sets. `claude mcp add`
    and a direct edit store the entry a little differently; both have this part."""
    if not isinstance(entry, dict):
        return None
    return {"type": entry.get("type", "stdio"), "command": entry.get("command"),
            "args": entry.get("args", [])}


class Installer:
    """Adds agy-mcp to agents, and updates what it added before.

    The installer keeps a digest of each entry and file that it writes (record_path()).
    On a later run, an entry is one of these:
    - current: it is the same as this version. Nothing changes.
    - ours: it is what the installer wrote before (by the record, or by the git history
      of this repository). It is replaced with this version, after a backup.
    - theirs: somebody changed it. It is left as it is."""

    def __init__(self, dry_run: bool, subagents: bool, deny_rules: bool) -> None:
        self.dry_run = dry_run
        self.subagents = subagents
        self.deny_rules = deny_rules
        self.stamp = time.strftime("%Y%m%d-%H%M%S")
        self.lines: list[tuple[str, str]] = []   # (status, message)
        self.records: dict = {}
        if record_path().exists():
            try:
                data = json.loads(record_path().read_text())
                self.records = data.get("entries", {}) if isinstance(data, dict) else {}
            except ValueError:
                self.records = {}

    # ----- reporting, records and safe file writes

    def note(self, status: str, message: str) -> None:
        if self.dry_run and status in ("added", "updated"):
            status = "would"
        self.lines.append((status, message))

    def ownership(self, key: str, current, desired, legacy=()) -> str:
        d = digest(current)
        if d == digest(desired):
            return "current"
        if d == self.records.get(key) or d in {digest(x) for x in legacy}:
            return "ours"
        return "theirs"

    def record(self, key: str, value) -> None:
        if not self.dry_run:
            self.records[key] = digest(value)

    def save_records(self) -> None:
        if self.dry_run or not (self.records or record_path().exists()):
            return
        path = record_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": version(), "entries": self.records}, indent=2) + "\n")

    def changed_by_you(self, what: str) -> None:
        self.note("skip", f"{what} was changed by you, so it was left as it is. To get this "
                          "version, delete it (or its entry) and run the installer again.")

    def write(self, path: Path, text: str) -> str:
        """Write text to path atomically, after a backup. Returns a note about the backup."""
        if self.dry_run:
            return " (dry run: nothing written)"
        # A symlinked file (for example from a dotfiles repository) stays a symlink:
        # the new text goes into the file that the link points to.
        path = path.resolve() if path.is_symlink() else path
        path.parent.mkdir(parents=True, exist_ok=True)
        backup = ""
        if path.exists():
            bak = path.with_name(f"{path.name}.bak-agy-mcp-{self.stamp}")
            shutil.copy2(path, bak)
            backup = f" (backup: {bak})"
        # mkstemp makes the file readable only by you, so a configuration file with
        # tokens in it is never readable by others, not even for a moment.
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".agy-mcp-tmp")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(text)
            if path.exists():
                shutil.copymode(path, tmp)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return backup

    def subagent(self, rel: str, target: Path, agent: str, key: str) -> None:
        if not self.subagents:
            return
        desired = (HERE / rel).read_text()
        if not target.exists():
            backup = self.write(target, desired)
            self.record(key, desired)
            self.note("added", f"{agent}: subagent {target}{backup}")
            return
        current = target.read_text()
        state = self.ownership(key, current, desired, shipped(rel))
        if state == "current":
            self.record(key, desired)
            self.note("skip", f"{agent}: subagent {target} is up to date")
        elif state == "ours":
            backup = self.write(target, desired)
            self.record(key, desired)
            self.note("updated", f"{agent}: subagent {target}{backup}")
        else:
            self.changed_by_you(f"{agent}: subagent {target}")

    # ----- Claude Code

    def claude(self) -> None:
        cli = shutil.which("claude")
        state = home() / ".claude.json"
        claude_dir = home() / ".claude"
        if not (cli or state.exists() or claude_dir.exists()):
            self.note("skip", "Claude Code: not found on this computer")
            return
        self.claude_server(cli, state)
        self.subagent("integrations/claude-code/agy-reviewer.md",
                      claude_dir / "agents/agy-reviewer.md", "Claude Code", "claude.subagent")
        if self.deny_rules:
            self.claude_deny_rule(claude_dir / "settings.json")

    def claude_server(self, cli: str | None, state: Path) -> None:
        desired = {"type": "stdio", "command": COMMAND[0], "args": COMMAND[1:], "env": {}}
        data = load_json(state) if state.exists() else {}
        if data is None:
            self.note("error", f"Claude Code: {state} is not valid JSON. Nothing was changed.")
            return
        servers = data.get("mcpServers", {})
        if not isinstance(servers, dict):
            self.note("error", f"Claude Code: 'mcpServers' in {state} is not an object. Nothing was changed.")
            return
        current = servers.get(NAME)
        if current is None:
            if cli and subprocess.run([cli, "mcp", "get", NAME], capture_output=True).returncode == 0:
                self.note("skip", f"Claude Code: a server named '{NAME}' already exists (not in the "
                                  "user scope), so it was left as it is")
                return
            self.claude_set_server(cli, state, data, desired, "added")
            return
        how = self.ownership("claude.server", claude_server_shape(current), claude_server_shape(desired))
        if how == "current":
            self.record("claude.server", claude_server_shape(current))
            self.note("skip", f"Claude Code: server '{NAME}' is up to date")
        elif how == "ours":
            self.claude_set_server(cli, state, data, desired, "updated")
        else:
            self.changed_by_you(f"Claude Code: server '{NAME}' in {state}")

    def claude_set_server(self, cli, state: Path, data: dict, desired: dict, status: str) -> None:
        if cli:
            if self.dry_run:
                self.note(status, f"Claude Code: server '{NAME}' with `claude mcp` (dry run)")
                return
            if status == "updated":
                subprocess.run([cli, "mcp", "remove", NAME, "--scope", "user"], capture_output=True)
            add = subprocess.run([cli, "mcp", "add", NAME, "--scope", "user", "--", *COMMAND],
                                 capture_output=True, text=True)
            if add.returncode != 0:
                self.note("error", f"Claude Code: `claude mcp add` failed: {(add.stderr or add.stdout).strip()}")
                return
            self.record("claude.server", claude_server_shape(desired))
            self.note(status, f"Claude Code: server '{NAME}' (user scope, with `claude mcp`)")
            return
        # No `claude` command on PATH (for example, inside the desktop app): edit the user
        # configuration file directly, changing only the one key.
        data.setdefault("mcpServers", {})[NAME] = desired
        backup = self.write(state, json.dumps(data, indent=2) + "\n")
        self.record("claude.server", claude_server_shape(desired))
        self.note(status, f"Claude Code: server '{NAME}' in {state}{backup}")

    def claude_deny_rule(self, settings: Path) -> None:
        data = load_json(settings) if settings.exists() else {}
        if data is None:
            self.note("error", f"Claude Code: {settings} is not valid JSON. The deny rule was not added.")
            return
        perms = data.setdefault("permissions", {})
        deny = perms.setdefault("deny", []) if isinstance(perms, dict) else None
        if not isinstance(deny, list):
            self.note("error", f"Claude Code: 'permissions.deny' in {settings} is not a list. "
                               "The deny rule was not added.")
            return
        missing = [r for r in CLAUDE_DENY if r not in deny]
        if not missing:
            self.note("skip", f"Claude Code: deny rules for agy already exist")
            return
        deny.extend(missing)
        backup = self.write(settings, json.dumps(data, indent=2) + "\n")
        self.note("added", f"Claude Code: deny rules {', '.join(missing)} in {settings}{backup}")

    # ----- Codex

    def codex(self) -> None:
        codex_home = Path(os.environ.get("CODEX_HOME") or home() / ".codex")
        if not (shutil.which("codex") or codex_home.exists()):
            self.note("skip", "Codex: not found on this computer")
            return
        config = codex_home / "config.toml"
        text = config.read_text() if config.exists() else ""
        block = (f"[mcp_servers.{NAME}]\n"
                 f"command = {json.dumps(COMMAND[0])}\n"
                 f"args = [{', '.join(json.dumps(a) for a in COMMAND[1:])}]\n"
                 "tool_timeout_sec = 900\n")
        if not toml_ok(text):
            self.note("error", f"Codex: {config} is not valid TOML. Nothing was changed. Add this by hand:\n{block}")
            return
        # The block runs from its [mcp_servers.agy] header to the next header.
        m = re.search(r'(?ms)^[ \t]*\[\s*mcp_servers\s*\.\s*("agy"|agy)\s*\][^\n]*\n.*?(?=^[ \t]*\[|\Z)', text)
        if m:
            current = m.group(0).strip() + "\n"
            how = self.ownership("codex.server", current, block)
            if how == "current":
                self.record("codex.server", block)
                self.note("skip", f"Codex: server '{NAME}' is up to date")
                return
            if how == "theirs":
                self.changed_by_you(f"Codex: server '{NAME}' in {config}")
                return
            rest = text[m.end():]
            new_text = text[:m.start()] + block + ("\n" + rest.lstrip("\n") if rest.strip() else "")
            status = "updated"
        else:
            new_text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block
            status = "added"
        if not toml_ok(new_text):
            self.note("error", f"Codex: this change would make {config} invalid. Nothing was changed. "
                               f"Add this by hand:\n{block}")
            return
        backup = self.write(config, new_text)
        self.record("codex.server", block)
        self.note(status, f"Codex: server '{NAME}' in {config}{backup}")

    # ----- OpenCode

    def opencode(self) -> None:
        cli = shutil.which("opencode") or (OPENCODE_CLI if os.access(OPENCODE_CLI, os.X_OK) else None)
        config_dir = Path(os.environ.get("XDG_CONFIG_HOME") or home() / ".config") / "opencode"
        if not (cli or config_dir.exists()):
            self.note("skip", "OpenCode: not found on this computer")
            return
        rel = "integrations/opencode/opencode.jsonc"
        text = render_opencode((HERE / rel).read_text())
        template = json.loads(strip_jsonc(text)[0])
        if not self.deny_rules:
            template.pop("permissions", None)
            text = json.dumps(template, indent=2) + "\n"
        server = template["mcp"]["servers"][NAME]
        rules = template.get("permissions", [])
        old_files = [render_opencode(t) for t in shipped(rel)]

        existing = [p for p in (config_dir / "opencode.jsonc", config_dir / "opencode.json") if p.exists()]
        if len(existing) > 1:
            self.note("error", f"OpenCode: both {existing[0].name} and {existing[1].name} exist in "
                               f"{config_dir}. Nothing was changed. Add the 'agy' server by hand.")
        elif not existing:
            target = config_dir / "opencode.jsonc"
            backup = self.write(target, text)
            self.record("opencode.file", text)
            self.record("opencode.server", server)
            self.note("added", f"OpenCode: new configuration file {target}{backup}")
        else:
            path = existing[0]
            how = self.ownership("opencode.file", path.read_text(), text, old_files)
            if how == "current":
                self.record("opencode.file", text)
                self.note("skip", f"OpenCode: {path} is up to date")
            elif how == "ours":
                # The whole file is one that the installer made, unchanged: replace it with
                # this version of the template, comments included.
                backup = self.write(path, text)
                self.record("opencode.file", text)
                self.record("opencode.server", server)
                self.note("updated", f"OpenCode: configuration file {path}{backup}")
            else:
                old_servers = []
                for t in old_files:
                    try:
                        old_servers.append(json.loads(strip_jsonc(t)[0])["mcp"]["servers"][NAME])
                    except (ValueError, KeyError, TypeError):
                        pass
                self.opencode_merge(path, server, rules, old_servers)
        self.subagent("integrations/opencode/agy-reviewer.md",
                      config_dir / "agents/agy-reviewer.md", "OpenCode", "opencode.subagent")

    def opencode_merge(self, path: Path, server: dict, rules: list, old_servers: list) -> None:
        text = path.read_text()
        stripped, had_comments = strip_jsonc(text)
        try:
            data = json.loads(stripped)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            self.note("error", f"OpenCode: {path} does not parse. Nothing was changed.")
            return
        mcp = data.setdefault("mcp", {})
        servers = mcp.setdefault("servers", {}) if isinstance(mcp, dict) else None
        if not isinstance(servers, dict):
            self.note("error", f"OpenCode: 'mcp.servers' in {path} is not an object (an old V1 "
                               "configuration?). Nothing was changed.")
            return
        changes, status = [], "added"
        if NAME not in servers:
            servers[NAME] = server
            changes.append(f"server '{NAME}'")
        else:
            how = self.ownership("opencode.server", servers[NAME], server, old_servers)
            if how == "ours":
                servers[NAME] = server
                changes.append(f"server '{NAME}' (new version)")
                status = "updated"
            elif how == "theirs":
                self.changed_by_you(f"OpenCode: server '{NAME}' in {path}")
            else:
                self.record("opencode.server", server)
        perms = data.get("permissions")
        if rules and perms is not None and not isinstance(perms, list):
            self.note("error", f"OpenCode: 'permissions' in {path} is not a list. The deny rules were not added.")
            rules = []
        missing = [r for r in rules if r not in (perms or [])]
        if missing:
            data.setdefault("permissions", []).extend(missing)
            changes.append(f"{len(missing)} deny rule(s) for running agy from the shell")
        if not changes:
            self.note("skip", f"OpenCode: '{NAME}' and its rules in {path} are up to date")
            return
        if had_comments:
            part = {}
            if any(c.startswith("server") for c in changes):
                part["mcp"] = {"servers": {NAME: server}}
            if missing:
                part["permissions"] = missing
            self.note("manual", f"OpenCode: {path} has comments, and a rewrite would remove them. "
                                f"Nothing was changed. Add this to the file by hand:\n"
                                f"{json.dumps(part, indent=2)}")
            return
        backup = self.write(path, json.dumps(data, indent=2) + "\n")
        self.record("opencode.server", server)
        self.note(status, f"OpenCode: {' and '.join(changes)} in {path}{backup}")


# --------------------------------------------------------------------------- helpers

def load_json(path: Path):
    try:
        data = json.loads(path.read_text() or "{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def toml_ok(text: str) -> bool:
    try:
        import tomllib  # Python 3.11+
    except ImportError:
        return True     # cannot check on older Python; appending a block is still safe
    try:
        tomllib.loads(text)
        return True
    except tomllib.TOMLDecodeError:
        return False


def strip_jsonc(text: str) -> tuple[str, bool]:
    """Remove // and /* */ comments and trailing commas, outside strings.
    Returns the JSON text and whether any comment was found."""
    out, i, n, in_str, had_comments = [], 0, len(text), False, False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            in_str = c != '"'
            i += 1
        elif c == '"':
            in_str = True
            out.append(c)
            i += 1
        elif text.startswith("//", i):
            had_comments = True
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            had_comments = True
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    s = "".join(out)
    result, in_str, i = [], False, 0
    while i < len(s):
        c = s[i]
        if in_str:
            result.append(c)
            if c == "\\" and i + 1 < len(s):
                result.append(s[i + 1])
                i += 2
                continue
            in_str = c != '"'
        elif c == '"':
            in_str = True
            result.append(c)
        elif c == ",":
            rest = s[i + 1:].lstrip()
            if not rest.startswith(("}", "]")):
                result.append(c)
        else:
            result.append(c)
        i += 1
    return "".join(result), had_comments


def run_check() -> bool:
    sys.path.insert(0, str(HERE))
    import agy_mcp
    print("Checking the sandbox on this computer:")
    return agy_mcp.check(agy_mcp.Config(), HERE) == 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Add agy-mcp to your coding agents, or update what it "
                                             "added before. It never removes or changes your own entries.")
    ap.add_argument("--pull", action="store_true",
                    help="first get the newest version with `git pull --ff-only`, then install it")
    ap.add_argument("--agents", default=",".join(AGENTS),
                    help="comma-separated: claude, codex, opencode (default: all that are installed)")
    ap.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    ap.add_argument("--no-subagents", action="store_true", help="do not install the agy-reviewer subagents")
    ap.add_argument("--no-deny-rules", action="store_true",
                    help="do not add the rules that stop agents from running agy from their shell")
    ap.add_argument("--skip-check", action="store_true", help="do not run the sandbox check first")
    a = ap.parse_args(argv)

    if a.pull:
        before = version()
        pull = subprocess.run(["git", "-C", str(HERE), "pull", "--ff-only"], text=True)
        if pull.returncode != 0:
            print("error: `git pull --ff-only` failed, so nothing was installed. Fix it and "
                  "run the installer again.", file=sys.stderr)
            return 1
        print(f"agy-mcp {before} -> {version()}")
        # The installer itself may have changed: run the new one.
        rest = [x for x in (argv if argv is not None else sys.argv[1:]) if x != "--pull"]
        return subprocess.run([sys.executable, str(HERE / "install.py"), *rest]).returncode

    agents = [x.strip() for x in a.agents.split(",") if x.strip()]
    unknown = [x for x in agents if x not in AGENTS]
    if unknown:
        print(f"error: unknown agent(s): {', '.join(unknown)}. Use: {', '.join(AGENTS)}", file=sys.stderr)
        return 2
    if not a.skip_check and not run_check():
        print("\nThe sandbox check failed, so no agent was changed. Fix the failing line and "
              "run the installer again.", file=sys.stderr)
        return 1

    inst = Installer(a.dry_run, not a.no_subagents, not a.no_deny_rules)
    for agent in agents:
        getattr(inst, agent)()
    inst.save_records()

    print(f"\nagy-mcp {version()} installer" + (" (dry run, nothing was changed)" if a.dry_run else "") + ":")
    for status, message in inst.lines:
        print(f"[{status:6}] {message}")
    if any(s in ("added", "updated") for s, _ in inst.lines) and not a.dry_run:
        print("\nRestart your coding agents so that they load the changes.")
    return 1 if any(s == "error" for s, _ in inst.lines) else 0


if __name__ == "__main__":
    sys.exit(main())
