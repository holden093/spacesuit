"""agy_implement: agy changes a scratch copy, and spacesuit returns a patch.
See docs/WRITE-MODE.md."""
from __future__ import annotations

import copy

from .agy import IMPLEMENT_NOTE, agy_prompt, format_result, implement_settings
from .errors import AgyError
from .work import MAX_INLINE_PATCH, Work

def agy_implement(cfg: Config, project: Path, task: str, base: str = "HEAD",
                  continue_from: str | None = None, **kw) -> dict:
    """agy changes a scratch copy of the project; return its summary and the patch.
    The real project never changes. See docs/WRITE-MODE.md."""
    if not task.strip():
        raise AgyError("give a task")
    if continue_from:
        work = Work.open(cfg, continue_from, project)
    else:
        work = Work.create(cfg, project, base)
    try:
        meta = work.meta()
        wcfg = copy.copy(cfg)  # shares the slots of cfg
        wcfg.writable = [*cfg.writable, work.tree]
        if not any(r == project or r in project.parents for r in cfg.masked_roots()):
            wcfg.hidden = [*cfg.hidden, project]  # a project outside the home folders
        r = agy_prompt(wcfg, IMPLEMENT_NOTE + task, work.tree, tool="implement",
                       mode="accept-edits", settings=implement_settings(cfg),
                       conversation_id=meta.get("conversation_id"), **kw)
        if r.get("conversation_id"):
            work.save_meta({**meta, "conversation_id": r["conversation_id"]})
        r.update(work.result(), work_id=work.id, patch_file=str(work.patch_file),
                 project=str(project), base=meta["base"])
    finally:
        work.unlock()
    return r


def format_implement(r: dict) -> str:
    text = r["response"].strip() or "(agy wrote no summary)"
    if r.get("error"):
        text += f"\n\nagy error: {r['error']}"
    text += f"\n\nWork ID: {r['work_id']}. Pass it as continue_from to ask agy for changes."
    if r["refused"]:
        text += ("\n\nREFUSED. Do not apply this patch. agy made changes that spacesuit does not "
                 "accept:\n" + "\n".join(f"- {x}" for x in r["refused"]))
    elif not r["files"]:
        text += "\n\nagy changed no files."
    else:
        text += "\n\nChanged files:\n" + "\n".join(f"- {f}" for f in r["files"])
        if r["warnings"]:
            text += "\n\nLook closely at these:\n" + "\n".join(f"- {w}" for w in r["warnings"])
        if len(r["patch"].encode()) <= MAX_INLINE_PATCH:
            text += f"\n\nThe patch:\n```diff\n{r['patch']}```"
        else:
            text += (f"\n\nThe patch is {len(r['patch'].encode()) // 1024} KB, too large to show "
                     f"here. Read all of {r['patch_file']} before you apply it.")
        text += ("\n\nReview the patch like a code review. If it is good, apply it in "
                 f"{r['project']} with: git apply --3way {r['patch_file']}\nThen run the tests. "
                 "To ask agy for fixes, call agy_implement again with continue_from.")
    # The refused actions, the model and the time, as for the other tools.
    return text + format_result(dict(r, response="x", error=None))[1:]
