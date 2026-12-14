"""Run the agy program in headless mode inside the sandbox, and read its answer."""
from __future__ import annotations

import json
import re
import time

from .config import model_defaults, pick_model
from .errors import AgyError
from .project import find_project_hidden
from .sandbox import run_sandboxed, run_streaming

MAX_PROMPT_BYTES = 120_000  # one argv string may not exceed 128 KiB on Linux


EFFORTS = ["none", "low", "medium", "high", "xhigh", "max"]


ID_RE = re.compile(r"^[A-Za-z0-9._:-]+$")


# Commands agy may run without asking. Headless agy cannot ask, so anything else is refused.
# A rule matches a command by its first words, so no command here may be able to start
# another program: `find -exec`, `rg --pre` and `git grep -O` can, so they are not here.
# agy has its own tools to search files.
ALLOWED_COMMANDS = [
    "git diff", "git log", "git show", "git status", "git blame", "git ls-files",
    "git rev-parse", "git branch", "ls", "cat", "head", "tail", "wc", "grep",
    "tree", "file", "stat",
]


# Never on the list: each can run a program that its arguments name.
EXEC_CAPABLE = ["find", "rg", "git grep", "xargs", "env", "sh", "bash", "awk", "sed", "python3"]


# Read-only mode: agy's file-write tool is denied everywhere. The sandbox blocks writes to
# the project anyway; this rule also keeps agy from writing new files into its own state
# folders, which agy loads again on later runs.
AGY_SETTINGS = json.dumps({"permissions": {"allow": [f"command({c})" for c in ALLOWED_COMMANDS],
                                           "deny": ["write_file(*)"]}})


# Write mode: agy changes files in a scratch copy and runs no commands at all. Code that
# agy writes must never run during the call (see docs/WRITE-MODE.md).
def implement_settings(cfg: "Config") -> str:
    """Write mode: no commands at all, and no writes with agy's write tool into agy's own
    state folders (settings or plugins written there would change agy's later runs).
    agy's own bookkeeping (conversations, logs) does not use the write tool."""
    state = sorted({str(p) for p in [*cfg.state_readonly, *cfg.writable]})
    return json.dumps({"permissions": {"allow": [],
                                       "deny": ["command(*)", *[f"write_file({p})" for p in state]]}})


IMPLEMENT_NOTE = (
    "You work for another coding agent. You are in a scratch copy of its project. Make the "
    "change that the task asks for: edit and create files with your file tools. You cannot "
    "run shell commands, so do not try to run tests or builds. Do not commit. Change only "
    "what the task needs. When you are done, end with a short summary: which files you "
    "changed, why, and what the other agent must test.\n\nTask:\n"
)


READ_ONLY_NOTE = (
    "You are being consulted by another coding agent as a read-only advisor. "
    "You run in a read-only sandbox: you cannot modify files, so do not try. "
    "Read whatever files you need, then answer directly.\n\n"
)


# The agy flags that spacesuit passes. check() looks for each one in `agy --help`.
AGY_FLAGS = ["--print", "--mode", "--output-format", "--print-timeout", "--settings",
             "--model", "--effort", "--conversation", "--json-schema"]


