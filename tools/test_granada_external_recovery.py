"""Registered external runtime backup fixtures. No external worker or provider."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from granada_engine import config, recovery_profile as profile, state_recovery as r
from granada_engine import external_journals as ext, runtime_journals as j
from granada_engine.store import save_json, try_file_lock
from test_granada_runtime_recovery import watch_doc


class ExternalRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        legacy = config.default_config()
        legacy["worktree_root"] = str(self.base / "jobs")
        self.vault = self.base / "vault"
        made = profile.create(self.root, legacy, self.base/"profile", self.vault)
        self.cfg = config.load(self.root, Path(made["config"]))
        self.source = self.base / "runtime"
        self.source.mkdir(mode=0o700)
        save_json(self.source/j.WATCH, watch_doc())
        self.ident = "a"*32

    def register(self, source=None, ident=None):
        source = source or self.source
        preview = j.external_preview(self.root, self.cfg, source)
        self.cfg["external_recovery_sources"].append({"id": ident or self.ident,
            "path": str(source), "initial_digest": preview["source_digest"]})

    def checkpoint(self):
        return r.checkpoint(self.root, self.cfg)["generation"]

    def test_registered_source_generation_rejects_equal_byte_replacement(self):
        self.register()
        records,generation=ext.collect(self.root,self.cfg,{},with_generation=True)
        path=self.source/j.WATCH
        before=path.read_bytes()
        fresh=self.source/"replacement.tmp"
        fresh.write_bytes(before)
        fresh.replace(path)
        with self.assertRaisesRegex(ValueError,"generation changed"):
            ext.verify_generation(self.root,self.cfg,generation)
        self.assertEqual(path.read_bytes(),before)
        self.assertTrue(records)

    def test_external_preview_withholds_changed_source_after_projection(self):
        from unittest.mock import patch
        path=self.source/j.WATCH
        before=path.read_bytes()
        real=j.projection
        def replace(docs):
            result=real(docs)
            fresh=self.source/"replacement.tmp"
            fresh.write_bytes(before)
            fresh.replace(path)
            return result
        with patch.object(j,"projection",side_effect=replace):
            with self.assertRaisesRegex(ValueError,"generation changed"):
                j.external_preview(self.root,self.cfg,self.source)
        self.assertEqual(path.read_bytes(),before)

    def test_external_replacement_after_publication_does_not_advance_anchor(self):
        from unittest.mock import patch
        self.register()
        first=self.checkpoint()
        anchor=self.vault/profile.ANCHOR
        anchor_before=anchor.read_bytes()
        retained={p.name:p.read_bytes() for p in self.vault.glob("generation-*.json")}
        save_json(self.source/j.WATCH,watch_doc(2))
        source=self.source/j.WATCH
        before=source.read_bytes()
        original=r._write_generation
        def late_change(*args,**kwargs):
            target=original(*args,**kwargs)
            replacement=self.source/"replacement.tmp"
            replacement.write_bytes(before)
            replacement.replace(source)
            return target
        with patch.object(r,"_write_generation",side_effect=late_change):
            with self.assertRaisesRegex(ValueError,"primary changed after checkpoint"):
                self.checkpoint()
        self.assertTrue((self.vault/first).exists())
        after={p.name:p.read_bytes() for p in self.vault.glob("generation-*.json")}
        self.assertEqual(len(after),len(retained)+1)
        self.assertEqual({name:after[name] for name in retained},retained)
        self.assertEqual(anchor.read_bytes(),anchor_before)
        self.assertEqual(source.read_bytes(),before)

    def test_registered_source_roundtrip_two_generations_no_private_inputs(self):
        (self.source/"manifest.json").write_text("private credentials",encoding="utf-8")
        self.register()
        first = self.checkpoint()
        save_json(self.source/j.WATCH,watch_doc(2))
        second = self.checkpoint()
        self.assertNotEqual(first, second)
        records = r._decode(self.vault/second,self.cfg["recovery_profile_id"])
        prefix = "external/"+self.ident+"/"
        self.assertEqual(records[prefix+j.WATCH],(self.source/j.WATCH).read_bytes())
        self.assertNotIn(prefix+"manifest.json",records)
        binding = json.loads(records[prefix+ext.BINDING])
        self.assertNotIn(str(self.source),json.dumps(binding))
        review=self.base/"review"
        r.restore_review(self.root,self.cfg,second,review)
        self.assertEqual((review/"data"/prefix/j.WATCH).read_bytes(),records[prefix+j.WATCH])
        self.assertTrue((review/r.REVIEW_MARKER).exists())
        result=profile.status(self.root,self.cfg)
        self.assertTrue(result["checkpoint_current"])
        self.assertEqual(result["status"],"runtime_review_required")
        self.assertEqual(result["external_source_count"],1)
        self.assertEqual(r.preview(self.root,self.cfg,second)["external"]["matching"],3)
        self.assertEqual(result["external_unclassified_count"],1)
        self.assertEqual(r.verify_review(self.root,self.cfg,review,generation=second)["status"],"review_bytes_verified")

    def put_result_pair(self,source):
        import hashlib
        from granada_engine import package_result_evidence as evidence
        doc=watch_doc()
        doc.update(custody_digest="d"*64,completed_seen=True,exit_seen=True)
        doc["history"][0].update(state="completed",liveness="exit_reported_not_authorized",
                                  status="exit_review_required")
        save_json(source/j.WATCH,doc)
        proof={"envelope":"a"*64,"candidate":"b"*40,"scope":"c"*64,"master":"d"*40,
               "watch":hashlib.sha256((source/j.WATCH).read_bytes()).hexdigest(),
               "process_inventory":None,"process_reference":None,"qa":"e"*64,"handoff":None}
        return evidence.retain(source/j.RESULT,proof,recheck=lambda:None)

    def test_registered_result_archive_survives_source_loss_and_keeps_private_inputs_out(self):
        import shutil
        digest=self.put_result_pair(self.source)
        (self.source/"package-envelope.json").write_text("private brief",encoding="utf-8")
        self.register()
        name=self.checkpoint()
        report=profile.status(self.root,self.cfg)
        self.assertEqual(report["historical_package_result_count"],1)
        self.assertEqual(report["external_unclassified_count"],1)
        export=self.base/"export"
        export.mkdir(mode=0o700)
        receipt=r.export_generation(self.root,self.cfg,name,export)
        records=r._decode(export/name,self.cfg["recovery_profile_id"])
        prefix="external/"+self.ident+"/"
        self.assertIn(prefix+j.RESULT,records)
        self.assertNotIn(prefix+"package-envelope.json",records)
        shutil.rmtree(self.source)
        shutil.rmtree(self.vault)
        out=r.review_package_result(self.root,self.cfg,archive=export/name,
                   archive_sha256=receipt["archive_sha256"],result_sha256=digest)
        self.assertTrue(out["historical_qa_evidence_present"])
        self.assertFalse(out["functional_qa_verified"])
        review=self.base/"review"
        r.import_review(self.root,self.cfg,export/name,review,archive_sha256=receipt["archive_sha256"])
        self.assertEqual((review/"data"/prefix/j.RESULT).read_bytes(),records[prefix+j.RESULT])

    def test_duplicate_historical_result_is_not_independently_attributed(self):
        import hashlib
        digest=self.put_result_pair(self.source)
        other=self.base/"other"
        other.mkdir(mode=0o700)
        for name in (j.WATCH,j.RESULT):
            (other/name).write_bytes((self.source/name).read_bytes())
        self.register()
        self.register(other,"b"*32)
        name=self.checkpoint()
        opts={"archive_sha256":hashlib.sha256((self.vault/name).read_bytes()).hexdigest(),"result_sha256":digest}
        with self.assertRaisesRegex(ValueError,"missing or duplicated"):
            r.review_package_result(self.root,self.cfg,name,**opts)
        report=r.review_package_result(self.root,self.cfg,name,result_source=self.ident,**opts)
        self.assertEqual(report["matching_archive_result_copies"],2)
        self.assertTrue(report["result_source_selection_explicit"])
        self.assertTrue(report["duplicate_result_copies_observed"])
        self.assertFalse(report["dispatch_allowed"])
        self.assertNotIn(self.ident,report.values())
        self.assertNotIn("source_id",report)
        for choice in ("primary","c"*32,"../source"):
            with self.assertRaises(ValueError):
                r.review_package_result(self.root,self.cfg,name,result_source=choice,**opts)
        for report in (profile.status(self.root,self.cfg),j.read_projection(self.root,self.cfg)):
            self.assertEqual(report["historical_package_result_count"],2)
            self.assertEqual(report["cross_inventory"]["distinct_result_commitments"],1)
            self.assertEqual(report["cross_inventory"]["duplicated_result_identities"],1)
            self.assertTrue(report["cross_inventory"]["review_required"])
            self.assertFalse(report["cross_inventory"]["duplicate_workers_proven"])

    def test_result_variants_across_sources_are_preserved_not_collapsed(self):
        from granada_engine import package_result_evidence as evidence
        self.put_result_pair(self.source)
        original=(self.source/j.RESULT).read_bytes()
        proof=json.loads(original)["commitment"]
        other=self.base/"other"
        other.mkdir(mode=0o700)
        (other/j.WATCH).write_bytes((self.source/j.WATCH).read_bytes())
        alternate=evidence._encoded(evidence._document({**proof,"candidate":"f"*40}))
        (other/j.RESULT).write_bytes(alternate)
        self.register()
        self.register(other,"b"*32)
        name=self.checkpoint()
        records=r._decode(self.vault/name,self.cfg["recovery_profile_id"])
        report=j.cross_inventory_conflicts(records,r._json)
        self.assertEqual(report["distinct_result_commitments"],2)
        self.assertEqual(report["multiple_results_per_envelope"],1)
        self.assertEqual(report["watch_envelope_overlaps"],0)
        self.assertEqual(records["external/"+self.ident+"/"+j.RESULT],original)
        self.assertEqual(records["external/"+"b"*32+"/"+j.RESULT],alternate)
        variant=evidence._encoded(evidence._document({**proof,"envelope":"f"*64}))
        records["external/"+"b"*32+"/"+j.RESULT]=variant
        report=j.cross_inventory_conflicts(records,r._json)
        self.assertEqual(report["watch_envelope_overlaps"],1)
        self.assertTrue(report["review_required"])

    def test_new_source_digest_must_match_before_first_generation(self):
        self.register()
        save_json(self.source/j.WATCH,watch_doc(2))
        before=list(self.vault.glob("generation-*.json"))
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertEqual(list(self.vault.glob("generation-*.json")),before)

    def test_external_removal_config_omission_and_rollback_held(self):
        self.register()
        name=self.checkpoint()
        original=copy.deepcopy(self.cfg)
        self.cfg["external_recovery_sources"]=[]
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.cfg=original
        save_json(self.source/j.WATCH,watch_doc(2))
        name=self.checkpoint()
        save_json(self.source/j.WATCH,watch_doc())
        with self.assertRaises(ValueError):
            self.checkpoint()
        (self.source/j.WATCH).unlink()
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/name).exists())

    def test_rebinding_and_overlap_rejected(self):
        self.register()
        self.checkpoint()
        other=self.base/"other"
        other.mkdir(mode=0o700)
        save_json(other/j.WATCH,watch_doc())
        self.cfg["external_recovery_sources"][0]["path"]=str(other)
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.cfg["external_recovery_sources"][0]["path"]=str(self.source)
        self.cfg["external_recovery_sources"].append({"id":"b"*32,"path":str(self.source),
                                                    "initial_digest":"c"*64})
        with self.assertRaises(ValueError):
            self.checkpoint()

    def test_guard_busy_and_export_destination_source_are_refused(self):
        self.register()
        name=self.checkpoint()
        with try_file_lock(self.source/"request-watch.json.owner.guard"):
            with self.assertRaises(RuntimeError):
                self.checkpoint()
        with self.assertRaises(ValueError):
            r.export_generation(self.root,self.cfg,name,self.source)

    def test_invalid_external_member_paths_and_incomplete_group(self):
        self.register()
        name=self.checkpoint()
        records=r._decode(self.vault/name,self.cfg["recovery_profile_id"])
        key="external/"+self.ident+"/"+ext.BINDING
        bad=dict(records)
        bad.pop(key)
        with self.assertRaises(ValueError):
            r._validate_files(bad)
        bad=dict(records)
        bad["external/"+self.ident+"/../ledger.json"]=b"{}"
        with self.assertRaises(ValueError):
            r._validate_files(bad)

    def test_read_only_source_plan_and_runtime_status(self):
        from granada_engine import cli
        import contextlib
        import io
        cfgpath=self.base/"profile"/"config.json"
        original=cfgpath.read_bytes()
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            code=cli.main(["--root",str(self.root),"--config",str(cfgpath),
                           "state-recovery","runtime-source-plan","--source",str(self.source)])
        self.assertEqual(code,0)
        plan=json.loads(out.getvalue())
        self.assertFalse(plan["registered"])
        self.assertNotIn(str(self.source),out.getvalue())
        self.assertEqual(cfgpath.read_bytes(),original)
        self.cfg["external_recovery_sources"]=[{"id":plan["source_id"],"path":str(self.source),
                                               "initial_digest":plan["initial_digest"]}]
        self.checkpoint()
        status=j.read_projection(self.root,self.cfg)
        self.assertEqual(status["external_source_count"],1)
        self.assertEqual(status["external_journal_count"],1)
        self.assertEqual(status["status"],"runtime_review_required")
        self.assertFalse(status["dispatch_allowed"])

    def test_bounded_checkpoint_series_rotates_only_verified_changes(self):
        self.register()
        called=[]
        def pause(seconds):
            called.append(seconds)
            save_json(self.source/j.WATCH,watch_doc(len(called)+1))
        result=r.checkpoint_series(self.root,self.cfg,samples=4,interval=15,sleep=pause)
        self.assertEqual(result["status"],"series_complete")
        self.assertEqual(result["completed"],4)
        self.assertEqual(result["new_generations"],4)
        self.assertEqual(called,[15,15,15])
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),3)
        result=r.checkpoint_series(self.root,self.cfg,samples=1)
        self.assertEqual(result["unchanged"],1)
        self.assertFalse(result["dispatch_allowed"])

    def test_checkpoint_series_stops_on_missing_source_without_retry(self):
        self.register()
        called=[]
        def pause(seconds):
            called.append(seconds)
            (self.source/j.WATCH).unlink()
        result=r.checkpoint_series(self.root,self.cfg,samples=4,interval=15,sleep=pause)
        self.assertEqual(result["status"],"series_held")
        self.assertEqual(result["completed"],1)
        self.assertEqual(called,[15])
        self.assertFalse(result["retry_allowed"])
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),2)

    def test_series_guard_and_budget(self):
        self.register()
        with try_file_lock(self.vault/".checkpoint-series.lock"):
            with self.assertRaises(RuntimeError):
                r.checkpoint_series(self.root,self.cfg,samples=1)
        for samples, interval in [(True,15),(13,15),(1,1)]:
            with self.assertRaises(ValueError):
                r.checkpoint_series(self.root,self.cfg,samples=samples,interval=interval)

    def test_independent_export_review_verifies_after_source_and_vault_loss(self):
        import shutil
        self.register()
        name=self.checkpoint()
        export=self.base/"export"
        export.mkdir(mode=0o700)
        r.export_generation(self.root,self.cfg,name,export)
        shutil.rmtree(self.source)
        shutil.rmtree(self.vault)
        review=self.base/"review"
        r.import_review(self.root,self.cfg,export/name,review)
        report=r.verify_review(self.root,self.cfg,review,archive=export/name)
        self.assertEqual(report["status"],"review_bytes_verified")
        self.assertEqual(report["matching"],report["files"])
        self.assertFalse(report["activation_allowed"])
        (review/"data"/"external"/self.ident/j.WATCH).unlink()
        report=r.verify_review(self.root,self.cfg,review,archive=export/name)
        self.assertEqual(report["status"],"review_held")
        self.assertEqual(report["missing"],1)

    def test_review_verification_refuses_extra_files_and_tampered_marker(self):
        self.register()
        name=self.checkpoint()
        review=self.base/"review"
        r.restore_review(self.root,self.cfg,name,review)
        extra=review/"data"/"unexpected.json"
        extra.write_text("private unexpected")
        report=r.verify_review(self.root,self.cfg,review,generation=name)
        self.assertEqual(report["status"],"review_held")
        self.assertEqual(report["unexpected"],1)
        extra.unlink()
        marker=review/r.REVIEW_MARKER
        doc=json.loads(marker.read_text())
        doc["status"]="incomplete"
        save_json(marker,doc)
        self.assertEqual(r.verify_review(self.root,self.cfg,review,generation=name)["status"],"review_held")

    def test_external_unknown_inventory_is_explicit_not_protected(self):
        (self.source/j.WATCH).unlink()
        save_json(self.source/j.CLUSTER,{"version":1,"active":None,"attempted":[],"history":[]})
        (self.source/"private-manifest.json").write_text("excluded input")
        self.register()
        self.checkpoint()
        report=profile.status(self.root,self.cfg)
        self.assertEqual(report["status"],"external_inventory_review_required")
        self.assertEqual(report["external_unclassified_count"],1)
        self.assertTrue(report["checkpoint_current"])
        self.assertNotIn("private-manifest",json.dumps(report))

    def test_inflight_nonce_cannot_disappear_behind_higher_campaign_counter(self):
        from granada_engine import orca_campaign_watch as campaign
        (self.source/j.WATCH).unlink()
        intent=campaign._intent(0,{"ticks":0},None)
        original={"schema":1,"fingerprint":"d"*64,"cursor":0,"steps":0,
                  "slots":[{"state":"unobserved","ticks":0}],"inflight":intent}
        save_json(self.source/j.CAMPAIGN,original)
        self.register()
        prior=self.checkpoint()
        after={"schema":1,"fingerprint":"d"*64,"cursor":0,"steps":1,
               "slots":[{"state":"observed","ticks":1}],"inflight":None}
        sample=watch_doc()
        from granada_engine import orca_request_watch as watch
        watch.seal_sample(sample,"0"*64,intent["baseline"])
        save_json(self.source/j.CAMPAIGN,after)
        save_json(self.source/j.SLOTS[0],sample)
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/prior).exists())
        sample=watch_doc()
        watch.seal_sample(sample,intent["token"],intent["baseline"])
        save_json(self.source/j.SLOTS[0],sample)
        self.assertNotEqual(self.checkpoint(),prior)

    def test_external_sample_prefix_must_match_baseline(self):
        from granada_engine import orca_campaign_watch as campaign
        (self.source/j.WATCH).unlink()
        intent=campaign._intent(0,{"ticks":0},None)
        intent["prefix"]="0"*64
        save_json(self.source/j.CAMPAIGN,{"schema":1,"fingerprint":"d"*64,
                  "cursor":0,"steps":0,"slots":[{"state":"unobserved","ticks":0}],
                  "inflight":intent})
        with self.assertRaises(ValueError):
            self.register()

    def test_actual_checkpoint_process_exit_before_anchor_keeps_external_evidence(self):
        import os
        import subprocess
        import sys
        self.register()
        first=self.checkpoint()
        save_json(self.source/j.WATCH,watch_doc(2))
        code=("import os,sys,json; from pathlib import Path; "
              "from granada_engine import state_recovery as r; "
              "original=r._write_generation; "
              "r._write_generation=lambda *a,**k: (original(*a,**k),os._exit(24))[0]; "
              "r.checkpoint(Path(sys.argv[1]),json.loads(sys.argv[2]))")
        child=subprocess.run([sys.executable,"-B","-c",code,str(self.root),json.dumps(self.cfg)],
                             timeout=30,capture_output=True,
                             env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parent)))
        self.assertEqual(child.returncode,24,child.stderr)
        self.assertTrue((self.vault/first).exists())
        self.assertEqual(profile.status(self.root,self.cfg)["status"],"checkpoint_pending")
        reconciled=r.checkpoint(self.root,self.cfg)
        self.assertEqual(reconciled["status"],"unchanged")
        self.assertEqual(profile.verify(self.root,self.cfg,self.vault)["generation"],reconciled["generation"])
        records=r._decode(self.vault/reconciled["generation"],self.cfg["recovery_profile_id"])
        self.assertEqual(records["external/"+self.ident+"/"+j.WATCH],(self.source/j.WATCH).read_bytes())

    def test_checkpoint_series_stops_on_configuration_change(self):
        self.register()
        samples=[]
        enabled=[True]
        def pause(seconds):
            samples.append(seconds)
            enabled[0]=False
        report=r.checkpoint_series(self.root,self.cfg,samples=4,interval=15,
                                   sleep=pause,config_guard=lambda:enabled[0])
        self.assertEqual(report["status"],"series_held")
        self.assertEqual(report["completed"],1)
        self.assertEqual(samples,[15])

    def test_explicit_descriptors_only_managed_and_bounded(self):
        self.register()
        self.assertFalse(config.validate(self.cfg))
        legacy={**self.cfg,"managed_recovery":False}
        self.assertTrue(config.validate(legacy))
        self.cfg["external_recovery_sources"]*=2
        self.assertTrue(config.validate(self.cfg))


    def test_duplicate_terminal_across_sources_preserved_and_managed_writes_held(self):
        row={"task_id":"private-task","repository":"fixture/app","owner":"fixture-owner",
             "branch":"granada/fixture","node_id":"lab","phase":"released","handoff_sha":"a"*40}
        journal={"version":1,"active":None,"attempted":["private-task"],"history":[row]}
        state=config.state_dir(self.root,self.cfg)
        save_json(state/j.CLUSTER,journal)
        (self.source/j.WATCH).unlink()
        save_json(self.source/j.CLUSTER,journal)
        self.register()
        name=self.checkpoint()
        snapshot=r._decode(self.vault/name,self.cfg["recovery_profile_id"])
        self.assertEqual(snapshot[j.CLUSTER],snapshot["external/"+self.ident+"/"+j.CLUSTER])
        for report in (profile.status(self.root,self.cfg),j.read_projection(self.root,self.cfg)):
            self.assertEqual(report["status"],"runtime_review_required")
            collision=report["cross_inventory"]
            self.assertEqual(collision["duplicate_task_identities"],1)
            self.assertFalse(collision["duplicate_workers_proven"])
            self.assertNotIn("private-task",json.dumps(report))
        self.assertTrue(profile.status(self.root,self.cfg)["checkpoint_current"])
        with self.assertRaises(ValueError):
            profile.require_checkpoint(self.root,self.cfg)

    def test_active_repo_overlap_casefold_and_active_terminal_collision(self):
        base={"repository":"fixture/App","owner":"fixture-owner","branch":"granada/fixture","node_id":"lab"}
        def journal(task,terminal=False,repo=None):
            row={**base,"task_id":task,"phase":"released" if terminal else "claimed"}
            if repo is not None:
                row["repository"]=repo
            if terminal:
                row["handoff_sha"]="a"*40
            return json.dumps({"version":1,"active":None if terminal else row,
                    "attempted":[task],"history":[row] if terminal else []}).encode()
        records={j.CLUSTER:journal("task-one"),
                 "external/"+self.ident+"/"+j.CLUSTER:journal("task-two",repo="FIXTURE/app"),
                 "external/"+"b"*32+"/"+j.CLUSTER:journal("task-one",terminal=True)}
        result=j.cross_inventory_conflicts(records,r._json)
        self.assertEqual(result["duplicate_task_identities"],1)
        self.assertEqual(result["overlapping_active_repositories"],1)
        self.assertEqual(result["active_terminal_overlaps"],1)
        self.assertTrue(result["review_required"])
        self.assertFalse(result["dispatch_allowed"])
        records.pop("external/"+"b"*32+"/"+j.CLUSTER)
        records["external/"+self.ident+"/"+j.CLUSTER]=journal("task-two",repo="fixture/other")
        self.assertFalse(j.cross_inventory_conflicts(records,r._json)["review_required"])

    def test_process_cohort_external_checkpoint_continuity_and_missing_primary_hold(self):
        from granada_engine import process_cohort as c
        from granada_engine.supervisor import LAB
        from test_granada_process_cohort import Reader, SELECTOR, STAMP
        (self.source/j.WATCH).unlink()
        path=self.source/c.NAME
        c.initialize(SELECTOR,path,hostname=LAB,reader=Reader({101:1},{101:1000}),now=STAMP)
        first=path.read_bytes()
        self.register()
        initial=self.checkpoint()
        c.sample(SELECTOR,path,hostname=LAB,reader=Reader({101:1,102:101},{101:1000,102:1001}),now=STAMP)
        latest=self.checkpoint()
        self.assertNotEqual(initial,latest)
        records=r._decode(self.vault/latest,self.cfg["recovery_profile_id"])
        key="external/"+self.ident+"/"+c.NAME
        self.assertEqual(records[key],path.read_bytes())
        self.assertEqual(profile.status(self.root,self.cfg)["status"],"runtime_review_required")
        self.assertEqual(j.read_projection(self.root,self.cfg)["external_process_cohort_count"],1)
        before=path.read_bytes()
        path.write_bytes(first)
        with self.assertRaises(ValueError):
            self.checkpoint()
        path.write_bytes(before)
        path.unlink()
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/latest).exists())

    def test_process_cohort_writer_lock_blocks_checkpoint_and_review_stays_quarantined(self):
        from granada_engine import process_cohort as c
        from granada_engine.supervisor import LAB
        from test_granada_process_cohort import Reader, SELECTOR, STAMP
        path=self.source/c.NAME
        c.initialize(SELECTOR,path,hostname=LAB,reader=Reader({101:1},{101:1000}),now=STAMP)
        self.register()
        name=self.checkpoint()
        with try_file_lock(self.source/c.GUARD):
            with self.assertRaises(RuntimeError):
                self.checkpoint()
        review=self.base/"cohort-review"
        r.restore_review(self.root,self.cfg,name,review)
        recovered=review/"data"/"external"/self.ident/c.NAME
        self.assertEqual(c.projection(c.read(recovered))["known_members"],1)
        with self.assertRaises(ValueError):
            c.sample(SELECTOR,recovered,hostname=LAB,reader=Reader({},{}),now=STAMP)

    def test_interrupted_cohort_origin_only_is_backed_up_without_activation(self):
        from granada_engine import process_cohort as c
        from granada_engine.supervisor import LAB
        from test_granada_process_cohort import Reader, SELECTOR, STAMP
        (self.source/j.WATCH).unlink()
        path=self.source/c.NAME
        c.initialize(SELECTOR,path,hostname=LAB,reader=Reader({101:1},{101:1000}),now=STAMP)
        path.unlink()  # source first observed after an interruption or cleanup
        (self.source/c.WITNESS).unlink()
        self.register()
        name=self.checkpoint()
        records=r._decode(self.vault/name,self.cfg["recovery_profile_id"])
        self.assertIn("external/"+self.ident+"/"+c.ORIGIN,records)
        self.assertNotIn("external/"+self.ident+"/"+c.NAME,records)
        self.assertEqual(profile.status(self.root,self.cfg)["status"],"runtime_review_required")
        self.assertEqual(j.read_projection(self.root,self.cfg)["external_process_cohort_count"],1)
        with self.assertRaises(ValueError):
            c.initialize(SELECTOR,path,hostname=LAB,reader=Reader({},{}),now=STAMP)

    def test_actual_child_interrupted_after_witness_then_checkpoint_and_repair(self):
        import subprocess,sys
        from granada_engine import process_cohort as c, cohort_recovery as cr, cohort_bundle as cb
        from granada_engine.supervisor import LAB
        from test_granada_process_cohort import Reader, SELECTOR, STAMP
        (self.source/j.WATCH).unlink()
        path=self.source/c.NAME
        c.initialize(SELECTOR,path,hostname=LAB,reader=Reader({101:1},{101:1000}),now=STAMP)
        self.register()
        self.checkpoint()
        old=path.read_bytes()
        script="""import os,sys
