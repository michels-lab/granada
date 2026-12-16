"""Historical job attachment, independent byte verification; no owner worker."""
import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from granada_engine import process_cohort as c, cohort_bundle as b
from granada_engine import cohort_recovery as recovery, windows_job as job
from granada_engine import owned_job_review as review
from granada_engine.supervisor import LAB
from test_granada_process_cohort import Reader, SELECTOR, STAMP


class OwnedJobReviewTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve()
        self.source=self.base/"source"
        self.source.mkdir(mode=0o700)
        self.backup=self.base/"backup"
        self.backup.mkdir(mode=0o700)
        self.journal=self.source/c.NAME
        self.bundle=self.backup/"cohort-review-job.json"
        self.target=self.backup/"owned-job-review-fixture.json"
        c.initialize(SELECTOR,self.journal,hostname=LAB,reader=Reader({101:1},{101:1000}),now=STAMP)
        c.sample(SELECTOR,self.journal,hostname=LAB,reader=Reader({},{}),now=STAMP)
        self.ref=b.export(self.journal,self.bundle)["bundle_sha256"]
        self.initial=job.Sample(101,1000,False,True,job.KILL_ON_CLOSE,1,1,0,0,(101,))
        self.final=replace(self.initial,root_signaled=True,root_exit_time=1200,active=0,member_pids=())

    def witness(self,initial=None,final=None):
        reader=Mock()
        reader.read.side_effect=[initial or self.initial,*([final or self.final]*4)]
        return job.Witness(reader)

    def export(self,witness=None,target=None,selector=SELECTOR):
        return review.export(self.journal,self.bundle,self.ref,selector,witness or self.witness(),target or self.target)

    def test_verified_after_complete_source_loss(self):
        result=self.export()
        for name in recovery.FILES:
            (self.source/name).unlink()
        verified=review.verify(self.target,result["review_sha256"],self.bundle,self.ref)
        self.assertEqual(result,verified)
        self.assertFalse(verified["exit_confirmed"])
        self.assertFalse(verified["provider_root_verified"])
        self.assertFalse(verified["release_allowed"])
        self.assertFalse(verified["dispatch_allowed"])
        raw=self.target.read_text()
        for forbidden in ("root_pid","root_created","member_pids","fixture-dispatch","fixture-runtime","root_exit_time"):
            self.assertNotIn(forbidden,raw)
        self.assertFalse(self.journal.exists())

    def test_real_cli_verifies_committed_pair_after_source_loss_and_refuses_missing_marker(self):
        import subprocess
        import sys
        result=self.export()
        for name in recovery.FILES:
            (self.source/name).unlink()
        script=Path(__file__).resolve().parent/"granada.py"
        command=[sys.executable,"-B",str(script),"supervisor-process-cohort","verify-owned-job-review",
                 "--review",str(self.target),"--review-sha256",result["review_sha256"],
                 "--bundle",str(self.bundle),"--bundle-sha256",self.ref]
        good=subprocess.run(command,capture_output=True,encoding="utf-8",timeout=30)
        self.assertEqual(good.returncode,2,good.stderr)
        self.assertEqual(json.loads(good.stdout),result)
        review._seal_path(self.target).unlink()
        bad=subprocess.run(command,capture_output=True,encoding="utf-8",timeout=30)
        self.assertNotEqual(bad.returncode,0)
        self.assertNotIn("historical_owned_job_review_verified",bad.stdout)
        self.assertFalse(self.journal.exists())

    def test_wrong_root_identity_or_live_job_cannot_export(self):
        for row in (replace(self.initial,pid=102,member_pids=(102,)),
                    replace(self.initial,created=999)):
            with self.assertRaises(ValueError):
                self.export(self.witness(initial=row))
        with self.assertRaises(ValueError):
            self.export(self.witness(final=self.initial))
        self.assertFalse(self.target.exists())

    def test_stale_reference_and_incomplete_source_refused(self):
        c.sample(SELECTOR,self.journal,hostname=LAB,reader=Reader({},{}),now=STAMP)
        with self.assertRaises(ValueError):
            self.export()
        (self.source/c.WITNESS).unlink()
        with self.assertRaises(ValueError):
            self.export()
        self.assertFalse(self.target.exists())

    def test_no_clobber_and_source_directory_refused(self):
        with self.assertRaises(ValueError):
            self.export(target=self.source/"owned-job-review-no.json")
        result=self.export()
        before=self.target.read_bytes()
        with self.assertRaises(ValueError):
            self.export()
        self.assertEqual(self.target.read_bytes(),before)
        self.assertEqual(review.verify(self.target,result["review_sha256"],self.bundle,self.ref),result)

    def test_changed_artifact_hash_and_forged_binding_refused(self):
        result=self.export()
        doc=json.loads(self.target.read_text())
        doc["root_identity_digest"]="0"*64
        raw=json.dumps(doc).encode()
        self.target.write_bytes(raw)
        for sha in (result["review_sha256"],hashlib.sha256(raw).hexdigest()):
            with self.assertRaises(ValueError):
                review.verify(self.target,sha,self.bundle,self.ref)

    def test_review_requires_independent_bundle_bytes(self):
        result=self.export()
        self.bundle.write_bytes(self.bundle.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            review.verify(self.target,result["review_sha256"],self.bundle,self.ref)

    def test_change_after_publication_preserved_without_receipt(self):
        reader=Mock()
        changed=replace(self.final,root_exit_time=1201)
        reader.read.side_effect=[self.initial,self.final,self.final,changed,changed]
        with self.assertRaises(ValueError):
            self.export(job.Witness(reader))
        self.assertTrue(self.target.exists())
        self.assertFalse(review._seal_path(self.target).exists())
        # Even a reconstructed SHA cannot verify the uncommitted file.
        with self.assertRaises((ValueError,OSError)):
            review.verify(self.target,hashlib.sha256(self.target.read_bytes()).hexdigest(),
                          self.bundle,self.ref)
        with self.assertRaises(ValueError):
            self.export()

    def test_interruption_before_commit_marker_keeps_unverified_data(self):
        real=c._publish_new
        def publish(path,doc):
            if path==review._seal_path(self.target):
                raise OSError("simulated interruption before commit point")
            return real(path,doc)
        with patch.object(c,"_publish_new",side_effect=publish):
            with self.assertRaises(OSError):
                self.export()
        self.assertTrue(self.target.exists())
        self.assertFalse(review._seal_path(self.target).exists())
        with self.assertRaises((ValueError,OSError)):
            review.verify(self.target,hashlib.sha256(self.target.read_bytes()).hexdigest(),
                          self.bundle,self.ref)

    def test_missing_or_changed_commit_marker_refused(self):
        result=self.export()
        marker=review._seal_path(self.target)
        marker.write_text(json.dumps({"schema":True,"mode":"historical_owned_job_review_commit",
                         "review_sha256":result["review_sha256"],"cohort_bundle_sha256":self.ref}))
        with self.assertRaises(ValueError):
            review.verify(self.target,result["review_sha256"],self.bundle,self.ref)
        marker.unlink()
        with self.assertRaises((ValueError,OSError)):
            review.verify(self.target,result["review_sha256"],self.bundle,self.ref)

    def test_preexisting_marker_cannot_be_adopted_or_overwritten(self):
        marker=review._seal_path(self.target)
        marker.write_text("foreign",encoding="ascii")
        with self.assertRaises(ValueError):
            self.export()
        self.assertFalse(self.target.exists())
        self.assertEqual(marker.read_text(encoding="ascii"),"foreign")

    def with_child_cohort(self,created=1001):
        c.sample(SELECTOR,self.journal,hostname=LAB,
                 reader=Reader({101:1,102:101},{101:1000,102:created}),now=STAMP)
        c.sample(SELECTOR,self.journal,hostname=LAB,reader=Reader({},{}),now=STAMP)
        self.bundle=self.backup/"cohort-review-child.json"
        self.ref=b.export(self.journal,self.bundle)["bundle_sha256"]

    def child_witness(self,child_pid=102,child_created=1001):
        initial=replace(self.initial,member_identities=((101,1000),))
        active=replace(initial,total=2,active=2,member_pids=(101,child_pid),
                       member_identities=((101,1000),(child_pid,child_created)))
        final=replace(self.final,total=2,member_identities=())
        reader=Mock(read=Mock(side_effect=[initial,active,active,*([final]*4)]))
        witness=job.Witness(reader)
        self.assertTrue(witness.observe()["member_creation_identity_complete"])
        return witness

    def test_same_count_wrong_child_or_reused_pid_is_not_coverage(self):
        self.with_child_cohort()
        for witness in (self.child_witness(child_pid=103),self.child_witness(child_created=1002)):
            with self.assertRaisesRegex(ValueError,"exact cohort members"):
                self.export(witness)
        self.assertFalse(self.target.exists())

    def test_exact_descendant_coverage_committed_and_recovered(self):
        self.with_child_cohort()
        result=self.export(self.child_witness())
        self.assertTrue(result["cohort_exact_member_coverage_committed"])
        self.assertFalse(result["legacy_count_only_review"])
        self.assertFalse(result["provider_root_verified"])
        for name in recovery.FILES:
            (self.source/name).unlink()
        self.assertEqual(review.verify(self.target,result["review_sha256"],self.bundle,self.ref),result)

    def test_legacy_count_only_attachment_remains_readable_but_not_exact_coverage(self):
        result=self.export()
        doc=json.loads(self.target.read_bytes())
        doc["schema"]=1
        doc.pop("cohort_exact_member_coverage_sha256")
        raw=json.dumps(doc).encode("ascii")
        sha=hashlib.sha256(raw).hexdigest()
        self.target.write_bytes(raw)
        review._seal_path(self.target).write_text(json.dumps(review._seal(sha,self.ref)),encoding="ascii")
        report=review.verify(self.target,sha,self.bundle,self.ref)
        self.assertTrue(report["legacy_count_only_review"])
        self.assertFalse(report["cohort_exact_member_coverage_committed"])
        self.assertFalse(report["exit_confirmed"])

    def test_cohort_count_cannot_exceed_owned_job_accounting(self):
        c.sample(SELECTOR,self.journal,hostname=LAB,
                 reader=Reader({101:1,102:101},{101:1000,102:1001}),now=STAMP)
        c.sample(SELECTOR,self.journal,hostname=LAB,reader=Reader({},{}),now=STAMP)
        self.bundle=self.backup/"cohort-review-larger.json"
        self.ref=b.export(self.journal,self.bundle)["bundle_sha256"]
        with self.assertRaises(ValueError):
            self.export()
        self.assertFalse(self.target.exists())


if __name__=="__main__":
    unittest.main()
