"""Offline tests for the sanitized-capture gate (no Orca invocation)."""
import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from granada_engine.orca_capture_review import review, main
from granada_engine.orca_observe import COMMANDS, SOURCE_VERSION, SOURCE_COMMIT, MAX_TASK_RUNS


def fixture():
    stamp = "2026-12-08T18:00:00Z"
    runtime = "a"*24
    run_ids = ["b"*24, "c"*24]
    def obj(**fields):
        return {"type": "object", "fields": fields}
    def arr(items):
        return {"type": "array", "count": len(items), "truncated": False, "sample": items}
    def alias(value):
        return {"type": "string", "alias": value}
    selected = "d"*24
    projection = obj(stage=obj(worker={"type":"string","enum":"stopped"}),
                     liveness=obj(verdict={"type":"string","enum":"exited"}),
                     host=obj(kind={"type":"string","enum":"local"}),
                     resource=obj(state={"type":"string","enum":"owned"}))
    rows = []
    for name in [k for k, _ in COMMANDS] + ["worker_show_1", "status_end"]:
        row = dict(command=name, status="json_observed", returncode=0,
                   started_at=stamp, finished_at=stamp,
                   shape=obj(_meta=obj(runtimeId=alias(runtime))),
                   runtime_alias=runtime, inventory_flags=[])
        if name in ("status", "status_end"):
            boolean = {"type": "boolean", "value": True}
            ready = {"type": "string", "enum": "ready"}
            row["shape"]["fields"].update(ok=boolean.copy(),
                result=obj(app=obj(running=boolean.copy(),pid=alias("9"*24)),
                           runtime=obj(runtimeId=alias(runtime), reachable=boolean.copy(),
                                       state=ready.copy(),
                                       appVersion={"type":"string","version":SOURCE_VERSION}),
                           graph=obj(state=ready.copy()),
                           target=obj(kind={"type":"string","enum":"local"})))
        if name == "host_list":
            local = "e"*24
            row.pop("runtime_alias")
            row["receipt_kind"] = "local_pairing_store"
            row["host_catalog"] = {"count": 1, "local_count": 1,
                                   "live_readiness_verified": False}
            row["shape"] = obj(id=alias(local), _meta=obj(runtimeId=alias(local)),
                result=obj(hosts=arr([obj(kind={"type": "string", "enum": "local"},
                                         id=alias(local))])))
        if name == "run_list":
            row["shape"]["fields"]["result"] = obj(runs=arr([obj(id=alias(i)) for i in run_ids]))
        if name == "worker_list":
            row["shape"]["fields"]["result"] = obj(workers=arr([
                obj(dispatchId=alias(selected),projection=copy.deepcopy(projection))]))
            row["worker_liveness"] = {"status": "observed_rows_only",
                "counts": {"live": 0, "unverifiable": 0, "exit_reported_not_authorized": 1}}
        elif name == "task_list":
            row["task_run_coverage"] = {"requested": 2, "observed": 2, "limit": MAX_TASK_RUNS,
                "requested_aliases": run_ids[:], "observed_aliases": run_ids[:]}
            row["shape"] = obj(runs=arr([obj(runId=alias(i),tasks=arr([])) for i in run_ids]))
        elif name == "worker_show_1":
            row["selected_dispatch_alias"] = selected
            row["shape"]["fields"]["result"] = obj(dispatch=obj(id=alias(selected)),
                worker=obj(dispatchId=alias(selected),state={"type":"string","enum":"stopped"}),
                projection=copy.deepcopy(projection))
            row["worker_custody"] = {"status":"incomplete","findings":[],
                "provider_root_verified":False,"os_identity_verified":False,"exit_confirmed":False,
                "dispatch_allowed":False,"claim_mutation_allowed":False}
            row["worker_liveness"] = {"status": "exit_reported_not_authorized"}
        rows.append(row)
    return dict(mode="development_diagnostics", diagnostic_only=True,
                scope_complete=False, dispatch_allowed=False, observed_at=stamp,
                runtime_bookends_match=True, observations=rows,
                source_contract={"version": SOURCE_VERSION, "commit": SOURCE_COMMIT,
                                 "observed_version_matches": True})


