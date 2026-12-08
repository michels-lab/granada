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
    def test_complete_bundle_still_cannot_authorize(self):
        result = review.review(bundle(), now=NOW)
        self.assertEqual(result["structural_status"], "structural_checks_passed")
        self.assertEqual(result["freshness"], "fresh")
        self.assertEqual(result["status"], "hold")
        for key in ("authenticity_verified", "dispatch_allowed", "claim_mutation_allowed"):
            self.assertIs(result[key], False)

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

    def test_review_does_not_modify_input(self):
        report = bundle()
        old = copy.deepcopy(report)
        review.review(report, now=NOW)
        self.assertEqual(report, old)


if __name__ == "__main__":
    unittest.main()
