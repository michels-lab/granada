"""Durable cohort fixture: no actual Orca or owner process invocation."""
import copy
from datetime import datetime, timezone, timedelta
import json
import os
import tempfile
import unittest
from pathlib import Path

from granada_engine import process_cohort as c
from granada_engine.supervisor import LAB
from granada_engine.store import try_file_lock

STAMP=datetime(2026,12,9,12,tzinfo=timezone.utc)
SELECTOR={"runtime_id":"fixture-runtime","dispatch_id":"fixture-dispatch","root_pid":101,"root_created":1000}


class Reader:
    def __init__(self, rows, times):
        self.rows, self.times=rows,times
    def parents(self):
        return dict(self.rows)
    def identity(self,pid):
        return self.times.get(pid)


class CohortTests(unittest.TestCase):
    def test_private_read_refuses_hardlink_and_new_publication_is_independent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            path, alias = root / "private.json", root / "alias.json"
            c._publish_bytes_new(path, b'{"v":1}')
            self.assertEqual(path.stat().st_nlink, 1)
            os.link(path, alias)
            with self.assertRaises(c.SupervisorError):
                c._raw(path, 100)
            self.assertEqual(path.read_bytes(), alias.read_bytes())


    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.path=self.root/c.NAME
    def sample(self,reader,**kwargs):
        operation=c.sample if self.path.exists() else c.initialize
        return operation(SELECTOR,self.path,reader=reader,hostname=LAB,
                         now=kwargs.pop("now",STAMP),**kwargs)
    def test_descendant_survives_root_disappearance_and_restart(self):
        first=self.sample(Reader({101:1,102:101,103:102,404:1},
                                 {101:1000,102:1001,103:1002,404:1003}))
        self.assertEqual(first["known_members"],3)
        self.assertEqual(first["observed_count"],3)
        second=self.sample(Reader({102:101,103:102,104:103},{102:1001,103:1002,104:1004}),
                           now=STAMP+timedelta(seconds=1))
        self.assertEqual(second["known_members"],4)
        self.assertEqual(second["observed_count"],3)
        self.assertEqual(second["missing_count"],1)
        self.assertFalse(second["exit_confirmed"])
        third=self.sample(Reader({},{}),now=STAMP+timedelta(seconds=2))
        self.assertEqual(third["status"],"known_members_not_observed")
        self.assertFalse(third["complete_process_tree_verified"])
        self.assertFalse(third["retry_allowed"])
    def test_reused_pid_not_adopted_and_ambiguity_stays_held(self):
        self.sample(Reader({101:1},{101:1000}))
        second=self.sample(Reader({101:1,102:101},{101:9000,102:9001}))
        self.assertEqual(second["known_members"],1)
        self.assertEqual(second["reused_count"],1)
        self.assertEqual(second["ambiguous_count"],1)
        self.assertEqual(second["status"],"process_review_required")
        self.assertTrue(self.sample(Reader({},{}))["historical_uncertainty"])
    def test_unreadable_or_inverted_child_chronology_is_not_exit(self):
        self.sample(Reader({101:1,102:101},{101:1000,102:999}))
        first=c.projection(c.read(self.path))
        self.assertEqual(first["ambiguous_count"],1)
        second=self.sample(Reader({101:1},{101:None}))
        self.assertEqual(second["unreadable_count"],1)
        self.assertFalse(second["exit_confirmed"])
    def test_two_snapshots_disagree_and_preserve_discovered_identity(self):
        class Changing(Reader):
            def parents(self):
                value=super().parents()
                self.rows.pop(102,None)
                return value
        report=self.sample(Changing({101:1,102:101},{101:1000,102:1001}))
        self.assertEqual(report["known_members"],2)
        self.assertEqual(report["unreadable_count"],1)
        self.assertEqual(report["status"],"process_review_required")
    def test_selector_mismatch_clock_rollback_and_lock_do_not_overwrite(self):
        self.sample(Reader({101:1},{101:1000}))
        prior=self.path.read_bytes()
        with self.assertRaises(ValueError):
            c.sample({**SELECTOR,"root_created":1001},self.path,reader=Reader({},{}),hostname=LAB)
        with self.assertRaises(ValueError):
            self.sample(Reader({},{}),now=STAMP-timedelta(seconds=1))
        with try_file_lock(self.root/c.GUARD):
            with self.assertRaises(RuntimeError):
                self.sample(Reader({},{}))
        self.assertEqual(self.path.read_bytes(),prior)
    def test_prepare_selector_private_noclobber_and_unverified_association(self):
        path=self.root/"selector.json"
        native={k:SELECTOR[k] for k in ("runtime_id","dispatch_id")}
        reader=Reader({101:1},{101:1000})
        result=c.prepare_selector(native,101,path,reader=reader,hostname=LAB)
        self.assertEqual(c.read_selector(path),SELECTOR)
        self.assertFalse(result["operator_association_verified"])
        prior=path.read_bytes()
        with self.assertRaises(FileExistsError):
            c.prepare_selector(native,101,path,reader=reader,hostname=LAB)
        self.assertEqual(path.read_bytes(),prior)
    def test_append_only_identity_and_sample_validation(self):
        self.sample(Reader({101:1},{101:1000}))
        old=c.read(self.path)
        self.sample(Reader({101:1,102:101},{101:1000,102:1001}))
        new=c.read(self.path)
        c.guard_continuity(old,new)
        with self.assertRaises(ValueError):
            c.guard_continuity(new,old)
        broken=copy.deepcopy(new)
        broken["history"][-1]["observed"].clear()
        with self.assertRaises(ValueError):
            c.validate(broken)
        serialized=self.path.read_text(encoding="utf-8")
        self.assertNotIn(SELECTOR["dispatch_id"],serialized)
        self.assertNotIn("root_pid",serialized)
    def test_missing_initial_root_never_confirms_exit_or_baseline(self):
        report=self.sample(Reader({},{}))
        self.assertEqual(report["status"],"process_review_required")
        self.assertFalse(report["root_identity_observed"])
        self.assertFalse(report["exit_confirmed"])

    def test_lower_pid_child_already_known_is_not_false_cycle(self):
        reader=Reader({101:1,99:101},{101:1000,99:1001})
        self.sample(reader)
        second=self.sample(reader)
        self.assertEqual(second["ambiguous_count"],0)
        self.assertEqual(second["status"],"known_members_observed")

    def test_initial_missing_root_cannot_be_retroactively_certified(self):
        self.sample(Reader({},{}))
        second=self.sample(Reader({101:1},{101:1000}))
        self.assertTrue(second["root_identity_observed"])
        self.assertFalse(second["baseline_observed"])
        self.assertTrue(second["historical_uncertainty"])

    def test_cli_status_real_process_without_native_probe(self):
        import subprocess
        import sys
        self.sample(Reader({101:1},{101:1000}))
        script=Path(__file__).resolve().parent/"granada.py"
        p=subprocess.run([sys.executable,"-I","-B",str(script),"supervisor-process-cohort",
                          "status","--journal",str(self.path)],capture_output=True,
                         encoding="utf-8",timeout=30)
        self.assertEqual(p.returncode,2,p.stderr)
        report=json.loads(p.stdout)
        self.assertEqual(report["known_members"],1)
        self.assertFalse(report["exit_confirmed"])

    def test_snapshot_failure_is_recorded_as_unknown_without_erasing_identity(self):
        self.sample(Reader({101:1},{101:1000}))
        class Unavailable(Reader):
            def parents(self):
                raise OSError("fixture access unavailable")
        result=self.sample(Unavailable({},{}))
        self.assertEqual(result["known_members"],1)
        self.assertEqual(result["unreadable_count"],1)
        self.assertTrue(result["historical_uncertainty"])
        self.assertEqual(result["samples"],2)

    def test_native_windows_cohort_disposable_child_identity_and_absence(self):
        import os
        import subprocess
        import sys
        from granada_engine import quiet_process, windows_processes
        if os.name!="nt":
            self.skipTest("Windows native identity required")
        reader=windows_processes.WindowsProcesses()
        with quiet_process.Popen([sys.executable,"-I","-B","-c","import sys; sys.stdin.read()"],
                                 stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as child:
            try:
                selector={**SELECTOR,"root_pid":child.pid,"root_created":reader.identity(child.pid)}
                first=c.initialize(selector,self.path,reader=reader,hostname=LAB,now=STAMP)
                # Windows Python launchers may themselves start a child. Verify the
                # actual root identity, not an assumed cardinality of the cohort.
                initial=c.read(self.path,selector)
                root=initial["members"][0]["identity_digest"]
                self.assertIn(root,initial["history"][0]["observed"])
                self.assertGreaterEqual(first["observed_count"],1)
                self.assertFalse(first["exit_confirmed"])
            finally:
                child.stdin.close()
                child.wait(timeout=15)
        second=c.sample(selector,self.path,reader=reader,hostname=LAB,now=STAMP+timedelta(seconds=1))
        final=c.read(self.path,selector)
        self.assertNotIn(root,final["history"][-1]["observed"])
        self.assertGreaterEqual(second["known_members"],first["known_members"])
        self.assertFalse(second["exit_confirmed"])
        self.assertFalse(second["complete_process_tree_verified"])
        self.assertFalse(second["retry_allowed"])

    def test_missing_primary_does_not_silently_restart_even_if_initialize_requested(self):
        self.sample(Reader({101:1,102:101},{101:1000,102:1001}))
        origin=self.root/c.ORIGIN
        retained=origin.read_bytes()
        self.path.unlink()
        self.assertEqual(c.status(self.path)["status"],"primary_missing_review")
        for operation in (c.sample,c.initialize):
            with self.assertRaises(ValueError):
                operation(SELECTOR,self.path,reader=Reader({101:1},{101:1000}),hostname=LAB,now=STAMP)
        self.assertFalse(self.path.exists())
        self.assertEqual(origin.read_bytes(),retained)

    def test_lost_origin_and_tampered_initial_sample_never_reanchor(self):
        self.sample(Reader({101:1},{101:1000}))
        origin=self.root/c.ORIGIN
        original=origin.read_bytes()
        before=self.path.read_bytes()
        origin.unlink()
        self.assertEqual(c.status(self.path)["status"],"origin_missing_review")
        with self.assertRaises(ValueError):
            c.sample(SELECTOR,self.path,reader=Reader({},{}),hostname=LAB,now=STAMP)
        self.assertEqual(self.path.read_bytes(),before)
        origin.write_bytes(original)
        doc=c.read(self.path)
        doc["history"][0]["at"]="2026-12-09T11:59:00+00:00"
        self.path.write_text(json.dumps(doc),encoding="utf-8")
        with self.assertRaises(ValueError):
            c.read(self.path)


    def test_oversized_initial_cohort_never_publishes_partial_origin(self):
        from unittest.mock import patch
        with patch.object(c,"MAX_BYTES",1):
            with self.assertRaises(ValueError):
                c.initialize(SELECTOR,self.path,reader=Reader({101:1},{101:1000}),hostname=LAB,now=STAMP)
        for name in (c.NAME,c.ORIGIN,c.WITNESS):
            self.assertFalse((self.root/name).exists())

    def test_interrupted_initial_publication_retains_origin_and_requires_review(self):
        from unittest.mock import patch
        original=c._publish_new
        def stop(path,doc):
            if path.name==c.NAME:
                raise OSError("fixture interrupted after origin")
            return original(path,doc)
        with patch.object(c,"_publish_new",side_effect=stop):
            with self.assertRaises(OSError):
                c.initialize(SELECTOR,self.path,reader=Reader({101:1},{101:1000}),hostname=LAB,now=STAMP)
        self.assertTrue((self.root/c.ORIGIN).exists())
        self.assertFalse(self.path.exists())
        self.assertEqual(c.status(self.path)["status"],"primary_missing_review")
        with self.assertRaises(ValueError):
            c.initialize(SELECTOR,self.path,reader=Reader({},{}),hostname=LAB,now=STAMP)

    def test_sample_without_any_evidence_is_not_an_initialization_command(self):
        with self.assertRaises(ValueError):
            c.sample(SELECTOR,self.path,reader=Reader({},{}),hostname=LAB,now=STAMP)
        self.assertFalse(self.path.exists())
        self.assertFalse((self.root/c.ORIGIN).exists())

    def test_latest_witness_detects_primary_rollback_before_any_checkpoint(self):
        self.sample(Reader({101:1},{101:1000}))
        first=self.path.read_bytes()
        self.sample(Reader({101:1,102:101},{101:1000,102:1001}))
        witness=self.root/c.WITNESS
        newer=witness.read_bytes()
        self.path.write_bytes(first)
        self.assertEqual(c.status(self.path)["status"],"witness_ahead_review")
        with self.assertRaises(ValueError):
            self.sample(Reader({},{}))
        self.assertEqual(witness.read_bytes(),newer)
        self.assertEqual(self.path.read_bytes(),first)

    def test_missing_witness_holds_legacy_primary_without_adoption(self):
        self.sample(Reader({101:1},{101:1000}))
        (self.root/c.WITNESS).unlink()
        self.assertEqual(c.status(self.path)["status"],"witness_missing_review")
        with self.assertRaises(ValueError):
            self.sample(Reader({},{}))
        self.assertFalse((self.root/c.WITNESS).exists())


    def test_cohort_reformatted_preimage_is_not_adopted_during_sampling(self):
        from unittest.mock import patch
        self.sample(Reader({101:1},{101:1000}))
        real=c._sample
        for name in (c.NAME,c.ORIGIN,c.WITNESS):
            target=self.root/name
            original=target.read_bytes()
            before={n:(self.root/n).read_bytes() for n in (c.NAME,c.ORIGIN,c.WITNESS)}
            def changed(*args,**kwargs):
                result=real(*args,**kwargs)
                target.write_bytes(original+b" ")
                return result
            with patch.object(c,"_sample",side_effect=changed):
                with self.assertRaises(ValueError):
                    self.sample(Reader({101:1,102:101},{101:1000,102:1001}))
            self.assertEqual({n:(self.root/n).read_bytes() for n in before},
                             {**before,name:original+b" "})
            target.write_bytes(original)

    def test_cohort_same_byte_replacement_of_each_member_is_not_adopted(self):
        from unittest.mock import patch
        self.sample(Reader({101:1},{101:1000}))
        real=c._sample
        for name in (c.NAME,c.ORIGIN,c.WITNESS):
            with self.subTest(name=name):
                target=self.root/name
                original=target.read_bytes()
                def changed(*args,**kwargs):
                    result=real(*args,**kwargs)
                    other=self.root/"replacement.tmp"
                    other.write_bytes(original)
                    other.replace(target)
                    return result
                with patch.object(c,"_sample",side_effect=changed):
                    with self.assertRaises(ValueError):
                        self.sample(Reader({101:1,102:101},{101:1000,102:1001}))
                self.assertEqual(target.read_bytes(),original)
                self.assertEqual(len(c.read(self.path)["history"]),1)

    def test_same_byte_primary_swap_after_witness_keeps_interrupted_generation(self):
        from unittest.mock import patch
        self.sample(Reader({101:1},{101:1000}))
        original=c.save_json
        before=self.path.read_bytes()
        def changed(path,doc,**kwargs):
            published=original(path,doc,**kwargs)
            if path.name==c.WITNESS:
                other=self.root/"replacement.tmp"
                other.write_bytes(before)
                other.replace(self.path)
            return published
        with patch.object(c,"save_json",side_effect=changed):
            with self.assertRaises(ValueError):
                self.sample(Reader({101:1,102:101},{101:1000,102:1001}))
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(c.status(self.path)["status"],"witness_ahead_review")

    def test_primary_change_after_witness_publication_is_preserved(self):
        from unittest.mock import patch
        self.sample(Reader({101:1},{101:1000}))
        real=c.save_json
        old=self.path.read_bytes()
        origin=(self.root/c.ORIGIN).read_bytes()
        def changed(path,doc,**kwargs):
            published=real(path,doc,**kwargs)
            if path.name==c.WITNESS:
                self.path.write_bytes(old+b" ")
            return published
        with patch.object(c,"save_json",side_effect=changed):
            with self.assertRaises(ValueError):
                self.sample(Reader({101:1,102:101},{101:1000,102:1001}))
        self.assertEqual(self.path.read_bytes(),old+b" ")
        self.assertEqual((self.root/c.ORIGIN).read_bytes(),origin)
        self.assertEqual(c.status(self.path)["status"],"witness_ahead_review")

    def test_interrupted_append_preserves_newer_witness_and_blocks_sampling(self):
        from unittest.mock import patch
        self.sample(Reader({101:1},{101:1000}))
        original=c.save_json
        def stop(path,doc,**kwargs):
            if path==self.path:
                raise OSError("fixture interrupted after witness publication")
            return original(path,doc,**kwargs)
        before=self.path.read_bytes()
        with patch.object(c,"save_json",side_effect=stop):
            with self.assertRaises(OSError):
                self.sample(Reader({101:1,102:101},{101:1000,102:1001}))
        self.assertEqual(c.status(self.path)["status"],"witness_ahead_review")
        self.assertEqual(before,self.path.read_bytes())
        with self.assertRaises(ValueError):
            c.read(self.path)

    def test_recovery_cannot_adopt_equal_byte_witness_substitution(self):
        from unittest.mock import patch
        from granada_engine import cohort_recovery as r
        self.sample(Reader({101:1},{101:1000}))
        self.path.unlink()
        plan=r.review(self.path,SELECTOR)
        witness=self.root/c.WITNESS
        original=witness.read_bytes()
        real=r._plan
        def replace(*args,**kwargs):
            result=real(*args,**kwargs)
            other=self.root/"replacement.tmp"
            other.write_bytes(original)
            other.replace(witness)
            return result
        with patch.object(r,"_plan",side_effect=replace):
            with self.assertRaises(ValueError):
                r.recover(self.path,SELECTOR,plan["review_digest"])
        self.assertFalse(self.path.exists())
        self.assertEqual(witness.read_bytes(),original)

    def test_recovery_missing_primary_preserves_exact_witness_and_all_samples(self):
        from granada_engine import cohort_recovery as r
        self.sample(Reader({101:1},{101:1000}))
        self.sample(Reader({101:1,102:101},{101:1000,102:1001}))
        expected=c.read(self.path)
        origin=(self.root/c.ORIGIN).read_bytes()
        witness=(self.root/c.WITNESS).read_bytes()
        self.path.unlink()
        plan=r.review(self.path,SELECTOR)
        self.assertTrue(plan["repair_primary_eligible"])
        self.assertFalse(self.path.exists())
        result=r.recover(self.path,SELECTOR,plan["review_digest"])
        self.assertEqual(c.read(self.path),expected)
        self.assertEqual((self.root/c.ORIGIN).read_bytes(),origin)
        self.assertEqual((self.root/c.WITNESS).read_bytes(),witness)
        self.assertFalse(result["retry_allowed"])
        self.assertFalse(result["exit_confirmed"])
        with self.assertRaises(ValueError):
            r.recover(self.path,SELECTOR,plan["review_digest"])

    def test_recovery_lagging_primary_requires_exact_review_digest_and_prefix(self):
        from granada_engine import cohort_recovery as r
        self.sample(Reader({101:1},{101:1000}))
        old=self.path.read_bytes()
        self.sample(Reader({101:1,102:101},{101:1000,102:1001}))
        expected=c.read(self.path)
        self.path.write_bytes(old)
        plan=r.review(self.path,SELECTOR)
        self.assertTrue(plan["repair_primary_eligible"])
        with self.assertRaises(ValueError):
            r.recover(self.path,SELECTOR,"0"*64)
        self.assertEqual(self.path.read_bytes(),old)
        result=r.recover(self.path,SELECTOR,plan["review_digest"])
        self.assertTrue(result["prior_primary_present"])
        self.assertEqual(c.read(self.path),expected)

    def test_recovery_never_selects_between_divergent_histories(self):
        from granada_engine import cohort_recovery as r
        self.sample(Reader({101:1},{101:1000}))
        self.sample(Reader({101:1},{101:1000}))
        doc=c.read(self.path)
        doc["history"][-1]["at"]=(STAMP+timedelta(seconds=1)).isoformat()
        self.path.write_text(json.dumps(doc),encoding="utf-8")
        before=self.path.read_bytes()
        plan=r.review(self.path,SELECTOR)
        self.assertEqual(plan["status"],"copies_divergent_review")
        self.assertFalse(plan["repair_primary_eligible"])
        with self.assertRaises(ValueError):
            r.recover(self.path,SELECTOR,plan["review_digest"])
        self.assertEqual(self.path.read_bytes(),before)

    def test_recovery_stale_digest_and_wrong_selector_hold(self):
        from granada_engine import cohort_recovery as r
        self.sample(Reader({101:1},{101:1000}))
        self.path.unlink()
        plan=r.review(self.path,SELECTOR)
        with self.assertRaises(ValueError):
            r.recover(self.path,{**SELECTOR,"dispatch_id":"different"},plan["review_digest"])
        witness=self.root/c.WITNESS
        witness.write_bytes(witness.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            r.recover(self.path,SELECTOR,plan["review_digest"])
        self.assertFalse(self.path.exists())

    def test_recovery_writer_guard_and_review_quarantine(self):
        from granada_engine import cohort_recovery as r
        self.sample(Reader({101:1},{101:1000}))
        self.path.unlink()
        plan=r.review(self.path,SELECTOR)
        with try_file_lock(self.root/c.GUARD):
            with self.assertRaises(RuntimeError):
                r.recover(self.path,SELECTOR,plan["review_digest"])
        (self.root/".granada-recovery-review.json").write_text("{}",encoding="utf-8")
        with self.assertRaises(ValueError):
            r.recover(self.path,SELECTOR,plan["review_digest"])
        self.assertFalse(self.path.exists())
