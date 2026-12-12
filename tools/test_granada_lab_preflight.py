"""Integrated preflight fixture tests: no real Orca, GitHub or providers."""
import copy
import json
import os
import unittest
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import Mock, patch
from contextlib import nullcontext
from granada_engine import cli, lab_preflight as preflight, master_bridge as bridge
from granada_engine.supervisor import LAB
from test_granada_orca_capture_review import fixture as capture_fixture

SHA = "a"*40


def docs():
    repo = "michels-lab/FoamLens"
    return {
        bridge.QUEUE: {"version": 7, "items": [{"id": "private-task",
            "repository": repo, "priority": "P1", "execution": "ready",
            "claim_status": "unclaimed", "capability": "qa"}]},
        bridge.CLAIMS: {"version": 1, "claims": {}, "history": []},
        bridge.APPS: {"version": 2, "authority_repository": bridge.MASTER,
                      "projects": [{"repository": repo, "role": "application"}]},
        bridge.HANDOFFS: {"version": 1, "latest": {}},
    }


def checkout_fixture(*, remote_end=SHA, fetched=SHA, documents=None):
    obj = Mock()
    obj.transaction.side_effect = nullcontext
    obj.pending_transaction.return_value = None
    documents = documents or docs()
    heads = iter([SHA, remote_end])
    def git(*args):
        if args == ("ls-remote", "--exit-code", "origin", preflight.REF):
            return next(heads) + "\t" + preflight.REF
        if args == ("fetch", "--no-tags", "--no-recurse-submodules", "origin", preflight.REF):
            return ""
        if args == ("rev-parse", "--verify", "FETCH_HEAD"):
            return fetched
        if args[0] == "show" and args[1].startswith(SHA + ":"):
            return json.dumps(documents[args[1].split(":", 1)[1]])
        raise AssertionError("unexpected git operation")
    obj.git.side_effect = git
    return obj


