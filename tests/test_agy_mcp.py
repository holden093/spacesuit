"""Tests for agy_mcp using a fake agy. Run: python3 -m unittest discover -s tests"""
import json
import os
import shutil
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
            # Independent of the D-Bus of this machine. DbusFilterTests uses a private bus.
            "AGY_MCP_DBUS": "off",
            "AGY_MCP_PASS_ENV": "FAKE_AGY_STATE,FAKE_AGY_SLEEP,FAKE_AGY_OUTSIDE,FAKE_AGY_STATUS,"
                                "FAKE_AGY_EXIT,FAKE_AGY_HELP_FLAGS,FAKE_AGY_HELP_SUBCOMMANDS,"
                                "FAKE_AGY_HELP_EXIT,FAKE_AGY_READ,FAKE_AGY_DENY",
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

    def test_check_skips_hidden_paths_that_it_cannot_read(self):
        locked = Path(self.tmp.name) / "locked"
        (locked / "inside").mkdir(parents=True)
        locked.chmod(0)
        try:
            self.env["AGY_MCP_HIDE"] = str(locked)
            p = self.cli("check")
            self.assertNotIn("Traceback", p.stderr)
            self.assertNotIn("[FAIL]", p.stdout)
        finally:
            locked.chmod(0o700)

    def test_check_with_secret_files_in_the_project(self):
        (self.project / ".env").write_text("API_KEY=s3cret\n")
        (self.project / "certs.key").mkdir()
        (self.project / "certs.key/a.txt").write_text("x")
        p = self.cli("check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("[ok  ] secret files in the project are hidden (2", p.stdout)

    def test_bad_settings_are_refused_at_start(self):
        for name, value, words in [
                ("AGY_MCP_DBUS", "none", "AGY_MCP_DBUS='none' is not known"),
                ("AGY_MCP_TIMEOUT", "ten", "AGY_MCP_TIMEOUT='ten'"),
                ("AGY_MCP_MAX_CONCURRENT", "0", "AGY_MCP_MAX_CONCURRENT='0'"),
                ("AGY_MCP_DEFAULT_MODEL", "not-allowed", "AGY_MCP_MODELS allows only")]:
            env = dict(self.env, **{name: value}, AGY_MCP_MODELS="fake-model-pro")
            for cmd in (["check"], ["serve"]):
                p = subprocess.run([sys.executable, str(SCRIPT), *cmd], env=env, input="",
                                   capture_output=True, text=True, timeout=60)
                self.assertEqual(p.returncode, 2, f"{name} {cmd}: {p.stderr}")
                self.assertIn(words, p.stderr)
                self.assertNotIn("Traceback", p.stderr)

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

    def test_refused_command_is_named(self):
        self.env["FAKE_AGY_DENY"] = "git diff HEAD | head -50"
        p = self.cli("ask", "hello")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("The refused command was: git diff HEAD | head -50", p.stdout)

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
        self.env["FAKE_AGY_HELP_SUBCOMMANDS"] = "models"
        self.assertIn("not listed: usage", self.cli("check").stdout)
        del self.env["FAKE_AGY_HELP_SUBCOMMANDS"]
        self.env["FAKE_AGY_HELP_EXIT"] = "4"
        self.assertIn("exited with code 4", self.cli("check").stdout)

    def test_workspace_agent_folders_are_hidden(self):
        # agy runs the hooks in these folders, so an untrusted project could run code.
        (self.project / ".agents").mkdir()
        (self.project / ".agents/hooks.json").write_text('{"hooks": []}')
        (self.project / "sub/_agent").mkdir(parents=True)
        self.env["FAKE_AGY_READ"] = ".agents,sub/_agent,app.py"
        p = self.cli("ask", "hello")
        self.assertEqual(p.returncode, 0, p.stderr)
        files = json.loads(p.stdout.split("\n\n---")[0])["project_files"]
        self.assertEqual(files[".agents"], [])
        self.assertEqual(files["app.py"], "print('hi')\n")
        self.env["AGY_MCP_WORKSPACE_AGENTS"] = "1"
        p = self.cli("ask", "hello")
        files = json.loads(p.stdout.split("\n\n---")[0])["project_files"]
        self.assertEqual(files[".agents"], ["hooks.json"])

    def test_no_allowed_command_can_start_a_program(self):
        sys.path.insert(0, str(ROOT))
        import agy_mcp
        for c in agy_mcp.ALLOWED_COMMANDS:
            for bad in agy_mcp.EXEC_CAPABLE:
                self.assertFalse(c == bad or c.startswith(bad + " "), f"{c!r} can start a program")
        self.assertNotIn("command(find)", agy_mcp.AGY_SETTINGS)

    def test_check_warns_about_a_missing_protected_file(self):
        self.env["AGY_MCP_PROTECTED"] = str(self.state / "settings.json")
        p = self.cli("check")
        self.assertIn(f"[warn] {self.state / 'settings.json'} does not exist yet", p.stdout)

    def test_secret_files_in_the_project_are_hidden(self):
        pr = self.project
        (pr / ".env").write_text("API_KEY=s3cret\n")
        (pr / ".env.example").write_text("API_KEY=\n")
        (pr / "deploy/keys").mkdir(parents=True)
        (pr / "deploy/keys/server.pem").write_text("PRIVATE\n")
        (pr / "deploy/keys/server.pub").write_text("public\n")
        (pr / "certs.key").mkdir()
        (pr / "certs.key/inner.txt").write_text("PRIVATE\n")
        (pr / "node_modules/x").mkdir(parents=True)
        (pr / "link.env").symlink_to(pr / "deploy/keys/server.pem")
        self.env["AGY_MCP_PROJECT_HIDE"] = ".env,*.pem,*.key,*.env"
        self.env["FAKE_AGY_READ"] = (".env,.env.example,deploy/keys/server.pem,deploy/keys/server.pub,"
                                     "certs.key,app.py")
        p = self.cli("ask", "hello")
        self.assertEqual(p.returncode, 0, p.stderr)
        files = json.loads(p.stdout.split("\n\n---")[0])["project_files"]
        self.assertEqual(files[".env"], "")
        self.assertEqual(files["deploy/keys/server.pem"], "")
        self.assertEqual(files["certs.key"], [])
        self.assertEqual(files[".env.example"], "API_KEY=\n")
        self.assertEqual(files["deploy/keys/server.pub"], "public\n")
        self.assertEqual(files["app.py"], "print('hi')\n")
        self.assertEqual((pr / ".env").read_text(), "API_KEY=s3cret\n")  # untouched on disk

    def test_find_project_hidden_skips_only_the_deep_branch(self):
        sys.path.insert(0, str(ROOT))
        import agy_sandbox
        cfg = agy_sandbox.SandboxConfig()
        deep = self.project / "a"
        for n in range(agy_sandbox.PROJECT_MAX_DEPTH + 1):
            deep = deep / f"d{n}"
        deep.mkdir(parents=True)
        (self.project / "z").mkdir()
        (self.project / "z/.env").write_text("x")        # sorts after the deep branch "a"
        (self.project / "secrets.key").mkdir()
        (self.project / "secrets.key/inner.pem").write_text("x")   # inside a hidden folder
        (self.project / "link.env").symlink_to(self.project / "z/.env")
        (self.project / "loop.key").symlink_to(self.project / "loop.key")
        # The last folder that is searched: its subfolder d4 is too deep, and x.key sorts after it.
        last = self.project / "a/d0/d1/d2/d3"
        (last / "x.key").write_text("x")
        found, truncated = agy_sandbox.find_project_hidden(cfg, self.project)
        self.assertTrue(truncated)
        self.assertEqual(sorted(found), sorted([self.project / "secrets.key", self.project / "z/.env",
                                                last / "x.key"]))

    def test_find_project_hidden_limits(self):
        sys.path.insert(0, str(ROOT))
        import agy_sandbox
        cfg = agy_sandbox.SandboxConfig()
        deep = self.project
        for n in range(agy_sandbox.PROJECT_MAX_DEPTH + 2):
            deep = deep / f"d{n}"
        deep.mkdir(parents=True)
        (deep / ".env").write_text("x")
        (self.project / ".env").write_text("x")
        found, truncated = agy_sandbox.find_project_hidden(cfg, self.project)
        self.assertEqual(found, [self.project / ".env"])
        self.assertTrue(truncated)

    def test_per_tool_default_models(self):
        self.env["AGY_MCP_TOOL_MODELS"] = "agy_ask=model-for-ask, review=model-for-review"
        report = lambda p: json.loads(p.stdout.split("\n\n---")[0])
        self.assertEqual(report(self.cli("ask", "hi"))["model"], "model-for-ask")
        self.assertEqual(report(self.cli("ask", "hi", "--model", "named"))["model"], "named")
        p = self.cli("review", "app.py", "--no-structured")
        self.assertEqual(report(p)["model"], "model-for-review")
        self.env["AGY_MCP_TOOL_MODELS"] = "chat=x"
        p = self.cli("ask", "hi")
        self.assertEqual(p.returncode, 2)
        self.assertIn("AGY_MCP_TOOL_MODELS", p.stderr)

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


@unittest.skipUnless(all(shutil.which(t) for t in ("dbus-daemon", "dbus-send", "xdg-dbus-proxy")),
                     "needs dbus-daemon, dbus-send and xdg-dbus-proxy")
class DbusFilterTests(Base):
    """The D-Bus filter with a private bus, so it also runs on headless CI machines."""

    def setUp(self):
        super().setUp()
        self.runtime = Path(self.tmp.name) / "runtime"
        self.runtime.mkdir(mode=0o700)
        self.daemon = subprocess.Popen(
            ["dbus-daemon", "--session", f"--address=unix:path={self.runtime / 'bus'}", "--nofork"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            if (self.runtime / "bus").exists():
                break
            time.sleep(0.1)
        self.saved = dict(os.environ)
        os.environ.update(XDG_RUNTIME_DIR=str(self.runtime), AGY_MCP_DBUS="filter")
        sys.path.insert(0, str(ROOT))
        import agy_sandbox
        self.sb = agy_sandbox

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        self.daemon.terminate()
        self.daemon.wait(timeout=10)
        super().tearDown()

    def run_in_sandbox(self, *cmd):
        cfg = self.sb.SandboxConfig()
        self.assertEqual(cfg.dbus, self.runtime / "bus")
        return self.sb.run_sandboxed(cfg, list(cmd), self.project, 30)

    def test_filtered_bus_works_and_the_filter_stops_after_the_run(self):
        rc, out, err = self.run_in_sandbox(
            "dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.DBus",
            "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames")
        self.assertEqual(rc, 0, err)
        self.assertIn("org.freedesktop.DBus", out)
        rc, out, _ = self.run_in_sandbox("sh", "-c", 'echo "$DBUS_SESSION_BUS_ADDRESS"')
        self.assertEqual(out.strip(), f"unix:path={self.runtime / 'bus'}")
        time.sleep(0.5)
        left = subprocess.run(["pgrep", "-f", f"xdg-dbus-proxy.*{self.runtime}"], capture_output=True)
        self.assertNotEqual(left.returncode, 0, "the filter process is still running")

    def test_filter_rules_name_only_the_keyring_calls(self):
        rules = self.sb.dbus_rules("filter")
        self.assertTrue(rules and all(r.startswith("--call=org.freedesktop.secrets=") for r in rules))
        self.assertFalse(any("GetSecrets@" in r or ".Delete" in r or "Create" in r for r in rules))
        self.assertEqual(self.sb.dbus_rules("keyring"), ["--talk=org.freedesktop.secrets"])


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

    def test_instructions_name_the_default_models(self):
        self.env["AGY_MCP_TOOL_MODELS"] = "review=model-for-review"
        c = self.start()
        init = c.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "t", "version": "0"}})
        self.assertIn("agy_review: model-for-review", init["result"]["instructions"])
        self.assertIn("agy_ask: the agy default", init["result"]["instructions"])

    def test_unknown_job(self):
        c = self.start()
        r = c.tool("agy_job", {"job_id": "nope"})
        self.assertTrue(r["isError"])
        self.assertIn("unknown job_id", r["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
