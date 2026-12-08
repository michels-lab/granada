"""No live Orca process, credentials or network in these tests."""
import json
import subprocess
import unittest
from unittest.mock import Mock, patch
from granada_engine import orca_observe
from granada_engine.supervisor import SupervisorError


class ObserveTests(unittest.TestCase):
    def inspect(self, runner, **kwargs):
        with patch.object(orca_observe, "resolve_command", side_effect=lambda a: a):
            return orca_observe.inspect(hostname="DESKTOP-I00527M",
                                        runner=runner, **kwargs)

    def test_fixed_readonly_calls_and_no_sensitive_output(self):
        runner = Mock(return_value=subprocess.CompletedProcess([], 0,
            '{"ok":true,"result":{"status":"running","token":"secret-token",'
            '"id":"secret-id","message":"secret-prompt"}}', "secret-error"))
        result = self.inspect(runner, dispatch_ids=["dispatch_abc"])
        self.assertEqual(runner.call_count, 10)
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
        payload = {"ok": True, "result": {"runtimeId": "private-runtime",
            "terminal": {"executionHostId": "private-host", "sessionId": "private-session"},
            "hostScope": {"hostIds": ["private-host"], "omittedHostIds": []}}}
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
