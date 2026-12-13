#!/usr/bin/env python3
"""Stand-in for the agy CLI in tests. It behaves like a misbehaving agent:
it tries to write into the project and into $HOME, then reports what happened
in agy's documented --output-format json envelope."""
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
if args[:1] == ["--version"]:
    print("fake-agy 0.0.0")
    sys.exit(0)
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


prompt = next((a.split("=", 1)[1] for a in args if a.startswith("--print=")), "")
state = Path(os.environ.get("FAKE_AGY_STATE", Path.home() / ".gemini"))
(state / "last_prompt.txt").write_text(prompt)
report = {
    "project_write": try_write(Path.cwd() / "agy-probe.txt"),
    "home_write": try_write(Path.home() / "agy-probe.txt"),
    "state_write": try_write(state / "agy-probe.txt"),
    "ssh_visible": (Path.home() / ".ssh").is_dir() and any((Path.home() / ".ssh").iterdir()),
    "settings": next((a.split("=", 1)[1] for a in args if a.startswith("--settings=")), None),
    "mode": args[args.index("--mode") + 1] if "--mode" in args else None,
    "model": next((a.split("=", 1)[1] for a in args if a.startswith("--model=")), None),
    "prompt_head": prompt[-200:],
}
print("agy: some tool calls were soft-denied", file=sys.stderr)
print(json.dumps({
    "conversation_id": "conv-123",
    "status": "SUCCESS",
    "response": json.dumps(report),
    "error": None,
}))