from pathlib import Path
from granada_engine import process_cohort as c
from granada_engine.supervisor import LAB
from test_granada_process_cohort import SELECTOR,STAMP,Reader
path=Path(sys.argv[1])
original=c.save_json
def crash(target,doc,**kwargs):
    assert kwargs.get("max_bytes")==c.MAX_BYTES
    from granada_engine.store import verify_retained_state
    retained=kwargs["expected_retained"]
    assert retained[0]==target.read_bytes()
    verify_retained_state(target,c.MAX_BYTES,retained)
    published=original(target,doc,**kwargs)
    if target.name==c.WITNESS:
        verify_retained_state(target,c.MAX_BYTES,published)
        os._exit(37)
    return published
c.save_json=crash
c.sample(SELECTOR,path,hostname=LAB,reader=Reader({101:1,102:101},{101:1000,102:1001}),now=STAMP)
"""
        child=subprocess.run([sys.executable,"-B","-c",script,str(path)],
            cwd=Path(__file__).resolve().parent,capture_output=True,timeout=30)
        self.assertEqual(child.returncode,37,child.stderr)
        self.assertEqual(path.read_bytes(),old)
        self.assertEqual(c.status(path)["status"],"witness_ahead_review")
        interrupted=self.checkpoint()
        records=r._decode(self.vault/interrupted,self.cfg["recovery_profile_id"])
        prefix="external/"+self.ident+"/"
        self.assertEqual(records[prefix+c.NAME],old)
        self.assertEqual(records[prefix+c.WITNESS],path.with_name(c.WITNESS).read_bytes())
        independent=self.base/"independent"
        independent.mkdir(mode=0o700)
        bundle=independent/"cohort-review-crash.json"
        ref=cb.export(path,bundle)
        plan=cr.review(path,SELECTOR)
        result=cr.recover(path,SELECTOR,plan["review_digest"],reference_bundle=bundle,
                         reference_sha256=ref["bundle_sha256"])
        self.assertEqual(result["recovered_samples"],2)
        self.assertFalse(result["exit_confirmed"])
        self.assertNotEqual(interrupted,self.checkpoint())
        self.assertEqual(profile.status(self.root,self.cfg)["status"],"runtime_review_required")



    def test_backup_refuses_resealed_sample_with_wrong_prior_identity(self):
        from granada_engine import orca_campaign_watch as campaign, orca_request_watch as watch
        (self.source/j.WATCH).unlink()
        first=watch_doc()
        intent=campaign._intent(0,{"ticks":1},first)
        save_json(self.source/j.SLOTS[0],first)
        original={"schema":1,"fingerprint":"d"*64,"cursor":0,"steps":1,
                  "slots":[{"state":"observed","ticks":1}],"inflight":intent}
        save_json(self.source/j.CAMPAIGN,original)
        self.register()
        prior=self.checkpoint()
        sample=watch_doc(2)
        sample["dispatch_digest"]="f"*64
        watch.seal_sample(sample,intent["token"],intent["baseline"])
        save_json(self.source/j.SLOTS[0],sample)
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/prior).exists())

if __name__=="__main__":
    unittest.main()
