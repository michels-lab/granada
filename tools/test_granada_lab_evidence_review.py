"""Saved evidence handoff regression tests: no lab, GitHub, or provider."""
import copy
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

from granada_engine import cli, lab_evidence_review as review, orca_capture_review
from test_granada_orca_capture_review import fixture

NOW = datetime(2026, 12, 8, 18, 1, tzinfo=timezone.utc)


def bundle():
    capture = fixture()
    return dict(mode="development_lab_preflight", schema=1, status="hold",
        started_at="2026-12-08T17:59:55Z", completed_at="2026-12-08T18:00:10Z",
        production_hold=True, scope_complete=False, dispatch_allowed=False,
        claim_mutation_allowed=False, authority_authenticity_verified=False,
        capture=capture, orca=orca_capture_review.review(capture),
        master=dict(status="revision_observed", sha="a"*40, supported_tasks=2,
                    active_reservations=1, approved_tasks=0,
                    observed_at="2026-12-08T18:00:05Z"))


class LabBundleReviewTests(unittest.TestCase):


    def test_composed_closing_runtime_must_match_alias_and_chronology(self):
        from test_granada_lab_provider_probe import observe
        doc=bundle()
        provider,_,_=observe()
        provider.update(capture_runtime_correlation="matched",runtime_alias="a"*24,started_at="2026-12-08T18:00:01Z",
                        completed_at="2026-12-08T18:00:04Z")
        from granada_engine import lab_provider_review
        doc.update(provider_capture=provider,provider_review=lab_provider_review.review(provider,now=NOW),
                   budget_exhausted=False,runtime_closing={"status":"matched","runtime_alias":"a"*24,
                   "started_at":"2026-12-08T18:00:06Z","completed_at":"2026-12-08T18:00:07Z"})
        self.assertEqual(review.review(doc,now=NOW)["structural_status"],"structural_checks_passed")
        for change,reason in (({"runtime_alias":"f"*24},"closing_runtime_continuity_unverified"),
                              ({"started_at":"2026-12-08T18:00:04Z"},"closing_runtime_time_invalid"),
                              ({"status":"changed","runtime_alias":None},"closing_runtime_continuity_unverified")):
            bad=copy.deepcopy(doc)
            bad["runtime_closing"].update(change)
            result=review.review(bad,now=NOW)
            self.assertIn(reason,result["findings"])
            self.assertFalse(result["dispatch_allowed"])
        for alias in (None,"f"*24):
            bad=copy.deepcopy(doc)
            bad["provider_capture"]["runtime_alias"]=alias
            self.assertIn("provider_runtime_alias_unverified",review.review(bad,now=NOW)["findings"])
        del doc["runtime_closing"]
        self.assertIn("closing_runtime_contract_invalid",review.review(doc,now=NOW)["findings"])

    def test_monotonic_exhaustion_remains_invalid_even_if_wall_window_is_valid(self):
        doc=bundle()
        doc["budget_exhausted"]=True
        out=review.review(doc,now=NOW)
        self.assertIn("preflight_monotonic_budget_exhausted",out["findings"])
        self.assertEqual(out["structural_status"],"review_required")
        doc["budget_exhausted"]=1
        self.assertIn("preflight_contract_invalid",review.review(doc,now=NOW)["findings"])
        doc["budget_exhausted"]=False
        self.assertEqual(review.review(doc,now=NOW)["structural_status"],"structural_checks_passed")

    def test_complete_bundle_still_cannot_authorize(self):
        result = review.review(bundle(), now=NOW)
        self.assertEqual(result["structural_status"], "structural_checks_passed")
        self.assertEqual(result["freshness"], "fresh")
        self.assertEqual(result["status"], "hold")
        for key in ("authenticity_verified", "dispatch_allowed", "claim_mutation_allowed"):
            self.assertIs(result[key], False)

    def current_bundle(self):
        report=bundle()
        master=report["master"]
        master.pop("active_reservations")
        master.update(reservation_mode="disabled",legacy_launches_disabled=True,
                      human_candidates=1,historical_reservation_records=2,
                      historical_records_status="observed",pending_legacy_transaction="none")
        return report

    def test_current_master_contract_and_legacy_advisories(self):
        report=self.current_bundle()
        self.assertEqual(review.review(report,now=NOW)["structural_status"],"structural_checks_passed")
        report["master"].update(historical_reservation_records=None,historical_records_status="review_required",
                                pending_legacy_transaction="present")
        result=review.review(report,now=NOW)
        self.assertEqual(result["structural_status"],"structural_checks_passed")
        self.assertEqual(result["master_advisories"],[
            "historical_reservation_records_require_review","legacy_transaction_requires_review"])
        self.assertFalse(result["dispatch_allowed"])

    def test_current_master_summary_rejects_mixed_or_forged_fields(self):
        for updates in ({"active_reservations":0},{"legacy_launches_disabled":False},
                        {"human_candidates":3},{"human_candidates":True},
                        {"historical_reservation_records":None},{"pending_legacy_transaction":"unknown"},
                        {"historical_records_status":"review_required"},{"approved_tasks":1},
                        {"reservation_mode":"enabled"}):
            report=self.current_bundle()
            report["master"].update(updates)
            self.assertIn("master_summary_invalid",review.review(report,now=NOW)["findings"])

    def test_old_disabled_summary_cannot_invent_unobserved_advisory_state(self):
        report=self.current_bundle()
        for field in ("historical_records_status","pending_legacy_transaction"):
            report["master"].pop(field)
        out=review.review(report,now=NOW)
        self.assertIn("master_legacy_advisory_state_unobserved",out["findings"])
        self.assertEqual(out["structural_status"],"review_required")
        self.assertNotIn("master_summary_invalid",out["findings"])

    def test_current_master_never_accepts_legacy_structural_match(self):
        report=self.current_bundle()
        claim={"mode":"offline_authority_review","status":"structural_match","findings":[],
               "authenticity_verified":False,"dispatch_allowed":False,"claim_mutation_allowed":False}
        report["master"]["claim_review"]=claim
        self.assertIn("claim_review_requires_attention",review.review(report,now=NOW)["findings"])
        claim.update(status="review_required",findings=["reservations_disabled"])
        out=review.review(report,now=NOW)
        self.assertEqual(out["structural_status"],"structural_checks_passed")
        self.assertIn("legacy_claim_not_current_authority",out["master_advisories"])

    def test_preflight_start_must_precede_first_native_observation(self):
        report=bundle()
        report["capture"]["observations"][0]["started_at"]="2026-12-08T17:59:54Z"
        report["orca"]=orca_capture_review.review(report["capture"])
        self.assertIn("preflight_time_window_invalid",review.review(report,now=NOW)["findings"])

    def test_missing_master_and_capture_never_pass(self):
        report = bundle()
        report.pop("capture")
        report["master"] = {"status": "not_requested"}
        result = review.review(report, now=NOW)
        self.assertEqual(result["structural_status"], "review_required")
        self.assertIn("included_capture_missing", result["findings"])
        self.assertIn("master_revision_not_observed", result["findings"])

    def test_forged_stored_review_is_independently_recomputed(self):
        report = bundle()
        report["capture"]["observations"][2]["runtime_alias"] = "d"*24
        result = review.review(report, now=NOW)
        self.assertIn("stored_orca_review_mismatch", result["findings"])
        self.assertIn("receipt_runtime_unverified", result["orca_findings"])

    def test_master_summary_and_approval_validation(self):
        for updates in ({"sha": "bad"}, {"active_reservations": True}, {"approved_tasks": 1}):
            report = bundle()
            report["master"].update(updates)
            self.assertIn("master_summary_invalid", review.review(report, now=NOW)["findings"])

    def test_time_correlation_and_historical_evidence_are_separate(self):
        report = bundle()
        report["master"]["observed_at"] = "2026-12-08T17:59:59Z"
        self.assertIn("master_orca_time_correlation_unverified",
                      review.review(report, now=NOW)["findings"])
        later = datetime(2026, 12, 8, 19, tzinfo=timezone.utc)
        result = review.review(bundle(), now=later)
        self.assertEqual(result["freshness"], "historical")
        self.assertEqual(result["structural_status"], "structural_checks_passed")
        self.assertFalse(result["dispatch_allowed"])

    def test_future_or_inverted_window_rejected(self):
        report = bundle()
        report["completed_at"] = "2026-12-08T18:01:05Z"
        self.assertIn("preflight_time_in_future", review.review(report, now=NOW)["findings"])
        report["started_at"] = "2026-12-08T18:02:00Z"
        self.assertIn("preflight_time_window_invalid", review.review(report, now=NOW)["findings"])

    def test_claim_review_cannot_grant_permission(self):
        report = bundle()
        report["master"]["claim_review"] = {"mode": "offline_authority_review",
            "status": "structural_match", "findings": [], "dispatch_allowed": True}
        self.assertIn("claim_review_requires_attention", review.review(report, now=NOW)["findings"])

    def test_cli_fingerprint_no_raw_data_and_invalid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            report = bundle()
            report["secret"] = "DO_NOT_ECHO_PRIVATE"
            raw = json.dumps(report).encode("utf-8")
            path.write_bytes(raw)
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["supervisor-review-lab", str(path)]), 2)
            self.assertNotIn("DO_NOT_ECHO_PRIVATE", out.getvalue())
            self.assertEqual(json.loads(out.getvalue())["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(path.read_bytes(), raw)
            path.write_bytes(b"not json")
            invalid = review.review_file(path, now=NOW)
            self.assertIn("bundle_unreadable_or_oversized", invalid["findings"])
            self.assertFalse(invalid["dispatch_allowed"])

    def test_duplicate_and_nonfinite_json_cannot_be_reviewed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"bundle.json"
            for raw in (b'{"schema":1,"schema":1}',b'{"extra":NaN}',b'{"nested":{"value":1,"value":2}}'):
                path.write_bytes(raw)
                self.assertIn("bundle_unreadable_or_oversized",review.review_file(path,now=NOW)["findings"])

    def test_naive_review_clock_and_null_claim_fail_closed(self):
        report=bundle()
        report["master"]["claim_review"]=None
        result=review.review(report,now=NOW.replace(tzinfo=None))
        self.assertIn("review_clock_invalid",result["findings"])
        self.assertIn("claim_review_requires_attention",result["findings"])
        self.assertFalse(result["dispatch_allowed"])

    def test_master_summary_rejects_unreviewed_fields(self):
        report=bundle()
        report["master"]["unknown"]="private-value"
        result=review.review(report,now=NOW)
        self.assertIn("master_summary_invalid",result["findings"])
        self.assertNotIn("private-value",json.dumps(result))


    def test_unreviewed_top_level_fields_cannot_pass(self):
        report=bundle()
        report["unreviewed"]="private-value"
        out=review.review(report,now=NOW)
        self.assertEqual(out["structural_status"],"review_required")
        self.assertIn("preflight_contract_invalid",out["findings"])
        self.assertNotIn("private-value",json.dumps(out))

    def test_saved_findings_and_advisories_are_recomputed_when_present(self):
        report=self.current_bundle()
        report["findings"]=["production_hold","live_dispatch_not_certified"]
        report["master_advisories"]=[]
        self.assertEqual(review.review(report,now=NOW)["structural_status"],"structural_checks_passed")
        report["master"]["pending_legacy_transaction"]="present"
        out=review.review(report,now=NOW)
        self.assertIn("stored_master_advisories_mismatch",out["findings"])
        report["master_advisories"]=["legacy_transaction_requires_review"]
        report["findings"].append("private-fake")
        out=review.review(report,now=NOW)
        self.assertIn("stored_preflight_findings_mismatch",out["findings"])
        self.assertNotIn("private-fake",json.dumps(out))
        report["findings"].pop()
        self.assertEqual(review.review(report,now=NOW)["structural_status"],"structural_checks_passed")

    def test_review_does_not_modify_input(self):
        report = bundle()
        old = copy.deepcopy(report)
        review.review(report, now=NOW)
        self.assertEqual(report, old)


if __name__ == "__main__":
    unittest.main()
