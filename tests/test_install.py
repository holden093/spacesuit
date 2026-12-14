"""Tests for install.py in a fake home folder. Run: python3 -m unittest discover -s tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "install.py"
SERVER_ARGS = [str(ROOT / "agy_mcp.py"), "serve"]


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve()
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin"}
        (self.home / ".claude").mkdir()
        (self.home / ".codex").mkdir()
        (self.home / ".config/opencode").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def install(self, *args):
        p = subprocess.run([sys.executable, str(INSTALL), "--skip-check", *args], env=self.env,
                           capture_output=True, text=True, timeout=60)
        return p

    def path(self, rel):
        return self.home / rel

    def snapshot(self):
        return {str(p.relative_to(self.home)): p.read_bytes()
                for p in self.home.rglob("*") if p.is_file()}

    def test_fresh_install_adds_everything(self):
        p = self.install()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        claude = json.loads(self.path(".claude.json").read_text())
        self.assertEqual(claude["mcpServers"]["agy"]["args"], SERVER_ARGS)
        settings = json.loads(self.path(".claude/settings.json").read_text())
        self.assertEqual(settings["permissions"]["deny"], ["Bash(agy:*)", "Bash(*/agy *)", "Bash(*/agy)"])
        self.assertTrue(self.path(".claude/agents/agy-reviewer.md").exists())
        codex = tomllib.loads(self.path(".codex/config.toml").read_text())
        self.assertEqual(codex["mcp_servers"]["agy"]["args"], SERVER_ARGS)
        oc = self.path(".config/opencode/opencode.jsonc").read_text()
        self.assertIn(str(ROOT / "agy_mcp.py"), oc)
        self.assertNotIn("/ABS/PATH", oc)
        self.assertTrue(self.path(".config/opencode/agents/agy-reviewer.md").exists())

    def test_existing_configuration_is_kept(self):
        self.path(".claude.json").write_text(json.dumps(
            {"numStartups": 7, "mcpServers": {"other": {"type": "stdio", "command": "x"}}}))
        self.path(".claude/settings.json").write_text(json.dumps(
            {"model": "opus", "permissions": {"deny": ["Bash(rm:*)"], "allow": ["Read"]}}))
        self.path(".codex/config.toml").write_text(
            'model = "gpt"\n\n[mcp_servers.other]\ncommand = "x"\nargs = []\n')
        self.path(".config/opencode/opencode.json").write_text(json.dumps(
            {"mcp": {"servers": {"other": {"type": "local", "command": ["x"]}}},
             "permissions": [{"action": "read", "resource": "*", "effect": "allow"}],
             "default_agent": "build"}))

        p = self.install()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

        claude = json.loads(self.path(".claude.json").read_text())
        self.assertEqual(claude["numStartups"], 7)
        self.assertEqual(sorted(claude["mcpServers"]), ["agy", "other"])
        settings = json.loads(self.path(".claude/settings.json").read_text())
        self.assertEqual(settings["model"], "opus")
        self.assertEqual(settings["permissions"]["allow"], ["Read"])
        self.assertEqual(settings["permissions"]["deny"],
                         ["Bash(rm:*)", "Bash(agy:*)", "Bash(*/agy *)", "Bash(*/agy)"])
        codex = tomllib.loads(self.path(".codex/config.toml").read_text())
        self.assertEqual(codex["model"], "gpt")
        self.assertEqual(sorted(codex["mcp_servers"]), ["agy", "other"])
        oc = json.loads(self.path(".config/opencode/opencode.json").read_text())
        self.assertEqual(oc["default_agent"], "build")
        self.assertEqual(sorted(oc["mcp"]["servers"]), ["agy", "other"])
        self.assertEqual(oc["permissions"][0], {"action": "read", "resource": "*", "effect": "allow"})
        self.assertEqual(len(oc["permissions"]), 5)
        # Every changed file got a backup with the original content.
        backups = list(self.home.rglob("*.bak-agy-mcp-*"))
        self.assertEqual(len(backups), 4, backups)
        self.assertFalse(self.path(".config/opencode/opencode.jsonc").exists())

    def test_second_run_changes_nothing(self):
        self.install()
        before = self.snapshot()
        p = self.install()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn("[added", p.stdout)

    def test_existing_agy_server_is_not_replaced(self):
        mine = {"type": "stdio", "command": "my-own-agy"}
        self.path(".claude.json").write_text(json.dumps({"mcpServers": {"agy": mine}}))
        self.install("--agents", "claude")
        claude = json.loads(self.path(".claude.json").read_text())
        self.assertEqual(claude["mcpServers"]["agy"], mine)

    def test_opencode_file_with_comments_is_not_rewritten(self):
        original = '// my notes\n{\n  "mcp": {"servers": {}},\n}\n'
        f = self.path(".config/opencode/opencode.jsonc")
        f.write_text(original)
        p = self.install("--agents", "opencode")
        self.assertEqual(f.read_text(), original)
        self.assertIn("[manual", p.stdout)
        self.assertIn('"agy"', p.stdout)

    def test_older_install_gets_only_the_new_deny_rules(self):
        self.path(".claude/settings.json").write_text(json.dumps({"permissions": {"deny": ["Bash(agy:*)"]}}))
        self.install("--agents", "claude")
        deny = json.loads(self.path(".claude/settings.json").read_text())["permissions"]["deny"]
        self.assertEqual(deny, ["Bash(agy:*)", "Bash(*/agy *)", "Bash(*/agy)"])

    def test_symlinked_configuration_stays_a_symlink(self):
        real = self.home / "dotfiles" / "claude.json"
        real.parent.mkdir()
        real.write_text(json.dumps({"numStartups": 1}))
        self.path(".claude.json").symlink_to(real)
        p = self.install("--agents", "claude")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(self.path(".claude.json").is_symlink())
        self.assertIn("agy", json.loads(real.read_text())["mcpServers"])

    def test_new_configuration_files_are_private(self):
        os.umask(0o022)
        self.install("--agents", "claude")
        mode = self.path(".claude.json").stat().st_mode & 0o777
        self.assertEqual(mode & 0o077, 0, oct(mode))
        self.assertEqual(list(self.home.rglob("*.agy-mcp-tmp")), [])

    # ----- updates

    def git_version(self, rev, rel):
        return subprocess.run(["git", "-C", str(ROOT), "show", f"{rev}:{rel}"], check=True,
                              capture_output=True, text=True).stdout

    def records(self):
        return json.loads(self.path(".local/state/agy-mcp/installed.json").read_text())["entries"]

    def test_older_release_is_updated_from_git_history(self):
        # Files exactly as the first release installed them, with no record yet.
        old_agent = self.git_version("b08c334", "integrations/claude-code/agy-reviewer.md")
        old_oc = self.git_version("b08c334", "integrations/opencode/opencode.jsonc").replace(
            "/ABS/PATH", str(ROOT))
        self.assertNotEqual(old_agent, (ROOT / "src/spacesuit/integrations/claude-code/agy-reviewer.md").read_text())
        agent = self.path(".claude/agents/agy-reviewer.md")
        agent.parent.mkdir()
        agent.write_text(old_agent)
        self.path(".config/opencode/opencode.jsonc").write_text(old_oc)
        p = self.install("--agents", "claude,opencode")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(agent.read_text(), (ROOT / "src/spacesuit/integrations/claude-code/agy-reviewer.md").read_text())
        oc = self.path(".config/opencode/opencode.jsonc").read_text()
        self.assertIn("// spacesuit for OpenCode", oc)        # the current template, comments kept
        self.assertIn('"resource": "*/agy",', oc)             # new rules in
        self.assertIn("[updated] Claude Code: subagent", p.stdout)
        self.assertIn("[updated] OpenCode: configuration file", p.stdout)
        self.assertEqual(len(list(self.home.rglob("*.bak-agy-mcp-*"))), 2)

    def test_recorded_entries_are_updated_when_the_repository_moves(self):
        self.install()
        # Act as if an earlier release, in another folder, wrote these entries.
        old = ["python3", "/old/place/agy_mcp.py", "serve"]
        claude = json.loads(self.path(".claude.json").read_text())
        claude["mcpServers"]["agy"]["args"] = old[1:]
        claude["mcpServers"]["other"] = {"command": "x"}
        self.path(".claude.json").write_text(json.dumps(claude))
        codex_old = '[mcp_servers.agy]\ncommand = "python3"\nargs = ["/old/place/agy_mcp.py", "serve"]\ntool_timeout_sec = 900\n'
        self.path(".codex/config.toml").write_text('model = "gpt"\n\n' + codex_old + '\n[mcp_servers.other]\ncommand = "x"\n')
        sys.path.insert(0, str(ROOT / "src"))
        from spacesuit import installer as install
        rec_file = self.path(".local/state/agy-mcp/installed.json")
        rec = json.loads(rec_file.read_text())
        rec["entries"]["claude.server"] = install.digest({"type": "stdio", "command": "python3", "args": old[1:]})
        rec["entries"]["codex.server"] = install.digest(codex_old)
        rec_file.write_text(json.dumps(rec))

        p = self.install("--agents", "claude,codex")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        claude = json.loads(self.path(".claude.json").read_text())
        self.assertEqual(claude["mcpServers"]["agy"]["args"], SERVER_ARGS)
        self.assertEqual(claude["mcpServers"]["other"], {"command": "x"})
        codex = tomllib.loads(self.path(".codex/config.toml").read_text())
        self.assertEqual(codex["mcp_servers"]["agy"]["args"], SERVER_ARGS)
        self.assertEqual(codex["mcp_servers"]["other"], {"command": "x"})
        self.assertEqual(codex["model"], "gpt")
        self.assertEqual(p.stdout.count("[updated]"), 2, p.stdout)

    def test_entries_changed_by_you_are_kept(self):
        self.install()
        agent = self.path(".claude/agents/agy-reviewer.md")
        agent.write_text(agent.read_text() + "\nMy own extra rule.\n")
        claude = json.loads(self.path(".claude.json").read_text())
        claude["mcpServers"]["agy"]["args"] = ["/my/fork/agy_mcp.py", "serve"]
        self.path(".claude.json").write_text(json.dumps(claude))
        before = self.snapshot()
        p = self.install("--agents", "claude")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(p.stdout.count("was changed by you"), 2, p.stdout)

    def test_pull_gets_the_new_version_first(self):
        # "upstream" has this working copy (commit A) and then one newer release (commit B).
        upstream = self.home / "upstream"
        shutil.copytree(ROOT, upstream, ignore=shutil.ignore_patterns("__pycache__"))
        git = lambda repo, *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t",
                                               "-c", "user.email=t@t", *a], check=True,
                                              capture_output=True, text=True).stdout.strip()
        git(upstream, "checkout", "-q", "-B", "release-test")  # CI checks out tags detached
        git(upstream, "add", "-A")
        git(upstream, "commit", "-q", "--allow-empty", "-m", "A")
        a_rev = git(upstream, "rev-parse", "HEAD")
        git(upstream, "commit", "-q", "--allow-empty", "-m", "B")
        clone = self.home / "clone"
        subprocess.run(["git", "clone", "-q", str(upstream), str(clone)], check=True)
        git(clone, "reset", "-q", "--hard", a_rev)
        p = subprocess.run([sys.executable, str(clone / "install.py"), "--pull", "--skip-check",
                            "--dry-run", "--agents", "claude"], env=self.env,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(git(clone, "rev-parse", "HEAD"), git(upstream, "rev-parse", "HEAD"))
        self.assertIn("installer (dry run", p.stdout)

    def test_dry_run_changes_nothing(self):
        before = self.snapshot()
        p = self.install("--dry-run")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("dry run", p.stdout)

    def test_uses_claude_cli_when_available(self):
        log = self.home / "claude-calls.txt"
        stub = self.bin / "claude"
        stub.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n[ "$2" = "get" ] && exit 1\nexit 0\n')
        stub.chmod(0o755)
        p = self.install("--agents", "claude")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        calls = log.read_text().splitlines()
        self.assertEqual(calls[0], "mcp get agy")
        self.assertEqual(calls[1], "mcp add agy --scope user -- python3 " + " ".join(SERVER_ARGS))
        self.assertFalse(self.path(".claude.json").exists())

    def test_missing_agents_are_skipped(self):
        for d in (".claude", ".codex", ".config/opencode"):
            os.rmdir(self.path(d))
        # OpenCode is left out: this machine may have its CLI in /opt, outside the fake home.
        p = self.install("--agents", "claude,codex")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.snapshot(), {})
        self.assertEqual(p.stdout.count("not found on this computer"), 2)



class HistoryTests(unittest.TestCase):
    def test_history_holds_the_current_version_of_each_integration_file(self):
        # A package install has no git history. history.json tells the installer which
        # files older releases wrote. If you change an integration file, add its new text
        # to history.json in the same commit (the old text is already there).
        base = ROOT / "src/spacesuit/integrations"
        history = json.loads((base / "history.json").read_text())
        files = [p for p in base.rglob("*") if p.is_file() and p.name != "history.json"]
        self.assertTrue(files)
        for p in files:
            rel = p.relative_to(base).as_posix()
            self.assertIn(p.read_text(), history.get(rel, []), f"history.json lacks the current {rel}")

if __name__ == "__main__":
    unittest.main()
