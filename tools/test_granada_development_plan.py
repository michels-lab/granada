"""Owner migration, projection and direct legacy-entrypoint negative tests."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from granada_engine import development_plan as plan, master_bridge as bridge, dispatch

ROOT=Path(__file__).resolve().parent.parent
REPO="michels-lab/FoamLens"
GE="michels-lab/granada"


class DevelopmentPlanTests(unittest.TestCase):
    def setUp(self):
        self.queue={"version":7,"items":[
            {"id":"photo","repository":REPO,"priority":"P1","execution":"ready",
             "capability":"qa","claim_status":"active"},
            {"id":"engine","repository":GE,"priority":"P0","execution":"ready",
             "capability":"implementation","claim_status":"stale"},
            {"id":"distribution","repository":"michels-lab/LouderMe-Releases","priority":"P0",
             "execution":"ready","capability":"release"}]}
        self.claims={"version":1,"reservation_mode":"disabled","claims":{
            "photo":{"task_id":"photo","repository":REPO,"owner":"private-owner"}},
            "history":[]}
        self.registry={"version":2,"authority_repository":bridge.MASTER,"projects":[
            {"repository":REPO,"role":"application"},{"repository":GE,"role":"library"},
            {"repository":"michels-lab/LouderMe-Releases","role":"distribution"}]}
        self.handoffs={"version":1,"history":[],"latest":{}}

    def report(self):
        return plan.project(self.queue,self.claims,self.registry,self.handoffs)

    def test_public_master_plan_cli_accepts_capacity_and_excluded_tasks(self):
        import contextlib
        import io
        import granada_master_plan as cli
        with patch.object(cli, "MasterCheckout") as checkout:
            checkout.return_value.read_plan.return_value = {"dispatch_allowed": False}
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli.main(["fixture", "--batch-limit", "2", "--exclude-task", "photo"]), 0)
            checkout.return_value.read_plan.assert_called_once_with(fetch=False, excluded=["photo"], batch_limit=2)
            self.assertFalse(json.loads(output.getvalue())["dispatch_allowed"])

    def test_independent_batch_uses_priority_and_never_duplicates_repository(self):
        self.queue["items"] += [
            {"id":"other-photo","repository":REPO,"priority":"P2","execution":"ready","capability":"implementation"},
            {"id":"shift","repository":"michels-lab/ShiftMe","priority":"P1","execution":"ready","capability":"implementation"}]
        self.registry["projects"].append({"repository":"michels-lab/ShiftMe","role":"application"})
        result = self.report()
        batch = result["development_batch"]
        self.assertEqual([r["id"] for r in batch["selected"]], ["engine","photo","shift"])
        self.assertEqual(batch["deferred"][0]["id"], "other-photo")
        self.assertEqual(batch["deferred"][0]["reason"], "same_repository_serialization")
        self.assertTrue(all(not r["dispatch_allowed"] and not r["write_authorization"] for r in batch["selected"]))
        from granada_engine import product_policy
        self.assertNotIn("michels-lab/ShiftMe", product_policy.SOURCE_APPS)
        self.assertIsNotNone(product_policy.blocked_reason("michels-lab/ShiftMe", self.registry))

    def test_batch_capacity_and_exclusions_do_not_block_independent_work(self):
        result = plan.project(self.queue,self.claims,self.registry,self.handoffs,batch_limit=1)
        self.assertEqual([r["id"] for r in result["development_batch"]["selected"]], ["engine"])
        self.assertEqual(result["development_batch"]["deferred"][0]["reason"], "batch_capacity")
        result = plan.project(self.queue,self.claims,self.registry,self.handoffs,excluded=["engine"],batch_limit=1)
        self.assertEqual([r["id"] for r in result["development_batch"]["selected"]], ["photo"])
        for limit in (0,7,True):
            with self.assertRaises(bridge.BridgeError):
                plan.project(self.queue,self.claims,self.registry,self.handoffs,batch_limit=limit)

    def test_existing_evidence_selects_review_instead_of_duplicate_implementation(self):
        row = {"handoff_id":"proof","task_id":"photo","repository":REPO,"status":"completed","evidence_status":"verified"}
        self.handoffs = {"version":1,"history":[row],"latest":{"photo":row}}
        batch = self.report()["development_batch"]
        self.assertEqual(batch["selected"][1]["next_action"], "review_existing_evidence")
        self.assertFalse(batch["dispatch_allowed"])

    def test_partial_handoff_is_continuation_not_fresh_implementation(self):
        row={"handoff_id":"partial","task_id":"photo","repository":REPO,
             "status":"released","evidence_status":"blocked","commits":["a"*40],
             "validations":["fixture regression"],"areas_changed":["source.py"],
             "blockers":["physical QA"],"remaining_work":["finish candidate"]}
        self.handoffs={"version":1,"history":[row],"latest":{"photo":row}}
        report=self.report()
        photo=next(r for r in report["tasks"] if r["id"]=="photo")
        self.assertTrue(photo["human_candidate"])
        self.assertTrue(photo["existing_evidence_review"])
        self.assertEqual(photo["handoff_review_reason"],"retained_partial_evidence")
        self.assertEqual(report["development_batch"]["selected"][1]["next_action"],"review_existing_evidence")
        self.assertNotIn("source.py",json.dumps(report))

    def test_explicit_no_effect_release_is_distinct_from_missing_evidence(self):
        row={"handoff_id":"release","task_id":"photo","repository":REPO,
             "status":"released","evidence_status":"blocked","commits":[],"validations":[]}
        self.handoffs={"version":1,"history":[row],"latest":{"photo":row}}
        def photo():
            return next(r for r in self.report()["tasks"] if r["id"]=="photo")
        self.assertFalse(photo()["existing_evidence_review"])
        for key,value in (("commits",None),("commits",["not-a-sha"]),
                          ("validations",[" "]),("areas_changed",{})):
            bad={**row,key:value}
            self.handoffs={"version":1,"history":[bad],"latest":{"photo":bad}}
            self.assertEqual(photo()["handoff_review_reason"],"handoff_effects_unverified")
        missing={k:v for k,v in row.items() if k!="validations"}
        self.handoffs={"version":1,"history":[missing],"latest":{"photo":missing}}
        self.assertTrue(photo()["existing_evidence_review"])

    def test_later_empty_release_cannot_hide_earlier_candidate(self):
        first={"handoff_id":"first","task_id":"photo","repository":REPO,
               "status":"released","evidence_status":"blocked","commits":["b"*40],"validations":[]}
        second={**first,"handoff_id":"second","commits":[]}
        self.handoffs={"version":1,"history":[first,second],"latest":{"photo":second}}
        photo=next(r for r in self.report()["tasks"] if r["id"]=="photo")
        self.assertEqual(photo["handoff_review_reason"],"earlier_handoff_evidence_requires_reconciliation")
        self.assertTrue(photo["human_candidate"])

    def test_queue_summary_cannot_hide_or_invent_handoff_effects(self):
        row={"handoff_id":"release","task_id":"photo","repository":REPO,
             "status":"released","evidence_status":"blocked","commits":[],"validations":[]}
        self.handoffs={"version":1,"history":[row],"latest":{"photo":row}}
        item=self.queue["items"][0]
        item["last_handoff"]={"handoff_id":"release","commits":[],"next_owner":"normalized"}
        def photo():
            return next(r for r in self.report()["tasks"] if r["id"]=="photo")
        self.assertFalse(photo()["existing_evidence_review"])
        for bad in ({"handoff_id":"old"},{"handoff_id":"release","commits":["f"*40]},
                    {"handoff_id":"release","status":"completed"},[]):
            item["last_handoff"]=bad
            self.assertEqual(photo()["handoff_review_reason"],"queue_handoff_projection_conflict")
        self.assertTrue(photo()["human_candidate"])

    def test_standby_or_unregistered_shiftme_never_enters_batch(self):
        self.queue["items"].append({"id":"shift","repository":"michels-lab/ShiftMe","priority":"P0","execution":"ready","capability":"implementation"})
        for admitted in (False, True):
            if admitted:
                self.registry["projects"].append({"repository":"michels-lab/ShiftMe","role":"application","development_admission":"standby"})
            batch=self.report()["development_batch"]
            self.assertNotIn("shift", [r["id"] for r in batch["selected"]])

    def test_history_does_not_block_human_development_and_never_dispatches(self):
        before=copy.deepcopy((self.queue,self.claims,self.registry,self.handoffs))
        out=self.report()
        self.assertEqual(out["policy"],"reservations_disabled")
        self.assertEqual([r["id"] for r in out["tasks"]],["engine","photo"])
        self.assertTrue(all(r["human_candidate"] for r in out["tasks"]))
        self.assertTrue(all(not r["eligible"] and not r["dispatch_allowed"] for r in out["tasks"]))
        self.assertEqual(out["tasks"][1]["historical_repository_records"],1)
        self.assertFalse(out["write_authorization"])
        self.assertNotIn("private-owner",json.dumps(out))
        self.assertEqual((self.queue,self.claims,self.registry,self.handoffs),before)

    def test_unknown_policy_and_invalid_claims_cannot_grant_authority(self):
        self.claims["reservation_mode"]="unexpected"
        self.claims["claims"]["photo"]=None
        out=self.report()
        self.assertEqual(out["policy"],"policy_not_verified")
        self.assertEqual(out["historical_records_status"],"review_required")
        self.assertTrue(out["tasks"][1]["human_candidate"])
        self.assertIsNone(out["tasks"][1]["historical_repository_records"])
        self.assertFalse(out["dispatch_allowed"])

    def test_registry_admission_and_handoff_review_remain_distinct(self):
        row={"handoff_id":"historical","task_id":"photo","repository":REPO,
             "status":"completed","evidence_status":"verified"}
        self.handoffs["history"]=[row]
        self.handoffs["latest"]["photo"]=row
        self.registry["projects"][1]["development_admission"]="standby"
        out=self.report()
        self.assertFalse(out["tasks"][0]["human_candidate"])
        self.assertTrue(out["tasks"][1]["human_candidate"])
        self.assertTrue(out["tasks"][1]["existing_evidence_review"])
        self.assertTrue(out["tasks"][1]["live_git_review_required"])
        self.assertFalse(out["tasks"][1]["eligible"])

    def test_handoff_inventory_mismatch_fails_without_guessing(self):
        row={"handoff_id":"historical","task_id":"photo","repository":REPO}
        self.handoffs["history"]=[row]
        self.handoffs["latest"]["photo"]={**row,"repository":GE}
        with self.assertRaises(bridge.BridgeError):
            self.report()
        self.handoffs["latest"]["photo"]=row
        self.handoffs["history"].append(row)
        with self.assertRaises(bridge.BridgeError):
            self.report()

    def test_wrapper_holds_before_subprocess_even_with_legacy_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            directory=root/".michelslab"
            directory.mkdir()
            (directory/"task-claims.json").write_text(json.dumps(self.claims),encoding="utf-8")
            with patch.object(dispatch.quiet_process,"run") as run:
                result=dispatch.Reservation(root).claim("photo",owner="fixture",role="qa",branch="candidate")
                self.assertFalse(result.ok)
                self.assertFalse(dispatch.Reservation(root).heartbeat("photo",owner="fixture").ok)
                run.assert_not_called()

    def test_imported_script_holds_real_subprocess_and_preserves_history(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            tools=root/"tools"
            tools.mkdir()
            for name in ("manage_task_claims.py","manage_task_handoffs.py"):
                shutil.copy(ROOT/"tools"/name,tools/name)
            directory=root/".michelslab"
            directory.mkdir()
            path=directory/"task-claims.json"
            raw=json.dumps(self.claims).encode("utf-8")
            path.write_bytes(raw)
            for argv in (["claim","photo","--owner","fixture"],["heartbeat","photo","--owner","fixture"]):
                result=subprocess.run([sys.executable,"-B",str(tools/"manage_task_claims.py"),*argv],
                                      capture_output=True,text=True,timeout=20)
                self.assertNotEqual(result.returncode,0)
                self.assertIn("Reservations disabled",result.stderr)
                self.assertEqual(path.read_bytes(),raw)

    def test_stale_or_missing_latest_cannot_reopen_completed_work(self):
        older={"handoff_id":"older","task_id":"photo","repository":REPO,
               "status":"released","evidence_status":"blocked"}
        newer={**older,"handoff_id":"newer","status":"completed","evidence_status":"verified"}
        self.handoffs["history"]=[older,newer]
        for latest in ({"photo":older},{}):
            self.handoffs["latest"]=latest
            with self.assertRaisesRegex(bridge.BridgeError,"final history"):
                self.report()
        self.handoffs["latest"]={"photo":newer}
        out=self.report()
        self.assertTrue(next(row for row in out["tasks"] if row["id"]=="photo")["existing_evidence_review"])

    def test_task_identity_cannot_change_repository_in_history(self):
        row={"handoff_id":"original","task_id":"photo","repository":REPO}
        moved={**row,"handoff_id":"moved","repository":GE}
        self.handoffs={"version":1,"history":[row,moved],"latest":{"photo":moved}}
        with self.assertRaisesRegex(bridge.BridgeError,"repository identity changed"):
            self.report()

if __name__=="__main__":
    unittest.main()
