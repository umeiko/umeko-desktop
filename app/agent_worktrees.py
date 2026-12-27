"""Git worktrees owned by super_agent requests.

Directory isolation follows @wjj865-code/dsh-orchestrator 0.33.1
(src/write-guard.js, src/worktree.js). Sync and merge follow
opencode-mission-control 2.0.1 (src/tools/{sync,merge}.ts, src/lib/worktree.ts).
Notices: ../licenses/{dsh-orchestrator,opencode-mission-control}-MIT.txt.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
from threading import Lock
from unicodedata import normalize


class WorktreeError(ValueError):
    pass


class TargetChanged(WorktreeError):
    """The approved branch or commit is no longer checked out."""


class WorktreeConflict(WorktreeError):
    def __init__(self, files):
        self.files = files
        super().__init__("合并冲突。原目录和任务分支均已保留。\n" + "\n".join(files))


def name_part(value, fallback):
    words = re.findall(r"[^\W_]+", normalize("NFKC", value).casefold())
    return "-".join(words)[:18].rstrip("-") or fallback


def worktree_display(info):
    path = Path(info["path"])
    if re.fullmatch(r"[0-9a-f]{32}", path.name):
        # Keep legacy checkouts addressable by their stored path and ref.
        return {"branch": f"umeko/task-{path.name[:8]}…",
                "path": str(path.with_name(path.name[:8] + "…"))}
    return {"branch": info["branch"], "path": info["path"]}


def paths_overlap(left, right):
    """Directory containment includes the whole directory component."""
    if not left or not right:
        return False
    left, right = Path(left).resolve(), Path(right).resolve()
    return left.is_relative_to(right) or right.is_relative_to(left)


class GitWorktrees:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.creation_lock = Lock()

    @staticmethod
    def git_env():
        env = {key: value for key, value in os.environ.items() if key not in {
            "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
            "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
        }}
        env.update(LC_ALL="C", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
        return env

    @staticmethod
    def git(cwd, *args, accepted=(0,)):
        try:
            from .windows_job import run_managed
            result = run_managed(
                ["git", "-c", "core.quotepath=false", "-C", str(cwd), *args],
                env=GitWorktrees.git_env(), capture_output=True, encoding="utf-8", errors="replace",
                timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except FileNotFoundError:
            raise WorktreeError("找不到 Git。请安装 Git 并将其加入 PATH。") from None
        except subprocess.TimeoutExpired:
            raise WorktreeError("Git 操作超时。请检查工作树和分支后再试。") from None
        if result.returncode not in accepted:
            reason = result.stderr.strip() or result.stdout.strip()
            raise WorktreeError(reason[:4000] or f"Git 退出码 {result.returncode}")
        return result

    def describe(self, cwd, identifier, member="", task=""):
        if not re.fullmatch(r"[0-9a-f]{32}", identifier):
            raise WorktreeError("任务标识无效。")
        result = self.git(cwd, "rev-parse", "--show-toplevel", accepted=(0, 128))
        if result.returncode:
            raise WorktreeError("任务目录不是可用的 Git 仓库。")
        repo = Path(result.stdout.strip()).resolve()
        working_directory = Path(cwd).resolve()
        if self.directory.is_relative_to(repo):
            raise WorktreeError("请将应用数据目录放在任务仓库之外。")
        ref = self.git(repo, "symbolic-ref", "-q", "HEAD", accepted=(0, 1)).stdout.strip()
        if not ref.startswith("refs/heads/"):
            raise WorktreeError("原目录需要检出一个 Git 分支。")
        result = self.git(repo, "rev-parse", "--verify", "HEAD", accepted=(0, 128))
        if result.returncode:
            raise WorktreeError("Git 仓库需要至少一次提交。")
        return self.checkout_info(repo, working_directory, ref, result.stdout.strip(), identifier, member, task)

    def checkout_info(self, repo, working_directory, ref, commit, identifier, member, task):
        stem = f"{name_part(member, 'member')}-{name_part(task, 'task')}-{identifier[:8]}"
        name = stem
        attempt = 1
        while os.path.lexists(self.directory / name) or self.git(
            repo, "show-ref", "--verify", "--quiet", f"refs/heads/umeko/{name}",
            accepted=(0, 1),
        ).returncode == 0:
            attempt += 1
            name = f"{stem}-{attempt}"
        path = self.directory / name
        return {
            "repository": str(repo), "baseRef": ref, "baseCommit": commit,
            "branch": f"umeko/{name}", "path": str(path),
            "cwd": str(path / working_directory.relative_to(repo)),
        }

    def create(self, info):
        # Resolve the child only after its parent exists. On Windows a sibling
        # creating the directory midway through resolve() can change the result.
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.managed_path(info)
        self.git(info["repository"], "worktree", "add", "-b", info["branch"],
                 str(path), info["baseCommit"])
        if not Path(info["cwd"]).is_dir():
            raise WorktreeError("原会话的子目录没有出现在任务分支中。")

    def managed_path(self, info):
        path = Path(info["path"])
        if path != self.directory / path.name or path.resolve() != path:
            raise WorktreeError("这不是本应用创建的任务工作树。")
        if re.fullmatch(r"[0-9a-f]{32}", path.name):
            branch = f"umeko/task-{path.name}"
        elif re.fullmatch(r"[^\W_]+(?:-[^\W_]+)*-[0-9a-f]{8}(?:-[0-9]+)?", path.name):
            branch = f"umeko/{path.name}"
        else:
            raise WorktreeError("这不是本应用创建的任务工作树。")
        if info["branch"] != branch:
            raise WorktreeError("工作树与任务分支不匹配。")
        return path

    def check_checkout(self, info):
        path = self.managed_path(info)
        entries = self.git(info["repository"], "worktree", "list", "--porcelain", "-z").stdout
        for entry in entries.split("\0\0"):
            fields = entry.split("\0")
            if fields[0].startswith("worktree ") and Path(fields[0][9:]).resolve() == path:
                if f'branch refs/heads/{info["branch"]}' in fields:
                    return path
                raise WorktreeError("任务工作树已切换分支，请在 Git 中检查。")
        raise WorktreeError("任务工作树不存在或已被移动。")

    def save(self, info):
        path = self.check_checkout(info)
        self.git(path, "add", "-A")
        changed = self.git(path, "diff", "--cached", "--quiet", accepted=(0, 1))
        if changed.returncode:
            self.git(path, "-c", "user.name=Umeko", "-c", "user.email=umeko@users.noreply.github.com",
                     "commit", "-m", f"Save {worktree_display(info)['branch']}")

    def target(self, info, expected=None):
        repo = info["repository"]
        ref = self.git(repo, "symbolic-ref", "-q", "HEAD", accepted=(0, 1)).stdout.strip()
        if ref != info["baseRef"]:
            raise TargetChanged("原目录已切换分支。任务分支已保留。")
        head = self.git(repo, "rev-parse", "--verify", "HEAD").stdout.strip()
        if expected is not None and head != expected:
            raise TargetChanged("目标分支已更新，请重新确认。")
        return head

    def merge(self, info, *, expected=None, checked=None):
        repo = info["repository"]
        head = self.target(info, expected)
        branch = self.git(repo, "rev-parse", "--verify", f'refs/heads/{info["branch"]}').stdout.strip()
        if checked is not None and checked != branch:
            raise WorktreeError("任务分支在检查后发生了变化。")
        if self.git(repo, "merge-base", "--is-ancestor", branch, head, accepted=(0, 1)).returncode == 0:
            return head
        if self.git(repo, "merge-base", "--is-ancestor", head, branch, accepted=(0, 1)).returncode:
            # Compute the merge without writing to the original index or files.
            merged = self.git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages",
                              "-z", head, branch, accepted=(0, 1))
            tree, *paths = merged.stdout.rstrip("\0").split("\0")
            if merged.returncode:
                raise WorktreeConflict(paths[:40])
            branch = self.git(repo, "-c", "user.name=Umeko", "-c",
                              "user.email=umeko@users.noreply.github.com", "commit-tree", tree,
                              "-p", head, "-p", branch, "-m", f'Merge {info["branch"]}').stdout.strip()
        if expected is not None:
            self._advance(info, head, branch)
            return branch
        try:
            # Git refuses to overwrite colliding user files. No stash, clean or reset.
            self.git(repo, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", branch)
        except WorktreeError as error:
            raise WorktreeError(f"原目录无法安全合并。任务分支已保留。\n{error}") from error

    def _advance(self, info, head, commit):
        # prepare locks the branch and its current HEAD alias, comparing the old
        # oid atomically. Check the alias under lock before touching the index.
        from .windows_job import assign_subprocess
        repo, ref = info["repository"], info["baseRef"]
        with subprocess.Popen(["git", "update-ref", "--stdin"], cwd=repo, env=self.git_env(),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            assign_subprocess(proc)

            def step(command):
                proc.stdin.write((command + "\n").encode())
                proc.stdin.flush()
                if proc.stdout.readline().strip() != command.splitlines()[-1].encode() + b": ok":
                    raise TargetChanged(proc.stderr.read().decode(errors="replace")[:1000])

            try:
                step("start")
                step(f"update {ref} {commit} {head}\nprepare")
                self.target(info, head)
                # A resolved but uncommitted merge can have a perfectly valid
                # index. Unlike git merge, read-tree does not guard this state.
                git_dir = Path(self.git(repo, "rev-parse", "--absolute-git-dir").stdout.strip())
                operations = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD",
                              "rebase-apply", "rebase-merge", "sequencer", "BISECT_LOG")
                if any((git_dir / name).exists() for name in operations):
                    raise WorktreeError("原目录有未完成的 Git 操作，已保留任务分支。")
                # read-tree can replace ignored files. Check the actual merge
                # delta, including paths produced by rename resolution.
                changed = self.git(repo, "diff", "--name-only", "--no-renames", "-z", head, commit)
                paths = {Path(name) for name in changed.stdout.split("\0") if name}
                parents = {parent for path in paths for parent in path.parents}
                # Git status can omit local deletions on these index entries,
                # and read-tree may then recreate the file without warning.
                tracked = self.git(repo, "ls-files", "-v", "-z")
                for entry in tracked.stdout.split("\0"):
                    if entry and (entry[0].islower() or entry[0] == "S") and Path(entry[2:]) in paths:
                        raise WorktreeError(f"原目录中有 Git 跳过检查的文件，已保留任务分支。\n{entry[2:]}")
                dirty = self.git(repo, "status", "--porcelain=v1", "-z", "--no-renames",
                                 "--untracked-files=all", "--ignored=matching")
                for entry in dirty.stdout.split("\0"):
                    if not entry:
                        continue
                    if entry[:2] in {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}:
                        raise WorktreeError("原目录有未解决的冲突，已保留任务分支。")
                    path = Path(entry[3:])
                    if path in paths or path in parents or not paths.isdisjoint(path.parents):
                        raise WorktreeError(f"原目录有未提交的改动，已保留任务分支。\n{path}")
                self.git(repo, "read-tree", "-m", "-u", head, commit)
                step("commit")
            finally:
                # EOF rolls back an uncommitted transaction, including on checkout failure.
                proc.stdin.close()

    def files(self, info):
        path = self.check_checkout(info)
        status = self.git(path, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                          "--ignored=matching", "--no-renames").stdout
        return [entry[3:] for entry in status.split("\0") if entry]

    def remove(self, info):
        if self.files(info):
            raise WorktreeError("工作树还有未提交或忽略的文件。请先保存在别处。")
        self.git(info["repository"], "worktree", "remove", info["path"])
