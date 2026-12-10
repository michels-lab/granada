"""Real disposable Git worktree + fixture remote/master reads, no worker."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from granada_engine import reviewed_package as package, campaign_preflight as campaign
from granada_engine import source_contract as scope
import test_granada_candidate_review as app_fixture
import test_granada_campaign_preflight as campaign_fixture


class ReviewedPackageTests(unittest.TestCase):
    def setUp(self):
        self.app=app_fixture.CandidateReviewTests(methodName="test_valid_commit_no_execution_and_dirty_edits_preserved")
        self.addCleanup(self.app.doCleanups)
        self.app.setUp()
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.private=Path(temp.name).resolve()
        self.dest=self.private/"isolated"
        self.envelope=self.private/"package.json"
        self.branch="granada/reviewed-fixture"
        self.contract=scope.PackageContract("one",app_fixture.REPO,self.app.base,
            (scope.Change("helper.py","add","python"),),"private reviewed brief")
        self.app.git("worktree","add","-b",self.branch,str(self.dest),self.app.base)
        self.authority=Mock(root=self.private/"master")
        self.snapshot=campaign_fixture.snapshot()
        self.snapshot["claims"]["reservation_mode"]="disabled"
        self.snapshot["handoffs"]["history"]=[]
        for target,value in ((campaign.lab_preflight,"authority_snapshot"),
                             (campaign,"_remote"),(campaign.development_ref,"_remote")):
            p=patch.object(target,value,return_value=self.snapshot if value=="authority_snapshot" else self.app.base)
            p.start()
            self.addCleanup(p.stop)

    def prepare(self):
        return package.prepare(self.authority,self.contract,self.branch,self.app.root,self.dest,self.envelope)

    def verify(self):
        return package.verify(self.authority,self.app.root,self.dest,self.envelope)

    def test_prepares_and_rechecks_existing_worktree_without_claim_or_edits(self):
        (self.app.root/"base.txt").write_text("operator change",encoding="utf-8")
        before=self.app.git("status","--porcelain")
        report=self.prepare()
        self.assertEqual(report["status"],"private_package_prepared")
        self.assertNotIn("private reviewed brief",json.dumps(report))
        self.assertFalse(report["dispatch_allowed"])
        self.assertEqual(self.verify()["envelope_sha256"],report["envelope_sha256"])
        self.assertEqual(self.app.git("status","--porcelain"),before)
        self.assertEqual(self.envelope.stat().st_nlink,1)
        raw=self.envelope.read_bytes()
        with self.assertRaises(FileExistsError):
            self.prepare()
        self.assertEqual(self.envelope.read_bytes(),raw)

    def test_authority_move_and_dirty_or_unrelated_worktree_refused(self):
        self.prepare()
        before=self.envelope.read_bytes()
        self.snapshot["sha"]="f"*40
        with self.assertRaises(ValueError):
            self.verify()
        self.snapshot["sha"]=campaign_fixture.SHA
        (self.dest/"unexpected.txt").write_text("operator file",encoding="utf-8")
        with self.assertRaises(ValueError):
            self.verify()
        self.assertEqual(self.envelope.read_bytes(),before)

    def test_existing_claim_policy_or_foreign_branch_never_publishes(self):
        self.snapshot["claims"].pop("reservation_mode")
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertFalse(self.envelope.exists())
        self.snapshot["claims"]["reservation_mode"]="disabled"
        with self.assertRaises(ValueError):
            package.prepare(self.authority,self.contract,"granada/other",
                            self.app.root,self.dest,self.envelope)
        self.assertFalse(self.envelope.exists())

    def test_envelope_tamper_and_inside_checkout_refused(self):
        self.prepare()
        doc=json.loads(self.envelope.read_bytes())
        doc["dispatch_allowed"]=True
        self.envelope.write_text(json.dumps(doc),encoding="utf-8")
        with self.assertRaises(ValueError):
            self.verify()
        with self.assertRaises(ValueError):
            package.prepare(self.authority,self.contract,self.branch,self.app.root,self.dest,
                            self.dest/"private.json")
        self.assertFalse((self.dest/"private.json").exists())
