"""Supervisor preview and local intent tests; no providers, Orca or Git."""
import contextlib
import copy
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from granada_engine import cli, supervisor, supervisor_intent
from granada_engine.master_bridge import MASTER

NOW = datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)
STAMP = NOW.isoformat()
REPO = "michels-lab/FoamLens"


def provider(agent, **fields):
    return {"agent": agent, "quota_group": agent, "state": "ready",
            "checked_at": STAMP, "no_extra_cost": True,
            "coordinator_verified": True, "runtime_id": "lab-fixture", **fields}


def fixture():
    return {"schema": 1, "host": "DESKTOP-I00527M", "scope_complete": True,
            "observed_at": STAMP, "runtime_id": "lab-fixture",
            "workers": [], "unresolved_intents": [],
            "manual_inventory_complete": True, "manual_sessions": [],
            "providers": [provider("grok"), provider("antigravity"), provider("codex")],
            "master": {"fresh_fetch": True, "observed_at": STAMP, "sha": "a"*40,
                       "approved": ["photo"], "excluded": [],
                       "queue": {"version": 7, "items": [
                           {"id": "photo", "repository": REPO, "priority": "P0",
                            "execution": "ready", "claim_status": "unclaimed",
                            "capability": "implementation"}]},
                       "claims": {"version": 1, "claims": {}, "history": []},
                       "registry": {"version": 2, "authority_repository": MASTER,
                                    "projects": [{"repository": REPO, "role": "application"}]},
                       "handoffs": {"latest": {}}}}


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.s = fixture()

    def evaluate(self):
        result = supervisor.evaluate(self.s, now=NOW)
        self.assertIs(result["dispatch_allowed"], False)
        return result

    def test_reactivated_source_never_overrides_task_or_production_hold(self):
        repo="michels-lab/LouderMe"
        self.s["master"]["queue"]["items"][0]["repository"]=repo
        self.s["master"]["registry"]["projects"][0]["repository"]=repo
        self.assertEqual(self.evaluate()["decision"],"propose_coordinator")
        self.s["master"]["queue"]["items"][0]["execution"]="waiting"
        self.assertEqual(self.evaluate()["decision"],"idle")
        self.s["master"]["queue"]["items"][0]["execution"]="ready"
        self.s["master"]["registry"]["projects"][0]["development_admission"]="standby"
        self.assertEqual(self.evaluate()["decision"],"idle")

    def test_preferred_and_no_mutation(self):
        before = copy.deepcopy(self.s)
        self.assertEqual(self.evaluate()["coordinator"], "grok")
        self.assertEqual(self.s, before)

    def test_grok_and_codex_quota_exhausted(self):
        self.s["providers"][0]["state"] = "quota_exhausted"
        self.s["providers"][2]["state"] = "quota_exhausted"
        self.assertEqual(self.evaluate()["coordinator"], "antigravity")

    def test_no_cost_unknown_or_stale_coordinator(self):
        self.s["providers"][0]["no_extra_cost"] = False
        self.s["providers"][1]["coordinator_verified"] = False
        self.s["providers"][2]["checked_at"] = (NOW-timedelta(hours=1)).isoformat()
        self.assertEqual(self.evaluate()["decision"], "wait")

    def test_shared_quota_group_blocked_even_after_old_failure(self):
        self.s["providers"][0].update(state="quota_exhausted",
                                      quota_group="shared", checked_at="2020-01-01T00:00:00Z")
        self.s["providers"][1]["quota_group"] = "shared"
        self.assertEqual(self.evaluate()["coordinator"], "codex")

    def test_no_activity_is_not_proof_of_exit(self):
        for state in ("lost", "unknown", "stopped"):
            self.s["workers"] = [{"dispatch_id": "d1", "runtime_id": "lab-fixture",
                                 "observed_at": STAMP, "state": state}]
            self.assertEqual(self.evaluate()["decision"], "hold")
        self.s["workers"][0]["exit_confirmed"] = True
        self.assertEqual(self.evaluate()["decision"], "propose_coordinator")

    def test_preserve_running_or_waiting_workers(self):
        for state in ("running", "waiting"):
            self.s["workers"] = [{"dispatch_id": "d1", "runtime_id": "lab-fixture",
                                 "observed_at": STAMP, "state": state}]
            self.assertEqual(self.evaluate()["decision"], "preserve")

    def test_manual_work_is_not_ignored_by_empty_dispatch_list(self):
        self.s["manual_inventory_complete"] = False
        self.assertEqual(self.evaluate()["decision"], "hold")
        self.s["manual_inventory_complete"] = True
        self.s["manual_sessions"] = [{"session_id": "manual-1",
            "runtime_id": "lab-fixture", "observed_at": STAMP, "state": "running"}]
        self.assertEqual(self.evaluate()["decision"], "preserve")
        self.s["manual_sessions"][0]["state"] = "stopped"
        self.assertEqual(self.evaluate()["decision"], "hold")
        self.s["manual_sessions"][0]["exit_confirmed"] = True
        self.assertEqual(self.evaluate()["decision"], "propose_coordinator")

    def test_wrong_host_stale_and_incomplete_inventory(self):
        for key, value in (("host", "Michel-DuarteHP"), ("scope_complete", False),
                           ("observed_at", "2020-01-01T00:00:00Z")):
            original = self.s[key]
            self.s[key] = value
            self.assertEqual(self.evaluate()["decision"], "hold")
            self.s[key] = original
        self.s["master"]["fresh_fetch"] = False
        self.assertEqual(self.evaluate()["decision"], "hold")

    def test_claim_and_intent_never_taken_over(self):
        self.s["unresolved_intents"] = [{"id": "pending"}]
        self.assertEqual(self.evaluate()["decision"], "hold")
        self.s["unresolved_intents"] = []
        self.s["master"]["claims"]["claims"]["photo"] = {
            "task_id": "photo", "repository": REPO, "owner": "other",
            "heartbeat_at": "2020-01-01T00:00:00Z"}
        self.assertEqual(self.evaluate()["decision"], "hold")

    def test_unrelated_claim_does_not_starve_independent_task(self):
        self.s["master"]["claims"]["claims"]["other"] = {
            "task_id": "other", "repository": "michels-lab/Michel-Software-Standards",
            "owner": "another"}
        self.assertEqual(self.evaluate()["task_id"], "photo")

    def test_handoff_overrides_queue_and_no_unapproved_work(self):
        self.s["master"]["handoffs"]["latest"]["photo"] = {"evidence_status": "verified"}
        self.assertEqual(self.evaluate()["decision"], "idle")
        self.s["master"]["handoffs"]["latest"] = {}
        self.s["master"]["approved"] = []
        self.assertEqual(self.evaluate()["decision"], "idle")

    def test_duplicate_provider_invalid(self):
        self.s["providers"].append(provider("grok"))
        with self.assertRaises(supervisor.SupervisorError):
            self.evaluate()

    def test_cli_preview_never_loads_engine(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "snapshot.json"
            source.write_text(json.dumps(self.s), encoding="utf-8")
            out = io.StringIO()
            real_evaluate = supervisor.evaluate
            with patch.object(cli, "_load") as load, patch.object(supervisor, "evaluate",
                    side_effect=lambda snapshot: real_evaluate(snapshot, now=NOW)):
                with contextlib.redirect_stdout(out):
                    self.assertEqual(cli.main(["supervisor-preview", "--snapshot", str(source)]), 0)
                load.assert_not_called()
            self.assertFalse(json.loads(out.getvalue())["dispatch_allowed"])
            self.assertEqual(json.loads(out.getvalue())["coordinator"], "grok")


class IntentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "intent.json"
        self.decision = supervisor.evaluate(fixture(), now=NOW)

    def test_concurrent_reserve_only_one(self):
        def reserve():
            try:
                return supervisor_intent.reserve(self.path, self.decision)["request_id"]
            except supervisor.SupervisorError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(lambda _: reserve(), range(2)))
        self.assertEqual(sum(x is not None for x in result), 1)
        self.assertEqual(len(supervisor_intent.unresolved(self.path)), 1)

    def test_restart_and_unknown_receipt_preserve_intent(self):
        row = supervisor_intent.reserve(self.path, self.decision)
        receipt = {**row, "source": "verified_fixture", "status": "unknown"}
        with self.assertRaises(supervisor.SupervisorError):
            supervisor_intent.reconcile(self.path, receipt)
        self.assertEqual(supervisor_intent.unresolved(self.path), [row])
        with self.assertRaises(supervisor.SupervisorError):
            supervisor_intent.reserve(self.path, self.decision)
        receipt.update(status="accepted", dispatch_id="dispatch_1")
        supervisor_intent.reconcile(self.path, receipt)
        self.assertEqual(supervisor_intent.unresolved(self.path)[0]["dispatch_id"], "dispatch_1")
        with self.assertRaises(supervisor.SupervisorError):
            supervisor_intent.reserve(self.path, self.decision)
        receipt.update(status="settled_no_live_worker", exit_confirmed=True)
        with self.assertRaises(supervisor.SupervisorError):
            supervisor_intent.reconcile(self.path, receipt)
        receipt["master_reconciled"] = True
        supervisor_intent.reconcile(self.path, receipt)
        self.assertEqual(supervisor_intent.unresolved(self.path), [])

    def test_accepted_intent_rejects_contradictory_rejection(self):
        row = supervisor_intent.reserve(self.path, self.decision)
        receipt = {**row, "source": "verified_fixture", "status": "accepted",
                   "dispatch_id": "dispatch_1"}
        supervisor_intent.reconcile(self.path, receipt)
        receipt.update(status="rejected_no_effect", dispatch_id=None)
        with self.assertRaises(supervisor.SupervisorError):
            supervisor_intent.reconcile(self.path, receipt)
        self.assertEqual(supervisor_intent.unresolved(self.path)[0]["dispatch_id"], "dispatch_1")

    def test_malformed_intent_file_never_recreated(self):
        for raw in (b'null',b'{"version":1,"pending":null,"pending":null,"last":null}',
                    b'{"version":true,"pending":null,"last":null}'):
            self.path.write_bytes(raw)
            with self.assertRaises(supervisor.SupervisorError):
                supervisor_intent.reserve(self.path,self.decision)
            self.assertEqual(self.path.read_bytes(),raw)

    def test_wrong_receipt_cannot_clear(self):
        row = supervisor_intent.reserve(self.path, self.decision)
        receipt = {**row, "source": "verified_fixture", "status": "rejected_no_effect",
                   "runtime_id": "other"}
        with self.assertRaises(supervisor.SupervisorError):
            supervisor_intent.reconcile(self.path, receipt)
        self.assertEqual(supervisor_intent.unresolved(self.path), [row])


if __name__ == "__main__":
    unittest.main()
