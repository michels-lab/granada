"""Dashboard regression tests: no provider, network or real ledger mutation."""
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import granada_dashboard as dashboard
from granada_engine import control


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.run = self.root / "real-candidates" / "real-test"
        self.state = self.run / "state"
        (self.state / "sessions").mkdir(parents=True)
        self.write(self.run / "config.json", {"state_dir": str(self.state), "engine": {"max_developers": 1},
                                            "providers": [{"api_key": "private-key-not-for-ui"}]})
        self.write(self.state / "state.json", {"mode": "running", "pid": 1234, "counters": {"rotations": 2}})
        self.write(self.state / "queue.json", {"items": [{"id": "job", "repository": "lab/app", "state": "running", "session_id": "worker",
            "native_target": "src/a.js", "native_extra_targets": ["src/b.js"], "attempts": 1,
            "max_attempts": 3, "brief": "private-brief-not-for-ui", "verify_command": ["private-command-not-for-ui"]}]})
        self.write(self.state / "sessions" / "worker.json", {"id": "worker", "task_id": "job", "state": "running",
            "pid": 1235, "provider": "ollama-native", "model": "qwen", "local": False, "ram_mb": 256,
            "command": ["private-command-not-for-ui"]})
        (self.state / "progress.jsonl").write_text('{"event":"session.started","task":"job"}\n{partial', encoding="utf-8")

    def write(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def test_snapshot_is_read_only_and_omits_private_fields(self):
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        with patch.object(dashboard, "pid_alive", return_value=True):
            doc = dashboard.snapshot(self.root)
        self.assertEqual(doc["counts"]["running"], 1)
        self.assertEqual(doc["tasks"][0]["targets"], ["src/a.js", "src/b.js"])
        self.assertEqual(doc["active"][0]["model"], "qwen")
        self.assertTrue(doc["active"][0]["alive"])
        self.assertEqual(doc["events"][0]["event"], "session.started")
        self.assertNotIn("private-", json.dumps(doc))
        after = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_duplicate_ledger_keys_never_project_ready(self):
        from granada_engine import ledger
        doc=ledger._empty()
        ledger.add_task(doc,task_id="one",repository="lab/app",title="one")
        path=self.state/"ledger.json"
        self.write(path,doc)
        self.assertEqual(dashboard.ledger_summary(self.state,self.root)["ready"],1)
        raw=json.dumps(doc).replace('"revision": 0','"revision": 0, "revision": 1')
        path.write_text(raw,encoding="utf-8")
        self.assertIsNone(dashboard.ledger_summary(self.state,self.root))
        self.assertEqual(path.read_text(encoding="utf-8"),raw)

    def test_pending_promotion_is_visible_without_private_intent(self):
        from granada_engine import ledger
        doc=ledger._empty()
        ledger.add_task(doc,task_id="one",repository="lab/app",title="one")
        self.write(self.state/"ledger.json",doc)
        marker=self.state/"promotion-intent.json"
        marker.write_text('{"private":"do not expose"}',encoding="utf-8")
        before=marker.read_bytes()
        snapshot=dashboard.snapshot(self.root)
        self.assertIsNone(snapshot["ledger"])
        self.assertEqual(snapshot["coordination"]["promotion"]["state"],"recovery_required")
        self.assertFalse(snapshot["coordination"]["promotion"]["dispatch_allowed"])
        self.assertNotIn("do not expose",json.dumps(snapshot))
        self.assertEqual(marker.read_bytes(),before)

    def test_quarantine_or_managed_state_never_enters_legacy_campaign_selector(self):
        marker = self.run / ".granada-recovery-review.json"
        self.write(marker, {"status": "review_ready"})
        self.assertEqual(dashboard.discover(self.root), {})
        marker.unlink()
        self.write(self.state / ".granada-profile.json", {"schema": 1})
        self.assertEqual(dashboard.discover(self.root), {})

    def test_recovery_projection_reads_only_explicit_external_profile(self):
        from granada_engine import config, recovery_profile, ledger, state_recovery
        import os
        with tempfile.TemporaryDirectory() as outside:
            base = Path(outside).resolve()
            source = base / "repo"
            source.mkdir()
            cfg = config.default_config()
            cfg["worktree_root"] = str(base / "jobs")
            result = recovery_profile.create(source, cfg, base / "profile", base / "vault")
            path = Path(result["config"])
            live = config.load(source, path)
            doc = ledger.load(source, live)
            ledger.add_task(doc, task_id="private-task", title="private-title", repository="fixture/app")
            ledger.save(source, live, doc)
            state_recovery.checkpoint(source, live)
            before = {p: p.read_bytes() for p in base.rglob("*") if p.is_file()}
            projection = dashboard.recovery_projection(path)
            self.assertEqual(projection["status"], "protected")
            self.assertEqual(projection["verified_generations"], 2)
            self.assertFalse(projection["dispatch_allowed"])
            self.assertTrue(projection["historical_only"])
            raw = json.dumps(projection)
            self.assertNotIn("private-task", raw)
            self.assertNotIn("private-title", raw)
            self.assertNotIn(str(base), raw)
            self.assertEqual({p: p.read_bytes() for p in base.rglob("*") if p.is_file()}, before)
            (base / "vault" / recovery_profile.ANCHOR).unlink()
            self.assertEqual(dashboard.recovery_projection(path)["status"], "recovery_required")
            self.assertEqual(dashboard.recovery_projection(None)["status"], "not_configured")

    def test_schedule_projection_pending_never_implies_scheduler_or_authority(self):
        from granada_engine import config, recovery_profile, checkpoint_schedule, state_recovery
        from granada_engine.store import save_json
        import time as clock
        with tempfile.TemporaryDirectory() as outside:
            base=Path(outside).resolve()
            source=base/"repo"
            source.mkdir()
            cfg=config.default_config()
            cfg["worktree_root"]=str(base/"jobs")
            made=recovery_profile.create(source,cfg,base/"profile",base/"vault")
            path=Path(made["config"])
            live=config.load(source,path)
            now=int(clock.time())-1800
            ident=checkpoint_schedule.create(source,live,15,now=now)["schedule_id"]
            with patch.object(state_recovery,"_checkpoint_locked",side_effect=OSError("fixture")):
                checkpoint_schedule.tick(source,live,ident,now=now+900)
            before={p:p.read_bytes() for p in base.rglob("*") if p.is_file()}
            with patch.object(dashboard.config_module,"ROOT",source):
                projection=dashboard.recovery_projection(path)
            self.assertTrue(projection["checkpoint_current"])
            self.assertEqual(projection["status"],"schedule_pending_review")
            schedule=projection["schedule"]
            self.assertFalse(schedule["os_registration_verified"])
            self.assertFalse(schedule["dispatch_allowed"])
            self.assertFalse(schedule["automatic_retry_allowed"])
            self.assertNotIn(ident,json.dumps(projection))
            self.assertNotIn(str(base),json.dumps(projection))
            self.assertEqual({p:p.read_bytes() for p in base.rglob("*") if p.is_file()},before)

    def test_schedule_metadata_projection_missing_primary_is_read_only_and_redacted(self):
        from granada_engine import config, recovery_profile, checkpoint_schedule, state_recovery
        from granada_engine.store import save_json
        import time as clock
        with tempfile.TemporaryDirectory() as outside:
            base=Path(outside).resolve()
            source=base/"repo"
            source.mkdir()
            cfg=config.default_config()
            cfg["worktree_root"]=str(base/"jobs")
            made=recovery_profile.create(source,cfg,base/"profile",base/"vault")
            path=Path(made["config"])
            live=config.load(source,path)
            now=int(clock.time())-1800
            ident=checkpoint_schedule.create(source,live,15,now=now)["schedule_id"]
            (Path(live["recovery_vault"])/checkpoint_schedule.RECORD).unlink()
            before={p:p.read_bytes() for p in base.rglob("*") if p.is_file()}
            with patch.object(dashboard.config_module,"ROOT",source):
                projection=dashboard.recovery_projection(path)
            self.assertTrue(projection["checkpoint_current"])
            self.assertEqual(projection["status"],"schedule_invalid")
            schedule=projection["schedule"]
            self.assertEqual(schedule["metadata_status"],"metadata_primary_missing_review")
            self.assertFalse(schedule["os_registration_verified"])
            self.assertFalse(schedule["dispatch_allowed"])
            self.assertFalse(schedule["automatic_retry_allowed"])
            self.assertNotIn(ident,json.dumps(projection))
            self.assertNotIn(str(base),json.dumps(projection))
            self.assertEqual({p:p.read_bytes() for p in base.rglob("*") if p.is_file()},before)


    def test_process_cohort_dashboard_projection_is_redacted_and_read_only(self):
        from granada_engine import config,recovery_profile,state_recovery,process_cohort as c,runtime_journals as j
        from granada_engine.supervisor import LAB
        from test_granada_process_cohort import Reader,SELECTOR,STAMP
        from granada_engine.store import save_json
        with tempfile.TemporaryDirectory() as outside:
            base=Path(outside).resolve()
            source=base/"repo"
            source.mkdir()
            cfg=config.default_config()
            cfg["worktree_root"]=str(base/"jobs")
            made=recovery_profile.create(source,cfg,base/"profile",base/"vault")
            config_path=Path(made["config"])
            live=config.load(source,config_path)
            runtime=base/"runtime"
            runtime.mkdir(mode=0o700)
            c.initialize(SELECTOR,runtime/c.NAME,hostname=LAB,
                         reader=Reader({101:1,102:101},{101:1000,102:1001}),now=STAMP)
            c.sample(SELECTOR,runtime/c.NAME,hostname=LAB,reader=Reader({},{}),now=STAMP)
            preview=j.external_preview(source,live,runtime)
            raw=json.loads(config_path.read_text(encoding="utf-8"))
            raw["external_recovery_sources"]=[{"id":"a"*32,"path":str(runtime),
                    "initial_digest":preview["source_digest"]}]
            save_json(config_path,raw)
            live=config.load(source,config_path)
            state_recovery.checkpoint(source,live)
            before={p:p.read_bytes() for p in base.rglob("*") if p.is_file()}
            with patch.object(dashboard.config_module,"ROOT",source):
                result=dashboard.recovery_projection(config_path)
            self.assertEqual(result["status"],"runtime_review_required")
            self.assertEqual(result["external_process_cohort_count"],1)
            self.assertEqual(result["external_process_cohort_members"],2)
            self.assertEqual(result["external_process_cohort_states"],{"known_members_not_observed":1})
            self.assertNotIn(SELECTOR["dispatch_id"],json.dumps(result))
            self.assertNotIn(str(base),json.dumps(result))
            self.assertFalse(result["dispatch_allowed"])
            self.assertEqual({p:p.read_bytes() for p in base.rglob("*") if p.is_file()},before)

    def test_unknown_campaign_cannot_select_arbitrary_path(self):
        with self.assertRaises(ValueError):
            dashboard.snapshot(self.root, "../../outside")

    def test_discovery_refuses_state_outside_root(self):
        with tempfile.TemporaryDirectory() as outside:
            self.write(self.run / "config.json", {"state_dir": outside})
            self.assertEqual(dashboard.discover(self.root), {})

    def test_dead_worker_is_not_reported_alive(self):
        with patch.object(dashboard, "pid_alive", return_value=False):
            doc = dashboard.snapshot(self.root)
        self.assertFalse(doc["engine"]["alive"])
        self.assertFalse(doc["active"][0]["alive"])
        self.assertEqual(doc["engine"]["mode"], "interrupted")
        self.assertEqual(doc["engine"]["recorded_mode"], "running")
        self.assertEqual(doc["counts"]["running"], 0)
        self.assertEqual(doc["counts"]["interrupted"], 1)
        self.assertEqual(doc["recorded_counts"]["running"], 1)
        self.assertEqual(doc["tasks"][0]["state"], "interrupted")
        self.assertEqual(doc["tasks"][0]["recorded_state"], "running")

    def test_live_engine_without_live_worker_is_not_running(self):
        with patch.object(dashboard, "pid_alive", side_effect=lambda pid: pid == 1234):
            doc = dashboard.snapshot(self.root)
        self.assertEqual(doc["engine"]["mode"], "running")
        self.assertEqual(doc["counts"]["running"], 0)
        self.assertEqual(doc["counts"]["interrupted"], 1)

    def test_missing_session_is_unconfirmed(self):
        (self.state / "sessions" / "worker.json").unlink()
        with patch.object(dashboard, "pid_alive", return_value=True):
            doc = dashboard.snapshot(self.root)
        self.assertEqual(doc["counts"]["running"], 0)
        self.assertEqual(doc["counts"]["unconfirmed"], 1)

    def test_empty_root(self):
        with tempfile.TemporaryDirectory() as empty:
            doc = dashboard.snapshot(Path(empty))
        self.assertEqual(doc["campaigns"], [])
        self.assertIsNone(doc["selected"])

    def test_history_is_bounded_and_handles_partial_line(self):
        path = self.state / "progress.jsonl"
        path.write_text("".join(json.dumps({"event": "test", "task": str(i)}) + "\n"
                                for i in range(120)) + "{partial", encoding="utf-8")
        events = dashboard.recent_events(self.state, self.root)
        self.assertLessEqual(len(events), 60)
        self.assertEqual(events[-1]["task"], "119")

    def test_snapshot_exposes_recovery_and_safe_control_capabilities(self):
        with patch.object(dashboard, "pid_alive", return_value=False):
            doc = dashboard.snapshot(self.root)
        kinds = {hint["kind"] for hint in doc["recovery"]}
        self.assertIn("engine_interrupted", kinds)
        self.assertIn("orphan_session", kinds)
        self.assertEqual(doc["control"]["actions"], ["pause", "resume"])
        self.assertEqual(doc["control"]["pending"], 0)


    def test_coordination_projection_is_read_only_and_omits_secret_fields(self):
        active = {"task_id": "photo", "repository": "michels-lab/FoamLens",
                  "phase": "review_required", "owner": "private-owner",
                  "branch": "granada/lab-x", "node_id": "lab", "base_sha": "a"*40, "target": "a.js",
                  "result": {"state": "candidate", "commit": "b"*40,
                             "exit_confirmed": True, "detail": "private-detail"}}
        self.write(self.state / "cluster-journal.json", {"version": 1, "active": active,
                   "attempted": ["photo"], "history": []})
        self.write(self.state / "supervisor-cycle.json", {"version": 1,
                   "mode": "development_supervisor_cycle",
                   "pending": {"task_id": "photo", "coordinator": "grok",
                                "request_id": "c"*32, "runtime_id":"private-runtime",
                                "repository":"michels-lab/FoamLens", "master_sha":"a"*40,
                                "quota_group":"private-grok", "created_at":"2026-12-08T19:00:00Z"},
                    "last":None, "history": [], "excluded": [],
                   "quota_holds": [{"agent": "codex", "group": "private-account",
                                    "reason": "quota_exhausted"}]})
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        result = dashboard.snapshot(self.root)["coordination"]
        self.assertEqual(result["cluster"]["next_action"], "record_exact_candidate_review")
        self.assertEqual(result["supervisor"]["quota_held_providers"], ["codex"])
        self.assertTrue(result["supervisor"]["fixture_only"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertFalse(result["cluster"]["live_worker_verified"])
        self.assertNotIn("private-", json.dumps(result))
        after = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)


    def test_coordination_reader_rejects_alias_and_changes_during_projection(self):
        import os
        from granada_engine import coordination_status, supervisor_cycle
        path=self.state/"supervisor-cycle.json"
        self.write(path,supervisor_cycle._empty(2))
        raw=path.read_bytes()
        alias=self.state/"supervisor-alias.json"
        os.link(path,alias)
        self.assertEqual(dashboard.snapshot(self.root)["coordination"]["supervisor"]["state"],"invalid")
        self.assertEqual(alias.read_bytes(),raw)
        alias.unlink()
        actual=coordination_status.supervisor
        def change(doc):
            result=actual(doc)
            if doc and path.read_bytes()==raw:
                path.write_bytes(raw+b" ")
            return result
        with patch.object(coordination_status,"supervisor",side_effect=change):
            projection=dashboard.snapshot(self.root)["coordination"]["supervisor"]
        self.assertEqual(projection["state"],"invalid")
        self.assertEqual(path.read_bytes(),raw+b" ")

    def test_single_journal_dashboard_rejects_equal_byte_replacement(self):
        from granada_engine import coordination_status, supervisor_cycle
        path=self.state/"supervisor-cycle.json"
        self.write(path,supervisor_cycle._empty(2))
        original=path.read_bytes()
        project=coordination_status.supervisor
        def replace(doc):
            out=project(doc)
            if doc:
                fresh=self.state/"replacement.tmp"
                fresh.write_bytes(original)
                fresh.replace(path)
            return out
        with patch.object(coordination_status,"supervisor",side_effect=replace):
            out=dashboard.snapshot(self.root)["coordination"]["supervisor"]
        self.assertEqual(out["state"],"invalid")
        self.assertEqual(path.read_bytes(),original)

    def test_coordination_reader_uses_specialized_byte_limit(self):
        from granada_engine import supervisor_cycle, supervisor_intent
        path=self.state/"supervisor-cycle.json"
        self.write(path,supervisor_cycle._empty(2))
        raw=path.read_bytes()
        with patch.object(supervisor_intent,"MAX_JOURNAL_BYTES",len(raw)-1):
            result=dashboard.snapshot(self.root)["coordination"]["supervisor"]
        self.assertEqual(result["state"],"invalid")
        self.assertEqual(path.read_bytes(),raw)

    def test_missing_or_corrupt_coordination_never_says_idle(self):
        result = dashboard.snapshot(self.root)["coordination"]
        self.assertEqual(result["cluster"]["state"], "not_observed")
        (self.state / "cluster-journal.json").write_text("{broken", encoding="utf-8")
        result = dashboard.snapshot(self.root)["coordination"]
        self.assertEqual(result["cluster"]["state"], "invalid")
        self.assertFalse(result["dispatch_allowed"])

    def test_request_watch_projection_is_historical_and_preserves_private_journal(self):
        path=self.state/"request-watch.json"
        self.assertEqual(dashboard.snapshot(self.root)["coordination"]["request_watch"]["state"],"not_observed")
        doc={"schema":1,"salt":"a"*64,"selector_digest":"b"*64,"dispatch_digest":"c"*64,
             "ticks":1,"quarantined":False,"exit_seen":True,"completed_seen":True,
             "history":[{"tick":1,"at":"2026-12-08T20:00:00Z","state":"completed",
                         "liveness":"exit_reported_not_authorized","binding":True,
                         "status":"exit_review_required"}]}
        self.write(path,doc)
        before=path.read_bytes()
        result=dashboard.snapshot(self.root)["coordination"]["request_watch"]
        self.assertEqual(result["state"],"watch_exit_review")
        self.assertFalse(result["provider_root_verified"])
        self.assertFalse(result["os_identity_verified"])
        self.assertEqual(result["last_liveness"],"exit_reported_not_authorized")
        self.assertTrue(result["native_request_completion_recorded"])
        self.assertFalse(result["live_worker_verified"])
        self.assertFalse(result["exit_confirmed"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertNotIn(doc["salt"],json.dumps(result))
        self.assertNotIn("2026-12-08T20:00:00Z",json.dumps(result))
        self.assertFalse(result["selector_binding_verified"])
        self.assertEqual(before,path.read_bytes())
        doc["exit_seen"]=False
        self.write(path,doc)
        self.assertEqual(dashboard.snapshot(self.root)["coordination"]["request_watch"]["state"],"invalid")

    def test_campaign_projection_only_exposes_historical_slots(self):
        path=self.state/"request-campaign.json"
        doc={"schema":1,"fingerprint":"a"*64,"cursor":1,"steps":3,
             "slots":[{"state":"exit_review","ticks":1},{"state":"observed","ticks":2}]}
        self.write(path,doc)
        before=path.read_bytes()
        result=dashboard.snapshot(self.root)["coordination"]["request_campaign"]
        self.assertEqual(result["state"],"campaign_integrity_review")
        self.assertFalse(result["slot_structure_verified"])
        self.assertFalse(result["manifest_binding_verified"])
        self.assertFalse(result["slot_journals_verified"])
        self.assertEqual(result["slots"][0]["state"],"exit_review")
        self.assertFalse(result["live_worker_verified"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertNotIn(doc["fingerprint"],json.dumps(result))
        self.assertEqual(path.read_bytes(),before)
        doc["slots"][1]["state"]="journal_review"
        self.write(path,doc)
        self.assertEqual(dashboard.snapshot(self.root)["coordination"]["request_campaign"]["state"],"campaign_integrity_review")
        doc["cursor"]=5
        self.write(path,doc)
        self.assertEqual(dashboard.snapshot(self.root)["coordination"]["request_campaign"]["state"],"invalid")

    def test_campaign_dashboard_reconstructs_pending_and_committed_slot_structure(self):
        from granada_engine import orca_campaign_watch as campaign, orca_request_watch as watch
        from test_granada_runtime_recovery import watch_doc
        path=self.state/"request-campaign.json"
        slot=self.state/"request-slot-1.json"
        doc={"schema":1,"fingerprint":"d"*64,"cursor":0,"steps":1,
             "slots":[{"state":"observed","ticks":1}],"inflight":None}
        first=watch_doc()
        doc["slots"][0]["journal_digest"]=watch.snapshot_digest(first)
        self.write(path,doc)
        self.write(slot,first)
        def observe():
            before={p.name:p.read_bytes() for p in self.state.glob("request-*.json")}
            report=dashboard.snapshot(self.root)["coordination"]["request_campaign"]
            self.assertEqual(before,{p.name:p.read_bytes() for p in self.state.glob("request-*.json")})
            self.assertFalse(report["dispatch_allowed"])
            self.assertFalse(report["manifest_binding_verified"])
            self.assertFalse(report["slot_journals_verified"])
            self.assertNotIn(first["salt"],json.dumps(report))
            return report
        self.assertEqual(observe()["state"],"campaign_history")
        self.assertTrue(observe()["slot_structure_verified"])
        intent=campaign._intent(0,doc["slots"][0],first)
        doc["inflight"]=intent
        self.write(path,doc)
        self.assertEqual(observe()["checkpoint_proof"],"baseline_only")
        second=watch_doc(2)
        watch.seal_sample(second,intent["token"],intent["baseline"])
        self.write(slot,second)
        self.assertEqual(observe()["state"],"campaign_checkpoint_pending")
        self.assertEqual(observe()["checkpoint_proof"],"sealed_pending")
        second["history"][-1]["sample_commit"]="f"*64
        self.write(slot,second)
        self.assertEqual(observe()["state"],"campaign_integrity_review")

    def test_campaign_dashboard_rejects_equal_byte_slot_replacement(self):
        from granada_engine import coordination_status, runtime_journals as j
        from test_granada_runtime_recovery import watch_doc
        from unittest.mock import patch
        self.write(self.state/j.CAMPAIGN,{"schema":1,"fingerprint":"d"*64,"cursor":0,"steps":1,
                 "slots":[{"state":"observed","ticks":1}],"inflight":None})
        path=self.state/j.SLOTS[0]
        self.write(path,watch_doc())
        original=path.read_bytes()
        real=j.validate_set
        def replace(docs):
            real(docs)
            fresh=self.state/"replacement.tmp"
            fresh.write_bytes(original)
            fresh.replace(path)
        with patch.object(j,"validate_set",side_effect=replace):
            out=coordination_status.request_campaign_snapshot(self.state)
        self.assertEqual(out["state"],"campaign_integrity_review")
        self.assertFalse(out["slot_structure_verified"])
        self.assertEqual(path.read_bytes(),original)

    def test_campaign_dashboard_refuses_orphan_unknown_or_changed_inventory(self):
        from granada_engine import coordination_status
        path=self.state/"request-slot-1.json"
        path.write_bytes(b"private foreign")
        report=dashboard.snapshot(self.root)["coordination"]["request_campaign"]
        self.assertEqual(report["state"],"campaign_integrity_review")
        self.assertNotIn("private foreign",json.dumps(report))
        path.unlink()
        summary=self.state/"request-campaign.json"
        self.write(summary,{"schema":1,"fingerprint":"a"*64,"cursor":0,"steps":0,
                            "slots":[{"state":"unobserved","ticks":0}],"inflight":None})
        from granada_engine import runtime_journals
        from unittest.mock import patch
        real=runtime_journals.slot_inventory
        calls=[]
        def competing(*args,**kwargs):
            calls.append(1)
            if len(calls)==3:
                path.write_bytes(b"foreign")
            return real(*args,**kwargs)
        with patch.object(runtime_journals,"slot_inventory",side_effect=competing):
            self.assertEqual(coordination_status.request_campaign_snapshot(self.state)["state"],
                             "campaign_integrity_review")
        self.assertEqual(path.read_bytes(),b"foreign")

    def test_current_lab_advisories_project_without_legacy_authority(self):
        import test_granada_lab_evidence_review as bundle_fx
        from granada_engine import coordination_status
        doc=bundle_fx.bundle()
        master=doc["master"]
        master.pop("active_reservations")
        master.update(reservation_mode="disabled",legacy_launches_disabled=True,
                      human_candidates=1,historical_reservation_records=None,
                      historical_records_status="review_required",pending_legacy_transaction="present")
        out=coordination_status.lab_bundle(doc,now=bundle_fx.NOW)
        self.assertTrue(out["master_structural_checks"])
        self.assertEqual(out["master_advisories"],["historical_reservation_records_require_review",
                                                  "legacy_transaction_requires_review"])
        self.assertFalse(out["dispatch_allowed"])
        master["historical_reservation_records"]=0
        master.pop("historical_records_status")
        master.pop("pending_legacy_transaction")
        out=coordination_status.lab_bundle(doc,now=bundle_fx.NOW)
        self.assertFalse(out["master_structural_checks"])
        self.assertIn("master_authority_review",out["review_categories"])

    def test_campaign_and_watch_projection_reject_contradictory_counters(self):
        campaign={"schema":1,"fingerprint":"a"*64,"cursor":0,"steps":0,
                  "slots":[{"state":"observed","ticks":1}]}
        self.write(self.state/"request-campaign.json",campaign)
        watch={"schema":1,"salt":"a"*64,"selector_digest":"b"*64,"dispatch_digest":"c"*64,
               "ticks":1,"quarantined":True,"exit_seen":False,"completed_seen":True,
               "history":[{"tick":1,"at":"2026-12-08T20:00:00Z","state":"completed",
                           "liveness":"live","binding":True,"status":"correlated"}]}
        self.write(self.state/"request-watch.json",watch)
        before={p:p.read_bytes() for p in self.state.glob("request-*.json")}
        result=dashboard.snapshot(self.root)["coordination"]
        self.assertEqual(result["request_campaign"]["state"],"invalid")
        self.assertEqual(result["request_watch"]["state"],"invalid")
        self.assertEqual(before,{p:p.read_bytes() for p in self.state.glob("request-*.json")})

    def test_provider_inventory_projection_is_read_only_and_not_readiness(self):
        import test_granada_lab_provider_probe as fixture
        path=self.state/"provider-observation.json"
        doc,_,_=fixture.observe()
        self.write(path,doc)
        before=path.read_bytes()
        result=dashboard.snapshot(self.root)["coordination"]["provider_observation"]
        self.assertEqual(result["state"],"provider_observation")
        self.assertEqual(result["local_state"],"local_prerequisites_observed")
        self.assertFalse(result["entitlement_verified"])
        self.assertFalse(result["coordinator_verified"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertTrue(result["historical_only"])
        self.assertEqual(path.read_bytes(),before)
        doc["providers"][0]["quota_verified"]=True
        self.write(path,doc)
        result=dashboard.snapshot(self.root)["coordination"]["provider_observation"]
        self.assertEqual(result["state"],"invalid")
        self.assertNotIn("providers",result)

    def test_lab_bundle_projection_is_recomputed_and_redacted(self):
        import test_granada_lab_provider_probe as provider_fx
        import test_granada_lab_evidence_review as bundle_fx
        from granada_engine import coordination_status
        doc=bundle_fx.bundle()
        report,_,_=provider_fx.observe()
        report.update(capture_runtime_correlation="matched",started_at="2026-12-08T18:00:01Z",
                      completed_at="2026-12-08T18:00:04Z")
        doc["provider_capture"]=report
        doc["provider_review"]=provider_fx.review.review(report,now=bundle_fx.NOW)
        path=self.state/"lab-preflight.json"
        self.write(path,doc)
        before=path.read_bytes()
        projected=coordination_status.lab_bundle(doc,now=bundle_fx.NOW)
        self.assertEqual(projected["state"],"lab_evidence_structural_only")
        self.assertTrue(projected["provider_structural_checks"])
        self.assertFalse(projected["authenticity_verified"])
        self.assertFalse(projected["owner_acceptance"])
        from unittest.mock import patch
        with patch.object(coordination_status,"lab_bundle",return_value=projected) as project:
            result=dashboard.snapshot(self.root)["coordination"]["lab_bundle"]
            project.assert_called_with(doc)
        self.assertEqual(result,projected)
        self.assertEqual(path.read_bytes(),before)
        for secret in ("a"*40,"a"*24,"private-model"):
            self.assertNotIn(secret,json.dumps(result))
        doc["provider_capture"]["coordinator_verified"]=True
        projected=coordination_status.lab_bundle(doc,now=bundle_fx.NOW)
        self.assertIn("provider_capture_review",projected["review_categories"])
        self.assertFalse(projected["provider_structural_checks"])

    def test_composed_evidence_projection_cannot_show_false_green_checks(self):
        import test_granada_lab_provider_probe as provider_fx
        import test_granada_lab_evidence_review as bundle_fx
        from granada_engine import coordination_status
        doc=bundle_fx.bundle()
        report,_,_=provider_fx.observe()
        report.update(capture_runtime_correlation="matched",runtime_alias="a"*24,
                      started_at="2026-12-08T18:00:01Z",completed_at="2026-12-08T18:00:04Z")
        doc.update(provider_capture=report,provider_review=provider_fx.review.review(report,now=bundle_fx.NOW),
                   budget_exhausted=False,runtime_closing={"status":"matched","runtime_alias":"a"*24,
                   "started_at":"2026-12-08T18:00:06Z","completed_at":"2026-12-08T18:00:07Z"})
        projected=coordination_status.lab_bundle(doc,now=bundle_fx.NOW)
        self.assertTrue(projected["orca_structural_checks"])
        self.assertTrue(projected["provider_structural_checks"])
        doc["runtime_closing"]["runtime_alias"]="f"*24
        report["runtime_alias"]="e"*24
        projected=coordination_status.lab_bundle(doc,now=bundle_fx.NOW)
        self.assertFalse(projected["orca_structural_checks"])
        self.assertFalse(projected["provider_structural_checks"])
        self.assertIn("runtime_capture_review",projected["review_categories"])
        self.assertIn("provider_capture_review",projected["review_categories"])
        self.assertFalse(projected["dispatch_allowed"])
        for alias in ("f"*24,"e"*24):
            self.assertNotIn(alias,json.dumps(projected))
        report["runtime_alias"]="invalid-private-value"
        # Standalone projection also rejects malformed alias rather than
        # displaying inventory from an invalid report.
        self.assertEqual(coordination_status.provider_observation(report)["state"],"invalid")

    def test_lab_bundle_missing_provider_and_corrupt_json_hold(self):
        import test_granada_lab_evidence_review as bundle_fx
        from granada_engine import coordination_status
        doc=bundle_fx.bundle()
        projected=coordination_status.lab_bundle(doc,now=bundle_fx.NOW)
        self.assertEqual(projected["state"],"lab_evidence_review_required")
        self.assertIn("provider_capture_missing",projected["review_categories"])
        path=self.state/"lab-preflight.json"
        path.write_text('{"mode":"one","mode":"two"}',encoding="utf-8")
        self.assertEqual(dashboard.snapshot(self.root)["coordination"]["lab_bundle"]["state"],"invalid")
        self.assertFalse(dashboard.snapshot(self.root)["coordination"]["lab_bundle"]["dispatch_allowed"])

    def test_dashboard_coordination_javascript_syntax(self):
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("Node required")
        html = dashboard.HTML.read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        self.assertIn('id="coordination"', html)
        self.assertIn("renderCoordination(d);", script)
        result = subprocess.run(["node", "--check", "-"], input=script,
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)


    def test_capacity_hold_is_visible_separately_from_running_workers(self):
        path=self.state/"sessions"/"held.json"
        self.write(path,{"id":"held","task_id":"other","state":"interrupted","local":True,
                         "ram_mb":4096,"capacity_hold":True,"recovery_pending":False})
        before=path.read_bytes()
        doc=dashboard.snapshot(self.root)
        self.assertEqual(doc["capacity"]["journal_reservations"],2)
        self.assertEqual(doc["capacity"]["held_reservations"],1)
        self.assertEqual(doc["capacity"]["declared_mb"],4352)
        self.assertEqual([s["id"] for s in doc["capacity_holds"]],["held"])
        self.assertEqual([s["id"] for s in doc["active"]],["worker"])
        self.assertFalse(doc["capacity"]["host_idle_verified"])
        self.assertFalse(doc["capacity"]["dispatch_allowed"])
        self.assertEqual(path.read_bytes(),before)

    def test_legacy_implicit_capacity_hold_uses_engine_policy_and_recovery_hint(self):
        self.write(self.state/"sessions"/"implicit.json",
                   {"id":"implicit","task_id":"other","state":"interrupted",
                    "launch_phase":"launch_intent","local":True,"ram_mb":4096})
        doc = dashboard.snapshot(self.root)
        self.assertTrue(doc["capacity"]["inventory_complete"])
        self.assertEqual(doc["capacity"]["held_reservations"],1)
        self.assertTrue(doc["capacity_holds"][0]["capacity_hold"])
        self.assertFalse(doc["capacity_holds"][0]["descendants_confirmed"])
        self.assertTrue(any(h["kind"]=="capacity_held" and h["id"]=="implicit" for h in doc["recovery"]))

    def test_aliased_session_inventory_is_not_a_capacity_observation(self):
        import os
        target = self.state/"sessions"/"worker.json"
        alias = self.state/"alias"
        os.link(target,alias)
        before = target.read_bytes()
        doc = dashboard.snapshot(self.root)
        self.assertFalse(doc["capacity"]["inventory_complete"])
        self.assertIsNone(doc["capacity"]["journal_reservations"])
        self.assertEqual(doc["active"],[])
        self.assertTrue(any(h["kind"]=="session_inventory_review" for h in doc["recovery"]))
        self.assertEqual(target.read_bytes(),before)
        self.assertEqual(alias.read_bytes(),before)

    def test_equal_byte_inventory_replacement_never_projects_complete(self):
        from granada_engine import sessions
        target=self.state/"sessions"/"worker.json"
        before=target.read_bytes()
        actual=sessions._snapshot_directory
        changed=[]
        def swap(*args,**kwargs):
            rows=actual(*args,**kwargs)
            if not changed:
                other=target.with_suffix(".replacement")
                other.write_bytes(before)
                other.replace(target)
                changed.append(True)
            return rows
        with patch.object(sessions,"_snapshot_directory",side_effect=swap):
            doc=dashboard.snapshot(self.root)
        self.assertFalse(doc["capacity"]["inventory_complete"])
        self.assertIsNone(doc["capacity"]["journal_reservations"])
        self.assertEqual(doc["active"],[])
        self.assertEqual(target.read_bytes(),before)

    def test_inventory_mutation_between_bookends_never_projects_complete(self):
        from granada_engine import sessions
        target = self.state/"sessions"/"worker.json"
        actual = sessions._snapshot_directory
        def changed(*args, **kwargs):
            rows = actual(*args, **kwargs)
            doc = json.loads(target.read_bytes())
            if "detail" not in doc:
                self.write(target,{**doc,"detail":"changed"})
            return rows
        with patch.object(sessions,"_snapshot_directory",side_effect=changed):
            doc=dashboard.snapshot(self.root)
        self.assertFalse(doc["capacity"]["inventory_complete"])
        self.assertIsNone(doc["capacity"]["journal_reservations"])
        self.assertEqual(doc["active"],[])

    def test_quota_projection_explains_causes_without_account_ids(self):
        from granada_engine import supervisor_cycle
        path=self.state/"supervisor-cycle.json"
        journal=supervisor_cycle._empty(2)
        journal["quota_holds"]=[
            {"agent":"grok","group":"private-account","reason":"quota_exhausted"},
            {"agent":"grok","group":"private-account","reason":"billing_required"}]
        self.write(path,journal)
        before=path.read_bytes()
        projection=dashboard.snapshot(self.root)["coordination"]["supervisor"]
        self.assertEqual(projection["provider_holds"],
                         [{"agent":"grok","reasons":["billing_required","quota_exhausted"]}])
        self.assertNotIn("private-account",json.dumps(projection))
        self.assertFalse(projection["dispatch_allowed"])
        capacity=projection["journal_capacity"]
        self.assertEqual(capacity["quota_hold_remaining"],supervisor_cycle.LIMIT-2)
        self.assertEqual(capacity["history_remaining"],supervisor_cycle.LIMIT)
        self.assertIsNone(capacity["pending_terminal_capacity"])
        self.assertFalse(capacity["new_admission_verified"])
        self.assertEqual(path.read_bytes(),before)

    def test_corrupt_or_truncated_session_inventory_never_reports_free_capacity(self):
        path=self.state/"sessions"/"bad.json"
        path.write_text('{"id":"bad","id":"duplicate"}',encoding="utf-8")
        for limit in (500,1):
            with patch.object(dashboard,"MAX_SESSIONS",limit):
                doc=dashboard.snapshot(self.root)
            self.assertFalse(doc["capacity"]["inventory_complete"])
            self.assertIsNone(doc["capacity"]["journal_reservations"])
            self.assertIsNone(doc["capacity"]["declared_mb"])
        self.assertEqual(path.read_text(encoding="utf-8"),'{"id":"bad","id":"duplicate"}')

    def test_legacy_missing_resource_fields_are_not_zero_ram(self):
        self.write(self.state/"sessions"/"held.json",{"id":"held","task_id":"other",
                     "state":"interrupted","capacity_hold":True})
        doc=dashboard.snapshot(self.root)
        self.assertTrue(doc["capacity"]["inventory_complete"])
        self.assertFalse(doc["capacity"]["resource_fields_complete"])
        self.assertEqual(doc["capacity"]["held_reservations"],1)
        self.assertIsNone(doc["capacity"]["declared_mb"])


class ControlEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.run = self.root / "real-candidates" / "real-test"
        self.state = self.run / "state"
        self.state.mkdir(parents=True)
        (self.run / "config.json").write_text(json.dumps({"state_dir": str(self.state)}),
                                              encoding="utf-8")
        (self.state / "state.json").write_text(json.dumps({"mode": "running", "pid": 1}),
                                               encoding="utf-8")
        self.key = next(iter(dashboard.discover(self.root)))
        import socket
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        self.token = "test-token"
        self.server = dashboard.BoundedHTTPServer(
            ("127.0.0.1", self.port), dashboard.handler_factory(self.root, self.token, self.port))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, payload, content_type="application/json"):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(
            "POST", f"/{self.token}/api/control",
            body=json.dumps(payload), headers={"Content-Type": content_type})
        response = connection.getresponse()
        return response.status, response.read()

    def test_valid_control_writes_only_the_inbox(self):
        status, body = self.post({"action": "pause", "campaign": self.key})
        self.assertEqual(status, 202, body)
        pending = control.peek(self.state, {"state_dir": str(self.state)})
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["action"], "pause")

    def test_invalid_action_and_content_type_are_rejected(self):
        status, _ = self.post({"action": "stop", "campaign": self.key})
        self.assertEqual(status, 400)
        status, _ = self.post({"action": "pause", "campaign": self.key},
                              content_type="text/plain")
        self.assertEqual(status, 415)
        time.sleep(1.6)
        status, _ = self.post({"action": "pause", "campaign": "../../outside"})
        self.assertEqual(status, 400)
        self.assertEqual(control.peek(self.state, {"state_dir": str(self.state)}), [])

    def test_http_query_cannot_select_recovery_config_or_control_external_profile(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", f"/{self.token}/api/snapshot?recovery_config=../../private/config.json")
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        result = json.loads(response.read())["managed_recovery"]
        self.assertEqual(result["status"], "not_configured")
        self.assertFalse(result["dispatch_allowed"])
        status, _ = self.post({"action": "pause", "campaign": "../../private/profile/state"})
        self.assertEqual(status, 400)

    def test_snapshot_endpoint_stays_readable(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", f"/{self.token}/api/snapshot")
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        doc = json.loads(response.read())
        self.assertEqual(doc["control"]["actions"], ["pause", "resume"])


if __name__ == "__main__":
    unittest.main()
