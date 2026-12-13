#!/usr/bin/env python3
"""Add agy-mcp to the coding agents on this computer: Claude Code, Codex and OpenCode.

The installer only adds. It never removes or replaces a server, a rule or a file:
- If an agent already has a server named "agy", that agent is left alone.
- Before it changes a file, the installer saves a backup next to it
  (<name>.bak-agy-mcp-<time>).
- If it cannot change a file safely (the file does not parse, or rewriting it
  would drop comments), it changes nothing and prints what to add by hand.

Usage:
    python3 install.py [--agents claude,codex,opencode] [--dry-run]
                       [--no-subagents] [--no-deny-rules] [--skip-check]
"""
from __future__ import annotations

import argparse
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


class Installer:
    def __init__(self, dry_run: bool, subagents: bool, deny_rules: bool) -> None:
        self.dry_run = dry_run
        self.subagents = subagents
        self.deny_rules = deny_rules
        self.stamp = time.strftime("%Y%m%d-%H%M%S")
        self.lines: list[tuple[str, str]] = []   # (status, message)

    # ----- reporting and safe file writes

    def note(self, status: str, message: str) -> None:
        if self.dry_run and status == "added":
            status = "would"
        self.lines.append((status, message))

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

    def copy_subagent(self, source: Path, target: Path, agent: str) -> None:
        if not self.subagents:
            return
        if target.exists():
            same = target.read_bytes() == source.read_bytes()
            self.note("skip", f"{agent}: subagent {target} already exists"
                      + ("" if same else " and differs from this version. It was left as it is."))
            return
        if not self.dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        self.note("added", f"{agent}: subagent {target}" + (" (dry run)" if self.dry_run else ""))

    # ----- Claude Code

    def claude(self) -> None:
        cli = shutil.which("claude")
        state = home() / ".claude.json"
        claude_dir = home() / ".claude"
        if not (cli or state.exists() or claude_dir.exists()):
            self.note("skip", "Claude Code: not found on this computer")
            return
        if cli:
            self.claude_with_cli(cli)
        else:
            self.claude_with_file(state)
        self.copy_subagent(HERE / "integrations/claude-code/agy-reviewer.md",
                           claude_dir / "agents/agy-reviewer.md", "Claude Code")
        if self.deny_rules:
            self.claude_deny_rule(claude_dir / "settings.json")

    def claude_with_cli(self, cli: str) -> None:
        get = subprocess.run([cli, "mcp", "get", NAME], capture_output=True, text=True)
        if get.returncode == 0:
            self.note("skip", f"Claude Code: a server named '{NAME}' already exists")
            return
        if self.dry_run:
            self.note("added", f"Claude Code: would run `claude mcp add {NAME} --scope user -- ...` (dry run)")
            return
        add = subprocess.run([cli, "mcp", "add", NAME, "--scope", "user", "--", *COMMAND],
                             capture_output=True, text=True)
        if add.returncode != 0:
            self.note("error", f"Claude Code: `claude mcp add` failed: {(add.stderr or add.stdout).strip()}")
        else:
            self.note("added", f"Claude Code: server '{NAME}' (user scope, with `claude mcp add`)")

    def claude_with_file(self, state: Path) -> None:
        # No `claude` command on PATH (for example, inside the desktop app): edit the user
        # configuration file directly, adding only the one key.
        data = load_json(state) if state.exists() else {}
        if data is None:
            self.note("error", f"Claude Code: {state} is not valid JSON. Nothing was changed.")
            return
        servers = data.setdefault("mcpServers", {})
        if not isinstance(servers, dict):
            self.note("error", f"Claude Code: 'mcpServers' in {state} is not an object. Nothing was changed.")
            return
        if NAME in servers:
            self.note("skip", f"Claude Code: a server named '{NAME}' already exists in {state}")
            return
        servers[NAME] = {"type": "stdio", "command": COMMAND[0], "args": COMMAND[1:], "env": {}}
        backup = self.write(state, json.dumps(data, indent=2) + "\n")
        self.note("added", f"Claude Code: server '{NAME}' in {state}{backup}")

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
        if re.search(r'(?m)^\s*\[\s*mcp_servers\s*\.\s*("agy"|agy)\s*\]', text):
            self.note("skip", f"Codex: a server named '{NAME}' already exists in {config}")
            return
        block = (f"[mcp_servers.{NAME}]\n"
                 f"command = {json.dumps(COMMAND[0])}\n"
                 f"args = [{', '.join(json.dumps(a) for a in COMMAND[1:])}]\n"
                 "tool_timeout_sec = 900\n")
        new_text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block
        if not toml_ok(text):
            self.note("error", f"Codex: {config} is not valid TOML. Nothing was changed. Add this by hand:\n{block}")
            return
        if not toml_ok(new_text):
            self.note("error", f"Codex: adding the server would make {config} invalid. Nothing was changed. "
                               f"Add this by hand:\n{block}")
            return
        backup = self.write(config, new_text)
        self.note("added", f"Codex: server '{NAME}' in {config}{backup}")

    # ----- OpenCode

    def opencode(self) -> None:
        cli = shutil.which("opencode") or (OPENCODE_CLI if os.access(OPENCODE_CLI, os.X_OK) else None)
        config_dir = Path(os.environ.get("XDG_CONFIG_HOME") or home() / ".config") / "opencode"
        if not (cli or config_dir.exists()):
            self.note("skip", "OpenCode: not found on this computer")
            return
        template_text = (HERE / "integrations/opencode/opencode.jsonc").read_text()
        template = json.loads(strip_jsonc(template_text.replace("/ABS/PATH", JSON_HERE))[0])
        server = template["mcp"]["servers"][NAME]
        rules = template["permissions"] if self.deny_rules else []

        existing = [p for p in (config_dir / "opencode.jsonc", config_dir / "opencode.json") if p.exists()]
        if len(existing) > 1:
            self.note("error", f"OpenCode: both {existing[0].name} and {existing[1].name} exist in "
                               f"{config_dir}. Nothing was changed. Add the 'agy' server by hand.")
        elif not existing:
            target = config_dir / "opencode.jsonc"
            text = template_text.replace("/ABS/PATH", JSON_HERE)
            if not self.deny_rules:
                text = json.dumps({k: v for k, v in template.items() if k != "permissions"}, indent=2) + "\n"
            backup = self.write(target, text)
            self.note("added", f"OpenCode: new configuration file {target}{backup}")
        else:
            self.opencode_merge(existing[0], server, rules)
        self.copy_subagent(HERE / "integrations/opencode/agy-reviewer.md",
                           config_dir / "agents/agy-reviewer.md", "OpenCode")

    def opencode_merge(self, path: Path, server: dict, rules: list) -> None:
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
        added = []
        if NAME not in servers:
            servers[NAME] = server
            added.append(f"server '{NAME}'")
        perms = data.get("permissions")
        if rules and perms is not None and not isinstance(perms, list):
            self.note("error", f"OpenCode: 'permissions' in {path} is not a list. The deny rules were not added.")
            rules = []
        missing = [r for r in rules if r not in (perms or [])]
        if missing:
            data.setdefault("permissions", []).extend(missing)
            added.append(f"{len(missing)} deny rule(s) for running agy from the shell")
        if not added:
            self.note("skip", f"OpenCode: '{NAME}' and its rules already exist in {path}")
            return
        if had_comments:
            part = {}
            if f"server '{NAME}'" in added:
                part["mcp"] = {"servers": {NAME: server}}
            if missing:
                part["permissions"] = missing
            snippet = json.dumps(part, indent=2)
            self.note("manual", f"OpenCode: {path} has comments, and a rewrite would remove them. "
                                f"Nothing was changed. Add this to the file by hand:\n{snippet}")
            return
        backup = self.write(path, json.dumps(data, indent=2) + "\n")
        self.note("added", f"OpenCode: {' and '.join(added)} in {path}{backup}")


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
    ap = argparse.ArgumentParser(description="Add agy-mcp to your coding agents. It only adds; it never removes.")
    ap.add_argument("--agents", default=",".join(AGENTS),
                    help="comma-separated: claude, codex, opencode (default: all that are installed)")
    ap.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    ap.add_argument("--no-subagents", action="store_true", help="do not install the agy-reviewer subagents")
    ap.add_argument("--no-deny-rules", action="store_true",
                    help="do not add the rules that stop agents from running agy from their shell")
    ap.add_argument("--skip-check", action="store_true", help="do not run the sandbox check first")
    a = ap.parse_args(argv)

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

    print("\nagy-mcp installer" + (" (dry run, nothing was changed)" if a.dry_run else "") + ":")
    for status, message in inst.lines:
        print(f"[{status:6}] {message}")
    if any(s == "added" for s, _ in inst.lines) and not a.dry_run:
        print("\nRestart your coding agents so that they load the new server.")
    return 1 if any(s == "error" for s, _ in inst.lines) else 0


if __name__ == "__main__":
    sys.exit(main())
