"""Local observer end-to-end CLI, correlation, and fail-closed boundary."""
import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from granada_engine import cli, local_diagnostics as local, observation_scope
from granada_engine import lab_evidence_review, lab_preflight
from granada_engine import lab_provider_review, orca_capture_review
import test_granada_orca_capture_review as cfx
import test_granada_lab_provider_probe as pfx

NOW = datetime(2026,12,8,18,0,10,tzinfo=timezone.utc)


def fixture():
    cap=cfx.fixture()
    cap.update(mode="development_local_diagnostics",host="local_observer")
    cap["observations"]=[r for r in cap["observations"] if r["command"]!="worker_show_1"]
    # The shared lab fixture has a real selected worker. This local-only
    # fixture intentionally represents an empty terminal and worker census.
    workers=next(r for r in cap["observations"] if r["command"]=="worker_list")
    workers["shape"]["fields"]["result"]["fields"]["workers"].update(count=0,sample=[],truncated=False)
    workers["worker_liveness"]["counts"]["exit_reported_not_authorized"]=0
    terminal=next(r for r in cap["observations"] if r["command"]=="terminal_list")
    terminal["shape"]["fields"]["result"]={"type":"object","fields":{
        "terminals":{"type":"array","count":0,"sample":[],"truncated":False}}}
    from granada_engine import orca_terminal_inventory as inventory
    cap["terminal_binding"]=inventory._report(dict.fromkeys(inventory.BUCKETS,0),
        dict.fromkeys(inventory.TERMINAL_BUCKETS,0),[],True)
    cap["terminal_binding_evidence"]={"schema":inventory.EVIDENCE_SCHEMA,"local_scope":True,
        "partial":False,"terminals":[],"workers":[]}
    providers,_,_=pfx.observe()
    providers.update(mode="development_local_provider_observation",
        capture_runtime_correlation="matched",started_at="2026-12-08T18:00:01Z",
        completed_at="2026-12-08T18:00:04Z")
    return {"schema":1,"mode":local.MODE,"production_hold":True,
            "started_at":"2026-12-08T18:00:00Z","completed_at":"2026-12-08T18:00:05Z",
            "orca_capture":cap,"provider_capture":providers,**dict.fromkeys(local.NEGATIVE,False)}


