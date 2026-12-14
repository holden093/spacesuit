"""The scratch copy for agy_implement (write mode). See docs/WRITE-MODE.md.

agy changes files in <work>/tree/. The scratch git repository <work>/repo.git is outside
the tree, so agy never sees a git directory. Every git command runs in the git sandbox of
agy_sandbox (no network, no D-Bus, no user or system git config). This module never
changes the real project: it only reads it, and it returns a patch.

It belongs to the sandbox layer: it never imports a module of the agy layer."""
from __future__ import annotations

import fcntl
import fnmatch
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from .errors import AgyError
from .gitbox import run_git
from .project import AGENT_DIRS

WORK_ROOT = Path(os.path.expanduser(os.environ.get("AGY_MCP_WORK", "~/.cache/spacesuit/work")))


WORK_ID_RE = re.compile(r"^[0-9a-f]{12}$")


REF_RE = re.compile(r"^[A-Za-z0-9._/~^@{}-]+$")


MAX_WORK = 20                      # work folders kept


MAX_FILES = 50_000


MAX_BYTES = 500 * 1024 * 1024


MAX_INLINE_PATCH = 100 * 1024


BASELINE = "refs/heads/baseline"


# Changes that a review must look at closely: agent and editor configuration, CI, and git
# settings that a checkout obeys.
SENSITIVE = [".claude/*", ".codex/*", ".opencode/*", ".mcp.json", ".gitattributes",
             ".gitmodules", ".envrc", ".vscode/*", ".github/workflows/*", "Makefile",
             "*.mk", "setup.py", "package.json", "pyproject.toml", "Dockerfile", "*.sh"]


def _match(name: str, patterns) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def hidden_by(cfg: SandboxConfig, rel: str) -> bool:
    """True if a part of the path matches the secret patterns (and not the keep patterns)."""
    return any(_match(part, cfg.project_hide) and not _match(part, cfg.project_keep)
               for part in rel.split("/"))


def safe_rel(rel: str) -> bool:
    """A tree path that stays inside the tree: relative, no '..', no '.git' part."""
    parts = rel.split("/")
    return (bool(rel) and not rel.startswith("/") and "\0" not in rel
            and all(p not in ("", ".", "..") and p.casefold() != ".git" for p in parts))


