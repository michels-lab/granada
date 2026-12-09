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

    def test_public_cli_reports_no_permission(self):
        argv=["--checkout",str(self.repo),"--repository",REPO,"--branch",BRANCH,
              "--expected-head",self.base,"--candidate-sha",self.candidate]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(argv),0)
        self.assertFalse(json.loads(out.getvalue())["push_allowed"])
        argv[argv.index("--branch")+1]="HEAD~1"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(argv),2)
        self.assertFalse(json.loads(out.getvalue())["dispatch_allowed"])


if __name__=="__main__":
    unittest.main()
