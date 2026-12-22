"""Tests for .github/scripts/release_tool.py using throw-away git repositories."""
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / ".github" / "scripts"))
import release_tool as rt  # noqa: E402


def sh(*args, cwd):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout.strip()


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.old = os.getcwd()
        os.chdir(self.dir)
        sh("git", "init", "-q", "-b", "main", cwd=self.dir)
        self.commit("base.txt", "base", "initial")
        sh("git", "tag", "-a", "v2026.11.3", "-m", "prod", cwd=self.dir)

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def commit(self, name, content, message, body=None):
        pathlib.Path(self.dir, name).write_text(content)
        sh("git", "add", name, cwd=self.dir)
        args = ["git", "commit", "-q", "-m", message] + (["-m", body] if body else [])
        sh(*args, cwd=self.dir)
        return sh("git", "rev-parse", "HEAD", cwd=self.dir)

    def run_tool(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = rt.main(list(argv))
        return code, out.getvalue().strip()


class ClassifyTest(RepoTest):
    def test_kinds(self):
        self.assertIn("kind=test", self.run_tool("classify", "refs/heads/test", "push")[1])
        self.assertIn("environment=edh-stage", self.run_tool("classify", "refs/tags/v2026.12.1-rc.2", "push")[1])
        self.assertIn("kind=release", self.run_tool("classify", "refs/tags/v2026.12.1", "push")[1])
        self.assertIn("kind=redeploy", self.run_tool("classify", "refs/tags/v2026.12.1", "workflow_dispatch")[1])

    def test_rejects_legacy_and_bad_tags(self):
        for ref in ("refs/tags/RS10122026", "refs/tags/v2026.12", "refs/tags/v2026.13.1", "refs/heads/main"):
            self.assertEqual(self.run_tool("classify", ref, "push")[0], 1, ref)


class VersionAndTitleTest(RepoTest):
    def test_check_version(self):
        self.assertEqual(self.run_tool("check-version", "2026.12.1")[0], 0)
        self.assertEqual(self.run_tool("check-version", "2026.11.3")[0], 1)  # already tagged
        self.assertEqual(self.run_tool("check-version", "2026.012.1")[0], 1)

    def test_check_title(self):
        self.assertEqual(self.run_tool("check-title", "EDH-123: add contract")[0], 0)
        self.assertEqual(self.run_tool("check-title", 'Revert "EDH-123: add contract (#4)"')[0], 0)
        self.assertEqual(self.run_tool("check-title", 'Reapply "EDH-123: add contract (#4)"')[0], 0)
        self.assertEqual(self.run_tool("check-title", "add contract")[0], 1)

    def test_next_rc(self):
        self.assertEqual(self.run_tool("next-rc", "2026.12.1")[1], "v2026.12.1-rc.1")
        sh("git", "tag", "v2026.12.1-rc.1", cwd=self.dir)
        sh("git", "tag", "v2026.12.1-rc.2", cwd=self.dir)
        self.assertEqual(self.run_tool("next-rc", "2026.12.1")[1], "v2026.12.1-rc.3")


class FeatureInventoryTest(RepoTest):
    def build_release(self):
        sh("git", "switch", "-q", "-c", "release/2026.12.1", "v2026.11.3", cwd=self.dir)
        self.a = self.commit("a.txt", "a", "EDH-123: customer contract (#412)")
        self.b = self.commit("b.txt", "b", "EDH-131: sales summary (#418)")
        self.c = self.commit("c.txt", "c", "EDH-140: churn score (#420)")

    def test_check_base(self):
        self.build_release()
        self.assertEqual(self.run_tool("check-base", "HEAD")[0], 0)
        sh("git", "switch", "-q", "--orphan", "stray", cwd=self.dir)
        self.commit("x.txt", "x", "unrelated")
        self.assertEqual(self.run_tool("check-base", "HEAD")[0], 1)

    def test_revert_in_uat_and_manifest(self):
        self.build_release()
        sh("git", "revert", "--no-edit", self.c, cwd=self.dir)
        sh("git", "tag", "v2026.12.1-rc.2", cwd=self.dir)
        sh("git", "tag", "-a", "v2026.12.1", "-m", "release", cwd=self.dir)
        code, out = self.run_tool("manifest", "--tag", "v2026.12.1")
        self.assertEqual(code, 0)
        m = json.loads(out)
        self.assertEqual(m["base_tag"], "v2026.11.3")
        self.assertEqual([f["ticket"] for f in m["features"]], ["EDH-123", "EDH-131"])
        self.assertEqual(m["reverted"][0]["ticket"], "EDH-140")
        self.assertEqual(m["rc_tags_on_commit"], ["v2026.12.1-rc.2"])

    def test_find_feature_and_revert_of_revert(self):
        self.build_release()
        sh("git", "tag", "-a", "v2026.12.1", "-m", "release", cwd=self.dir)
        self.assertEqual(self.run_tool("find-feature", "--tag", "v2026.12.1", "--ticket", "EDH-131")[1], self.b)
        sh("git", "revert", "--no-edit", self.b, cwd=self.dir)
        revert_sha = sh("git", "rev-parse", "HEAD", cwd=self.dir)
        sh("git", "tag", "-a", "v2026.12.2", "-m", "patch", cwd=self.dir)
        self.assertEqual(self.run_tool("find-feature", "--tag", "v2026.12.2", "--ticket", "EDH-131")[0], 1)
        sh("git", "revert", "--no-edit", revert_sha, cwd=self.dir)  # re-add the feature
        sh("git", "tag", "-a", "v2026.12.3", "-m", "re-add", cwd=self.dir)
        self.assertEqual(self.run_tool("find-feature", "--tag", "v2026.12.3", "--ticket", "EDH-131")[1], self.b)

    def test_squash_revert_without_body_falls_back_to_ticket(self):
        self.build_release()
        pathlib.Path(self.dir, "b.txt").unlink()
        sh("git", "add", "-A", cwd=self.dir)
        sh("git", "commit", "-q", "-m", 'Revert "EDH-131: sales summary (#418)" (#430)', cwd=self.dir)
        sh("git", "tag", "-a", "v2026.12.1", "-m", "release", cwd=self.dir)
        m = json.loads(self.run_tool("manifest", "--tag", "v2026.12.1")[1])
        self.assertNotIn("EDH-131", [f["ticket"] for f in m["features"]])
        self.assertEqual(m["reverted"][0]["ticket"], "EDH-131")

    def _readd_later(self, subject_template):
        self.build_release()
        sh("git", "tag", "-a", "v2026.12.1", "-m", "r", cwd=self.dir)
        sh("git", "revert", "--no-edit", self.b, cwd=self.dir)
        revert_sha = sh("git", "rev-parse", "HEAD", cwd=self.dir)
        sh("git", "tag", "-a", "v2026.12.2", "-m", "r", cwd=self.dir)
        self.commit("b.txt", "b", subject_template, body=f"This reverts commit {revert_sha}.")
        sh("git", "tag", "-a", "v2026.12.3", "-m", "r", cwd=self.dir)
        m = json.loads(self.run_tool("manifest", "--tag", "v2026.12.3")[1])
        self.assertEqual([r["ticket"] for r in m["restored"]], ["EDH-131"])

    def test_readd_later_old_git_style(self):  # git < 2.43, e.g. Apple git 2.39
        self._readd_later('Revert "Revert "EDH-131: sales summary (#418)" (#430)"')

    def test_readd_later_new_git_style(self):  # git >= 2.43
        self._readd_later('Reapply "EDH-131: sales summary (#418)"')

if __name__ == "__main__":
    unittest.main()
