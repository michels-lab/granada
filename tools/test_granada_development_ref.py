"""Real disposable Git ref comparisons; no GitHub network or agent calls."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from granada_engine import development_ref as review
import granada_development_ref as cli

REPO="michels-lab/granada"
BRANCH="granada/candidate"


@unittest.skipUnless(shutil.which("git"),"Git required")
class DevelopmentRefTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.remote=root/"remote.git"
        self.repo=root/"source"
        self.git(root,"init","--bare","--initial-branch=main",str(self.remote))
        self.git(root,"init","--initial-branch=main",str(self.repo))
        self.commit("base")
        self.git(self.repo,"checkout","-b",BRANCH)
        self.git(self.repo,"remote","add","origin",self.remote.as_uri())
        self.git(self.repo,"push","origin","HEAD:refs/heads/"+BRANCH)
        self.base=self.git(self.repo,"rev-parse","HEAD")
        self.commit("candidate")
        self.candidate=self.git(self.repo,"rev-parse","HEAD")
        origin=patch.object(review,"_expected_urls",return_value=(self.remote.as_uri(),))
        origin.start()
        self.addCleanup(origin.stop)

    def git(self, cwd, *args):
        env={k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull,GIT_TERMINAL_PROMPT="0")
        return subprocess.check_output(["git","-c","core.hooksPath="+os.devnull,
            "-c","commit.gpgsign=false","-c","user.name=Fixture","-c","user.email=fixture@example.invalid",
            "-C",str(cwd),*args],env=env,stderr=subprocess.PIPE,encoding="utf-8",timeout=30).strip()

    def commit(self, text):
        (self.repo/"file.txt").write_text(text,encoding="utf-8")
        self.git(self.repo,"add","file.txt")
        self.git(self.repo,"commit","-m",text)

    def compare(self, base=None,candidate=None):
        return review.compare(self.repo,REPO,BRANCH,base or self.base,candidate or self.candidate)

    def test_exact_successor_readonly_even_with_dirty_worktree(self):
        (self.repo/"file.txt").write_text("operator edits",encoding="utf-8")
        before=self.git(self.repo,"status","--porcelain")
        report=self.compare()
        self.assertTrue(report["observations_match"],report)
        self.assertFalse(report["push_allowed"])
        self.assertFalse(report["write_authorization"])
        self.assertFalse(report["actual_concurrent_writes_verified"])
        self.assertFalse(report["worktree_checked"])
        self.assertEqual(self.git(self.repo,"status","--porcelain"),before)
        self.assertEqual((self.repo/"file.txt").read_text(encoding="utf-8"),"operator edits")
        self.assertEqual(self.git(self.remote,"rev-parse","refs/heads/"+BRANCH),self.base)

    def test_remote_moves_before_comparison(self):
        self.git(self.repo,"push","origin","HEAD:refs/heads/"+BRANCH)
        report=self.compare()
        self.assertFalse(report["observations_match"])
        self.assertIn("remote_head_changed",report["findings"])

    def test_remote_moves_during_comparison(self):
        original=review._remote
        count=0
        def remote(root,ref):
            nonlocal count
            count+=1
            if count==2:
                self.git(self.repo,"push","origin","HEAD:refs/heads/"+BRANCH)
            return original(root,ref)
        with patch.object(review,"_remote",side_effect=remote):
            report=self.compare()
        self.assertIn("remote_head_changed_during_observation",report["findings"])
        self.assertFalse(report["push_allowed"])

    def test_local_branch_or_parent_changes(self):
        self.commit("next")
        report=self.compare()
        self.assertIn("local_candidate_ref_changed",report["findings"])
        report=self.compare(candidate=self.git(self.repo,"rev-parse","HEAD"))
        self.assertIn("candidate_not_exact_single_parent_successor",report["findings"])

    def test_alternate_push_destination_refused(self):
        self.git(self.repo,"remote","set-url","--add","--push","origin",self.remote.as_uri())
        self.git(self.repo,"remote","set-url","--add","--push","origin","https://example.invalid/other")
        report=self.compare()
        self.assertIn("repository_origin_mismatch",report["findings"])
        self.assertFalse(report["observations_match"])

    def test_exact_committed_scope_and_digest_ignores_dirty_files(self):
        (self.repo/"untracked.txt").write_text("private work",encoding="utf-8")
        report=review.compare(self.repo,REPO,BRANCH,self.base,self.candidate,
                              expected_paths=["file.txt"])
        self.assertTrue(report["scope_matches"],report)
        self.assertEqual(report["changed_path_count"],1)
        self.assertRegex(report["committed_scope_sha256"],r"^[0-9a-f]{64}$")
        self.assertFalse(report["push_allowed"])
        self.assertFalse(report["worktree_checked"])
        self.assertNotIn("untracked.txt",json.dumps(report))
        again=review.compare(self.repo,REPO,BRANCH,self.base,self.candidate,
                             expected_paths=["file.txt"])
        self.assertEqual(report["committed_scope_sha256"],again["committed_scope_sha256"])

    def test_scope_rejects_missing_extra_and_ambiguous_paths(self):
        for paths in (["other.txt"],["file.txt","extra.txt"]):
            report=review.compare(self.repo,REPO,BRANCH,self.base,self.candidate,
                                  expected_paths=paths)
            self.assertIn("committed_scope_mismatch",report["findings"])
            self.assertFalse(report["observations_match"])
        for paths in (["file.txt","FILE.txt"],["../file.txt"],[".git/config"],["NUL.txt"],[]):
            with self.assertRaises(review.RefError):
                review.compare(self.repo,REPO,BRANCH,self.base,self.candidate,
                               expected_paths=paths)

    def test_commit_with_gitlink_rejected_even_when_path_expected(self):
        self.git(self.repo,"reset","--hard",self.base)
        self.git(self.repo,"update-index","--add","--cacheinfo","160000,"+self.base+",external")
        self.git(self.repo,"commit","-m","gitlink fixture")
        candidate=self.git(self.repo,"rev-parse","HEAD")
        report=review.compare(self.repo,REPO,BRANCH,self.base,candidate,
                              expected_paths=["external"])
        self.assertIn("committed_scope_unsupported_change",report["findings"])
        self.assertFalse(report["push_allowed"])

    def test_linear_multi_commit_campaign_is_reviewable_without_push(self):
        self.commit("second")
        final = self.git(self.repo, "rev-parse", "HEAD")
        report = review.compare(self.repo, REPO, BRANCH, self.base, final,
                                expected_paths=["file.txt"], max_commits=4)
        self.assertEqual(report["status"], "observed_exact_chain", report)
        self.assertEqual(report["commit_count"], 2)
        self.assertTrue(report["history_scope_verified"])
        self.assertRegex(report["commit_chain_sha256"], r"^[0-9a-f]{64}$")
        self.assertFalse(report["push_allowed"])
        self.assertEqual(self.git(self.remote,"rev-parse","refs/heads/"+BRANCH),self.base)

    def test_published_continuation_reuses_exact_linear_chain_without_push(self):
        self.commit("second")
        final=self.git(self.repo,"rev-parse","HEAD")
        self.git(self.repo,"push","origin","HEAD:refs/heads/"+BRANCH)
        (self.repo/"file.txt").write_text("operator edits",encoding="utf-8")
        before=self.git(self.repo,"status","--porcelain")
        report=review.compare(self.repo,REPO,BRANCH,self.base,final,
            expected_paths=["file.txt"],max_commits=4,published_continuation=True)
        self.assertEqual(report["status"],"observed_published_continuation",report)
        self.assertEqual(report["commit_count"],2)
        self.assertTrue(report["history_scope_verified"])
        self.assertFalse(report["push_allowed"])
        self.assertFalse(report["write_authorization"])
        self.assertEqual(self.git(self.repo,"status","--porcelain"),before)
        self.assertEqual(self.git(self.remote,"rev-parse","refs/heads/"+BRANCH),final)
        with self.assertRaises(review.RefError):
            review.compare(self.repo,REPO,BRANCH,self.base,final,
                expected_paths=["file.txt"],max_commits=4,remote_at_candidate=True)

    def test_published_continuation_detects_remote_movement_after_last_scope_read(self):
        self.git(self.repo,"push","origin","HEAD:refs/heads/"+BRANCH)
        original=review._committed_scope
        count=0
        def changed(*args,**kwargs):
            nonlocal count
            count+=1
            proof=original(*args,**kwargs)
            if count==2:
                self.commit("foreign update")
                self.git(self.repo,"push","origin","HEAD:refs/heads/"+BRANCH)
            return proof
        with patch.object(review,"_committed_scope",side_effect=changed):
            out=review.compare(self.repo,REPO,BRANCH,self.base,self.candidate,
                expected_paths=["file.txt"],published_continuation=True)
        self.assertFalse(out["observations_match"])
        self.assertFalse(out["scope_matches"])
        self.assertFalse(out["history_scope_verified"])
        self.assertIn("local_candidate_ref_changed",out["findings"])

    def test_published_continuation_refuses_missing_scope_and_transient_extra(self):
        with self.assertRaises(review.RefError):
            review.compare(self.repo,REPO,BRANCH,self.base,self.candidate,published_continuation=True)
        extra=self.repo/"extra.txt"
        extra.write_text("fixture",encoding="utf-8")
        self.git(self.repo,"add","extra.txt")
        self.git(self.repo,"commit","-m","extra")
        self.git(self.repo,"rm","extra.txt")
        self.git(self.repo,"commit","-m","remove extra")
        final=self.git(self.repo,"rev-parse","HEAD")
        self.git(self.repo,"push","origin","HEAD:refs/heads/"+BRANCH)
        out=review.compare(self.repo,REPO,BRANCH,self.base,final,
             expected_paths=["file.txt"],max_commits=4,published_continuation=True)
        self.assertIn("intermediate_committed_scope_mismatch",out["findings"])
        self.assertFalse(out["observations_match"])

    def test_published_continuation_cli_preserves_readonly_result(self):
        self.commit("second")
        final=self.git(self.repo,"rev-parse","HEAD")
        self.git(self.repo,"push","origin","HEAD:refs/heads/"+BRANCH)
        args=["--checkout",str(self.repo),"--repository",REPO,"--branch",BRANCH,
              "--expected-head",self.base,"--candidate-sha",final,"--expect-path","file.txt",
              "--max-commits","4","--published-continuation"]
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(args),0)
        result=json.loads(output.getvalue())
        self.assertEqual(result["status"],"observed_published_continuation")
        self.assertFalse(result["push_allowed"])
        self.assertFalse(result["dispatch_allowed"])

    def test_hidden_transient_out_of_scope_file_is_rejected(self):
        secret = self.repo / "transient.txt"
        secret.write_text("fixture", encoding="utf-8")
        self.git(self.repo, "add", "transient.txt")
        self.git(self.repo, "commit", "-m", "temporary extra")
        self.git(self.repo, "rm", "transient.txt")
        self.git(self.repo, "commit", "-m", "remove extra")
        final = self.git(self.repo, "rev-parse", "HEAD")
        report = review.compare(self.repo, REPO, BRANCH, self.base, final,
                                expected_paths=["file.txt"], max_commits=4)
        self.assertIn("intermediate_committed_scope_mismatch", report["findings"])
        self.assertFalse(report["observations_match"])

    def test_batch_review_requires_scope_and_enforces_commit_limit(self):
        self.commit("second")
        self.commit("third")
        final = self.git(self.repo, "rev-parse", "HEAD")
        with self.assertRaises(review.RefError):
            review.compare(self.repo, REPO, BRANCH, self.base, final, max_commits=4)
        report = review.compare(self.repo, REPO, BRANCH, self.base, final,
                                expected_paths=["file.txt"], max_commits=2)
        self.assertIn("candidate_chain_exceeds_bound", report["findings"])
        self.assertFalse(report["push_allowed"])

    def test_merge_in_candidate_chain_is_not_linear(self):
        self.git(self.repo, "checkout", "-b", "fixture-side", self.base)
        (self.repo / "side.txt").write_text("fixture", encoding="utf-8")
        self.git(self.repo, "add", "side.txt")
        self.git(self.repo, "commit", "-m", "side")
        self.git(self.repo, "checkout", BRANCH)
        self.git(self.repo, "merge", "--no-ff", "fixture-side", "-m", "merge")
        final = self.git(self.repo, "rev-parse", "HEAD")
        report = review.compare(self.repo, REPO, BRANCH, self.base, final,
                                expected_paths=["file.txt","side.txt"], max_commits=4)
        self.assertIn("candidate_chain_not_linear", report["findings"])
        self.assertFalse(report["observations_match"])

    def test_public_cli_reports_no_permission(self):
        argv=["--checkout",str(self.repo),"--repository",REPO,"--branch",BRANCH,
              "--expected-head",self.base,"--candidate-sha",self.candidate]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(argv),0)
        self.assertFalse(json.loads(out.getvalue())["push_allowed"])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(argv+["--expect-path","file.txt"]),0)
        self.assertTrue(json.loads(out.getvalue())["scope_matches"])
        argv[argv.index("--branch")+1]="HEAD~1"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(argv),2)
        self.assertFalse(json.loads(out.getvalue())["dispatch_allowed"])


if __name__=="__main__":
    unittest.main()
