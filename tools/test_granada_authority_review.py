"""Pure authority evidence regressions; no GitHub or provider calls."""
import copy
import json
import unittest
from datetime import datetime, timezone
from granada_engine import master_bridge as bridge
from granada_engine.authority_review import review, review_historical

NOW = datetime(2026, 12, 8, 19, tzinfo=timezone.utc)
STAMP = NOW.isoformat()


def fixture():
    repo = "michels-lab/FoamLens"
    expected = dict(task_id="photo", repository=repo, owner="granada-unique",
                    branch="granada/photo", claim_commit="a"*40)
    claim = dict(task_id="photo", repository=repo, owner=expected["owner"],
                 branch=expected["branch"], heartbeat_at=STAMP)
    snapshot = dict(authority=bridge.MASTER, ref="refs/heads/main",
                    fresh_fetch=True, observed_at=STAMP, sha="a"*40,
                    queue={"version": 7, "items": [{"id": "photo", "repository": repo,
                           "priority": "P1", "execution": "ready", "capability": "qa"}]},
                    claims={"version": 1, "claims": {"photo": claim}, "history": []},
                    registry={"version": 2, "authority_repository": bridge.MASTER,
                              "projects": [{"repository": repo, "role": "application"}]},
                    handoffs={"version": 1, "latest": {}})
    return expected, snapshot


class AuthorityReviewTests(unittest.TestCase):
    def hold(self, expected, snapshot, code):
        result = review(expected, snapshot, now=NOW)
        self.assertEqual(result["status"], "review_required")
        self.assertIn(code, result["findings"])
        self.assertIs(result["dispatch_allowed"], False)
        self.assertIs(result["claim_mutation_allowed"], False)

    def test_match_is_not_authorization(self):
        e, s = fixture()
        result = review(e, s, now=NOW)
        self.assertEqual(result["status"], "structural_match")
        for key in ("authenticity_verified", "dispatch_allowed", "claim_mutation_allowed"):
            self.assertIs(result[key], False)

    def test_matching_historical_claim_is_not_current_reservation_authority(self):
        e,s=fixture()
        s["claims"]["reservation_mode"]="disabled"
        self.hold(e,s,"reservations_disabled")

    def test_historical_review_is_distinct_and_keeps_all_negative_permissions(self):
        e,s=fixture()
        self.assertIn("historical_policy_not_observed",review_historical(e,s,now=NOW)["findings"])
        s["claims"]["reservation_mode"]="disabled"
        out=review_historical(e,s,now=NOW)
        self.assertEqual(out["mode"],"offline_historical_authority_review")
        self.assertEqual(out["status"],"historical_structural_match")
        self.assertEqual(out["findings"],[])
        for key in ("authenticity_verified","dispatch_allowed","claim_mutation_allowed"):
            self.assertIs(out[key],False)
        self.hold(e,s,"reservations_disabled")

    def test_historical_review_keeps_identity_freshness_and_competitor_checks(self):
        for field,code in (("owner","claim_identity_mismatch"),
                           ("heartbeat","claim_heartbeat_unverified"),
                           ("head","master_revision_requires_reconciliation"),
                           ("competing","competing_repository_claim"),
                           ("handoff","existing_handoff_requires_reconciliation"),
                           ("scope","claim_package_scope_mismatch")):
            with self.subTest(field=field):
                e,s=fixture()
                s["claims"]["reservation_mode"]="disabled"
                claim=s["claims"]["claims"]["photo"]
                if field=="owner":claim["owner"]="other"
                elif field=="heartbeat":claim["heartbeat_at"]="2026-12-08T18:50:00Z"
                elif field=="head":s["sha"]="b"*40
                elif field=="competing":s["claims"]["claims"]["other"]={"task_id":"other","repository":e["repository"],"owner":"other"}
                elif field=="handoff":s["handoffs"]["latest"]["photo"]={"status":"completed"}
                elif field=="scope":e["granada_contract"]={"unexpected":True}
                out=review_historical(e,s,now=NOW)
                self.assertEqual(out["status"],"review_required")
                self.assertIn(code,out["findings"])
                self.assertFalse(out["dispatch_allowed"])

    def test_reactivated_source_requires_current_admission(self):
        e,s=fixture()
        repo="michels-lab/LouderMe"
        e["repository"]=repo
        s["queue"]["items"][0]["repository"]=repo
        s["claims"]["claims"]["photo"]["repository"]=repo
        s["registry"]["projects"][0]["repository"]=repo
        self.assertEqual(review(e,s,now=NOW)["status"],"structural_match")
        s["registry"]["projects"][0]["development_admission"]="standby"
        self.hold(e,s,"repository_registry_mismatch")

    def test_master_head_changed(self):
        e, s = fixture()
        s["sha"] = "b"*40
        self.hold(e, s, "master_revision_requires_reconciliation")

    def test_wrong_origin_and_stale_snapshot(self):
        e, s = fixture()
        s.update(authority="other/repo", observed_at="2026-12-08T18:54:59Z")
        self.hold(e, s, "authority_observation_unverified")

    def test_claim_replaced_or_missing(self):
        e, s = fixture()
        s["claims"]["claims"]["photo"]["owner"] = "granada-other"
        self.hold(e, s, "claim_identity_mismatch")
        s["claims"]["claims"].clear()
        self.hold(e, s, "claim_identity_mismatch")

    def test_branch_mismatch(self):
        e, s = fixture()
        s["claims"]["claims"]["photo"]["branch"] = "granada/other"
        self.hold(e, s, "claim_identity_mismatch")

    def test_heartbeat_stale_future_and_naive(self):
        for stamp in ("2026-12-08T18:54:59Z", "2026-12-08T19:00:01Z", "2026-12-08T19:00:00"):
            e, s = fixture()
            s["claims"]["claims"]["photo"]["heartbeat_at"] = stamp
            self.hold(e, s, "claim_heartbeat_unverified")

    def test_competing_case_insensitive_scope(self):
        e, s = fixture()
        s["claims"]["claims"]["other"] = dict(task_id="other",
             repository=e["repository"].upper(), owner="another")
        self.hold(e, s, "competing_repository_claim")

    def test_completed_handoff(self):
        e, s = fixture()
        s["handoffs"]["latest"]["photo"] = {"status": "completed"}
        self.hold(e, s, "existing_handoff_requires_reconciliation")

    def test_missing_handoff_inventory(self):
        e, s = fixture()
        s["queue"]["items"][0]["last_handoff"] = {"status": "completed"}
        self.hold(e, s, "handoff_inventory_mismatch")

    def test_registry_duplicate_and_task_not_ready(self):
        e, s = fixture()
        s["registry"]["projects"] *= 2
        s["queue"]["items"][0]["execution"] = "manual"
        self.hold(e, s, "repository_registry_mismatch")
        self.hold(e, s, "task_scope_not_reviewable")

    def test_malformed_authority_inputs(self):
        e, s = fixture()
        s["claims"]["claims"] = []
        self.hold(e, s, "authority_documents_invalid")

    def test_privacy_and_preservation(self):
        e, s = fixture()
        s["private"] = "SECRET_SENTINEL"
        before = copy.deepcopy(s)
        self.assertNotIn("SECRET_SENTINEL", json.dumps(review(e, s, now=NOW)))
        self.assertEqual(s, before)

    def test_self_target_and_bad_branch(self):
        e, s = fixture()
        e.update(repository="michels-lab/granada", branch="granada/../bad")
        self.hold(e, s, "invalid_expected_claim")


if __name__ == "__main__":
    unittest.main()
