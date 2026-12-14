"""Campaign watch: real durable per-request journals, fixture Orca/authority."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from granada_engine import orca_campaign_watch as campaign, orca_bound_watch as bound
from granada_engine import source_contract
from granada_engine.supervisor import LAB
import test_granada_orca_request_receipt as fx
import test_granada_orca_request_watch as watchfx


def entry(repo,task,request,native_task):
    doc={"schema":2,"task_id":task,"repository":repo,"base_sha":"a"*40,
         "brief":"private reviewed scope","changes":[{"path":"helper.py","action":"add",
             "syntax":"python","previous_blob":None}]}
    contract=source_contract.decode(doc)
    return {"contract":doc,"claim":{"task_id":task,"repository":repo,
              "owner":"granada-lab-fixture","branch":"granada/"+task,
              "claim_commit":"b"*40,"granada_contract":contract.claim_metadata()},
            "selector":{**fx.SEL,"request_id":request,"task_id":native_task}}


class CampaignTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.authority=Mock()
        self.authority.root=self.root/"master"
        self.state=self.root/"private"
        self.state.mkdir()
        self.doc={"schema":1,"entries":[
            entry("michels-lab/FoamLens","photo","11111111-1111-4111-8111-111111111111","task-photo"),
            entry("michels-lab/IG-Cleaner-Pro","history","22222222-2222-4222-8222-222222222222","task-history")]}
        self.calls=[]

    def observe(self,selector,**kwargs):
        self.calls.append(selector["task_id"])
        report,dispatch=watchfx.obs()
        report["native_task_spec_observed"]=True
        return report,dispatch

    def watcher(self,*args,**kwargs):
        return bound.watch(*args,**kwargs,observer=self.observe)

    def run_campaign(self,samples=1,watcher=None,doc=None,host=LAB):
        with patch.object(bound.binding,"_authority_check",return_value="c"*40):
            return campaign.run(self.authority,campaign.decode(doc or self.doc),self.state,
                         samples=samples,interval=15,hostname=host,
                         watcher=watcher or self.watcher,sleep=Mock())

    def test_same_byte_campaign_summary_swap_preserves_pending_sample(self):
        path=self.state/"request-campaign.json"
        def competing(*args,**kwargs):
            result=self.watcher(*args,**kwargs)
            replacement=self.state/"replacement.tmp"
            replacement.write_bytes(path.read_bytes())
            replacement.replace(path)
            return result
        with self.assertRaisesRegex(ValueError,"campaign preimage changed"):
            self.run_campaign(samples=2,watcher=competing)
        saved=json.loads(path.read_bytes())
        self.assertIsNotNone(saved["inflight"])
        self.assertEqual(saved["steps"],0)
        self.assertEqual(self.calls,["task-photo"])
        self.assertEqual(self.run_campaign()["slots"][0]["ticks"],1)
        self.assertEqual(self.calls,["task-photo"])

    def test_read_only_campaign_summary_swap_requires_review(self):
        self.run_campaign()
        path=self.state/"request-campaign.json"
        real=campaign._verify_slot
        replaced=[]
        def competing(*args,**kwargs):
            out=real(*args,**kwargs)
            if not replaced:
                other=self.state/"replacement.tmp"
                other.write_bytes(path.read_bytes())
                other.replace(path)
                replaced.append(True)
            return out
        with patch.object(campaign,"_verify_slot",side_effect=competing):
            report=campaign.review(campaign.decode(self.doc),self.state)
        self.assertFalse(report["bookends_match"])
        self.assertEqual(report["status"],"review_required")

    def test_campaign_summary_change_during_native_sample_preserved(self):
        path = self.state / "request-campaign.json"
        def competing(*args, **kwargs):
            result = self.watcher(*args, **kwargs)
            path.write_bytes(b"competing campaign update")
            return result
        with self.assertRaises(ValueError):
            self.run_campaign(samples=2, watcher=competing)
        self.assertEqual(path.read_bytes(), b"competing campaign update")
        self.assertEqual(self.calls, ["task-photo"])
        self.assertTrue((self.state / "request-slot-1.json").exists())

    def test_final_native_sample_cannot_hide_changed_independent_slot(self):
        self.run_campaign()
        slot=self.state/"request-slot-1.json"
        foreign=b"competing slot update"
        def competing(*args,**kwargs):
            result=self.watcher(*args,**kwargs)
            slot.write_bytes(foreign)
            return result
        result=self.run_campaign(watcher=competing)
        self.assertEqual(result["slots"][0]["state"],"journal_review")
        self.assertEqual(result["slots"][1]["state"],"observed")
        self.assertEqual(slot.read_bytes(),foreign)
        self.assertEqual(self.calls,["task-photo","task-history"])
        saved=json.loads((self.state/"request-campaign.json").read_bytes())
        self.assertEqual(saved["slots"][0]["state"],"journal_review")
        self.assertEqual(campaign.review(campaign.decode(self.doc),self.state)["status"],"review_required")

    def test_final_sample_cannot_adopt_valid_standalone_slot_advance(self):
        self.run_campaign()
        c,a,s=campaign.decode(self.doc)[0]
        slot=self.state/"request-slot-1.json"
        def competing(*args,**kwargs):
            result=self.watcher(*args,**kwargs)
            self.watcher(self.authority,c,a,s,slot,ticks=1,interval=15,hostname=LAB)
            return result
        result=self.run_campaign(watcher=competing)
        self.assertEqual(result["slots"][0],{"slot":1,"state":"journal_review","ticks":1})
        self.assertEqual(result["slots"][1]["ticks"],1)
        self.assertEqual(json.loads(slot.read_bytes())["ticks"],2)
        self.assertEqual(self.calls,["task-photo","task-history","task-photo"])

    def test_prior_binding_rule_covers_later_retained_sample(self):
        w=campaign.journal_module
        previous={"salt":"a"*64,"selector_digest":"b"*64,"dispatch_digest":"c"*64,
                  "completed_seen":False}
        prior=campaign._prior(previous)
        intent={"prior":prior,"ticks":2,"baseline":"d"*64}
        observed={**previous,"history":[
            {"tick":3,"status":"review_required","binding":False,"state":"pending"},
            {"tick":4,"status":"correlated","binding":True,"state":"pending_accepted"}]}
        self.assertFalse(campaign._retains_prior(intent,observed))
        observed["history"][0]["state"]="unverifiable"
        self.assertTrue(campaign._retains_prior(intent,observed))

    def test_campaign_continues_pending_exit_and_independent_slot(self):
        counts={}
        def observe(selector,**kwargs):
            task=selector["task_id"]
            self.calls.append(task)
            counts[task]=counts.get(task,0)+1
            if task=="task-photo":
                return watchfx.obs("pending_accepted" if counts[task]==1 else "completed",
                                   "exit_reported_not_authorized")
            return watchfx.obs()
        def watcher(*args,**kwargs):
            return bound.watch(*args,**kwargs,observer=observe)
        first=self.run_campaign(samples=1,watcher=watcher)
        self.assertEqual(first["slots"][0]["state"],"review_required")
        prior=json.loads((self.state/"request-slot-1.json").read_bytes())
        self.assertEqual(prior["pending_exit_tick"],1)
        self.assertFalse(prior["exit_seen"])
        following=self.run_campaign(samples=2,watcher=watcher)
        self.assertEqual(self.calls,["task-photo","task-history","task-photo"])
        self.assertEqual(following["slots"][0]["state"],"exit_review")
        self.assertEqual(following["slots"][1]["state"],"observed")
        saved=json.loads((self.state/"request-slot-1.json").read_bytes())
        self.assertEqual(saved["pending_exit_tick"],1)
        self.assertEqual(saved["dispatch_digest"],prior["dispatch_digest"])
        self.assertTrue(saved["completed_seen"])

    def test_campaign_alias_is_rejected_before_polling(self):
        self.run_campaign()
        path = self.state / "request-campaign.json"
        alias = self.state / "foreign-alias.json"
        os.link(path, alias)
        before = path.read_bytes()
        observer = Mock()
        with self.assertRaises(ValueError):
            self.run_campaign(watcher=observer)
        observer.assert_not_called()
        self.assertEqual(alias.read_bytes(), before)

    def test_manifest_alias_is_not_independent_input(self):
        path = self.state / "manifest.json"
        path.write_text(json.dumps(self.doc), encoding="utf-8")
        os.link(path, self.state / "manifest-alias.json")
        with self.assertRaises(ValueError):
            campaign.read_manifest(path)

    def test_offline_review_holds_when_slot_is_aliased(self):
        self.run_campaign()
        path = self.state / "request-slot-1.json"
        alias = self.state / "foreign-alias.json"
        os.link(path, alias)
        report = campaign.review(campaign.decode(self.doc), self.state)
        self.assertEqual(report["slots"][0]["status"], "journal_review")
        self.assertEqual(report["status"], "review_required")
        self.assertEqual(path.read_bytes(), alias.read_bytes())

    def test_campaign_preimage_checked_between_samples(self):
        path = self.state / "request-campaign.json"
        def sleep(_):
            path.write_bytes(b"foreign update")
        with patch.object(bound.binding,"_authority_check",return_value="c"*40):
            with self.assertRaises(ValueError):
                campaign.run(self.authority, campaign.decode(self.doc), self.state,
                             samples=2, interval=15, hostname=LAB, watcher=self.watcher, sleep=sleep)
        self.assertEqual(self.calls, ["task-photo"])
        self.assertEqual(path.read_bytes(), b"foreign update")

    def test_round_robin_cursor_persists_across_restarts(self):
        one=self.run_campaign()
        self.assertEqual(one["slots"][0]["ticks"],1)
        two=self.run_campaign(samples=3)
        self.assertEqual(self.calls,["task-photo","task-history","task-photo","task-history"])
        self.assertEqual([r["ticks"] for r in two["slots"]],[2,2])
        self.assertFalse(two["dispatch_allowed"])
        self.assertNotIn("private reviewed scope",json.dumps(two))
        self.assertNotIn("task-photo",(self.state/"request-campaign.json").read_text())

    def test_exit_hold_does_not_starve_other_repository(self):
        original=self.observe
        def exited(selector,**kwargs):
            if selector["task_id"]=="task-photo":
                self.calls.append("task-photo")
                report,dispatch=watchfx.obs(live="exit_reported_not_authorized")
                report["native_task_spec_observed"]=True
                return report,dispatch
            return original(selector,**kwargs)
        self.observe=exited
        result=self.run_campaign(samples=4)
        self.assertEqual(self.calls,["task-photo","task-history","task-history","task-history"])
        self.assertEqual(result["slots"][0]["state"],"exit_review")
        self.assertEqual(result["slots"][1]["ticks"],3)
        self.assertFalse(result["exit_confirmed"])

    def test_corrupt_slot_does_not_starve_independent_repository(self):
        self.run_campaign()
        path=self.state/"request-slot-1.json"
        path.write_text("{bad",encoding="utf-8")
        result=self.run_campaign(samples=3)
        self.assertEqual(result["slots"][0]["state"],"journal_review")
        self.assertEqual(result["slots"][1]["ticks"],3)
        self.assertEqual(self.calls,["task-photo","task-history","task-history","task-history"])
        self.assertEqual(result["attempts_this_run"],3)
        self.assertEqual(path.read_text(),"{bad")

    def test_manifest_changed_or_reordered_preserves_state(self):
        self.run_campaign()
        path=self.state/"request-campaign.json"
        before=path.read_bytes()
        doc=copy.deepcopy(self.doc)
        doc["entries"].reverse()
        with self.assertRaises(ValueError):
            self.run_campaign(doc=doc)
        self.assertEqual(path.read_bytes(),before)

    def test_duplicate_request_or_repository_refused(self):
        for field in ("repository","request"):
            doc=copy.deepcopy(self.doc)
            if field=="repository":
                doc["entries"][1]=copy.deepcopy(doc["entries"][0])
            else:
                doc["entries"][1]["selector"]["request_id"]=doc["entries"][0]["selector"]["request_id"]
            with self.assertRaises(ValueError):
                campaign.decode(doc)
        self.assertFalse((self.state/"request-campaign.json").exists())

    def test_interruption_keeps_manifest_and_resumes_same_slot(self):
        fail=Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.run_campaign(watcher=fail)
        self.assertTrue((self.state/"request-campaign.json").exists())
        result=self.run_campaign(samples=2)
        self.assertEqual(self.calls,["task-photo","task-history"])
        self.assertEqual(result["total_attempts"],2)

    def test_missing_slot_journal_after_recorded_sample_holds(self):
        self.run_campaign()
        (self.state/"request-slot-1.json").unlink()
        result=self.run_campaign(samples=2)
        self.assertEqual(result["slots"][0]["state"],"journal_review")
        self.assertFalse((self.state/"request-slot-1.json").exists())

    def test_wrong_host_and_orphaned_journal_hold(self):
        with self.assertRaises(ValueError):
            self.run_campaign(host="elsewhere")
        (self.state/"request-slot-1.json").write_text("{}",encoding="utf-8")
        with self.assertRaises(ValueError):
            self.run_campaign()
        self.assertFalse((self.state/"request-campaign.json").exists())

    def test_crash_after_slot_save_recovers_without_polling_again(self):
        def interrupted(*args,**kwargs):
            self.watcher(*args,**kwargs)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_campaign(watcher=interrupted)
        self.assertEqual(self.calls,["task-photo"])
        result=self.run_campaign(samples=2)
        self.assertEqual(self.calls,["task-photo","task-history"])
        self.assertEqual([s["ticks"] for s in result["slots"]],[1,1])

    def test_exception_after_sealed_sample_commits_without_repolling(self):
        def interrupted(*args,**kwargs):
            result=self.watcher(*args,**kwargs)
            if len(self.calls)==1:
                raise OSError("fixture failure after durable publication")
            return result
        result=self.run_campaign(samples=2,watcher=interrupted)
        self.assertEqual(self.calls,["task-photo","task-history"])
        self.assertEqual([s["ticks"] for s in result["slots"]],[1,1])
        self.assertEqual([s["state"] for s in result["slots"]],["observed","observed"])
        self.assertIsNone(json.loads((self.state/"request-campaign.json").read_bytes())["inflight"])
        self.assertEqual(campaign.review(campaign.decode(self.doc),self.state)["status"],"structural_review")

    def test_exception_after_unsealed_foreign_sample_is_not_adopted(self):
        def foreign(*args,**kwargs):
            plain={k:v for k,v in kwargs.items() if k not in ("sample_token","expected_snapshot")}
            self.watcher(*args,**plain)
            raise OSError("fixture")
        result=self.run_campaign(watcher=foreign)
        self.assertEqual(result["slots"][0]["state"],"journal_review")
        self.assertEqual(result["slots"][0]["ticks"],0)
        self.assertEqual(self.calls,["task-photo"])

    def test_busy_commit_guard_preserves_intent_for_exact_reentry(self):
        from granada_engine.store import LockHeldError
        with patch.object(campaign,"_slot_guard",side_effect=LockHeldError("fixture busy")):
            with self.assertRaises(LockHeldError):
                self.run_campaign()
        before=(self.state/"request-slot-1.json").read_bytes()
        self.assertEqual(self.calls,["task-photo"])
        report=campaign.review(campaign.decode(self.doc),self.state)
        self.assertTrue(report["sample_checkpoint_pending"])
        self.assertEqual(report["slots"][0]["checkpoint_proof"],"sealed_pending")
        result=self.run_campaign(samples=2)
        self.assertEqual([s["ticks"] for s in result["slots"]],[1,1])
        self.assertEqual(self.calls,["task-photo","task-history"])
        self.assertEqual((self.state/"request-slot-1.json").read_bytes(),before)

    def test_unexpected_slot_namespace_holds_existing_campaign_before_poll(self):
        self.run_campaign()
        summary=self.state/"request-campaign.json"
        before=summary.read_bytes()
        for name in ("request-slot-3.json","request-slot-99.json","REQUEST-SLOT-2.JSON"):
            with self.subTest(name=name):
                foreign=self.state/name
                foreign.write_bytes(b"private foreign slot")
                observer=Mock()
                with self.assertRaisesRegex(ValueError,"unexpected campaign slot"):
                    self.run_campaign(watcher=observer)
                observer.assert_not_called()
                self.assertEqual(summary.read_bytes(),before)
                report=campaign.review(campaign.decode(self.doc),self.state)
                self.assertEqual(report["status"],"review_required")
                self.assertFalse(report["slot_inventory_valid"])
                self.assertNotIn(name,json.dumps(report))
                self.assertEqual(foreign.read_bytes(),b"private foreign slot")
                foreign.unlink()

    def test_new_unexpected_slot_during_native_sample_preserves_pending_proof(self):
        foreign=self.state/"request-slot-3.json"
        def competing(*args,**kwargs):
            result=self.watcher(*args,**kwargs)
            foreign.write_bytes(b"foreign")
            return result
        with self.assertRaisesRegex(ValueError,"unexpected campaign slot"):
            self.run_campaign(samples=2,watcher=competing)
        self.assertEqual(self.calls,["task-photo"])
        summary=json.loads((self.state/"request-campaign.json").read_bytes())
        self.assertEqual(summary["steps"],0)
        self.assertIsNotNone(summary["inflight"])
        self.assertEqual(foreign.read_bytes(),b"foreign")
        self.assertFalse(campaign.review(campaign.decode(self.doc),self.state)["slot_inventory_valid"])

    def test_report_without_durable_slot_is_quarantined(self):
        fake={"dispatch_allowed":False,"exit_confirmed":False,"retry_allowed":False,
              "total_ticks":1,"ticks_this_run":1,"identity_quarantined":False,
              "exit_review_required":False,"last":{"status":"correlated"}}
        result=self.run_campaign(watcher=Mock(return_value=fake))
        self.assertEqual(result["slots"][0]["state"],"journal_review")
        self.assertEqual(result["slots"][0]["ticks"],0)

    def test_terminal_slot_missing_is_review_required(self):
        def exited(selector,**kwargs):
            report,dispatch=watchfx.obs(live="exit_reported_not_authorized")
            report["native_task_spec_observed"]=True
            return report,dispatch
        self.observe=exited
        self.run_campaign()
        (self.state/"request-slot-1.json").unlink()
        result=self.run_campaign()
        self.assertEqual(result["slots"][0]["state"],"journal_review")

    def test_offline_review_preserves_files_and_reports_interruption(self):
        def interrupted(*args,**kwargs):
            self.watcher(*args,**kwargs)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_campaign(watcher=interrupted)
        before={p.name:p.read_bytes() for p in self.state.iterdir() if p.is_file()}
        report=campaign.review(campaign.decode(self.doc),self.state)
        self.assertEqual(report["slots"][0]["status"],"checkpoint_recovery_required")
        self.assertEqual(report["slots"][1]["status"],"no_sample")
        self.assertFalse(report["dispatch_allowed"])
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.state.iterdir() if p.is_file()})
        self.assertEqual(self.calls,["task-photo"])

    def test_offline_review_rejects_corrupt_slot(self):
        self.run_campaign()
        (self.state/"request-slot-1.json").write_text("{bad",encoding="utf-8")
        report=campaign.review(campaign.decode(self.doc),self.state)
        self.assertEqual(report["slots"][0]["status"],"journal_review")
        self.assertFalse(report["exit_confirmed"])

    def test_invalid_campaign_accounting_holds_all_observers(self):
        self.run_campaign()
        path=self.state/"request-campaign.json"
        good=json.loads(path.read_bytes())
        for bad in ({**good,"steps":0},{**good,"steps":100},
                    {**good,"slots":[{"state":"observed","ticks":0},good["slots"][1]]}):
            path.write_text(json.dumps(bad),encoding="utf-8")
            before=path.read_bytes()
            observer=Mock()
            with self.assertRaises(ValueError):
                self.run_campaign(watcher=observer)
            observer.assert_not_called()
            self.assertEqual(path.read_bytes(),before)

    def test_independent_out_of_order_slot_cannot_be_adopted(self):
        def interrupt(*args,**kwargs):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_campaign(watcher=interrupt)
        c,a,s=campaign.decode(self.doc)[1]
        with patch.object(bound.binding,"_authority_check",return_value="c"*40):
            self.watcher(self.authority,c,a,s,self.state/"request-slot-2.json",
                         ticks=1,interval=15,hostname=LAB)
        report=campaign.review(campaign.decode(self.doc),self.state)
        self.assertEqual(report["slots"][1]["status"],"journal_review")
        out=self.run_campaign(samples=2)
        self.assertEqual(out["slots"][1]["state"],"journal_review")
        self.assertEqual(out["slots"][0]["ticks"],2)
        self.assertEqual(self.calls,["task-history","task-photo","task-photo"])

    def test_independent_next_slot_advance_without_intent_is_not_adopted(self):
        self.run_campaign()
        c,a,s=campaign.decode(self.doc)[1]
        with patch.object(bound.binding,"_authority_check",return_value="c"*40):
            self.watcher(self.authority,c,a,s,self.state/"request-slot-2.json",
                         ticks=1,interval=15,hostname=LAB)
        raw=(self.state/"request-slot-2.json").read_bytes()
        report=campaign.review(campaign.decode(self.doc),self.state)
        self.assertEqual(report["slots"][1]["status"],"journal_review")
        out=self.run_campaign(samples=2)
        self.assertEqual(out["slots"][1]["state"],"journal_review")
        self.assertEqual((self.state/"request-slot-2.json").read_bytes(),raw)
        self.assertEqual(out["slots"][0]["ticks"],2)

    def test_interrupted_intent_does_not_adopt_standalone_sample(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_campaign(watcher=Mock(side_effect=KeyboardInterrupt))
        c,a,s=campaign.decode(self.doc)[0]
        with patch.object(bound.binding,"_authority_check",return_value="c"*40):
            self.watcher(self.authority,c,a,s,self.state/"request-slot-1.json",
                         ticks=1,interval=15,hostname=LAB)
        out=self.run_campaign(samples=2)
        self.assertEqual(out["slots"][0]["state"],"journal_review")
        self.assertEqual(out["slots"][1]["ticks"],1)

    def test_changed_baseline_prevents_observation_under_slot_lock(self):
        original=self.watcher
        def competing(*args,**kwargs):
            plain={k:v for k,v in kwargs.items() if k not in ("sample_token","expected_snapshot")}
            original(*args,**plain)
            return original(*args,**kwargs)
        out=self.run_campaign(watcher=competing)
        self.assertEqual(self.calls,["task-photo"])
        self.assertEqual(out["slots"][0]["state"],"journal_review")

    def test_summary_cannot_hide_terminal_slot(self):
        self.run_campaign()
        path=self.state/"request-campaign.json"
        doc=json.loads(path.read_bytes())
        doc["slots"][0]["state"]="review_required"
        path.write_text(json.dumps(doc),encoding="utf-8")
        out=self.run_campaign(samples=2)
        self.assertEqual(out["slots"][0]["state"],"journal_review")
        self.assertEqual(out["slots"][1]["ticks"],2)


    def test_interrupted_checkpoint_requires_complete_sample_seal(self):
        def interrupted(*args,**kwargs):
            self.watcher(*args,**kwargs)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_campaign(watcher=interrupted)
        slot=self.state/"request-slot-1.json"
        prior=json.loads(slot.read_bytes())
        for changed in ("dispatch_digest","custody_digest","sample_baseline","sample_commit"):
            bad=copy.deepcopy(prior)
            if changed in ("sample_baseline","sample_commit"):
                bad["history"][-1][changed]="f"*64
            else:
                bad[changed]="f"*64
            slot.write_text(json.dumps(bad),encoding="utf-8")
            result=campaign.review(campaign.decode(self.doc),self.state)
            self.assertEqual(result["slots"][0]["status"],"journal_review",changed)
        slot.write_text(json.dumps(prior),encoding="utf-8")
        self.assertEqual(campaign.review(campaign.decode(self.doc),self.state)["slots"][0]["status"],
                         "checkpoint_recovery_required")
        result=self.run_campaign(samples=2)
        self.assertEqual([s["ticks"] for s in result["slots"]],[1,1])
        self.assertEqual(self.calls,["task-photo","task-history"])

    def test_legacy_nonce_only_advanced_sample_is_not_adopted(self):
        def interrupted(*args,**kwargs):
            self.watcher(*args,**kwargs)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_campaign(watcher=interrupted)
        slot=self.state/"request-slot-1.json"
        doc=json.loads(slot.read_bytes())
        del doc["history"][-1]["sample_baseline"]
        del doc["history"][-1]["sample_commit"]
        slot.write_text(json.dumps(doc),encoding="utf-8")
        self.assertEqual(campaign.review(campaign.decode(self.doc),self.state)["slots"][0]["status"],"journal_review")
        result=self.run_campaign(samples=2)
        self.assertEqual(result["slots"][0]["state"],"journal_review")
        self.assertEqual(self.calls,["task-photo","task-history"])

    def test_committed_slot_digest_blocks_resealed_same_tick_replacement(self):
        self.run_campaign()
        state=json.loads((self.state/"request-campaign.json").read_bytes())
        self.assertEqual(len(state["slots"][0]["journal_digest"]),64)
        slot=self.state/"request-slot-1.json"
        doc=json.loads(slot.read_bytes())
        doc["dispatch_digest"]="f"*64
        doc["history"][-1]["sample_commit"]=campaign.journal_module.sample_commit(doc)
        slot.write_text(json.dumps(doc),encoding="utf-8")
        result=campaign.review(campaign.decode(self.doc),self.state)
        self.assertEqual(result["slots"][0]["status"],"journal_review")
        out=self.run_campaign(samples=2)
        self.assertEqual(out["slots"][0]["state"],"journal_review")
        self.assertNotIn("journal_digest",json.dumps(out))

    def test_sample_seal_survives_bounded_history_rotation(self):
        self.run_campaign(samples=50)
        self.run_campaign(samples=4)
        doc=json.loads((self.state/"request-slot-1.json").read_bytes())
        self.assertEqual(doc["ticks"],27)
        self.assertEqual(len(doc["history"]),campaign.journal_module.MAX_HISTORY)
        self.assertEqual(doc["history"][-1]["sample_commit"],campaign.journal_module.sample_commit(doc))
        self.assertEqual(campaign.review(campaign.decode(self.doc),self.state)["status"],"structural_review")


    def test_resealed_advanced_sample_cannot_replace_previous_identity(self):
        self.run_campaign(samples=2)
        def interrupted(*args,**kwargs):
            self.watcher(*args,**kwargs)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_campaign(watcher=interrupted)
        slot=self.state/"request-slot-1.json"
        good=json.loads(slot.read_bytes())
        intent=json.loads((self.state/"request-campaign.json").read_bytes())["inflight"]
        self.assertTrue(campaign._matches_checkpoint(intent,good))
        for changed in ("dispatch_digest","salt"):
            bad=copy.deepcopy(good)
            bad[changed]="f"*64
            if changed=="salt":
                c,a,s=campaign.decode(self.doc)[0]
                bad["selector_digest"]=campaign.journal_module._selector_digest(bad["salt"],campaign._slot_identity(c,a,s))
            bad["history"][-1]["sample_commit"]=campaign.journal_module.sample_commit(bad)
            self.assertFalse(campaign._matches_checkpoint(intent,bad),changed)
            slot.write_text(json.dumps(bad),encoding="utf-8")
            self.assertEqual(campaign.review(campaign.decode(self.doc),self.state)["slots"][0]["status"],"journal_review")
        slot.write_text(json.dumps(good),encoding="utf-8")
        self.assertEqual(self.run_campaign(samples=1)["slots"][0]["ticks"],2)
        self.assertEqual(self.calls,["task-photo","task-history","task-photo"])

    def test_intent_prior_corruption_blocks_before_observer(self):
        self.run_campaign(samples=2)
        with self.assertRaises(KeyboardInterrupt):
            self.run_campaign(watcher=Mock(side_effect=KeyboardInterrupt))
        path=self.state/"request-campaign.json"
        doc=json.loads(path.read_bytes())
        doc["inflight"]["prior"]["dispatch_digest"]="f"*64
        path.write_text(json.dumps(doc),encoding="utf-8")
        observer=Mock()
        result=self.run_campaign(watcher=observer)
        observer.assert_not_called()
        self.assertEqual(result["slots"][0]["state"],"journal_review")


    def test_review_distinguishes_legacy_and_anchored_checkpoint_without_disclosing_digest(self):
        self.run_campaign()
        path=self.state/"request-campaign.json"
        current=json.loads(path.read_bytes())
        report=campaign.review(campaign.decode(self.doc),self.state)
        self.assertEqual(report["slots"][0]["checkpoint_proof"],"committed_anchor")
        self.assertEqual(report["slots"][1]["checkpoint_proof"],"no_sample")
        self.assertNotIn(current["slots"][0]["journal_digest"],json.dumps(report))
        del current["slots"][0]["journal_digest"]
        path.write_text(json.dumps(current),encoding="utf-8")
        report=campaign.review(campaign.decode(self.doc),self.state)
        self.assertEqual(report["slots"][0]["checkpoint_proof"],"legacy_unanchored")

    def test_actual_child_exit_after_sealed_slot_preserves_exact_reentry(self):
        import os
        import subprocess
        import sys
        manifest=self.root/"manifest.json"
        manifest.write_text(json.dumps(self.doc),encoding="utf-8")
        code="""import os,sys