class LabPreflightTests(unittest.TestCase):
    def test_ambiguous_master_json_and_expected_contract_rejected(self):
        obj=Mock()
        obj.git.return_value='{"version":1,"version":2}'
        with self.assertRaises(ValueError):
            preflight._read_doc(obj,SHA,bridge.QUEUE)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"claim.json"
            for raw in ('{"task_id":"one","task_id":"two"}','{"claim_commit":NaN}'):
                path.write_text(raw,encoding="utf-8")
                with self.assertRaises(ValueError):
                    preflight.read_expected(path)


    def test_expected_claim_requires_independent_regular_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/"claim.json"
            path.write_text('{"task_id":"private-task"}',encoding="utf-8")
            self.assertEqual(preflight.read_expected(path),{"task_id":"private-task"})
            alias=root/"claim-alias.json"
            os.link(path,alias)
            for invalid in (path,alias,root,root/"missing.json"):
                with self.assertRaisesRegex(preflight.PreflightError,"expected_claim_unreadable_or_unsafe"):
                    preflight.read_expected(invalid)
            alias.unlink()
            path.write_bytes(b" "*(preflight.MAX_EXPECTED_BYTES+1))
            with self.assertRaisesRegex(preflight.PreflightError,"expected_claim_unreadable_or_unsafe"):
                preflight.read_expected(path)

    def test_provider_observation_cannot_omit_its_primary_capture(self):
        with patch.object(preflight.orca_observe,"inspect") as inspect, \
             patch.object(bridge,"MasterCheckout") as checkout:
            with self.assertRaisesRegex(preflight.PreflightError,"requires_included_capture"):
                preflight.run(hostname=LAB,master_checkout="unused",include_providers=True)
            inspect.assert_not_called()
            checkout.assert_not_called()

    def test_single_revision_and_readonly_calls(self):
        obj = checkout_fixture()
        snap = preflight.authority_snapshot(obj)
        self.assertEqual(snap["sha"], SHA)
        self.assertTrue(snap["fresh_fetch"])
        obj.transaction.assert_called_once_with()
        self.assertEqual(obj.git.call_count, 8)
        self.assertEqual(obj.verify_origin.call_count,2)
        self.assertEqual(obj.pending_transaction.call_count, 2)
        self.assertNotIn("checkout", [c.args[0] for c in obj.git.call_args_list])
        obj.claim.assert_not_called()

    def test_development_capture_preserves_invalid_legacy_records_without_blocking_read(self):
        data=docs()
        data[bridge.CLAIMS]["reservation_mode"]="disabled"
        data[bridge.CLAIMS]["claims"]["private-task"]=None
        data[bridge.HANDOFFS]["history"]=[]
        obj=checkout_fixture(documents=data)
        obj.pending_transaction.side_effect=bridge.BridgeError("invalid legacy intent")
        snap=preflight.authority_snapshot(obj,development=True)
        self.assertEqual(snap["sha"],SHA)
        self.assertEqual(snap["pending_legacy_transaction"],"review_required")
        self.assertIsNone(snap["claims"]["claims"]["private-task"])
        obj.reconcile_pending.assert_not_called()
        obj.claim.assert_not_called()
        self.assertNotIn("checkout",[call.args[0] for call in obj.git.call_args_list])

    def test_development_capture_reports_legacy_transaction_created_during_read(self):
        obj=checkout_fixture()
        obj.pending_transaction.side_effect=[None,{"commit":SHA}]
        self.assertEqual(preflight.authority_snapshot(obj,development=True)["pending_legacy_transaction"],"present")
        obj.reconcile_pending.assert_not_called()


    def test_changed_valid_origin_spelling_withholds_authority(self):
        obj=checkout_fixture()
        obj.verify_origin.side_effect=[("first","first"),("first","second")]
        with self.assertRaisesRegex(preflight.PreflightError,"origin_changed"):
            preflight.authority_snapshot(obj)
        obj.reconcile_pending.assert_not_called()

    def test_changed_remote_or_fetch(self):
        for params in ({"remote_end": "b"*40}, {"fetched": "b"*40}):
            with self.assertRaises(preflight.PreflightError):
                preflight.authority_snapshot(checkout_fixture(**params))

    def test_pending_transaction_is_never_reconciled(self):
        obj = checkout_fixture()
        obj.pending_transaction.return_value = {"commit": SHA}
        with self.assertRaisesRegex(preflight.PreflightError, "transaction_unresolved"):
            preflight.authority_snapshot(obj)
        obj.git.assert_not_called()
        obj.reconcile_pending.assert_not_called()

    def test_pending_transaction_appears_mid_capture(self):
        obj = checkout_fixture()
        obj.pending_transaction.side_effect = [None, {"commit": SHA}]
        with self.assertRaisesRegex(preflight.PreflightError, "transaction_unresolved"):
            preflight.authority_snapshot(obj)

    def test_wrong_host_never_calls_either_adapter(self):
        with patch.object(preflight.orca_observe, "inspect") as inspect, \
             patch.object(bridge, "MasterCheckout") as checkout:
            with self.assertRaisesRegex(preflight.PreflightError, "lab_host_required"):
                preflight.run(master_checkout="unused", hostname="not-lab")
            inspect.assert_not_called()
            checkout.assert_not_called()

    def test_orca_only_remains_hold(self):
        with patch.object(preflight.orca_observe, "inspect", return_value=capture_fixture()), \
             patch.object(bridge, "MasterCheckout") as checkout:
            out = preflight.run(hostname=LAB)
        checkout.assert_not_called()
        self.assertFalse(out["dispatch_allowed"])
        self.assertEqual(out["master"]["status"], "not_requested")
        self.assertNotIn("capture", out)


    def test_expired_outer_budget_skips_master_and_is_retained_for_review(self):
        from granada_engine import observation_budget, lab_evidence_review
        clock=[0]
        def capture(**kwargs):
            self.assertEqual(kwargs["observation_deadline"],600)
            clock[0]=600
            return capture_fixture()
        with patch.object(observation_budget.time,"monotonic",side_effect=lambda:clock[0]), \
             patch.object(preflight.orca_observe,"inspect",side_effect=capture), \
             patch.object(bridge,"MasterCheckout") as checkout:
            result=preflight.run(hostname=LAB,master_checkout="unused",include_capture=True)
        checkout.assert_not_called()
        self.assertTrue(result["budget_exhausted"])
        self.assertEqual(result["master"]["status"],"hold")
        self.assertIn("preflight_monotonic_budget_exhausted",lab_evidence_review.review(result)["findings"])

    def test_master_git_inherits_remaining_budget_and_rejects_late_result(self):
        from granada_engine import observation_budget
        from types import SimpleNamespace
        clock=[0]
        obj=object.__new__(bridge.MasterCheckout)
        obj.root=Path(".")
        obj._observation_deadline=3
        def run(*args,**kwargs):
            self.assertEqual(kwargs["timeout"],3)
            clock[0]=3
            return SimpleNamespace(returncode=0,stdout="late")
        with patch.object(observation_budget.time,"monotonic",side_effect=lambda:clock[0]), \
             patch.object(bridge.quiet_process,"run",side_effect=run) as runner:
            for _ in range(2):
                with self.assertRaises(TimeoutError):
                    obj.git("ls-remote")
        runner.assert_called_once()

    def test_master_and_orca_integrated_no_implicit_approval(self):
        with patch.object(preflight.orca_observe, "inspect", return_value=capture_fixture()), \
             patch.object(bridge, "MasterCheckout", return_value=checkout_fixture()):
            out = preflight.run(master_checkout="unused", hostname=LAB, include_capture=True)
        self.assertEqual(out["master"]["status"], "revision_observed")
        self.assertEqual(out["master"]["supported_tasks"], 1)
        self.assertEqual(out["master"]["approved_tasks"], 0)
        self.assertIn("capture", out)
        self.assertNotIn("private-task", json.dumps(out))
        self.assertFalse(out["dispatch_allowed"])
        self.assertFalse(out["claim_mutation_allowed"])

    def test_disabled_reservation_mode_is_advisory_and_redacted(self):
        d=docs()
        d[bridge.CLAIMS]["reservation_mode"]="disabled"
        d[bridge.CLAIMS]["claims"]["private-task"]={"task_id":"private-task",
                 "repository":"michels-lab/FoamLens","owner":"private-owner"}
        d[bridge.HANDOFFS]["history"]=[]
        with patch.object(preflight.orca_observe,"inspect",return_value=capture_fixture()), \
             patch.object(bridge,"MasterCheckout",return_value=checkout_fixture(documents=d)):
            out=preflight.run(master_checkout="unused",hostname=LAB)
        master=out["master"]
        self.assertEqual(master["reservation_mode"],"disabled")
        self.assertEqual(master["human_candidates"],1)
        self.assertEqual(master["historical_reservation_records"],1)
        self.assertNotIn("active_reservations",master)
        self.assertNotIn("private-owner",json.dumps(out))
        self.assertFalse(out["dispatch_allowed"])

    def test_current_reservation_free_capture_roundtrips_offline_with_advisories(self):
        from granada_engine import lab_evidence_review as review
        d=docs()
        d[bridge.CLAIMS]["reservation_mode"]="disabled"
        d[bridge.CLAIMS]["claims"]["private-task"]=None
        d[bridge.HANDOFFS]["history"]=[]
        obj=checkout_fixture(documents=d)
        obj.pending_transaction.side_effect=bridge.BridgeError("private invalid legacy transaction")
        capture=capture_fixture()
        now=datetime.now(timezone.utc).isoformat()
        capture["observed_at"]=now
        for row in capture["observations"]:
            row["started_at"]=row["finished_at"]=now
        # Start must precede fixture observation; use an explicit UTC clock
        # value for the collector start without mutating the native adapter.
        with patch.object(preflight.orca_observe,"inspect",return_value=capture), \
             patch.object(bridge,"MasterCheckout",return_value=obj), \
             patch.object(preflight,"datetime",wraps=datetime) as clock:
            clock.now.side_effect=[datetime.fromisoformat(now),datetime.fromisoformat(now),
                                   datetime.fromisoformat(now)]
            out=preflight.run(master_checkout="unused",hostname=LAB,include_capture=True,
                              expected={"task_id":"private-task"})
        result=review.review(out,now=datetime.fromisoformat(now))
        self.assertEqual(result["structural_status"],"structural_checks_passed",result)
        self.assertEqual(out["master"]["historical_records_status"],"review_required")
        self.assertIsNone(out["master"]["historical_reservation_records"])
        self.assertEqual(result["master_advisories"],[
            "historical_reservation_records_require_review","legacy_transaction_requires_review",
            "legacy_claim_not_current_authority"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertNotIn("private-task",json.dumps(out))
        obj.reconcile_pending.assert_not_called()
        obj.claim.assert_not_called()

    def test_legacy_mode_unresolved_transaction_still_holds(self):
        obj=checkout_fixture()
        obj.pending_transaction.return_value={"commit":SHA}
        with patch.object(preflight.orca_observe,"inspect",return_value=capture_fixture()), \
             patch.object(bridge,"MasterCheckout",return_value=obj):
            out=preflight.run(master_checkout="unused",hostname=LAB)
        self.assertEqual(out["master"],{"status":"hold","reason":"master_transaction_unresolved"})
        obj.reconcile_pending.assert_not_called()
        obj.claim.assert_not_called()

    def test_expected_claim_review_does_not_create_claim(self):
        expected = dict(task_id="private-task", repository="michels-lab/FoamLens",
                        owner="granada-unique", branch="granada/test", claim_commit=SHA)
        obj = checkout_fixture()
        with patch.object(preflight.orca_observe, "inspect", return_value=capture_fixture()), \
             patch.object(bridge, "MasterCheckout", return_value=obj):
            out = preflight.run(master_checkout="unused", expected=expected, hostname=LAB)
        self.assertIn("claim_identity_mismatch", out["master"]["claim_review"]["findings"])
        obj.claim.assert_not_called()
        self.assertFalse(out["dispatch_allowed"])

    def test_failure_is_redacted(self):
        with patch.object(preflight.orca_observe, "inspect", return_value=capture_fixture()), \
             patch.object(bridge, "MasterCheckout", side_effect=OSError("private-path")):
            out = preflight.run(master_checkout="unused", hostname=LAB)
        self.assertEqual(out["master"]["status"], "hold")
        self.assertNotIn("private-path", json.dumps(out))

    def test_invalid_master_documents_hold(self):
        d = docs()
        d[bridge.APPS]["version"] = 99
        with patch.object(preflight.orca_observe, "inspect", return_value=capture_fixture()), \
             patch.object(bridge, "MasterCheckout", return_value=checkout_fixture(documents=d)):
            out = preflight.run(master_checkout="unused", hostname=LAB)
        self.assertEqual(out["master"]["status"], "hold")

    def test_expected_needs_explicit_checkout(self):
        with patch.object(preflight.orca_observe, "inspect") as inspect:
            with self.assertRaisesRegex(preflight.PreflightError, "requires_master_checkout"):
                preflight.run(hostname=LAB, expected={})
            inspect.assert_not_called()

    def test_public_cli_returns_hold_exit_code(self):
        from contextlib import redirect_stdout
        import io
        with patch.object(preflight, "run", return_value={"dispatch_allowed": False, "status": "hold"}) as run, \
             redirect_stdout(io.StringIO()) as out:
            code = cli.main(["supervisor-lab-preflight", "--master-checkout", "unused",
                             "--include-capture", "--dispatch", "d1"])
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(out.getvalue())["dispatch_allowed"])
        run.assert_called_once_with(master_checkout="unused", expected=None,
                                    dispatch_ids=["d1"], include_capture=True, include_providers=False)


if __name__ == "__main__":
    unittest.main()
