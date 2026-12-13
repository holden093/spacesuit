"""Tests for agy_mcp using a fake agy. Run: python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import sys
import tempfile
import time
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
        self.state.mkdir()
        self.env = {
            **os.environ,
            "AGY_MCP_AGY": str(FAKE),
            "AGY_MCP_WRITABLE": str(self.state),
            "AGY_MCP_LOG": str(t / "calls.jsonl"),
            "FAKE_AGY_STATE": str(self.state),
            "AGY_MCP_PASS_ENV": "FAKE_AGY_STATE,FAKE_AGY_SLEEP,FAKE_AGY_OUTSIDE,FAKE_AGY_STATUS,"
                                "FAKE_AGY_EXIT,FAKE_AGY_HELP_FLAGS",
            "FAKE_AGY_OUTSIDE": str(ROOT / "README.md"),
            "AGY_TEST_SECRET": "s3cret",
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

    def test_check_fails_when_sandbox_is_broken(self):
        self.env["AGY_MCP_BWRAP"] = "/bin/false"
        p = self.cli("check")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("[FAIL] bwrap starts", p.stdout)

    def test_unsafe_project_folders_are_refused(self):
        for bad in ["/", str(Path.home())]:
            p = subprocess.run([sys.executable, str(SCRIPT), "ask", "hi", "--cwd", bad],
                               env=self.env, capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 2, bad + p.stderr)
            self.assertIn("Use a project folder", p.stderr)

    def test_hostile_repository_runs_nothing_on_the_host(self):
        g = lambda *a: subprocess.run(["git", *a], cwd=self.project, check=True,
                                      capture_output=True)
        g("init", "-q")
        g("-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
        (self.project / "app.py").write_text("print('changed')\n")
        marker = Path(self.tmp.name) / "repo-code-ran"
        g("config", "core.fsmonitor", f"touch {marker}; false")
        g("config", "diff.external", f"sh -c 'touch {marker}'")
        p = self.cli("review", "app.py", "--diff", "WORKING")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(marker.exists(), "code from the repository ran on the host")

    def test_waiting_status_is_a_failure(self):
        self.env["FAKE_AGY_STATUS"] = "WAITING"
        p = self.cli("ask", "hello")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("waited for an approval", p.stdout + p.stderr)

    def test_crash_after_success_is_a_failure(self):
        self.env["FAKE_AGY_EXIT"] = "3"
        p = self.cli("ask", "hello")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("exited with code 3", p.stdout + p.stderr)

    def test_review_paths_must_stay_in_the_project(self):
        p = self.cli("review", "../state")
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("outside the project", p.stderr)

    def test_check_warns_about_missing_agy_flags(self):
        self.env["FAKE_AGY_HELP_FLAGS"] = "--print --mode"
        p = self.cli("check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("[warn] agy --help lists every flag", p.stdout)
        self.assertIn("--json-schema", p.stdout)
        del self.env["FAKE_AGY_HELP_FLAGS"]
        self.assertIn("[ok  ] agy --help lists every flag", self.cli("check").stdout)

    def test_agent_cannot_write_project_or_home(self):
        p = self.cli("ask", "hello", "--model", "fake-model-pro")
        self.assertEqual(p.returncode, 0, p.stderr)
        report = json.loads(p.stdout.split("\n\n---")[0])
        self.assertTrue(report["project_write"].startswith("blocked"), report)
        # The home folder is an empty tmpfs: a write works inside, but never reaches the disk.
        self.assertFalse((Path.home() / "agy-home-probe.txt").exists())
        self.assertFalse(report["outside_visible"], "agy sees files outside the project")
        self.assertIsNone(report["secret_env"], "agy received a secret environment variable")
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
        self.assertIn("run `git diff HEAD`", self.last_prompt())
        self.assertIn("overall assessment", self.last_prompt())
        # Structured findings, sorted by severity, rendered as text.
        self.assertTrue(p.stdout.startswith("Findings (2):"), p.stdout)
        self.assertLess(p.stdout.index("[high] app.py:1: fake problem"),
                        p.stdout.index("[low] app.py: minor thing"))
        self.assertIn("agy: read_file app.py", p.stderr)  # progress goes to stderr

    def test_review_without_structure(self):
        p = self.cli("review", "app.py", "--no-structured", "--quiet")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("Findings", p.stdout)
        self.assertNotIn("agy: read_file", p.stderr)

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


class Client:
    """A minimal MCP client over the server's stdin/stdout."""

    def __init__(self, cwd, env):
        self.p = subprocess.Popen([sys.executable, str(SCRIPT), "serve"], cwd=cwd, env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
        self.next_id = 0
        self.notifications = []
        self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "test", "version": "0"}})
        self.notify("notifications/initialized")

    def notify(self, method, params=None):
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method,
                                       "params": params or {}}) + "\n")
        self.p.stdin.flush()

    def call(self, method, params=None):
        self.next_id += 1
        rid = self.next_id
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method,
                                       "params": params or {}}) + "\n")
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise AssertionError(f"server exited early: {self.p.stderr.read()}")
            msg = json.loads(line)
            if "id" not in msg:
                self.notifications.append(msg)
            elif msg["id"] == rid:
                return msg

    def tool(self, name, arguments, meta=None):
        params = {"name": name, "arguments": arguments}
        if meta:
            params["_meta"] = meta
        return self.call("tools/call", params)["result"]

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=10)
        self.p.stdout.close()
        self.p.stderr.close()


