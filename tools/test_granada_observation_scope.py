"""Explicit local diagnostics must never relax lab-only execution admission."""
import json
import unittest
from unittest.mock import Mock, patch
from granada_engine import observation_scope as scope, orca_observe as orca
from granada_engine import lab_provider_probe as probe, lab_provider_review
from granada_engine import orca_capture_review, supervisor
import test_granada_orca_observe as ofx
import test_granada_lab_provider_probe as pfx
import test_granada_orca_capture_review as cfx


class LocalScopeTests(unittest.TestCase):
    def test_default_lab_and_invalid_scope_rejected_before_io(self):
        runner = Mock()
        for value in (scope.LAB_ONLY, "anything_else"):
            with self.assertRaises(supervisor.SupervisorError):
                orca.inspect(hostname="other", scope=value, runner=runner)
            with self.assertRaises(supervisor.SupervisorError):
                probe.observe(hostname="other", scope=value, runner=runner)
        runner.assert_not_called()

    def test_local_observer_redacts_host_and_explicitly_targets_local(self):
        runner = Mock(return_value=ofx.output(ofx.ready_status()))
        with patch.object(orca, "resolve_command", side_effect=lambda a:a):
            report = orca.inspect(hostname="private-machine",scope=scope.LOCAL_OBSERVER,runner=runner)
        self.assertEqual(report["mode"],"development_local_diagnostics")
        self.assertEqual(report["host"],"local_observer")
        self.assertNotIn("private-machine",json.dumps(report))
        self.assertFalse(report["dispatch_allowed"])
        self.assertTrue(runner.call_count>1)
        self.assertTrue(all(c.args[0][-2:]==["--environment","local"] for c in runner.call_args_list))

    def test_local_observer_rejects_dispatch_selectors(self):
        runner=Mock()
        with self.assertRaises(supervisor.SupervisorError):
            orca.inspect(hostname="other",scope=scope.LOCAL_OBSERVER,runner=runner,
                         dispatch_ids=["private_dispatch"])
        runner.assert_not_called()

    def test_local_capture_cannot_pass_lab_review(self):
        report=cfx.fixture()
        report.update(mode="development_local_diagnostics",host="local_observer")
        self.assertIn("unsafe_or_unknown_report_contract",orca_capture_review.review(report)["findings"])
        self.assertNotIn("unsafe_or_unknown_report_contract",
                         orca_capture_review.review(report,local_observer=True)["findings"])
        self.assertFalse(orca_capture_review.review(report,local_observer=True)["dispatch_allowed"])

    def test_local_provider_mode_rejected_as_lab_evidence(self):
        runner=Mock(side_effect=OSError("not available"))
        get=Mock(side_effect=OSError("not available"))
        report=probe.observe(hostname="other",scope=scope.LOCAL_OBSERVER,runner=runner,
                             get=get,memory=lambda: (8192,4096))
        self.assertEqual(report["mode"],"development_local_provider_observation")
        self.assertIn("provider_observation_contract_invalid",lab_provider_review.review(report)["findings"])
        self.assertNotIn("provider_observation_contract_invalid",
                         lab_provider_review.review(report,local_observer=True)["findings"])
        self.assertFalse(report["dispatch_allowed"])
