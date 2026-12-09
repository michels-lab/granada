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

if __name__=="__main__":
    unittest.main()