from pathlib import Path
from unittest.mock import Mock,patch
from granada_engine import orca_campaign_watch as campaign, orca_bound_watch as bound
from granada_engine.supervisor import LAB
from test_granada_orca_request_watch import obs
authority=Mock()
authority.root=Path(sys.argv[2]).parent/"master"
def observer(selector,**kw):
    return obs()
def interrupted(*args,**kwargs):
    bound.watch(*args,**kwargs,observer=observer)
    os._exit(23)
with patch.object(bound.binding,"_authority_check",return_value="c"*40):
    campaign.run(authority,campaign.read_manifest(sys.argv[1]),sys.argv[2],
                 samples=1,interval=15,hostname=LAB,watcher=interrupted,sleep=Mock())
"""
        child=subprocess.run([sys.executable,"-B","-c",code,str(manifest),str(self.state)],
                             capture_output=True,timeout=30,
                             env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parent)))
        self.assertEqual(child.returncode,23,child.stderr)
        report=campaign.review(campaign.decode(self.doc),self.state)
        self.assertEqual(report["slots"][0]["checkpoint_proof"],"sealed_pending")
        slot=self.state/"request-slot-1.json"
        saved=slot.read_bytes()
        out=self.run_campaign(samples=2)
        self.assertEqual([s["ticks"] for s in out["slots"]],[1,1])
        self.assertEqual(self.calls,["task-history"])
        self.assertEqual(slot.read_bytes(),saved)
        self.assertFalse(out["dispatch_allowed"])
