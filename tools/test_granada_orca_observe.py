"""No live Orca process, credentials or network in these tests."""
import json
import subprocess
import unittest
from unittest.mock import Mock, patch
from granada_engine import orca_observe
from granada_engine.supervisor import SupervisorError


def ready_status(runtime="private-runtime", version="1.4.286"):
    return {"ok": True, "_meta": {"runtimeId": runtime},
            "result": {"target": {"kind": "local"},
                       "app": {"running": True, "pid": 42},
                       "runtime": {"runtimeId": runtime, "state": "ready",
                                   "reachable": True, "appVersion": version},
                       "graph": {"state": "ready"}}}


def output(payload):
    return subprocess.CompletedProcess([], 0, json.dumps(payload), "secret-error")


class ObserveTests(unittest.TestCase):
    def inspect(self, runner, **kwargs):
        with patch.object(orca_observe, "resolve_command", side_effect=lambda a: a):
            return orca_observe.inspect(hostname="DESKTOP-I00527M",
                                        runner=runner, **kwargs)


    def test_final_composed_runtime_requires_exact_process_and_alias(self):
        salt=b"a"*32
        expected=("private-runtime",orca_observe.SOURCE_VERSION,42)
        for pid in (42,43):
            data=ready_status()
            data["result"]["app"]["pid"]=pid
            runner=Mock(return_value=output(data))
            with patch.object(orca_observe,"resolve_command",side_effect=lambda a:a):
                result=orca_observe.confirm_runtime(expected,salt,hostname="DESKTOP-I00527M",runner=runner)
            runner.assert_called_once()
            self.assertEqual(runner.call_args.args[0],["orca","status","--json","--environment","local"])
            self.assertEqual(result["status"],"matched" if pid==42 else "changed")
            self.assertEqual(result["runtime_alias"],orca_observe.identity_alias(expected[0],salt) if pid==42 else None)
            self.assertNotIn("private-runtime",json.dumps(result))

    def test_final_runtime_expired_parent_or_missing_identity_never_starts(self):
        runner=Mock()
        expected=("private-runtime",orca_observe.SOURCE_VERSION,42)
        with patch.object(orca_observe.time,"monotonic",return_value=10):
            result=orca_observe.confirm_runtime(expected,b"a"*32,hostname="DESKTOP-I00527M",
                                               runner=runner,observation_deadline=9)
        self.assertEqual(result["status"],"budget_exhausted")
        result=orca_observe.confirm_runtime(None,b"a"*32,hostname="DESKTOP-I00527M",runner=runner)
        self.assertEqual(result["status"],"unverified")
        runner.assert_not_called()

    def test_fixed_readonly_calls_and_no_sensitive_output(self):
        payload = ready_status()
        payload["result"].update(status="running", token="secret-token",
                                 id="secret-id", message="secret-prompt")
        runner = Mock(return_value=output(payload))
        result = self.inspect(runner, dispatch_ids=["dispatch_abc"])
        self.assertEqual(runner.call_count, 10)  # No verified Run or worker; no unscoped query.
        self.assertTrue(result["runtime_bookends_match"])
        self.assertTrue(result["source_contract"]["observed_version_matches"])
        self.assertEqual(runner.call_args_list[0].args[0], ["orca","status","--json","--environment","local"])
        self.assertTrue(all("worker-show" not in call.args[0] for call in runner.call_args_list))
        self.assertEqual(result["observations"][-2]["status"],"worker_show_withheld")
        self.assertEqual(runner.call_args_list[-1].args[0], ["orca","status","--json","--environment","local"])
        for command in (["orca","agent","list","--json"], ["orca","agent","installed","--json"],
                        ["orca","terminal","list","--json"], ["orca","automations","list","--json"]):
            self.assertIn(command + ["--environment","local"], [call.args[0] for call in runner.call_args_list])
        self.assertNotIn("secret", json.dumps(result))
        self.assertFalse(result["scope_complete"])
        self.assertFalse(result["dispatch_allowed"])

    def test_worker_show_requires_stable_local_stage(self):
        base=ready_status()
        row={"dispatchId":"dispatch_abc","workerState":"ready","projection":{
             "host":{"kind":"local","id":"local"},"stage":{"worker":"ready"},
             "resource":{"state":"owned"},"liveness":{"verdict":"live"}}}
        fleet={"ok":True,"_meta":{"runtimeId":"private-runtime"},"result":{
               "scope":{"source":"all"},"page":{"total":1,"hasMore":False,"nextCursor":None},
               "workers":[row]}}
        direct={"ok":True,"_meta":{"runtimeId":"private-runtime"},"result":{
                "dispatch":{"id":"dispatch_abc"},"worker":{"dispatchId":"dispatch_abc","state":"ready"},
                "projection":row["projection"]}}
        def respond(args,**kwargs):
            return output(fleet if "worker-list" in args else direct if "worker-show" in args else base)
        runner=Mock(side_effect=respond)
        self.inspect(runner,dispatch_ids=["dispatch_abc"])
        self.assertTrue(any("worker-show" in c.args[0] for c in runner.call_args_list))
        row["workerState"]="stopping"
        runner=Mock(side_effect=respond)
        result=self.inspect(runner,dispatch_ids=["dispatch_abc"])
        self.assertTrue(all("worker-show" not in c.args[0] for c in runner.call_args_list))
        self.assertEqual(result["observations"][-2]["status"],"worker_show_withheld")

    def test_broad_worker_read_uses_same_fleet_custody_and_liveness(self):
        import copy
        status=ready_status()
        row={"dispatchId":"private-dispatch","taskId":"private-task","runId":"private-run",
             "workerState":"stopped","projection":{"stage":{"worker":"stopped"},
                 "host":{"kind":"local","id":"local"},"resource":{"state":"owned"},
                 "liveness":{"verdict":"exited"}}}
        fleet={"ok":True,"_meta":{"runtimeId":"private-runtime"},"result":{
              "scope":{"source":"all"},"page":{"total":1,"hasMore":False,"nextCursor":None},
              "workers":[row]}}
        direct={"ok":True,"_meta":{"runtimeId":"private-runtime"},"result":{
            "dispatch":{"id":"private-dispatch","taskId":"private-task","runId":"private-run"},
            "worker":{"dispatchId":"private-dispatch","state":"stopped"},
            "projection":copy.deepcopy(row["projection"])}}
        def respond(args,**kwargs):
            return output(fleet if "worker-list" in args else direct if "worker-show" in args else status)
        def sample():
            return self.inspect(Mock(side_effect=respond),dispatch_ids=["private-dispatch"])["observations"][-2]
        good=sample()
        self.assertEqual(good["status"],"json_observed")
        self.assertEqual(good["worker_liveness"]["status"],"exit_reported_not_authorized")
        self.assertNotIn("private-dispatch",json.dumps(good))
        direct["result"]["projection"]["liveness"]["verdict"]="live"
        self.assertEqual(sample()["status"],"worker_correlation_review_required")
        direct["result"]["projection"]["liveness"]["verdict"]="exited"
        direct["result"]["dispatch"]["taskId"]="different-task"
        bad=sample()
        self.assertEqual(bad["status"],"worker_correlation_review_required")
        self.assertIn("custody_taskId_mismatch",bad["worker_custody"]["findings"])

    def test_shared_scope_and_stage_reject_conflicting_evidence(self):
        row={"dispatchId":"dispatch_abc","taskId":"task-1","runId":"run-1",
             "workerState":"ready","projection":{"stage":{"worker":"ready"},
             "host":{"kind":"local","id":"local"},"dispatchId":"dispatch_abc"}}
        self.assertEqual(orca_observe.worker_show_stage(row),"ready")
        for key,value in (("dispatchId","other"),("taskId","other"),("runId",None)):
            original=dict(row["projection"])
            row["projection"][key]=value
            self.assertIsNone(orca_observe.worker_show_stage(row))
            row["projection"]=original
        self.assertFalse(orca_observe.all_run_scope({"source":"all","run":"other"}))
        self.assertFalse(orca_observe.worker_show_matches({"result":{
            "worker":{"state":"ready"},"projection":{"stage":{"worker":"stopping"}}}},"ready"))

    def test_flag_shaped_selector_is_rejected_before_any_command(self):
        runner=Mock()
        for flag in ("--full","-h","_"):
            with self.assertRaises(SupervisorError):
                self.inspect(runner,dispatch_ids=[flag])
        runner.assert_not_called()

    def test_private_capture_identity_requires_stable_pinned_bookends(self):
        for version,expected in (("1.4.286",("private-runtime","1.4.286",42)),
                                 ("1.4.285",None)):
            payload=ready_status(version=version)
            report,identity=self.inspect(Mock(return_value=output(payload)),_private=True)
            self.assertEqual(identity,expected)
            self.assertNotIn("private-runtime",json.dumps(report))
            self.assertFalse(report["dispatch_allowed"])
        first=ready_status()
        closing=ready_status(runtime="other-runtime")
        runner=Mock(side_effect=[output(first)]*9+[output(closing)])
        report,identity=self.inspect(runner,_private=True)
        self.assertIsNone(identity)
        self.assertFalse(report["runtime_bookends_match"])

    def test_nonzero_or_reported_error_stops_after_status(self):
        for code, output in ((1, "{}"), (0, '{"ok":false}'), (0, "not json")):
            runner = Mock(return_value=subprocess.CompletedProcess([], code, output, ""))
            self.assertNotEqual(self.inspect(runner)["observations"][0]["status"], "json_observed")
            runner.assert_called_once()

    def test_invalid_host_and_selector_never_runs(self):
        runner = Mock()
        with self.assertRaises(SupervisorError):
            orca_observe.inspect(hostname="Michel-DuarteHP", runner=runner)
        with self.assertRaises(SupervisorError):
            self.inspect(runner, dispatch_ids=["bad & command"])
        runner.assert_not_called()

    def test_aliases_correlate_without_leaking_identifiers(self):
        payload = ready_status()
        payload["result"].update(runtimeId="private-runtime",
            terminal={"executionHostId": "private-host", "sessionId": "private-session"},
            hostScope={"hostIds": ["private-host"], "omittedHostIds": []})
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(payload), ""))
        report = self.inspect(runner)
        first = report["observations"][0]["shape"]["fields"]["result"]["fields"]
        last = report["observations"][-1]["shape"]["fields"]["result"]["fields"]
        self.assertEqual(first["runtimeId"]["alias"], last["runtimeId"]["alias"])
        self.assertEqual(first["terminal"]["fields"]["executionHostId"]["alias"],
                         first["hostScope"]["fields"]["hostIds"]["sample"][0]["alias"])
        self.assertNotIn("private-", json.dumps(report))
        second = self.inspect(runner)
        self.assertNotEqual(first["runtimeId"]["alias"],
            second["observations"][0]["shape"]["fields"]["result"]["fields"]["runtimeId"]["alias"])

    def test_source_pinned_host_list_has_local_envelope_not_runtime_identity(self):
        first = ready_status()
        catalog = {"id": "local", "ok": True, "_meta": {"runtimeId": "local"},
                   "result": {"hosts": [{"kind": "local", "id": "local",
                       "name": "private-machine"}, {"kind": "ssh", "id": "private-ssh"}]}}
        runner = Mock(side_effect=[output(first), output(catalog)] + [output(first)]*8)
        report = self.inspect(runner)
        row = report["observations"][1]
        self.assertEqual(row["status"], "json_observed")
        self.assertEqual(row["receipt_kind"], "local_pairing_store")
        self.assertNotIn("runtime_alias", row)
        self.assertEqual(row["host_catalog"]["count"], 2)
        self.assertFalse(row["host_catalog"]["live_readiness_verified"])
        self.assertNotIn("private-machine", json.dumps(report))
        self.assertNotIn("private-ssh", json.dumps(report))

    def test_local_catalog_requires_exact_envelope_and_unique_local_row(self):
        payload = {"id": "local", "ok": True, "_meta": {"runtimeId": "local"},
                   "result": {"hosts": [{"kind": "local", "id": "local"}]}}
        self.assertIsNotNone(orca_observe.local_host_catalog(payload))
        payload["result"]["hosts"].append({"kind": "local", "id": "local"})
        self.assertIsNone(orca_observe.local_host_catalog(payload))
        payload["result"]["hosts"].pop()
        payload["_meta"]["runtimeId"] = "foreign"
        self.assertIsNone(orca_observe.local_host_catalog(payload))

    def test_middle_receipt_from_wrong_runtime_cannot_be_certified(self):
        first = ready_status()
        foreign = ready_status(runtime="foreign-runtime")
        runner = Mock(side_effect=[output(first), output(first), output(foreign)] + [output(first)]*7)
        report = self.inspect(runner)
        self.assertTrue(report["runtime_bookends_match"])
        row = report["observations"][2]
        self.assertEqual(row["status"], "receipt_runtime_unverified")
        self.assertNotIn("runtime_alias", row)
        self.assertNotIn("foreign-runtime", json.dumps(report))

    def test_missing_runtime_envelope_cannot_certify_inventory(self):
        first = ready_status()
        runner = Mock(side_effect=[output(first), output({"ok": True, "result": {}})] + [output(first)]*8)
        report = self.inspect(runner)
        self.assertEqual(report["observations"][1]["status"], "receipt_runtime_unverified")
        self.assertFalse(report["dispatch_allowed"])

    def test_success_envelope_with_offline_runtime_stops(self):
        payload = ready_status()
        payload["result"]["runtime"].update(reachable=False, state="not_running", runtimeId=None)
        runner = Mock(return_value=output(payload))
        report = self.inspect(runner)
        self.assertEqual(report["observations"][0]["status"], "runtime_not_verified_ready")
        self.assertFalse(report["runtime_bookends_match"])
        runner.assert_called_once()

    def test_remote_target_or_wrong_graph_stops(self):
        for section, key, value in (("target", "kind", "environment"),
                                    ("graph", "state", "starting")):
            payload = ready_status()
            payload["result"][section][key] = value
            runner = Mock(return_value=output(payload))
            self.assertEqual(self.inspect(runner)["observations"][0]["status"],
                             "runtime_not_verified_ready")
            runner.assert_called_once()

    def test_runtime_change_between_bookends(self):
        first = ready_status()
        changed = ready_status(runtime="new-runtime")
        runner = Mock(side_effect=[output(first)] + [output(first)]*8 + [output(changed)])
        report = self.inspect(runner)
        self.assertEqual(report["observations"][-1]["status"], "runtime_changed_during_capture")
        self.assertFalse(report["runtime_bookends_match"])
        self.assertNotIn("new-runtime", json.dumps(report))

    def test_unknown_version_is_diagnostic_only(self):
        runner = Mock(return_value=output(ready_status(version="1.4.999")))
        report = self.inspect(runner)
        self.assertTrue(report["runtime_bookends_match"])
        self.assertFalse(report["source_contract"]["observed_version_matches"])
        self.assertFalse(report["scope_complete"])

    def test_partial_pages_and_run_scope_detected(self):
        result = {"workers": [], "page": {"hasMore": True, "nextCursor": "private", "total": 4},
                  "scope": {"source": "bound"}, "partialHostErrors": [{"code": "error"}]}
        flags = orca_observe.inventory_flags("worker_list", {"result": result})
        self.assertEqual(set(flags), {"worker_list_run_scope_not_all",
            "worker_page_partial_or_unknown", "worker_inventory_warning"})
        flags = orca_observe.inventory_flags("terminal_list", {"result": {
            "terminals": [], "totalCount": 4, "truncated": True}})
        self.assertIn("terminal_census_partial_or_unknown", flags)
        self.assertIn("host_scope_missing_or_unknown", flags)
        self.assertEqual(orca_observe.inventory_flags("run_list", {"result": {
            "runs": [], "nextCursor": "private"}}), ["more_runs"])

    def test_status_shape_process_alias_is_private_and_report_local(self):
        salt = b"x"*32
        def project(pid, salt):
            node = orca_observe.shape({"pid":pid,"running":True},salt=salt)
            self.assertEqual(node["fields"]["running"],{"type":"boolean","value":True})
            return node["fields"]["pid"]
        first = project(123456789,salt)
        self.assertEqual(set(first),{"type","alias"})
        self.assertEqual(first,project(123456789,salt))
        self.assertNotEqual(first,project(123456790,salt))
        self.assertNotEqual(first,project(123456789,b"y"*32))
        self.assertNotIn("123456789",json.dumps(first))
        for invalid in (True,0,-1,2**64,"123456789"):
            self.assertEqual(project(invalid,salt),{"type":"invalid"})

    def test_complete_worker_page_still_requires_unique_consistent_identity(self):
        for rows in ([{"dispatchId":"a"},{"dispatchId":"a"}],
                     [{"dispatchId":[]}], [{}],
                     [{"dispatchId":"a","projection":{"dispatchId":"b"}}]):
            with self.subTest(rows=rows):
                payload = {"result":{"workers":rows,"scope":{"source":"all"},
                    "page":{"hasMore":False,"nextCursor":None,"total":len(rows)}}}
                self.assertIn("worker_inventory_identity_unverified",
                              orca_observe.inventory_flags("worker_list",payload))

    def test_unscoped_complete_looking_pages_do_not_certify_authority(self):
        result = {"workers": [], "page": {"hasMore": False, "nextCursor": None, "total": 0},
                  "scope": {"source": "all"}}
        self.assertEqual(orca_observe.inventory_flags("worker_list", {"result": result}), [])
        self.assertEqual(orca_observe.inventory_flags("task_list", {"result": {}}),
                         ["task_list_caller_run_scope_unverified"])

    def test_worker_liveness_does_not_follow_task_completion(self):
        row = {"workerState": "completed", "dispatchStatus": "completed",
               "projection": {"host": {"kind": "local", "id": "local"},
                              "liveness": {"verdict": "live"},
                              "resource": {"state": "owned"}}}
        self.assertEqual(orca_observe.worker_observation(row), "live")
        row["projection"]["liveness"]["verdict"] = "unverifiable"
        self.assertEqual(orca_observe.worker_observation(row), "unverifiable")
        row["projection"]["liveness"]["verdict"] = "exited"
        self.assertEqual(orca_observe.worker_observation(row),
                         "exit_reported_not_authorized")
        row["projection"]["resource"]["state"] = "transferred"
        self.assertEqual(orca_observe.worker_observation(row), "unverifiable")
        self.assertEqual(orca_observe.worker_observation({"workerState": "stopped"}),
                         "unverifiable")

    def test_worker_show_must_match_requested_dispatch(self):
        payload = {"result": {"dispatch": {"id": "d1"},
            "worker": {"dispatchId": "d1"},
            "projection": {"liveness": {"verdict": "live"}}}}
        self.assertEqual(orca_observe.worker_summary(payload, dispatch="d1"),
                         {"status": "live"})
        self.assertEqual(orca_observe.worker_summary(payload, dispatch="d2"),
                         {"status": "dispatch_identity_mismatch"})

    def test_worker_summary_keeps_unverifiable_and_live_separate(self):
        rows = [{"projection": {"liveness": {"verdict": "live"}}},
                {"workerState": "completed"},
                {"projection": {"liveness": {"verdict": "exited"},
                                "host": {"kind": "remote"},
                                "resource": {"state": "owned"}}}]
        summary = orca_observe.worker_summary({"result": {"workers": rows}})
        self.assertEqual(summary["counts"],
                         {"live": 1, "unverifiable": 2, "exit_reported_not_authorized": 0})

    def test_large_inventory_explicitly_truncated(self):
        result = orca_observe.shape([{"id": str(i)} for i in range(30)])
        self.assertEqual(result["count"], 30)
        self.assertEqual(len(result["sample"]), 20)
        self.assertTrue(result["truncated"])

    def test_timeout_is_not_evidence_of_exit(self):
        runner = Mock(side_effect=subprocess.TimeoutExpired(["orca"], 20))
        report = self.inspect(runner)
        self.assertEqual(report["observations"][0]["status"], "timeout")
        self.assertFalse(report["scope_complete"])

