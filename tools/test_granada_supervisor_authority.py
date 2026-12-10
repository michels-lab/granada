"""Reservation-free authority and exact package decision, synthetic observations only."""
import copy
import unittest
from datetime import datetime, timezone

from granada_engine import supervisor, supervisor_cycle, source_contract

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


def package(snapshot, task, repo, base="b"*40):
    doc = {"schema": 2, "task_id": task, "repository": repo, "base_sha": base,
           "brief": "Fixture reviewed change", "changes": [{"path":"helper.py",
           "action":"add","syntax":"python","previous_blob":None}]}
    contract = source_contract.decode(doc)
    return {"contract": doc, "source_proof": contract.source_proof(),
            "observed_at": NOW.isoformat(), "master_sha": snapshot["master"]["sha"],
            "branch": "granada/" + task, "expected_head": base, "git_conflict_state": "clear"}


def fixture():
    snapshot = supervisor_cycle.fixture(NOW)
    snapshot["schema"] = 2
    master = snapshot["master"]
    master["claims"]["reservation_mode"] = "disabled"
    master["handoffs"]["history"] = []
    master["reviewed_packages"] = [package(snapshot, row["id"], row["repository"])
                                    for row in master["queue"]["items"]]
    return snapshot


class AuthorityTests(unittest.TestCase):
    def setUp(self):
        self.s = fixture()

    def evaluate(self):
        return supervisor.evaluate(self.s, now=NOW)

    def test_legacy_reservations_and_queue_flags_not_admission_gates(self):
        master = self.s["master"]
        master["claims"]["claims"]["fixture-a"] = {"task_id":"fixture-a",
            "repository":"michels-lab/FoamLens", "owner":"historical"}
        master["queue"]["items"][0]["claim_status"] = "active"
        before = copy.deepcopy(self.s)
        result = self.evaluate()
        self.assertEqual(result["task_id"], "fixture-a")
        self.assertEqual(result["contract_sha256"], master["reviewed_packages"][0]["source_proof"]["contract_sha256"])
        self.assertEqual(result["expected_head"], "b"*40)
        self.assertFalse(result["dispatch_allowed"])
        self.assertEqual(self.s, before)

    def test_conflict_or_stale_review_does_not_starve_other_repository(self):
        first = self.s["master"]["reviewed_packages"][0]
        for state in ("active", "unknown"):
            first["git_conflict_state"] = state
            result = self.evaluate()
            self.assertEqual(result["task_id"], "fixture-b")
            self.assertIn("fixture-a", result["task_withheld"])
        first["git_conflict_state"] = "clear"
        first["master_sha"] = "c"*40
        self.assertEqual(self.evaluate()["task_id"], "fixture-b")

    def test_policy_and_missing_contract_hold(self):
        self.s["master"]["claims"].pop("reservation_mode")
        self.assertEqual(self.evaluate()["decision"], "hold")
        self.s["master"]["claims"]["reservation_mode"] = "disabled"
        self.s["master"]["reviewed_packages"] = []
        self.assertEqual(self.evaluate()["decision"], "hold")

    def test_invalid_source_proof_and_duplicate_package_fail_closed(self):
        original = copy.deepcopy(self.s)
        self.s["master"]["reviewed_packages"][0]["source_proof"]["base_sha"] = "d"*40
        with self.assertRaises(supervisor.SupervisorError):
            self.evaluate()
        self.s = original
        self.s["master"]["reviewed_packages"].append(copy.deepcopy(self.s["master"]["reviewed_packages"][0]))
        with self.assertRaises(supervisor.SupervisorError):
            self.evaluate()

    def test_existing_evidence_and_provider_failover_use_same_policy(self):
        row = {"task_id":"fixture-a","repository":"michels-lab/FoamLens",
               "handoff_id":"proof","status":"completed","evidence_status":"verified"}
        self.s["master"]["handoffs"] = {"version":1,"latest":{"fixture-a":row},"history":[row]}
        self.s["providers"][0]["state"] = "quota_exhausted"
        result = self.evaluate()
        self.assertEqual((result["task_id"], result["coordinator"]), ("fixture-b","antigravity"))
        self.assertFalse(result["dispatch_allowed"])


if __name__ == "__main__":
    unittest.main()
