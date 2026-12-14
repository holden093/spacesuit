"""The terminal commands: serve, ask, review, implement, models, check and install."""
from __future__ import annotations

import argparse
import re
import sys

from . import __doc__ as package_doc
from .agy import AGY_FLAGS, AGY_SUBCOMMANDS, ANSI_RE, EFFORTS, READ_ONLY_NOTE, agy_models, agy_prompt, format_result, is_failure
from .config import Config
from .errors import AgyError
from .implement import agy_implement, format_implement
from .project import resolve_cwd
from .review import agy_review
from .sandbox import run_sandboxed
from .selfcheck import check_sandbox, probe
from .server import Server

def check(cfg: Config, cwd: Path) -> int:
    """Prove on this machine that the sandbox hides and blocks what it should.
    Returns 0 only when no probe failed."""
    results = check_sandbox(cfg, cwd)

    def probe_(label: str, script: str, *args: str, want_ok: bool = True) -> None:
        results.append(probe(cfg, cwd, label, script, *args, want_ok=want_ok))

    if cfg.agy:
        probe_(f"agy runs in sandbox ({cfg.agy})", '"$1" --version', cfg.agy)
        label = "agy --help lists every flag and subcommand that spacesuit uses"
        try:
            rc, out, err = run_sandboxed(cfg, [cfg.agy, "--help"], cwd, 30)
            text = ANSI_RE.sub("", out + err)
            if rc != 0:
                results.append(("warn", label, f"`agy --help` exited with code {rc}: {text.strip()[-200:]}"))
            else:
                missing = [f for f in AGY_FLAGS if not re.search(re.escape(f) + r"(?![a-z-])", text)]
                missing += [c for c in AGY_SUBCOMMANDS if not re.search(rf"(?m)^\s+{c}\b", text)]
                results.append(("warn", label, f"not listed: {', '.join(missing)}. An agy update may "
                                "have renamed them. Run one `ask` to make sure that spacesuit still works.")
                               if missing else (True, label, ""))
        except AgyError as e:
            results.append(("warn", label, str(e)))
    else:
        results.append((None, "agy installed", "not found yet: install it and sign in"))

    for ok, label, detail in results:
        mark = {True: "ok  ", False: "FAIL", None: "skip", "warn": "warn"}[ok]
        print(f"[{mark}] {label}" + (f"\n         {detail}" if detail and ok is not True else ""))
    return 1 if any(ok is False for ok, _, _ in results) else 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["install"]:  # the installer has its own options: ./install.sh --help
        from .installer import main as install_main
        return install_main(args[1:])
    ap = argparse.ArgumentParser(prog="spacesuit-mcp", description=(package_doc or "").split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the MCP server on stdio")
    sub.add_parser("models", help="list agy models and quota")
    sub.add_parser("check", help="verify the sandbox on this machine")
    sub.add_parser("install", help="add spacesuit to your coding agents (see ./install.sh --help)")
    p_ask = sub.add_parser("ask", help="ask agy a read-only question")
    p_ask.add_argument("prompt")
    p_ask.add_argument("--conversation")
    p_rev = sub.add_parser("review", help="ask agy to review files and/or a diff")
    p_rev.add_argument("paths", nargs="*")
    p_rev.add_argument("--diff", dest="diff_ref", help="WORKING, a ref, or a range like main...HEAD")
    p_rev.add_argument("--focus")
    p_rev.add_argument("--no-structured", dest="structured", action="store_false",
                       help="free-text review instead of structured findings")
    p_imp = sub.add_parser("implement", help="let agy change a scratch copy, and print the patch")
    p_imp.add_argument("task")
    p_imp.add_argument("--base", default="HEAD")
    p_imp.add_argument("--continue", dest="continue_from", help="the work ID of an earlier run")
    for p in (p_ask, p_rev, p_imp):
        p.add_argument("--model")
        p.add_argument("--effort", choices=EFFORTS)
        p.add_argument("--quiet", action="store_true", help="do not print agy's steps to stderr")
    for p in (p_ask, p_rev, p_imp, sub.choices["models"], sub.choices["check"]):
        p.add_argument("--cwd")
    a = ap.parse_args(args)

    try:
        cfg = Config()
    except AgyError as e:  # a bad AGY_MCP_* setting: say which, for every command
        print(f"error: {e}", file=sys.stderr)
        return 2
    if a.cmd == "serve":
        Server(cfg).serve()
        return 0
    try:
        cwd = resolve_cwd(cfg, a.cwd)
        if a.cmd == "check":
            return check(cfg, cwd)
        if a.cmd == "models":
            print(agy_models(cfg, cwd))
            return 0
        progress = None if a.quiet else (lambda m: print(f"agy: {m}", file=sys.stderr, flush=True))
        if a.cmd == "implement":
            r = agy_implement(cfg, cwd, a.task, a.base, a.continue_from, model=a.model,
                              effort=a.effort, on_progress=progress)
            print(format_implement(r))
            return 1 if is_failure(r) else 0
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
