"""Real local Git worktree preparation; authority/source fixture bookends."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from granada_engine import workspace_preparation as workspace, source_contract as scope
from granada_engine.supervisor import LAB
import test_granada_candidate_review as app_fixture


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.app=app_fixture.CandidateReviewTests(methodName="test_valid_commit_no_execution_and_dirty_edits_preserved")
        self.addCleanup(self.app.doCleanups)
        self.app.setUp()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest=Path(tmp.name).resolve()/"reserved"
        self.contract=scope.PackageContract("photo",app_fixture.REPO,self.app.base,
             (scope.Change("helper.py","add","python"),),"reviewed source")
        self.claim={"task_id":"photo","repository":app_fixture.REPO,
                    "owner":"granada-lab-fixture","branch":"granada/reserved-fixture",
                    "claim_commit":"a"*40,"granada_contract":self.contract.claim_metadata()}
        self.authority=Mock()

    def prepare(self,*,destination=None,check=None,host=LAB):
        return workspace.prepare(self.authority,self.contract,self.claim,self.app.root,
                  destination or self.dest,hostname=host,
                  source_check=check or (lambda p,c:c.source_proof()))

    def test_actual_linked_worktree_clean_base_and_original_dirty_preserved(self):
        (self.app.root/"base.txt").write_text("operator edit",encoding="utf-8")
        old=self.app.git("status","--porcelain")
        with patch.object(workspace.binding,"_authority_check",return_value="a"*40):
            result=self.prepare()
            self.assertFalse(result["dispatch_allowed"])
            self.assertEqual(result["status"],"isolated_worktree_prepared")
            self.assertEqual(self.app.git("status","--porcelain"),old)
            self.assertEqual((self.dest/"base.txt").read_text(encoding="utf-8"),"base")
            self.assertEqual(workspace.git._text(self.dest,"rev-parse","HEAD"),self.contract.base_sha)
            self.assertEqual(workspace.git._text(self.dest,"symbolic-ref","HEAD"),"refs/heads/"+self.claim["branch"])
            with self.assertRaises(ValueError):
                self.prepare()

    def test_new_work_authority_hold_never_creates_branch_or_destination(self):
        from granada_engine.supervisor import SupervisorError
        with patch.object(workspace.binding,"_authority_check",
                          side_effect=SupervisorError("legacy preparation disabled")) as authority:
            with self.assertRaisesRegex(ValueError,"preparation disabled"):
                self.prepare()
        authority.assert_called_once_with(self.authority,self.contract,self.claim,new_work=True)
        self.assertFalse(self.dest.exists())
        self.assertNotIn(self.claim["branch"],self.app.git("branch","--list"))

    def test_preexisting_branch_or_nested_destination_refused(self):
        self.app.git("branch",self.claim["branch"])
        with patch.object(workspace.binding,"_authority_check") as auth:
            with self.assertRaises(ValueError):
                self.prepare()
            with self.assertRaises(ValueError):
                self.prepare(destination=self.app.root/"nested")
            auth.assert_not_called()
        self.assertFalse(self.dest.exists())

    def test_source_moved_before_creation(self):
        with patch.object(workspace.binding,"_authority_check",return_value="a"*40):
            with self.assertRaises(ValueError):
                self.prepare(check=lambda p,c:{})
        self.assertFalse(self.dest.exists())

    def test_master_moved_after_creation_preserves_worktree_and_branch(self):
        with patch.object(workspace.binding,"_authority_check",side_effect=["a"*40,"a"*40,"b"*40]):
            with self.assertRaisesRegex(ValueError,"preserve prepared"):
                self.prepare()
        self.assertTrue(self.dest.is_dir())
        self.assertEqual(workspace.git._text(self.dest,"rev-parse","HEAD"),self.contract.base_sha)

    def test_wrong_host_and_preexisting_files_never_touch(self):
        with self.assertRaises(ValueError):
            self.prepare(host="other")
        self.dest.mkdir()
        keep=self.dest/"keep.txt"
        keep.write_text("operator file",encoding="utf-8")
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertEqual(keep.read_text(encoding="utf-8"),"operator file")
