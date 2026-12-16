"""Checkpoint schedule single-shot fixtures; never launch a scheduler or worker."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from granada_engine import config, ledger, recovery_profile as profile, state_recovery as r
from granada_engine import checkpoint_schedule as s
from granada_engine.store import save_json, try_file_lock

NOW = 1_800_000_000
DUE = NOW + 900


class CheckpointScheduleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base/"repo"
        self.root.mkdir()
        legacy = config.default_config()
        legacy["worktree_root"] = str(self.base/"jobs")
        self.vault = self.base/"vault"
        made = profile.create(self.root, legacy, self.base/"profile", self.vault)
        self.cfgpath = Path(made["config"])
        self.cfg = config.load(self.root, self.cfgpath)
        self.record = self.vault/s.RECORD

    def create(self):
        return s.create(self.root,self.cfg,15,now=NOW)["schedule_id"]

    def add(self):
        doc=ledger.load(self.root,self.cfg)
        ledger.add_task(doc,task_id="one",title="fixture",repository="fixture/app")
        ledger.save(self.root,self.cfg,doc)

    def test_schedule_refuses_structurally_valid_regressed_archive_chain(self):
        ident=self.create()
        self.add()
        r.checkpoint(self.root,self.cfg)
        paths=sorted(self.vault.glob("generation-*.json"))
        self.assertEqual(len(paths),3)
        older=r._decode(paths[0],self.cfg["recovery_profile_id"])
        latest=r._decode(paths[-1],self.cfg["recovery_profile_id"])
        older["ledger.json"]=latest["ledger.json"]
        save_json(paths[0],r._encode(older,paths[0].name,self.cfg["recovery_profile_id"]))
        before={path:path.read_bytes() for path in paths}
        metadata=self.record.read_bytes()
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_invalid")
        with patch.object(r,"_checkpoint_locked") as checkpoint:
            with self.assertRaises(ValueError):
                s.tick(self.root,self.cfg,ident,now=DUE)
            checkpoint.assert_not_called()
        self.assertEqual(self.record.read_bytes(),metadata)
        self.assertEqual({path:path.read_bytes() for path in paths},before)

    def test_absent_schedule_preserves_unanchored_checkpoint_diagnosis(self):
        self.add()
        with patch.object(profile,"write_anchor",side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                r.checkpoint(self.root,self.cfg)
        self.assertEqual(s.status(self.root,self.cfg,now=NOW)["status"],"schedule_not_configured")
        self.assertEqual(profile.status(self.root,self.cfg)["checkpoint_plan"]["action"],
                         "reconcile_published_checkpoint")
        self.assertFalse(self.record.exists())

    def test_schedule_without_metadata_does_not_hide_corrupt_vault(self):
        self.add()
        r.checkpoint(self.root,self.cfg)
        first=sorted(self.vault.glob("generation-*.json"))[0]
        first.write_bytes(b"corrupt earlier archive")
        self.assertEqual(s.status(self.root,self.cfg,now=NOW)["status"],"schedule_invalid")
        self.assertFalse(self.record.exists())
        self.assertEqual(first.read_bytes(),b"corrupt earlier archive")

    def test_schedule_creation_preserves_binding_at_final_os_publication(self):
        import os
        binding = s._binding_path(self.cfg)
        replace, link = os.replace, os.link
        def competing(fn):
            def call(src, dst, *args, **kwargs):
                if Path(dst) == binding:
                    binding.write_bytes(b"foreign binding")
                return fn(src, dst, *args, **kwargs)
            return call
        with patch.object(os, "replace", side_effect=competing(replace)), patch.object(os, "link", side_effect=competing(link)), patch.object(r, "_checkpoint_locked") as run:
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                self.create()
            run.assert_not_called()
        self.assertEqual(binding.read_bytes(), b"foreign binding")
        self.assertFalse(self.record.exists())

    def test_creation_does_not_overwrite_competing_binding(self):
        binding=s._binding_path(self.cfg)
        archive=s._archive
        def competing(*args,**kwargs):
            evidence=archive(*args,**kwargs)
            binding.write_bytes(b"foreign binding")
            return evidence
        with patch.object(s,"_archive",side_effect=competing), patch.object(r,"_checkpoint_locked") as run:
            with self.assertRaisesRegex(ValueError,"preimage changed"):
                self.create()
            run.assert_not_called()
        self.assertEqual(binding.read_bytes(),b"foreign binding")
        self.assertFalse(self.record.exists())

    def test_tick_refuses_changed_preimage_before_intent(self):
        ident=self.create()
        before=self.record.read_bytes()
        archive=s._archive
        def competing(*args,**kwargs):
            evidence=archive(*args,**kwargs)
            self.record.write_bytes(before+b" ")
            return evidence
        with patch.object(s,"_archive",side_effect=competing), patch.object(r,"_checkpoint_locked") as run:
            with self.assertRaisesRegex(ValueError,"preimage changed"):
                s.tick(self.root,self.cfg,ident,now=DUE)
            run.assert_not_called()
        self.assertEqual(self.record.read_bytes(),before+b" ")
        self.assertEqual(s._witness_path(self.cfg).read_bytes(),before)

    def test_metadata_publication_preserves_changed_next_copy(self):
        ident=self.create()
        original=s.save_json
        def competing(path,doc,**kwargs):
            result=original(path,doc,**kwargs)
            if path==s._witness_path(self.cfg):
                self.record.write_bytes(b"foreign primary")
            return result
        with patch.object(s,"save_json",side_effect=competing), patch.object(r,"_checkpoint_locked") as run:
            with self.assertRaisesRegex(ValueError,"preimage changed"):
                s.tick(self.root,self.cfg,ident,now=DUE)
            run.assert_not_called()
        self.assertEqual(self.record.read_bytes(),b"foreign primary")
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_invalid")

    def test_receipt_refuses_changed_consistent_pending_bytes(self):
        ident=self.create()
        checkpoint=r._checkpoint_locked
        def competing(*args,**kwargs):
            result=checkpoint(*args,**kwargs)
            raw=self.record.read_bytes()+b" "
            doc=json.loads(raw)
            self.record.write_bytes(raw)
            s._witness_path(self.cfg).write_bytes(raw)
            save_json(self.vault/s.SEAL,s._seal(raw,doc))
            return result
        with patch.object(r,"_checkpoint_locked",side_effect=competing) as run:
            result=s.tick(self.root,self.cfg,ident,now=DUE)
            run.assert_called_once()
        self.assertEqual(result["status"],"schedule_invalid")
        self.assertTrue(self.record.read_bytes().endswith(b" "))
        self.assertIsNotNone(json.loads(self.record.read_bytes())["pending"])
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_pending_review")

    def test_reconcile_refuses_changed_metadata_after_review(self):
        ident=self.create()
        with patch.object(r,"_checkpoint_locked",side_effect=OSError("fixture")):
            s.tick(self.root,self.cfg,ident,now=DUE)
        evidence=s.review(self.root,self.cfg,ident)
        original=s._review_locked
        def competing(*args,**kwargs):
            found=original(*args,**kwargs)
            self.record.write_bytes(b"foreign review update")
            return found
        with patch.object(s,"_review_locked",side_effect=competing):
            with self.assertRaisesRegex(ValueError,"preimage changed"):
                s.reconcile(self.root,self.cfg,ident,evidence["generation"],evidence["archive_sha256"],now=DUE+60)
        self.assertEqual(self.record.read_bytes(),b"foreign review update")

    def test_due_checkpoint_once_no_catchup_and_receipt(self):
        ident=self.create()
        self.add()
        self.assertEqual(s.tick(self.root,self.cfg,ident,now=DUE-1)["status"],"schedule_not_due")
        report=s.tick(self.root,self.cfg,ident,now=DUE+3600)
        self.assertEqual(report["status"],"schedule_checkpoint_verified")
        self.assertEqual(report["next_due"],DUE+4500)
        self.assertFalse(report["scheduler_installed"])
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),3)
        before=self.record.read_bytes()
        self.assertEqual(s.tick(self.root,self.cfg,ident,now=DUE+3600)["status"],"schedule_not_due")
        self.assertEqual(self.record.read_bytes(),before)
        self.assertEqual(s.status(self.root,self.cfg,now=DUE+3600)["receipt_kind"],"checkpoint_returned")

    def test_checkpoint_intent_survives_failure_and_no_replay(self):
        ident=self.create()
        self.add()
        with patch.object(r,"_checkpoint_locked",side_effect=OSError("disk error")) as run:
            result=s.tick(self.root,self.cfg,ident,now=DUE)
            self.assertEqual(result["status"],"schedule_pending_review")
            before=self.record.read_bytes()
            result=s.tick(self.root,self.cfg,ident,now=DUE+3600)
            self.assertEqual(result["status"],"schedule_pending_review")
            run.assert_called_once()
        self.assertEqual(self.record.read_bytes(),before)
        with self.assertRaises(ValueError):
            profile.require_checkpoint(self.root,self.cfg)
        with self.assertRaises(ValueError):
            s.create(self.root,self.cfg,15,now=DUE)

    def test_reconcile_existing_current_copy_not_a_scheduled_run(self):
        ident=self.create()
        with patch.object(r,"_checkpoint_locked",side_effect=OSError("before effect")):
            s.tick(self.root,self.cfg,ident,now=DUE)
        name=profile.verify(self.root,self.cfg,self.vault)["generation"]
        digest=r._hash((self.vault/name).read_bytes())
        with patch.object(r,"_checkpoint_locked") as run:
            result=s.reconcile(self.root,self.cfg,ident,name,digest,now=DUE+60)
            run.assert_not_called()
        self.assertEqual(result["status"],"schedule_reconciled_existing")
        self.assertEqual(result["receipt_kind"],"reconciled_existing")
        self.assertFalse(result["claim_mutation_allowed"])
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),2)

    def test_reconcile_wrong_digest_or_changed_primary_preserves_intent(self):
        ident=self.create()
        self.add()
        with patch.object(r,"_checkpoint_locked",side_effect=OSError("before effect")):
            s.tick(self.root,self.cfg,ident,now=DUE)
        before=self.record.read_bytes()
        name=profile.verify(self.root,self.cfg,self.vault)["generation"]
        for digest in ("0"*64,r._hash((self.vault/name).read_bytes())):
            with self.assertRaises(ValueError):
                s.reconcile(self.root,self.cfg,ident,name,digest,now=DUE+60)
        self.assertEqual(self.record.read_bytes(),before)

    def test_busy_schedule_guard_and_clock_rollback_do_not_write(self):
        ident=self.create()
        before=self.record.read_bytes()
        with try_file_lock(self.vault/s.LOCK):
            with self.assertRaises(RuntimeError):
                s.tick(self.root,self.cfg,ident,now=DUE)
        self.assertEqual(s.tick(self.root,self.cfg,ident,now=NOW-1)["status"],"schedule_clock_review")
        self.assertEqual(self.record.read_bytes(),before)

    def test_config_change_or_wrong_id_refused_before_checkpoint(self):
        ident=self.create()
        before=self.record.read_bytes()
        with patch.object(r,"_checkpoint_locked") as run:
            with self.assertRaises(ValueError):
                s.tick(self.root,self.cfg,"a"*32,now=DUE)
            raw=json.loads(self.cfgpath.read_text())
            raw["engine"]["tick_seconds"]=7
            save_json(self.cfgpath,raw)
            changed=config.load(self.root,self.cfgpath)
            with self.assertRaises(ValueError):
                s.tick(self.root,changed,ident,now=DUE)
            run.assert_not_called()
        self.assertEqual(s.status(self.root,changed)["status"],"schedule_invalid")
        self.assertEqual(self.record.read_bytes(),before)

    def test_real_process_exit_after_checkpoint_before_receipt(self):
        import os
        import subprocess
        import sys
        ident=self.create()
        self.add()
        code=("import os,sys,json; from pathlib import Path; "
              "from granada_engine import checkpoint_schedule as s; "
              "s._finish=lambda *a,**k: os._exit(29); "
              "s.tick(Path(sys.argv[1]),json.loads(sys.argv[2]),sys.argv[3],now=int(sys.argv[4]))")
        child=subprocess.run([sys.executable,"-B","-c",code,str(self.root),json.dumps(self.cfg),ident,str(DUE)],
                             timeout=30,capture_output=True,
                             env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parent)))
        self.assertEqual(child.returncode,29,child.stderr)
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_pending_review")
        before=self.record.read_bytes()
        with patch.object(r,"_checkpoint_locked") as run:
            self.assertEqual(s.tick(self.root,self.cfg,ident,now=DUE+900)["status"],"schedule_pending_review")
            evidence=s.review(self.root,self.cfg,ident)
            self.assertFalse(evidence["same_as_pending_baseline"])
            self.assertFalse(evidence["scheduled_run_proven"])
            self.assertEqual(self.record.read_bytes(),before)
            report=s.reconcile(self.root,self.cfg,ident,evidence["generation"],evidence["archive_sha256"],now=DUE+60)
            run.assert_not_called()
        self.assertEqual(report["receipt_kind"],"reconciled_existing")
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),3)

    def test_review_preserves_baseline_during_manual_generation_rotation(self):
        ident=self.create()
        with patch.object(r,"_checkpoint_locked",side_effect=OSError("fixture")):
            s.tick(self.root,self.cfg,ident,now=DUE)
        before=self.record.read_bytes()
        baseline=json.loads(before)["pending"]["generation"]
        for i in range(3):
            doc=ledger.load(self.root,self.cfg)
            ledger.add_task(doc,task_id="fixture-"+str(i),title="fixture "+str(i),repository="fixture/app")
            ledger.save(self.root,self.cfg,doc)
            if i < 2:
                r.checkpoint(self.root,self.cfg)
            else:
                with self.assertRaises(ValueError):
                    r.checkpoint(self.root,self.cfg)
        self.assertTrue((self.vault/baseline).is_file())
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),3)
        with self.assertRaises(ValueError):
            s.review(self.root,self.cfg,ident)
        self.assertEqual(self.record.read_bytes(),before)

    def test_review_requires_exact_current_archive_and_no_receipt_write(self):
        ident=self.create()
        with patch.object(r,"_checkpoint_locked",side_effect=OSError("fixture")):
            s.tick(self.root,self.cfg,ident,now=DUE)
        before=self.record.read_bytes()
        evidence=s.review(self.root,self.cfg,ident)
        self.assertTrue(evidence["same_as_pending_baseline"])
        self.assertEqual(self.record.read_bytes(),before)
        self.add()
        with self.assertRaises(ValueError):
            s.reconcile(self.root,self.cfg,ident,evidence["generation"],evidence["archive_sha256"],now=DUE+10)
        self.assertEqual(self.record.read_bytes(),before)

    def test_schedule_binding_loss_or_record_loss_never_resets(self):
        ident=self.create()
        binding=config.state_dir(self.root,self.cfg)/r.SCHEDULE_BINDING
        data=binding.read_bytes()
        self.assertIn(r.SCHEDULE_BINDING,r._decode(self.vault/profile.verify(self.root,self.cfg,self.vault)["generation"],self.cfg["recovery_profile_id"]))
        self.record.unlink()
        self.assertEqual(s.status(self.root,self.cfg)["status"],"schedule_invalid")
        with self.assertRaises(ValueError):
            s.create(self.root,self.cfg,15,now=DUE)
        binding.unlink()
        self.assertEqual(s.status(self.root,self.cfg)["status"],"schedule_invalid")
        with self.assertRaises(ValueError):
            s.create(self.root,self.cfg,15,now=DUE)
        self.assertFalse(self.record.exists())
        self.assertFalse(binding.exists())

    def test_interrupted_schedule_creation_preserves_partial_binding(self):
        original=s.save_json
        def write(path,doc,**kwargs):
            if path==self.record:
                raise OSError("fixture interrupted creation")
            return original(path,doc,**kwargs)
        with patch.object(s,"save_json",side_effect=write):
            with self.assertRaises(OSError):
                self.create()
        binding=config.state_dir(self.root,self.cfg)/r.SCHEDULE_BINDING
        self.assertTrue(binding.is_file())
        self.assertFalse(self.record.exists())
        self.assertEqual(s.status(self.root,self.cfg)["status"],"schedule_invalid")
        with self.assertRaises(ValueError):
            self.create()

    def test_partial_creation_requires_anchored_binding_before_tick(self):
        with patch.object(r,"_checkpoint_locked",side_effect=OSError("before binding checkpoint")):
            with self.assertRaises(OSError):
                self.create()
        doc=json.loads(self.record.read_text())
        ident=doc["schedule_id"]
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_invalid")
        with self.assertRaises(ValueError):
            s.tick(self.root,self.cfg,ident,now=DUE)
        self.assertIsNone(json.loads(self.record.read_text())["pending"])
        r.checkpoint(self.root,self.cfg)
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_due")

    def test_receipt_archive_digest_tampering_is_invalid_even_with_valid_json(self):
        ident=self.create()
        self.add()
        s.tick(self.root,self.cfg,ident,now=DUE)
        doc=json.loads(self.record.read_text())
        doc["receipt"]["archive_sha256"]="0"*64
        save_json(self.record,doc)
        self.assertEqual(s.status(self.root,self.cfg,now=DUE+900)["status"],"schedule_invalid")
        with patch.object(r,"_checkpoint_locked") as run:
            with self.assertRaises(ValueError):
                s.tick(self.root,self.cfg,ident,now=DUE+900)
            run.assert_not_called()

    def test_delayed_checkpoint_keeps_original_cadence_without_catchup(self):
        ident=self.create()
        first=s.tick(self.root,self.cfg,ident,now=DUE+43)
        self.assertEqual(first["next_due"],DUE+900)
        self.assertEqual(s.tick(self.root,self.cfg,ident,now=DUE+899)["status"],"schedule_not_due")
        second=s.tick(self.root,self.cfg,ident,now=DUE+900)
        self.assertEqual(second["status"],"schedule_checkpoint_verified")
        self.assertEqual(second["next_due"],DUE+1800)

    def test_real_isolated_cli_single_shot_matches_windows_definition_arguments(self):
        import os
        import subprocess
        import sys
        import time
        now=int(time.time())-901
        ident=s.create(self.root,self.cfg,15,now=now)["schedule_id"]
        self.add()
        entry=Path(__file__).resolve().parent/"granada.py"
        argv=[sys.executable,"-I","-B",str(entry),"--root",str(self.root),
              "--config",str(self.cfgpath),"state-recovery","schedule-tick","--schedule-id",ident]
        child=subprocess.run(argv,timeout=45,capture_output=True,text=True,encoding="utf-8")
        self.assertEqual(child.returncode,0,child.stderr)
        report=json.loads(child.stdout)
        self.assertEqual(report["status"],"schedule_checkpoint_verified")
        self.assertFalse(report["dispatch_allowed"])
        before=self.record.read_bytes()
        child=subprocess.run(argv,timeout=45,capture_output=True,text=True,encoding="utf-8")
        self.assertEqual(child.returncode,0,child.stderr)
        self.assertEqual(json.loads(child.stdout)["status"],"schedule_not_due")
        self.assertEqual(self.record.read_bytes(),before)

    def test_schedule_cadence_change_cannot_rebind_archived_identity(self):
        ident=self.create()
        doc=json.loads(self.record.read_text())
        doc["interval_minutes"]=30
        doc["next_due"]=NOW+1800
        save_json(self.record,doc)
        self.assertEqual(s.validate(doc),doc)
        self.assertEqual(s.status(self.root,self.cfg,now=NOW+1800)["status"],"schedule_invalid")
        with patch.object(r,"_checkpoint_locked") as run:
            with self.assertRaises(ValueError):
                s.tick(self.root,self.cfg,ident,now=NOW+1800)
            run.assert_not_called()

    def test_invalid_schedule_and_absent_do_not_initialize(self):
        self.assertEqual(s.status(self.root,self.cfg)["status"],"schedule_not_configured")
        with self.assertRaises(ValueError):
            s.tick(self.root,self.cfg,"a"*32,now=DUE)
        self.assertFalse(self.record.exists())
        self.create()
        self.record.write_bytes(b'{"schema":1,"schema":1}')
        before=self.record.read_bytes()
        self.assertEqual(s.status(self.root,self.cfg)["status"],"schedule_invalid")
        with self.assertRaises(ValueError):
            s.create(self.root,self.cfg,15,now=DUE)
        self.assertEqual(self.record.read_bytes(),before)

    def test_metadata_primary_loss_recovers_exact_witness_without_checkpoint(self):
        ident=self.create()
        s.tick(self.root,self.cfg,ident,now=DUE)
        before=self.record.read_bytes()
        witness=s._witness_path(self.cfg)
        self.assertEqual(witness.read_bytes(),before)
        self.record.unlink()
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_invalid")
        with patch.object(r,"_checkpoint_locked") as run:
            with self.assertRaises(ValueError):
                s.tick(self.root,self.cfg,ident,now=DUE+900)
            evidence=s.metadata_review(self.root,self.cfg,ident)
            self.assertFalse(self.record.exists())
            self.assertEqual(evidence["record_sha256"],r._hash(before))
            result=s.metadata_recover(self.root,self.cfg,ident,evidence["generation"],
                                      evidence["archive_sha256"],evidence["record_sha256"])
            run.assert_not_called()
        self.assertEqual(result["status"],"schedule_metadata_recovered")
        self.assertFalse(result["scheduled_run_proven"])
        self.assertFalse(result["activation_allowed"])
        self.assertEqual(self.record.read_bytes(),before)
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_ready")

    def test_metadata_recovery_preserves_pending_and_never_replays(self):
        ident=self.create()
        with patch.object(r,"_checkpoint_locked",side_effect=OSError("fixture")):
            s.tick(self.root,self.cfg,ident,now=DUE)
        before=self.record.read_bytes()
        self.record.unlink()
        evidence=s.metadata_review(self.root,self.cfg,ident)
        self.assertTrue(evidence["pending_intent_preserved"])
        with patch.object(r,"_checkpoint_locked") as run:
            result=s.metadata_recover(self.root,self.cfg,ident,evidence["generation"],
                                      evidence["archive_sha256"],evidence["record_sha256"])
            self.assertTrue(result["pending_intent_preserved"])
            self.assertEqual(s.tick(self.root,self.cfg,ident,now=DUE+900)["status"],"schedule_pending_review")
            run.assert_not_called()
        self.assertEqual(self.record.read_bytes(),before)

    def test_metadata_witness_loss_or_divergence_never_adopts_primary(self):
        ident=self.create()
        witness=s._witness_path(self.cfg)
        old=witness.read_bytes()
        s.tick(self.root,self.cfg,ident,now=DUE)
        primary=self.record.read_bytes()
        for remove in (False,True):
            if remove:
                witness.unlink()
            else:
                witness.write_bytes(old)
            self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_invalid")
            with patch.object(r,"_checkpoint_locked") as run:
                with self.assertRaises(ValueError):
                    s.tick(self.root,self.cfg,ident,now=DUE+900)
                with self.assertRaises(ValueError):
                    s.metadata_review(self.root,self.cfg,ident)
                run.assert_not_called()
            with self.assertRaises(ValueError):
                r.checkpoint(self.root,self.cfg)
            self.assertEqual(self.record.read_bytes(),primary)

    def test_metadata_interrupted_second_write_holds_without_dispatch(self):
        ident=self.create()
        before=self.record.read_bytes()
        original=s.save_json
        def fail_primary(path,doc,**kwargs):
            if path==self.record:
                raise OSError("second write interrupted")
            return original(path,doc,**kwargs)
        with patch.object(s,"save_json",side_effect=fail_primary), patch.object(r,"_checkpoint_locked") as run:
            with self.assertRaises(OSError):
                s.tick(self.root,self.cfg,ident,now=DUE)
            run.assert_not_called()
        self.assertEqual(self.record.read_bytes(),before)
        self.assertIsNotNone(json.loads(s._witness_path(self.cfg).read_text())["pending"])
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_invalid")
        with self.assertRaises(ValueError):
            s.metadata_review(self.root,self.cfg,ident)

    def test_metadata_wrong_selector_and_reappearing_primary_preserved(self):
        ident=self.create()
        before=self.record.read_bytes()
        self.record.unlink()
        evidence=s.metadata_review(self.root,self.cfg,ident)
        for g,a,d in ((evidence["generation"],"0"*64,evidence["record_sha256"]),
                      (evidence["generation"],evidence["archive_sha256"],"0"*64)):
            with self.assertRaises(ValueError):
                s.metadata_recover(self.root,self.cfg,ident,g,a,d)
            self.assertFalse(self.record.exists())
        self.record.write_bytes(b"corrupt, preserve me")
        with self.assertRaises(ValueError):
            s.metadata_recover(self.root,self.cfg,ident,evidence["generation"],
                               evidence["archive_sha256"],evidence["record_sha256"])
        self.assertEqual(self.record.read_bytes(),b"corrupt, preserve me")
        self.assertEqual(s._witness_path(self.cfg).read_bytes(),before)

    def test_metadata_orphan_and_legacy_record_hold_no_reset(self):
        ident=self.create()
        witness=s._witness_path(self.cfg)
        before=self.record.read_bytes()
        witness.unlink()
        self.assertEqual(s.status(self.root,self.cfg,now=NOW)["status"],"schedule_invalid")
        with self.assertRaises(ValueError):
            s.create(self.root,self.cfg,15,now=DUE)
        witness.write_bytes(before)
        self.record.unlink()
        s._binding_path(self.cfg).unlink()
        self.assertEqual(s.status(self.root,self.cfg,now=NOW)["status"],"schedule_invalid")
        with self.assertRaises(ValueError):
            s.metadata_review(self.root,self.cfg,ident)

    def test_metadata_real_cli_review_and_recover_missing_primary(self):
        import subprocess
        import sys
        ident=self.create()
        before=self.record.read_bytes()
        self.record.unlink()
        entry=Path(__file__).resolve().parent/"granada.py"
        argv=[sys.executable,"-I","-B",str(entry),"--root",str(self.root),
              "--config",str(self.cfgpath),"state-recovery"]
        def invoke(action,*extra):
            child=subprocess.run(argv+[action,"--schedule-id",ident,*extra],
                                 timeout=45,capture_output=True,text=True,encoding="utf-8")
            self.assertEqual(child.returncode,0,child.stderr)
            return json.loads(child.stdout)
        evidence=invoke("schedule-metadata-review")
        self.assertFalse(self.record.exists())
        recovered=invoke("schedule-metadata-recover","--generation",evidence["generation"],
                         "--archive-sha256",evidence["archive_sha256"],
                         "--record-sha256",evidence["record_sha256"])
        self.assertEqual(recovered["status"],"schedule_metadata_recovered")
        self.assertEqual(self.record.read_bytes(),before)

    def test_metadata_seal_detects_both_copies_rolled_back(self):
        ident=self.create()
        witness=s._witness_path(self.cfg)
        old=self.record.read_bytes()
        s.tick(self.root,self.cfg,ident,now=DUE)
        sealed=(self.vault/s.SEAL).read_bytes()
        self.record.write_bytes(old)
        witness.write_bytes(old)
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_invalid")
        with patch.object(r,"_checkpoint_locked") as run:
            with self.assertRaises(ValueError):
                s.tick(self.root,self.cfg,ident,now=DUE)
            self.record.unlink()
            with self.assertRaises(ValueError):
                s.metadata_review(self.root,self.cfg,ident)
            run.assert_not_called()
        self.assertEqual((self.vault/s.SEAL).read_bytes(),sealed)
        self.assertFalse(self.record.exists())

    def test_metadata_missing_or_malformed_seal_is_not_rebuilt(self):
        ident=self.create()
        seal=self.vault/s.SEAL
        original=seal.read_bytes()
        primary=self.record.read_bytes()
        for remove in (False,True):
            if remove:
                seal.unlink()
            else:
                data=json.loads(original)
                data["schema"]=True
                save_json(seal,data)
            self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_invalid")
            with patch.object(r,"_checkpoint_locked") as run:
                with self.assertRaises(ValueError):
                    s.tick(self.root,self.cfg,ident,now=DUE)
                run.assert_not_called()
            self.assertEqual(self.record.read_bytes(),primary)
        self.assertFalse(seal.exists())

    def test_metadata_process_exit_between_copies_and_seal_never_replays(self):
        import os
        import subprocess
        import sys
        ident=self.create()
        original=(self.vault/s.SEAL).read_bytes()
        code=("import os,sys,json; from pathlib import Path; "
              "from granada_engine import checkpoint_schedule as s; "
              "original=s.save_json; "
              "s.save_json=lambda path,doc,**kw: os._exit(37) if path.name==s.SEAL else original(path,doc,**kw); "
              "s.tick(Path(sys.argv[1]),json.loads(sys.argv[2]),sys.argv[3],now=int(sys.argv[4]))")
        child=subprocess.run([sys.executable,"-B","-c",code,str(self.root),json.dumps(self.cfg),ident,str(DUE)],
                             timeout=30,capture_output=True,
                             env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parent)))
        self.assertEqual(child.returncode,37,child.stderr)
        self.assertEqual(self.record.read_bytes(),s._witness_path(self.cfg).read_bytes())
        self.assertIsNotNone(json.loads(self.record.read_text())["pending"])
        self.assertEqual((self.vault/s.SEAL).read_bytes(),original)
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_invalid")
        with patch.object(r,"_checkpoint_locked") as run:
            with self.assertRaises(ValueError):
                s.tick(self.root,self.cfg,ident,now=DUE+900)
            run.assert_not_called()

    def test_metadata_receipt_seal_interruption_reports_invalid_not_success(self):
        ident=self.create()
        original=s.save_json
        def fail_receipt_seal(path,doc,**kwargs):
            if path.name==s.SEAL and json.loads(self.record.read_text())["receipt"]:
                raise OSError("receipt seal interrupted")
            return original(path,doc,**kwargs)
        with patch.object(s,"save_json",side_effect=fail_receipt_seal):
            report=s.tick(self.root,self.cfg,ident,now=DUE)
        self.assertEqual(report["status"],"schedule_invalid")
        self.assertEqual(s.status(self.root,self.cfg,now=DUE)["status"],"schedule_invalid")
        self.assertEqual(json.loads(self.record.read_text())["receipt"]["kind"],"checkpoint_returned")
        with patch.object(r,"_checkpoint_locked") as run:
            with self.assertRaises(ValueError):
                s.tick(self.root,self.cfg,ident,now=DUE+900)
            run.assert_not_called()

    def test_metadata_seal_change_after_review_refuses_recovery(self):
        ident=self.create()
        self.record.unlink()
        evidence=s.metadata_review(self.root,self.cfg,ident)
        seal=self.vault/s.SEAL
        data=json.loads(seal.read_text())
        data["record_sha256"]="0"*64
        save_json(seal,data)
        with self.assertRaises(ValueError):
            s.metadata_recover(self.root,self.cfg,ident,evidence["generation"],
                               evidence["archive_sha256"],evidence["record_sha256"])
        self.assertFalse(self.record.exists())

    def test_metadata_export_survives_original_state_and_vault_loss(self):
        import shutil
        ident=self.create()
        s.tick(self.root,self.cfg,ident,now=DUE)
        dest=self.base/"metadata-export"
        with patch.object(r,"_checkpoint_locked") as run:
            result=s.metadata_export(self.root,self.cfg,ident,dest)
            run.assert_not_called()
        self.assertEqual(result["status"],"schedule_metadata_exported")
        self.assertTrue(result["receipt_archive_verified"])
        self.assertEqual(result["verified_archives"],1)
        self.assertFalse(result["activation_allowed"])
        digest=result["export_sha256"]
        shutil.rmtree(self.vault)
        shutil.rmtree(config.state_dir(self.root,self.cfg))
        checked=s.metadata_verify(self.root,self.cfg,dest,digest)
        self.assertEqual(checked["status"],"schedule_metadata_export_verified")
        self.assertFalse(checked["current_authority_proven"])
        self.assertFalse(self.vault.exists())
        self.assertFalse(config.state_dir(self.root,self.cfg).exists())

    def test_metadata_export_pending_baseline_and_anchor_are_independent(self):
        ident=self.create()
        self.add()
        with patch.object(s,"_finish",side_effect=OSError("after archive")):
            s.tick(self.root,self.cfg,ident,now=DUE)
        dest=self.base/"pending-export"
        result=s.metadata_export(self.root,self.cfg,ident,dest)
        self.assertTrue(result["pending_intent_preserved"])
        self.assertEqual(result["verified_archives"],2)
        self.assertFalse(result["scheduled_run_proven"])
        evidence=json.loads((dest/s.EXPORT_RECORD).read_text())
        baseline=json.loads(evidence["record_text"])["pending"]["generation"]
        (dest/baseline).unlink()
        with self.assertRaises(ValueError):
            s.metadata_verify(self.root,self.cfg,dest,result["export_sha256"])

    def test_metadata_export_refuses_overwrite_and_unexpected_inventory(self):
        ident=self.create()
        dest=self.base/"export"
        result=s.metadata_export(self.root,self.cfg,ident,dest)
        payload=(dest/s.EXPORT_RECORD).read_bytes()
        with self.assertRaises(ValueError):
            s.metadata_export(self.root,self.cfg,ident,dest)
        with self.assertRaises(ValueError):
            s.metadata_verify(self.root,self.cfg,dest,"0"*64)
        (dest/"unknown.txt").write_bytes(b"preserve")
        with self.assertRaises(ValueError):
            s.metadata_verify(self.root,self.cfg,dest,result["export_sha256"])
        self.assertEqual((dest/s.EXPORT_RECORD).read_bytes(),payload)
        self.assertEqual((dest/"unknown.txt").read_bytes(),b"preserve")
        with self.assertRaises(ValueError):
            s.metadata_export(self.root,self.cfg,ident,self.vault/"nested")

    def test_metadata_export_publishes_independent_envelope(self):
        ident = self.create()
        dest = self.base / "export-independent"
        report = s.metadata_export(self.root, self.cfg, ident, dest)
        envelope = dest / s.EXPORT_RECORD
        self.assertEqual(envelope.stat().st_nlink, 1)
        self.assertEqual(list(dest.glob(".schedule-export-*.tmp")), [])
        self.assertEqual(s.metadata_verify(self.root, self.cfg, dest, report["export_sha256"])["status"],
                         "schedule_metadata_export_verified")

    def test_metadata_recovery_retires_staging_before_verifying_primary(self):
        ident = self.create()
        original = self.record.read_bytes()
        self.record.unlink()
        reviewed = s.metadata_review(self.root, self.cfg, ident)
        result = s.metadata_recover(self.root, self.cfg, ident, reviewed["generation"],
                                    reviewed["archive_sha256"], reviewed["record_sha256"])
        self.assertEqual(result["status"], "schedule_metadata_recovered")
        self.assertEqual(self.record.read_bytes(), original)
        self.assertEqual(self.record.stat().st_nlink, 1)
        self.assertEqual(list(self.vault.glob(".schedule-recover-*.tmp")), [])

    def test_metadata_export_late_source_change_cannot_return_receipt(self):
        ident = self.create()
        dest = self.base / "late-export"
        verify = s.metadata_verify
        def changed(*args, **kwargs):
            result = verify(*args, **kwargs)
            self.record.write_bytes(b"changed")
            return result
        with patch.object(s, "metadata_verify", side_effect=changed):
            with self.assertRaises(ValueError):
                s.metadata_export(self.root, self.cfg, ident, dest)
        self.assertTrue((dest / s.EXPORT_RECORD).exists())
        self.assertEqual(self.record.read_bytes(), b"changed")

    def test_metadata_export_corrupt_archive_and_incomplete_export_held(self):
        ident=self.create()
        dest=self.base/"incomplete"
        with patch.object(s,"_publish_metadata",side_effect=OSError("before envelope")):
            with self.assertRaises(OSError):
                s.metadata_export(self.root,self.cfg,ident,dest)
        self.assertFalse((dest/s.EXPORT_RECORD).exists())
        with self.assertRaises(ValueError):
            s.metadata_verify(self.root,self.cfg,dest,"0"*64)
        good=self.base/"complete"
        result=s.metadata_export(self.root,self.cfg,ident,good)
        archive=next(good.glob("generation-*.json"))
        archive.write_bytes(b"corrupt fixture")
        with self.assertRaises(ValueError):
            s.metadata_verify(self.root,self.cfg,good,result["export_sha256"])

    def test_metadata_export_historical_receipt_can_be_pruned_but_not_claimed(self):
        ident=self.create()
        s.tick(self.root,self.cfg,ident,now=DUE)
        for i in range(4):
            doc=ledger.load(self.root,self.cfg)
            ledger.add_task(doc,task_id="rotate-"+str(i),title="rotate "+str(i),repository="fixture/app")
            ledger.save(self.root,self.cfg,doc)
            r.checkpoint(self.root,self.cfg)
        dest=self.base/"historical"
        report=s.metadata_export(self.root,self.cfg,ident,dest)
        self.assertFalse(report["receipt_archive_verified"])
        self.assertFalse(report["scheduled_run_proven"])
        self.assertEqual(report["verified_archives"],1)

    def test_metadata_projection_distinguishes_loss_without_recovery_write(self):
        self.assertEqual(s.status(self.root,self.cfg,now=NOW)["metadata_status"],"metadata_not_configured")
        self.create()
        witness=s._witness_path(self.cfg)
        seal=self.vault/s.SEAL
        binding=s._binding_path(self.cfg)
        self.assertEqual(s.status(self.root,self.cfg,now=NOW)["metadata_status"],"metadata_consistent")
        for path,expected in ((self.record,"metadata_primary_missing_review"),
                              (witness,"metadata_witness_missing"),
                              (seal,"metadata_seal_missing"),
                              (binding,"metadata_binding_missing")):
            raw=path.read_bytes()
            path.unlink()
            before={p:p.read_bytes() for p in self.base.rglob("*") if p.is_file()}
            result=s.status(self.root,self.cfg,now=NOW)
            self.assertEqual(result["metadata_status"],expected)
            self.assertEqual(result["status"],"schedule_invalid")
            self.assertEqual({p:p.read_bytes() for p in self.base.rglob("*") if p.is_file()},before)
            path.write_bytes(raw)
        self.record.write_bytes(b"invalid")
        self.assertEqual(s.status(self.root,self.cfg,now=NOW)["metadata_status"],"metadata_divergent_or_invalid")

    def test_metadata_export_refuses_indirect_destination(self):
        ident=self.create()
        target=self.base/"real-export-parent"
        target.mkdir(mode=0o700)
        link=self.base/"link-export-parent"
        # A Windows runner may not grant symlink creation; the pure path gate
        # is still exercised by the other private destination fixtures.
        try:
            link.symlink_to(target,target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        with self.assertRaises(ValueError):
            s.metadata_export(self.root,self.cfg,ident,link/"bundle")
        self.assertFalse((target/"bundle").exists())


if __name__=="__main__":
    unittest.main()
