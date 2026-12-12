"""Targeted receipt regressions: fake process responses, no actual Orca."""
import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from granada_engine import orca_worker_receipt as receipt
from granada_engine.supervisor import SupervisorError
from test_granada_orca_observe import ready_status, output


class WorkerReceiptTests(unittest.TestCase):
    def setUp(self):
        self.selector = {"runtime_id": "private-runtime", "dispatch_id": "private-dispatch"}
        self.runtime = ready_status()
        self.row = {"dispatchId": "private-dispatch", "projection": {
            "host": {"kind": "local"}, "resource": {"state": "owned"},
            "liveness": {"verdict": "exited"}, "stage": {"worker": "stopped"}}}
        self.fleet = {"ok": True, "_meta": {"runtimeId": "private-runtime"}, "result": {
            "workers": [copy.deepcopy(self.row)], "scope": {"source": "all"},
            "page": {"total": 1, "hasMore": False, "nextCursor": None}}}
        self.worker = {"ok": True, "_meta": {"runtimeId": "private-runtime"}, "result": {
            "dispatch": {"id": "private-dispatch"}, "worker": {"dispatchId": "private-dispatch", "state": "stopped"},
            "projection": copy.deepcopy(self.row["projection"])}}

    def run_observation(self, last=None, *, skip_direct=False):
        payloads = [self.runtime, self.fleet]
        if not skip_direct:
            payloads.append(self.worker)
        payloads.append(last or self.runtime)
        runner = Mock(side_effect=[output(p) for p in payloads])
        with patch.object(receipt, "resolve_command", side_effect=lambda a: a):
            report = receipt.observe(self.selector, runner=runner, hostname="DESKTOP-I00527M")
        return report, runner

    def test_consistent_exit_does_not_grant_exit_or_release(self):
        report, runner = self.run_observation()
        self.assertEqual(report["status"], "consistent_observation")
        self.assertEqual(report["direct_liveness"], "exit_reported_not_authorized")
        for key in ("exit_confirmed", "request_binding_verified", "authenticity_verified",
                    "dispatch_allowed", "claim_mutation_allowed"):
            self.assertIs(report[key], False)
        self.assertNotIn("private-", json.dumps(report))
        self.assertEqual(runner.call_count, 4)
        self.assertEqual(runner.call_args_list[2].args[0],
            ["orca", "orchestration", "worker-show", "--dispatch", "private-dispatch", "--full", "--environment", "local", "--json"])

    def test_live_never_inferred_from_completed_task(self):
        self.worker["result"]["projection"]["liveness"]["verdict"] = "live"
        self.worker["result"]["dispatch"]["status"] = "completed"
        report, _ = self.run_observation()
        self.assertIn("worker_observations_disagree", report["findings"])
        self.assertEqual(report["direct_liveness"], "live")

    def test_duplicate_or_partial_fleet(self):
        self.fleet["result"]["workers"].append(copy.deepcopy(self.row))
        self.fleet["result"]["page"]["total"] = 2
        report, runner = self.run_observation(skip_direct=True)
        self.assertIn("fleet_dispatch_not_unique", report["findings"])
        self.assertEqual(runner.call_count,3)
        self.fleet["result"]["workers"].pop()
        self.fleet["result"]["page"]["hasMore"] = True
        report, _ = self.run_observation(skip_direct=True)
        self.assertIn("fleet_scope_incomplete", report["findings"])

    def test_conflicting_fleet_terminal_blocks_direct_consistency(self):
        self.fleet["result"]["workers"][0]["agentTerminalHandle"]="private-terminal"
        other=copy.deepcopy(self.fleet["result"]["workers"][0])
        other["dispatchId"]="other-dispatch"
        self.fleet["result"]["workers"].append(other)
        self.fleet["result"]["page"]["total"]=2
        report,_=self.run_observation()
        self.assertEqual(report["status"],"review_required")
        self.assertIn("fleet_terminal_custody_conflict",report["findings"])
        self.assertFalse(report["exit_confirmed"])

    def test_runtime_restart_or_wrong_direct_identity(self):
        changed = ready_status()
        changed["result"]["app"]["pid"] = 99
        report, _ = self.run_observation(changed)
        self.assertIn("runtime_changed_during_observation", report["findings"])
        self.worker["result"]["worker"]["dispatchId"] = "other"
        report, _ = self.run_observation()
        self.assertIn("worker_liveness_unverifiable", report["findings"])

    def test_foreign_runtime_and_version_never_certified(self):
        self.worker["_meta"]["runtimeId"] = "foreign"
        report, _ = self.run_observation()
        self.assertIn("worker_runtime_mismatch", report["findings"])
        self.runtime = ready_status(version="1.4.999")
        report, runner = self.run_observation()
        self.assertEqual(runner.call_count, 1)
        self.assertIn("opening_runtime_not_source_pinned", report["findings"])

    def test_transition_and_conflicting_fleet_stage_do_not_call_worker_show(self):
        for value in ("starting","stopping",None,"future"):
            self.fleet["result"]["workers"][0]["projection"]["stage"]["worker"]=value
            result, runner=self.run_observation(skip_direct=True)
            self.assertIn("native_worker_transition_or_stage_unverified",result["findings"])
            self.assertTrue(all("worker-show" not in c.args[0] for c in runner.call_args_list))
        self.fleet["result"]["workers"][0]["projection"]["stage"]["worker"]="stopped"
        self.fleet["result"]["workers"][0]["workerState"]="starting"
        result,runner=self.run_observation(skip_direct=True)
        self.assertEqual(runner.call_count,3)
        self.assertFalse(result["exit_confirmed"])

    def test_prequery_custody_conflict_preserves_redacted_report(self):
        self.fleet["result"]["workers"][0]["resource"]={"ownershipState":"released"}
        report, runner=self.run_observation(skip_direct=True)
        self.assertEqual(report["status"],"review_required")
        self.assertEqual(report["custody"]["status"],"contradictory")
        self.assertTrue(receipt.orca_custody.valid_report(report["custody"]))
        self.assertIn("custody_projection_state_mismatch",report["findings"])
        self.assertFalse(report["exit_confirmed"])
        self.assertFalse(report["dispatch_allowed"])
        self.assertEqual(runner.call_count,3)
        self.assertTrue(all("worker-show" not in c.args[0] for c in runner.call_args_list))

    def test_wrong_projection_dispatch_never_queries_native_worker(self):
        self.fleet["result"]["workers"][0]["projection"]["dispatchId"]="other-dispatch"
        report,runner=self.run_observation(skip_direct=True)
        self.assertIn("native_worker_transition_or_stage_unverified",report["findings"])
        self.assertEqual(runner.call_count,3)

    def test_contradictory_direct_stage_is_not_consistent(self):
        self.worker["result"]["projection"]["stage"]["worker"]="starting"
        report,_=self.run_observation()
        self.assertEqual(report["status"],"review_required")
        self.assertIn("native_worker_stage_changed_during_observation",report["findings"])

    def test_invalid_selector_or_host_never_calls_process(self):
        runner = Mock()
        with self.assertRaises(ValueError):
            receipt.observe({"runtime_id": "private-runtime", "dispatch_id": "& whoami"}, runner=runner)
        with self.assertRaises(SupervisorError):
            receipt.observe(self.selector, runner=runner, hostname="wrong-host")
        runner.assert_not_called()

    def test_duplicate_selector_json_and_oversized_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "selector.json"
            path.write_text('{"runtime_id":"a","runtime_id":"b","dispatch_id":"x"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                receipt.read_selector(path)
            path.write_bytes(b"x" * (receipt.MAX_SELECTOR + 1))
            with self.assertRaises(ValueError):
                receipt.read_selector(path)

    def test_nested_handoff_or_remote_worker_refuses_exit_projection(self):
        for field,value in (("server","other"),("coordinatedFrom","handoff"),("handedOnTo","other")):
            self.worker["result"]["worker"][field]=value
            report,_=self.run_observation()
            self.assertEqual(report["direct_liveness"],"unverifiable")
            self.assertFalse(report["exit_confirmed"])
            self.worker["result"]["worker"].pop(field)

    def test_strict_native_json_rejects_nonfinite_values(self):
        payload=output(self.worker)
        payload.stdout=payload.stdout.replace('"ok": true','"ok": true, "bad": 1e999')
        runner=Mock(side_effect=[output(self.runtime),output(self.fleet),payload,output(self.runtime)])
        with patch.object(receipt,"resolve_command",side_effect=lambda a:a):
            report=receipt.observe(self.selector,runner=runner,hostname="DESKTOP-I00527M")
        self.assertIn("worker_unavailable",report["findings"])
        self.assertFalse(report["exit_confirmed"])

    def test_budget_exhaustion_prevents_additional_commands(self):
        runner=Mock(return_value=output(self.runtime))
        # Opening status finishes within the shared budget; the next call
        # starts after exhaustion. Include resolution and decoding checks.
        ticks=iter([0,0,0,0,0])
        with patch.object(receipt.time,"monotonic",side_effect=lambda:next(ticks,91)):
            with patch.object(receipt,"resolve_command",side_effect=lambda a:a):
                report=receipt.observe(self.selector,runner=runner,hostname="DESKTOP-I00527M")
        self.assertEqual(runner.call_count,1)
        self.assertIn("fleet_budget_exhausted",report["findings"])
        self.assertFalse(report["exit_confirmed"])


    def test_resolution_time_is_inside_native_budget(self):
        clock=[0]
        def resolve(args):
            clock[0]=receipt.MAX_DURATION
            return args
        runner=Mock()
        with patch.object(receipt.time,"monotonic",side_effect=lambda:clock[0]), \
             patch.object(receipt,"resolve_command",side_effect=resolve):
            report=receipt.observe(self.selector,runner=runner,hostname="DESKTOP-I00527M")
        runner.assert_not_called()
        self.assertEqual(report["observations"],[])
        self.assertIn("status_budget_exhausted",report["findings"])


    def test_wall_clock_jump_invalidates_direct_projection(self):
        with patch.object(receipt,"iso",side_effect=["2026-12-12T12:00:00+00:00",
                                                    "2026-12-12T12:01:31+00:00"]):
            report,_=self.run_observation()
        self.assertEqual(report["status"],"review_required")
        self.assertIn("observation_wall_window_invalid",report["findings"])
        self.assertFalse(report["exit_confirmed"])

    def test_timeout_preserves_uncertainty(self):
        runner = Mock(side_effect=[output(self.runtime), subprocess.TimeoutExpired("orca", 20),
                                   output(self.runtime)])
        with patch.object(receipt, "resolve_command", side_effect=lambda a: a):
            report = receipt.observe(self.selector, runner=runner, hostname="DESKTOP-I00527M")
        self.assertIn("fleet_unavailable", report["findings"])
        self.assertFalse(report["exit_confirmed"])
