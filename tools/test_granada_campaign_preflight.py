"""Campaign intake with fixture authority and actual local Git base objects."""
import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from granada_engine import campaign_preflight as campaign, cli, source_contract as scope
import test_granada_source_package as package_fixture
from test_granada_lab_preflight import docs
from granada_engine import master_bridge as bridge

REPO = "michels-lab/FoamLens"
OTHER = "michels-lab/IG-Cleaner-Pro"
SHA = "a"*40


def contract(task, repo=REPO):
    return scope.PackageContract(task, repo, SHA,
           (scope.Change("source.py", "add", "python"),), "private-brief")


def snapshot():
    d = docs()
    d[bridge.QUEUE]["items"] = [
        {"id": task, "repository": repo, "priority": p, "execution": "ready",
         "claim_status": "unclaimed", "capability": "implementation"}
        for task, repo, p in (("one", REPO, "P0"), ("two", REPO, "P1"), ("other", OTHER, "P2"))]
    d[bridge.APPS]["projects"].append({"repository": OTHER, "role": "application"})
    return {"sha": SHA, "queue": d[bridge.QUEUE], "claims": d[bridge.CLAIMS],
            "registry": d[bridge.APPS], "handoffs": d[bridge.HANDOFFS]}


def proof(path, c):
    return {"base_sha": c.base_sha, "contract_sha256": c.digest, "file_count": len(c.changes)}


