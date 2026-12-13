"""Tests for install.py in a fake home folder. Run: python3 -m unittest discover -s tests"""
import json
import os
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
        self.assertEqual(settings["permissions"]["deny"], ["Bash(agy:*)"])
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
        self.assertEqual(settings["permissions"]["deny"], ["Bash(rm:*)", "Bash(agy:*)"])
        codex = tomllib.loads(self.path(".codex/config.toml").read_text())
        self.assertEqual(codex["model"], "gpt")
        self.assertEqual(sorted(codex["mcp_servers"]), ["agy", "other"])
        oc = json.loads(self.path(".config/opencode/opencode.json").read_text())
        self.assertEqual(oc["default_agent"], "build")
        self.assertEqual(sorted(oc["mcp"]["servers"]), ["agy", "other"])
        self.assertEqual(oc["permissions"][0], {"action": "read", "resource": "*", "effect": "allow"})
        self.assertEqual(len(oc["permissions"]), 3)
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


if __name__ == "__main__":
    unittest.main()
