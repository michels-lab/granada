"""End-to-end durable supervisor-cycle fixtures; zero provider calls."""
import copy
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from granada_engine import cli, supervisor, supervisor_cycle as cycle, store

NOW = datetime(2026, 12, 8, 19, tzinfo=timezone.utc)


class CycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "cycle.json"
        self.snapshot = cycle.fixture(NOW)

    def tick(self, receipt=None):
        result = cycle.tick(self.path, self.snapshot, receipt=receipt, now=NOW)
        self.assertFalse(result["dispatch_allowed"])
        return result

    def receipt(self, row, **fields):
        return {**row, "source": "verified_fixture", "observed_at": NOW.isoformat(), **fields}

    def test_same_byte_journal_replacement_during_receipt_cannot_settle(self):
        from unittest.mock import patch
        row = self.tick()["intent"]
        raw = self.path.read_bytes()
        original = cycle._receipt
        def replace(*args, **kwargs):
            result = original(*args, **kwargs)
            other = self.path.with_suffix(".replacement")
            other.write_bytes(raw)
            other.replace(self.path)
            return result
        with patch.object(cycle, "_receipt", side_effect=replace):
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                self.tick(self.receipt(row, status="rejected_no_effect",
                    no_effect_confirmed=True, reason="quota_exhausted"))
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(self.tick()["decision"], "hold")

    def test_same_byte_journal_replacement_during_hold_does_not_report_stale_intent(self):
        from unittest.mock import patch
        self.tick()
        raw = self.path.read_bytes()
        original = cycle._observe_quota
        def replace(*args, **kwargs):
            result = original(*args, **kwargs)
            other = self.path.with_suffix(".replacement")
            other.write_bytes(raw)
            other.replace(self.path)
            return result
        with patch.object(cycle, "_observe_quota", side_effect=replace):
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                self.tick()
        self.assertEqual(self.path.read_bytes(), raw)

    def test_shared_store_retained_preimage_rejects_equal_byte_replacement(self):
        self.tick()
        retained = store.retain_state(self.path, 2_000_000)
        other = self.path.with_suffix(".replacement")
        other.write_bytes(retained[0])
        other.replace(self.path)
        with self.assertRaisesRegex(ValueError, "preimage changed"):
            store.save_json(self.path, {"new":True}, expected_retained=retained)
        self.assertEqual(self.path.read_bytes(), retained[0])

    def test_quota_fallback_persists_even_if_health_says_ready(self):
        row = self.tick()["intent"]
        self.assertEqual(row["coordinator"], "grok")
        self.tick(self.receipt(row, status="rejected_no_effect", no_effect_confirmed=True,
                               reason="quota_exhausted"))
        self.snapshot["providers"][0]["quota_group"] = "renamed"
        self.assertEqual(self.tick()["intent"]["coordinator"], "antigravity")
        self.assertEqual(self.tick()["decision"], "hold")

    def test_shared_group_withheld(self):
        self.snapshot["providers"][1]["quota_group"] = "grok"
        row = self.tick()["intent"]
        self.tick(self.receipt(row, status="rejected_no_effect", no_effect_confirmed=True,
                               reason="billing_required"))
        self.assertEqual(self.tick()["intent"]["coordinator"], "codex")

    def test_ambiguous_rejection_cannot_clear(self):
        row = self.tick()["intent"]
        before = self.path.read_bytes()
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(self.receipt(row, status="rejected_no_effect", reason="quota_exhausted"))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.tick()["decision"], "hold")

    def test_receipt_wrong_repository_or_revision(self):
        row = self.tick()["intent"]
        for field, value in (("repository", "other/repo"), ("master_sha", "b"*40)):
            with self.assertRaises(supervisor.SupervisorError):
                self.tick(self.receipt(row, status="accepted", dispatch_id="d1", **{field: value}))
        self.assertEqual(self.tick()["decision"], "hold")

    def test_stale_receipt_holds(self):
        row = self.tick()["intent"]
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(self.receipt(row, status="accepted", dispatch_id="d1",
                                   observed_at="2026-12-08T18:00:00Z"))
        self.assertEqual(self.tick()["decision"], "hold")

    def test_settlement_requires_handoff_and_continues_next_task(self):
        row = self.tick()["intent"]
        accepted = self.receipt(row, status="accepted", dispatch_id="d1")
        self.tick(accepted)
        self.assertEqual(self.tick()["decision"], "hold")
        self.snapshot["master"]["sha"] = "b"*40
        settlement = {**accepted, "status": "settled_no_live_worker", "exit_confirmed": True,
                      "master_reconciled": True, "settled_master_sha": "b"*40}
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(settlement)
        settlement["settled_handoff_id"]=cycle.fixture_handoff(self.snapshot,row,NOW)
        self.snapshot["master"]["claims"]["claims"][row["task_id"]] = {
            "task_id": row["task_id"], "repository": row["repository"], "owner": "fixture"}
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(settlement)
        self.snapshot["master"]["claims"]["claims"].clear()
        self.snapshot["workers"]=[cycle.fixture_worker(row,"d1",NOW)]
        self.tick(settlement)
        self.assertNotEqual(self.tick()["intent"]["task_id"], row["task_id"])

    def test_settlement_never_clears_live_partial_or_missing_worker(self):
        row = self.tick()["intent"]
        accepted = self.receipt(row, status="accepted", dispatch_id="d1")
        self.tick(accepted)
        self.snapshot["master"]["sha"] = "b"*40
        handoff=cycle.fixture_handoff(self.snapshot,row,NOW)
        settled = {**accepted, "status": "settled_no_live_worker", "exit_confirmed": True,
                   "master_reconciled": True, "settled_master_sha": "b"*40,"settled_handoff_id":handoff}
        before = self.path.read_bytes()
        for state in ("running", "waiting", "unknown", "lost", "stopped"):
            self.snapshot["workers"] = [{"dispatch_id": "d1", "runtime_id": row["runtime_id"],
                "state": state, "exit_confirmed": False, "observed_at": NOW.isoformat()}]
            with self.assertRaises(supervisor.SupervisorError):
                self.tick(settled)
            self.assertEqual(self.path.read_bytes(), before)
        self.snapshot["workers"] = []
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(settled)
        worker=cycle.fixture_worker(row,"d1",NOW)
        self.snapshot["workers"] = [worker, copy.deepcopy(worker)]
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(settled)
        self.snapshot["workers"] = [worker]
        self.snapshot["scope_complete"] = False
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(settled)
        self.assertEqual(self.path.read_bytes(), before)
        self.snapshot["scope_complete"] = True
        self.assertEqual(self.tick(settled)["decision"], "reconciled")

    def test_settlement_requires_unique_archived_closure_and_worker_scope(self):
        row=self.tick()["intent"]
        accepted=self.receipt(row,status="accepted",dispatch_id="d1")
        self.tick(accepted)
        self.snapshot["master"]["sha"]="b"*40
        handoff=cycle.fixture_handoff(self.snapshot,row,NOW)
        self.snapshot["workers"]=[cycle.fixture_worker(row,"d1",NOW)]
        receipt={**accepted,"status":"settled_no_live_worker","exit_confirmed":True,
                 "master_reconciled":True,"settled_master_sha":"b"*40,"settled_handoff_id":handoff}
        good=copy.deepcopy(self.snapshot)
        before=self.path.read_bytes()
        for mutate in (
            lambda s:s["workers"][0].update(task_id="different"),
            lambda s:s["workers"][0].update(request_id="different"),
            lambda s:s["master"]["claims"]["history"].clear(),
            lambda s:s["master"]["claims"]["history"][0].update(branch="different"),
            lambda s:s["master"]["handoffs"]["history"].append(copy.deepcopy(s["master"]["handoffs"]["history"][0])),
            lambda s:s["master"]["handoffs"]["latest"][row["task_id"]].update(created_at="2026-12-08T18:59:59+00:00")):
            self.snapshot=copy.deepcopy(good)
            mutate(self.snapshot)
            with self.assertRaises(supervisor.SupervisorError):
                self.tick(receipt)
            self.assertEqual(self.path.read_bytes(),before)
        self.snapshot=good
        self.assertEqual(self.tick(receipt)["decision"],"reconciled")

    def test_receipt_before_intent_or_after_snapshot_preserves_request(self):
        row = self.tick()["intent"]
        before = self.path.read_bytes()
        # Both old and future relative to the census can fall inside the
        # ordinary freshness window; chronology must still reject them.
        for observed in ((NOW-timedelta(seconds=1)).isoformat(),
                         (NOW+timedelta(seconds=1)).isoformat()):
            with self.assertRaises(supervisor.SupervisorError):
                self.tick(self.receipt(row, status="accepted", dispatch_id="d1",
                                       observed_at=observed))
            self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.tick()["decision"], "hold")

    def test_rejection_on_partial_scope_never_triggers_backup(self):
        row = self.tick()["intent"]
        self.snapshot["scope_complete"] = False
        before = self.path.read_bytes()
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(self.receipt(row, status="rejected_no_effect",
                                   no_effect_confirmed=True, reason="quota_exhausted"))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.tick()["decision"], "hold")

    def test_generic_definite_rejection_advances_independent_task(self):
        row = self.tick()["intent"]
        self.tick(self.receipt(row, status="rejected_no_effect", no_effect_confirmed=True,
                               reason="rejected"))
        self.assertNotEqual(self.tick()["intent"]["task_id"], row["task_id"])

    def test_concurrent_proposal_only_one(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.tick(), range(2)))
        self.assertCountEqual([r["decision"] for r in results], ["proposal_recorded", "hold"])

    def test_live_manual_and_unpaid_gate(self):
        self.snapshot["manual_sessions"] = [{"session_id": "fixture-manual",
            "runtime_id": "fixture-runtime", "state": "running", "observed_at": NOW.isoformat()}]
        self.assertEqual(self.tick()["decision"], "preserve")
        self.snapshot["manual_sessions"] = []
        for provider in self.snapshot["providers"]:
            provider["no_extra_cost"] = False
        self.assertEqual(self.tick()["decision"], "wait")

    def test_no_mutation_of_input_and_legacy_journal_refused(self):
        before = copy.deepcopy(self.snapshot)
        self.tick()
        self.assertEqual(self.snapshot, before)
        store.save_json(self.path, {"version": 1, "pending": None, "last": None})
        with self.assertRaises(supervisor.SupervisorError):
            self.tick()

    def test_non_fixture_input_refused(self):
        self.snapshot.pop("source")
        with self.assertRaises(supervisor.SupervisorError):
            self.tick()
        self.assertFalse(self.path.exists())

    def test_group_alias_rename_cannot_escape_durable_hold(self):
        self.snapshot["providers"][1]["quota_group"]="grok"
        row=self.tick()["intent"]
        self.tick(self.receipt(row,status="rejected_no_effect",no_effect_confirmed=True,
                               reason="quota_exhausted"))
        self.snapshot["providers"][1]["quota_group"]="renamed"
        self.assertEqual(self.tick()["intent"]["coordinator"],"codex")

    def test_ambiguous_quota_inventory_preserves_pending_bytes(self):
        row=self.tick()["intent"]
        before=self.path.read_bytes()
        self.snapshot["providers"].append(copy.deepcopy(self.snapshot["providers"][0]))
        with self.assertRaises(supervisor.SupervisorError):
            self.tick(self.receipt(row,status="rejected_no_effect",no_effect_confirmed=True,
                                   reason="quota_exhausted"))
        self.assertEqual(self.path.read_bytes(),before)

    def test_corrupt_durable_pending_and_duplicate_json_preserved(self):
        self.tick()
        good=json.loads(self.path.read_bytes())
        for raw in (b'{"version":1,"version":1}',b'null',b'{"version":NaN}',
                    json.dumps({**good,"pending":{}}).encode()):
            self.path.write_bytes(raw)
            with self.assertRaises(supervisor.SupervisorError):
                self.tick()
            self.assertEqual(self.path.read_bytes(),raw)

    def test_corrupt_settlement_history_preserves_bytes(self):
        row=self.tick()["intent"]
        self.tick(self.receipt(row,status="rejected_no_effect",no_effect_confirmed=True,
                               reason="rejected"))
        good=json.loads(self.path.read_bytes())
        for bad in ({**good,"history":[]},{**good,"history":good["history"]*2},
                    {**good,"quota_holds":[{"agent":"grok","group":"grok","reason":"ready"}]}):
            self.path.write_text(json.dumps(bad),encoding="utf-8")
            before=self.path.read_bytes()
            with self.assertRaises(supervisor.SupervisorError):
                self.tick()
            self.assertEqual(self.path.read_bytes(),before)

    def test_clock_rollback_after_settlement_holds(self):
        row=self.tick()["intent"]
        self.tick(self.receipt(row,status="rejected_no_effect",no_effect_confirmed=True,
                               reason="rejected"))
        before=self.path.read_bytes()
        with self.assertRaises(supervisor.SupervisorError):
            cycle.tick(self.path,self.snapshot,now=NOW-timedelta(seconds=1))
        self.assertEqual(self.path.read_bytes(),before)

    def test_readonly_review_distinguishes_accepted_and_corrupt(self):
        row=self.tick()["intent"]
        self.assertEqual(cycle.inspect_file(self.path)["state"],"fixture_pending")
        self.tick(self.receipt(row,status="accepted",dispatch_id="private-dispatch"))
        before=self.path.read_bytes()
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["supervisor-cycle-review","--journal",str(self.path)]),2)
        report=json.loads(out.getvalue())
        self.assertEqual(report["state"],"fixture_accepted")
        self.assertFalse(report["exit_confirmed"])
        self.assertNotIn("private-dispatch",out.getvalue())
        self.assertNotIn(row["request_id"],out.getvalue())
        self.assertEqual(self.path.read_bytes(),before)
        self.path.write_text('{"pending":null,"pending":null}',encoding="utf-8")
        self.assertEqual(cycle.inspect_file(self.path)["state"],"invalid")

    def test_actual_subprocess_restart_preserves_intent(self):
        import subprocess
        import sys
        tools=Path(__file__).resolve().parent
        code = (
            "import os,sys; from pathlib import Path; "
            "from datetime import datetime; from granada_engine import supervisor_cycle as c; "
            "now=datetime.fromisoformat(sys.argv[2]); "
            "r=c.tick(Path(sys.argv[1]),c.fixture(now),now=now); "
            "assert r['decision']=='proposal_recorded'; os._exit(23)"
        )
        proc=subprocess.run([sys.executable,"-B","-c",code,str(self.path),NOW.isoformat()],
                            cwd=tools,capture_output=True,timeout=30)
        self.assertEqual(proc.returncode,23,proc.stderr)
        before=self.path.read_bytes()
        self.assertEqual(self.tick()["decision"],"hold")
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(cycle.inspect_file(self.path)["state"],"fixture_pending")

    def test_missing_review_does_not_create_journal(self):
        self.assertEqual(cycle.inspect_file(self.path)["state"],"not_observed")
        self.assertFalse(self.path.exists())

    def test_cli_complete_rehearsal(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["supervisor-rehearsal"]), 0)
        result = json.loads(out.getvalue())
        self.assertEqual(result["evidence"], "synthetic_only")
        self.assertFalse(result["dispatch_allowed"])
        self.assertEqual([e.get("agent") for e in result["events"]],
                         ["grok", "antigravity", None, "antigravity"])
        self.assertTrue(result["events"][-1]["different_task"])


if __name__ == "__main__":
    unittest.main()
