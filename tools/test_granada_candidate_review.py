"""Review real Git commits, with Node syntax-only; never execute candidate code."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from granada_engine import candidate_review as review
from granada_engine.cluster_cycle import Contract

REPO = "michels-lab/FoamLens"
BRANCH = "granada/lab-review"
TARGET = "helper.js"


@unittest.skipUnless(shutil.which("git") and shutil.which("node"), "Git and Node required")
class CandidateReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("remote", "add", "origin", "https://github.com/" + REPO + ".git")
        (self.root / "base.txt").write_text("base", encoding="utf-8")
        self.git("add", "base.txt")
        self.git("commit", "-m", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.contract = Contract("photo", REPO, self.base, TARGET, "review fixture")
        self.git("switch", "-c", BRANCH)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root),
            "-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + __import__("os").devnull,
            *args], stderr=subprocess.PIPE, encoding="utf-8", timeout=30).strip()

    def commit(self, source="module.exports = 1;\n", extra=False):
        (self.root / TARGET).write_text(source, encoding="utf-8")
        if extra:
            (self.root / "base.txt").write_text("changed", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-m", "candidate")
        return self.git("rev-parse", "HEAD")

    def check(self, sha, **kwargs):
        return review.review(self.root, self.contract, branch=BRANCH, candidate_sha=sha, **kwargs)

    def test_valid_commit_no_execution_and_dirty_edits_preserved(self):
        # Executing this would throw. Syntax-only review must succeed.
        sha = self.commit("throw new Error('must not run');")
        path = self.root / TARGET
        path.write_text("not valid JavaScript {{{", encoding="utf-8")
        before = self.git("status", "--porcelain")
        result = self.check(sha)
        self.assertEqual(result["status"], "syntax_verified")
        self.assertFalse(result["functional_qa_verified"])
        self.assertFalse(result["merge_allowed"])
        self.assertFalse(result["worker_exit_verified"])
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual(path.read_text(encoding="utf-8"), "not valid JavaScript {{{")
        self.assertNotIn("must not run", json.dumps(result))

    def test_extra_changes_rejected(self):
        with self.assertRaisesRegex(review.CandidateError, "outside_contract"):
            self.check(self.commit(extra=True))

    def test_invalid_syntax_rejected(self):
        with self.assertRaisesRegex(review.CandidateError, "syntax_rejected"):
            self.check(self.commit("function {{{"))

    def test_module_syntax_explicit(self):
        sha = self.commit("export const x = 1;")
        self.assertEqual(self.check(sha, syntax="module")["syntax"], "module")
        with self.assertRaisesRegex(review.CandidateError, "syntax_rejected"):
            self.check(sha)

    def test_origin_mismatch(self):
        sha = self.commit()
        self.git("remote", "set-url", "origin", "https://github.com/other/other.git")
        with self.assertRaisesRegex(review.CandidateError, "origin_mismatch"):
            self.check(sha)

    def test_branch_move_rejected(self):
        sha = self.commit()
        original = review._syntax
        def moved(*args):
            original(*args)
            self.git("update-ref", "refs/heads/" + BRANCH, self.base)
        with patch.object(review, "_syntax", side_effect=moved):
            with self.assertRaisesRegex(review.CandidateError, "branch_moved"):
                self.check(sha)

    def test_multi_commit_candidate_rejected(self):
        self.commit()
        sha = self.commit("module.exports = 2;")
        with self.assertRaisesRegex(review.CandidateError, "direct_child"):
            self.check(sha)

    def test_executable_mode_rejected(self):
        self.commit()
        self.git("update-index", "--chmod=+x", TARGET)
        self.git("commit", "--amend", "--no-edit")
        with self.assertRaisesRegex(review.CandidateError, "regular_source"):
            self.check(self.git("rev-parse", "HEAD"))

    def test_size_limit_rejected(self):
        with self.assertRaisesRegex(review.CandidateError, "size_rejected"):
            self.check(self.commit(" " * (review.MAX_SOURCE + 1)))

    def test_git_replace_cannot_forge_scope(self):
        bad = self.commit(extra=True)
        self.git("reset", "--hard", self.base)
        good = self.commit()
        self.git("replace", bad, good)
        self.git("update-ref", "refs/heads/" + BRANCH, bad)
        with self.assertRaisesRegex(review.CandidateError, "outside_contract"):
            self.check(bad)


class ContractTests(unittest.TestCase):
    def test_contract_rejects_arbitrary_command_and_self_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.json"
            fields = dict(task_id="photo", repository=REPO, base_sha="a"*40,
                          target=TARGET, brief="review")
            path.write_text(json.dumps({**fields, "command": "anything"}), encoding="utf-8")
            with self.assertRaises(review.CandidateError):
                review.read_contract(path)
            path.write_text(json.dumps({**fields, "repository": "michels-lab/granada"}), encoding="utf-8")
            with self.assertRaises(review.CandidateError):
                review.read_contract(path)
            path.write_text(json.dumps(fields), encoding="utf-8")
            self.assertEqual(review.read_contract(path).target, TARGET)


if __name__ == "__main__":
    unittest.main()
