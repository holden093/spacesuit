"""The MCP server: JSON-RPC over stdio (written by hand, no SDK), the tools, and
background jobs."""
from __future__ import annotations

import json
import sys
import threading
import time
import uuid

from . import VERSION
from .agy import EFFORTS, READ_ONLY_NOTE, agy_models, agy_prompt, format_result, is_failure
from .config import model_defaults
from .errors import AgyError
from .implement import agy_implement, format_implement
from .project import resolve_cwd
from .review import agy_review
from .sandbox import kill

MAX_JOBS = 20       # background jobs kept in memory


MAX_JOB_WAIT = 50   # seconds agy_job may block, to stay under client timeouts


PROTOCOL_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]


_COMMON = {
    "model": {"type": "string", "description": "agy model id. Omit it to use the default that the "
              "user set for this tool. Set it only when the user names a model (agy_models lists them)."},
    "effort": {"type": "string", "enum": EFFORTS, "description": "Reasoning effort, if the model supports it."},
    "cwd": {"type": "string", "description": "Project directory agy works in. Defaults to the server's directory."},
    "background": {"type": "boolean", "description": (
        "Return a job_id at once instead of waiting for agy. Get progress and the answer "
        "with agy_job. Use it for long tasks.")},
}


_ANNOTATIONS = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}


TOOLS = [
    {
        "name": "agy_ask",
        "description": ("Ask an Antigravity (agy) agent a planning, design or research question about "
                        "the project. agy can read the project's files but cannot change anything. "
                        "Slow: often 30 s to several minutes."),
        "inputSchema": {"type": "object", "properties": {
            "prompt": {"type": "string", "description": "The question or task. Name files rather than pasting them."},
            "conversation_id": {"type": "string", "description": "Continue an earlier agy conversation."},
            **_COMMON}, "required": ["prompt"]},
        "annotations": {"title": "Ask Antigravity", **_ANNOTATIONS},
    },
    {
        "name": "agy_review",
        "description": ("Have an Antigravity (agy) agent review files and/or a git diff. Returns "
                        "findings sorted by severity (critical, high, medium, low), each with file, "
                        "line, problem, why and fix, also as structured data. Read-only. Slow: often "
                        "1 to several minutes."),
        "inputSchema": {"type": "object", "properties": {
            "paths": {"type": "array", "items": {"type": "string"},
                      "description": "Files or directories to review, relative to cwd."},
            "diff_ref": {"type": "string",
                         "description": ("Review a git diff: 'WORKING' for uncommitted changes, a ref "
                                         "like 'main', or a range like 'main...HEAD'.")},
            "focus": {"type": "string", "description": "What to concentrate on, e.g. 'concurrency'."},
            "structured": {"type": "boolean", "description": (
                "Return findings as structured data (default true). Set false for a free-text review.")},
            **_COMMON}},
        "annotations": {"title": "Review with Antigravity", **_ANNOTATIONS},
    },
    {
        "name": "agy_implement",
        "description": ("Have an Antigravity (agy) agent implement a change in a scratch copy of the "
                        "project (the committed files of `base`). Returns agy's summary and the "
                        "change as a patch. The real project does not change: you review the patch "
                        "and apply it with `git apply --3way`, then run the tests. agy runs no "
                        "commands. To ask for fixes, call again with continue_from. Slow: often "
                        "several minutes, so use background."),
        "inputSchema": {"type": "object", "properties": {
            "task": {"type": "string", "description": "What to build or fix. Name the files and the tests that matter."},
            "base": {"type": "string", "description": "The commit to start from. Default HEAD. Uncommitted changes are not in the copy."},
            "continue_from": {"type": "string", "description": "The work ID of an earlier agy_implement call, to change its result."},
            **_COMMON}, "required": ["task"]},
        "annotations": {"title": "Implement with Antigravity (scratch copy)", **_ANNOTATIONS},
    },
    {
        "name": "agy_job",
        "description": ("Check a background agy job started with background=true: its progress, or "
                        "its answer when done. Can also cancel it."),
        "inputSchema": {"type": "object", "properties": {
            "job_id": {"type": "string"},
            "wait_seconds": {"type": "integer", "minimum": 0, "maximum": MAX_JOB_WAIT,
                             "description": f"Wait up to this long for the job to finish (max {MAX_JOB_WAIT})."},
            "cancel": {"type": "boolean", "description": "Stop the job."}},
            "required": ["job_id"]},
        "annotations": {"title": "Antigravity background job", **_ANNOTATIONS},
    },
    {
        "name": "agy_models",
        "description": "List the agy models available to this account and the remaining quota.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"title": "Antigravity models and quota", **_ANNOTATIONS},
    },
]


