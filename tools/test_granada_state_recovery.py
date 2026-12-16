"""Durable recovery generation tests; no provider, host or production runtime."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from granada_engine import cli, config, ledger, queue, state_recovery as recovery
from granada_engine.store import save_json


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        self.state = self.base / "private-state"
        self.state.mkdir()
        self.vault = self.base / "vault"
        self.vault.mkdir(mode=0o700)
        self.config = config.default_config()
        self.config.update(state_dir=str(self.state), recovery_vault=str(self.vault),
                           recovery_profile_id="a" * 32,
                           worktree_root=str(self.base / "worktrees"))
        self.add_task("one")

    def add_task(self, ident):
        doc = ledger.load(self.root, self.config)
        ledger.add_task(doc, task_id=ident, title="task " + ident,
                        repository="fixture/app", brief="offline test")
        ledger.save(self.root, self.config, doc)

    def checkpoint(self):
        return recovery.checkpoint(self.root, self.config)["generation"]

    def test_rotation_decodes_each_generation_once_and_retains_every_identity(self):
        for ident in ("two", "three", "four"):
            self.checkpoint()
            self.add_task(ident)
        with patch.object(recovery, "_decode_bytes", wraps=recovery._decode_bytes) as decode:
            self.checkpoint()
        names = [call.args[1] for call in decode.call_args_list]
        self.assertEqual(len(names), 4)
        self.assertEqual(len(set(names)), 4)

    def test_same_byte_swap_of_new_generation_blocks_pruning(self):
        previous = []
        for ident in ("two", "three", "four"):
            previous.append(self.checkpoint())
            self.add_task(ident)
        publish = recovery._write_generation
        def replace(directory, name, *args):
            result = publish(directory, name, *args)
            temp = directory / "swap.tmp"
            temp.write_bytes((directory / name).read_bytes())
            temp.replace(directory / name)
            return result
        with patch.object(recovery, "_write_generation", side_effect=replace):
            with self.assertRaisesRegex(ValueError, "generation chain changed"):
                self.checkpoint()
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))), 4)
        self.assertTrue(all((self.vault / name).exists() for name in previous))

    def test_equal_byte_destination_replacement_prevents_export_receipt(self):
        generation = self.checkpoint()
        dest = self.base / "copy"
        dest.mkdir(mode=0o700)
        publish = recovery._publish
        def replace(directory, name, *args):
            result = publish(directory, name, *args)
            temp = directory / "swap.tmp"
            temp.write_bytes((directory / name).read_bytes())
            temp.replace(directory / name)
            return result
        with patch.object(recovery, "_publish", side_effect=replace):
            with self.assertRaisesRegex(ValueError, "archive changed"):
                recovery.export_generation(self.root, self.config, generation, dest)
        self.assertEqual((dest / generation).read_bytes(), (self.vault / generation).read_bytes())

    def test_cache_cleanup_roundtrip_and_nonactivating_restore(self):
        cache = self.base / "cache"
        cache.mkdir()
        (cache / "throwaway").write_text("derived")
        first = self.checkpoint()
        self.add_task("two")
        second = self.checkpoint()
        self.assertNotEqual(first, second)
        (cache / "throwaway").unlink()
        cache.rmdir()
        self.assertEqual(len(ledger.load(self.root, self.config)["tasks"]), 2)
        dest = self.base / "restore"
        out = recovery.restore_review(self.root, self.config, second, dest)
        self.assertEqual(out["status"], "review_ready")
        self.assertFalse(out["dispatch_allowed"])
        self.assertEqual((dest / "data" / "ledger.json").read_bytes(),
                         (self.state / "ledger.json").read_bytes())
        with self.assertRaises(config.ConfigError):
            ledger.load(self.root, {**self.config, "state_dir": str(dest / "data")})
        self.assertEqual(len(ledger.load(self.root, self.config)["tasks"]), 2)

    def package_pair(self):
        from granada_engine import runtime_journals as j, package_result_evidence as e
        from granada_engine import orca_request_watch as watch
        import hashlib
        doc={"schema":1,"salt":"a"*64,"selector_digest":"b"*64,"dispatch_digest":"c"*64,
             "custody_digest":"d"*64,"ticks":1,"quarantined":False,"completed_seen":True,
             "exit_seen":True,"history":[{"tick":1,"at":"2026-12-10T12:00:00+00:00",
                 "state":"completed","liveness":"exit_reported_not_authorized","binding":True,
                 "status":"exit_review_required"}]}
        watch.validate(doc)
        save_json(self.state/j.WATCH,doc)
        raw=(self.state/j.WATCH).read_bytes()
        proof={"envelope":"a"*64,"candidate":"b"*40,"scope":"c"*64,"master":"d"*40,
               "watch":hashlib.sha256(raw).hexdigest(),"process_inventory":None,
               "process_reference":None,"qa":None,"handoff":None}
        e.retain(self.state/j.RESULT,proof,recheck=lambda:None)
        return j,e,proof

    def test_package_result_survives_vault_checkpoint_and_review_restore(self):
        j,e,proof=self.package_pair()
        original=(self.state/j.RESULT).read_bytes()
        first=self.checkpoint()
        self.assertEqual(j.read_projection(self.root,self.config)["historical_package_result_count"],1)
        dest=self.base/"result-review"
        self.assertFalse(recovery.restore_review(self.root,self.config,first,dest)["activation_allowed"])
        self.assertEqual((dest/"data"/j.RESULT).read_bytes(),original)
        self.assertEqual((dest/"data"/j.WATCH).read_bytes(),(self.state/j.WATCH).read_bytes())
        (self.state/j.RESULT).unlink()
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/first).exists())

    def test_result_watch_mismatch_or_missing_refuses_first_checkpoint(self):
        j,e,proof=self.package_pair()
        original=(self.state/j.WATCH).read_bytes()
        (self.state/j.WATCH).write_bytes(original+b" ")
        with self.assertRaises(ValueError):
            self.checkpoint()
        (self.state/j.WATCH).unlink()
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertFalse(list(self.vault.glob("generation-*.json")))

    def test_result_immutable_even_when_replacement_structurally_valid(self):
        j,e,proof=self.package_pair()
        first=self.checkpoint()
        path=self.state/j.RESULT
        path.write_bytes(e._encoded(e._document({**proof,"candidate":"f"*40})))
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/first).exists())

    def test_result_hash_cannot_mask_nonterminal_watch_bytes(self):
        import hashlib
        j,e,proof=self.package_pair()
        from test_granada_runtime_recovery import watch_doc
        save_json(self.state/j.WATCH,watch_doc())
        raw=(self.state/j.WATCH).read_bytes()
        path=self.state/j.RESULT
        path.write_bytes(e._encoded(e._document({**proof,"watch":hashlib.sha256(raw).hexdigest()})))
        with self.assertRaisesRegex(ValueError,"terminal"):
            e.validate_bytes(path.read_bytes(),raw)
        with self.assertRaises(ValueError):
            self.checkpoint()

    def test_result_schema_never_allows_boolean_integer_or_dispatch(self):
        j,e,proof=self.package_pair()
        path=self.state/j.RESULT
        good=e._document(proof)
        for changed in ({**good,"schema":True},{**good,"dispatch_allowed":True},
                        {**good,"functional_qa_verified":0}):
            path.write_bytes(e._encoded(changed))
            with self.assertRaises(ValueError):
                self.checkpoint()

    def test_independent_result_review_survives_entire_primary_and_vault_loss(self):
        import hashlib
        import shutil
        j,e,proof=self.package_pair()
        digest=hashlib.sha256((self.state/j.RESULT).read_bytes()).hexdigest()
        name=self.checkpoint()
        directory=self.base/"export"
        directory.mkdir(mode=0o700)
        export=recovery.export_generation(self.root,self.config,name,directory)
        self.assertEqual(recovery.review_package_result(self.root,self.config,name,
            archive_sha256=export["archive_sha256"],result_sha256=digest)["historical_candidate_sha"],proof["candidate"])
        shutil.rmtree(self.state)
        shutil.rmtree(self.vault)
        report=recovery.review_package_result(self.root,self.config,archive=directory/name,
               archive_sha256=export["archive_sha256"],result_sha256=digest)
        self.assertEqual(report["status"],"historical_result_bytes_verified")
        self.assertEqual(report["historical_candidate_sha"],proof["candidate"])
        self.assertEqual(report["historical_watch_sha256"],proof["watch"])
        for key in ("functional_qa_verified","worker_exit_verified","activation_allowed",
                    "dispatch_allowed","result_authenticity_verified","live_authority_verified"):
            self.assertIs(report[key],False)
        self.assertFalse(self.state.exists())
        self.assertFalse(self.vault.exists())

    def test_result_review_requires_both_exact_digests(self):
        import hashlib
        j,e,proof=self.package_pair()
        digest=hashlib.sha256((self.state/j.RESULT).read_bytes()).hexdigest()
        name=self.checkpoint()
        archive_digest=hashlib.sha256((self.vault/name).read_bytes()).hexdigest()
        for changes in ({"archive_sha256":None},{"result_sha256":None},
                        {"archive_sha256":"f"*64},{"result_sha256":"f"*64}):
            opts={"archive_sha256":archive_digest,"result_sha256":digest,**changes}
            with self.assertRaises(ValueError):
                recovery.review_package_result(self.root,self.config,name,**opts)

    def package_job_pair(self):
        import hashlib
        from dataclasses import replace
        from unittest.mock import Mock
        from granada_engine import process_cohort as c, cohort_bundle as b, owned_job_review as job
        from granada_engine import cohort_recovery, windows_job as win
        from test_granada_process_cohort import Reader, SELECTOR, STAMP
        j,e,proof=self.package_pair()
        cohort_dir=self.base/"cohort-source"
        cohort_dir.mkdir(mode=0o700)
        independent=self.base/"independent-job"
        independent.mkdir(mode=0o700)
        journal=cohort_dir/c.NAME
        ref=independent/"cohort-review-package.json"
        attachment=independent/"owned-job-review-package.json"
        from granada_engine.supervisor import LAB
        c.initialize(SELECTOR,journal,hostname=LAB,reader=Reader({101:1},{101:1000}),now=STAMP)
        c.sample(SELECTOR,journal,hostname=LAB,reader=Reader({},{}),now=STAMP)
        ref_sha=b.export(journal,ref)["bundle_sha256"]
        initial=win.Sample(101,1000,False,True,win.KILL_ON_CLOSE,1,1,0,0,(101,))
        final=replace(initial,root_signaled=True,active=0,root_exit_time=1200,member_pids=())
        witness=win.Witness(Mock(read=Mock(side_effect=[initial,*([final]*4)])))
        review=job.export(journal,ref,ref_sha,SELECTOR,witness,attachment)
        marker=job._seal_path(attachment)
        proof.update(process_inventory=cohort_recovery.digest(cohort_recovery.snapshot(journal)[0]),
                     process_reference=ref_sha,owned_job_review=review["review_sha256"],
                     owned_job_marker=hashlib.sha256(marker.read_bytes()).hexdigest())
        result=self.state/j.RESULT
        result.write_bytes(e._encoded(e._document(proof)))
        return proof,result,attachment,ref,marker,cohort_dir

    def test_archived_owned_job_attachment_verified_after_complete_source_loss(self):
        import hashlib
        import shutil
        proof,result,attachment,ref,marker,cohort_dir=self.package_job_pair()
        digest=hashlib.sha256(result.read_bytes()).hexdigest()
        name=self.checkpoint()
        directory=self.base/"export"
        directory.mkdir(mode=0o700)
        export=recovery.export_generation(self.root,self.config,name,directory)
        shutil.rmtree(self.state)
        shutil.rmtree(self.vault)
        shutil.rmtree(cohort_dir)
        opts=dict(archive=directory/name,archive_sha256=export["archive_sha256"],result_sha256=digest)
        report=recovery.review_package_result(self.root,self.config,**opts)
        self.assertTrue(report["historical_owned_job_attachment_present"])
        self.assertFalse(report["historical_owned_job_attachment_bytes_verified"])
        report=recovery.review_package_result(self.root,self.config,job_review=attachment,job_reference=ref,**opts)
        self.assertTrue(report["historical_owned_job_attachment_bytes_verified"])
        for key in ("current_owned_job_attachment_revalidated","worker_exit_verified","provider_root_verified",
                    "complete_process_tree_verified","dispatch_allowed","release_allowed"):
            self.assertFalse(report[key])
        self.assertEqual(report["historical_owned_job_review_sha256"],proof["owned_job_review"])
        self.assertFalse(self.state.exists())
        self.assertFalse(self.vault.exists())

    def test_archived_job_attachment_marker_and_exact_inventory_mismatch_hold(self):
        import hashlib
        proof,result,attachment,ref,marker,_=self.package_job_pair()
        name=self.checkpoint()
        digest=hashlib.sha256(result.read_bytes()).hexdigest()
        opts=dict(archive_sha256=hashlib.sha256((self.vault/name).read_bytes()).hexdigest(),
                  result_sha256=digest,job_review=attachment,job_reference=ref)
        raw=marker.read_bytes()
        marker.write_bytes(raw+b" ")
        with self.assertRaisesRegex(ValueError,"differs from committed"):
            recovery.review_package_result(self.root,self.config,name,**opts)
        marker.write_bytes(raw)
        from granada_engine import package_result_evidence as e
        with self.assertRaisesRegex(ValueError,"differs from committed"):
            e.review_owned_job_attachment({**proof,"process_inventory":"f"*64},attachment,ref)
        marker.unlink()
        with self.assertRaises((ValueError,OSError)):
            recovery.review_package_result(self.root,self.config,name,**opts)
        self.assertFalse(marker.exists())

    def test_archived_job_attachment_requires_both_inputs_and_schema_commitment(self):
        import hashlib
        proof,result,attachment,ref,marker,_=self.package_job_pair()
        name=self.checkpoint()
        opts=dict(archive_sha256=hashlib.sha256((self.vault/name).read_bytes()).hexdigest(),
                  result_sha256=hashlib.sha256(result.read_bytes()).hexdigest())
        with self.assertRaisesRegex(ValueError,"complete independent"):
            recovery.review_package_result(self.root,self.config,name,job_review=attachment,**opts)
        from granada_engine import package_result_evidence as e
        old={k:v for k,v in proof.items() if k not in e.JOB_KEYS}
        with self.assertRaisesRegex(ValueError,"no committed"):
            e.review_owned_job_attachment(old,attachment,ref)
        for changed in ({**old,"owned_job_review":"a"*64},
                        {**proof,"owned_job_marker":None},
                        {**proof,"process_inventory":None,"process_reference":None}):
            with self.assertRaises(ValueError):
                e.commitment_digest(changed)

    def test_missing_primary_is_not_empty_and_restore_preserves_newer(self):
        first = self.checkpoint()
        self.add_task("newer")
        before = (self.state / "ledger.json").read_bytes()
        out = recovery.preview(self.root, self.config, first)
        self.assertEqual(out["primary"]["changed"], 1)
        recovery.restore_review(self.root, self.config, first, self.base / "old-review")
        self.assertEqual((self.state / "ledger.json").read_bytes(), before)
        (self.state / "ledger.json").unlink()
        with self.assertRaises(config.ConfigError):
            ledger.load(self.root, self.config)
        self.assertEqual(recovery.preview(self.root, self.config, first)["primary"]["missing"], 1)
        self.assertTrue((self.vault / first).exists())

    def test_live_gate_rejects_corrupt_older_generation_even_with_valid_latest(self):
        first=self.checkpoint()
        self.add_task("two")
        second=self.checkpoint()
        primary=(self.state/"ledger.json").read_bytes()
        (self.vault/first).write_bytes(b"invalid older generation")
        with self.assertRaises(config.ConfigError):
            ledger.load(self.root,self.config)
        self.assertEqual((self.state/"ledger.json").read_bytes(),primary)
        self.assertTrue((self.vault/second).exists())
        from granada_engine import runtime_journals
        self.assertIsNone(runtime_journals.read_projection(self.root,self.config)["journal_count"])

    def test_live_gate_rejects_equal_byte_primary_replacement_during_continuity(self):
        self.checkpoint()
        target=self.state/"ledger.json"
        raw=target.read_bytes()
        real=recovery._guard_continuity
        def changed(*args):
            real(*args)
            replacement=self.state/"replacement.tmp"
            replacement.write_bytes(raw)
            replacement.replace(target)
        with patch.object(recovery,"_guard_continuity",side_effect=changed):
            with self.assertRaises(ValueError):
                ledger.load(self.root,self.config)
        self.assertEqual(target.read_bytes(),raw)

    def test_corrupt_primary_or_interrupted_write_preserves_last_good(self):
        first = self.checkpoint()
        good = (self.vault / first).read_bytes()
        target = self.state / "ledger.json"
        target.write_bytes(b'{"broken":')
        with self.assertRaises(ValueError):
            recovery.checkpoint(self.root, self.config)
        self.assertEqual(target.read_bytes(), b'{"broken":')
        self.assertEqual((self.vault / first).read_bytes(), good)
        self.assertEqual(recovery.preview(self.root, self.config, first)["primary"]["unreadable"], 1)

    def test_retention_is_bounded_and_failed_publication_preserves_generations(self):
        first = self.checkpoint()
        self.add_task("two")
        second = self.checkpoint()
        self.add_task("three")
        third = self.checkpoint()
        self.add_task("four")
        with patch.object(recovery.os, "link", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.checkpoint()
        self.assertEqual(set(p.name for p in self.vault.glob("generation-*.json")),
                         {first, second, third})
        fourth = self.checkpoint()
        self.assertEqual(set(p.name for p in self.vault.glob("generation-*.json")),
                         {second, third, fourth})

    def test_retention_refuses_replaced_oldest_after_final_bookend(self):
        first=self.checkpoint()
        for ident in ("two","three"):
            self.add_task(ident)
            self.checkpoint()
        self.add_task("four")
        target=self.vault/first
        raw=target.read_bytes()
        real=recovery._final_checkpoint_bookend
        def changed(*args,**kwargs):
            real(*args,**kwargs)
            replacement=self.vault/"replacement.tmp"
            replacement.write_bytes(raw)
            replacement.replace(target)
        with patch.object(recovery,"_final_checkpoint_bookend",side_effect=changed):
            with self.assertRaisesRegex(ValueError,"generation chain changed"):
                self.checkpoint()
        self.assertEqual(target.read_bytes(),raw)
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),4)

    def test_retention_reconciliation_refuses_replaced_oldest(self):
        first=self.checkpoint()
        for ident in ("two","three"):
            self.add_task(ident)
            self.checkpoint()
        self.add_task("four")
        with patch.object(recovery,"_retire_oldest",side_effect=OSError("interrupted rotation")):
            with self.assertRaises(OSError):
                self.checkpoint()
        target=self.vault/first
        raw=target.read_bytes()
        real=recovery._final_checkpoint_bookend
        def changed(*args,**kwargs):
            real(*args,**kwargs)
            replacement=self.vault/"replacement.tmp"
            replacement.write_bytes(raw)
            replacement.replace(target)
        with patch.object(recovery,"_final_checkpoint_bookend",side_effect=changed):
            with self.assertRaisesRegex(ValueError,"generation chain changed"):
                self.checkpoint()
        self.assertEqual(target.read_bytes(),raw)
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),4)
        self.assertEqual(recovery.checkpoint(self.root,self.config)["status"],"retention_reconciled")

    def test_primary_changes_after_publication_preserves_old_generations(self):
        first = self.checkpoint()
        self.add_task("two")
        second = self.checkpoint()
        self.add_task("three")
        third = self.checkpoint()
        self.add_task("four")
        source = self.state / "ledger.json"
        before = source.read_bytes()
        original = recovery._write_generation
        def late_change(*args, **kwargs):
            target = original(*args, **kwargs)
            source.write_bytes(before + b" ")
            return target
        with patch.object(recovery, "_write_generation", side_effect=late_change):
            with self.assertRaisesRegex(ValueError, "primary changed after checkpoint"):
                self.checkpoint()
        self.assertEqual(source.read_bytes(), before + b" ")
        names = {p.name for p in self.vault.glob("generation-*.json")}
        self.assertEqual(len(names), 4)
        self.assertTrue({first, second, third}.issubset(names))

    def test_equal_byte_primary_replacement_after_publication_prevents_rotation(self):
        first=self.checkpoint()
        self.add_task("two")
        second=self.checkpoint()
        self.add_task("three")
        third=self.checkpoint()
        self.add_task("four")
        source=self.state/"ledger.json"
        before=source.read_bytes()
        original=recovery._write_generation
        def late_change(*args,**kwargs):
            target=original(*args,**kwargs)
            replacement=self.state/"replacement.tmp"
            replacement.write_bytes(before)
            replacement.replace(source)
            return target
        with patch.object(recovery,"_write_generation",side_effect=late_change):
            with self.assertRaisesRegex(ValueError,"primary changed after checkpoint"):
                self.checkpoint()
        names={p.name for p in self.vault.glob("generation-*.json")}
        self.assertEqual(len(names),4)
        self.assertTrue({first,second,third}.issubset(names))
        self.assertEqual(source.read_bytes(),before)

    def test_aliased_primary_cannot_be_checkpointed(self):
        source = self.state / "ledger.json"
        alias = self.base / "ledger-alias.json"
        os.link(source, alias)
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertEqual(list(self.vault.glob("generation-*.json")), [])
        self.assertEqual(source.read_bytes(), alias.read_bytes())

    def test_aliased_archive_cannot_be_independent_or_rotated(self):
        first = self.checkpoint()
        source = self.vault / first
        alias = self.base / "archive-alias.json"
        os.link(source, alias)
        before = source.read_bytes()
        with self.assertRaises(ValueError):
            self.checkpoint()
        with self.assertRaises(ValueError):
            recovery.restore_review(self.root, self.config, first, self.base / "review")
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(alias.read_bytes(), before)
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),1)

    def test_export_rejects_aliased_source_before_publication(self):
        name = self.checkpoint()
        source = self.vault / name
        dest = self.base / "export"
        dest.mkdir(mode=0o700)
        os.link(source, self.base / "aliased-generation.json")
        with self.assertRaises(ValueError):
            recovery.export_generation(self.root, self.config, name, dest)
        self.assertFalse((dest / name).exists())

    def test_export_preserves_both_copies_when_source_changes_after_copy(self):
        name = self.checkpoint()
        source = self.vault / name
        dest = self.base / "export"
        dest.mkdir(mode=0o700)
        before = source.read_bytes()
        publish = recovery._publish
        def change(*args, **kwargs):
            target = publish(*args, **kwargs)
            source.write_bytes(before + b" ")
            return target
        with patch.object(recovery, "_publish", side_effect=change):
            with self.assertRaises(ValueError):
                recovery.export_generation(self.root, self.config, name, dest)
        self.assertEqual((dest / name).read_bytes(), before)
        self.assertEqual(source.read_bytes(), before + b" ")

    def test_export_withholds_receipt_if_source_replaced_by_equal_bytes(self):
        name=self.checkpoint()
        source=self.vault/name
        dest=self.base/"export"
        dest.mkdir(mode=0o700)
        before=source.read_bytes()
        publish=recovery._publish
        def change(*args,**kwargs):
            target=publish(*args,**kwargs)
            temp=self.vault/"replacement.tmp"
            temp.write_bytes(before)
            temp.replace(source)
            return target
        with patch.object(recovery,"_publish",side_effect=change):
            with self.assertRaisesRegex(ValueError,"archive changed"):
                recovery.export_generation(self.root,self.config,name,dest)
        self.assertEqual((dest/name).read_bytes(),before)
        self.assertEqual(source.read_bytes(),before)

    def test_restore_rejects_equal_byte_replacement_of_written_member(self):
        name = self.checkpoint()
        dest = self.base / "review"
        member = dest / "data" / "ledger.json"
        original = recovery._review_inventory
        def swap(*args, **kwargs):
            other = self.base / "replacement"
            if not other.exists():
                other.write_bytes(member.read_bytes())
                other.replace(member)
            return original(*args, **kwargs)
        with patch.object(recovery, "_review_inventory", side_effect=swap):
            with self.assertRaises(ValueError):
                recovery.restore_review(self.root, self.config, name, dest)
        self.assertEqual(json.loads((dest/recovery.REVIEW_MARKER).read_text())["status"],"incomplete")
        self.assertEqual(member.read_bytes(),(self.state/"ledger.json").read_bytes())

    def test_independent_review_holds_equal_byte_member_or_marker_swap(self):
        name = self.checkpoint()
        for relative in ("data/ledger.json", recovery.REVIEW_MARKER):
            with self.subTest(relative=relative):
                dest = self.base / ("review-marker" if relative == recovery.REVIEW_MARKER else "review-member")
                recovery.restore_review(self.root, self.config, name, dest)
                path = dest / relative
                before = path.read_bytes()
                original = recovery._verify_retained_archive
                swapped = []
                def replace(*args, **kwargs):
                    answer = original(*args, **kwargs)
                    if not swapped:
                        other = self.base / "replacement"
                        other.write_bytes(before)
                        other.replace(path)
                        swapped.append(True)
                    return answer
                with patch.object(recovery, "_verify_retained_archive", side_effect=replace):
                    result = recovery.verify_review(self.root, self.config, dest, generation=name)
                self.assertEqual(result["status"], "review_held")
                self.assertFalse(result["activation_allowed"])
                self.assertEqual(path.read_bytes(), before)

    def test_restore_equal_byte_source_replacement_preserves_incomplete_quarantine(self):
        name=self.checkpoint()
        source=self.vault/name
        dest=self.base/"review"
        before=source.read_bytes()
        raw=recovery._raw
        changed=[]
        def replace(path,limit):
            data=raw(path,limit)
            if path==dest/"data"/"ledger.json" and not changed:
                temp=self.vault/"replacement.tmp"
                temp.write_bytes(before)
                temp.replace(source)
                changed.append(True)
            return data
        with patch.object(recovery,"_raw",side_effect=replace):
            with self.assertRaisesRegex(ValueError,"archive changed"):
                recovery.restore_review(self.root,self.config,name,dest)
        self.assertEqual(json.loads((dest/recovery.REVIEW_MARKER).read_text())["status"],"incomplete")
        self.assertEqual(source.read_bytes(),before)

    def test_reference_equal_byte_replacement_during_publication_is_not_adopted(self):
        first=self.checkpoint()
        dest=self.base/"independent"
        dest.mkdir(mode=0o700)
        receipt=recovery.export_generation(self.root,self.config,first,dest)
        ref=dest/first
        before=ref.read_bytes()
        for ident in ("two","three"):
            self.add_task(ident)
            self.checkpoint()
        self.add_task("four")
        real=recovery._write_generation
        def competing(*args,**kwargs):
            result=real(*args,**kwargs)
            temp=dest/"replacement.tmp"
            temp.write_bytes(before)
            temp.replace(ref)
            return result
        with patch.object(recovery,"_write_generation",side_effect=competing):
            with self.assertRaisesRegex(ValueError,"independent reference changed"):
                recovery.checkpoint(self.root,self.config,reference_archive=ref,reference_sha256=receipt["archive_sha256"])
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),4)
        self.assertTrue((self.vault/first).exists())

    def test_recovery_read_rejects_different_retained_file(self):
        source = self.state / "ledger.json"
        other = self.base / "different-ledger.json"
        other.write_bytes(source.read_bytes())
        real_open = os.open
        def redirected(path, *args, **kwargs):
            return real_open(other if path == source else path, *args, **kwargs)
        with patch.object(os, "open", side_effect=redirected):
            with self.assertRaises(ValueError):
                recovery._raw(source, recovery.MAX_STATE_BYTES)

    def test_generation_staging_replacement_preserves_original_archive(self):
        first = self.checkpoint()
        source = self.vault / first
        before = source.read_bytes()
        self.add_task("two")
        from granada_engine import store
        original_stage = store._stage_bytes
        residue = []
        @contextlib.contextmanager
        def replaced(*args, **kwargs):
            with original_stage(*args, **kwargs) as (temporary, identity):
                temporary.rename(self.base / "original-stage")
                temporary.write_bytes(b"foreign recovery data")
                residue.append(temporary)
                yield temporary, identity
        with patch.object(store, "_stage_bytes", replaced):
            with self.assertRaises(ValueError):
                self.checkpoint()
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(residue[0].read_bytes(), b"foreign recovery data")
        self.assertEqual(list(self.vault.glob("generation-*.json")), [source])

    def test_generation_link_alias_conflict_is_preserved_for_review(self):
        first = self.checkpoint()
        source = self.vault / first
        before = source.read_bytes()
        self.add_task("two")
        link = os.link
        extra = self.base / "unexpected-alias"
        def aliased(temporary, target):
            link(temporary, target)
            link(temporary, extra)
        with patch.object(recovery.os, "link", side_effect=aliased):
            with self.assertRaises(ValueError):
                self.checkpoint()
        self.assertEqual(source.read_bytes(), before)
        self.assertTrue(extra.exists())
        self.assertEqual(len(list(self.vault.glob(".generation-*.tmp"))), 1)
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))), 2)

    def test_aliased_review_marker_cannot_certify_quarantine(self):
        name = self.checkpoint()
        dest = self.base / "review"
        recovery.restore_review(self.root, self.config, name, dest)
        marker = dest / recovery.REVIEW_MARKER
        alias = self.base / "marker-alias"
        os.link(marker, alias)
        report = recovery.verify_review(self.root, self.config, dest, generation=name)
        self.assertEqual(report["status"], "review_held")
        self.assertEqual(marker.read_bytes(), alias.read_bytes())
        self.assertFalse(report["activation_allowed"])

    def test_published_generation_has_no_staging_alias(self):
        name = self.checkpoint()
        target = self.vault / name
        self.assertEqual(target.stat().st_nlink, 1)
        self.assertEqual(list(self.vault.glob(".generation-*.tmp")), [])
        self.assertEqual(self.checkpoint(), name)

    def test_wrong_product_traversal_duplicate_digest_or_schema_refused(self):
        name = self.checkpoint()
        path = self.vault / name
        original = path.read_bytes()
        for kind in ("product", "path", "duplicate", "digest", "schema"):
            doc = json.loads(original)
            if kind == "product":
                doc["product"] = "other/product"
            elif kind == "path":
                doc["files"][0]["path"] = "../ledger.json"
            elif kind == "duplicate":
                doc["files"].append(doc["files"][0])
            elif kind == "digest":
                doc["files"][0]["sha256"] = "0" * 64
            else:
                doc["schema"] = 2
            path.write_text(json.dumps(doc), encoding="utf-8")
            dest = self.base / ("restore-" + kind)
            with self.assertRaises(ValueError):
                recovery.restore_review(self.root, self.config, name, dest)
            self.assertFalse(dest.exists())
        path.write_bytes(original)

    def test_independent_export_import_and_whole_manifest_integrity(self):
        save_json(self.state / "state.json", {"version": 1, "mode": "stopped", "pid": None})
        name = self.checkpoint()
        destination = self.base / "export"
        destination.mkdir(mode=0o700)
        result = recovery.export_generation(self.root, self.config, name, destination)
        self.assertEqual(result["status"], "export_verified")
        import hashlib
        self.assertEqual(result["archive_sha256"], hashlib.sha256((destination / name).read_bytes()).hexdigest())
        self.assertEqual((destination / name).read_bytes(), (self.vault / name).read_bytes())
        restored = self.base / "import"
        result = recovery.import_review(self.root, self.config, destination / name, restored)
        self.assertEqual(result["status"], "review_ready")
        self.assertEqual((restored / "data" / "state.json").read_bytes(),
                         (self.state / "state.json").read_bytes())
        with self.assertRaises(FileExistsError):
            recovery.export_generation(self.root, self.config, name, destination)
        path = destination / name
        doc = json.loads(path.read_text())
        doc["files"] = [r for r in doc["files"] if r["path"] != "state.json"]
        path.write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(ValueError):
            recovery.import_review(self.root, self.config, path, self.base / "missing-member")
        self.assertFalse((self.base / "missing-member").exists())

    def test_independent_digest_refuses_structurally_valid_substituted_archive(self):
        name = self.checkpoint()
        dest = self.base / "export"
        dest.mkdir(mode=0o700)
        receipt = recovery.export_generation(self.root, self.config, name, dest)
        archive = dest / name
        doc = json.loads(archive.read_bytes())
        doc["created_at"] = "2026-12-09T00:00:00+00:00"
        doc["manifest_sha256"] = recovery._manifest_digest(doc)
        archive.write_text(json.dumps(doc), encoding="utf-8")
        self.assertTrue(recovery._decode(archive, self.config["recovery_profile_id"]))
        target = self.base / "held"
        with self.assertRaises(ValueError):
            recovery.import_review(self.root,self.config,archive,target,archive_sha256=receipt["archive_sha256"])
        self.assertFalse(target.exists())

    def test_review_binding_survives_original_vault_loss_and_detects_archive_rewrite(self):
        import shutil
        name = self.checkpoint()
        dest = self.base / "export"
        dest.mkdir(mode=0o700)
        receipt = recovery.export_generation(self.root,self.config,name,dest)
        archive = dest / name
        target = self.base / "review"
        shutil.rmtree(self.vault)
        result = recovery.import_review(self.root,self.config,archive,target,archive_sha256=receipt["archive_sha256"])
        self.assertTrue(result["independent_digest_checked"])
        verified = recovery.verify_review(self.root,self.config,target,archive=archive,archive_sha256=receipt["archive_sha256"])
        self.assertEqual(verified["status"], "review_bytes_verified")
        self.assertFalse(verified["activation_allowed"])
        archive.write_bytes(archive.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            recovery.verify_review(self.root,self.config,target,archive=archive,archive_sha256=receipt["archive_sha256"])
        self.assertEqual(recovery.verify_review(self.root,self.config,target,archive=archive)["status"],"review_held")

    def test_restore_rechecks_earlier_member_before_ready_marker(self):
        save_json(self.state/"state.json",{"version":1,"mode":"stopped","pid":None})
        name = self.checkpoint()
        dest = self.base / "review"
        raw = recovery._raw
        def corrupt(path, limit):
            data = raw(path, limit)
            if path == dest/"data"/"state.json":
                (dest/"data"/"ledger.json").write_bytes(b"altered")
            return data
        with patch.object(recovery,"_raw",side_effect=corrupt):
            with self.assertRaises(ValueError):
                recovery.restore_review(self.root,self.config,name,dest)
        self.assertEqual(json.loads((dest/recovery.REVIEW_MARKER).read_text())["status"],"incomplete")

    def test_restore_source_change_after_copy_leaves_quarantine_incomplete(self):
        name=self.checkpoint()
        dest=self.base/"review"
        raw=recovery._raw
        source=self.vault/name
        def rewrite(path,limit):
            data=raw(path,limit)
            if path==dest/"data"/"ledger.json":
                source.write_bytes(source.read_bytes()+b" ")
            return data
        with patch.object(recovery,"_raw",side_effect=rewrite):
            with self.assertRaises(ValueError):
                recovery.restore_review(self.root,self.config,name,dest)
        self.assertEqual(json.loads((dest/recovery.REVIEW_MARKER).read_text())["status"],"incomplete")

    def test_legacy_review_requires_external_digest_and_hardlink_is_refused(self):
        name=self.checkpoint()
        target=self.base/"review"
        result=recovery.restore_review(self.root,self.config,name,target)
        marker=target/recovery.REVIEW_MARKER
        doc=json.loads(marker.read_text())
        doc.pop("archive_sha256")
        doc.pop("independent_digest_checked")
        save_json(marker,doc)
        self.assertEqual(recovery.verify_review(self.root,self.config,target,generation=name)["status"],"review_held")
        self.assertEqual(recovery.verify_review(self.root,self.config,target,generation=name,
            archive_sha256=result["archive_sha256"])["status"],"review_bytes_verified")
        member=target/"data"/"ledger.json"
        alias=self.base/"alias"
        os.link(member,alias)
        self.assertEqual(recovery.verify_review(self.root,self.config,target,generation=name,
            archive_sha256=result["archive_sha256"])["status"],"review_held")

    def test_progress_prefix_loss_blocks_reads_append_and_checkpoint(self):
        from granada_engine import progress
        progress.record(self.root,self.config,"first")
        progress.record(self.root,self.config,"second")
        name=self.checkpoint()
        target=self.state/"progress.jsonl"
        original=target.read_bytes()
        target.write_bytes(original.splitlines(keepends=True)[1])
        bad=target.read_bytes()
        for action in (lambda: progress.history(self.root,self.config),
                       lambda: progress.record(self.root,self.config,"third"),
                       self.checkpoint):
            with self.assertRaises(ValueError):
                action()
        self.assertEqual(target.read_bytes(),bad)
        self.assertTrue((self.vault/name).exists())
        target.write_bytes(original)
        progress.record(self.root,self.config,"third")
        self.assertNotEqual(self.checkpoint(),name)

    def test_torn_progress_before_first_checkpoint_is_never_appended(self):
        from granada_engine import progress
        target=self.state/"progress.jsonl"
        target.write_bytes(b'{"event":')
        with self.assertRaises(ValueError):
            progress.record(self.root,self.config,"new")
        self.assertEqual(target.read_bytes(),b'{"event":')

    def test_progress_writer_and_checkpoint_share_guard(self):
        from granada_engine import progress
        from granada_engine.store import try_file_lock
        name=self.checkpoint()
        with try_file_lock(self.state/"progress.lock"):
            with self.assertRaises(RuntimeError):
                progress.record(self.root,self.config,"held")
            with self.assertRaises(RuntimeError):
                self.checkpoint()
        self.assertFalse((self.state/"progress.jsonl").exists())
        self.assertTrue((self.vault/name).exists())
        progress.record(self.root,self.config,"unlocked")
        self.assertNotEqual(self.checkpoint(),name)

    def test_control_fifo_receipt_survives_checkpoint_and_rejects_rollback(self):
        from granada_engine import control
        first=control.request_action(self.root,self.config,action="pause")
        second=control.request_action(self.root,self.config,action="resume")
        self.checkpoint()
        target=self.state/"control.json"
        old=target.read_bytes()
        seen=[]
        control.consume(self.root,self.config,lambda row: seen.append(row["id"]))
        self.assertEqual(seen,[first["id"],second["id"]])
        name=self.checkpoint()
        current=target.read_bytes()
        target.write_bytes(old)
        for action in (lambda: control.load(self.root,self.config),
                       lambda: control.request_action(self.root,self.config,action="pause"),
                       self.checkpoint):
            with self.assertRaises(ValueError):
                action()
        self.assertEqual(target.read_bytes(),old)
        self.assertTrue((self.vault/name).exists())
        target.write_bytes(current)
        self.assertEqual(control.load(self.root,self.config)["pending"],[])

    def test_control_reordered_or_forged_receipts_cannot_replace_checkpoint(self):
        from granada_engine import control
        control.request_action(self.root,self.config,action="pause")
        control.request_action(self.root,self.config,action="resume")
        self.checkpoint()
        target=self.state/"control.json"
        doc=json.loads(target.read_bytes())
        doc["pending"].reverse()
        save_json(target,doc)
        with self.assertRaises(ValueError):
            self.checkpoint()
        doc["pending"].reverse()
        save_json(target,doc)
        control.consume(self.root,self.config,lambda row: None)
        doc=json.loads(target.read_bytes())
        doc["history"][0]["action"]="resume"
        save_json(target,doc)
        with self.assertRaises(ValueError):
            self.checkpoint()

    def test_control_bounded_rotation_requires_exact_overlap(self):
        from granada_engine import control
        stamp="2026-12-09T12:00:00+00:00"
        def row(i):
            return {"id":f"{i:016x}","action":"pause","actor":"fixture",
                    "requested_at":stamp,"consumed_at":stamp,"consumed_by":"fixture"}
        old={**control._empty(),"history":[row(i) for i in range(100)]}
        new={**control._empty(),"history":[row(i) for i in range(1,101)]}
        self.assertEqual(control.guard_continuity(old,new),new)
        for history in ([row(i) for i in range(1,100)], [row(i) for i in range(100,200)]):
            with self.assertRaises(ValueError):
                control.guard_continuity(old,{**new,"history":history})

    def test_queue_terminal_and_attempt_counter_cannot_regress(self):
        doc=queue.load(self.root,self.config)
        item=queue.make_item(repository="fixture/app",title="independent task",brief="fixture brief",item_id="q")
        item["state"]="done"
        item["attempts"]=2
        queue.add(doc,item)
        queue.save(self.root,self.config,doc)
        name=self.checkpoint()
        path=self.state/"queue.json"
        original=path.read_bytes()
        for field,value in (("state","pending"),("attempts",1)):
            broken=json.loads(original)
            broken["items"][0][field]=value
            save_json(path,broken)
            with self.assertRaises(ValueError):
                self.checkpoint()
            self.assertTrue((self.vault/name).exists())
        path.write_bytes(original)

    def test_independent_reference_detects_complete_vault_and_primary_rollback(self):
        first=self.checkpoint()
        older=(self.state/"ledger.json").read_bytes()
        self.add_task("two")
        later=self.checkpoint()
        dest=self.base/"independent"
        dest.mkdir(mode=0o700)
        out=recovery.export_generation(self.root,self.config,later,dest)
        reference=dest/later
        self.assertTrue(recovery.compare_reference(self.root,self.config,reference,out["archive_sha256"])["history_retained"])
        (self.vault/later).unlink()
        (self.state/"ledger.json").write_bytes(older)
        self.assertFalse(recovery.compare_reference(self.root,self.config,reference,out["archive_sha256"])["history_retained"])
        with self.assertRaises(ValueError):
            recovery.checkpoint(self.root,self.config,reference_archive=reference,reference_sha256=out["archive_sha256"])
        self.assertEqual([p.name for p in self.vault.glob("generation-*.json")],[first])

    def test_reference_allows_monotonic_history_and_survives_retention(self):
        first=self.checkpoint()
        dest=self.base/"independent"
        dest.mkdir(mode=0o700)
        receipt=recovery.export_generation(self.root,self.config,first,dest)
        reference=dest/first
        for ident in ("two","three","four"):
            self.add_task(ident)
            out=recovery.checkpoint(self.root,self.config,reference_archive=reference,
                                    reference_sha256=receipt["archive_sha256"])
            self.assertTrue(out["independent_reference_checked"])
        self.assertFalse((self.vault/first).exists())
        self.assertTrue(recovery.compare_reference(self.root,self.config,reference,receipt["archive_sha256"])["history_retained"])

    def test_same_generation_rewritten_manifest_refused_even_when_members_match(self):
        name=self.checkpoint()
        dest=self.base/"independent"
        dest.mkdir(mode=0o700)
        out=recovery.export_generation(self.root,self.config,name,dest)
        target=self.vault/name
        target.write_bytes(target.read_bytes()+b" ")
        self.assertTrue(recovery._decode(target,self.config["recovery_profile_id"]))
        self.assertFalse(recovery.compare_reference(self.root,self.config,dest/name,out["archive_sha256"])["history_retained"])

    def test_valid_but_regressed_retained_chain_not_rotated(self):
        first=self.checkpoint()
        old=recovery._decode(self.vault/first,self.config["recovery_profile_id"])
        self.add_task("two")
        later=self.checkpoint()
        path=self.vault/later
        # A valid ledger with a lower revision and unchanged schema can be
        # rewritten as a complete manifest. Reverse the chain explicitly.
        newer=recovery._decode(path,self.config["recovery_profile_id"])
        (self.vault/first).write_text(json.dumps(recovery._encode(newer,first,self.config["recovery_profile_id"])),encoding="utf-8")
        path.write_text(json.dumps(recovery._encode(old,later,self.config["recovery_profile_id"])),encoding="utf-8")
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),2)

    def test_reference_changed_after_new_publication_preserves_all_generations(self):
        first=self.checkpoint()
        dest=self.base/"independent"
        dest.mkdir(mode=0o700)
        out=recovery.export_generation(self.root,self.config,first,dest)
        ref=dest/first
        for ident in ("two","three"):
            self.add_task(ident)
            self.checkpoint()
        self.add_task("four")
        real=recovery._write_generation
        def interrupted(*args,**kwargs):
            result=real(*args,**kwargs)
            ref.write_bytes(ref.read_bytes()+b" ")
            return result
        with patch.object(recovery,"_write_generation",side_effect=interrupted):
            with self.assertRaises(ValueError):
                recovery.checkpoint(self.root,self.config,reference_archive=ref,reference_sha256=out["archive_sha256"])
        self.assertTrue((self.vault/first).exists())
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),4)

    def test_real_cli_reference_compare_and_digest_bound_import(self):
        name=self.checkpoint()
        dest=self.base/"independent"
        dest.mkdir(mode=0o700)
        out=recovery.export_generation(self.root,self.config,name,dest)
        config_path=self.base/"config.json"
        save_json(config_path,self.config)
        script=Path(__file__).resolve().parent/"granada.py"
        prefix=[sys.executable,"-B",str(script),"--root",str(self.root),"--config",str(config_path),"state-recovery"]
        args=["--reference-archive",str(dest/name),"--reference-sha256",out["archive_sha256"]]
        proc=subprocess.run(prefix+["compare-reference",*args],capture_output=True,text=True,timeout=30)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["history_retained"])
        proc=subprocess.run(prefix+["import-review","--archive",str(dest/name),"--archive-sha256",out["archive_sha256"],
                                    "--destination",str(self.base/"quarantine")],capture_output=True,text=True,timeout=30)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["independent_digest_checked"])

    def test_abrupt_restore_before_ready_marker_remains_nonactivating(self):
        name=self.checkpoint()
        target=self.base/"crash-review"
        code=("import json,os,sys; from pathlib import Path; "
              "from granada_engine import state_recovery as r; "
              "r._review_inventory=lambda *a,**k: os._exit(41); "
              "r.restore_review(Path(sys.argv[1]),json.loads(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))")
        child=subprocess.run([sys.executable,"-B","-c",code,str(self.root),json.dumps(self.config),name,str(target)],
                             timeout=30,env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parent)))
        self.assertEqual(child.returncode,41)
        self.assertEqual(json.loads((target/recovery.REVIEW_MARKER).read_text())["status"],"incomplete")
        self.assertEqual(recovery.verify_review(self.root,self.config,target,generation=name)["status"],"review_held")
        with self.assertRaises(ValueError):
            config.state_dir(self.root,{**self.config,"state_dir":str(target/"data")})
        with self.assertRaises(FileExistsError):
            recovery.restore_review(self.root,self.config,name,target)

    def test_review_marker_rejects_alias_and_boolean_schema(self):
        name=self.checkpoint()
        dest=self.base/"review"
        recovery.restore_review(self.root,self.config,name,dest)
        marker=dest/recovery.REVIEW_MARKER
        original=json.loads(marker.read_text())
        save_json(marker,{**original,"schema":True})
        self.assertEqual(recovery.verify_review(self.root,self.config,dest,generation=name)["status"],"review_held")
        save_json(marker,original)
        alias=self.base/"marker-alias"
        os.link(marker,alias)
        self.assertEqual(recovery.verify_review(self.root,self.config,dest,generation=name)["status"],"review_held")
        alias.unlink()
        self.assertEqual(recovery.verify_review(self.root,self.config,dest,generation=name)["status"],"review_bytes_verified")

    @unittest.skipUnless(os.name=="nt","native Windows junction fixture")
    def test_windows_junction_ancestor_is_not_independent_recovery_location(self):
        source=self.base/"physical"
        source.mkdir()
        alias=self.base/"junction"
        subprocess.run(["cmd.exe","/c","mklink","/J",str(alias),str(source)],
                       check=True,capture_output=True,timeout=20)
        try:
            self.assertTrue(alias.is_junction())
            with self.assertRaises(ValueError):
                recovery._external(self.root,self.config,alias/"nested")
        finally:
            os.rmdir(alias)
        self.assertTrue(source.is_dir())

    def test_higher_revision_cannot_replace_scope_worker_or_retained_history(self):
        from granada_engine import ledger
        doc=ledger.load(self.root,self.config)
        ledger.register_worker(doc,worker_id="fixture",host="lab")
        ledger.save(self.root,self.config,doc)
        name=self.checkpoint()
        path=self.state/"ledger.json"
        original=path.read_bytes()
        for kind in ("brief","worker","history"):
            altered=json.loads(original)
            altered["revision"]+=1
            if kind=="brief":
                altered["tasks"][0]["brief"]="different scope"
            elif kind=="worker":
                altered["workers"].clear()
            else:
                altered["history"].clear()
            save_json(path,altered)
            with self.assertRaises(ValueError):
                self.checkpoint()
            self.assertTrue((self.vault/name).exists())
        path.write_bytes(original)
        self.assertEqual(self.checkpoint(),name)

    def test_missing_state_control_and_session_fail_closed(self):
        from granada_engine import control, engine, sessions, progress
        engine.save_state(self.root, self.config, engine._default_state())
        control.request_action(self.root, self.config, action="pause")
        sessions.save(self.root, self.config, {"id": "historical", "task_id": "one",
                                               "state": "finished"})
        progress.record(self.root, self.config, "fixture")
        self.checkpoint()
        checks = [(self.state / "state.json", lambda: engine.load_state(self.root, self.config)),
                  (self.state / "control.json", lambda: control.load(self.root, self.config)),
                  (self.state / "sessions" / "historical.json", lambda: sessions.load_all(self.root, self.config)),
                  (self.state / "progress.jsonl", lambda: progress.history(self.root, self.config))]
        for path, operation in checks:
            old = path.read_bytes()
            path.unlink()
            with self.assertRaises(config.ConfigError):
                operation()
            path.write_bytes(old)

    def test_cross_profile_archive_and_rolled_back_primary_are_held(self):
        first = self.checkpoint()
        old = (self.state / "ledger.json").read_bytes()
        self.add_task("newer")
        latest = self.checkpoint()
        config2 = {**self.config, "recovery_profile_id": "b" * 32}
        with self.assertRaises(ValueError):
            recovery.preview(self.root, config2, latest)
        (self.state / "ledger.json").write_bytes(old)
        with self.assertRaises(ValueError):
            ledger.load(self.root, self.config)
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))), 2)
        self.assertTrue((self.vault / first).is_file())

    def test_higher_revision_cannot_hide_deleted_task_and_queue_identity(self):
        self.checkpoint()
        doc = ledger.load(self.root, self.config)
        doc["revision"] += 1
        doc["tasks"] = []
        save_json(self.state / "ledger.json", doc)
        with self.assertRaises(ValueError):
            ledger.load(self.root, self.config)
        with self.assertRaises(ValueError):
            self.checkpoint()

    def test_promotion_interruption_and_recovery_preserve_generation(self):
        from granada_engine import promotion_tx as tx
        first = self.checkpoint()
        cfg_path = self.base / "config.json"
        save_json(cfg_path, self.config)
        from test_granada_promotion_tx import assert_publication_preimage
        def write(path, payload, **kwargs):
            assert_publication_preimage(self,path,kwargs)
            if path == ledger.path(self.root, self.config):
                raise OSError("simulated power interruption")
            return save_json(path, payload, **kwargs)
        command = ["--root", str(self.root), "--config", str(cfg_path), "ledger"]
        with patch.object(tx, "save_json", side_effect=write), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(command + ["promote", "--limit", "1"]), 1)
        self.assertEqual([p.name for p in self.vault.glob("generation-*.json")], [first])
        self.assertTrue(tx.path(self.root, self.config).is_file())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(command + ["recover-promotion"]), 0)
        self.assertFalse(tx.path(self.root, self.config).exists())
        self.assertEqual(len(queue.load(self.root, self.config)["items"]), 1)
        self.assertTrue(ledger.task(ledger.load(self.root, self.config), "one")["queued"])
        generations = recovery.list_generations(self.root, self.config)["generations"]
        self.assertEqual(len(generations), 2)
        self.assertEqual(generations[-1]["files"], 2)
        # An independently valid empty queue is not allowed to discard the mirror.
        save_json(self.state / "queue.json", {"version": queue.VERSION, "items": []})
        with self.assertRaises(ValueError):
            queue.load(self.root, self.config)

    def test_committed_ledger_reports_checkpoint_failure_without_replay(self):
        name = self.checkpoint()
        cfg_path = self.base / "config.json"
        save_json(cfg_path, self.config)
        stderr = io.StringIO()
        with patch.object(recovery, "checkpoint", side_effect=OSError("fixture disk full")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            result = cli.main(["--root", str(self.root), "--config", str(cfg_path),
                               "ledger", "add", "--id", "two", "--title", "task two",
                               "--repository", "fixture/app", "--brief", "offline"])
        self.assertEqual(result, 2)
        self.assertIn("committed", stderr.getvalue())
        self.assertIn("do not replay", stderr.getvalue())
        self.assertEqual(len(ledger.load(self.root, self.config)["tasks"]), 2)
        self.assertEqual([p.name for p in self.vault.glob("generation-*.json")], [name])

    def test_independent_export_import_survives_lost_vault(self):
        name = self.checkpoint()
        dest = self.base / "export"
        dest.mkdir(mode=0o700)
        recovery.export_generation(self.root, self.config, name, dest)
        import shutil
        shutil.rmtree(self.vault)
        (self.state / "ledger.json").unlink()
        out = recovery.import_review(self.root, self.config, dest / name, self.base / "review")
        self.assertEqual(out["status"], "review_ready")
        self.assertFalse(self.vault.exists())
        self.assertFalse((self.state / "ledger.json").exists())

    def test_retention_reconciles_real_process_exit_after_publication(self):
        first = self.checkpoint()
        for ident in ("two", "three"):
            self.add_task(ident)
            self.checkpoint()
        self.add_task("four")
        code = ("import json,os,sys; from pathlib import Path; "
                "from granada_engine import state_recovery as r; "
                "original=r._write_generation; "
                "r._write_generation=lambda *a,**k: (original(*a,**k),os._exit(24))[0]; "
                "r.checkpoint(Path(sys.argv[1]),json.loads(sys.argv[2]))")
        child = subprocess.run([sys.executable, "-B", "-c", code, str(self.root),
                                json.dumps(self.config)], timeout=25,
                               env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent)))
        self.assertEqual(child.returncode, 24)
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))), 4)
        result = recovery.checkpoint(self.root, self.config)
        self.assertEqual(result["status"], "retention_reconciled")
        self.assertFalse((self.vault / first).exists())
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))), 3)

    def test_invalid_generation_is_listed_but_not_rotated(self):
        first = self.checkpoint()
        self.add_task("two")
        second = self.checkpoint()
        (self.vault / first).write_bytes(b"corrupt")
        report = recovery.list_generations(self.root, self.config)
        self.assertEqual(report["generations"][0]["status"], "invalid_preserved")
        self.assertEqual(report["generations"][1]["generation"], second)
        primary=(self.state/"ledger.json").read_bytes()
        intact=(self.vault/second).read_bytes()
        with self.assertRaises(ValueError):
            self.add_task("three")
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertEqual((self.state/"ledger.json").read_bytes(),primary)
        self.assertEqual((self.vault/second).read_bytes(),intact)
        self.assertEqual((self.vault / first).read_bytes(), b"corrupt")
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),2)

    def test_incomplete_restore_remains_quarantined_and_no_overwrite(self):
        name = self.checkpoint()
        dest = self.base / "restore"
        real = recovery._raw
        def broken(path, limit):
            if path.is_relative_to(dest):
                raise OSError("interruption")
            return real(path, limit)
        with patch.object(recovery, "_raw", side_effect=broken):
            with self.assertRaises(OSError):
                recovery.restore_review(self.root, self.config, name, dest)
        marker = json.loads((dest / recovery.REVIEW_MARKER).read_text())
        self.assertEqual(marker["status"], "incomplete")
        with self.assertRaises(config.ConfigError):
            config.state_dir(self.root, {**self.config, "state_dir": str(dest / "data")})
        with self.assertRaises(FileExistsError):
            recovery.restore_review(self.root, self.config, name, dest)

    def test_pending_promotion_or_secret_never_replaces_good_generation(self):
        name = self.checkpoint()
        marker = self.state / "promotion-intent.json"
        marker.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.checkpoint()
        marker.unlink()
        target = self.state / "state.json"
        save_json(target, {"version": 1, "mode": "stopped", "pid": None, "token": "fixture-secret"})
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertEqual([p.name for p in self.vault.glob("generation-*.json")], [name])

    def test_cli_automatic_generation_and_missing_primary_guard(self):
        name = self.checkpoint()
        cfg_path = self.base / "config.json"
        save_json(cfg_path, self.config)
        with contextlib.redirect_stdout(io.StringIO()):
            result = cli.main(["--root", str(self.root), "--config", str(cfg_path),
                               "ledger", "add", "--id", "two", "--title", "task two",
                               "--repository", "fixture/app", "--brief", "offline"])
        self.assertEqual(result, 0)
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))), 2)
        (self.state / "ledger.json").unlink()
        with contextlib.redirect_stderr(io.StringIO()):
            result = cli.main(["--root", str(self.root), "--config", str(cfg_path),
                               "ledger", "summary"])
        self.assertEqual(result, 1)
        self.assertTrue((self.vault / name).exists())

    def test_abrupt_process_exit_before_publish_preserves_last_good(self):
        name = self.checkpoint()
        self.add_task("two")
        code = ("import json,os,sys; from pathlib import Path; "
                "from granada_engine import state_recovery as r; "
                "r.os.link=lambda *a,**k: os._exit(23); "
                "r.checkpoint(Path(sys.argv[1]),json.loads(sys.argv[2]))")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent))
        child = subprocess.run([sys.executable, "-B", "-c", code, str(self.root),
                                json.dumps(self.config)], env=env, timeout=25)
        self.assertEqual(child.returncode, 23)
        self.assertEqual([p.name for p in self.vault.glob("generation-*.json")], [name])
        self.assertNotEqual(self.checkpoint(), name)



    def test_session_identity_rollback_cannot_replace_checkpoint(self):
        from granada_engine import sessions
        row={"id":"historical","task_id":"one","state":"finished",
             "provider":"codex","model":"free","local":False,"ram_mb":256}
        sessions.save(self.root,self.config,row)
        self.checkpoint()
        path=self.state/"sessions"/"historical.json"
        old=path.read_bytes()
        path.write_text(json.dumps({**row,"provider":"other"}),encoding="utf-8")
        with self.assertRaises(ValueError):
            sessions.load_all(self.root,self.config)
        with self.assertRaises(ValueError):
            self.checkpoint()
        path.write_bytes(old)
        self.assertEqual(sessions.load_all(self.root,self.config)[0],row)

    def test_capacity_hold_prevents_checkpoint_even_after_queue_settlement(self):
        from granada_engine import sessions
        self.checkpoint()
        sessions.save(self.root,self.config,{"id":"held","task_id":"one","state":"interrupted",
                      "capacity_hold":True,"recovery_pending":False,"local":True,"ram_mb":4096})
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.state/"sessions"/"held.json").exists())


if __name__ == "__main__":
    unittest.main()
