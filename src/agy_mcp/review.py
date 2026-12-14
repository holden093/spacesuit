"""agy_review: a code review by agy, as text and as structured findings."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .agy import READ_ONLY_NOTE, agy_prompt
from .errors import AgyError
from .sandbox import run_sandboxed

REF_RE = re.compile(r"^[A-Za-z0-9._/~^@{}-]+(\.\.\.?[A-Za-z0-9._/~^@{}-]+)?$")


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


def diff_command(cfg: Config, cwd: Path, ref: str) -> str:
    """Validate ref, make sure the diff is not empty, and return the command agy should run."""
    if ref.upper() == "WORKING":
        ref = "HEAD"
    elif not REF_RE.match(ref) or ref.startswith("-"):
        raise AgyError(f"diff_ref {ref!r} is not a valid git ref or range")
    # Inside the sandbox, and with no external diff, textconv or fsmonitor program:
    # git runs nothing that the repository configures.
    rc, out, err = run_sandboxed(cfg, ["git", "-c", "core.fsmonitor=false", "diff", "--no-ext-diff",
                                       "--no-textconv", "--stat", ref, "--"], cwd, 60)
    if rc != 0:
        raise AgyError(f"git diff failed: {err.strip()}")
    if not out.strip():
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
    outside = [p for p in paths if not Path(os.path.realpath(cwd / p)).is_relative_to(cwd)]
    if outside:
        raise AgyError(f"these paths are outside the project {cwd}: {', '.join(outside)}")
    missing = [p for p in paths if not (cwd / p).exists()]
    if missing:
        raise AgyError(f"these paths do not exist under {cwd}: {', '.join(missing)}")
    diff_cmd = diff_command(cfg, cwd, diff_ref) if diff_ref else None
    r = agy_prompt(cfg, build_review_prompt(paths, diff_cmd, focus), cwd, tool="review",
                   json_schema=REVIEW_SCHEMA if structured else None, **kw)
    review = valid_review(r["structured"]) if structured else None
    if review is not None:
        r["response"] = render_review(review)
    elif r["structured"] is not None and not r["response"].strip():
        # agy answered in an unexpected shape: show it as it is instead of losing it.
        r["response"] = json.dumps(r["structured"], indent=2)
    r["structured"] = review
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
