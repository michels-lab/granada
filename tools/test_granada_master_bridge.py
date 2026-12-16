"""Offline authority bridge tests: no live claims, network or Git mutation."""
import unittest
from unittest.mock import Mock, patch
from contextlib import nullcontext
from granada_engine import master_bridge as bridge

class AuthorityTests(unittest.TestCase):
    def setUp(self):
        lock = patch.object(bridge.MasterCheckout, "transaction", lambda self: nullcontext())
        lock.start()
        self.addCleanup(lock.stop)
        fixture = patch.object(bridge, "_legacy_fixture_enabled", return_value=True)
        fixture.start()
        self.addCleanup(fixture.stop)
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

    def test_master_admission_reactivation_and_standby(self):
        repo = "michels-lab/LouderMe"
        self.item["repository"] = repo
        self.registry["projects"] = [{"repository":repo,"role":"application"}]
        self.assertTrue(self.plan()[0]["eligible"])
        self.registry["projects"][0]["development_admission"] = "standby"
        self.assertFalse(self.plan()[0]["eligible"])
        self.registry["projects"][0]["development_admission"] = "unknown"
        self.assertFalse(self.plan()[0]["eligible"])
        self.registry["projects"][0].update(repository="michels-lab/LouderME-Releases",role="distribution")
        self.item["repository"] = "michels-lab/LouderME-Releases"
        self.assertEqual(self.plan(),[])

    def test_malformed_task_repository_fails_closed(self):
        self.item["repository"]=["invalid"]
        with self.assertRaises(bridge.BridgeError):
            self.plan()

    def test_duplicate_case_registry_fails_closed(self):
        self.registry["projects"].append({"repository":self.repo.upper(),"role":"application"})
        with self.assertRaises(bridge.BridgeError):
            self.plan()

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

    def test_repository_overlap_is_case_insensitive(self):
        self.claims["claims"]["other"] = {"task_id": "other",
            "repository": self.repo.upper(), "owner": "another"}
        self.assertFalse(self.plan()[0]["eligible"])

    def test_invalid_claim_repository_fails_closed(self):
        self.claims["claims"]["other"] = {"task_id": "other",
            "repository": ["unexpected"], "owner": "another"}
        with self.assertRaises(bridge.BridgeError):
            self.plan()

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
        obj.document = Mock(side_effect=[self.queue, {"latest": {}}, self.claims, self.registry])
        obj.publish_claims = Mock(return_value="b" * 40)
        obj.git = Mock(return_value="b" * 40 + "\trefs/heads/main")
        result = obj.claim("photo", "granada-unique", "granada/photo", approved=("photo",))
        self.assertEqual(result["owner"], "granada-unique")
        self.assertEqual(result["claim_commit"], "b" * 40)
        obj.publish_claims.assert_called_once()
        self.assertEqual(obj.publish_claims.call_args.args[1], "a" * 40)

    def test_claim_refuses_unapproved_task(self):
        obj = object.__new__(bridge.MasterCheckout)
        obj.refresh = Mock(return_value="a" * 40)
        obj.document = Mock(side_effect=[self.queue, {"latest": {}}, self.claims, self.registry])
        obj.publish_claims = Mock()
        with self.assertRaises(bridge.BridgeError):
            obj.claim("photo", "granada-unique", "granada/photo", approved=())
        obj.publish_claims.assert_not_called()

    def test_current_handoff_overrides_stale_queue(self):
        obj = object.__new__(bridge.MasterCheckout)
        obj.document = Mock(side_effect=[self.queue, {"latest": {
            "photo": {"status": "released", "evidence_status": "verified"}}}])
        rows = bridge.plan(obj.current_queue(), self.claims, self.registry, ("photo",))
        self.assertFalse(rows[0]["eligible"])

    def test_heartbeat_refuses_other_owner(self):
        obj = object.__new__(bridge.MasterCheckout)
        obj.refresh = Mock(return_value="a" * 40)
        self.claims["claims"]["photo"] = {"task_id": "photo", "repository": self.repo,
                                          "owner": "granada-other"}
        obj.document = Mock(return_value=self.claims)
        obj.publish_claims = Mock()
        with self.assertRaises(bridge.BridgeError):
            obj.heartbeat("photo", "granada-unique")
        obj.publish_claims.assert_not_called()

    def test_release_requires_owned_claim(self):
        obj = object.__new__(bridge.MasterCheckout)
        obj.refresh = Mock(return_value="a" * 40)
        obj.document = Mock(return_value=self.claims)
        with self.assertRaises(bridge.BridgeError):
            obj.release("photo", "granada-unique", outcome="blocked", blockers=["missing proof"])

    def test_commit_refuses_extra_files(self):
        obj = object.__new__(bridge.MasterCheckout)
        obj.git = Mock(side_effect=["a" * 40, "", bridge.CLAIMS + "\nREADME.md"])
        with self.assertRaises(bridge.BridgeError):
            obj.commit_paths("a" * 40, (bridge.CLAIMS,), "claim photo")
        self.assertEqual(obj.git.call_count, 3)

    def test_owner_migration_refuses_new_legacy_mutation_before_git(self):
        obj=object.__new__(bridge.MasterCheckout)
        obj.refresh=Mock()
        obj.git=Mock()
        obj.publish_claims=Mock()
        with patch.object(bridge,"_legacy_fixture_enabled",return_value=False):
            for action in (lambda: obj.claim("photo","granada-test","granada/photo",approved=("photo",)),
                           lambda: obj.heartbeat("photo","granada-test"),
                           lambda: obj.verify_claim({}),
                           lambda: obj.commit_paths("a"*40,(bridge.CLAIMS,),"claim photo")):
                with self.assertRaises(bridge.BridgeError):
                    action()
        obj.refresh.assert_not_called()
        obj.git.assert_not_called()
        obj.publish_claims.assert_not_called()
