"""Tests for agy_mcp using a fake agy. Run: python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "agy_mcp.py"
FAKE = Path(__file__).resolve().parent / "fake_agy.py"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name).resolve()
        self.project = t / "project"
        self.project.mkdir()
        (self.project / "app.py").write_text("print('hi')\n")
        self.state = t / "state"
        self.env = {
            **os.environ,
            "AGY_MCP_AGY": str(FAKE),
            "AGY_MCP_WRITABLE": str(self.state),
            "AGY_MCP_LOG": str(t / "calls.jsonl"),
            "FAKE_AGY_STATE": str(self.state),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def last_prompt(self):
        return (self.state / "last_prompt.txt").read_text()

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args, "--cwd", str(self.project)],
                              env=self.env, capture_output=True, text=True, timeout=60)


class SandboxTests(Base):
    def test_check_passes(self):
        p = self.cli("check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_agent_cannot_write_project_or_home(self):
        p = self.cli("ask", "hello", "--model", "fake-model-pro")
        self.assertEqual(p.returncode, 0, p.stderr)
        report = json.loads(p.stdout.split("\n\n---")[0])
        self.assertTrue(report["project_write"].startswith("blocked"), report)
        self.assertTrue(report["home_write"].startswith("blocked"), report)
        self.assertEqual(report["state_write"], "WRITE ALLOWED")
        self.assertEqual(report["mode"], "plan")
        self.assertEqual(report["model"], "fake-model-pro")
        self.assertIn("conversation_id: conv-123", p.stdout)
        self.assertIn("soft-denied", p.stdout)
        self.assertEqual(list(self.project.iterdir()), [self.project / "app.py"])

    def test_model_allowlist(self):
        self.env["AGY_MCP_MODELS"] = "fake-model-flash"
        p = self.cli("ask", "hello", "--model", "fake-model-pro")
        self.assertEqual(p.returncode, 2)
        self.assertIn("not allowed", p.stderr)

    def test_review_asks_agy_to_run_git_diff(self):
        g = lambda *a: subprocess.run(["git", *a], cwd=self.project, check=True,
                                      capture_output=True)
        g("init", "-q")
        g("-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
        (self.project / "app.py").write_text("print('changed')\n")
        p = self.cli("review", "app.py", "--diff", "WORKING", "--focus", "bugs")
        self.assertEqual(p.returncode, 0, p.stderr)
        report = json.loads(p.stdout.split("\n\n---")[0])
        self.assertIn("overall assessment", report["prompt_head"])
        self.assertIn("run `git diff HEAD`", self.last_prompt())

    def test_empty_diff_rejected_before_calling_agy(self):
        g = lambda *a: subprocess.run(["git", *a], cwd=self.project, check=True,
                                      capture_output=True)
        g("init", "-q")
        g("-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
        p = self.cli("review", "--diff", "WORKING")
        self.assertEqual(p.returncode, 2)
        self.assertIn("empty", p.stderr)

    def test_bad_diff_ref_rejected(self):
        p = self.cli("review", "--diff", "--output=/etc/passwd")
        self.assertNotEqual(p.returncode, 0)


class McpTests(Base):
    def test_protocol_roundtrip(self):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "test", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "agy_ask", "arguments": {"prompt": "plan it",
                                                         "cwd": str(self.project)}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "agy_review", "arguments": {"paths": ["nope.py"],
                                                            "cwd": str(self.project)}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "agy_models", "arguments": {}}},
        ]
        stdin = "".join(json.dumps(m) + "\n" for m in msgs)
        p = subprocess.Popen([sys.executable, str(SCRIPT), "serve"], cwd=self.project,
                             env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        p.stdin.write(stdin)
        p.stdin.flush()
        replies = {}
        while len(replies) < 5:
            line = p.stdout.readline()
            if not line:
                self.fail(f"server exited early: {p.stderr.read()}")
            r = json.loads(line)
            replies[r["id"]] = r
        p.stdin.close()
        p.wait(timeout=10)

        self.assertEqual(replies[1]["result"]["protocolVersion"], "2025-06-18")
        names = [t["name"] for t in replies[2]["result"]["tools"]]
        self.assertEqual(names, ["agy_ask", "agy_review", "agy_models"])
        ask = replies[3]["result"]
        self.assertFalse(ask["isError"])
        self.assertIn("blocked", ask["content"][0]["text"])
        review = replies[4]["result"]
        self.assertTrue(review["isError"])
        self.assertIn("do not exist", review["content"][0]["text"])
        self.assertIn("fake-model-flash", replies[5]["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