class CampaignTests(unittest.TestCase):
    def test_reservation_free_intake_does_not_repeat_legacy_claim_admission(self):
        s = snapshot()
        s["claims"]["reservation_mode"] = "disabled"
        s["claims"]["claims"]["one"] = {"task_id":"one","repository":REPO,"owner":"historical"}
        s["queue"]["items"][0]["claim_status"] = "active"
        s["handoffs"]["history"] = []
        with patch.object(campaign.lab_preflight,"authority_snapshot",return_value=s):
            out=campaign.plan(Mock(),[("private-path",contract("one"))],source_check=proof)
        self.assertEqual(out["reviewed_count"],1)
        self.assertEqual(out["authority_mode"],"reservation_free")
        self.assertFalse(out["actual_concurrent_writes_verified"])

    def test_partial_handoff_blocks_only_new_package_and_preserves_other_repository(self):
        s=snapshot()
        s["claims"]["reservation_mode"]="disabled"
        partial={"handoff_id":"partial","task_id":"one","repository":REPO,
                 "status":"released","evidence_status":"blocked","commits":["d"*40],
                 "validations":["fixture QA"]}
        s["handoffs"]={"version":1,"history":[partial],"latest":{"one":partial}}
        check=Mock(side_effect=proof)
        with patch.object(campaign.lab_preflight,"authority_snapshot",return_value=s):
            out=campaign.plan(Mock(),[("first",contract("one")),("other",contract("other",OTHER))],
                              source_check=check)
        self.assertEqual([r["status"] for r in out["tasks"]],["blocked","source_reviewed"])
        self.assertEqual(out["tasks"][0]["reason"],"existing evidence requires reconciliation")
        self.assertEqual(check.call_count,2)
        self.assertEqual([call.args for call in check.call_args_list],
                         [("other",contract("other",OTHER))]*2)
        self.assertFalse(out["dispatch_allowed"])

    def test_version_two_branch_observation_is_not_concurrency_clearance(self):
        s=snapshot()
        s["claims"]["reservation_mode"]="disabled"
        s["handoffs"]["history"]=[]
        c=contract("one")
        binding={"authority_mode":campaign.supervisor_authority.MODE,"repository":REPO,
                 "contract_sha256":c.digest,"base_sha":c.base_sha,"branch":"granada/one","expected_head":c.base_sha}
        check=Mock(return_value=c.source_proof())
        with patch.object(campaign.lab_preflight,"authority_snapshot",return_value=s):
            out=campaign.plan(Mock(),[("private-path",c,binding)],branch_check=check)
        self.assertEqual(check.call_count,2)
        self.assertEqual([call.args for call in check.call_args_list],
                         [("private-path",c,binding)]*2)
        self.assertTrue(out["tasks"][0]["source_bookends_match"])
        self.assertEqual(out["tasks"][0]["git_conflict_state"],"unknown")
        self.assertEqual(out["tasks"][0]["expected_head"],c.base_sha)
        self.assertFalse(out["dispatch_allowed"])

    def test_reactivated_source_review_but_not_dispatch(self):
        s=snapshot()
        repo="michels-lab/LouderMe"
        s["queue"]["items"][0]["repository"]=repo
        s["registry"]["projects"].append({"repository":repo,"role":"application"})
        with patch.object(campaign.lab_preflight,"authority_snapshot",return_value=s):
            out=campaign.plan(Mock(),[("private-path",contract("one",repo))],source_check=proof)
            self.assertEqual(out["reviewed_count"],1)
            self.assertFalse(out["dispatch_allowed"])
            s["registry"]["projects"][-1]["development_admission"]="standby"
            out=campaign.plan(Mock(),[("private-path",contract("one",repo))],source_check=proof)
            self.assertEqual(out["reviewed_count"],0)

    def test_priorities_same_repo_serial_and_no_private_brief(self):
        s = snapshot()
        with patch.object(campaign.lab_preflight, "authority_snapshot", return_value=s):
            out = campaign.plan(Mock(), [("private-path", contract("other", OTHER)),
                 ("private-path", contract("two")), ("private-path", contract("one"))],
                 source_check=proof)
        self.assertEqual([r["task_id"] for r in out["tasks"]], ["one", "two", "other"])
        self.assertEqual([r["status"] for r in out["tasks"]], ["source_reviewed", "deferred", "source_reviewed"])
        self.assertEqual(out["reviewed_count"], 2)
        self.assertNotIn("private-", json.dumps(out))
        self.assertFalse(out["dispatch_allowed"])

    def test_source_failure_does_not_starve_other_repo(self):
        def source(path, c):
            if c.task_id == "one":
                raise OSError("secret-path")
            return proof(path, c)
        with patch.object(campaign.lab_preflight, "authority_snapshot", return_value=snapshot()):
            out = campaign.plan(Mock(), [("a", contract("one")), ("b", contract("other", OTHER))],
                                source_check=source)
        self.assertEqual([r["status"] for r in out["tasks"]], ["blocked", "source_reviewed"])
        self.assertNotIn("secret-path", json.dumps(out))


    def test_late_source_movement_preserves_independent_repository(self):
        calls=[]
        def source(path,c):
            calls.append(c.task_id)
            if c.task_id=="one" and calls.count("one")==2:
                raise OSError("private remote moved")
            return proof(path,c)
        with patch.object(campaign.lab_preflight,"authority_snapshot",return_value=snapshot()):
            out=campaign.plan(Mock(),[("a",contract("one")),("b",contract("other",OTHER))],
                              source_check=source)
        self.assertEqual(calls,["one","other","one","other"])
        self.assertEqual([row["status"] for row in out["tasks"]],["blocked","source_reviewed"])
        self.assertEqual(out["tasks"][0]["reason"],"source_changed_during_campaign")
        self.assertFalse(out["tasks"][0]["source_bookends_match"])
        self.assertTrue(out["tasks"][1]["source_bookends_match"])
        self.assertEqual(out["reviewed_count"],1)
        self.assertNotIn("private remote",json.dumps(out))

    def test_same_authority_sha_with_changed_documents_withholds_all(self):
        s=snapshot()
        changed=copy.deepcopy(s)
        changed["queue"]["items"][0]["priority"]="P2"
        with patch.object(campaign.lab_preflight,"authority_snapshot",side_effect=[s,changed]):
            out=campaign.plan(Mock(),[("a",contract("one"))],source_check=proof)
        self.assertFalse(out["master_bookends_match"])
        self.assertEqual(out["reviewed_count"],0)

    def test_branch_second_pass_failure_withholds_proof_and_timestamp(self):
        s=snapshot()
        s["claims"]["reservation_mode"]="disabled"
        s["handoffs"]["history"]=[]
        c=contract("one")
        binding={"authority_mode":campaign.supervisor_authority.MODE,"repository":REPO,
                 "contract_sha256":c.digest,"base_sha":c.base_sha,"branch":"granada/one",
                 "expected_head":c.base_sha}
        check=Mock(side_effect=[c.source_proof(),campaign.CampaignError("candidate branch moved")])
        with patch.object(campaign.lab_preflight,"authority_snapshot",return_value=s):
            out=campaign.plan(Mock(),[("private-path",c,binding)],branch_check=check)
        self.assertEqual(out["reviewed_count"],0)
        row=out["tasks"][0]
        self.assertNotIn("source_proof",row)
        self.assertNotIn("source_observed_at",row)
        self.assertFalse(row["source_bookends_match"])

    def test_master_movement_invalidates_all(self):
        s = snapshot()
        moved = {**s, "sha": "b"*40}
        with patch.object(campaign.lab_preflight, "authority_snapshot", side_effect=[s, moved]):
            out = campaign.plan(Mock(), [("a", contract("one"))], source_check=proof)
        self.assertFalse(out["master_bookends_match"])
        self.assertEqual(out["reviewed_count"], 0)

    def test_claimed_scope_or_handoff_is_not_reviewed(self):
        s = snapshot()
        s["claims"]["claims"]["two"] = {"task_id":"two","repository":REPO,"owner":"external"}
        s["handoffs"]["latest"]["other"] = {"evidence_status":"verified"}
        source = Mock(side_effect=AssertionError("must not inspect"))
        with patch.object(campaign.lab_preflight, "authority_snapshot", return_value=s):
            out = campaign.plan(Mock(), [("a", contract("one")), ("b", contract("other", OTHER))],
                                source_check=source)
        self.assertEqual(out["reviewed_count"], 0)
        source.assert_not_called()

    def test_wrong_task_repo_or_source_proof(self):
        with patch.object(campaign.lab_preflight, "authority_snapshot", return_value=snapshot()):
            out = campaign.plan(Mock(), [("a", contract("one", OTHER)),
                ("b", contract("other", OTHER))], source_check=lambda p,c:{})
        self.assertEqual(out["reviewed_count"], 0)

    def test_manifest_and_cli_hold(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.json"
            row = {"checkout": temp, "contract":{"schema":2,"task_id":"one","repository":REPO,
                 "base_sha":SHA,"brief":"private-brief","changes":[{"path":"source.py",
                 "action":"add","syntax":"python","previous_blob":None}]}}
            path.write_text(json.dumps({"schema":1,"entries":[row]}), encoding="utf-8")
            self.assertEqual(campaign.read_manifest(path)[0][1].task_id, "one")
            with patch.object(campaign.bridge, "MasterCheckout"), \
                 patch.object(campaign, "plan", return_value={"dispatch_allowed":False}), \
                 redirect_stdout(io.StringIO()) as out:
                code = cli.main(["campaign-preflight","--master-checkout","unused","--manifest",str(path)])
            self.assertEqual(code, 2)
            self.assertFalse(json.loads(out.getvalue())["dispatch_allowed"])
            path.write_text(json.dumps({"schema":1,"entries":[row,row]}), encoding="utf-8")
            with self.assertRaises(campaign.CampaignError):
                campaign.read_manifest(path)


class SourceTests(unittest.TestCase):
    def test_branch_review_refuses_changed_candidate_without_mutation(self):
        app = package_fixture.PackageTests(methodName="test_three_files_and_dirty_worktree_preserved")
        self.addCleanup(app.doCleanups)
        app.setUp()
        binding={"authority_mode":campaign.supervisor_authority.MODE,
                 "repository":app.contract.repository,"contract_sha256":app.contract.digest,
                 "base_sha":app.base,"branch":"granada/fixture","expected_head":app.base}
        before=app.app.git("status","--porcelain")
        with patch.object(campaign.development_ref,"_origin",return_value=("fetch","push")), \
             patch.object(campaign.development_ref,"_remote",side_effect=[app.base,"b"*40]), \
             patch.object(campaign,"_remote",side_effect=[app.base,app.base]):
            with self.assertRaisesRegex(campaign.CampaignError,"branch_changed"):
                campaign.check_branch(app.root,app.contract,binding)
        self.assertEqual(app.app.git("status","--porcelain"),before)

    def test_real_local_base_with_remote_bookends(self):
        app = package_fixture.PackageTests(methodName="test_three_files_and_dirty_worktree_preserved")
        self.addCleanup(app.doCleanups)
        app.setUp()
        before = app.app.git("status", "--porcelain")
        with patch.object(campaign, "_remote", side_effect=[app.base,app.base]):
            out = campaign.check_source(app.root,app.contract)
        self.assertEqual(out["contract_sha256"],app.contract.digest)
        self.assertEqual(app.app.git("status","--porcelain"),before)
        with patch.object(campaign, "_remote", side_effect=[app.base,"b"*40]):
            with self.assertRaisesRegex(campaign.CampaignError,"changed_during_review"):
                campaign.check_source(app.root,app.contract)


    def test_complete_origin_set_and_source_binding_checked(self):
        app = package_fixture.PackageTests(methodName="test_three_files_and_dirty_worktree_preserved")
        self.addCleanup(app.doCleanups)
        app.setUp()
        c = app.contract
        app.app.git("remote", "set-url", "--add", "--push", "origin", "https://github.com/other/other.git")
        with patch.object(campaign, "_remote") as remote:
            with self.assertRaisesRegex(campaign.CampaignError, "origin_mismatch"):
                campaign.check_source(app.root, c)
            remote.assert_not_called()
        binding = {"authority_mode":campaign.supervisor_authority.MODE,
                   "repository":c.repository, "contract_sha256":c.digest,
                   "base_sha":"f"*40, "expected_head":"f"*40, "branch":"granada/fixture"}
        with patch.object(campaign.development_ref, "_remote") as remote:
            with self.assertRaisesRegex(campaign.CampaignError, "branch contract"):
                campaign.check_branch(app.root, c, binding)
            remote.assert_not_called()
