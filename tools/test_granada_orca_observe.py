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

    def test_fixed_readonly_calls_and_no_sensitive_output(self):
        payload = ready_status()
        payload["result"].update(status="running", token="secret-token",
                                 id="secret-id", message="secret-prompt")
        runner = Mock(return_value=output(payload))
        result = self.inspect(runner, dispatch_ids=["dispatch_abc"])
        self.assertEqual(runner.call_count, 12)
        self.assertTrue(result["runtime_bookends_match"])
        self.assertTrue(result["source_contract"]["observed_version_matches"])
        self.assertEqual(runner.call_args_list[0].args[0], ["orca","status","--json"])
        self.assertEqual(runner.call_args_list[-2].args[0],
            ["orca","orchestration","worker-show","--dispatch","dispatch_abc","--full","--json"])
        self.assertEqual(runner.call_args_list[-1].args[0], ["orca","status","--json"])
        for command in (["orca","agent","list","--json"], ["orca","agent","installed","--json"],
                        ["orca","terminal","list","--json"], ["orca","automations","list","--json"]):
            self.assertIn(command, [call.args[0] for call in runner.call_args_list])
        self.assertNotIn("secret", json.dumps(result))
        self.assertFalse(result["scope_complete"])
        self.assertFalse(result["dispatch_allowed"])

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
        runner = Mock(side_effect=[output(first)] + [output(first)]*9 + [output(changed)])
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
