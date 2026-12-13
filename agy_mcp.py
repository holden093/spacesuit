#!/usr/bin/env python3
"""agy-mcp: a read-only bridge from other coding agents to the Antigravity CLI (agy).

Every agy run happens inside a bubblewrap (bwrap) sandbox where the whole
filesystem is read-only, except agy's own state directory and a private /tmp.
agy is also started in plan mode, but the sandbox is what actually enforces
read-only.

Zero dependencies: needs only python3 (3.9+), bwrap and agy.

Usage:
    agy_mcp.py serve                      # MCP server over stdio
    agy_mcp.py ask "question" [--model M]
    agy_mcp.py review src/a.py --diff main...HEAD [--focus "error handling"] [--no-structured]
    agy_mcp.py models
    agy_mcp.py check                      # verify the sandbox on this machine

Configuration (environment variables, all optional):
    AGY_MCP_AGY             path to agy             (default: agy on PATH, else ~/.local/bin/agy)
    AGY_MCP_BWRAP           path to bwrap           (default: bwrap on PATH)
    AGY_MCP_WRITABLE        ':'-separated dirs agy may write (default: ~/.gemini,
                            ~/.config/antigravity, ~/.cache/antigravity)
    AGY_MCP_HIDE            ':'-separated paths hidden from agy (default: SSH,
                            GPG, cloud and other credential locations)
    AGY_MCP_TIMEOUT         seconds per agy run     (default: 600)
    AGY_MCP_MODELS          ','-separated allowlist of models (default: any)
    AGY_MCP_DEFAULT_MODEL   model used when the caller names none
    AGY_MCP_MAX_CONCURRENT  parallel agy runs       (default: 2)
    AGY_MCP_LOG             JSONL call log          (default: ~/.local/state/agy-mcp/calls.jsonl)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

VERSION = "0.2.0"
MAX_JOBS = 20       # background jobs kept in memory
MAX_JOB_WAIT = 50   # seconds agy_job may block, to stay under client timeouts
MAX_PROMPT_BYTES = 120_000  # one argv string may not exceed 128 KiB on Linux
EFFORTS = ["none", "low", "medium", "high", "xhigh", "max"]
DEFAULT_WRITABLE = ["~/.gemini", "~/.config/antigravity", "~/.cache/antigravity"]
DEFAULT_HIDDEN = [
    "~/.ssh", "~/.gnupg", "~/.aws", "~/.azure", "~/.kube", "~/.docker",
    "~/.config/gh", "~/.config/gcloud", "~/.password-store",
    "~/.local/share/keyrings", "~/.netrc", "~/.git-credentials", "~/.pypirc", "~/.npmrc",
]
REF_RE = re.compile(r"^[A-Za-z0-9._/~^@{}-]+(\.\.\.?[A-Za-z0-9._/~^@{}-]+)?$")
ID_RE = re.compile(r"^[A-Za-z0-9._:-]+$")
# Commands agy may run without asking. Headless agy cannot ask, so anything else is refused.
# The sandbox blocks writes regardless; this list just keeps agy from wandering.
ALLOWED_COMMANDS = [
    "git diff", "git log", "git show", "git status", "git blame", "git grep", "git ls-files",
    "git rev-parse", "git branch", "ls", "cat", "head", "tail", "wc", "grep", "rg", "find",
    "tree", "file", "stat",
]
AGY_SETTINGS = json.dumps({"permissions": {"allow": [f"command({c})" for c in ALLOWED_COMMANDS]}})

READ_ONLY_NOTE = (
    "You are being consulted by another coding agent as a read-only advisor. "
    "You run in a read-only sandbox: you cannot modify files, so do not try. "
    "Read whatever files you need, then answer directly.\n\n"
)


class AgyError(Exception):
    """An error worth showing to the calling agent as-is."""


# --------------------------------------------------------------------------- config

def _paths(name: str, default: list[str]) -> list[Path]:
    raw = os.environ.get(name)
    items = raw.split(":") if raw is not None else default
    return [Path(os.path.expanduser(p)).resolve() for p in items if p.strip()]


def _home_bin(name: str) -> str | None:
    """agy's installer puts it in $HOME/.local/bin, which may be missing from PATH
    (e.g. in a distrobox, where $HOME differs from the host's)."""
    p = Path.home() / ".local" / "bin" / name
    return str(p) if os.access(p, os.X_OK) else None


class Config:
    def __init__(self) -> None:
        env = os.environ.get
        self.agy = env("AGY_MCP_AGY") or shutil.which("agy") or _home_bin("agy")
        self.bwrap = env("AGY_MCP_BWRAP") or shutil.which("bwrap")
        self.writable = _paths("AGY_MCP_WRITABLE", DEFAULT_WRITABLE)
        self.hidden = _paths("AGY_MCP_HIDE", DEFAULT_HIDDEN)
        self.timeout = int(env("AGY_MCP_TIMEOUT", "600"))
        self.models = [m.strip() for m in env("AGY_MCP_MODELS", "").split(",") if m.strip()]
        self.default_model = env("AGY_MCP_DEFAULT_MODEL") or None
        self.log_path = Path(os.path.expanduser(
            env("AGY_MCP_LOG", "~/.local/state/agy-mcp/calls.jsonl")))
        self.slots = threading.BoundedSemaphore(max(1, int(env("AGY_MCP_MAX_CONCURRENT", "2"))))

    def require_agy(self) -> str:
        if not self.agy:
            raise AgyError("agy not found on PATH. Install the Antigravity CLI, run `agy` once "
                           "interactively to sign in, or set AGY_MCP_AGY.")
        return self.agy


# --------------------------------------------------------------------------- sandbox

def sandbox_argv(cfg: Config, cwd: Path, cmd: list[str]) -> list[str]:
    """Wrap cmd in bwrap: everything read-only except cfg.writable and a private /tmp."""
    if not cfg.bwrap:
        raise AgyError("bwrap (bubblewrap) not found. Install it or set AGY_MCP_BWRAP.")
    a = [cfg.bwrap,
         "--ro-bind", "/", "/",
         "--dev", "/dev",
         "--proc", "/proc",
         "--tmpfs", "/tmp",
         "--tmpfs", "/dev/shm",
         "--die-with-parent",
         "--new-session"]
    for p in cfg.hidden:
        if p.is_dir():
            a += ["--tmpfs", str(p)]
        elif p.exists():
            a += ["--ro-bind", "/dev/null", str(p)]
    # Re-expose the workspace read-only, in case /tmp or a hidden path covered it.
    a += ["--ro-bind", str(cwd), str(cwd)]
    for p in cfg.writable:
        p.mkdir(parents=True, exist_ok=True)
        a += ["--bind", str(p), str(p)]
    return a + ["--chdir", str(cwd), "--", *cmd]


def run_sandboxed(cfg: Config, cmd: list[str], cwd: Path, timeout: int,
                  on_start=None) -> tuple[int, str, str]:
    argv = sandbox_argv(cfg, cwd, cmd)
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    if on_start:
        on_start(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill(proc)
        proc.communicate()
        raise AgyError(f"agy did not finish within {timeout}s and was stopped.")
    return proc.returncode, out, err


def run_streaming(cfg: Config, cmd: list[str], cwd: Path, timeout: int,
                  on_start=None, on_line=None) -> tuple[int, str, str]:
    """Like run_sandboxed, but hands each stdout line to on_line as it arrives."""
    argv = sandbox_argv(cfg, cwd, cmd)
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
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


# --------------------------------------------------------------------------- agy calls

def resolve_cwd(cwd: str | None) -> Path:
    p = Path(os.path.expanduser(cwd)).resolve() if cwd else Path.cwd().resolve()
    if not p.is_dir():
        raise AgyError(f"cwd is not a directory: {p}")
    return p


def pick_model(cfg: Config, model: str | None) -> str | None:
    model = model or cfg.default_model or (cfg.models[0] if cfg.models else None)
    if model and cfg.models and model not in cfg.models:
        raise AgyError(f"model {model!r} is not allowed here. Allowed: {', '.join(cfg.models)}")
    return model


def agy_prompt(cfg: Config, prompt: str, cwd: Path, *, model: str | None = None,
               effort: str | None = None, conversation_id: str | None = None,
               json_schema: dict | None = None, tool: str = "ask", on_start=None,
               on_progress=None) -> dict:
    """Run one headless agy prompt in plan mode inside the sandbox.

    on_progress(message) is called for each step agy starts, e.g. "read_file app.py".
    With json_schema, agy must answer in that shape; the result's "structured" holds it.
    """
    agy = cfg.require_agy()
    size = len(prompt.encode("utf-8"))
    if size > MAX_PROMPT_BYTES:
        raise AgyError(f"prompt is {size} bytes; the limit is {MAX_PROMPT_BYTES}. "
                       "Point agy at files instead of pasting their content.")
    model = pick_model(cfg, model)
    cmd = [agy, f"--print={prompt}", "--mode", "plan", "--output-format", "stream-json",
           "--print-timeout", f"{cfg.timeout}s", f"--settings={AGY_SETTINGS}"]
    # No --disable-slash-commands: agy 1.5.30 then ignores --mode plan. Prompts always
    # start with READ_ONLY_NOTE, so a caller cannot smuggle in a leading /command.
    if model:
        cmd.append(f"--model={model}")
    if effort:
        if effort not in EFFORTS:
            raise AgyError(f"effort must be one of {', '.join(EFFORTS)}")
        cmd.append(f"--effort={effort}")
    if conversation_id:
        if not ID_RE.match(conversation_id):
            raise AgyError("conversation_id has unexpected characters")
        cmd.append(f"--conversation={conversation_id}")
    if json_schema:
        cmd.append(f"--json-schema={json.dumps(json_schema)}")

    def on_line(line: str) -> None:
        message = describe_step(line)
        if message and on_progress:
            on_progress(message)

    with cfg.slots:
        if on_progress:
            on_progress("agy started")
        started = time.monotonic()
        rc, out, err = run_streaming(cfg, cmd, cwd, cfg.timeout + 30, on_start, on_line)
        duration = time.monotonic() - started
    result = parse_envelope(rc, out, err)
    result.update(model=model, duration_s=round(duration, 1))
    log_call(cfg, tool=tool, cwd=str(cwd), model=model, prompt_chars=len(prompt),
             status=result["status"], exit_code=rc, duration_s=result["duration_s"],
             structured=result["structured"] is not None)
    return result


STEP_PARAMS = ("CommandLine", "Path", "AbsolutePath", "Query", "SearchPath", "Url", "DirectoryPath")


def describe_step(line: str) -> str | None:
    """Turn one stream-json line into a short progress message, or None."""
    try:
        event = json.loads(line)
    except ValueError:
        return None
    step = event.get("step_update") if isinstance(event, dict) else None
    if not isinstance(step, dict) or step.get("state") != "ACTIVE":
        return None
    name = step.get("tool_name") or step.get("step_type") or "step"
    params = (step.get("tool_info") or {}).get("parameters") or {}
    detail = next((str(params[k]) for k in STEP_PARAMS if params.get(k)), "")
    message = f"{name} {detail}".strip()
    return message[:200]


def parse_envelope(rc: int, out: str, err: str) -> dict:
    """Read agy's final result: the stream-json "result" event or a plain json envelope."""
    env = None
    for line in reversed([l for l in out.splitlines() if l.strip()]):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("event") == "result" and isinstance(obj.get("result"), dict):
            env = obj["result"]
            break
        if isinstance(obj, dict) and ("response" in obj or "status" in obj) and "event" not in obj:
            env = obj
            break
    if env is None:
        try:
            whole = json.loads(out)
            env = whole if isinstance(whole, dict) else None
        except ValueError:
            env = None
    if env is None:
        # Not agy's output format: pass the text on, but never report it as a success.
        env = {"response": out.strip(), "status": "UNPARSED_OUTPUT" if rc == 0 else "ERROR"}
    error = env.get("error")
    structured = env.get("structured_output")
    denied = [d.get("action") for d in env.get("denied_actions") or [] if isinstance(d, dict)]
    return {
        "status": str(env.get("status") or ("SUCCESS" if rc == 0 else "ERROR")),
        "response": env.get("response") or "",
        "structured": structured if isinstance(structured, dict) else None,
        "conversation_id": env.get("conversation_id"),
        "error": error if isinstance(error, str) else (json.dumps(error) if error else None),
        "denied": [d for d in denied if d],
        "exit_code": rc,
        "stderr": err.strip()[-2000:],
    }


def build_review_prompt(paths: list[str], diff_cmd: str | None, focus: str | None) -> str:
    parts = [READ_ONLY_NOTE, "Task: review code and report problems.\n"]
    if paths:
        parts.append("Files to review (read them yourself, plus anything they depend on):\n")
        parts += [f"- {p}\n" for p in paths]
    if diff_cmd:
        parts.append(f"\nThe change to review: run `{diff_cmd}` to see it, then read the "
                     "surrounding code it touches.\n")
    if focus:
        parts.append(f"\nFocus on: {focus}\n")
    parts.append(
        "\nReport concrete problems ordered by severity. For each: file:line, what is wrong, "
        "why it matters, and a suggested fix. Skip style nits unless asked. End with a two-sentence "
        "overall assessment. If you find nothing significant, say so plainly.")
    return "".join(parts)


def diff_command(cwd: Path, ref: str) -> str:
    """Validate ref, make sure the diff is not empty, and return the command agy should run."""
    if ref.upper() == "WORKING":
        ref = "HEAD"
    elif not REF_RE.match(ref) or ref.startswith("-"):
        raise AgyError(f"diff_ref {ref!r} is not a valid git ref or range")
    p = subprocess.run(["git", "diff", "--no-ext-diff", "--stat", ref, "--"], cwd=cwd,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise AgyError(f"git diff failed: {p.stderr.strip()}")
    if not p.stdout.strip():
        raise AgyError(f"git diff {ref} is empty: nothing to review")
    return f"git diff {ref}"


SEVERITIES = ["critical", "high", "medium", "low"]
REVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["findings", "assessment"],
    "properties": {
        "findings": {"type": "array", "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["severity", "file", "line", "problem", "why", "fix"],
            "properties": {
                "severity": {"type": "string", "enum": SEVERITIES},
                "file": {"type": "string", "description": "Path relative to the project root."},
                "line": {"type": ["integer", "null"], "description": "First line of the problem, if known."},
                "problem": {"type": "string", "description": "What is wrong."},
                "why": {"type": "string", "description": "Why it matters."},
                "fix": {"type": "string", "description": "Suggested fix."},
            }}},
        "assessment": {"type": "string", "description": "Two-sentence overall assessment."},
    },
}


def agy_review(cfg: Config, cwd: Path, paths: list[str], diff_ref: str | None = None,
               focus: str | None = None, structured: bool = True, **kw) -> dict:
    if not paths and not diff_ref:
        raise AgyError("give at least one of paths or diff_ref")
    missing = [p for p in paths if not (cwd / p).exists()]
    if missing:
        raise AgyError(f"these paths do not exist under {cwd}: {', '.join(missing)}")
    diff_cmd = diff_command(cwd, diff_ref) if diff_ref else None
    r = agy_prompt(cfg, build_review_prompt(paths, diff_cmd, focus), cwd, tool="review",
                   json_schema=REVIEW_SCHEMA if structured else None, **kw)
    review = valid_review(r["structured"]) if structured else None
    r["structured"] = review
    if review is not None:
        r["response"] = render_review(review)
    return r


def valid_review(data) -> dict | None:
    """Keep agy's structured review only if it has the documented shape; sort by severity."""
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        return None
    findings = []
    for f in data["findings"]:
        if not isinstance(f, dict) or not isinstance(f.get("problem"), str):
            return None
        severity = f.get("severity") if f.get("severity") in SEVERITIES else "medium"
        line = f.get("line") if isinstance(f.get("line"), int) else None
        findings.append({"severity": severity, "file": str(f.get("file") or ""), "line": line,
                         "problem": f["problem"], "why": str(f.get("why") or ""),
                         "fix": str(f.get("fix") or "")})
    findings.sort(key=lambda f: SEVERITIES.index(f["severity"]))
    return {"findings": findings, "assessment": str(data.get("assessment") or "")}


def render_review(review: dict) -> str:
    findings = review["findings"]
    if not findings:
        lines = ["No significant problems found."]
    else:
        lines = [f"Findings ({len(findings)}):", ""]
        for n, f in enumerate(findings, 1):
            where = f["file"] + (f":{f['line']}" if f["line"] else "")
            lines.append(f"{n}. [{f['severity']}] {where}: {f['problem']}")
            if f["why"]:
                lines.append(f"   Why: {f['why']}")
            if f["fix"]:
                lines.append(f"   Fix: {f['fix']}")
    if review["assessment"]:
        lines += ["", f"Assessment: {review['assessment']}"]
    return "\n".join(lines)


def agy_models(cfg: Config, cwd: Path) -> str:
    agy = cfg.require_agy()
    sections = []
    for title, cmd in (("Models (agy models)", [agy, "models"]),
                       ("Quota (agy usage)", [agy, "usage"])):
        with cfg.slots:
            rc, out, err = run_sandboxed(cfg, cmd, cwd, 60)
        body = out.strip() or err.strip() or "(no output)"
        if rc != 0:
            body = f"(exit code {rc})\n{body}"
        sections.append(f"## {title}\n{body}")
    allow = f"\n\nThis server only allows: {', '.join(cfg.models)}" if cfg.models else ""
    return "\n\n".join(sections) + allow


def format_result(r: dict) -> str:
    text = r["response"].strip() or "(agy returned no answer)"
    if r.get("error"):
        text += f"\n\nagy error: {r['error']}"
    if r.get("denied"):
        text += ("\n\nagy was refused these actions (not on the read-only allow-list): "
                 + ", ".join(r["denied"]))
    meta = [f"status: {r['status']}"]
    if r.get("model"):
        meta.append(f"model: {r['model']}")
    if r.get("conversation_id"):
        meta.append(f"conversation_id: {r['conversation_id']} (pass it back to continue)")
    meta.append(f"{r.get('duration_s', 0)}s")
    text += "\n\n---\n" + " · ".join(meta)
    if r.get("stderr"):
        text += f"\nagy notices:\n{r['stderr']}"
    return text


def is_failure(r: dict) -> bool:
    return r["status"] not in ("SUCCESS", "WAITING") or not r["response"].strip()


def log_call(cfg: Config, **fields) -> None:
    try:
        cfg.log_path.parent.mkdir(parents=True, exist_ok=True)
        with cfg.log_path.open("a") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **fields}) + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------- MCP server