class ScopedTaskTests(unittest.TestCase):
    def run_payload(self, ids, cursor=None, runtime="private-runtime"):
        return {"ok": True, "_meta": {"runtimeId": runtime},
                "result": {"runs": [{"id": ident} for ident in ids], "nextCursor": cursor}}

    def task_payload(self, ident, runtime="private-runtime"):
        return {"ok": True, "_meta": {"runtimeId": runtime},
                "result": {"runId": ident, "count": 1,
                           "tasks": [{"id": "private-task", "spec": "private-prompt", "status": "completed"}]}}

    def scoped(self, runner, payload):
        with patch.object(orca_observe, "resolve_command", side_effect=lambda a: a):
            return orca_observe.observe_scoped_tasks(runner, payload, "private-runtime", b"x"*32)

    def test_all_calls_explicitly_run_scoped_and_redacted(self):
        runner = Mock(side_effect=[output(self.task_payload("run_one")), output(self.task_payload("run_two"))])
        row = self.scoped(runner, self.run_payload(["run_one", "run_two"]))
        self.assertEqual(row["status"], "json_observed")
        self.assertEqual(row["task_run_coverage"]["observed"], 2)
        self.assertEqual([c.args[0] for c in runner.call_args_list],
            [["orca", "orchestration", "task-list", "--run", ident, "--full", "--brief", "--json", "--environment", "local"]
             for ident in ("run_one", "run_two")])
        for secret in ("private-task", "private-prompt", "run_one", "run_two"):
            self.assertNotIn(secret, json.dumps(row))

    def test_no_unscoped_call_when_run_census_is_missing_or_invalid(self):
        for payload in (None, self.run_payload(["--bad"]), self.run_payload(["run_1", "run_1"]),
                        self.run_payload(["run_1"], runtime="other")):
            runner = Mock()
            row = self.scoped(runner, payload)
            self.assertNotEqual(row["status"], "json_observed")
            runner.assert_not_called()

    def test_partial_and_budget_exhaustion_are_not_success(self):
        ids = ["run_"+str(i) for i in range(12)]
        runner = Mock(side_effect=[output(self.task_payload(i)) for i in ids[:8]])
        row = self.scoped(runner, self.run_payload(ids, cursor="private-cursor"))
        self.assertEqual(runner.call_count, 8)
        self.assertIn("task_run_budget_exceeded", row["inventory_flags"])
        self.assertIn("task_run_page_partial_or_unknown", row["inventory_flags"])
        self.assertNotEqual(row["status"], "json_observed")

    def test_mismatch_count_and_failed_command_never_certify_scope(self):
        bad_count = self.task_payload("run_3")
        bad_count["result"]["count"] = 2
        runner = Mock(side_effect=[output(self.task_payload("other")),
            subprocess.CompletedProcess([], 1, "", "private-error"), output(bad_count)])
        row = self.scoped(runner, self.run_payload(["run_1", "run_2", "run_3"]))
        self.assertEqual(row["task_run_coverage"]["observed"], 0)
        self.assertEqual(set(row["inventory_flags"]), {"task_run_receipt_identity_unverified",
            "task_run_command_failed", "task_run_inventory_unverified"})
        self.assertNotIn("private-error", json.dumps(row))

    def test_duplicate_or_partial_task_inventory_does_not_certify_run(self):
        for case in ("duplicate","invalid_id","foreign_run","cursor","legacy","truncated","warnings"):
            payload=self.task_payload("run_one")
            result=payload["result"]
            if case=="duplicate":
                result["tasks"]*=2
                result["count"]=2
            elif case=="invalid_id":
                result["tasks"][0]["id"]="--bad"
            elif case=="foreign_run":
                result["tasks"][0]["runId"]="other"
            elif case=="cursor":
                result["nextCursor"]="more"
            elif case=="legacy":
                result["legacyReadOnly"]=True
            elif case=="truncated":
                result["truncated"]=True
            else:
                result["warnings"]=["unknown coverage"]
            row=self.scoped(Mock(return_value=output(payload)),self.run_payload(["run_one"]))
            self.assertEqual(row["task_run_coverage"]["observed"],0)
            self.assertIn("task_run_inventory_unverified",row["inventory_flags"])

    def test_integrated_capture_uses_observed_run_and_keeps_hold(self):
        first = ready_status()
        calls = []
        def invoke(args, **kwargs):
            calls.append(args)
            if args[1:3] == ["orchestration", "run-list"]:
                return output(self.run_payload(["run_one"]))
            if args[1:3] == ["orchestration", "task-list"]:
                return output(self.task_payload("run_one"))
            return output(first)
        with patch.object(orca_observe, "resolve_command", side_effect=lambda a: a):
            report = orca_observe.inspect(hostname="DESKTOP-I00527M", runner=invoke)
        row = next(r for r in report["observations"] if r["command"] == "task_list")
        self.assertEqual(row["task_run_coverage"]["observed"], 1)
        self.assertTrue(report["runtime_bookends_match"])
        self.assertFalse(report["dispatch_allowed"])
        self.assertFalse(report["scope_complete"])
        self.assertEqual([a for a in calls if a[1:3] == ["orchestration", "task-list"]],
                         [["orca", "orchestration", "task-list", "--run", "run_one", "--full", "--brief", "--json", "--environment", "local"]])