class LocalDiagnosticsTests(unittest.TestCase):
    def test_composed_observer_passes_same_runtime_in_memory(self):
        expected=fixture()
        identity=("private-runtime","1.4.286",42)
        with patch.object(local.orca_observe,"inspect",return_value=(expected["orca_capture"],identity)) as a, \
             patch.object(local.lab_provider_probe,"observe",return_value=expected["provider_capture"]) as b, \
             patch.object(local.orca_observe,"confirm_runtime",return_value=self.closing()) as c:
            observed=local.observe(hostname="private-laptop")
        deadline=a.call_args.kwargs["observation_deadline"]
        a.assert_called_once_with(hostname="private-laptop",scope=observation_scope.LOCAL_OBSERVER,
                                  _private=True,observation_deadline=deadline,identity_salt=a.call_args.kwargs["identity_salt"])
        salt=a.call_args.kwargs["identity_salt"]
        self.assertEqual(len(salt),32)
        c.assert_called_once_with(identity,salt,hostname="private-laptop",
                                  scope=observation_scope.LOCAL_OBSERVER,observation_deadline=deadline)
        self.assertEqual(observed["runtime_closing"],self.closing())
        b.assert_called_once_with(hostname="private-laptop",scope=observation_scope.LOCAL_OBSERVER,
                                  expected_runtime=identity,observation_deadline=deadline,identity_salt=salt)
        self.assertNotIn("private-runtime",json.dumps(observed))
        self.assertNotIn("private-laptop",json.dumps(observed))
        self.assertFalse(observed["lab_admission"])


    @staticmethod
    def closing():
        return {"status":"matched","runtime_alias":"a"*24,
                "started_at":"2026-12-08T18:00:04Z","completed_at":"2026-12-08T18:00:05Z"}

    def test_current_local_closing_receipt_and_replacement(self):
        doc=fixture()
        doc.update(budget_exhausted=False,runtime_closing=self.closing())
        doc["provider_capture"]["runtime_alias"]="a"*24
        self.assertEqual(local.review(doc,now=NOW)["structural_status"],"structural_checks_passed")
        for change,reason in (
                ({"runtime_alias":"f"*24},"closing_runtime_continuity_unverified"),
                ({"status":"changed","runtime_alias":None},"closing_runtime_continuity_unverified"),
                ({"started_at":"2026-12-08T18:00:03Z"},"closing_runtime_time_invalid"),
                ({"completed_at":"2026-12-08T18:00:06Z"},"closing_runtime_time_invalid")):
            bad=copy.deepcopy(doc)
            bad["runtime_closing"].update(change)
            out=local.review(bad,now=NOW)
            self.assertIn(reason,out["findings"])
            self.assertFalse(out["lab_admission"])
        for alias in (None,"f"*24):
            bad=copy.deepcopy(doc)
            bad["provider_capture"]["runtime_alias"]=alias
            self.assertIn("provider_runtime_alias_unverified",local.review(bad,now=NOW)["findings"])
        del doc["runtime_closing"]
        self.assertIn("closing_runtime_contract_invalid",local.review(doc,now=NOW)["findings"])

    def test_expired_local_capture_is_not_structurally_current(self):
        doc=fixture()
        doc["budget_exhausted"]=True
        out=local.review(doc,now=NOW)
        self.assertIn("local_monotonic_budget_exhausted",out["findings"])
        self.assertEqual(out["structural_status"],"review_required")

    def test_clean_local_review_is_hold_and_not_lab_bundle(self):
        doc=fixture()
        out=local.review(doc,now=NOW)
        self.assertEqual(out["structural_status"],"structural_checks_passed",out)
        self.assertEqual(out["status"],"hold")
        self.assertTrue(all(out[k] is False for k in local.NEGATIVE))
        self.assertIn("preflight_contract_invalid",lab_evidence_review.review(doc,now=NOW)["findings"])

    def test_correlation_chronology_and_scope_fail_closed(self):
        for change in ("runtime","clock","authority","wrong_scope"):
            doc=fixture()
            if change=="runtime":
                doc["provider_capture"]["capture_runtime_correlation"]="unverified"
            elif change=="clock":
                doc["provider_capture"]["started_at"]="2026-12-08T17:59:59Z"
            elif change=="authority":
                doc["lab_admission"]=True
            else:
                doc["provider_capture"]["mode"]="development_provider_observation"
            out=local.review(doc,now=NOW)
            self.assertEqual(out["structural_status"],"review_required",change)
            self.assertTrue(all(out[k] is False for k in local.NEGATIVE))

    def test_old_or_changed_census_projection_requires_review(self):
        for change in ("missing","scope","legacy","schema2","schema3"):
            doc=fixture()
            cap=doc["orca_capture"]
            if change=="missing":
                cap.pop("terminal_binding_evidence")
            elif change=="scope":
                cap["terminal_binding_evidence"]["local_scope"]=False
            else:
                cap["terminal_binding_evidence"]["schema"]={"schema2":2,"schema3":3}.get(change,1)
            out=local.review(doc,now=NOW)
            self.assertEqual(out["structural_status"],"review_required")
            self.assertIn("local_terminal_binding_evidence_unverified",out["orca"]["findings"])
            self.assertFalse(out["dispatch_allowed"])

    def test_cli_new_capture_and_offline_review_never_overwrite(self):
        doc=fixture()
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"report.json"
            with patch.object(local,"observe",return_value=doc),redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["supervisor-local-diagnostics","--output",str(path)]),2)
            before=path.read_bytes()
            with patch.object(local,"observe",return_value=doc),redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["supervisor-local-diagnostics","--output",str(path)]),1)
            self.assertEqual(path.read_bytes(),before)
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli.main(["supervisor-review-local",str(path)]),2)
            self.assertEqual(json.loads(output.getvalue())["mode"],"offline_local_observer_review")

    def test_duplicate_json_and_forged_summary_fail(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"report.json"
            path.write_text('{"schema":1,"schema":1}',encoding="utf-8")
            self.assertIn("local_report_unreadable_or_oversized",local.review_file(path,now=NOW)["findings"])
        doc=fixture()
        doc["provider_capture"]["ollama"]["state"]="private-fake"
        out=local.review(doc,now=NOW)
        self.assertEqual(out["structural_status"],"review_required")
        self.assertNotIn("private-fake",json.dumps(out))
