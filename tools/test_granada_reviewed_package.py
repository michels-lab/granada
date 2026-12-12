"""Real disposable Git worktree + fixture remote/master reads, no worker."""
import hashlib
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
        report=package.prepare(self.authority,self.contract,self.branch,self.app.root,self.dest,self.envelope)
        self.digest=report["envelope_sha256"]
        return report

    def verify(self):
        return package.verify(self.authority,self.app.root,self.dest,self.envelope,expected_digest=self.digest)

    def candidate(self,extra=False):
        (self.dest/"helper.py").write_text("value = 42\n",encoding="utf-8")
        if extra:
            (self.dest/"base.txt").write_text("unreviewed\n",encoding="utf-8")
        package.git._git(self.dest,"add",".")
        package.git._git(self.dest,"-c","commit.gpgsign=false","commit","-m","candidate")
        return package.git._text(self.dest,"rev-parse","HEAD")

    def review(self,sha):
        return package.review_candidate(self.authority,self.app.root,self.dest,self.envelope,
                                        expected_digest=self.digest,candidate_sha=sha)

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


    def test_candidate_roundtrip_uses_real_git_and_exact_retained_digest(self):
        self.prepare()
        sha=self.candidate()
        # A newer unrelated master revision may be reviewed, but must remain
        # stable for all candidate bookends.
        self.snapshot["sha"]="f"*40
        report=self.review(sha)
        self.assertEqual(report["status"],"candidate_scope_and_syntax_observed")
        self.assertEqual(report["reviewed_master_sha"],"f"*40)
        self.assertEqual(report["candidate_sha"],sha)
        self.assertTrue(report["syntax_verified"])
        for key in ("functional_qa_verified","worker_exit_verified","dispatch_allowed","merge_allowed"):
            self.assertFalse(report[key])
        self.assertNotIn("private reviewed brief",json.dumps(report))
        self.assertEqual(package.git._git(self.dest,"status","--porcelain"),b"")

    def test_candidate_extra_path_or_remote_move_held(self):
        self.prepare()
        sha=self.candidate(extra=True)
        with self.assertRaises(ValueError):
            self.review(sha)
        with patch.object(campaign.development_ref,"_remote",return_value="f"*40):
            with self.assertRaises(ValueError):
                self.review(sha)

    def test_rehashed_changed_contract_not_same_retained_handoff(self):
        self.prepare()
        original=self.envelope.read_bytes()
        doc=json.loads(original)
        doc["contract"]["brief"]="substituted review"
        changed=scope.decode(doc["contract"])
        doc["binding"]["contract_sha256"]=changed.digest
        altered=package._encoded(doc)
        self.envelope.write_bytes(altered)
        self.assertNotEqual(hashlib.sha256(altered).hexdigest(),self.digest)
        with self.assertRaisesRegex(ValueError,"digest differs"):
            self.verify()
        self.assertEqual(self.envelope.read_bytes(),altered)

    def test_candidate_requires_clean_isolated_worktree_and_not_base(self):
        self.prepare()
        with self.assertRaises(ValueError):
            self.review(self.app.base)
        sha=self.candidate()
        (self.dest/"local-only.txt").write_text("keep",encoding="utf-8")
        with self.assertRaises(ValueError):
            self.review(sha)
        self.assertTrue((self.dest/"local-only.txt").exists())


    def test_cli_preparation_verification_and_candidate_roundtrip(self):
        import io
        from contextlib import redirect_stdout
        from dataclasses import asdict
        from granada_engine import cli
        contract_path=self.private/"contract.json"
        contract_path.write_text(json.dumps({"schema":2,**asdict(self.contract)}),encoding="utf-8")
        common=["--master-checkout",str(self.authority.root),"--source",str(self.app.root),
                "--worktree",str(self.dest),"--envelope",str(self.envelope)]
        def run(action,args):
            with patch.object(cli.master_bridge,"MasterCheckout",return_value=self.authority), \
                 redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["reviewed-package",action,*common,*args]),2)
            return json.loads(out.getvalue())
        prepared=run("prepare",["--contract",str(contract_path),"--branch",self.branch])
        digest=prepared["envelope_sha256"]
        verified=run("verify",["--expected-envelope-sha256",digest])
        self.assertEqual(verified["status"],"private_package_verified")
        sha=self.candidate()
        result=run("candidate",["--expected-envelope-sha256",digest,"--candidate-sha",sha])
        self.assertEqual(result["status"],"candidate_scope_and_syntax_observed")
        self.assertFalse(result["dispatch_allowed"])
        self.assertFalse(result["functional_qa_verified"])


    def test_exact_native_spec_no_overwrite_and_private_digest(self):
        self.prepare()
        output=self.private/"native.txt"
        report=package.prepare_native_spec(self.authority,self.app.root,self.dest,self.envelope,output,
                                           expected_digest=self.digest)
        body=output.read_bytes()
        self.assertIn(self.digest.encode("ascii"),body)
        self.assertEqual(report["native_spec_sha256"],hashlib.sha256(body).hexdigest())
        self.assertNotIn("private reviewed brief",json.dumps(report))
        with self.assertRaises(FileExistsError):
            package.prepare_native_spec(self.authority,self.app.root,self.dest,self.envelope,output,
                                        expected_digest=self.digest)
        self.assertEqual(output.read_bytes(),body)

    def test_native_spec_rejects_authority_move_and_envelope_alias(self):
        self.prepare()
        output=self.private/"native.txt"
        self.snapshot["sha"]="f"*40
        with self.assertRaises(ValueError):
            package.prepare_native_spec(self.authority,self.app.root,self.dest,self.envelope,output,
                                        expected_digest=self.digest)
        self.assertFalse(output.exists())
        self.snapshot["sha"]=campaign_fixture.SHA
        with self.assertRaises(ValueError):
            package.prepare_native_spec(self.authority,self.app.root,self.dest,self.envelope,self.envelope,
                                        expected_digest=self.digest)
