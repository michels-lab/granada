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
        self.assertEqual(runner.call_count, 4)
        self.assertEqual(runner.call_args_list[0].args[0], ["orca","status","--json"])
        self.assertEqual(runner.call_args_list[-1].args[0],
            ["orca","orchestration","worker-show","--dispatch","dispatch_abc","--full","--json"])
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

    def test_timeout_is_not_evidence_of_exit(self):
        runner = Mock(side_effect=subprocess.TimeoutExpired(["orca"], 20))
        report = self.inspect(runner)
        self.assertEqual(report["observations"][0]["status"], "timeout")
        self.assertFalse(report["scope_complete"])
