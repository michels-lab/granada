"""Private independent cohort review/repair; no runtime or owner process."""
import json
import tempfile
import unittest
from pathlib import Path
from granada_engine import process_cohort as c, cohort_recovery as r, cohort_bundle as b
from granada_engine.supervisor import LAB
from test_granada_process_cohort import SELECTOR, STAMP, Reader


class CohortBundleTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name).resolve()
        self.source=base/"source"
        self.source.mkdir(mode=0o700)
        self.backup=base/"independent"
        self.backup.mkdir(mode=0o700)
        self.path=self.source/c.NAME
        self.bundle=self.backup/"cohort-review-fixture.json"
        c.initialize(SELECTOR,self.path,hostname=LAB,reader=Reader({101:1},{101:1000}),now=STAMP)

    def advance(self):
        c.sample(SELECTOR,self.path,hostname=LAB,
                 reader=Reader({101:1,102:101},{101:1000,102:1001}),now=STAMP)

    def test_export_exact_bytes_and_verify_after_complete_source_loss(self):
        self.advance()
        before=r.snapshot(self.path)[0]
        report=b.export(self.path,self.bundle)
        self.assertEqual(report["file_count"],3)
        self.assertEqual(b._read(self.bundle,report["bundle_sha256"])[1][0],before)
        for name in r.FILES:
            (self.source/name).unlink()
        verified=b.verify(self.bundle,report["bundle_sha256"])
        self.assertTrue(verified["bundle_verified"])
        self.assertFalse(verified["exit_confirmed"])
        self.assertFalse(verified["repair_primary_eligible"])
        self.assertFalse(self.path.exists())

    def test_reference_detects_all_latest_copies_rolled_back(self):
        old=r.snapshot(self.path)[0]
        self.advance()
        report=b.export(self.path,self.bundle)
        for name,raw in old.items():
            (self.source/name).write_bytes(raw)
        self.assertEqual(c.status(self.path)["status"],"known_members_observed")
        result=b.compare(self.path,self.bundle,report["bundle_sha256"])
        self.assertEqual(result["status"],"reference_history_regressed_or_divergent")
        self.assertFalse(result["retry_allowed"])
        self.path.unlink()
        plan=r.review(self.path,SELECTOR)
        with self.assertRaises(ValueError):
            r.recover(self.path,SELECTOR,plan["review_digest"],reference_bundle=self.bundle,
                      reference_sha256=report["bundle_sha256"])
        self.assertFalse(self.path.exists())

    def test_reference_allows_exact_monotonic_missing_primary_repair(self):
        report=b.export(self.path,self.bundle)
        self.advance()
        self.path.unlink()
        plan=r.review(self.path,SELECTOR)
        out=r.recover(self.path,SELECTOR,plan["review_digest"],reference_bundle=self.bundle,
                      reference_sha256=report["bundle_sha256"])
        self.assertTrue(out["independent_reference_checked"])
        self.assertEqual(out["recovered_samples"],2)
        self.assertTrue(b.compare(self.path,self.bundle,report["bundle_sha256"])["reference_history_retained"])
        self.assertFalse(out["dispatch_allowed"])

    def test_export_preserves_interrupted_pair_and_never_overwrites(self):
        old=self.path.read_bytes()
        self.advance()
        self.path.write_bytes(old)
        report=b.export(self.path,self.bundle)
        self.assertEqual(report["status"],"witness_ahead_review")
        self.assertFalse(report["repair_primary_eligible"])
        before=self.bundle.read_bytes()
        with self.assertRaises(ValueError):
            b.export(self.path,self.bundle)
        self.assertEqual(before,self.bundle.read_bytes())
        self.assertEqual(self.path.read_bytes(),old)

    def test_export_uses_bundle_not_individual_journal_limit(self):
        from unittest.mock import patch
        envelope=b._envelope(r.snapshot(self.path)[0])
        expected=c._initial_bytes(envelope,b.MAX_BUNDLE)
        # Existing files remain valid; only the old export serialization
        # limit would incorrectly reject this exact envelope.
        with patch.object(c,"MAX_BYTES",len(expected)-1):
            report=b.export(self.path,self.bundle)
        self.assertEqual(self.bundle.read_bytes(),expected)
        self.assertTrue(b.verify(self.bundle,report["bundle_sha256"])["bundle_verified"])

    def test_same_byte_source_replacement_during_export_withholds_receipt(self):
        from unittest.mock import patch
        original=c._publish_bytes_new
        witness=self.source/c.WITNESS
        before=witness.read_bytes()
        def swapped(path,raw):
            published=original(path,raw)
            other=self.source/"replacement.tmp"
            other.write_bytes(before)
            other.replace(witness)
            return published
        with patch.object(c,"_publish_bytes_new",side_effect=swapped):
            with self.assertRaises(ValueError):
                b.export(self.path,self.bundle)
        self.assertTrue(self.bundle.exists())
        self.assertEqual(witness.read_bytes(),before)

    def test_bundle_hash_tamper_and_unrelated_files_refused(self):
        report=b.export(self.path,self.bundle)
        self.bundle.write_bytes(self.bundle.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            b.verify(self.bundle,report["bundle_sha256"])
        import hashlib
        doc=json.loads(self.bundle.read_text(encoding="utf-8"))
        doc["files"]["selector.json"]="e30="
        raw=json.dumps(doc).encode()
        self.bundle.write_bytes(raw)
        with self.assertRaises(ValueError):
            b.verify(self.bundle,hashlib.sha256(raw).hexdigest())

    def test_export_refuses_same_source_and_does_not_copy_selector(self):
        (self.source/"selector.json").write_text(json.dumps(SELECTOR),encoding="utf-8")
        with self.assertRaises(ValueError):
            b.export(self.path,self.source/"cohort-review-no.json")
        report=b.export(self.path,self.bundle)
        self.assertNotIn("selector.json",json.loads(self.bundle.read_text(encoding="utf-8"))["files"])
        self.assertNotIn(SELECTOR["dispatch_id"],json.dumps(report))

    def test_cli_verify_real_subprocess(self):
        import subprocess,sys
        report=b.export(self.path,self.bundle)
        script=Path(__file__).resolve().parent/"granada.py"
        proc=subprocess.run([sys.executable,"-B",str(script),"supervisor-process-cohort",
                             "verify-review","--bundle",str(self.bundle),"--bundle-sha256",
                             report["bundle_sha256"]],capture_output=True,encoding="utf-8",timeout=30)
        self.assertEqual(proc.returncode,2,proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["bundle_verified"])


    def test_exact_independent_reference_repairs_only_missing_witness(self):
        self.advance()
        original=r.snapshot(self.path)[0]
        ref=b.export(self.path,self.bundle)
        (self.source/c.WITNESS).unlink()
        plan=r.review(self.path,SELECTOR)
        self.assertTrue(plan["missing_copy_reference_required"])
        out=r.recover_missing_copy(self.path,SELECTOR,"witness",plan["review_digest"],
                    reference_bundle=self.bundle,reference_sha256=ref["bundle_sha256"])
        self.assertEqual(r.snapshot(self.path)[0],original)
        self.assertEqual(out["recovered_component"],"witness")
        self.assertFalse(out["exit_confirmed"])
        with self.assertRaises(ValueError):
            r.recover_missing_copy(self.path,SELECTOR,"witness",plan["review_digest"],
                    reference_bundle=self.bundle,reference_sha256=ref["bundle_sha256"])

    def test_exact_independent_reference_repairs_origin_without_reanchoring(self):
        original=r.snapshot(self.path)[0]
        ref=b.export(self.path,self.bundle)
        (self.source/c.ORIGIN).unlink()
        plan=r.review(self.path,SELECTOR)
        self.assertTrue(plan["missing_copy_reference_required"])
        out=r.recover_missing_copy(self.path,SELECTOR,"origin",plan["review_digest"],
                    reference_bundle=self.bundle,reference_sha256=ref["bundle_sha256"])
        self.assertEqual(r.snapshot(self.path)[0],original)
        self.assertEqual(out["recovered_component"],"origin")
        self.assertFalse(out["claim_mutation_allowed"])

    def test_old_or_incomplete_reference_cannot_recreate_missing_copy(self):
        ref=b.export(self.path,self.bundle)
        self.advance()
        (self.source/c.WITNESS).unlink()
        plan=r.review(self.path,SELECTOR)
        with self.assertRaises(ValueError):
            r.recover_missing_copy(self.path,SELECTOR,"witness",plan["review_digest"],
                    reference_bundle=self.bundle,reference_sha256=ref["bundle_sha256"])
        partial=self.backup/"cohort-review-partial.json"
        receipt=b.export(self.path,partial)
        with self.assertRaises(ValueError):
            r.recover_missing_copy(self.path,SELECTOR,"witness",plan["review_digest"],
                    reference_bundle=partial,reference_sha256=receipt["bundle_sha256"])
        self.assertFalse((self.source/c.WITNESS).exists())

    def test_missing_copy_repair_requires_exact_survivor_bytes_and_review_digest(self):
        ref=b.export(self.path,self.bundle)
        (self.source/c.ORIGIN).unlink()
        plan=r.review(self.path,SELECTOR)
        with self.assertRaises(ValueError):
            r.recover_missing_copy(self.path,SELECTOR,"origin","0"*64,
                    reference_bundle=self.bundle,reference_sha256=ref["bundle_sha256"])
        self.path.write_bytes(self.path.read_bytes()+b" ")
        plan=r.review(self.path,SELECTOR)
        with self.assertRaises(ValueError):
            r.recover_missing_copy(self.path,SELECTOR,"origin",plan["review_digest"],
                    reference_bundle=self.bundle,reference_sha256=ref["bundle_sha256"])
        self.assertFalse((self.source/c.ORIGIN).exists())
