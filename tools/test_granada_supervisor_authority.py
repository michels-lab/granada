"""Reservation-free authority and exact package decision, synthetic observations only."""
import copy
import unittest
import tempfile
import json
from pathlib import Path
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


    def test_future_master_never_reports_idle_or_admits_package(self):
        from datetime import timedelta
        self.s["master"]["observed_at"]=(NOW+timedelta(seconds=1)).isoformat()
        for entries in (self.s["master"]["reviewed_packages"],[]):
            self.s["master"]["reviewed_packages"]=entries
            result=supervisor.evaluate(self.s,now=NOW+timedelta(seconds=2))
            self.assertEqual(result["decision"],"hold")
            self.assertIn("newer",result["reason"])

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

    def test_local_provider_requires_idle_model_and_memory_evidence(self):
        for row in self.s["providers"]:
            row["state"]="unavailable"
        self.s["providers"].append({"agent":"ollama","quota_group":"local","state":"ready",
            "checked_at":NOW.isoformat(),"runtime_id":"fixture-runtime",
            "no_extra_cost":True,"coordinator_verified":True})
        self.assertEqual(self.evaluate()["decision"],"wait")
        local=self.s["providers"][-1]
        local["local_resources"]={"runtime_id":"fixture-runtime","observed_at":NOW.isoformat(),
            "inventory_stable":True,"model":"qwen3.5:4b","model_present":True,
            "running_models":0,"available_mb":6143,"total_mb":16384}
        self.assertEqual(self.evaluate()["decision"],"wait")
        local["local_resources"]["available_mb"]=6144
        self.assertEqual(self.evaluate()["coordinator"],"ollama")
        local["local_resources"]["running_models"]=1
        self.assertEqual(self.evaluate()["decision"],"wait")

    def test_provider_observation_must_precede_runtime_snapshot(self):
        from datetime import timedelta
        self.s["providers"][0]["checked_at"]=(NOW+timedelta(seconds=1)).isoformat()
        result=supervisor.evaluate(self.s,now=NOW+timedelta(seconds=2))
        self.assertEqual(result["coordinator"],"antigravity")
        self.assertIn("newer",result["withheld"]["grok"])

    def test_partial_handoff_and_empty_successor_do_not_duplicate_candidate(self):
        master=self.s["master"]
        partial={"handoff_id":"partial","task_id":"fixture-a","repository":"michels-lab/FoamLens",
                 "status":"released","evidence_status":"blocked","commits":["d"*40],
                 "validations":["fixture regression"]}
        empty={**partial,"handoff_id":"empty","commits":[],"validations":[]}
        for history in ([partial],[partial,empty]):
            master["handoffs"]={"version":1,"latest":{"fixture-a":history[-1]},"history":history}
            result=self.evaluate()
            self.assertEqual(result["task_id"],"fixture-b")
            self.assertIn("fixture-a",result["task_withheld"])
            self.assertFalse(result["dispatch_allowed"])
        master["handoffs"]={"version":1,"latest":{"fixture-a":empty},"history":[empty]}
        self.assertEqual(self.evaluate()["task_id"],"fixture-a")

    def test_existing_evidence_and_provider_failover_use_same_policy(self):
        row = {"task_id":"fixture-a","repository":"michels-lab/FoamLens",
               "handoff_id":"proof","status":"completed","evidence_status":"verified"}
        self.s["master"]["handoffs"] = {"version":1,"latest":{"fixture-a":row},"history":[row]}
        self.s["providers"][0]["state"] = "quota_exhausted"
        result = self.evaluate()
        self.assertEqual((result["task_id"], result["coordinator"]), ("fixture-b","antigravity"))
        self.assertFalse(result["dispatch_allowed"])


class PackageCycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "supervisor-cycle.json"
        self.s = fixture()

    def tick(self, receipt=None):
        return supervisor_cycle.tick(self.path, self.s, receipt=receipt, now=NOW)

    def receipt(self, row, status, **extra):
        return {**row, "source":"verified_fixture", "status":status,
                "observed_at":NOW.isoformat(), **extra}

    def accept(self):
        row = self.tick()["intent"]
        self.tick(self.receipt(row, "accepted", dispatch_id="fixture-dispatch"))
        return row

    def settle(self, row):
        self.s["master"]["sha"] = "c"*40
        handoff = {"handoff_id":"fixture-package-handoff", "task_id":row["task_id"],
                   "repository":row["repository"], "branch":row["branch"],
                   "from_owner":"fixture", "from_role":"app-maintainer",
                   "status":"completed","evidence_status":"verified",
                   "created_at":NOW.isoformat(), "commits":["d"*40],
                   "validations":["fixture QA"],"blockers":[],"remaining_work":[]}
        self.s["master"]["handoffs"] = {"version":1,"latest":{row["task_id"]:handoff},"history":[handoff]}
        self.s["workers"] = [supervisor_cycle.fixture_worker(row, "fixture-dispatch", NOW)]
        self.s["settlement_evidence"] = {k:row[k] for k in
            ("request_id","task_id","repository","branch","contract_sha256","base_sha")}
        self.s["settlement_evidence"].update(candidate_sha="d"*40, master_sha="c"*40,
            observed_at=NOW.isoformat(), scope_verified=True, qa_verified=True)
        for package in self.s["master"]["reviewed_packages"]:
            package["master_sha"] = "c"*40
        return self.receipt(row,"settled_no_live_worker",dispatch_id="fixture-dispatch",
            exit_confirmed=True,master_reconciled=True,settled_master_sha="c"*40,
            settled_handoff_id=handoff["handoff_id"])


    def test_admission_reserves_terminal_byte_capacity_not_just_pending_size(self):
        from unittest.mock import patch
        from granada_engine import supervisor_intent
        from granada_engine.store import _json_bytes
        row=self.tick()["intent"]
        doc=json.loads(self.path.read_bytes())
        limit=len(self.path.read_bytes())
        # Re-run with space for the old pending record, but not for closure.
        self.path.unlink()
        with patch.object(supervisor_intent,"MAX_JOURNAL_BYTES",limit):
            out=self.tick()
            self.assertEqual(out["decision"],"hold")
            self.assertIn("terminal capacity",out["reason"])
            retained=json.loads(self.path.read_bytes())
            self.assertIsNone(retained["pending"])
            self.assertEqual(retained["history"],[])
            self.assertTrue(retained["account_edges"])
            self.assertLessEqual(len(_json_bytes(retained)),limit)
        self.assertEqual(self.tick()["decision"],"proposal_recorded")


    def test_known_quota_alias_component_requires_terminal_headroom(self):
        from unittest.mock import patch
        row=self.tick()["intent"]
        doc=json.loads(self.path.read_bytes())
        doc["account_edges"]=[{"agent":"grok","group":"grok"},
                              {"agent":"grok","group":"alias-a"},
                              {"agent":"opencode","group":"alias-a"}]
        # Three graph edges fit, but two dispositions may need to be retained
        # for each edge as quota exhaustion later escalates to billing.
        doc["quota_holds"]=[{"agent":"grok","group":"grok","reason":"quota_exhausted"},
                            {"agent":"grok","group":"alias-a","reason":"quota_exhausted"},
                            {"agent":"opencode","group":"alias-a","reason":"quota_exhausted"}]
        before=copy.deepcopy(doc)
        with patch.object(supervisor_cycle,"LIMIT",4):
            self.assertFalse(supervisor_cycle._terminal_headroom(doc,row))
        self.assertEqual(doc,before)
        self.assertTrue(supervisor_cycle._terminal_headroom(doc,row))

    def test_full_terminal_inventory_withholds_proposal_before_mutation(self):
        from unittest.mock import patch
        # Direct capacity contract: no need to fill a thousand records.
        row=self.tick()["intent"]
        doc=json.loads(self.path.read_bytes())
        with patch.object(supervisor_cycle,"LIMIT",1):
            for field in ("history","excluded"):
                copy_doc=copy.deepcopy(doc)
                copy_doc[field]=["capacity-used"]
                self.assertFalse(supervisor_cycle._terminal_headroom(copy_doc,row))
        self.assertTrue(supervisor_cycle._terminal_headroom(doc,row))

    def test_bounded_campaign_drains_queue_with_local_fallback_and_definite_rejection(self):
        for count in (3,6):
            report=supervisor_cycle.rehearsal_campaign(tasks=count)
            self.assertEqual(report["completed"],count-1)
            self.assertEqual(report["completed_tasks_removed_from_queue"],count-1)
            self.assertEqual(report["definite_rejections"],1)
            self.assertEqual(report["provider_rejections"],3)
            self.assertEqual(report["attempts"],count+3)
            self.assertEqual(report["final_decision"],"idle")
            self.assertFalse(report["pending"])
            self.assertFalse(report["dispatch_allowed"])
            self.assertEqual(report["held_providers"],["antigravity","codex","grok"])
        for invalid in (2,7,True):
            with self.assertRaises(supervisor.SupervisorError):
                supervisor_cycle.rehearsal_campaign(tasks=invalid)

    def test_campaign_cli_reports_synthetic_scope(self):
        import io
        from contextlib import redirect_stdout
        from granada_engine import cli
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["supervisor-rehearsal","--schema","2","--campaign-tasks","4"]),0)
        report=json.loads(out.getvalue())
        self.assertEqual(report["evidence"],"synthetic_only")
        self.assertEqual(report["attempts"],7)
        self.assertFalse(report["dispatch_allowed"])

    def test_public_rehearsal_runs_new_authority_lifecycle(self):
        import io
        from contextlib import redirect_stdout
        from granada_engine import cli
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["supervisor-rehearsal","--schema","2"]),0)
        report=json.loads(output.getvalue())
        self.assertEqual(report["authority_schema"],2)
        self.assertEqual(report["evidence"],"synthetic_only")
        self.assertEqual([r.get("agent") for r in report["events"]],["grok","antigravity",None,"antigravity"])
        self.assertTrue(report["events"][-1]["different_task"])
        self.assertFalse(report["dispatch_allowed"])

    def test_complete_package_cycle_continues_without_archived_claim(self):
        row = self.accept()
        self.assertEqual(self.tick()["decision"], "hold")
        receipt = self.settle(row)
        self.assertEqual(self.tick(receipt)["decision"], "reconciled")
        journal=json.loads(self.path.read_bytes())
        self.assertEqual(journal["version"],2)
        self.assertEqual(journal["history"][0], journal["last"])
        self.assertEqual(journal["last"]["settlement_proof"]["candidate_sha"],"d"*40)
        self.assertFalse(self.s["master"]["claims"]["history"])
        next_row=self.tick()["intent"]
        self.assertEqual(next_row["task_id"],"fixture-b")

    def test_rebuilt_queue_drains_after_settlement_and_restart(self):
        row=self.accept()
        receipt=self.settle(row)
        master=self.s["master"]
        master["queue"]["items"]=[r for r in master["queue"]["items"] if r["id"]!=row["task_id"]]
        self.tick(receipt)
        following=self.tick()["intent"]
        self.assertEqual(following["task_id"],"fixture-b")
        self.assertFalse(self.tick()["dispatch_allowed"])

    def test_excluded_removed_package_is_not_unresolved_but_unknown_task_is(self):
        master=self.s["master"]
        master["excluded"]=["fixture-a","fixture-b"]
        master["queue"]["items"]=[]
        self.assertEqual(supervisor.evaluate(self.s,now=NOW)["decision"],"idle")
        master["excluded"].remove("fixture-b")
        result=supervisor.evaluate(self.s,now=NOW)
        self.assertEqual(result["decision"],"hold")
        self.assertIn("fixture-b",result["task_withheld"])

    def test_settlement_rejects_stale_latest_and_reused_task_identity(self):
        row=self.accept()
        receipt=self.settle(row)
        master=self.s["master"]
        old=copy.deepcopy(master["handoffs"])
        original=self.path.read_bytes()
        handoff=master["handoffs"]["latest"][row["task_id"]]
        master["handoffs"]["history"].append({**handoff,"handoff_id":"later",
                                               "status":"released","evidence_status":"blocked"})
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(receipt)
        self.assertEqual(self.path.read_bytes(),original)
        master["handoffs"]=old
        master["queue"]["items"][0]["repository"]="michels-lab/IG-Cleaner-Pro"
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(receipt)
        self.assertEqual(self.path.read_bytes(),original)

    def test_settlement_rejects_extra_unreviewed_commit(self):
        row=self.accept()
        receipt=self.settle(row)
        raw=self.path.read_bytes()
        handoff=self.s["master"]["handoffs"]["latest"][row["task_id"]]
        handoff["commits"].insert(0,"e"*40)
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(receipt)
        self.assertEqual(self.path.read_bytes(),raw)

    def test_restart_requires_all_retained_closures_even_if_new_master_is_fresh(self):
        row=self.accept()
        receipt=self.settle(row)
        self.tick(receipt)
        master=self.s["master"]
        original=copy.deepcopy(master["handoffs"])
        raw=self.path.read_bytes()
        proof=json.loads(raw)["last"]["settlement_proof"]
        self.assertEqual(len(proof["handoff_sha256"]),64)
        master["sha"]="e"*40
        for entry in master["reviewed_packages"]:
            entry["master_sha"]=master["sha"]
        master["handoffs"]={"version":1,"latest":{},"history":[]}
        self.assertEqual(self.tick()["decision"],"hold")
        self.assertEqual(self.path.read_bytes(),raw)
        altered=copy.deepcopy(original)
        altered["history"][0]["validations"]=["rewritten"]
        altered["latest"][row["task_id"]]=altered["history"][0]
        master["handoffs"]=altered
        self.assertEqual(self.tick()["decision"],"hold")
        self.assertEqual(self.path.read_bytes(),raw)
        master["handoffs"]=original
        self.assertEqual(self.tick()["intent"]["task_id"],"fixture-b")

    def test_old_fixture_proof_is_readable_but_cannot_advance(self):
        row=self.accept()
        self.tick(self.settle(row))
        doc=json.loads(self.path.read_bytes())
        doc["last"]["settlement_proof"].pop("handoff_sha256")
        doc["history"][-1]=copy.deepcopy(doc["last"])
        supervisor_cycle.validate(doc)
        self.path.write_text(json.dumps(doc),encoding="utf-8")
        before=self.path.read_bytes()
        self.assertEqual(self.tick()["decision"],"hold")
        self.assertEqual(self.path.read_bytes(),before)

    def test_retained_history_allows_later_appended_record_without_replaying_settled_task(self):
        row=self.accept()
        self.tick(self.settle(row))
        master=self.s["master"]
        archive=master["handoffs"]
        record={**archive["history"][0],"handoff_id":"newer","outcome":"later historical checkpoint"}
        archive["history"].append(record)
        archive["latest"][row["task_id"]]=record
        self.assertEqual(self.tick()["intent"]["task_id"],"fixture-b")

    def test_lost_settlement_ack_is_idempotent_and_preserves_successor(self):
        row=self.accept()
        receipt=self.settle(row)
        self.tick(receipt)
        raw=self.path.read_bytes()
        out=self.tick(receipt)
        self.assertEqual(out["decision"],"receipt_already_recorded")
        self.assertTrue(out["historical_only"])
        self.assertFalse(out["dispatch_allowed"])
        self.assertEqual(raw,self.path.read_bytes())
        successor=self.tick()["intent"]
        raw=self.path.read_bytes()
        out=supervisor_cycle.tick(self.path,self.s,receipt=receipt,now=NOW,
                                  next_snapshot=copy.deepcopy(self.s))
        self.assertTrue(out["pending_preserved"])
        self.assertEqual(out["continuation"]["decision"],"hold")
        self.assertEqual(raw,self.path.read_bytes())
        self.assertEqual(json.loads(raw)["pending"],successor)

    def test_historical_receipt_changed_fields_never_acknowledge_or_mutate(self):
        row=self.accept()
        receipt=self.settle(row)
        self.tick(receipt)
        raw=self.path.read_bytes()
        for changes in ({"dispatch_id":"different"},{"exit_confirmed":False},
                        {"settled_master_sha":"e"*40},{"contract_sha256":"e"*64},
                        {"settled_handoff_id":"different"},{"observed_at":"2026-12-10T12:00:01+00:00"}):
            with self.assertRaises(supervisor.SupervisorError):
                self.tick({**receipt,**changes})
            self.assertEqual(self.path.read_bytes(),raw)

    def test_rejected_receipt_replay_cannot_add_holds_or_exclusions(self):
        row=self.tick()["intent"]
        receipt=self.receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted")
        self.tick(receipt)
        successor=self.tick()["intent"]
        raw=self.path.read_bytes()
        self.assertEqual(self.tick(receipt)["decision"],"receipt_already_recorded")
        with self.assertRaises(supervisor.SupervisorError):
            self.tick({**receipt,"reason":"billing_required"})
        self.assertEqual(raw,self.path.read_bytes())
        self.assertEqual(json.loads(raw)["pending"],successor)

    def test_legacy_terminal_receipt_without_digest_stays_held_on_replay(self):
        row=self.tick()["intent"]
        receipt=self.receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted")
        self.tick(receipt)
        doc=json.loads(self.path.read_bytes())
        doc["last"].pop("receipt_sha256")
        doc["history"][-1]=copy.deepcopy(doc["last"])
        self.path.write_text(json.dumps(doc),encoding="utf-8")
        raw=self.path.read_bytes()
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(receipt)
        self.assertEqual(raw,self.path.read_bytes())

    def test_durable_exclusions_derive_from_actual_terminal_dispositions(self):
        row=self.tick()["intent"]
        self.tick(self.receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="rejected"))
        doc=json.loads(self.path.read_bytes())
        self.assertEqual(doc["excluded"],[row["task_id"]])
        self.assertEqual(doc["last"]["rejection_reason"],"rejected")
        for excluded in ([],[row["task_id"],"fixture-b"]):
            changed=copy.deepcopy(doc)
            changed["excluded"]=excluded
            with self.assertRaisesRegex(supervisor.SupervisorError,"exclusions"):
                supervisor_cycle.validate(changed)
        self.assertEqual(self.tick()["intent"]["task_id"],"fixture-b")

    def test_quota_rejection_cannot_be_excluded_or_lose_direct_account_hold(self):
        row=self.tick()["intent"]
        self.tick(self.receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        doc=json.loads(self.path.read_bytes())
        self.assertEqual(doc["last"]["rejection_reason"],"quota_exhausted")
        changed=copy.deepcopy(doc)
        changed["excluded"]=[row["task_id"]]
        with self.assertRaises(supervisor.SupervisorError):
            supervisor_cycle.validate(changed)
        changed=copy.deepcopy(doc)
        changed["quota_holds"]=[]
        with self.assertRaisesRegex(supervisor.SupervisorError,"direct hold"):
            supervisor_cycle.validate(changed)
        self.assertEqual(self.tick()["intent"]["task_id"],row["task_id"])

    def test_legacy_rejection_disposition_not_inferred_after_restart(self):
        row=self.tick()["intent"]
        self.tick(self.receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        doc=json.loads(self.path.read_bytes())
        doc["last"].pop("rejection_reason")
        doc["history"][-1]=copy.deepcopy(doc["last"])
        self.path.write_text(json.dumps(doc),encoding="utf-8")
        raw=self.path.read_bytes()
        supervisor_cycle.validate(doc)
        self.assertEqual(self.tick()["decision"],"hold")
        self.assertEqual(raw,self.path.read_bytes())

    def test_legacy_quota_attempt_before_later_completion_remains_readable(self):
        first=self.tick()["intent"]
        self.tick(self.receipt(first,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        retry=self.tick()["intent"]
        self.tick(self.receipt(retry,"accepted",dispatch_id="fixture-dispatch"))
        self.tick(self.settle(retry))
        doc=json.loads(self.path.read_bytes())
        doc["history"][0].pop("rejection_reason")
        doc["history"][0].pop("receipt_sha256")
        supervisor_cycle.validate(doc)
        self.path.write_text(json.dumps(doc),encoding="utf-8")
        raw=self.path.read_bytes()
        self.assertEqual(self.tick()["decision"],"hold")
        self.assertEqual(raw,self.path.read_bytes())

    def test_quota_failover_preserves_exact_package_and_request_identity(self):
        first=self.tick()["intent"]
        self.tick(self.receipt(first,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        second=self.tick()["intent"]
        self.assertEqual(second["contract_sha256"],first["contract_sha256"])
        self.assertNotEqual(second["request_id"],first["request_id"])
        self.assertEqual(second["coordinator"],"antigravity")
        self.assertFalse(self.tick()["dispatch_allowed"])

    def test_quota_retry_cannot_change_package_scope_or_starve_independent_work(self):
        first=self.tick()["intent"]
        self.tick(self.receipt(first,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        self.s["master"]["reviewed_packages"][0]=package(self.s,"fixture-a",first["repository"],base="f"*40)
        following=self.tick()["intent"]
        self.assertEqual(following["task_id"],"fixture-b")
        self.assertEqual(following["coordinator"],"antigravity")

    def test_retry_history_rejects_changed_contract_and_reused_dispatch(self):
        first=self.tick()["intent"]
        self.tick(self.receipt(first,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        retry=self.tick()["intent"]
        raw=self.path.read_bytes()
        journal=json.loads(raw)
        journal["pending"]["contract_sha256"]="f"*64
        with self.assertRaises(supervisor.SupervisorError):
            supervisor_cycle.validate(journal)
        self.assertEqual(self.path.read_bytes(),raw)
        self.tick(self.receipt(retry,"accepted",dispatch_id="fixture-dispatch"))
        self.tick(self.settle(retry))
        following=self.tick()["intent"]
        raw=self.path.read_bytes()
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(self.receipt(following,"accepted",dispatch_id="fixture-dispatch"))
        self.assertEqual(self.path.read_bytes(),raw)

    def test_attempt_history_rejects_reordered_chronology(self):
        from datetime import timedelta
        first=self.tick()["intent"]
        self.tick(self.receipt(first,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        self.tick()
        doc=json.loads(self.path.read_bytes())
        doc["pending"]["created_at"]=(NOW-timedelta(seconds=1)).isoformat()
        with self.assertRaises(supervisor.SupervisorError):
            supervisor_cycle.validate(doc)

    def test_one_receipt_advances_to_next_task_with_two_durable_boundaries(self):
        row=self.accept()
        receipt=self.settle(row)
        result=supervisor_cycle.tick(self.path,self.s,receipt=receipt,now=NOW,
                                     next_snapshot=copy.deepcopy(self.s))
        self.assertEqual(result["decision"],"reconciled")
        following=result["continuation"]["intent"]
        self.assertEqual(following["task_id"],"fixture-b")
        journal=json.loads(self.path.read_bytes())
        self.assertEqual(journal["history"][0]["request_id"],row["request_id"])
        self.assertEqual(journal["pending"],following)
        self.assertFalse(result["dispatch_allowed"])
        self.assertEqual(self.tick()["decision"],"hold")

    def test_continuation_quota_rejection_selects_next_provider_same_package(self):
        row=self.tick()["intent"]
        receipt=self.receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted")
        result=supervisor_cycle.tick(self.path,self.s,receipt=receipt,now=NOW,
                                    next_snapshot=copy.deepcopy(self.s))
        following=result["continuation"]["intent"]
        self.assertEqual(following["task_id"],row["task_id"])
        self.assertEqual(following["contract_sha256"],row["contract_sha256"])
        self.assertEqual(following["coordinator"],"antigravity")
        self.assertNotEqual(following["request_id"],row["request_id"])

    def test_accepted_receipt_does_not_advance_even_with_second_snapshot(self):
        row=self.tick()["intent"]
        receipt=self.receipt(row,"accepted",dispatch_id="fixture-dispatch")
        result=supervisor_cycle.tick(self.path,self.s,receipt=receipt,now=NOW,
                                    next_snapshot=copy.deepcopy(self.s))
        self.assertEqual(result["continuation"]["decision"],"hold")
        self.assertEqual(json.loads(self.path.read_bytes())["pending"]["request_id"],row["request_id"])

    def test_invalid_continuation_cannot_erase_committed_settlement(self):
        row=self.accept()
        receipt=self.settle(row)
        result=supervisor_cycle.tick(self.path,self.s,receipt=receipt,now=NOW,
                                    next_snapshot={"source":"untrusted"})
        self.assertEqual(result["continuation"]["decision"],"hold")
        journal=json.loads(self.path.read_bytes())
        self.assertIsNone(journal["pending"])
        self.assertEqual(journal["last"]["request_id"],row["request_id"])
        self.assertEqual(self.tick()["intent"]["task_id"],"fixture-b")

    def test_same_byte_substitution_after_settlement_does_not_propose_successor(self):
        from unittest.mock import patch
        row=self.accept()
        receipt=self.settle(row)
        real=supervisor_cycle.save_json
        calls=[]
        def swapped(path,doc,**kwargs):
            published=real(path,doc,**kwargs)
            calls.append(1)
            if len(calls)==1:
                other=path.with_suffix(".replacement")
                other.write_bytes(path.read_bytes())
                other.replace(path)
            return published
        with patch.object(supervisor_cycle,"save_json",side_effect=swapped):
            with self.assertRaisesRegex(ValueError,"preimage changed"):
                supervisor_cycle.tick(self.path,self.s,receipt=receipt,now=NOW,
                    next_snapshot=copy.deepcopy(self.s))
        self.assertEqual(len(calls),1)
        journal=json.loads(self.path.read_bytes())
        self.assertIsNone(journal["pending"])
        self.assertEqual(journal["last"]["request_id"],row["request_id"])

    def test_interrupted_successor_write_retains_settlement_and_restarts(self):
        from unittest.mock import patch
        row=self.accept()
        receipt=self.settle(row)
        real=supervisor_cycle.save_json
        calls=[]
        def interrupted(*args,**kwargs):
            calls.append(1)
            if len(calls)==2:
                raise OSError("fixture interruption before successor write")
            return real(*args,**kwargs)
        with patch.object(supervisor_cycle,"save_json",side_effect=interrupted):
            with self.assertRaises(OSError):
                supervisor_cycle.tick(self.path,self.s,receipt=receipt,now=NOW,
                                      next_snapshot=copy.deepcopy(self.s))
        journal=json.loads(self.path.read_bytes())
        self.assertEqual(journal["last"]["request_id"],row["request_id"])
        self.assertIsNone(journal["pending"])
        self.assertEqual(self.tick()["intent"]["task_id"],"fixture-b")

    def test_continuation_rejects_pre_settlement_master_and_observation(self):
        from datetime import timedelta
        row=self.accept()
        old=copy.deepcopy(self.s)
        receipt=self.settle(row)
        self.tick(receipt)
        result=supervisor_cycle.tick(self.path,old,now=NOW)
        self.assertEqual(result["decision"],"hold")
        self.assertIn("master observation",result["reason"])
        stale=copy.deepcopy(self.s)
        stale["observed_at"]=(NOW-timedelta(seconds=1)).isoformat()
        self.assertEqual(supervisor_cycle.tick(self.path,stale,now=NOW)["decision"],"hold")
        self.assertEqual(self.tick()["intent"]["task_id"],"fixture-b")


    def test_successor_requires_current_worker_and_provider_observations(self):
        from datetime import timedelta
        row=self.tick()["intent"]
        self.tick(self.receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        previous=(NOW-timedelta(seconds=1)).isoformat()
        raw=self.path.read_bytes()
        self.s["workers"]=[{"dispatch_id":"independent","runtime_id":row["runtime_id"],
            "state":"stopped","exit_confirmed":True,"observed_at":previous}]
        out=self.tick()
        self.assertEqual(out["decision"],"hold")
        self.assertEqual(self.path.read_bytes(),raw)
        self.s["workers"]=[]
        for provider in self.s["providers"]:
            provider["checked_at"]=previous
        self.assertEqual(self.tick()["decision"],"wait")
        self.assertEqual(self.path.read_bytes(),raw)
        self.s["providers"][1]["checked_at"]=NOW.isoformat()
        self.assertEqual(self.tick()["intent"]["coordinator"],"antigravity")

    def test_successor_local_resources_must_also_follow_resolution(self):
        from datetime import timedelta
        row=self.tick()["intent"]
        self.tick(self.receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        for provider in self.s["providers"]:
            provider["state"]="unavailable"
        local={"agent":"ollama","quota_group":"local","state":"ready",
            "checked_at":NOW.isoformat(),"runtime_id":row["runtime_id"],
            "no_extra_cost":True,"coordinator_verified":True,
            "local_resources":{"runtime_id":row["runtime_id"],
            "observed_at":(NOW-timedelta(seconds=1)).isoformat(),
            "inventory_stable":True,"model":"qwen3.5:4b","model_present":True,
            "running_models":0,"available_mb":8192,"total_mb":16384}}
        self.s["providers"].append(local)
        self.assertEqual(self.tick()["decision"],"wait")
        local["local_resources"]["observed_at"]=NOW.isoformat()
        self.assertEqual(self.tick()["intent"]["coordinator"],"ollama")

    def test_rejection_preserves_same_scope_and_unbound_active_sessions(self):
        row=self.tick()["intent"]
        raw=self.path.read_bytes()
        receipt=self.receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted")
        for key,identity in (("workers",{"dispatch_id":"other"}),("manual_sessions",{"session_id":"other"})):
            for scope in ({"task_id":row["task_id"],"state":"stopped","exit_confirmed":True},
                          {"repository":row["repository"].upper(),"state":"running"},
                          {"state":"waiting"}):
                self.s[key]=[{**identity,"runtime_id":row["runtime_id"],
                    "observed_at":NOW.isoformat(),**scope}]
                with self.assertRaisesRegex(supervisor.SupervisorError,"rejection contradicts"):
                    self.tick(receipt)
                self.assertEqual(self.path.read_bytes(),raw)
            self.s[key]=[]
        self.assertEqual(self.tick(receipt)["decision"],"reconciled")

    def test_rejection_contradicted_by_observed_worker_preserves_request(self):
        row = self.tick()["intent"]
        before = self.path.read_bytes()
        for state in ("running", "stopped"):
            worker = supervisor_cycle.fixture_worker(row, "d1", NOW)
            worker["state"] = state
            self.s["workers"] = [worker]
            with self.assertRaisesRegex(supervisor.SupervisorError, "contradicts observed worker"):
                self.tick(self.receipt(row, "rejected_no_effect", no_effect_confirmed=True,
                                       reason="quota_exhausted"))
            self.assertEqual(self.path.read_bytes(), before)

    def test_rejection_requires_complete_manual_and_worker_census(self):
        row = self.tick()["intent"]
        receipt = self.receipt(row, "rejected_no_effect", no_effect_confirmed=True,
                               reason="quota_exhausted")
        before = self.path.read_bytes()
        self.s["manual_inventory_complete"] = False
        with self.assertRaisesRegex(supervisor.SupervisorError, "complete unambiguous census"):
            self.tick(receipt)
        self.s["manual_inventory_complete"] = True
        self.s["workers"] = [{"dispatch_id": "unknown", "state": "lost",
                              "runtime_id": "fixture-runtime", "observed_at": NOW.isoformat()}]
        with self.assertRaisesRegex(supervisor.SupervisorError, "complete unambiguous census"):
            self.tick(receipt)
        self.assertEqual(self.path.read_bytes(), before)


    def test_no_effect_rejection_requires_post_receipt_census(self):
        from datetime import timedelta
        row = self.tick()["intent"]
        before = self.path.read_bytes()
        previous = (NOW-timedelta(seconds=1)).isoformat()
        receipt = self.receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted")
        for key,record in (
            ("workers",{"dispatch_id":"independent","state":"stopped","exit_confirmed":True}),
            ("manual_sessions",{"session_id":"manual","state":"stopped","exit_confirmed":True})):
            self.s[key]=[{**record,"runtime_id":row["runtime_id"],"observed_at":previous}]
            with self.assertRaisesRegex(supervisor.SupervisorError,"complete unambiguous census"):
                self.tick(receipt)
            self.assertEqual(self.path.read_bytes(),before)
            self.s[key]=[]
        self.assertEqual(self.tick(receipt)["decision"],"reconciled")
        self.assertEqual(self.tick()["intent"]["coordinator"],"antigravity")

    def test_settlement_requires_complete_manual_and_current_census(self):
        from datetime import timedelta
        row=self.accept()
        receipt=self.settle(row)
        before=self.path.read_bytes()
        self.s["manual_inventory_complete"]=False
        with self.assertRaisesRegex(supervisor.SupervisorError,"settlement requires complete"):
            self.tick(receipt)
        self.assertEqual(self.path.read_bytes(),before)
        self.s["manual_inventory_complete"]=True
        self.s["manual_sessions"]=[{"session_id":"m","state":"stopped","exit_confirmed":True,
            "runtime_id":row["runtime_id"],"observed_at":(NOW-timedelta(seconds=1)).isoformat()}]
        with self.assertRaisesRegex(supervisor.SupervisorError,"settlement requires complete"):
            self.tick(receipt)
        self.assertEqual(self.path.read_bytes(),before)
        self.s["manual_sessions"]=[]
        self.assertEqual(self.tick(receipt)["decision"],"reconciled")

    def test_settlement_preserves_active_same_scope_and_unbound_work(self):
        row=self.accept()
        receipt=self.settle(row)
        before=self.path.read_bytes()
        base={"state":"running","runtime_id":row["runtime_id"],"observed_at":NOW.isoformat()}
        for key,identity in (("workers",{"dispatch_id":"another"}),("manual_sessions",{"session_id":"manual"})):
            prior=copy.deepcopy(self.s[key])
            for scope in ({},{"repository":row["repository"].upper()},
                          {"repository":"other/repo","task_id":row["task_id"]},
                          {"repository":"other/repo","request_id":row["request_id"]}):
                self.s[key]=prior+[{**base,**identity,**scope}]
                with self.assertRaises(supervisor.SupervisorError):
                    self.tick(receipt)
                self.assertEqual(self.path.read_bytes(),before)
            self.s[key]=prior
        self.s["manual_sessions"]=[{**base,"session_id":"independent","repository":"other/repo"}]
        result=supervisor_cycle.tick(self.path,self.s,receipt=receipt,now=NOW,
                                    next_snapshot=copy.deepcopy(self.s))
        self.assertEqual(result["settlement"]["decision"],"reconciled")
        self.assertEqual(result["continuation"]["decision"],"preserve")
        self.assertIsNone(json.loads(self.path.read_bytes())["pending"])

    def test_invalid_repository_alias_cannot_prove_independent_settlement(self):
        row=self.accept()
        receipt=self.settle(row)
        before=self.path.read_bytes()
        for key,identity in (("workers",{"dispatch_id":"other"}),
                             ("manual_sessions",{"session_id":"other"})):
            prior=copy.deepcopy(self.s[key])
            for alias in ("unknown","other//repo","../repo",row["repository"]+".git",
                          "https://github.com/"+row["repository"]):
                self.s[key]=prior+[{**identity,"state":"running","runtime_id":row["runtime_id"],
                    "observed_at":NOW.isoformat(),"repository":alias}]
                with self.assertRaisesRegex(supervisor.SupervisorError,"repository"):
                    self.tick(receipt)
                self.assertEqual(self.path.read_bytes(),before)
            self.s[key]=prior
        self.assertEqual(self.tick(receipt)["decision"],"reconciled")

    def test_accepted_receipt_rejects_contradictory_manual_request(self):
        row=self.tick()["intent"]
        before=self.path.read_bytes()
        manual={"session_id":"manual","request_id":row["request_id"],
                "runtime_id":row["runtime_id"],"observed_at":NOW.isoformat(),
                "state":"waiting","task_id":row["task_id"],"repository":"other/repo"}
        self.s["manual_sessions"]=[manual]
        receipt=self.receipt(row,"accepted",dispatch_id="d1")
        with self.assertRaisesRegex(supervisor.SupervisorError,"correlated manual session"):
            self.tick(receipt)
        self.assertEqual(self.path.read_bytes(),before)
        manual["repository"]=row["repository"]
        self.s["manual_sessions"].append({**manual,"session_id":"duplicate"})
        with self.assertRaisesRegex(supervisor.SupervisorError,"duplicate manual session request"):
            self.tick(receipt)
        self.assertEqual(self.path.read_bytes(),before)
        self.s["manual_sessions"]=[manual]
        self.assertEqual(self.tick(receipt)["decision"],"preserve")

    def test_manual_binding_invalid_never_settles_or_proposes(self):
        self.s["manual_sessions"]=[{"session_id":"manual","state":"stopped","exit_confirmed":True,
            "runtime_id":"fixture-runtime","observed_at":NOW.isoformat(),"repository":{"bad":"shape"}}]
        with self.assertRaisesRegex(supervisor.SupervisorError,"manual session repository"):
            supervisor.evaluate(self.s,now=NOW)

    def test_receipt_dispatch_collision_does_not_change_pending(self):
        row = self.tick()["intent"]
        before = self.path.read_bytes()
        worker = supervisor_cycle.fixture_worker(row, "d1", NOW)
        worker["repository"] = "other/repo"
        self.s["workers"] = [worker]
        with self.assertRaisesRegex(supervisor.SupervisorError, "contradicts observed dispatch"):
            self.tick(self.receipt(row, "accepted", dispatch_id="d1"))
        self.assertEqual(self.path.read_bytes(), before)
        worker["repository"] = row["repository"]
        with self.assertRaisesRegex(supervisor.SupervisorError, "contradicts observed dispatch"):
            self.tick(self.receipt(row, "accepted", dispatch_id="d2"))
        self.assertEqual(self.path.read_bytes(), before)

    def test_future_worker_and_manual_observations_do_not_admit_dispatch(self):
        from datetime import timedelta
        future = (NOW+timedelta(seconds=1)).isoformat()
        later = NOW+timedelta(seconds=2)
        self.s["workers"] = [{"dispatch_id": "d1", "state": "stopped", "exit_confirmed": True,
                              "runtime_id": "fixture-runtime", "observed_at": future}]
        self.assertEqual(supervisor.evaluate(self.s, now=later)["decision"], "hold")
        self.s["workers"] = []
        self.s["manual_sessions"] = [{"session_id": "m1", "state": "stopped",
                                      "exit_confirmed": True, "runtime_id": "fixture-runtime",
                                      "observed_at": future}]
        self.assertEqual(supervisor.evaluate(self.s, now=later)["decision"], "hold")

    def test_two_dispatches_for_one_request_are_not_a_valid_census(self):
        row = self.tick()["intent"]
        self.s["workers"] = [supervisor_cycle.fixture_worker(row, ident, NOW)
                             for ident in ("d1", "d2")]
        before = self.path.read_bytes()
        with self.assertRaisesRegex(supervisor.SupervisorError, "duplicate worker request"):
            self.tick(self.receipt(row, "accepted", dispatch_id="d1"))
        self.assertEqual(self.path.read_bytes(), before)

    def test_independent_running_worker_preserves_new_dispatch_hold_after_rejection(self):
        row = self.tick()["intent"]
        self.s["workers"] = [{"dispatch_id": "independent", "request_id": "other-request",
                              "task_id": "other-task", "repository": "other/repo",
                              "runtime_id": "fixture-runtime", "state": "running",
                              "observed_at": NOW.isoformat()}]
        receipt = self.receipt(row, "rejected_no_effect", no_effect_confirmed=True,
                               reason="quota_exhausted")
        result = supervisor_cycle.tick(self.path, self.s, receipt=receipt, now=NOW,
                                       next_snapshot=copy.deepcopy(self.s))
        self.assertEqual(result["continuation"]["decision"], "preserve")
        self.assertIsNone(json.loads(self.path.read_bytes())["pending"])

    def test_negative_health_is_durable_before_first_attempt_and_after_restart(self):
        first = self.s["providers"][0]
        first["state"] = "quota_exhausted"
        self.s["providers"][1]["quota_group"] = first["quota_group"]
        self.s["providers"][2]["state"] = "unavailable"
        self.assertEqual(self.tick()["decision"], "wait")
        retained = json.loads(self.path.read_bytes())
        self.assertIsNone(retained["pending"])
        self.assertEqual(retained["history"], [])
        self.assertEqual({row["agent"] for row in retained["quota_holds"]}, {"grok", "antigravity"})
        first["state"] = "ready"
        self.s["providers"][1]["quota_group"] = "renamed"
        self.assertEqual(self.tick()["decision"], "wait")

    def test_idle_and_manual_work_do_not_lose_negative_observations(self):
        self.s["master"]["queue"]["items"] = []
        self.s["providers"][0]["state"] = "billing_required"
        result = self.tick()
        self.assertIn(result["decision"], ("idle", "hold"))
        self.assertEqual(json.loads(self.path.read_bytes())["quota_holds"],
                         [{"agent": "grok", "group": "grok", "reason": "billing_required"}])
        self.s["manual_sessions"] = [{"session_id": "manual", "runtime_id": "fixture-runtime",
                                      "state": "running", "observed_at": NOW.isoformat()}]
        self.s["providers"][1]["state"] = "quota_exhausted"
        self.assertEqual(self.tick()["decision"], "preserve")
        self.assertIn({"agent": "antigravity", "group": "antigravity", "reason": "quota_exhausted"},
                      json.loads(self.path.read_bytes())["quota_holds"])

    def test_pending_negative_health_cannot_clear_intent_and_billing_is_append_only(self):
        row = self.tick()["intent"]
        self.s["providers"][0]["state"] = "quota_exhausted"
        self.assertEqual(self.tick()["decision"], "hold")
        before = json.loads(self.path.read_bytes())
        self.assertEqual(before["pending"], row)
        receipt = self.receipt(row, "rejected_no_effect", no_effect_confirmed=True,
                               reason="billing_required")
        self.tick(receipt)
        after = json.loads(self.path.read_bytes())
        self.assertEqual(after["quota_holds"][:len(before["quota_holds"])], before["quota_holds"])
        self.assertIn({"agent": "grok", "group": "grok", "reason": "billing_required"}, after["quota_holds"])
        self.assertIsNone(after["pending"])
        self.assertEqual(self.tick()["intent"]["coordinator"], "antigravity")


    def test_unverified_negative_alias_does_not_starve_verified_independent_provider(self):
        from granada_engine import supervisor_provider_policy as policy
        base=self.s["providers"][1]
        negative={**base,"agent":"grok","state":"billing_required","runtime_id":"foreign"}
        choice,eligible,withheld=policy.choose([negative,base],"fixture-runtime",NOW,
                                        schema=2,snapshot_at=NOW.isoformat())
        self.assertEqual(choice,"antigravity")
        self.assertNotIn("grok",eligible)
        self.assertIn("grok",withheld)
        negative["runtime_id"]="fixture-runtime"
        choice,eligible,withheld=policy.choose([negative,base],"fixture-runtime",NOW,
                                        schema=2,snapshot_at=NOW.isoformat())
        self.assertIsNone(choice)
        self.assertIn("shared account",withheld["antigravity"])

    def test_unverified_negative_health_does_not_become_durable_authority(self):
        from datetime import timedelta
        from granada_engine import supervisor_provider_policy as policy
        base = {**self.s["providers"][0], "state": "billing_required"}
        for fields in ({"runtime_id": "foreign"}, {"coordinator_verified": False},
                       {"checked_at": (NOW-timedelta(seconds=301)).isoformat()},
                       {"checked_at": (NOW+timedelta(seconds=1)).isoformat()}):
            rows = [{**base, **fields}]
            self.assertEqual(policy.expand_holds(rows, "fixture-runtime", NOW, NOW.isoformat(), []), [])

    def test_rejection_does_not_permanently_bind_unverified_alias(self):
        row = self.tick()["intent"]
        alias = self.s["providers"][1]
        alias.update(quota_group=row["quota_group"], runtime_id="foreign")
        self.tick(self.receipt(row, "rejected_no_effect", no_effect_confirmed=True,
                               reason="quota_exhausted"))
        held = json.loads(self.path.read_bytes())["quota_holds"]
        self.assertEqual({h["agent"] for h in held}, {"grok"})
        alias.update(quota_group="independent", runtime_id="fixture-runtime")
        self.assertEqual(self.tick()["intent"]["coordinator"], "antigravity")

    def test_new_alias_discovered_while_waiting_remains_held_after_rename(self):
        row=self.tick()["intent"]
        self.tick(self.receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        providers=self.s["providers"]
        providers[1]["state"]=providers[2]["state"]="unavailable"
        providers.append({**providers[0],"agent":"opencode"})
        self.assertEqual(self.tick()["decision"],"wait")
        held=json.loads(self.path.read_bytes())["quota_holds"]
        self.assertIn({"agent":"opencode","group":"grok","reason":"quota_exhausted"},held)
        providers.pop(0)
        providers[-1]["quota_group"]="new-account-name"
        self.assertEqual(self.tick()["decision"],"wait")
        providers[1]["state"]="ready"
        self.assertEqual(self.tick()["intent"]["coordinator"],"codex")

    def test_stale_or_foreign_alias_does_not_add_durable_edge(self):
        from datetime import timedelta
        from granada_engine import supervisor_provider_policy as policy
        existing=[{"agent":"grok","group":"grok","reason":"quota_exhausted"}]
        base=self.s["providers"][0]
        for changes in ({"runtime_id":"other-runtime"},{"coordinator_verified":False},
                        {"checked_at":(NOW-timedelta(seconds=301)).isoformat()},
                        {"checked_at":(NOW+timedelta(seconds=1)).isoformat()}):
            rows=[base,{**base,"agent":"opencode",**changes}]
            self.assertEqual(policy.expand_holds(rows,"fixture-runtime",NOW,NOW.isoformat(),existing),[])

    def test_durable_alias_graph_keeps_both_old_and_new_group_edges(self):
        from granada_engine import supervisor_provider_policy as policy
        existing=[{"agent":"grok","group":"original","reason":"billing_required"}]
        base=self.s["providers"][0]
        rows=[{**base,"quota_group":"renamed"},
              {**base,"agent":"opencode","quota_group":"renamed"}]
        expanded=policy.expand_holds(rows,"fixture-runtime",NOW,NOW.isoformat(),existing)
        self.assertEqual({(r["agent"],r["group"],r["reason"]) for r in expanded},
                         {("grok","renamed","billing_required"),("opencode","renamed","billing_required")})
        self.assertEqual(policy.expand_holds(rows,"fixture-runtime",NOW,NOW.isoformat(),existing+expanded),[])

    def test_healthy_alias_history_survives_disappearance_before_quota_rejection(self):
        from granada_engine import supervisor_provider_policy as policy
        self.s["providers"][1]["quota_group"]="grok"
        first=self.tick()["intent"]
        saved=json.loads(self.path.read_bytes())
        self.assertIn({"agent":"antigravity","group":"grok"},saved["account_edges"])
        alias=self.s["providers"].pop(1)
        self.tick(self.receipt(first,"rejected_no_effect",no_effect_confirmed=True,
                               reason="quota_exhausted"))
        self.s["providers"].append({**alias,"quota_group":"renamed-account"})
        retained=json.loads(self.path.read_bytes())
        self.assertIn({"agent":"antigravity","group":"grok","reason":"quota_exhausted"},
                      retained["quota_holds"])
        preview=supervisor.evaluate(self.s,now=NOW,quota_holds=retained["quota_holds"],
                                    account_edges=retained["account_edges"])
        self.assertEqual(preview["coordinator"],"codex")
        self.assertEqual(self.tick()["intent"]["coordinator"],"codex")
        self.assertFalse(preview["dispatch_allowed"])

    def test_billing_propagates_through_absent_historical_edges(self):
        from granada_engine import supervisor_provider_policy as policy
        edges=[{"agent":"grok","group":"a"},
               {"agent":"grok","group":"b"},
               {"agent":"antigravity","group":"b"},
               {"agent":"antigravity","group":"c"},
               {"agent":"opencode","group":"c"}]
        rows=[{**self.s["providers"][0],"agent":"opencode","quota_group":"c",
               "state":"billing_required"}]
        existing=[{"agent":"grok","group":"a","reason":"quota_exhausted"}]
        expanded=policy.expand_holds(rows,"fixture-runtime",NOW,NOW.isoformat(),existing,
                                     account_edges=edges)
        self.assertEqual({(x["agent"],x["group"]) for x in expanded
                          if x["reason"]=="billing_required"},
                         {(x["agent"],x["group"]) for x in edges})
        self.assertEqual(policy.expand_holds(rows,"fixture-runtime",NOW,NOW.isoformat(),
                        existing+expanded,account_edges=edges),[])

    def test_unverified_healthy_alias_never_becomes_historical_edge(self):
        from datetime import timedelta
        from granada_engine import supervisor_provider_policy as policy
        base={**self.s["providers"][0],"agent":"opencode"}
        for change in ({"runtime_id":"other"},{"coordinator_verified":False},
                       {"checked_at":(NOW-timedelta(seconds=301)).isoformat()},
                       {"checked_at":(NOW+timedelta(seconds=1)).isoformat()}):
            self.assertEqual(policy.verified_edges([{**base,**change}],"fixture-runtime",
                                                   NOW,NOW.isoformat()),[])
        self.assertEqual(policy.verified_edges([base],"fixture-runtime",NOW,NOW.isoformat()),
                         [{"agent":"opencode","group":"grok"}])

    def test_idle_legacy_cycle_records_verified_edges_without_proposal(self):
        legacy=supervisor_cycle._empty(2)
        del legacy["account_edges"]
        self.path.write_text(json.dumps(legacy),encoding="utf-8")
        self.s["master"]["queue"]["items"]=[]
        self.assertIn(self.tick()["decision"],("hold","idle"))
        saved=json.loads(self.path.read_bytes())
        self.assertEqual(len(saved["account_edges"]),3)
        self.assertIsNone(saved["pending"])
        before=self.path.read_bytes()
        self.tick()
        self.assertEqual(self.path.read_bytes(),before)

    def test_account_edge_validation_rejects_duplicates_and_legacy_schema(self):
        doc=supervisor_cycle._empty(2)
        edge={"agent":"grok","group":"safe"}
        for bad in ([edge,edge],[{"agent":"not-a-provider","group":"safe"}],
                    [{"agent":"grok","group":None}],[{"agent":"grok","group":"safe","extra":True}],
                    [dict(agent="grok",group="g"+str(i)) for i in range(1001)]):
            with self.subTest(bad=len(bad)):
                with self.assertRaises(supervisor.SupervisorError):
                    supervisor_cycle.validate({**doc,"account_edges":bad})
        with self.assertRaises(supervisor.SupervisorError):
            supervisor_cycle.validate({**supervisor_cycle._empty(),"account_edges":[edge]})

    def test_pending_alias_observation_persists_without_new_intent(self):
        first=self.tick()["intent"]
        self.s["providers"].append({**self.s["providers"][0],"agent":"opencode"})
        self.assertEqual(self.tick()["decision"],"hold")
        saved=json.loads(self.path.read_bytes())
        self.assertEqual(saved["pending"],first)
        self.assertIn({"agent":"opencode","group":"grok"},saved["account_edges"])
        self.assertEqual(saved["history"],[])
        self.assertEqual(saved["quota_holds"],[])

    def test_pending_quota_capacity_preserves_terminal_receipt(self):
        from unittest.mock import patch
        from granada_engine import coordination_status, runtime_journals
        first=self.tick()["intent"]
        before=json.loads(self.path.read_bytes())
        self.s["providers"].append({**self.s["providers"][0],"agent":"opencode"})
        with patch.object(supervisor_cycle,"LIMIT",len(before["account_edges"])):
            hold=self.tick()
            self.assertTrue(hold["capacity_review_required"])
            held=json.loads(self.path.read_bytes())
            self.assertEqual(held["pending"],first)
            self.assertEqual(held["account_edges"],before["account_edges"])
            receipt=self.receipt(first,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted")
            self.assertTrue(self.tick(receipt)["capacity_review_required"])
            done=json.loads(self.path.read_bytes())
            self.assertIsNone(done["pending"])
            self.assertEqual(len(done["history"]),1)
            self.assertEqual(done["quota_holds"],[{"agent":"grok","group":"grok","reason":"quota_exhausted"}])
            self.assertEqual(self.tick()["decision"],"hold")
            self.assertEqual(coordination_status.supervisor(done)["next_action"],"fixture_capacity_review_required")
            self.assertEqual(runtime_journals.projection({runtime_journals.SUPERVISOR:done})["status"],
                             "runtime_review_required")
            runtime_journals.guard_continuity({runtime_journals.SUPERVISOR:held},
                                               {runtime_journals.SUPERVISOR:done},lambda v:v)
            removed=copy.deepcopy(done)
            removed.pop("capacity_review_required")
            with self.assertRaises(ValueError):
                runtime_journals.guard_continuity({runtime_journals.SUPERVISOR:done},
                                                   {runtime_journals.SUPERVISOR:removed},lambda v:v)

    def test_terminal_receipt_does_not_require_space_for_new_aliases(self):
        from unittest.mock import patch
        first=self.tick()["intent"]
        before=json.loads(self.path.read_bytes())
        self.s["providers"].append({**self.s["providers"][0],"agent":"opencode"})
        receipt=self.receipt(first,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted")
        with patch.object(supervisor_cycle,"LIMIT",len(before["account_edges"])):
            out=self.tick(receipt)
            self.assertEqual(out["decision"],"reconciled")
            self.assertTrue(out["capacity_review_required"])
            raw=self.path.read_bytes()
            self.assertEqual(self.tick(receipt)["decision"],"receipt_already_recorded")
            self.assertEqual(self.path.read_bytes(),raw)
        self.assertEqual(self.tick()["decision"],"hold")

    def test_capacity_marker_is_strict_and_schema_two_only(self):
        for version,value in ((1,True),(2,False),(2,1)):
            doc=supervisor_cycle._empty(version)
            doc["capacity_review_required"]=value
            with self.assertRaises(supervisor.SupervisorError):
                supervisor_cycle.validate(doc)

    def test_renamed_held_agent_blocks_new_account_alias(self):
        first=self.tick()["intent"]
        self.tick(self.receipt(first,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        self.s["providers"][0]["quota_group"]="renamed"
        self.s["providers"][1]["quota_group"]="renamed"
        self.assertEqual(self.tick()["intent"]["coordinator"],"codex")

    def test_rejection_cannot_settle_after_account_identity_changes(self):
        first=self.tick()["intent"]
        raw=self.path.read_bytes()
        self.s["providers"][0]["quota_group"]="different"
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(self.receipt(first,"rejected_no_effect",no_effect_confirmed=True,reason="quota_exhausted"))
        self.assertEqual(self.path.read_bytes(),raw)

    def test_changed_contract_receipt_and_version_switch_preserve_bytes(self):
        row=self.tick()["intent"]
        raw=self.path.read_bytes()
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(self.receipt(row,"accepted",dispatch_id="fixture-dispatch",contract_sha256="f"*64))
        self.assertEqual(self.path.read_bytes(),raw)
        self.s["schema"]=1
        with self.assertRaises(supervisor.SupervisorError):
            self.tick()
        self.assertEqual(self.path.read_bytes(),raw)

    def test_backup_continuity_retains_exact_package_identity(self):
        from granada_engine import runtime_journals, state_recovery
        row=self.accept()
        before=json.loads(self.path.read_bytes())
        receipt=self.settle(row)
        self.tick(receipt)
        after=json.loads(self.path.read_bytes())
        old={runtime_journals.SUPERVISOR:before}
        new={runtime_journals.SUPERVISOR:after}
        runtime_journals.guard_continuity(old,new,lambda value:value)
        altered=copy.deepcopy(after)
        altered["last"]["contract_sha256"]="e"*64
        altered["history"][-1]["contract_sha256"]="e"*64
        with self.assertRaises(state_recovery.RecoveryError):
            runtime_journals.guard_continuity(old,{runtime_journals.SUPERVISOR:altered},lambda value:value)
        legacy=supervisor_cycle._empty()
        with self.assertRaises(state_recovery.RecoveryError):
            runtime_journals.guard_continuity(old,{runtime_journals.SUPERVISOR:legacy},lambda value:value)

    def test_settlement_requires_exact_git_qa_and_branch(self):
        row=self.accept()
        receipt=self.settle(row)
        raw=self.path.read_bytes()
        original=copy.deepcopy(self.s["settlement_evidence"])
        for changes in ({"qa_verified":False},{"branch":"granada/other"},{"contract_sha256":"e"*64},
                        {"candidate_sha":"e"*40}):
            self.s["settlement_evidence"]={**original,**changes}
            with self.assertRaises(supervisor.SupervisorError):
                self.tick(receipt)
            self.assertEqual(self.path.read_bytes(),raw)
        self.s["settlement_evidence"]=original
        self.assertEqual(self.tick(receipt)["decision"],"reconciled")


if __name__ == "__main__":
    unittest.main()