INSTRUCTIONS = ("Access to Antigravity (agy) agents for second opinions (planning, research and "
                "code review) and for implementation in a scratch copy (agy_implement returns a "
                "patch for you to review and apply). agy never changes the real project. agy "
                "reads the project itself, so pass file paths, not file contents. Calls are slow "
                "and use the user's Antigravity quota. For long tasks, pass background=true and "
                "poll agy_job.")


class Job:
    def __init__(self, job_id: str, tool: str) -> None:
        self.id = job_id
        self.tool = tool
        self.status = "running"          # running, done, failed, cancelled
        self.started = time.monotonic()
        self.steps: list[str] = []
        self.result: dict | None = None
        self.proc: subprocess.Popen | None = None
        self.finished = threading.Event()

    def elapsed(self) -> int:
        return int(time.monotonic() - self.started)


class Server:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.lock = threading.Lock()        # one message at a time on stdout
        self.state = threading.Lock()       # running, cancelled, and job status and proc
        self.running: dict = {}   # request id -> Popen
        self.cancelled: set = set()
        self.jobs: dict[str, Job] = {}

    def send(self, msg: dict) -> None:
        with self.lock:
            sys.stdout.write(json.dumps(msg) + "\n")
            sys.stdout.flush()

    def reply(self, rid, result=None, error=None) -> None:
        with self.state:
            if rid in self.cancelled:
                self.cancelled.discard(rid)
                return
        msg = {"jsonrpc": "2.0", "id": rid}
        msg.update({"error": error} if error else {"result": result})
        self.send(msg)

    def serve(self) -> None:
        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                self.send({"jsonrpc": "2.0", "id": None,
                           "error": {"code": -32700, "message": "parse error"}})
                continue
            if not isinstance(msg, dict):
                self.send({"jsonrpc": "2.0", "id": None,
                           "error": {"code": -32600, "message": "batches are not supported"}})
            elif msg.get("method") == "tools/call":
                threading.Thread(target=self.handle, args=(msg,), daemon=True).start()
            else:
                self.handle(msg)
        for proc in list(self.running.values()):
            kill(proc)
        for job in list(self.jobs.values()):
            if job.proc:
                kill(job.proc)

    def handle(self, msg: dict) -> None:
        method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if "id" not in msg:  # notification
            if method == "notifications/cancelled":
                target = params.get("requestId")
                with self.state:
                    self.cancelled.add(target)
                    proc = self.running.get(target)
                if proc:
                    kill(proc)
            return
        if method == "initialize":
            asked = params.get("protocolVersion")
            self.reply(rid, {
                "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "spacesuit", "version": VERSION},
                "instructions": INSTRUCTIONS + " " + model_defaults(self.cfg),
            })
        elif method == "ping":
            self.reply(rid, {})
        elif method == "tools/list":
            self.reply(rid, {"tools": TOOLS})
        elif method == "tools/call":
            token = (params.get("_meta") or {}).get("progressToken")
            self.reply(rid, self.call_tool(rid, params.get("name"), params.get("arguments") or {}, token))
        else:
            self.reply(rid, error={"code": -32601, "message": f"method not found: {method}"})

    def progress_sender(self, rid, token):
        """Return an on_progress callback that sends MCP progress notifications, or None."""
        if token is None:
            return None
        count = [0]

        def send(message: str) -> None:
            if rid in self.cancelled:
                return
            count[0] += 1
            self.send({"jsonrpc": "2.0", "method": "notifications/progress",
                       "params": {"progressToken": token, "progress": count[0], "message": message}})
        return send

    def call_tool(self, rid, name: str, args: dict, token=None) -> dict:
        try:
            if name == "agy_job":
                return self.job_tool(args)
            if name == "agy_models":
                return text_result(agy_models(self.cfg, resolve_cwd(self.cfg, args.get("cwd"))))
            if name not in ("agy_ask", "agy_review", "agy_implement"):
                return text_result(f"unknown tool: {name}", error=True)
            if args.get("background"):
                return self.start_job(name, args)

            def track(proc):
                with self.state:
                    self.running[rid] = proc
                    stop = rid in self.cancelled
                if stop:  # cancelled in the moment before agy started
                    kill(proc)
            try:
                return run_tool(self.cfg, name, args, track, self.progress_sender(rid, token),
                                cancelled=lambda: rid in self.cancelled)
            finally:
                with self.state:
                    self.running.pop(rid, None)
        except AgyError as e:
            return text_result(str(e), error=True)
        except Exception as e:  # keep the server alive; report the bug to the caller
            return text_result(f"spacesuit internal error: {type(e).__name__}: {e}", error=True)

    # ----- background jobs

    def start_job(self, name: str, args: dict) -> dict:
        resolve_cwd(self.cfg, args.get("cwd"))  # fail now, not inside the job, on a bad cwd
        with self.lock:
            done = [j for j in self.jobs.values() if j.status != "running"]
            for old in sorted(done, key=lambda j: j.started)[:max(0, len(self.jobs) - MAX_JOBS + 1)]:
                del self.jobs[old.id]
            if len(self.jobs) >= MAX_JOBS:
                raise AgyError(f"{MAX_JOBS} jobs are still running. Wait for one, or cancel one.")
            job = Job(uuid.uuid4().hex[:12], name)
            self.jobs[job.id] = job

        def track(proc):
            with self.state:
                job.proc = proc
                stop = job.status == "cancelled"
            if stop:  # cancelled in the moment before agy started
                kill(proc)

        def work():
            try:
                result = run_tool(self.cfg, name, args, track, job.steps.append,
                                  cancelled=lambda: job.status == "cancelled")
            except AgyError as e:
                result = text_result(str(e), error=True)
            except Exception as e:
                result = text_result(f"spacesuit internal error: {type(e).__name__}: {e}", error=True)
            with self.state:
                job.proc = None
                if job.status == "running":
                    job.result = result
                    job.status = "failed" if result.get("isError") else "done"
            job.finished.set()

        threading.Thread(target=work, daemon=True).start()
        text = (f"Started background job {job.id} ({name}). Call agy_job with job_id "
                f"\"{job.id}\" to get its progress and, when it is done, its answer.")
        return {**text_result(text), "structuredContent": {"job_id": job.id, "status": "running"}}

    def job_tool(self, args: dict) -> dict:
        job = self.jobs.get(str(args.get("job_id", "")))
        if job is None:
            raise AgyError("unknown job_id. Jobs live only as long as this server process, "
                           f"and only the latest {MAX_JOBS} are kept.")
        if args.get("cancel"):
            with self.state:
                proc = job.proc if job.status == "running" else None
                if job.status == "running":
                    job.status = "cancelled"
            if proc:
                kill(proc)
            job.finished.wait(timeout=10)
        wait = args.get("wait_seconds") or 0
        if job.status == "running" and isinstance(wait, int) and wait > 0:
            job.finished.wait(timeout=min(wait, MAX_JOB_WAIT))
        if job.status in ("done", "failed") and job.result is not None:
            result = dict(job.result)
            header = f"Job {job.id} ({job.tool}) {job.status} after {job.elapsed()}s.\n\n"
            result["content"] = [{"type": "text", "text": header + result["content"][0]["text"]}]
            return result
        recent = job.steps[-8:]
        text = f"Job {job.id} ({job.tool}) is {job.status} ({job.elapsed()}s)."
        if job.status == "running":
            text += " Call agy_job again later for the answer."
        if recent:
            text += "\nLatest steps:\n" + "\n".join(f"- {m}" for m in recent)
        return {**text_result(text, error=job.status == "cancelled"),
                "structuredContent": {"job_id": job.id, "status": job.status,
                                      "elapsed_s": job.elapsed(), "latest_steps": recent}}