# The agy subcommands that agy_models() runs.
AGY_SUBCOMMANDS = ["models", "usage"]


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def agy_prompt(cfg: Config, prompt: str, cwd: Path, *, model: str | None = None,
               effort: str | None = None, conversation_id: str | None = None,
               json_schema: dict | None = None, tool: str = "ask", on_start=None,
               on_progress=None, cancelled=None, mode: str = "plan",
               settings: str = AGY_SETTINGS) -> dict:
    """Run one headless agy prompt inside the sandbox, in plan mode unless mode says else.

    on_progress(message) is called for each step agy starts, e.g. "read_file app.py".
    With json_schema, agy must answer in that shape; the result's "structured" holds it.
    """
    agy = cfg.require_agy()
    size = len(prompt.encode("utf-8"))
    if size > MAX_PROMPT_BYTES:
        raise AgyError(f"prompt is {size} bytes; the limit is {MAX_PROMPT_BYTES}. "
                       "Point agy at files instead of pasting their content.")
    model = pick_model(cfg, model, tool)
    cmd = [agy, f"--print={prompt}", "--mode", mode, "--output-format", "stream-json",
           "--print-timeout", f"{cfg.timeout}s", f"--settings={settings}"]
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

    last_command: list[str] = []

    def on_line(line: str) -> None:
        message = describe_step(line)
        if message and message.startswith("run_command "):
            last_command[:] = [message.removeprefix("run_command ")]
        if message and on_progress:
            on_progress(message)

    project_hidden, truncated = find_project_hidden(cfg, cwd)
    if truncated and on_progress:
        on_progress("spacesuit: the search for secret files stopped at a limit; some deep files may be visible")
    with cfg.slots:
        if cancelled and cancelled():
            # Cancelled while it waited for a free slot: never start agy, use no quota.
            raise AgyError("cancelled before agy started")
        if on_progress:
            on_progress("agy started")
        started = time.monotonic()
        rc, out, err = run_streaming(cfg, cmd, cwd, cfg.timeout + 30, on_start, on_line,
                                     project_hidden=project_hidden)
        duration = time.monotonic() - started
    result = parse_envelope(rc, out, err)
    result.update(model=model, duration_s=round(duration, 1))
    if "command" in result["denied"] and last_command:
        # agy stops at its first refused command, so the last one that it started is it.
        result["refused_command"] = last_command[0]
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
    status = str(env.get("status") or ("SUCCESS" if rc == 0 else "ERROR"))
    if rc != 0 and status == "SUCCESS":
        # agy crashed or was killed after it reported a result: do not trust the result.
        status = "ERROR"
        error = error or f"agy exited with code {rc} after it reported success"
    if status == "WAITING":
        # agy stopped to wait for an approval that nobody can give in headless mode.
        error = error or ("agy stopped and waited for an approval, so the answer is "
                          "incomplete. Ask again in different words.")
    structured = env.get("structured_output")
    denied = [d.get("action") for d in env.get("denied_actions") or [] if isinstance(d, dict)]
    return {
        "status": status,
        "response": env.get("response") or "",
        "structured": structured if isinstance(structured, dict) else None,
        "conversation_id": env.get("conversation_id"),
        "error": error if isinstance(error, str) else (json.dumps(error) if error else None),
        "denied": [d for d in denied if d],
        "exit_code": rc,
        "stderr": err.strip()[-2000:],
    }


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
    return "\n\n".join(sections) + "\n\n" + model_defaults(cfg)


def format_result(r: dict) -> str:
    text = r["response"].strip() or "(agy returned no answer)"
    if r.get("error"):
        text += f"\n\nagy error: {r['error']}"
    if r.get("denied"):
        text += ("\n\nagy was refused these actions (not on the read-only allow-list): "
                 + ", ".join(r["denied"]))
        if r.get("refused_command") and r.get("work_id"):
            text += (f"\nThe refused command was: {r['refused_command']}\nIn write mode, agy can "
                     "run no commands. Run tests yourself after you apply the patch.")
        elif r.get("refused_command"):
            text += (f"\nThe refused command was: {r['refused_command']}\nAllowed are only these "
                     f"commands, with no pipes, `&&`, or redirection: {', '.join(ALLOWED_COMMANDS)}. "
                     "Ask again, and tell agy to avoid that command.")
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
    if "work_id" in r:  # agy_implement: a summary is nice to have, a usable patch is not
        return r["status"] != "SUCCESS" or bool(r["refused"])
    return r["status"] != "SUCCESS" or not r["response"].strip()


def log_call(cfg: Config, **fields) -> None:
    try:
        cfg.log_path.parent.mkdir(parents=True, exist_ok=True)
        with cfg.log_path.open("a") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **fields}) + "\n")
    except OSError:
        pass