PROTOCOL_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
_COMMON = {
    "model": {"type": "string", "description": "agy model id (see agy_models). Omit for the default."},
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
INSTRUCTIONS = ("Read-only access to Antigravity (agy) agents for second opinions: planning, "
                "research and code review. agy reads the project itself, so pass file paths, not "
                "file contents. Calls are slow and use the user's Antigravity quota. For long "
                "tasks, pass background=true and poll agy_job.")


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
        self.lock = threading.Lock()
        self.running: dict = {}   # request id -> Popen
        self.cancelled: set = set()
        self.jobs: dict[str, Job] = {}

    def send(self, msg: dict) -> None:
        with self.lock:
            sys.stdout.write(json.dumps(msg) + "\n")
            sys.stdout.flush()

    def reply(self, rid, result=None, error=None) -> None:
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
                self.cancelled.add(target)
                if target in self.running:
                    kill(self.running[target])
            return
        if method == "initialize":
            asked = params.get("protocolVersion")
            self.reply(rid, {
                "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "agy-mcp", "version": VERSION},
                "instructions": INSTRUCTIONS,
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
                return text_result(agy_models(self.cfg, resolve_cwd(args.get("cwd"))))
            if name not in ("agy_ask", "agy_review"):
                return text_result(f"unknown tool: {name}", error=True)
            if args.get("background"):
                return self.start_job(name, args)

            def track(proc):
                self.running[rid] = proc
            try:
                return run_tool(self.cfg, name, args, track, self.progress_sender(rid, token))
            finally:
                self.running.pop(rid, None)
        except AgyError as e:
            return text_result(str(e), error=True)
        except Exception as e:  # keep the server alive; report the bug to the caller
            return text_result(f"agy-mcp internal error: {type(e).__name__}: {e}", error=True)

    # ----- background jobs

    def start_job(self, name: str, args: dict) -> dict:
        resolve_cwd(args.get("cwd"))  # fail now, not inside the job, on a bad cwd
        with self.lock:
            done = [j for j in self.jobs.values() if j.status != "running"]
            for old in sorted(done, key=lambda j: j.started)[:max(0, len(self.jobs) - MAX_JOBS + 1)]:
                del self.jobs[old.id]
            if len(self.jobs) >= MAX_JOBS:
                raise AgyError(f"{MAX_JOBS} jobs are still running. Wait for one, or cancel one.")
            job = Job(uuid.uuid4().hex[:12], name)
            self.jobs[job.id] = job

        def track(proc):
            job.proc = proc

        def work():
            try:
                result = run_tool(self.cfg, name, args, track, job.steps.append)
            except AgyError as e:
                result = text_result(str(e), error=True)
            except Exception as e:
                result = text_result(f"agy-mcp internal error: {type(e).__name__}: {e}", error=True)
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
        if args.get("cancel") and job.status == "running":
            job.status = "cancelled"
            if job.proc:
                kill(job.proc)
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


def run_tool(cfg: Config, name: str, args: dict, on_start=None, on_progress=None) -> dict:
    """Run agy_ask or agy_review and build the MCP tool result."""
    cwd = resolve_cwd(args.get("cwd"))
    kw = {"model": args.get("model"), "effort": args.get("effort"),
          "on_start": on_start, "on_progress": on_progress}
    if name == "agy_ask":
        r = agy_prompt(cfg, READ_ONLY_NOTE + str(args.get("prompt", "")), cwd,
                       conversation_id=args.get("conversation_id"), **kw)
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


# --------------------------------------------------------------------------- self-check

def check(cfg: Config, cwd: Path) -> int:
    """Prove on this machine that the sandbox blocks writes where it should."""
    results = []

    def probe(label, cmd, want_ok):
        try:
            rc, out, err = run_sandboxed(cfg, cmd, cwd, 30)
        except AgyError as e:
            results.append((False, label, str(e)))
            return
        ok = (rc == 0) == want_ok
        results.append((ok, label, (out + err).strip()[:200]))

    probe_name = ".agy-mcp-write-probe"
    probe("bwrap starts", ["true"], True)
    probe(f"cannot write in project ({cwd})", ["sh", "-c", f"echo x > {probe_name}"], False)
    if (cwd / probe_name).exists():
        (cwd / probe_name).unlink()
    home = Path.home().resolve()
    probe(f"cannot write in home ({home})", ["sh", "-c", f'echo x > "{home}/{probe_name}"'], False)
    if (home / probe_name).exists():
        (home / probe_name).unlink()
    for w in cfg.writable:
        probe(f"can write agy state ({w})",
              ["sh", "-c", f'echo x > "{w}/{probe_name}" && rm "{w}/{probe_name}"'], True)
    for h in cfg.hidden:
        if h.is_dir() and any(h.iterdir()):
            probe(f"hidden: {h}", ["sh", "-c", f'[ -z "$(ls -A "{h}")" ]'], True)
    if cfg.agy:
        probe(f"agy runs in sandbox ({cfg.agy})", [cfg.agy, "--version"], True)
    else:
        results.append((None, "agy installed", "not found yet: install it and sign in"))

    for ok, label, detail in results:
        mark = {True: "ok  ", False: "FAIL", None: "skip"}[ok]
        print(f"[{mark}] {label}" + (f"\n         {detail}" if detail and ok is not True else ""))
    return 1 if any(ok is False for ok in results) else 0


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="agy_mcp", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the MCP server on stdio")
    sub.add_parser("models", help="list agy models and quota")
    sub.add_parser("check", help="verify the sandbox on this machine")
    p_ask = sub.add_parser("ask", help="ask agy a read-only question")
    p_ask.add_argument("prompt")
    p_ask.add_argument("--conversation")
    p_rev = sub.add_parser("review", help="ask agy to review files and/or a diff")
    p_rev.add_argument("paths", nargs="*")
    p_rev.add_argument("--diff", dest="diff_ref", help="WORKING, a ref, or a range like main...HEAD")
    p_rev.add_argument("--focus")
    p_rev.add_argument("--no-structured", dest="structured", action="store_false",
                       help="free-text review instead of structured findings")
    for p in (p_ask, p_rev):
        p.add_argument("--model")
        p.add_argument("--effort", choices=EFFORTS)
        p.add_argument("--quiet", action="store_true", help="do not print agy's steps to stderr")
    for p in (p_ask, p_rev, sub.choices["models"], sub.choices["check"]):
        p.add_argument("--cwd")
    a = ap.parse_args(argv)

    cfg = Config()
    if a.cmd == "serve":
        Server(cfg).serve()
        return 0
    try:
        cwd = resolve_cwd(a.cwd)
        if a.cmd == "check":
            return check(cfg, cwd)
        if a.cmd == "models":
            print(agy_models(cfg, cwd))
            return 0
        progress = None if a.quiet else (lambda m: print(f"agy: {m}", file=sys.stderr, flush=True))
        if a.cmd == "ask":
            r = agy_prompt(cfg, READ_ONLY_NOTE + a.prompt, cwd, model=a.model, effort=a.effort,
                           conversation_id=a.conversation, on_progress=progress)
        else:
            r = agy_review(cfg, cwd, a.paths, a.diff_ref, a.focus, structured=a.structured,
                           model=a.model, effort=a.effort, on_progress=progress)
        print(format_result(r))
        return 1 if is_failure(r) else 0
    except AgyError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
