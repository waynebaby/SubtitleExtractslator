import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "sync_beta_source_tag.py"
spec = importlib.util.spec_from_file_location("sync_beta_source_tag", SCRIPT)
sync_beta_source_tag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync_beta_source_tag)


class SyncBetaSourceTagTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.remote = root / "remote.git"
        self.work = root / "work"
        subprocess.run(["git", "init", "--bare", "-q", str(self.remote)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "development", str(self.work)], check=True)
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("remote", "add", "origin", str(self.remote))
        skill = self.work / sync_beta_source_tag.SKILL_PATH
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nmetadata:\n  version: 0.2.8-beta\n  channel: beta\n---\n")
        self.git("add", ".")
        self.git("commit", "-qm", "old release")
        self.old = self.git("rev-parse", "HEAD")
        self.git("tag", "nuget-beta-latest")
        skill.write_text("---\nmetadata:\n  version: 0.2.9-beta\n  channel: beta\n---\n")
        self.git("commit", "-qam", "new release metadata")
        self.current = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", "development", "nuget-beta-latest")
        original = Path.cwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, original)

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "commit.gpgsign=false", "-C", str(self.work), *args],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ).stdout.strip()

    def remote_git(self, *args):
        return subprocess.run(
            ["git", "--git-dir", str(self.remote), *args],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ).stdout.strip()

    def test_existing_tag_moves_to_metadata_commit(self):
        sync_beta_source_tag.sync("0.2.9-beta")
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), self.current)

    def test_missing_tag_is_created(self):
        self.remote_git("update-ref", "-d", sync_beta_source_tag.TAG_REF)
        sync_beta_source_tag.sync("0.2.9-beta")
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), self.current)

    def test_repeated_sync_is_idempotent(self):
        sync_beta_source_tag.sync("0.2.9-beta")
        sync_beta_source_tag.sync("0.2.9-beta")
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), self.current)

    def test_mismatched_version_does_not_move_tag(self):
        with self.assertRaisesRegex(ValueError, "does not match"):
            sync_beta_source_tag.sync("0.2.8-beta")
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), self.old)

    def test_invalid_version_does_not_move_tag(self):
        with self.assertRaisesRegex(ValueError, "Invalid beta version"):
            sync_beta_source_tag.sync("0.2.9")
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), self.old)

    def test_wrong_channel_does_not_move_tag(self):
        skill = self.work / sync_beta_source_tag.SKILL_PATH
        skill.write_text("---\nmetadata:\n  version: 0.2.9-beta\n  channel: stable\n---\n")
        self.git("commit", "-qam", "wrong channel")
        self.git("push", "-q", "origin", "development")
        with self.assertRaisesRegex(ValueError, "does not match"):
            sync_beta_source_tag.sync("0.2.9-beta")
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), self.old)

    def test_missing_frontmatter_does_not_move_tag(self):
        skill = self.work / sync_beta_source_tag.SKILL_PATH
        skill.write_text("not a skill")
        self.git("commit", "-qam", "missing metadata")
        self.git("push", "-q", "origin", "development")
        with self.assertRaisesRegex(ValueError, "metadata is missing"):
            sync_beta_source_tag.sync("0.2.9-beta")
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), self.old)

    def test_development_branch_advance_does_not_move_tag(self):
        self.git("commit", "--allow-empty", "-qm", "newer development")
        self.git("push", "-q", "origin", "development")
        self.git("checkout", "-q", "--detach", self.current)
        with self.assertRaisesRegex(ValueError, "Development branch changed"):
            sync_beta_source_tag.sync("0.2.9-beta")
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), self.old)

    def test_concurrent_tag_change_is_not_overwritten(self):
        tree = self.git("rev-parse", "HEAD^{tree}")
        other = self.git("commit-tree", tree, "-m", "concurrent tag")
        self.git("push", "-q", "origin", f"{other}:refs/heads/concurrent")
        real_git = sync_beta_source_tag.git

        def race(*args):
            if args[0] == "push":
                self.remote_git("update-ref", sync_beta_source_tag.TAG_REF, other)
            return real_git(*args)

        with mock.patch.object(sync_beta_source_tag, "git", side_effect=race):
            with self.assertRaises(subprocess.CalledProcessError):
                sync_beta_source_tag.sync("0.2.9-beta")
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), other)

    def test_concurrent_tag_deletion_is_not_reversed(self):
        real_git = sync_beta_source_tag.git

        def race(*args):
            if args[0] == "push":
                self.remote_git("update-ref", "-d", sync_beta_source_tag.TAG_REF)
            return real_git(*args)

        with mock.patch.object(sync_beta_source_tag, "git", side_effect=race):
            with self.assertRaises(subprocess.CalledProcessError):
                sync_beta_source_tag.sync("0.2.9-beta")
        self.assertEqual(sync_beta_source_tag.remote_ref("origin", sync_beta_source_tag.TAG_REF), "")

    def test_concurrent_tag_creation_is_not_overwritten(self):
        self.remote_git("update-ref", "-d", sync_beta_source_tag.TAG_REF)
        real_git = sync_beta_source_tag.git

        def race(*args):
            if args[0] == "push":
                self.remote_git("update-ref", sync_beta_source_tag.TAG_REF, self.old)
            return real_git(*args)

        with mock.patch.object(sync_beta_source_tag, "git", side_effect=race):
            with self.assertRaises(subprocess.CalledProcessError):
                sync_beta_source_tag.sync("0.2.9-beta")
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), self.old)

    def test_duplicate_version_metadata_does_not_move_tag(self):
        skill = self.work / sync_beta_source_tag.SKILL_PATH
        skill.write_text(
            "---\nmetadata:\n  version: 0.2.9-beta\n  version: 0.2.9-beta\n  channel: beta\n---\n"
        )
        self.git("commit", "-qam", "duplicate version")
        self.git("push", "-q", "origin", "development")
        with self.assertRaisesRegex(ValueError, "does not match"):
            sync_beta_source_tag.sync("0.2.9-beta")
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), self.old)

    def test_stable_sync_isolated_from_beta(self):
        skill = self.work / sync_beta_source_tag.SKILL_PATH
        skill.write_text("---\nmetadata:\n  version: 0.2.10\n  channel: stable\n---\n")
        self.git("commit", "-qam", "stable metadata")
        self.git("push", "-q", "origin", "HEAD:main")
        sync_beta_source_tag.sync("0.2.10", channel="stable")
        self.assertEqual(self.remote_git("rev-parse", "refs/tags/nuget-stable-latest"), self.git("rev-parse", "HEAD"))
        self.assertEqual(self.remote_git("rev-parse", sync_beta_source_tag.TAG_REF), self.old)

    def test_stable_sync_rejects_beta(self):
        self.git("push", "-q", "origin", "HEAD:main")
        with self.assertRaisesRegex(ValueError, "Invalid stable version"):
            sync_beta_source_tag.sync("0.2.9-beta", channel="stable")
        with self.assertRaisesRegex(ValueError, "does not match"):
            sync_beta_source_tag.sync("0.2.9", channel="stable")

    def test_stable_sync_requires_main_head(self):
        with self.assertRaisesRegex(ValueError, "Main branch changed"):
            sync_beta_source_tag.sync("0.2.9", channel="stable")

    def test_workflow_updates_tag_only_after_published_metadata(self):
        workflow = (ROOT / ".github/workflows/release-nuget-beta.yml").read_text()
        self.assertIn("group: release-nuget-beta", workflow)
        self.assertLess(workflow.index("Verify all eight public executables"), workflow.index("Sync Beta package and skill metadata"))
        self.assertLess(workflow.index("Sync Beta package and skill metadata"), workflow.index("Sync beta source tag"))
        self.assertIn('sync_beta_source_tag.py --version "$PACKAGE_VERSION"', workflow)


if __name__ == "__main__":
    unittest.main()