class McpTests(Base):
    def setUp(self):
        super().setUp()
        self.client = None

    def tearDown(self):
        if self.client:
            self.client.close()
        super().tearDown()

    def start(self):
        self.client = Client(self.project, self.env)
        return self.client

    def git_change(self):
        g = lambda *a: subprocess.run(["git", *a], cwd=self.project, check=True,
                                      capture_output=True)
        g("init", "-q")
        g("-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
        (self.project / "app.py").write_text("print('changed')\n")

    def test_protocol_roundtrip(self):
        c = self.start()
        names = [t["name"] for t in c.call("tools/list")["result"]["tools"]]
        self.assertEqual(names, ["agy_ask", "agy_review", "agy_job", "agy_models"])
        ask = c.tool("agy_ask", {"prompt": "plan it"})
        self.assertFalse(ask["isError"])
        self.assertIn("blocked", ask["content"][0]["text"])
        self.assertNotIn("structuredContent", ask)
        review = c.tool("agy_review", {"paths": ["nope.py"]})
        self.assertTrue(review["isError"])
        self.assertIn("do not exist", review["content"][0]["text"])
        models = c.tool("agy_models", {})
        self.assertIn("fake-model-flash", models["content"][0]["text"])

    def test_progress_notifications(self):
        c = self.start()
        c.tool("agy_ask", {"prompt": "plan it"}, meta={"progressToken": "tok-1"})
        progress = [n["params"] for n in c.notifications if n["method"] == "notifications/progress"]
        self.assertEqual([p["progressToken"] for p in progress], ["tok-1"] * len(progress))
        self.assertIn("read_file app.py", [p["message"] for p in progress])
        self.assertEqual([p["progress"] for p in progress], list(range(1, len(progress) + 1)))

    def test_no_progress_without_token(self):
        c = self.start()
        c.tool("agy_ask", {"prompt": "plan it"})
        self.assertEqual(c.notifications, [])

    def test_structured_review(self):
        self.git_change()
        c = self.start()
        r = c.tool("agy_review", {"diff_ref": "WORKING"})
        self.assertFalse(r["isError"], r)
        data = r["structuredContent"]
        self.assertEqual([f["severity"] for f in data["findings"]], ["high", "low"])
        self.assertEqual(data["findings"][0]["line"], 1)
        self.assertEqual(data["conversation_id"], "conv-123")
        self.assertIn("[high] app.py:1: fake problem", r["content"][0]["text"])

    def test_background_job(self):
        c = self.start()
        started = c.tool("agy_ask", {"prompt": "plan it", "background": True})
        job_id = started["structuredContent"]["job_id"]
        done = c.tool("agy_job", {"job_id": job_id, "wait_seconds": 30})
        self.assertFalse(done["isError"], done)
        text = done["content"][0]["text"]
        self.assertTrue(text.startswith(f"Job {job_id} (agy_ask) done"), text)
        self.assertIn("blocked", text)

    def test_cancel_background_job(self):
        self.env["FAKE_AGY_SLEEP"] = "60"
        c = self.start()
        job_id = c.tool("agy_ask", {"prompt": "slow", "background": True})["structuredContent"]["job_id"]
        running = c.tool("agy_job", {"job_id": job_id, "wait_seconds": 1})
        self.assertEqual(running["structuredContent"]["status"], "running")
        cancelled = c.tool("agy_job", {"job_id": job_id, "cancel": True})
        self.assertEqual(cancelled["structuredContent"]["status"], "cancelled")
        self.assertTrue(cancelled["isError"])

    def test_cancelled_queued_job_never_starts_agy(self):
        self.env["FAKE_AGY_SLEEP"] = "60"
        self.env["AGY_MCP_MAX_CONCURRENT"] = "1"
        c = self.start()
        first = c.tool("agy_ask", {"prompt": "first", "background": True})["structuredContent"]["job_id"]
        for _ in range(50):  # wait until the first job holds the only slot
            if (self.state / "last_prompt.txt").exists():
                break
            time.sleep(0.1)
        queued = c.tool("agy_ask", {"prompt": "queued", "background": True})["structuredContent"]["job_id"]
        self.assertEqual(c.tool("agy_job", {"job_id": queued, "cancel": True})
                         ["structuredContent"]["status"], "cancelled")
        c.tool("agy_job", {"job_id": first, "cancel": True})  # frees the slot
        time.sleep(2)
        self.assertNotIn("queued", self.last_prompt(), "agy started for a cancelled job")

    def test_unknown_job(self):
        c = self.start()
        r = c.tool("agy_job", {"job_id": "nope"})
        self.assertTrue(r["isError"])
        self.assertIn("unknown job_id", r["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