class Work:
    """One work folder: <root>/<id>/{tree, repo.git, meta.json, lock, result.patch}."""

    def __init__(self, cfg: SandboxConfig, work_id: str, root: Path = None) -> None:
        if not WORK_ID_RE.match(work_id or ""):
            raise AgyError("the work ID must be 12 hex characters, as agy_implement returned it")
        self.cfg = cfg
        self.id = work_id
        self.dir = (root or WORK_ROOT) / work_id
        self.tree = self.dir / "tree"
        self.repo = self.dir / "repo.git"
        self.patch_file = self.dir / "result.patch"
        self._lock = None

    # ----- life cycle

    @classmethod
    def create(cls, cfg: SandboxConfig, project: Path, base: str, root: Path = None) -> "Work":
        root = root or WORK_ROOT
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        cleanup(root)
        w = cls(cfg, uuid.uuid4().hex[:12], root)
        w.dir.mkdir(mode=0o700)
        w.lock()
        try:
            sha = resolve_base(cfg, project, base)
            w.copy_from(project, sha)
            w.git("init", "-q", "--template=", "-b", "work")
            w.git("add", "-f", "-A")
            w.git("commit", "-q", "--no-verify", "--allow-empty", "-m", f"baseline {sha}")
            w.git("update-ref", BASELINE, "HEAD")
            w.save_meta({"project": str(project), "base": sha, "conversation_id": None,
                         "created": time.time()})
        except BaseException:
            w.unlock()
            shutil.rmtree(w.dir, ignore_errors=True)
            raise
        return w

    @classmethod
    def open(cls, cfg: SandboxConfig, work_id: str, project: Path, root: Path = None) -> "Work":
        w = cls(cfg, work_id, root)
        if not (w.dir / "meta.json").is_file():
            raise AgyError(f"work {work_id} does not exist. Only the latest {MAX_WORK} are kept.")
        if w.meta()["project"] != str(project):
            raise AgyError(f"work {work_id} belongs to the project {w.meta()['project']}, "
                           f"not to {project}")
        w.lock()
        os.utime(w.dir)  # the newest work folders are kept
        return w

    def lock(self) -> None:
        f = open(self.dir / "lock", "a")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            raise AgyError(f"work {self.id} is in use by another call. Wait for it to finish.")
        self._lock = f

    def unlock(self) -> None:
        if self._lock:
            self._lock.close()
            self._lock = None

    def meta(self) -> dict:
        return json.loads((self.dir / "meta.json").read_text())

    def save_meta(self, data: dict) -> None:
        tmp = self.dir / "meta.json.tmp"
        tmp.write_text(json.dumps(data))
        tmp.replace(self.dir / "meta.json")

    def git(self, *args: str, input: bytes | None = None) -> bytes:
        return run_git(self.cfg, self.dir, [f"--git-dir={self.repo}", f"--work-tree={self.tree}",
                                            *args], writable=[self.dir], input=input)

    # ----- the copy

    def copy_from(self, project: Path, sha: str) -> None:
        """Write the files of commit sha into the tree, without git's checkout machinery:
        no .gitattributes, no filters, no hooks. Secret files and agy customization
        folders stay out."""
        listing = run_git(self.cfg, project, ["ls-tree", "-r", "-z", "-l", "--full-tree", sha],
                          readable=[project])
        entries, total = [], 0
        for record in listing.split(b"\0"):
            if not record:
                continue
            head, _, path = record.partition(b"\t")
            mode, kind, oid, size = head.split()
            rel = path.decode("utf-8", "surrogateescape")
            if kind != b"blob" or mode not in (b"100644", b"100755", b"120000"):
                continue  # submodules and other special entries
            if not safe_rel(rel) or hidden_by(self.cfg, rel):
                continue
            total += int(size)
            entries.append((mode, oid.decode(), rel))
            if len(entries) > MAX_FILES or total > MAX_BYTES:
                raise AgyError(f"the project is too large for a scratch copy "
                               f"(limit {MAX_FILES} files or {MAX_BYTES // 2**20} MB)")
        self.tree.mkdir(mode=0o700)
        blobs = run_git(self.cfg, project, ["cat-file", "--batch"], readable=[project],
                        input="".join(f"{oid}\n" for _, oid, _ in entries).encode())
        pos, links = 0, []
        for mode, oid, rel in entries:
            header_end = blobs.index(b"\n", pos)
            got_oid, _, size = blobs[pos:header_end].split()
            if got_oid.decode() != oid:
                raise AgyError("git cat-file returned an unexpected object")
            data = blobs[header_end + 1:header_end + 1 + int(size)]
            pos = header_end + 1 + int(size) + 1
            if mode == b"120000":
                links.append((rel, data))  # last, so no file is written through a link
                continue
            target = self._target(rel)
            target.write_bytes(data)
            target.chmod(0o755 if mode == b"100755" else 0o644)
        for rel, data in links:
            target = self._target(rel)
            if not os.path.lexists(target):
                os.symlink(os.fsdecode(data), target)

    def _target(self, rel: str) -> Path:
        """The path of rel in the tree. Its folder must be a real folder inside the tree."""
        target = self.tree / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        parent = Path(os.path.realpath(target.parent))
        if parent != self.tree and self.tree not in parent.parents:
            raise AgyError(f"refused to write {rel}: its folder leaves the scratch copy")
        return target

    # ----- the result

    def result(self) -> dict:
        """Stage everything that agy changed and return the patch, the changed files, the
        warnings, and the reasons to refuse."""
        refused = [f"{p.relative_to(self.tree)}: agy made a git file or folder"
                   for p in self._git_entries()]
        if refused:
            # git would treat a nested .git as a repository of its own: never stage it.
            return {"refused": refused, "warnings": [], "files": [], "patch": ""}
        self.git("add", "-f", "-A")
        raw = self.git("diff", "--cached", "--raw", "-z", "--no-renames", BASELINE)
        patch = self.git("diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-color",
                         "--no-renames", BASELINE).decode("utf-8", "replace")
        numstat = self.git("diff", "--cached", "--numstat", "-z", "--no-renames", BASELINE)
        binary = {r.split(b"\t", 2)[2].decode("utf-8", "surrogateescape")
                  for r in numstat.split(b"\0") if r.startswith(b"-\t-\t")}
        files, warnings, refused = [], [], []
        items = raw.split(b"\0")
        for i in range(0, len(items) - 1, 2):
            meta, rel = items[i].decode(), items[i + 1].decode("utf-8", "surrogateescape")
            old_mode, new_mode, _, _, status = meta.lstrip(":").split()
            files.append(f"{status} {rel}")
            name = rel.rsplit("/", 1)[-1]
            if any(_match(part, AGENT_DIRS) for part in rel.split("/")):
                refused.append(f"{rel}: an agy customization folder (agy loads hooks from it)")
            elif status == "A" and hidden_by(self.cfg, rel):
                refused.append(f"{rel}: a new file with a secret file name")
            if new_mode == "120000":
                warnings.append(f"{rel}: a symlink. Check where it points.")
            if new_mode == "100755" and old_mode != "100755":
                warnings.append(f"{rel}: now an executable file")
            if rel in binary:
                warnings.append(f"{rel}: a binary file. It is not in the patch.")
            if _match(rel, SENSITIVE) or _match(name, SENSITIVE):
                warnings.append(f"{rel}: configuration that tools run or obey. Review it closely.")
        self.patch_file.write_text(patch)
        return {"refused": refused, "warnings": warnings, "files": files, "patch": patch}

    def _git_entries(self) -> list[Path]:
        found = []
        for folder, dirs, names in os.walk(self.tree):
            for n in [*dirs, *names]:
                if n.casefold() == ".git":
                    found.append(Path(folder) / n)
        return found


def resolve_base(cfg: SandboxConfig, project: Path, base: str) -> str:
    """The commit ID of base. One commit: no range, nothing that starts with '-'."""
    if not base or base.startswith("-") or ".." in base or not REF_RE.match(base):
        raise AgyError(f"base {base!r} is not one git commit (for example HEAD or main)")
    if not (project / ".git").exists():
        raise AgyError(f"{project} is not the top folder of a git repository")
    out = run_git(cfg, project, ["rev-parse", "--verify", "--quiet", "--end-of-options",
                                 f"{base}^{{commit}}"], readable=[project], check=False)
    sha = out.decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        raise AgyError(f"base {base!r} is not a commit in {project}")
    return sha


def cleanup(root: Path) -> None:
    """Keep the newest MAX_WORK - 1 work folders (a new one comes next). Skip locked ones."""
    folders = sorted((d for d in root.iterdir() if d.is_dir() and WORK_ID_RE.match(d.name)),
                     key=lambda d: d.stat().st_mtime, reverse=True)
    for d in folders[MAX_WORK - 1:]:
        try:
            with open(d / "lock", "a") as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue  # in use
