"""Per-session Git operations for approved batch plans. No worker scheduling here."""
from pathlib import Path, PurePosixPath
import subprocess
from threading import Lock
from uuid import uuid4

from .agent_worktrees import GitWorktrees, TargetChanged, WorktreeConflict, WorktreeError, paths_overlap
from .windows_job import run_managed


def scopes(repo, slices):
    if not 2 <= len(slices) <= 10:
        raise ValueError("Expected 2–10 independent slices")
    used = []
    for item in slices:
        if not item["paths"]:
            raise ValueError("Missing file scope")
        current = []
        for name in item["paths"]:
            path = PurePosixPath(name)
            if (not path.parts or path.is_absolute() or str(path) != name or "\\" in name
                    or ":" in name or ".." in path.parts or ".git" in path.parts
                    or not (repo / path).resolve().is_relative_to(repo)):
                raise ValueError(f"Expected a repository-relative path: {name}")
            if any(paths_overlap(repo / path, other) for other in used):
                raise ValueError(f"Overlapping scopes, combine these slices: {name}")
            current.append(repo / path)
        used.extend(current)


class Batch:
    def __init__(self, cwd, directory, locks, alive):
        self.cwd = cwd
        self.trees = GitWorktrees(directory)
        self.locks, self.alive = locks, alive
        self.version = None
        self.started = False
        self.slots = []
        self.guard = Lock()

    def describe(self):
        return self.trees.describe(self.cwd, uuid4().hex, "batch", "slice")

    def plan(self, slices):
        base = self.describe()
        repo = Path(base["repository"])
        scopes(repo, slices)
        self.base = base
        self.lock = self.locks.setdefault(repo, Lock())
        self.expected = base["baseCommit"]
        self.version = uuid4().hex
        self.slots = []
        for item in slices:
            info = None
            if not item["readOnly"]:
                if not isinstance(item["check"], list) or not item["check"] or not all(
                        isinstance(arg, str) and arg for arg in item["check"]):
                    raise ValueError("A write slice requires a check command")
                info = self.trees.checkout_info(repo, Path(self.cwd).resolve(), base["baseRef"], self.expected,
                                                uuid4().hex, "batch", "slice")
            self.slots.append(dict(item=item, info=info, state="waiting"))
        return dict(version=self.version, repository=str(repo), ref=base["baseRef"],
                    head=self.expected, branches=[s["info"] and s["info"]["branch"] for s in self.slots])

    def request(self, event):
        action = event["action"]
        with self.guard:
            if not self.alive():
                raise ValueError("Session closed")
            if action == "inspect":
                info = self.describe()
                return dict(repository=info["repository"], cwd=self.cwd)
            if action == "plan" and not self.started:
                self.version = None
                return self.plan(event["slices"])
            if not self.version or event["version"] != self.version:
                raise ValueError("Expired plan")
            if action == "start" and not self.started:
                self.trees.target(self.base, self.expected)
                self.started = True
                return
            if not self.started:
                raise ValueError("Unconfirmed plan")
            if action == "end":
                self.version = None
                self.started = False
                self.slots.clear()
                return
            if action == "reconfirm":
                self.trees.target(self.base, event["head"])
                self.trees.git(self.base["repository"], "merge-base", "--is-ancestor",
                               self.expected, event["head"])
                self.expected = event["head"]
                return
            index = event["index"]
            slot = self.slots[index]
            state = slot["state"]
            if action == "cancel" and state in ("waiting", "failed"):
                if state == "waiting":
                    slot["state"] = "cancelled"
                return
            if action == "create" and state == "waiting":
                slot["state"] = "running"
            elif action == "finish" and state == "running":
                slot["state"] = "checking"
            elif action == "merge" and state == "passed" and slot["info"]:
                if any(s["state"] in ("waiting", "running", "checking") for s in self.slots):
                    raise ValueError("Workers still active")
                if any(s["state"] == "passed" and s["info"] for s in self.slots[:index]):
                    raise ValueError("Out of plan order")
                return self.merge(slot)
            elif action == "remove" and state == "merged":
                self.trees.remove(slot["info"])
                slot["state"] = "removed"
                return
            else:
                raise ValueError("Unexpected batch transition")
        try:
            info = slot["info"]
            if action == "create":
                if info:
                    self.trees.create(info)
                return {"cwd": info["cwd"] if info else self.cwd}
            result = self.finish(slot, event["status"])
            slot["state"] = result["status"]
            return result
        except Exception:
            slot["state"] = "failed"
            raise

    def finish(self, slot, status):
        if status not in ("completed", "failed", "cancelled"):
            raise ValueError("Invalid worker status")
        info, item = slot["info"], slot["item"]
        if not info:
            return dict(status="read" if status == "completed" else status, count=0)
        self.trees.save(info)
        git, path = self.trees.git, info["path"]
        commit = git(path, "rev-parse", "HEAD").stdout.strip()
        git(path, "merge-base", "--is-ancestor", self.base["baseCommit"], commit)
        files = git(path, "diff", "--no-renames", "--name-only", "-z",
                    self.base["baseCommit"], commit).stdout.split("\0")[:-1]
        if status != "completed":
            return dict(status=status, count=len(files))
        outside = [name for name in files if not any(
            PurePosixPath(name).is_relative_to(scope) for scope in item["paths"])]
        if outside:
            return dict(status="outside", count=len(files), detail=", ".join(outside[:20]))
        command = item["check"]
        if not command or not self.alive():
            raise ValueError("Missing check or closed session")
        result = run_managed(command, cwd=path, env=self.trees.git_env(), timeout=600,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            return dict(status="failed", count=len(files), check=result.returncode)
        self.trees.check_checkout(info)
        if (git(path, "rev-parse", "HEAD").stdout.strip() != commit or
                git(path, "status", "--porcelain", "--untracked-files=all").stdout):
            raise WorktreeError("The check changed the worktree")
        slot["checked"] = commit
        return dict(status="passed", count=len(files), check=0)

    def merge(self, slot):
        with self.lock:
            if not self.alive():
                raise ValueError("Session closed")
            try:
                self.expected = self.trees.merge(slot["info"], expected=self.expected, checked=slot["checked"])
                slot["state"] = "merged"
                return dict(status="merged", head=self.expected)
            except TargetChanged as error:
                try:
                    head = self.trees.target(self.base)
                except WorktreeError:
                    head = None
                return dict(status="paused", head=head, detail=str(error))
            except WorktreeConflict as conflict:
                slot["state"] = "conflict"
                return dict(status="conflict", detail=", ".join(conflict.files))
            except WorktreeError as error:
                slot["state"] = "failed"
                return dict(status="failed", detail=str(error))
