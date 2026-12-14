"""Pinned Orca request ledger + worker correlation; no live CLI calls."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from granada_engine import orca_request_receipt as req, orca_observe as orca
from granada_engine.supervisor import LAB

SEL = {"runtime_id":"runtime-private", "request_id":"01234567-1234-1234-1234-0123456789ab",
       "run_id":"run-private", "task_id":"task-private"}
DISPATCH = "dispatch-private"


def env(result):
    return {"ok":True, "_meta":{"runtimeId":SEL["runtime_id"]}, "result":result}


def fixture():
    status = env({"target":{"kind":"local"}, "app":{"running":True,"pid":42},
                  "runtime":{"runtimeId":SEL["runtime_id"],"appVersion":orca.SOURCE_VERSION,
                  "reachable":True,"state":"ready"}, "graph":{"state":"ready"}})
    request = env({"requestId":SEL["request_id"],"state":"completed",
                   "method":"orchestration.workerStart","receipt":{"runId":SEL["run_id"],
                   "taskId":SEL["task_id"],"dispatchId":DISPATCH,"state":"ready",
                   "mutation":{"requestId":SEL["request_id"],"replayed":False}}})
    projection = {"liveness":{"verdict":"live"},"host":{"kind":"local"},
                  "resource":{"state":"owned"},"stage":{"worker":"ready"}}
    fleet = env({"scope":{"source":"all"},"page":{"hasMore":False,"nextCursor":None,"total":1},
                 "workers":[{"dispatchId":DISPATCH,"taskId":SEL["task_id"],
                 "runId":SEL["run_id"],"projection":projection}]})
    direct = env({"dispatch":{"id":DISPATCH,"taskId":SEL["task_id"],"runId":SEL["run_id"]},
                  "worker":{"dispatchId":DISPATCH,"state":"ready"},"projection":copy.deepcopy(projection)})
    return [status,request,fleet,direct,copy.deepcopy(request),copy.deepcopy(status)]


def run_payloads(payloads):
    return Mock(side_effect=[SimpleNamespace(returncode=0,stdout=json.dumps(p)) for p in payloads])


class RequestTests(unittest.TestCase):
    def observe(self, payloads):
        runner = run_payloads(payloads)
        out = req.observe(SEL,runner=runner,hostname=LAB)
        for call in runner.call_args_list:
            args = call.args[0]
            self.assertNotIn("worker-start",args)
            self.assertNotIn("--retry-request",args)
            self.assertIn("--environment",args)
            self.assertIn("local",args)
            if "request-show" in args:
                self.assertIn("--full",args)
        return out

    def test_completed_request_correlates_exact_run_task_worker(self):
        out = self.observe(fixture())
        self.assertTrue(out["request_binding_observed"])
        self.assertEqual(out["direct_liveness"],"live")
        for key in ("authenticity_verified","contract_binding_verified","exit_confirmed",
                    "retry_allowed","dispatch_allowed","claim_mutation_allowed"):
            self.assertFalse(out[key])
        for secret in (*SEL.values(),DISPATCH):
            self.assertNotIn(secret,json.dumps(out))

    def test_pending_absent_and_wrong_method_never_retry(self):
        for state in ("pending","absent","completed"):
            data = fixture()
            data[1]["result"]["state"] = state
            data[1]["result"]["method"] = "orchestration.taskCreate"
            out = self.observe([data[0],data[1],data[-1]])
            self.assertFalse(out["request_binding_observed"])
            self.assertFalse(out["retry_allowed"])

    def test_negative_request_requires_stable_closing_runtime(self):
        for state in ("absent","pending"):
            data=fixture()
            request=env({"requestId":SEL["request_id"],"state":state,
                         "method":"orchestration.workerStart"})
            closing=copy.deepcopy(data[-1])
            closing["result"]["app"]["pid"]=99
            stable=self.observe([data[0],request,data[-1]])
            self.assertEqual(stable["request_state"],state)
            changed=self.observe([data[0],request,closing])
            self.assertEqual(changed["request_state"],"unverifiable")
            self.assertFalse(changed["request_binding_observed"])
            self.assertFalse(changed["retry_allowed"])

    def test_contradictory_negative_request_is_unverifiable(self):
        for state,receipt in (("absent",{"accepted":{}}),("pending","invalid")):
            payload=env({"requestId":SEL["request_id"],"state":state,
                         "method":"orchestration.workerStart","receipt":receipt})
            self.assertEqual(req.request_result(payload,SEL),("unverifiable",None))

    def test_receipt_run_and_task_mismatch(self):
        for key in ("runId","taskId"):
            data = fixture()
            data[1]["result"]["receipt"][key] = "wrong"
            out = self.observe([data[0],data[1],data[-1]])
            self.assertFalse(out["request_binding_observed"])

    def test_atomic_pending_checkpoint_and_completed_transition(self):
        for transition in (True,False):
            data=fixture()
            pending=env({"requestId":SEL["request_id"],"state":"pending",
                         "method":"orchestration.workerStart",
                         "receipt":{"accepted":{"taskId":SEL["task_id"],"dispatchId":DISPATCH}}})
            data[1]=pending
            if not transition:
                data[4]=copy.deepcopy(pending)
            out=self.observe(data)
            self.assertTrue(out["request_binding_observed"])
            self.assertEqual(out["request_state"],"completed" if transition else "pending_accepted")
            self.assertFalse(out["retry_allowed"])

    def test_projection_identity_conflict_withholds_native_worker_query(self):
        data=fixture()
        data[2]["result"]["workers"][0]["projection"]["dispatchId"]="other-dispatch"
        runner=run_payloads([*data[:3],*data[4:]])
        out=req.observe(SEL,runner=runner,hostname=LAB)
        self.assertIn("native_worker_transition_or_stage_unverified",out["findings"])
        self.assertFalse(out["request_binding_observed"])
        self.assertTrue(all("worker-show" not in call.args[0] for call in runner.call_args_list))

    def test_contradictory_fleet_custody_withholds_native_worker_query(self):
        for projected, durable in (
                ({"state":"owned","id":"one"},{"id":"two"}),
                ({"state":"owned"},{"ownershipState":"released"}),
                ({"state":"absent"},{"id":"one"}),
                ("owned",{"id":"one"}),
                ({"state":"owned"},"bad"),
                ({"state":"owned","id":42},{}),
                ({"state":"owned","ownerDispatchId":" "},{}),
                ({"state":"owned","releaseState":"future"},{}),
                ({"state":"future"},{}),
                ({"state":"owned"},{"id":[]}),
                ({"state":"owned"},{"releaseState":{}}),
                ({},{"ownershipState":"future"}),
                ({"state":"owned","terminalHandle":"one"},{"terminalHandle":"two"}),
                ({"state":"owned","worktreeId":"one"},{"worktreeId":"two"}),
                ({"state":"owned","ownerDispatchId":"other"},{}),
                ({"state":"owned","terminalHandle":42},{}),
                ({},{"worktreeId":" "}),
                ({},{"id":"\ud800"})):
            with self.subTest(projected=projected,durable=durable):
                data=fixture()
                row=data[2]["result"]["workers"][0]
                row["projection"]["resource"]=projected
                row["resource"]=durable
                runner=run_payloads([*data[:3],*data[4:]])
                out=req.observe(SEL,runner=runner,hostname=LAB)
                self.assertIn("native_worker_transition_or_stage_unverified",out["findings"])
                self.assertFalse(out["request_binding_observed"])
                self.assertFalse(out["dispatch_allowed"])
                self.assertEqual(out["custody"]["status"],"contradictory")
                self.assertTrue(req.orca_custody.valid_report(out["custody"]))
                self.assertTrue(set(out["custody"]["findings"]).issubset(out["findings"]))
                self.assertTrue(all("worker-show" not in call.args[0] for call in runner.call_args_list))

    def test_direct_projection_stage_conflict_prevents_binding(self):
        data=fixture()
        data[3]["result"]["projection"]["stage"]["worker"]="stopping"
        out=self.observe(data)
        self.assertIn("native_worker_stage_changed_during_observation",out["findings"])
        self.assertFalse(out["request_binding_observed"])

    def test_pending_checkpoint_wrong_task_refused(self):
        data=fixture()
        data[1]=env({"requestId":SEL["request_id"],"state":"pending",
                     "method":"orchestration.workerStart",
                     "receipt":{"accepted":{"taskId":"wrong","dispatchId":DISPATCH}}})
        self.assertFalse(self.observe([data[0],data[1],data[-1]])["request_binding_observed"])

    def test_mutation_receipt_must_carry_same_uuid(self):
        data = fixture()
        data[1]["result"]["receipt"]["mutation"]["requestId"] = "wrong"
        self.assertFalse(self.observe([data[0],data[1],data[-1]])["request_binding_observed"])

    def test_duplicate_fleet_and_partial_page(self):
        for partial in (True,False):
            data = fixture()
            if partial:
                data[2]["result"]["page"]["hasMore"] = True
            else:
                data[2]["result"]["workers"] *= 2
                data[2]["result"]["page"]["total"] = 2
            self.assertFalse(self.observe([*data[:3],*data[4:]])["request_binding_observed"])

    def test_worker_show_withheld_for_unverified_or_transitional_stage(self):
        for state in ("starting", "stopping", None, "future_state"):
            data=fixture()
            data[2]["result"]["workers"][0]["projection"]["stage"]["worker"]=state
            runner=run_payloads([*data[:3],*data[4:]])
            out=req.observe(SEL,runner=runner,hostname=LAB)
            self.assertIn("native_worker_transition_or_stage_unverified",out["findings"])
            self.assertFalse(out["request_binding_observed"])
            self.assertTrue(all("worker-show" not in call.args[0] for call in runner.call_args_list))

    def test_worker_show_stage_change_between_fleet_and_direct_holds(self):
        data=fixture()
        data[3]["result"]["worker"]["state"]="stopping"
        out=self.observe(data)
        self.assertIn("native_worker_stage_changed_during_observation",out["findings"])
        self.assertFalse(out["request_binding_observed"])

    def test_worker_identity_and_runtime_bookends(self):
        for idx in (3,4,5):
            data = fixture()
            if idx == 3:
                data[3]["result"]["dispatch"]["runId"] = "wrong"
            elif idx == 4:
                data[4]["result"]["receipt"]["dispatchId"] = "wrong"
            else:
                data[5]["result"]["app"]["pid"] = 99
            self.assertFalse(self.observe(data)["request_binding_observed"])

    def test_exit_observation_never_authorizes_release(self):
        data = fixture()
        for idx in (2,3):
            row = data[idx]["result"]["workers"][0] if idx == 2 else data[idx]["result"]
            row["projection"]["liveness"]["verdict"] = "exited"
        out = self.observe(data)
        self.assertTrue(out["request_binding_observed"])
        self.assertEqual(out["direct_liveness"],"exit_reported_not_authorized")
        self.assertFalse(out["exit_confirmed"])

    def test_nested_worker_run_contradiction_refuses_binding(self):
        data=fixture()
        data[3]["result"]["worker"]["runId"]="other"
        self.assertFalse(self.observe(data)["request_binding_observed"])

    def test_expected_spec_is_validated_before_any_command(self):
        runner=Mock()
        with self.assertRaises(ValueError):
            req.observe(SEL,runner=runner,hostname=LAB,expected_spec="")
        runner.assert_not_called()

    def test_nonfinite_native_payload_refuses_binding(self):
        data=fixture()
        runner=run_payloads(data)
        payloads=[SimpleNamespace(returncode=0,stdout=json.dumps(p)) for p in data]
        payloads[3].stdout=payloads[3].stdout.replace('"ok": true','"ok": true, "bad": NaN')
        runner=Mock(side_effect=payloads)
        out=req.observe(SEL,runner=runner,hostname=LAB)
        self.assertIn("worker_unavailable",out["findings"])
        self.assertFalse(out["request_binding_observed"])


    def test_late_final_receipt_never_returns_private_dispatch(self):
        clock=[0]
        calls=run_payloads(fixture())
        def run(*args,**kwargs):
            result=calls(*args,**kwargs)
            if calls.call_count==6:
                clock[0]=req.MAX_DURATION
            return result
        with patch.object(req.time,"monotonic",side_effect=lambda:clock[0]):
            report,dispatch=req.observe(SEL,runner=run,hostname=LAB,_private=True)
        self.assertEqual(calls.call_count,6)
        self.assertIn("status_end_budget_exhausted",report["findings"])
        self.assertNotIn("status_end",report["observations"])
        self.assertFalse(report["request_binding_observed"])
        self.assertIsNone(dispatch)

    def test_decode_crossing_deadline_is_not_an_observation(self):
        clock=[0]
        original=req.strict_json.loads
        def decode(*args,**kwargs):
            value=original(*args,**kwargs)
            clock[0]=req.MAX_DURATION
            return value
        runner=run_payloads(fixture())
        with patch.object(req.time,"monotonic",side_effect=lambda:clock[0]), \
             patch.object(req.strict_json,"loads",side_effect=decode):
            report,dispatch=req.observe(SEL,runner=runner,hostname=LAB,_private=True)
        self.assertEqual(runner.call_count,1)
        self.assertEqual(report["observations"],[])
        self.assertIn("status_budget_exhausted",report["findings"])
        self.assertIsNone(dispatch)


    def test_wall_clock_rollback_withholds_private_request_identity(self):
        with patch.object(req,"iso",side_effect=["2026-12-12T12:00:00+00:00",
                                                "2026-12-12T11:59:59+00:00"]):
            report,dispatch=req.observe(SEL,runner=run_payloads(fixture()),hostname=LAB,_private=True)
        self.assertIn("observation_wall_window_invalid",report["findings"])
        self.assertFalse(report["request_binding_observed"])
        self.assertIsNone(dispatch)

    def test_invalid_selector_and_wrong_host_never_invoke(self):
        runner = Mock()
        with self.assertRaises(ValueError):
            req.observe({**SEL,"request_id":"bad"},runner=runner,hostname=LAB)
        with self.assertRaises(ValueError):
            req.observe(SEL,runner=runner,hostname="other")
        runner.assert_not_called()