class CaptureReviewTests(unittest.TestCase):
    def check_hold(self, report, code):
        result = review(report)
        self.assertEqual(result["status"], "review_required")
        self.assertIn(code, result["findings"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertFalse(result["claim_mutation_allowed"])
        self.assertFalse(result["scope_complete"])

    def test_clean_structure_is_not_authorization(self):
        result = review(fixture())
        self.assertEqual(result["status"], "structural_checks_passed")
        for field in ("authenticity_verified", "manual_inventory_complete",
                      "scope_complete", "dispatch_allowed", "claim_mutation_allowed"):
            self.assertIs(result[field], False)

    def test_scope_warning_and_live_worker(self):
        report = fixture()
        row = next(r for r in report["observations"] if r["command"] == "worker_list")
        row["inventory_flags"] = ["worker_page_partial_or_unknown"]
        row["worker_liveness"]["counts"]["live"] = 1
        self.check_hold(report, "inventory_scope_requires_review")
        self.check_hold(report, "live_worker_reported")

    def test_missing_duplicate_and_reordered(self):
        for change in ("missing", "duplicate", "reorder"):
            with self.subTest(change=change):
                report = fixture()
                rows = report["observations"]
                if change == "missing":
                    rows.pop(2)
                elif change == "duplicate":
                    rows[2] = copy.deepcopy(rows[1])
                else:
                    rows[1], rows[2] = rows[2], rows[1]
                self.check_hold(report, "missing_duplicate_or_reordered_commands")

    def test_legacy_capture_without_scoped_task_coverage_requires_review(self):
        report = fixture()
        row = next(r for r in report["observations"] if r["command"] == "task_list")
        row.pop("task_run_coverage")
        self.check_hold(report, "explicit_task_run_coverage_missing")

    def test_explicit_coverage_rejects_partial_and_malformed_counts(self):
        for coverage, finding in (
            ({"requested": 2, "observed": 1, "limit": MAX_TASK_RUNS}, "explicit_task_run_coverage_partial"),
            ({"requested": 1, "observed": True, "limit": MAX_TASK_RUNS}, "explicit_task_run_coverage_invalid"),
            ({"requested": 9, "observed": 9, "limit": MAX_TASK_RUNS}, "explicit_task_run_coverage_invalid"),
            ({"requested": 0, "observed": 1, "limit": MAX_TASK_RUNS}, "explicit_task_run_coverage_invalid"),
        ):
            report = fixture()
            row = next(r for r in report["observations"] if r["command"] == "task_list")
            row["task_run_coverage"] = coverage
            self.check_hold(report, finding)

    def test_local_pairing_catalog_cannot_certify_readiness(self):
        report = fixture()
        row = next(r for r in report["observations"] if r["command"] == "host_list")
        row["host_catalog"]["live_readiness_verified"] = True
        self.check_hold(report, "local_host_catalog_unverified")
        report = fixture()
        row = next(r for r in report["observations"] if r["command"] == "host_list")
        row["shape"]["fields"]["id"]["alias"] = "f"*24
        self.check_hold(report, "local_host_catalog_unverified")

    def test_mixed_runtime_alias_and_shape_are_rejected(self):
        report = fixture()
        report["observations"][2]["runtime_alias"] = "d"*24
        self.check_hold(report, "receipt_runtime_unverified")
        self.check_hold(report, "receipt_runtime_shape_mismatch")

    def test_task_census_equal_counts_wrong_identity_is_rejected(self):
        report = fixture()
        row = next(r for r in report["observations"] if r["command"] == "task_list")
        row["task_run_coverage"]["observed_aliases"][0] = "d"*24
        self.check_hold(report, "task_run_census_mismatch")

    def test_task_census_cannot_omit_a_run_and_report_success(self):
        report = fixture()
        row = next(r for r in report["observations"] if r["command"] == "task_list")
        row["task_run_coverage"].update(requested=0, observed=0,
                                        requested_aliases=[], observed_aliases=[])
        self.check_hold(report, "task_run_census_mismatch")

    def test_truncated_worker_and_task_samples_cannot_pass(self):
        report=fixture()
        worker=next(r for r in report["observations"] if r["command"]=="worker_list")
        worker["shape"]["fields"]["result"]["fields"]["workers"].update(count=21,truncated=True)
        worker["worker_liveness"]["counts"]["exit_reported_not_authorized"]=21
        self.check_hold(report,"worker_row_sample_incomplete")
        report=fixture()
        tasks=next(r for r in report["observations"] if r["command"]=="task_list")
        tasks["shape"]["fields"]["runs"]["sample"][0]["fields"]["tasks"].update(count=21,truncated=True)
        self.check_hold(report,"task_row_sample_incomplete")

    def test_direct_worker_requires_fleet_member_and_exact_redacted_binding(self):
        for change in ("alias","empty","duplicate","direct","stage","liveness","custody"):
            report=fixture()
            fleet=next(r for r in report["observations"] if r["command"]=="worker_list")
            direct=report["observations"][-2]
            sample=fleet["shape"]["fields"]["result"]["fields"]["workers"]
            result=direct["shape"]["fields"]["result"]["fields"]
            if change=="alias":
                direct["selected_dispatch_alias"]="f"*24
            elif change=="empty":
                sample.update(sample=[],count=0)
                fleet["worker_liveness"]["counts"]["exit_reported_not_authorized"]=0
            elif change=="duplicate":
                sample["sample"].append(copy.deepcopy(sample["sample"][0]))
                sample["count"]=2
                fleet["worker_liveness"]["counts"]["exit_reported_not_authorized"]=2
            elif change=="direct":
                result["worker"]["fields"]["dispatchId"]["alias"]="f"*24
            elif change=="stage":
                result["worker"]["fields"]["state"]["enum"]="ready"
            elif change=="liveness":
                result["projection"]["fields"]["liveness"]["fields"]["verdict"]["enum"]="live"
            else:
                direct.pop("worker_custody")
            self.check_hold(report,"worker_fleet_binding_unverified")

    def test_malformed_fleet_stage_and_verdict_are_held_not_crashed(self):
        for field, key, value in [('stage','worker',[]),('liveness','verdict',{}),('stage','worker',True)]:
            with self.subTest(field=field, value=value):
                report=fixture()
                fleet=next(r for r in report['observations'] if r['command']=='worker_list')
                projection=fleet['shape']['fields']['result']['fields']['workers']['sample'][0]['fields']['projection']
                projection['fields'][field]['fields'][key]['enum']=value
                self.check_hold(report,'worker_fleet_binding_unverified')

    def test_legacy_direct_summary_without_selected_identity_is_held(self):
        report=fixture()
        report["observations"][-2].pop("selected_dispatch_alias")
        self.check_hold(report,"worker_fleet_binding_unverified")

    def test_unselected_worker_cannot_hide_live_or_unknown_evidence(self):
        for verdict, finding in (("live", "live_worker_reported"),
                                 ("unknown", "worker_liveness_unverified")):
            with self.subTest(verdict=verdict):
                report = fixture()
                fleet = next(r for r in report["observations"] if r["command"] == "worker_list")
                arr = fleet["shape"]["fields"]["result"]["fields"]["workers"]
                other = copy.deepcopy(arr["sample"][0])
                other["fields"]["dispatchId"]["alias"] = "f"*24
                other["fields"]["projection"]["fields"]["liveness"]["fields"]["verdict"]["enum"] = verdict
                arr["sample"].append(other)
                arr["count"] = 2
                fleet["worker_liveness"]["counts"]["exit_reported_not_authorized"] = 2
                self.check_hold(report, "worker_census_liveness_mismatch")
                self.check_hold(report, finding)

    def test_fleet_identity_is_checked_even_without_direct_selectors(self):
        for change in ("duplicate", "missing", "projected"):
            with self.subTest(change=change):
                report = fixture()
                report["observations"].pop(-2)
                fleet = next(r for r in report["observations"] if r["command"] == "worker_list")
                arr = fleet["shape"]["fields"]["result"]["fields"]["workers"]
                fields = arr["sample"][0]["fields"]
                if change == "duplicate":
                    arr["sample"].append(copy.deepcopy(arr["sample"][0]))
                    arr["count"] = 2
                    fleet["worker_liveness"]["counts"]["exit_reported_not_authorized"] = 2
                elif change == "missing":
                    fields.pop("dispatchId")
                else:
                    fields["projection"]["fields"]["dispatchId"] = {"type":"string","alias":"f"*24}
                self.check_hold(report, "worker_census_identity_unverified")

    def test_remote_or_opaque_handoff_cannot_be_reported_as_local_exit(self):
        for name, marker in (("server", {"type":"object","fields":{}}),
                             ("handedOnTo", {"type":"string","alias":"f"*24}),
                             ("coordinatedFrom", {"type":"truncated"})):
            with self.subTest(name=name):
                report = fixture()
                fleet = next(r for r in report["observations"] if r["command"] == "worker_list")
                fields = fleet["shape"]["fields"]["result"]["fields"]["workers"]["sample"][0]["fields"]
                fields[name] = marker
                self.check_hold(report, "worker_census_liveness_mismatch")
                self.check_hold(report, "worker_fleet_binding_unverified")
                report = fixture()
                direct = report["observations"][-2]
                direct["shape"]["fields"]["result"]["fields"]["worker"]["fields"][name] = marker
                self.check_hold(report, "worker_fleet_binding_unverified")

    def test_worker_counts_must_match_observed_array(self):
        report = fixture()
        row = next(r for r in report["observations"] if r["command"] == "worker_list")
        row["worker_liveness"]["counts"]["exit_reported_not_authorized"] = 2
        self.check_hold(report, "worker_census_count_mismatch")

    def test_status_bookends_recompute_readiness_version_and_process_identity(self):
        for field, key, bad in (
                ("app","pid",{"type":"string","alias":"8"*24}),
                ("app","running",{"type":"boolean","value":False}),
                ("runtime","runtimeId",{"type":"string","alias":"f"*24}),
                ("runtime","reachable",{"type":"boolean","value":1}),
                ("runtime","appVersion",{"type":"string","version":"9.9.9"}),
                ("runtime","state",{"type":"string","enum":"idle"}),
                ("graph","state",{"type":"string","enum":"starting"}),
                ("target","kind",{"type":"string","enum":"remote"})):
            with self.subTest(field=field,key=key):
                report = fixture()
                status = report["observations"][-1]
                status["shape"]["fields"]["result"]["fields"][field]["fields"][key] = bad
                self.check_hold(report,"runtime_status_bookends_unverified")

    def test_legacy_or_malformed_bookend_cannot_certify_current_runtime(self):
        for bad in (None, {"type":"number"}, {"type":"string","alias":[]},
                    {"type":"string","alias":"9"*24,"value":42}):
            report = fixture()
            app = report["observations"][0]["shape"]["fields"]["result"]["fields"]["app"]
            if bad is None:
                app["fields"].pop("pid")
            else:
                app["fields"]["pid"] = bad
            if isinstance(bad, dict) and "value" in bad:
                # Additional keys are not an allowed PID evidence projection.
                self.check_hold(report,"runtime_status_bookends_unverified")
            else:
                self.check_hold(report,"runtime_status_bookends_unverified")

    def test_source_and_runtime(self):
        report = fixture()
        report["source_contract"]["commit"] = "wrong"
        report["runtime_bookends_match"] = False
        self.check_hold(report, "source_contract_unverified")
        self.check_hold(report, "runtime_bookends_unverified")

    def test_failed_command_and_wrong_receipt(self):
        report = fixture()
        report["observations"][0]["returncode"] = True
        report["observations"][-2]["worker_liveness"]["status"] = "dispatch_identity_mismatch"
        self.check_hold(report, "command_not_successfully_observed")
        self.check_hold(report, "worker_receipt_unverified")

    def test_invalid_and_long_capture_times(self):
        report = fixture()
        report["observations"][2]["started_at"] = "2026-12-08T17:59:59Z"
        self.check_hold(report, "observation_time_invalid")
        report = fixture()
        report["observed_at"] = "2026-12-08T18:05:01Z"
        self.check_hold(report, "capture_window_invalid")


    def test_offset_aware_chronology_and_invalid_capture_shared(self):
        report=fixture()
        report["observations"][0]["started_at"]="2026-12-08T12:00:00-06:00"
        self.assertNotIn("observation_time_invalid",review(report)["findings"])
        report["observations"][0]["started_at"]="2026-12-08T18:00:00"
        self.check_hold(report,"observation_time_invalid")

    def test_invalid_worker_count(self):
        report = fixture()
        row = next(r for r in report["observations"] if r["command"] == "worker_list")
        row["worker_liveness"]["counts"]["live"] = True
        self.check_hold(report, "worker_evidence_invalid")

    def test_privacy_and_no_mutation(self):
        report = fixture()
        report["token"] = "SECRET_SENTINEL"
        report["observations"][0]["shape"]["raw"] = "SECRET_SENTINEL"
        original = copy.deepcopy(report)
        self.assertNotIn("SECRET_SENTINEL", json.dumps(review(report)))
        self.assertEqual(report, original)

    def test_unsafe_contract(self):
        report = fixture()
        report["dispatch_allowed"] = True
        self.check_hold(report, "unsafe_or_unknown_report_contract")

    def test_cli_and_invalid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "capture.json"
            path.write_text(json.dumps(fixture()), encoding="utf-8")
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main([str(path)]), 0)
            self.assertFalse(json.loads(out.getvalue())["dispatch_allowed"])
            path.write_text('{"mode":"one","mode":"two"}', encoding="utf-8")
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main([str(path)]),2)
            self.assertIn("invalid_report",json.loads(out.getvalue())["findings"])
            path.write_text("{invalid", encoding="utf-8")
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main([str(path)]), 2)
            self.assertIn("invalid_report", json.loads(out.getvalue())["findings"])


if __name__ == "__main__":
    unittest.main()
