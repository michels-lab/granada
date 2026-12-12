"""Public custody fixtures; do not launch or connect to Orca."""
import copy
import json
import unittest
from granada_engine import orca_custody, orca_request_receipt
from granada_engine.supervisor import LAB
from test_granada_orca_request_receipt import fixture, run_payloads, SEL, DISPATCH


def complete():
    data = fixture()
    fleet = data[2]["result"]["workers"][0]
    direct = data[3]["result"]
    pty, generation = "pty:private", "01234567-1234-1234-1234-0123456789ab"
    for p in (fleet["projection"], direct["projection"]):
        p.update(dispatchId=DISPATCH, taskId=SEL["task_id"], runId=SEL["run_id"])
        p["host"]["id"] = "local"
        p["resource"].update(id="private-resource", ownerDispatchId=DISPATCH,
                             releaseState="not_requested")
    direct["dispatch"].update(assigneeHandle="private-handle", hostScope={"kind":"local","hostId":"local"},
                              processIncarnation=pty+":"+generation, task_id=SEL["task_id"])
    direct["worker"].update(agentTerminalHandle="private-handle", worktreeId="private-worktree")
    direct["terminalResource"] = dict(id="private-resource", ownerDispatchId=DISPATCH,
                                      ownershipState="owned", releaseState="not_requested",
                                      terminalHandle="private-handle", worktreeId="private-worktree")
    direct["terminal"] = dict(handle="private-handle", ptyId=pty, incarnationId=generation,
                              executionHostId="local", worktreeId="private-worktree")
    direct["observation"] = {"exactWorker":True,"status":"live"}
    return data, fleet, direct


