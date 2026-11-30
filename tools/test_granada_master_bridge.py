"""Offline authority bridge tests: no live claims, network or Git mutation."""
import unittest
from unittest.mock import Mock
from granada_engine import master_bridge as bridge

class AuthorityTests(unittest.TestCase):
    def setUp(self):
        self.repo = "michels-lab/FoamLens"
        self.item = {"id": "photo", "repository": self.repo, "priority": "P1",
                     "execution": "ready", "claim_status": "unclaimed",
                     "capability": "implementation", "title": "Photo"}
        self.queue = {"version": 7, "items": [self.item]}
        self.claims = {"version": 1, "claims": {}, "history": []}
        self.registry = {"version": 2, "authority_repository": bridge.MASTER,
                         "projects": [{"repository": self.repo, "role": "application"}]}

    def plan(self, approved=("photo",), excluded=()):
        return bridge.plan(self.queue, self.claims, self.registry, approved, excluded)

    def test_explicit_approved_contract_required(self):
        self.assertFalse(self.plan(approved=())[0]["eligible"])
        self.assertTrue(self.plan()[0]["eligible"])

    def test_no_takeover_even_if_old(self):
        self.claims["claims"]["photo"] = {"task_id": "photo", "repository": self.repo,
                                          "owner": "other", "heartbeat_at": "2000-01-01"}
        self.assertFalse(self.plan()[0]["eligible"])

    def test_repository_overlap_prevented(self):
        self.claims["claims"]["other"] = {"task_id": "other", "repository": self.repo,
                                          "owner": "another"}
        self.assertFalse(self.plan()[0]["eligible"])

    def test_manual_and_release_not_automated(self):
        self.item["execution"] = "manual"
        self.assertFalse(self.plan()[0]["eligible"])
        self.item.update(execution="ready", capability="release")
        self.assertFalse(self.plan()[0]["eligible"])

    def test_existing_verified_work_requires_reconciliation(self):
        self.item["last_handoff"] = {"status": "released", "evidence_status": "verified"}
        self.assertFalse(self.plan()[0]["eligible"])

    def test_no_duplicate_task_and_wrong_schema(self):
        self.queue["items"].append(dict(self.item))
        with self.assertRaises(bridge.BridgeError):
            self.plan()
        self.queue["items"].pop()
        self.queue["version"] = 999
        with self.assertRaises(bridge.BridgeError):
            self.plan()

    def test_priority_and_exclusion(self):
        self.queue["items"].append(dict(self.item, id="urgent", priority="P0"))
        rows = self.plan(approved=("urgent", "photo"), excluded=("urgent",))
        self.assertEqual([r["id"] for r in rows], ["urgent", "photo"])
        self.assertFalse(rows[0]["eligible"])
        self.assertTrue(rows[1]["eligible"])

    def test_claim_rechecks_master_and_publishes(self):
        obj = object.__new__(bridge.MasterCheckout)
        obj.refresh = Mock(return_value="a" * 40)
        obj.document = Mock(side_effect=[self.queue, self.claims, self.registry])
        obj.publish_claims = Mock()
        result = obj.claim("photo", "granada-unique", "granada/photo", approved=("photo",))
        self.assertEqual(result["owner"], "granada-unique")
        obj.publish_claims.assert_called_once()
        self.assertEqual(obj.publish_claims.call_args.args[1], "a" * 40)

    def test_claim_refuses_unapproved_task(self):
        obj = object.__new__(bridge.MasterCheckout)
        obj.refresh = Mock(return_value="a" * 40)
        obj.document = Mock(side_effect=[self.queue, self.claims, self.registry])
        obj.publish_claims = Mock()
        with self.assertRaises(bridge.BridgeError):
            obj.claim("photo", "granada-unique", "granada/photo", approved=())
        obj.publish_claims.assert_not_called()