class CaptureBudgetAndParsingTests(unittest.TestCase):
    def test_duplicate_or_nonfinite_native_status_never_starts_observation(self):
        for raw in ('{"ok":false,"ok":true}', '{"ok":true,"extra":NaN}'):
            runner=Mock(return_value=subprocess.CompletedProcess([],0,raw,""))
            report=orca_observe.inspect(hostname="DESKTOP-I00527M",runner=runner)
            self.assertEqual(report["observations"][0]["status"],"unavailable_or_invalid_json")
            runner.assert_called_once()

    def test_capture_budget_exhaustion_prevents_more_commands(self):
        runner=Mock(return_value=output(ready_status()))
        with patch.object(orca_observe.time,"monotonic",side_effect=[0,0,0,301,301]):
            report=orca_observe.inspect(hostname="DESKTOP-I00527M",runner=runner)
        runner.assert_called_once()
        self.assertEqual(report["observations"][-1]["status"],"capture_budget_exhausted")
        self.assertFalse(report["runtime_bookends_match"])



    def test_parent_deadline_and_resolution_expiry_never_start_native_command(self):
        clock=[0]
        runner=Mock()
        def resolve(args):
            clock[0]=5
            return args
        with patch.object(orca_observe.time,"monotonic",side_effect=lambda:clock[0]), \
             patch.object(orca_observe,"resolve_command",side_effect=resolve):
            report,identity=orca_observe.inspect(hostname="DESKTOP-I00527M",runner=runner,
                                     _private=True,observation_deadline=5)
        runner.assert_not_called()
        self.assertIsNone(identity)
        self.assertEqual(report["observations"][0]["status"],"capture_budget_exhausted")

    def test_late_native_status_is_not_private_runtime_evidence(self):
        clock=[0]
        def invoke(*args,**kwargs):
            clock[0]=301
            return output(ready_status())
        runner=Mock(side_effect=invoke)
        with patch.object(orca_observe.time,"monotonic",side_effect=lambda:clock[0]):
            report,identity=orca_observe.inspect(hostname="DESKTOP-I00527M",
                                                  runner=runner,_private=True)
        runner.assert_called_once()
        self.assertIsNone(identity)
        self.assertEqual(report["observations"][0]["status"],"capture_budget_exhausted")
        self.assertNotIn("shape",report["observations"][0])
        self.assertFalse(report["runtime_bookends_match"])

    def test_wall_clock_rollback_withholds_private_identity(self):
        runner=Mock(return_value=output(ready_status()))
        ticks=iter(["2026-12-08T18:00:01Z","2026-12-08T18:00:00Z"])
        with patch.object(orca_observe,"iso",side_effect=lambda:next(ticks,"2026-12-08T18:00:02Z")):
            report,identity=orca_observe.inspect(hostname="DESKTOP-I00527M",
                                                  runner=runner,_private=True)
        self.assertIsNone(identity)
        self.assertFalse(report["runtime_bookends_match"])
        self.assertIn("observation_time_invalid",orca_observe.capture_window_findings(
            report["observations"],report["observed_at"]))

    def test_late_scoped_task_is_not_counted_and_no_followup_runs(self):
        fixture=ScopedTaskTests()
        clock=[0]
        def invoke(*args,**kwargs):
            clock[0]=10
            return output(fixture.task_payload("run_one"))
        runner=Mock(side_effect=invoke)
        with patch.object(orca_observe.time,"monotonic",side_effect=lambda:clock[0]):
            row=orca_observe.observe_scoped_tasks(runner,
                fixture.run_payload(["run_one","run_two"]),"private-runtime",b"x"*32,deadline=10)
        runner.assert_called_once()
        self.assertEqual(row["task_run_coverage"]["observed"],0)
        self.assertEqual(row["task_run_coverage"]["observed_aliases"],[])
        self.assertIn("task_capture_budget_exhausted",row["inventory_flags"])
        self.assertNotEqual(row["status"],"json_observed")

    def test_scoped_tasks_budget_exhaustion_never_retries(self):
        fixture=ScopedTaskTests()
        runner=Mock()
        with patch.object(orca_observe.time,"monotonic",return_value=10):
            row=orca_observe.observe_scoped_tasks(runner,fixture.run_payload(["run_one"]),
                    "private-runtime",b"x"*32,deadline=9)
        runner.assert_not_called()
        self.assertIn("task_capture_budget_exhausted",row["inventory_flags"])
        self.assertNotEqual(row["status"],"json_observed")
