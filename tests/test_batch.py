import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.agent_worktrees import GitWorktrees, TargetChanged, WorktreeError
from app.batch import Batch, scopes
from app.transcripts import present


def slice_for(name, check=None):
    return dict(name=name, goal="Update " + name, paths=[name], readOnly=False,
                check=check or ["git", "ls-files", "--error-unmatch", name])


class BatchTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.repo = base / "project"
        self.repo.mkdir()
        self.batch = Batch(str(self.repo), base / "trees", {}, lambda: True)
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.org")
        self.git("config", "core.autocrlf", "false")
        for name in ("a", "b", "c", "user", "staged"):
            (self.repo / name).write_bytes(b"base\n")
        self.git("add", "-A")
        self.git("commit", "-m", "base")
        self.slices = [slice_for(name) for name in "abc"]

    def git(self, *args):
        return GitWorktrees.git(self.repo, *args).stdout.strip()

    def request(self, action, index=0, **data):
        return self.batch.request(dict(action=action, version=self.version, index=index, **data))

    def plan(self):
        plan = self.batch.request({"action": "plan", "slices": self.slices})
        self.version = plan["version"]
        return plan

    def prepare(self):
        self.plan()
        self.request("start")
        paths = []
        for i, name in enumerate("abc"):
            path = Path(self.request("create", i)["cwd"])
            paths.append(path)
            (path / name).write_bytes(b"slice\n")
            self.assertEqual(self.request("finish", i, status="completed")["status"], "passed")
        self.assertEqual(len(set(paths)), 3)
        return paths

    def advance(self, name):
        (self.repo / name).write_bytes(b"outside\n")
        self.git("add", name)
        self.git("commit", "-m", "external", "--", name)
        return self.git("rev-parse", "HEAD")

    def test_invalid_or_overlapping_scope_and_unborn_or_detached_repository(self):
        for paths in (["a"], ["a", "a/b"], ["a", "../b"], ["a", ".git/config"], list("abcdefghijk")):
            with self.assertRaises(ValueError):
                scopes(self.repo, list(map(slice_for, paths)))
        scopes(self.repo, [slice_for("a"), slice_for("ab")])
        self.git("switch", "--detach")
        with self.assertRaises(WorktreeError):
            self.plan()
        self.git("switch", "--orphan", "empty")
        with self.assertRaises(WorktreeError):
            self.plan()

    def test_draft_replaced_no_side_effects_and_changed_target_before_start(self):
        old = self.plan()
        self.slices[1] = slice_for("other")
        self.plan()
        with self.assertRaisesRegex(ValueError, "Expired"):
            self.batch.request(dict(action="start", version=old["version"]))
        with self.assertRaisesRegex(ValueError, "Unconfirmed"):
            self.request("create")
        self.advance("a")
        with self.assertRaises(TargetChanged):
            self.request("start")
        self.assertFalse(self.batch.trees.directory.exists())
        self.assertEqual(self.git("branch", "--format=%(refname:short)"), "main")

    def test_external_advance_pauses_remaining_and_preserves_user_changes(self):
        paths = self.prepare()
        (self.repo / "user").write_bytes(b"draft")
        (self.repo / "staged").write_bytes(b"index")
        self.git("add", "staged")
        self.assertEqual(self.request("merge")["status"], "merged")
        head = self.advance("a")
        self.assertEqual(self.request("merge", 1)["status"], "paused")
        with self.assertRaises(ValueError):
            self.request("merge", 2)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        for index, name in enumerate("bc", 1):
            self.assertEqual((paths[index] / name).read_bytes(), b"slice\n")
            self.assertEqual((self.repo / name).read_bytes(), b"base\n")
        self.assertEqual((self.repo / "user").read_bytes(), b"draft")
        self.assertEqual(self.git("show", ":staged"), "index")

    def test_conflict_after_explicit_reapproval_preserves_b_and_continues_c(self):
        paths = self.prepare()
        self.request("merge")
        head = self.advance("b")
        self.request("reconfirm", head=head)
        conflict = self.request("merge", 1)
        self.assertEqual(conflict, dict(status="conflict", detail="b"))
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.request("merge", 2)["status"], "merged")
        self.assertEqual((paths[1] / "b").read_bytes(), b"slice\n")
        self.assertEqual((self.repo / "b").read_bytes(), b"outside\n")
        self.assertEqual((self.repo / "c").read_bytes(), b"slice\n")
        with self.assertRaises(ValueError):
            self.request("remove", 1)
        self.request("remove", 2)
        self.assertFalse(paths[2].exists())

    def test_locally_deleted_files_hidden_from_status_are_not_recreated(self):
        self.prepare()
        for index, flag in enumerate(("--assume-unchanged", "--skip-worktree")):
            name = "ab"[index]
            self.git("update-index", flag, name)
            (self.repo / name).unlink()
            self.assertEqual(self.request("merge", index)["status"], "failed")
            self.assertFalse((self.repo / name).exists())
        self.assertEqual(self.request("merge", 2)["status"], "merged")

    def test_pending_user_merge_keeps_head_and_staged_resolution(self):
        self.git("switch", "-c", "peer")
        peer = self.advance("user")
        self.git("switch", "main")
        self.prepare()
        self.git("merge", "--no-ff", "--no-commit", "peer")
        result = self.request("merge")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.batch.expected)
        self.assertEqual(self.git("rev-parse", "MERGE_HEAD"), peer)
        self.assertEqual(self.git("show", ":user"), "outside")
        self.assertEqual((self.repo / "a").read_bytes(), b"base\n")

    def test_movement_between_precompute_and_checkout(self):
        self.prepare()
        advance = self.batch.trees._advance

        def race(info, head, commit):
            self.advance("user")
            return advance(info, head, commit)
        with patch.object(self.batch.trees, "_advance", race):
            self.assertEqual(self.request("merge")["status"], "paused")
        self.assertEqual((self.repo / "a").read_bytes(), b"base\n")
        self.assertEqual((self.repo / "user").read_bytes(), b"outside\n")

    def test_switch_between_precompute_and_checkout_at_same_oid(self):
        self.prepare()
        advance = self.batch.trees._advance

        def race(info, head, commit):
            self.git("switch", "-c", "other")
            return advance(info, head, commit)
        with patch.object(self.batch.trees, "_advance", race):
            self.assertEqual(self.request("merge")["status"], "paused")
        self.assertEqual(self.git("branch", "--show-current"), "other")
        self.assertEqual((self.repo / "a").read_bytes(), b"base\n")

    def test_checkout_refusal_and_checked_branch_changed(self):
        paths = self.prepare()
        (self.repo / "a").write_bytes(b"draft")
        self.assertEqual(self.request("merge")["status"], "failed")
        self.assertEqual((self.repo / "a").read_bytes(), b"draft")
        (paths[1] / "extra").write_bytes(b"extra")
        self.batch.trees.save(self.batch.slots[1]["info"])
        self.assertEqual(self.request("merge", 1)["status"], "failed")
        self.assertFalse((self.repo / "extra").exists())
        self.assertEqual(self.request("merge", 2)["status"], "merged")

    def test_failed_check_rename_outside_scope_and_cancelled_never_merge(self):
        self.slices[0] = slice_for("a", [sys.executable, "-c", "raise SystemExit(3)"])
        self.plan()
        self.request("start")
        for index, name in enumerate("abc"):
            path = Path(self.request("create", index)["cwd"])
            if index == 1:
                (path / name).rename(path / "other")
            else:
                (path / name).write_bytes(b"unapproved\n")
            result = self.request("finish", index, status="cancelled" if index == 2 else "completed")
            self.assertEqual(result["status"], ("failed", "outside", "cancelled")[index])
            if not index:
                self.assertEqual(result["check"], 3)
            with self.assertRaises(ValueError):
                self.request("merge", index)

    def test_read_only_and_cancelled_before_admission_do_not_create_worktrees(self):
        self.slices[0].update(readOnly=True, check=[])
        self.plan()
        self.request("start")
        self.assertEqual(self.request("create")["cwd"], str(self.repo))
        self.assertEqual(self.request("finish", status="completed")["status"], "read")
        self.request("cancel", 1)
        self.request("cancel", 2)
        self.assertFalse(self.batch.trees.directory.exists())
        for index in range(3):
            with self.assertRaises(ValueError):
                self.request("merge", index)

    def test_untracked_and_ignored_user_files_are_not_overwritten(self):
        self.slices = [slice_for("draft"), slice_for("ignored")]
        (self.repo / ".git/info/exclude").write_text("ignored\n")
        self.plan()
        self.request("start")
        for index, name in enumerate(("draft", "ignored")):
            path = Path(self.request("create", index)["cwd"])
            (path / name).write_text("worker")
            GitWorktrees.git(path, "add", "-f", name)
            self.request("finish", index, status="completed")
            (self.repo / name).write_text("user")
        for index, name in enumerate(("draft", "ignored")):
            self.assertEqual(self.request("merge", index)["status"], "failed")
            self.assertEqual((self.repo / name).read_text(), "user")

    def test_restart_projects_last_snapshot_without_replaying_operations(self):
        entries = [dict(id=str(i), type="custom", customType="umeko-batch",
                        data=dict(id="plan", text=text)) for i, text in enumerate(
                            ["interrupted", "merged | interrupted | retained-branch"])]
        rows = present(entries, str(self.repo))[0]
        self.assertEqual([r["text"] for r in rows], ["merged | interrupted | retained-branch"])