class CustodyTests(unittest.TestCase):
    def test_complete_public_match_is_not_os_identity(self):
        data, fleet, direct = complete()
        out = orca_custody.compare(fleet, direct, DISPATCH)
        self.assertEqual(out["status"], "public_pty_matched")
        self.assertEqual(out["findings"], [])
        for k in ("provider_root_verified","os_identity_verified","exit_confirmed",
                  "dispatch_allowed","claim_mutation_allowed"):
            self.assertIs(out[k], False)
        self.assertNotIn("private", json.dumps(out))
        self.assertTrue(orca_request_receipt.observe(SEL, runner=run_payloads(data), hostname=LAB)
                        ["request_binding_observed"])

    def test_projected_handle_and_worktree_are_checked_in_both_receipt_paths(self):
        for field,finding in (("terminalHandle","custody_handle_mismatch"),
                              ("worktreeId","custody_worktree_mismatch")):
            _,fleet,direct=complete()
            fleet["projection"]["resource"][field]="other"
            self.assertIn(finding,orca_custody.compare(fleet,direct,DISPATCH)["findings"])
            self.assertIsNone(orca_custody.private_identity(fleet,direct,DISPATCH))
            _,fleet,direct=complete()
            direct["projection"]["resource"][field]="other"
            self.assertIn(finding,orca_custody.compare(fleet,direct,DISPATCH)["findings"])

    def test_competing_projected_only_handle_and_worktree_remain_conflicts(self):
        _,fleet,direct=complete()
        other={"dispatchId":"other","projection":{"resource":{"terminalHandle":"private-handle",
                   "worktreeId":"private-worktree","state":"owned"}}}
        result=orca_custody.compare_fleet([fleet,other],fleet,direct,DISPATCH)
        self.assertIn("fleet_terminal_custody_conflict",result["findings"])
        self.assertIn("fleet_worktree_custody_conflict",result["findings"])

    def test_terminal_incarnation_shared_source_helper(self):
        _,fleet,direct=complete()
        self.assertEqual(orca_custody.terminal_incarnation(direct["terminal"]),
                         direct["dispatch"]["processIncarnation"])
        for changes in ({"incarnationId":"old"},{"ptyId":None},{"ptyId":" "},{"ptyId":"x"*510}):
            self.assertIsNone(orca_custody.terminal_incarnation({**direct["terminal"],**changes}))

    def test_source_shaped_split_fleet_retains_same_custody_identity(self):
        data, fleet, direct = complete()
        expected = orca_custody.private_identity(fleet, direct, DISPATCH)
        fleet["resource"] = copy.deepcopy(direct["terminalResource"])
        fleet["agentTerminalHandle"] = direct["worker"]["agentTerminalHandle"]
        fleet["projection"]["resource"] = {"state": "owned"}
        fleet["projection"]["workspace"] = {"id": "private-worktree", "kind": "folder_or_worktree"}
        self.assertEqual(orca_custody.compare(fleet, direct, DISPATCH)["status"], "public_pty_matched")
        self.assertEqual(orca_custody.private_identity(fleet, direct, DISPATCH), expected)
        result, dispatch = orca_request_receipt.observe(SEL, runner=run_payloads(data),
                                                       hostname=LAB, _private=True)
        self.assertEqual(dispatch, DISPATCH)
        self.assertEqual(result["_custody_identity"], expected)
        self.assertFalse(result["exit_confirmed"])

    def test_split_resource_cannot_hide_a_contradictory_owner_or_release(self):
        for field, value, finding in (
                ("id", "other", "custody_resource_mismatch"),
                ("ownerDispatchId", "other", "custody_owner_mismatch"),
                ("releaseState", "released", "custody_release_state_mismatch"),
                ("ownershipState", "released", "custody_projection_state_mismatch"),
                ("terminalHandle", "other", "custody_handle_mismatch"),
                ("worktreeId", "other", "custody_worktree_mismatch")):
            _, fleet, direct = complete()
            fleet["resource"] = {**direct["terminalResource"], field: value}
            result = orca_custody.compare(fleet, direct, DISPATCH)
            self.assertIn(finding, result["findings"])
            self.assertIsNone(orca_custody.private_identity(fleet, direct, DISPATCH))

    def test_competing_source_shaped_resource_cannot_hide_collision(self):
        _, fleet, direct = complete()
        other = {"dispatchId": "other", "resource": {**direct["terminalResource"],
                 "ownerDispatchId": "other"}, "projection": {"resource": {"state": "owned"}}}
        result = orca_custody.compare_fleet([fleet, other], fleet, direct, DISPATCH)
        self.assertIn("fleet_resource_custody_conflict", result["findings"])
        self.assertIn("fleet_terminal_custody_conflict", result["findings"])
        self.assertIn("fleet_worktree_custody_conflict", result["findings"])

    def test_retired_split_projection_with_conflict_cannot_release_collision(self):
        _, fleet, direct = complete()
        other = {"dispatchId": "other", "agentTerminalHandle": "private-handle",
                 "resource": {"ownershipState": "owned", "ownerDispatchId": "other",
                              "releaseState": "not_requested"},
                 "projection": {"dispatchId": "other", "host": {"kind": "local", "id": "local"},
                                "resource": {"state": "released", "releaseState": "released",
                                             "ownerDispatchId": "other"},
                                "liveness": {"verdict": "exited"}}}
        self.assertIn("fleet_terminal_custody_conflict",
                      orca_custody.fleet_conflicts([fleet, other], fleet, direct))

    def test_absent_projection_with_materialized_resource_is_contradictory(self):
        _, fleet, direct = complete()
        fleet["resource"] = dict(direct["terminalResource"])
        fleet["projection"]["resource"] = {"state": "absent"}
        self.assertIn("custody_projection_state_mismatch",
                      orca_custody.compare(fleet, direct, DISPATCH)["findings"])

    def test_legacy_without_fields_never_claims_match(self):
        data = fixture()
        out = orca_custody.compare(data[2]["result"]["workers"][0], data[3]["result"], DISPATCH)
        self.assertEqual(out["status"], "incomplete")

    def test_wrong_resource_or_owner_blocks_receipt_even_if_live(self):
        for field in ("id", "ownerDispatchId"):
            data, fleet, direct = complete()
            direct["terminalResource"][field] = "other"
            out = orca_request_receipt.observe(SEL, runner=run_payloads(data), hostname=LAB)
            self.assertFalse(out["request_binding_observed"])
            self.assertEqual(out["custody"]["status"],"contradictory")
            self.assertFalse(out["retry_allowed"])

    def test_transferred_or_remote_never_local_match(self):
        for field in ("handedOnTo", "server", "coordinatedFrom"):
            _, fleet, direct = complete()
            direct[field] = "other"
            self.assertEqual(orca_custody.compare(fleet,direct,DISPATCH)["status"],"contradictory")

    def test_wsl_and_unknown_host_do_not_count_as_native(self):
        for scope in ({"kind":"wsl","hostId":"local","distro":"Ubuntu"},{"kind":"ssh","targetId":"other"},{}):
            _, fleet, direct = complete()
            direct["dispatch"]["hostScope"] = scope
            self.assertIn("custody_non_native_scope",orca_custody.compare(fleet,direct,DISPATCH)["findings"])

    def test_pty_reuse_handle_change_and_legacy_fence(self):
        for section,key,value in (("terminal","incarnationId","ffffffff-ffff-ffff-ffff-ffffffffffff"),
                                  ("terminal","handle","other"),
                                  ("dispatch","processIncarnation","runtime:pty:old")):
            _, fleet, direct = complete()
            direct[section][key] = value
            self.assertEqual(orca_custody.compare(fleet,direct,DISPATCH)["status"],"contradictory")

    def test_absent_or_unproven_terminal_does_not_match(self):
        for field in ("terminal","observation","terminalResource"):
            _, fleet, direct = complete()
            direct.pop(field)
            self.assertEqual(orca_custody.compare(fleet,direct,DISPATCH)["status"],"incomplete")

    def test_direct_projection_identity_and_release_state_conflict(self):
        for key in ("dispatchId","taskId","runId"):
            _, fleet, direct = complete()
            direct["projection"][key] = "other"
            self.assertEqual(orca_custody.compare(fleet,direct,DISPATCH)["status"],"contradictory")
        _, fleet, direct = complete()
        direct["terminalResource"]["releaseState"] = "released"
        self.assertEqual(orca_custody.compare(fleet,direct,DISPATCH)["status"],"contradictory")

    def test_wrong_task_alias_and_false_exact_worker(self):
        _, fleet, direct = complete()
        direct["dispatch"]["task_id"] = "other"
        direct["observation"]["exactWorker"] = False
        out = orca_custody.compare(fleet,direct,DISPATCH)
        self.assertIn("custody_task_alias_mismatch",out["findings"])
        self.assertIn("custody_terminal_not_exact",out["findings"])


    def test_private_durable_identity_survives_terminal_disappearance(self):
        data, fleet, direct = complete()
        ident = orca_custody.private_identity(fleet,direct,DISPATCH)
        self.assertEqual(len(ident),64)
        report, dispatch = orca_request_receipt.observe(SEL, runner=run_payloads(data), hostname=LAB, _private=True)
        self.assertEqual(report["_custody_identity"],ident)
        self.assertNotIn("_custody_identity",orca_request_receipt.observe(SEL,runner=run_payloads(data),hostname=LAB))
        direct.pop("terminal")
        direct.pop("observation")
        self.assertEqual(orca_custody.private_identity(fleet,direct,DISPATCH),ident)
        direct["dispatch"]["processIncarnation"]="pty:private:ffffffff-ffff-ffff-ffff-ffffffffffff"
        self.assertNotEqual(orca_custody.private_identity(fleet,direct,DISPATCH),ident)

    def test_forged_diagnostic_permission_rejected(self):
        _, fleet, direct = complete()
        report = orca_custody.compare(fleet,direct,DISPATCH)
        self.assertTrue(orca_custody.valid_report(report))
        report["exit_confirmed"] = True
        self.assertFalse(orca_custody.valid_report(report))


    def test_missing_scope_or_worktree_cannot_be_positive_public_match(self):
        for section,key in (("dispatch","runId"),("dispatch","id"),("worker","worktreeId"),("terminal","worktreeId")):
            _,fleet,direct=complete()
            del direct[section][key]
            self.assertEqual(orca_custody.compare(fleet,direct,DISPATCH)["status"],"incomplete")

    def test_unknown_release_state_and_malformed_observation_are_held(self):
        _,fleet,direct=complete()
        for p in (fleet["projection"],direct["projection"]):
            p["resource"]["releaseState"]="future-unknown"
        direct["terminalResource"]["releaseState"]="future-unknown"
        self.assertEqual(orca_custody.compare(fleet,direct,DISPATCH)["status"],"contradictory")
        self.assertIsNone(orca_custody.private_identity(fleet,direct,DISPATCH))
        _,fleet,direct=complete()
        direct["observation"]["exactWorker"]="true"
        self.assertIn("custody_terminal_observation_invalid",orca_custody.compare(fleet,direct,DISPATCH)["findings"])

    def test_complete_fleet_conflicting_active_resource_holds_request(self):
        data,fleet,direct=complete()
        other=copy.deepcopy(fleet)
        other["dispatchId"]="other-dispatch"
        other["projection"]["dispatchId"]="other-dispatch"
        other["projection"]["resource"]["ownerDispatchId"]="other-dispatch"
        data[2]["result"]["workers"].append(other)
        data[2]["result"]["page"]["total"]=2
        report=orca_request_receipt.observe(SEL,runner=run_payloads(data),hostname=LAB)
        self.assertIn("fleet_resource_custody_conflict",report["findings"])
        self.assertFalse(report["request_binding_observed"])
        self.assertNotIn("other-dispatch",json.dumps(report))

    def test_shared_terminal_and_worktree_with_unknown_owner_are_held(self):
        _,fleet,_=complete()
        fleet["agentTerminalHandle"]="private-handle"
        fleet["resource"]={"worktreeId":"private-tree"}
        other={"dispatchId":"other","agentTerminalHandle":"private-handle",
               "resource":{"worktreeId":"private-tree"}}
        self.assertEqual(orca_custody.fleet_conflicts([fleet,other],fleet),
                         ["fleet_terminal_custody_conflict","fleet_worktree_custody_conflict"])
        other["projection"]={"resource":{"state":"released"}}
        self.assertEqual(orca_custody.fleet_conflicts([fleet,other],fleet),
                         ["fleet_terminal_custody_conflict","fleet_worktree_custody_conflict"])

    def test_disjoint_active_rows_never_create_false_collision(self):
        _,fleet,_=complete()
        other={"dispatchId":"other","projection":{"resource":{"id":"other-resource",
                "ownerDispatchId":"other","state":"owned"}}}
        self.assertEqual(orca_custody.fleet_conflicts([fleet,other],fleet),[])

    def test_direct_identity_detects_collision_hidden_by_missing_fleet_fields(self):
        data, fleet, direct = complete()
        other = {"dispatchId": "other-dispatch", "agentTerminalHandle": "private-handle",
                 "worktreeId": "private-worktree", "projection": {"resource": {"state": "owned"}}}
        data[2]["result"]["workers"].append(other)
        data[2]["result"]["page"]["total"] = 2
        out = orca_request_receipt.observe(SEL, runner=run_payloads(data), hostname=LAB)
        self.assertFalse(out["request_binding_observed"])
        self.assertIn("fleet_terminal_custody_conflict", out["findings"])
        self.assertIn("fleet_worktree_custody_conflict", out["findings"])
        self.assertNotIn("private-worktree", json.dumps(out))

    def test_live_released_competing_row_is_not_free(self):
        _, fleet, direct = complete()
        other = {"dispatchId": "other", "agentTerminalHandle": "private-handle",
                 "projection": {"resource": {"state": "released"}, "liveness": {"verdict": "live"}}}
        report = orca_custody.compare_fleet([fleet, other], fleet, direct, DISPATCH)
        self.assertIn("fleet_terminal_custody_conflict", report["findings"])
        self.assertEqual(report["status"], "contradictory")
        other["projection"]["liveness"]["verdict"] = "exited"
        self.assertEqual(orca_custody.compare_fleet([fleet, other], fleet, direct, DISPATCH)["status"],
                         "contradictory")
        other["projection"].update(dispatchId="other",host={"kind":"local","id":"local"})
        other["projection"]["resource"].update(releaseState="released",ownerDispatchId="other")
        self.assertEqual(orca_custody.compare_fleet([fleet, other], fleet, direct, DISPATCH)["status"],
                         "public_pty_matched")
        for state in ("unknown","lost","unverifiable",None):
            other["projection"]["liveness"]["verdict"]=state
            self.assertIn("fleet_terminal_custody_conflict",
                          orca_custody.compare_fleet([fleet,other],fleet,direct,DISPATCH)["findings"])

    def test_retired_projection_cannot_override_remote_or_transferred_custody(self):
        _,fleet,direct=complete()
        other={"dispatchId":"other","agentTerminalHandle":"private-handle",
               "projection":{"dispatchId":"other","host":{"kind":"local","id":"local"},
                             "resource":{"state":"released","releaseState":"released","ownerDispatchId":"other"},
                             "liveness":{"verdict":"exited"}}}
        for field in ("server","coordinatedFrom","handedOnTo"):
            other[field]="private-remote"
            self.assertIn("fleet_terminal_custody_conflict",
                          orca_custody.fleet_conflicts([fleet,other],fleet,direct))
            del other[field]
        for state in ("absent","transferred"):
            other["projection"]["resource"]["state"]=state
            self.assertIn("fleet_terminal_custody_conflict",
                          orca_custody.fleet_conflicts([fleet,other],fleet,direct))

    def test_incarnation_collision_survives_different_handles_and_worktrees(self):
        _,fleet,direct=complete()
        inc=direct["dispatch"]["processIncarnation"]
        other={"dispatchId":"other","agentTerminalHandle":"different",
               "worktreeId":"different","projection":{"processIncarnation":inc}}
        result=orca_custody.compare_fleet([fleet,other],fleet,direct,DISPATCH)
        self.assertIn("fleet_incarnation_custody_conflict",result["findings"])
        self.assertTrue(orca_custody.valid_report(result))
        self.assertNotIn(inc,json.dumps(result))
        fleet["processIncarnation"]="different"
        self.assertIn("custody_incarnation_mismatch_or_legacy",
                      orca_custody.compare(fleet,direct,DISPATCH)["findings"])

    def test_optional_selected_fleet_fields_cannot_contradict_direct_identity(self):
        _, fleet, direct = complete()
        fleet["agentTerminalHandle"] = "different"
        fleet["worktreeId"] = "different"
        report = orca_custody.compare(fleet, direct, DISPATCH)
        self.assertIn("custody_handle_mismatch", report["findings"])
        self.assertIn("custody_worktree_mismatch", report["findings"])
        self.assertIsNone(orca_custody.private_identity(fleet, direct, DISPATCH))

    def test_incomplete_or_duplicated_fleet_cannot_certify_custody(self):
        _, fleet, direct = complete()
        for rows in ([], [fleet, copy.deepcopy(fleet)], [{"dispatchId": "other"}]):
            report = orca_custody.compare_fleet(rows, fleet, direct, DISPATCH)
            self.assertIn("fleet_custody_inventory_invalid", report["findings"])
            self.assertEqual(report["status"], "contradictory")

    def test_unrecognized_finding_cannot_be_exported_as_valid_diagnostic(self):
        _,fleet,direct=complete()
        direct["terminalResource"]["id"]="other"
        report=orca_custody.compare(fleet,direct,DISPATCH)
        self.assertTrue(orca_custody.valid_report(report))
        report["findings"].append("custody_private_payload")
        self.assertFalse(orca_custody.valid_report(report))
