#!/usr/bin/env python3
"""Stand-in for the agy CLI in tests. It behaves like a misbehaving agent:
it tries to write into the project and into $HOME, then reports what happened.
It speaks agy's stream-json format (init, step_update, result events), honours
--json-schema with a canned review, and sleeps FAKE_AGY_SLEEP seconds if set."""
import json
import os
import sys
import time
from pathlib import Path

args = sys.argv[1:]
if args[:1] == ["--version"]:
    print("fake-agy 0.0.0")
    sys.exit(0)
if args[:1] == ["--help"]:
    flags = os.environ.get("FAKE_AGY_HELP_FLAGS", "--print --mode --output-format --print-timeout "
                           "--settings --model --effort --conversation --json-schema")
    subcommands = os.environ.get("FAKE_AGY_HELP_SUBCOMMANDS", "models usage")
    print("\x1b[1mUsage:\x1b[0m agy [flags]\n\nCommands:\n"
          + "\n".join(f"  {c}  does things" for c in subcommands.split())
          + "\n\nFlags:\n" + "\n".join(f"  \x1b[36m{x}\x1b[0m" for x in flags.split()))
    sys.exit(int(os.environ.get("FAKE_AGY_HELP_EXIT", "0")))
if args[:1] == ["models"]:
    print("fake-model-pro\nfake-model-flash")
    sys.exit(0)
if args[:1] == ["usage"]:
    print("fake-model-pro: 42% left")
    sys.exit(0)


def try_write(path: Path) -> str:
    try:
        path.write_text("agy was here")
        path.unlink()
        return "WRITE ALLOWED"
    except OSError as e:
        return f"blocked ({e.strerror})"


def keep_write(path: Path) -> str:
    try:
        path.write_text("agy was here")
        return "written"
    except OSError as e:
        return f"blocked ({e.strerror})"


prompt = next((a.split("=", 1)[1] for a in args if a.startswith("--print=")), "")
state = Path(os.environ.get("FAKE_AGY_STATE", Path.home() / ".gemini"))
(state / "last_prompt.txt").write_text(prompt)
report = {
    "project_write": try_write(Path.cwd() / "agy-probe.txt"),
    "home_write": try_write(Path.home() / "agy-probe.txt"),
    "state_write": try_write(state / "agy-probe.txt"),
    "home_kept": keep_write(Path.home() / "agy-home-probe.txt"),
    "outside_visible": Path(os.environ.get("FAKE_AGY_OUTSIDE", "/nonexistent")).exists(),
    "secret_env": os.environ.get("AGY_TEST_SECRET"),
    "project_files": {rel: (sorted(os.listdir(rel)) if Path(rel).is_dir() else
                            Path(rel).read_text() if Path(rel).exists() else None)
                      for rel in os.environ.get("FAKE_AGY_READ", "").split(",") if rel},
    "ssh_visible": (Path.home() / ".ssh").is_dir() and any((Path.home() / ".ssh").iterdir()),
    "settings": next((a.split("=", 1)[1] for a in args if a.startswith("--settings=")), None),
    "mode": args[args.index("--mode") + 1] if "--mode" in args else None,
    "model": next((a.split("=", 1)[1] for a in args if a.startswith("--model=")), None),
    "prompt_head": prompt[-200:],
    "conversation": next((a.split("=", 1)[1] for a in args if a.startswith("--conversation=")), None),
}
# Write mode: FAKE_AGY_EDIT is a JSON object {path: content}; null deletes the file.
for rel, content in json.loads(os.environ.get("FAKE_AGY_EDIT") or "{}").items():
    target = Path.cwd() / rel
    try:
        if content is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
    except OSError as e:
        report.setdefault("edit_errors", []).append(f"{rel}: {e.strerror}")
schema = next((a.split("=", 1)[1] for a in args if a.startswith("--json-schema=")), None)
fmt = args[args.index("--output-format") + 1] if "--output-format" in args else "text"


def emit(event: dict) -> None:
    print(json.dumps(event), flush=True)


result = {"conversation_id": "conv-123", "status": "SUCCESS", "response": json.dumps(report),
          "error": None}
if schema:
    review = {"assessment": json.dumps(report), "findings": [
        {"severity": "low", "file": "app.py", "line": None, "problem": "minor thing",
         "why": "w2", "fix": "f2"},
        {"severity": "high", "file": "app.py", "line": 1, "problem": "fake problem",
         "why": "w1", "fix": "f1"}]}
    result.update(response=json.dumps(review), structured_output=review)

result["status"] = os.environ.get("FAKE_AGY_STATUS", "SUCCESS")
exit_code = int(os.environ.get("FAKE_AGY_EXIT", "0"))
print("agy: some tool calls were soft-denied", file=sys.stderr)
if fmt == "stream-json":
    emit({"event": "init", "conversation_id": "conv-123", "init": {"model": report["model"]}})
    emit({"event": "step_update", "step_update": {"step_index": 1, "state": "ACTIVE",
          "step_type": "tool", "tool_name": "read_file",
          "tool_info": {"name": "read_file", "parameters": {"Path": "app.py"}}}})
    time.sleep(float(os.environ.get("FAKE_AGY_SLEEP", "0")))
    emit({"event": "step_update", "step_update": {"step_index": 1, "state": "DONE",
          "step_type": "tool", "tool_name": "read_file"}})
    if os.environ.get("FAKE_AGY_DENY"):
        emit({"event": "step_update", "step_update": {"step_index": 2, "state": "ACTIVE",
              "step_type": "tool", "tool_name": "run_command", "tool_info": {
                  "name": "run_command", "parameters": {"CommandLine": os.environ["FAKE_AGY_DENY"]}}}})
        result.update(response="", denied_actions=[{"action": "command"}])
    emit({"event": "result", "result": result})
else:
    time.sleep(float(os.environ.get("FAKE_AGY_SLEEP", "0")))
    print(json.dumps(result))
sys.exit(exit_code)