def run_tool(cfg: Config, name: str, args: dict, on_start=None, on_progress=None,
             cancelled=None) -> dict:
    """Run agy_ask or agy_review and build the MCP tool result."""
    cwd = resolve_cwd(cfg, args.get("cwd"))
    kw = {"model": args.get("model"), "effort": args.get("effort"),
          "on_start": on_start, "on_progress": on_progress, "cancelled": cancelled}
    if name == "agy_ask":
        r = agy_prompt(cfg, READ_ONLY_NOTE + str(args.get("prompt", "")), cwd,
                       conversation_id=args.get("conversation_id"), **kw)
    elif name == "agy_implement":
        r = agy_implement(cfg, cwd, str(args.get("task", "")), str(args.get("base") or "HEAD"),
                          args.get("continue_from"), **kw)
        result = text_result(format_implement(r), error=is_failure(r))
        result["structuredContent"] = {k: r[k] for k in ("work_id", "files", "warnings", "refused",
                                                         "patch_file", "model", "conversation_id")}
        return result
    else:
        paths = args.get("paths") or []
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            raise AgyError("paths must be a list of strings")
        r = agy_review(cfg, cwd, paths, args.get("diff_ref"), args.get("focus"),
                       structured=args.get("structured", True) is not False, **kw)
    result = text_result(format_result(r), error=is_failure(r))
    if r.get("structured") is not None:
        result["structuredContent"] = {**r["structured"], "model": r.get("model"),
                                       "conversation_id": r.get("conversation_id")}
    return result


def text_result(text: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": error}
