"""Real disposable Git packages: exact edits/additions, no candidate execution."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import shutil
from granada_engine import candidate_review as review, source_contract as scope
import test_granada_candidate_review as app_fixture
from test_granada_candidate_review import REPO, BRANCH


@unittest.skipUnless(shutil.which("git") and shutil.which("node"), "Git and Node required")
class PackageTests(unittest.TestCase):
    def setUp(self):
        self.app = app_fixture.CandidateReviewTests(methodName="test_valid_commit_no_execution_and_dirty_edits_preserved")
        self.addCleanup(self.app.doCleanups)
        self.app.setUp()
        self.root = self.app.root
        self.write("helper.py", "x = 1\n")
        self.app.git("add", ".")
        self.app.git("commit", "-m", "reviewed base")
        self.base = self.app.git("rev-parse", "HEAD")
        self.blob = self.app.git("rev-parse", "HEAD:helper.py")
        self.changes = (scope.Change("helper.py", "modify", "python", self.blob),
                        scope.Change("feature.js", "add", "commonjs"),
                        scope.Change("data.json", "add", "json"))
        self.contract = scope.PackageContract("photo", REPO, self.base, self.changes, "scope")

    def write(self, path, text):
        (self.root / path).write_text(text, encoding="utf-8")

    def candidate(self, extra=None, py="raise RuntimeError('never execute')\n", data='{"a":1}'):
        self.write("helper.py", py)
        self.write("feature.js", "throw new Error('never execute');")
        self.write("data.json", data)
        if extra:
            self.write(extra, "unapproved")
        self.app.git("add", ".")
        self.app.git("commit", "-m", "candidate")
        return self.app.git("rev-parse", "HEAD")

    def check(self, sha, contract=None):
        return review.review(self.root, contract or self.contract, branch=BRANCH, candidate_sha=sha)

    def test_three_files_and_dirty_worktree_preserved(self):
        sha = self.candidate()
        self.write("helper.py", "invalid dirty [[[")
        before = self.app.git("status", "--porcelain")
        result = self.check(sha)
        self.assertEqual(result["schema"], 2)
        self.assertEqual(result["contract_sha256"], self.contract.digest)
        self.assertEqual([f["path"] for f in result["files"]], ["data.json", "feature.js", "helper.py"])
        self.assertFalse(result["functional_qa_verified"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertEqual(self.app.git("status", "--porcelain"), before)
        self.assertNotIn("never execute", json.dumps(result))

    def test_unapproved_change_fails(self):
        with self.assertRaisesRegex(review.CandidateError, "outside_contract"):
            self.check(self.candidate(extra="base.txt"))

    def test_case_collision_with_existing_base(self):
        contract = scope.PackageContract("photo", REPO, self.base,
            (scope.Change("HELPER.py", "add", "python"),), "case mismatch")
        with self.assertRaisesRegex(review.CandidateError, "case_collision"):
            review.verify_package_base(self.root, contract)

    def test_wrong_reviewed_blob_fails(self):
        wrong = scope.PackageContract("photo", REPO, self.base,
            (scope.Change("helper.py", "modify", "python", "a"*40), *self.changes[1:]), "scope")
        with self.assertRaisesRegex(review.CandidateError, "base_blob_mismatch"):
            self.check(self.candidate(), wrong)

    def test_python_syntax_fails(self):
        with self.assertRaisesRegex(review.CandidateError, "python_syntax"):
            self.check(self.candidate(py="def broken("))

    def test_duplicate_json_fails(self):
        with self.assertRaisesRegex(review.CandidateError, "json_syntax"):
            self.check(self.candidate(data='{"a":1,"a":2}'))

    def test_mode_change_fails(self):
        self.candidate()
        self.app.git("update-index", "--chmod=+x", "helper.py")
        self.app.git("commit", "--amend", "--no-edit")
        with self.assertRaisesRegex(review.CandidateError, "regular_source"):
            self.check(self.app.git("rev-parse", "HEAD"))


class PackageScopeTests(unittest.TestCase):
    def test_protected_paths_and_case_collision(self):
        for name in ("../x.py", ".github/x.py", "package.json", "deploy/x.js",
                     "CON.py", "setup.py", "node_modules/foo.js"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                scope.Change(name, "add", "python" if name.endswith(".py") else "json" if name.endswith(".json") else "commonjs")
        with self.assertRaises(ValueError):
            scope.PackageContract("task", REPO, "a"*40,
                (scope.Change("file.js", "add", "module"),
                 scope.Change("FILE.js", "add", "module")), "brief")

    def test_directory_case_collision_rejected(self):
        with self.assertRaises(ValueError):
            scope.PackageContract("task", REPO, "a"*40,
                (scope.Change("Src/one.js", "add", "module"),
                 scope.Change("src/two.py", "add", "python")), "brief")

    def test_digest_binds_scope_and_brief_order_independently(self):
        changes = (scope.Change("a.js", "add", "commonjs"), scope.Change("b.py", "add", "python"))
        a = scope.PackageContract("task", REPO, "a"*40, changes, "brief")
        b = scope.PackageContract("task", REPO, "a"*40, tuple(reversed(changes)), "brief")
        c = scope.PackageContract("task", REPO, "a"*40, changes, "different")
        self.assertEqual(a.digest, b.digest)
        self.assertNotEqual(a.digest, c.digest)

    def test_json_contract_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.json"
            doc = {"schema":2,"task_id":"task","repository":REPO,"base_sha":"a"*40,
                   "brief":"brief","changes":[{"path":"file.py","action":"modify",
                    "syntax":"python","previous_blob":"b"*40}]}
            path.write_text(json.dumps(doc), encoding="utf-8")
            self.assertEqual(review.read_contract(path).changes[0].previous_blob, "b"*40)
            path.write_text(json.dumps(doc).replace('"schema": 2','"schema": 2, "schema": 2'), encoding="utf-8")
            with self.assertRaises(review.CandidateError):
                review.read_contract(path)
