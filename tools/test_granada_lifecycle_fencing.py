"""P0 lifecycle integration: disposable worktrees and real stub processes."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from granada_engine import engine as module, queue, sessions, store
from granada_engine.util import iso
from test_granada_engine import Fixture, StubAdapter, STUB_SUCCESS, VERIFY_EXISTS, spec, make_item


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.root = self.fixture.root
        self.cfg = self.fixture.configure([spec("codex")])
        self.engine = module.Engine(self.root, self.cfg, adapters=[
            StubAdapter(self.cfg["providers"][0], self.root, self.cfg, STUB_SUCCESS)])
        self.doc = queue.load(self.root, self.cfg)

    def seed(self, **fields):
        # Task scope is selected before its first durable publication.
        self.item = make_item("block-1", **{"verify_command":VERIFY_EXISTS, **fields})
        queue.add(self.doc, self.item)
        queue.save(self.root, self.cfg, self.doc)

    def row(self, **fields):
        return {"id": "orphan", "task_id": "block-1", "state": "running",
                "engine_pid": 4000000001, "pid": 4000000002,
                "provider": "codex", "repository": self.item["repository"],
                "started_at": iso(), **fields}

    def running(self, **fields):
        self.item.update(state="running", session_id="orphan", attempts=1, **fields)
        queue.save(self.root, self.cfg, self.doc)

    def current(self):
        return queue.get(queue.load(self.root, self.cfg), "block-1")

    def test_launch_intent_persisted_before_process(self):
        self.seed()
        original = module.quiet_process.Popen
        seen = []
        def inspect(*args, **kwargs):
            current = self.current()
            row = sessions.find(self.root, self.cfg, current["session_id"])
            seen.append((current["state"], current["attempts"], row["launch_phase"],
                         row["spawn_attempt"]["scope"]))
            return original(*args, **kwargs)
        with patch.object(module.quiet_process, "Popen", side_effect=inspect):
            self.engine.tick()
        self.assertEqual(seen,[("running",1,"launch_intent","owned_fixture_popen")])
        self.engine._suspend_running("test cleanup")

    def test_pre_run_queue_owner_change_prevents_process_creation(self):
        self.seed()
        def change(*args):
            doc=queue.load(self.root,self.cfg)
            queue.get(doc,"block-1")["session_id"]="foreign"
            queue.save(self.root,self.cfg,doc)
            return None
        with patch.object(self.engine.adapters[0],"pre_run",side_effect=change), \
             patch.object(module.quiet_process,"Popen") as launch:
            with self.assertRaisesRegex(module.EngineError,"output custody"):
                self.engine.tick()
            launch.assert_not_called()
        self.assertEqual(self.current()["session_id"],"foreign")
        row=sessions.load_all(self.root,self.cfg)[0]
        self.assertEqual(row["launch_phase"],"launch_intent")
        self.assertTrue(sessions.capacity_reserved(row))

    def test_changed_launch_journal_prevents_process_creation(self):
        self.seed()
        real=sessions.record_output_identity
        def changed(*args,**kwargs):
            row=real(*args,**kwargs)
            sessions.update(self.root,self.cfg,row["id"],detail="foreign edit")
            return row
        with patch.object(sessions,"record_output_identity",side_effect=changed), \
             patch.object(module.quiet_process,"Popen") as launch:
            with self.assertRaisesRegex(module.EngineError,"output custody"):
                self.engine.tick()
            launch.assert_not_called()
        self.assertEqual(sessions.load_all(self.root,self.cfg)[0]["detail"],"foreign edit")
        self.assertEqual(self.current()["attempts"],1)

    def test_changed_queue_during_worktree_preparation_creates_no_intent(self):
        self.seed()
        real=self.engine._prepare_worktree
        def competing(*args,**kwargs):
            prepared=real(*args,**kwargs)
            doc=queue.load(self.root,self.cfg)
            item=queue.get(doc,"block-1")
            item.update(state="running",session_id="other-writer",attempts=1)
            queue.save(self.root,self.cfg,doc)
            return prepared
        with patch.object(self.engine,"_prepare_worktree",side_effect=competing), \
             patch.object(sessions,"reserve_launch",wraps=sessions.reserve_launch) as reserve, \
             patch.object(module.quiet_process,"Popen") as launch:
            with self.assertRaisesRegex(ValueError,"stale queue snapshot"):
                self.engine.tick()
            reserve.assert_not_called()
            launch.assert_not_called()
        self.assertEqual(sessions.load_all(self.root,self.cfg),[])
        self.assertEqual(self.current()["session_id"],"other-writer")

    def test_capacity_rechecked_at_durable_launch_reservation(self):
        self.seed()
        self.cfg["engine"]["max_developers"]=1
        real=self.engine._prepare_worktree
        def competing(*args,**kwargs):
            prepared=real(*args,**kwargs)
            sessions.save(self.root,self.cfg,{"id":"independent-owner","task_id":"other",
                "repository":"lab/other","state":"running","provider":"codex",
                "engine_pid":os.getpid(),"pid":None,"launch_phase":"launch_intent",
                "local":False,"ram_mb":0})
            return prepared
        with patch.object(self.engine,"_prepare_worktree",side_effect=competing), \
             patch.object(module.quiet_process,"Popen") as launch:
            report=self.engine.tick()
            launch.assert_not_called()
        self.assertEqual(report["dispatched"],0)
        self.assertIn("developer slots 1/1",self.current()["last_reason"])
        self.assertEqual(self.current()["state"],"pending")
        self.assertEqual(self.current()["attempts"],0)
        self.assertEqual([row["id"] for row in sessions.load_all(self.root,self.cfg)],
                         ["independent-owner"])

    def test_launch_allows_independent_concurrent_append(self):
        self.seed()
        def append(*args):
            queue.append_items(self.root,self.cfg,[make_item("independent",repository="lab/other")])
            return None
        with patch.object(self.engine.adapters[0],"pre_run",side_effect=append):
            self.engine.tick()
        row=sessions.load_all(self.root,self.cfg)[0]
        self.engine._procs[row["id"]].wait(timeout=15)
        self.assertEqual(self.engine.poll(),1)
        self.assertEqual(self.current()["state"],"done")
        self.assertEqual(queue.get(queue.load(self.root,self.cfg),"independent")["state"],"pending")

    def test_timeout_uses_monotonic_age_despite_wall_clock_rollback(self):
        from datetime import timedelta
        from test_granada_engine import STUB_SLOW
        self.seed()
        self.engine.adapters=[StubAdapter(self.cfg["providers"][0],self.root,self.cfg,STUB_SLOW)]
        self.engine.monotonic=lambda:100.0
        self.engine.tick()
        row=sessions.load_all(self.root,self.cfg)[0]
        proc=self.engine._procs[row["id"]]
        self.addCleanup(lambda:proc.wait(timeout=15))
        self.engine.clock=lambda:module.utc_now()-timedelta(days=1)
        self.engine.monotonic=lambda:101.0
        self.assertEqual(self.engine.poll(),0)
        self.engine.monotonic=lambda:10000.0
        self.assertEqual(self.engine.poll(),1)
        self.assertIsNotNone(proc.poll())
        retained=sessions.find(self.root,self.cfg,row["id"])
        self.assertEqual(retained["state"],"interrupted")
        self.assertTrue(sessions.capacity_reserved(retained))
        self.assertEqual(self.current()["state"],"blocked")
        self.assertNotIn(row["id"],self.engine._launch_ticks)

    def test_pause_of_owned_child_keeps_descendant_capacity_and_blocks_retry(self):
        self.seed()
        self.engine.tick()
        row = sessions.load_all(self.root, self.cfg)[0]
        proc = self.engine._procs[row["id"]]
        proc.wait(timeout=15)
        self.assertEqual(self.engine._suspend_running("operator pause"), [row["id"]])
        retained = sessions.find(self.root, self.cfg, row["id"])
        self.assertEqual(retained["state"], "interrupted")
        self.assertFalse(retained["recovery_pending"])
        self.assertTrue(retained["capacity_hold"])
        self.assertFalse(retained["child_exit"]["descendants_confirmed"])
        self.assertEqual(self.current()["state"], "blocked")
        self.assertEqual(self.current()["attempts"], 1)
        self.assertEqual(self.engine.recover_interrupted(), [])

    def test_finalization_reports_durable_interruption_not_old_running_count(self):
        self.seed()
        self.engine.tick()
        row=sessions.load_all(self.root,self.cfg)[0]
        self.engine._procs[row["id"]].wait(timeout=15)
        result=self.engine.finalize()
        self.assertEqual(result["interrupted"],[row["id"]])
        self.assertEqual(result["queue"],queue.counts(queue.load(self.root,self.cfg)))
        self.assertEqual(result["queue"]["running"],0)
        self.assertEqual(result["queue"]["blocked"],1)
        self.assertTrue(sessions.capacity_reserved(
            sessions.find(self.root,self.cfg,row["id"])))

    def test_pause_rejects_mismatched_owned_handle_before_termination(self):
        self.seed()
        self.running()
        sessions.save(self.root, self.cfg, self.row(pid=123, engine_pid=os.getpid(),
                      launch_phase="spawned"))
        wrong = Mock(pid=456)
        self.engine._procs["orphan"] = wrong
        self.assertEqual(self.engine._suspend_running("pause"), [])
        wrong.poll.assert_not_called()
        wrong.terminate.assert_not_called()
        wrong.kill.assert_not_called()
        self.assertIs(self.engine._procs["orphan"], wrong)
        self.assertEqual(sessions.find(self.root, self.cfg, "orphan")["state"], "running")
        self.assertEqual(self.current()["state"], "blocked")

    def test_incident_abort_does_not_signal_or_discard_mismatched_handle(self):
        self.seed()
        self.running()
        sessions.save(self.root,self.cfg,self.row(pid=os.getpid(),engine_pid=os.getpid(),
                                                 launch_phase="spawned"))
        wrong=Mock(pid=os.getpid()+1)
        self.engine._procs["orphan"]=wrong
        with patch.object(self.engine,"recover_interrupted",return_value=[]), \
             patch.object(self.engine,"tick",side_effect=module.EngineError("original failure")):
            with self.assertRaisesRegex(module.EngineError,"original failure"):
                self.engine.run(max_ticks=1)
        wrong.poll.assert_not_called()
        wrong.terminate.assert_not_called()
        wrong.kill.assert_not_called()
        self.assertIs(self.engine._procs["orphan"],wrong)
        self.assertTrue(sessions.capacity_reserved(sessions.find(self.root,self.cfg,"orphan")))

    def test_uncertain_exit_preserves_conflicting_same_session_scope(self):
        self.seed()
        self.engine.tick()
        row=sessions.load_all(self.root,self.cfg)[0]
        proc=self.engine._procs[row["id"]]
        proc.wait(timeout=15)
        doc=queue.load(self.root,self.cfg)
        queue.get(doc,"block-1")["model"]="foreign-model"
        queue.save(self.root,self.cfg,doc)
        before=queue.path(self.root,self.cfg).read_bytes()
        with patch.object(proc,"terminate") as terminate,patch.object(proc,"kill") as kill:
            self.assertEqual(self.engine._suspend_running("stop"),[])
            terminate.assert_not_called()
            kill.assert_not_called()
        self.assertEqual(queue.path(self.root,self.cfg).read_bytes(),before)
        self.assertIs(self.engine._procs[row["id"]],proc)
        self.assertTrue(sessions.capacity_reserved(sessions.find(self.root,self.cfg,row["id"])))

    def test_uncertain_exit_cannot_overwrite_changed_session_preimage(self):
        self.seed()
        self.running()
        row=self.row(pid=None)
        sessions.save(self.root,self.cfg,row)
        sessions.update(self.root,self.cfg,row["id"],detail="new evidence")
        before=queue.path(self.root,self.cfg).read_bytes()
        with self.assertRaisesRegex(ValueError,"preimage changed"):
            self.engine._finish_without_exit_code(row,queue.load(self.root,self.cfg))
        self.assertEqual(queue.path(self.root,self.cfg).read_bytes(),before)
        self.assertEqual(sessions.find(self.root,self.cfg,row["id"])["detail"],"new evidence")

    def test_stop_does_not_signal_when_queue_owner_changed(self):
        self.seed()
        self.engine.tick()
        row=sessions.load_all(self.root,self.cfg)[0]
        proc=self.engine._procs[row["id"]]
        proc.wait(timeout=15)
        doc=queue.load(self.root,self.cfg)
        queue.get(doc,"block-1")["session_id"]="foreign"
        queue.save(self.root,self.cfg,doc)
        with patch.object(proc,"terminate") as terminate,patch.object(proc,"kill") as kill:
            self.assertEqual(self.engine._suspend_running("stop"),[])
            terminate.assert_not_called()
            kill.assert_not_called()
        self.assertIs(self.engine._procs[row["id"]],proc)
        self.assertEqual(self.current()["session_id"],"foreign")

    def test_spawn_journal_failure_preserves_handle_and_intent(self):
        self.seed()
        with patch.object(sessions,"record_spawn",side_effect=ValueError("spawn journal conflict")):
            with self.assertRaisesRegex(ValueError,"spawn journal conflict"):
                self.engine.run(max_ticks=1)
        row=sessions.load_all(self.root,self.cfg)[0]
        proc=self.engine._procs[row["id"]]
        proc.wait(timeout=15)
        self.assertEqual(row["launch_phase"],"launch_intent")
        self.assertIsNone(row["pid"])
        self.assertEqual(row["spawn_attempt"]["scope"],"owned_fixture_popen")
        self.assertTrue(sessions.capacity_reserved(row))
        self.assertEqual(self.current()["state"],"blocked")

    def test_launch_intent_without_repository_is_rejected_before_publication(self):
        self.seed()
        with self.assertRaisesRegex(ValueError,"unverified task repository scope"):
            sessions.save(self.root,self.cfg,self.row(pid=None,launch_phase="launch_intent",repository=None))
        self.assertEqual(sessions.load_all(self.root,self.cfg),[])
        self.assertEqual(self.current()["state"],"pending")

    def test_restart_between_spawn_and_pid_journal_blocks(self):
        self.seed()
        self.running()
        sessions.save(self.root, self.cfg, self.row(pid=None, launch_phase="launch_intent"))
        self.engine.recover_interrupted()
        self.assertEqual(self.current()["state"], "blocked")
        self.assertEqual(self.current()["attempts"], 1)
        self.assertFalse(sessions.find(self.root, self.cfg, "orphan")["recovery_pending"])

    def test_crash_after_journal_before_queue_save_resumes(self):
        self.seed()
        self.running()
        sessions.save(self.root, self.cfg, self.row(state="interrupted",
                      launch_phase="spawned", recovery_pending=True))
        real = queue.save
        with patch.object(queue, "save", side_effect=OSError("simulated crash")):
            with self.assertRaises(OSError):
                self.engine.recover_interrupted()
        self.assertTrue(sessions.find(self.root, self.cfg, "orphan")["recovery_pending"])
        self.assertEqual(self.current()["state"], "running")
        self.assertEqual(len(self.engine.recover_interrupted()), 1)
        self.assertEqual(self.current()["state"], "blocked")
        self.assertEqual(self.engine.recover_interrupted(), [])

    def test_historical_live_pid_never_killed_or_released(self):
        self.seed()
        self.running()
        sessions.save(self.root, self.cfg, self.row(pid=os.getpid()))
        with patch.object(sessions, "_terminate") as kill, patch.object(self.engine, "reservation") as reservation:
            with self.assertRaisesRegex(RuntimeError, "historical worker PID"):
                self.engine.recover_interrupted()
            self.engine._suspend_running("stop")
            kill.assert_not_called()
            reservation.release.assert_not_called()
        self.assertEqual(sessions.find(self.root, self.cfg, "orphan")["state"], "running")
        self.assertEqual(self.current()["state"], "blocked")

    def test_unowned_process_logs_cannot_prove_success(self):
        self.seed()
        self.running()
        sessions.save(self.root, self.cfg, self.row(pid=None))
        with patch.object(self.engine, "_verify") as verify:
            with self.assertRaisesRegex(module.EngineError, "unowned worker"):
                self.engine.poll()
            verify.assert_not_called()
        self.assertEqual(self.current()["state"], "blocked")

    def test_spawned_completion_rejects_synthetic_output(self):
        self.seed()
        self.engine.tick()
        row=sessions.load_all(self.root,self.cfg)[0]
        proc=self.engine._procs[row["id"]]
        rc=proc.wait(timeout=15)
        row=sessions.record_child_exit(self.root,self.cfg,row,proc,rc)
        doc=queue.load(self.root,self.cfg)
        with patch.object(self.engine,"_verify") as verify:
            with self.assertRaisesRegex(module.EngineError,"cannot substitute"):
                self.engine._finish(row,doc,returncode=rc,timed_out=False,
                    result=module.providers_module.RunResult(row["provider"],row["model"],rc,stdout="fake"))
            verify.assert_not_called()
        self.assertEqual(sessions.find(self.root,self.cfg,row["id"]),row)
        self.assertEqual(self.current()["state"],"running")
        self.assertEqual(self.engine.poll(),1)
        terminal=sessions.find(self.root,self.cfg,row["id"])
        self.assertEqual(terminal["state"],"finished")
        import hashlib
        for key,path in sessions.output_paths(self.root,self.cfg,row["id"]).items():
            data=path.read_bytes()
            self.assertEqual(terminal["output_receipt"][key],
                             {"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest()})
        with self.assertRaisesRegex(ValueError,"owned child exit"):
            sessions.update(self.root,self.cfg,row["id"],output_receipt={})

    def test_crash_after_outcome_effect_does_not_replay_verification(self):
        self.seed()
        self.engine.tick()
        row=sessions.load_all(self.root,self.cfg)[0]
        proc=self.engine._procs[row["id"]]
        proc.wait(timeout=15)
        actual=self.engine._apply_outcome
        def interrupted(*args):
            actual(*args)
            raise OSError("crash after outcome application")
        with patch.object(self.engine,"_apply_outcome",side_effect=interrupted) as apply, \
             patch.object(self.engine,"_verify",wraps=self.engine._verify) as verify:
            with self.assertRaisesRegex(OSError,"crash after outcome"):
                self.engine.poll()
            self.assertEqual(verify.call_count,1)
            retained=sessions.find(self.root,self.cfg,row["id"])
            self.assertEqual(retained["outcome_intent"]["classification"],"ok")
            self.assertIs(self.engine._procs[row["id"]],proc)
            with self.assertRaisesRegex(module.EngineError,"already attempted"):
                self.engine.poll()
            self.assertEqual(apply.call_count,1)
            self.assertEqual(verify.call_count,1)
        self.assertEqual(self.current()["state"],"running")
        self.assertEqual(sessions.find(self.root,self.cfg,row["id"]),retained)
        restarted=module.Engine(self.root,self.cfg,adapters=[])
        self.assertEqual(len(restarted.recover_interrupted()),1)
        self.assertEqual(self.current()["state"],"blocked")
        self.assertTrue(sessions.capacity_reserved(sessions.find(self.root,self.cfg,row["id"])))

    def test_same_file_output_change_after_receipt_preserves_recovery(self):
        self.seed()
        self.engine.tick()
        row=sessions.load_all(self.root,self.cfg)[0]
        proc=self.engine._procs[row["id"]]
        rc=proc.wait(timeout=15)
        row=sessions.record_child_exit(self.root,self.cfg,row,proc,rc)
        retained,_,_=sessions.record_provider_output(self.root,self.cfg,row)
        out=sessions.output_paths(self.root,self.cfg,row["id"])["stdout"]
        with out.open("ab") as stream:
            stream.write(b" changed after observation")
        with patch.object(self.engine,"_verify") as verify:
            with self.assertRaisesRegex(module.EngineError,"output custody"):
                self.engine.poll()
            verify.assert_not_called()
        self.assertEqual(sessions.find(self.root,self.cfg,row["id"]),retained)
        self.assertEqual(self.current()["state"],"running")

    def test_replaced_provider_output_cannot_reach_verifier_or_retry(self):
        self.seed()
        self.engine.tick()
        row=sessions.load_all(self.root,self.cfg)[0]
        self.engine._procs[row["id"]].wait(timeout=15)
        target=sessions.output_paths(self.root,self.cfg,row["id"])["stdout"]
        replacement=target.with_suffix(".replacement")
        replacement.write_bytes(target.read_bytes())
        os.replace(replacement,target)
        with patch.object(self.engine,"_verify") as verify, \
             patch.object(self.engine,"_apply_outcome") as apply:
            with self.assertRaisesRegex(module.EngineError,"output custody"):
                self.engine.poll()
            verify.assert_not_called()
            apply.assert_not_called()
        retained=sessions.find(self.root,self.cfg,row["id"])
        self.assertEqual(retained["state"],"running")
        self.assertIsNotNone(retained["child_exit"])
        self.assertEqual(self.current()["attempts"],1)
        self.assertEqual(self.current()["state"],"running")
        restarted=module.Engine(self.root,self.cfg,adapters=[])
        restarted.recover_interrupted()
        self.assertEqual(self.current()["state"],"blocked")
        self.assertTrue(sessions.capacity_reserved(sessions.find(self.root,self.cfg,row["id"])))

    def test_existing_provider_output_is_never_truncated(self):
        self.seed()
        ident="block-1-123456789"
        outputs=sessions.output_paths(self.root,self.cfg,ident)
        outputs["stderr"].parent.mkdir(parents=True,exist_ok=True)
        outputs["stderr"].write_bytes(b"retained evidence")
        with patch.object(module.time,"time_ns",return_value=123456789), \
             patch.object(module.quiet_process,"Popen") as launch:
            with self.assertRaisesRegex(module.EngineError,"output custody"):
                self.engine.tick()
            launch.assert_not_called()
        self.assertEqual(outputs["stderr"].read_bytes(),b"retained evidence")
        row=sessions.find(self.root,self.cfg,ident)
        self.assertEqual(row["launch_phase"],"launch_intent")
        self.assertNotIn("output_identity",row)
        self.assertEqual(self.current()["state"],"running")

    def test_no_verification_never_reports_done(self):
        self.seed(verify_command=None)
        self.engine.tick()
        proc = next(iter(self.engine._procs.values()))
        proc.wait(timeout=15)
        self.engine.poll()
        self.assertEqual(self.current()["state"], "blocked")
        self.assertEqual(sessions.load_all(self.root, self.cfg)[0]["outcome"], "review_required")
        self.assertEqual(self.engine.state["counters"]["completed"], 0)

    def test_failed_claim_close_blocks_even_verified_result(self):
        self.seed(tracked_task_id="tracked")
        self.running()
        session = self.row(claim_owner="granada-owner", tracked_task_id="tracked")
        sessions.save(self.root, self.cfg, session)
        with patch.object(self.engine, "_verify", return_value=("verified", "passed")), \
             patch.object(self.engine, "reservation") as reservation:
            reservation.complete.return_value = Mock(ok=False, returncode=1)
            self.engine._finish(session, self.doc, returncode=0, timed_out=False,
                                result=module.providers_module.RunResult("codex", "test", 0, stdout="ok"))
        self.assertEqual(self.current()["state"], "blocked")
        self.assertEqual(self.engine.state["counters"]["completed"], 0)

    def test_foreign_queue_session_not_overwritten(self):
        self.seed()
        self.running()
        self.item["session_id"] = "different"
        queue.save(self.root, self.cfg, self.doc)
        sessions.save(self.root, self.cfg, self.row(state="interrupted", recovery_pending=True))
        with self.assertRaisesRegex(module.EngineError, "conflicts"):
            self.engine.recover_interrupted()
        self.assertEqual(self.current()["session_id"], "different")

    def test_malformed_session_blocks_recovery_without_mutation(self):
        self.seed()
        self.running()
        path=sessions.sessions_dir(self.root,self.cfg)/"orphan.json"
        path.parent.mkdir(parents=True,exist_ok=True)
        raw=b'{"id":"different","task_id":"block-1","state":"running"}'
        path.write_bytes(raw)
        with self.assertRaises(ValueError):
            self.engine.recover_interrupted()
        self.assertEqual(path.read_bytes(),raw)
        self.assertEqual(self.current()["state"],"running")

    def test_duplicate_unresolved_task_sessions_block_inventory(self):
        self.seed()
        sessions.save(self.root,self.cfg,self.row(pid=None))
        second = {**self.row(pid=None), "id": "second"}
        with self.assertRaisesRegex(ValueError, "multiple unresolved"):
            sessions.save(self.root,self.cfg,second)
        self.assertFalse(sessions.path(self.root,self.cfg,"second").exists())
        # Legacy/external corruption must still be rejected on read.
        store.save_json(sessions.path(self.root,self.cfg,"second"),second)
        with self.assertRaisesRegex(ValueError,"multiple unresolved"):
            sessions.active(self.root,self.cfg)

    def test_prune_preserves_unresolved_or_tracked_sessions(self):
        self.seed()
        for ident,fields in (("pending",{"recovery_pending":True}),
                             ("tracked",{"tracked_task_id":"task"}),
                             ("closed",{})):
            sessions.save(self.root,self.cfg,{**self.row(),**fields,"id":ident,"task_id":ident,"state":"finished"})
        self.assertEqual(sessions.prune(self.root,self.cfg,keep=0),1)
        self.assertEqual({x["id"] for x in sessions.load_all(self.root,self.cfg)},{"pending","tracked"})

    def test_owned_child_exit_is_durable_before_verification(self):
        self.seed()
        self.engine.tick()
        proc=next(iter(self.engine._procs.values()))
        proc.wait(timeout=15)
        def fail(*args,**kwargs):
            row=sessions.load_all(self.root,self.cfg)[0]
            self.assertEqual(row["child_exit"]["returncode"],0)
            self.assertFalse(row["child_exit"]["descendants_confirmed"])
            raise KeyboardInterrupt
        with patch.object(self.engine,"_verify",side_effect=fail):
            with self.assertRaises(KeyboardInterrupt):
                self.engine.poll()
        row=sessions.load_all(self.root,self.cfg)[0]
        self.assertEqual(row["state"],"running")
        # Actual owned child exited, but no verification/claim settlement.
        self.engine.recover_interrupted()
        self.assertEqual(self.current()["state"],"blocked")
        self.assertEqual(sessions.find(self.root,self.cfg,row["id"])["child_exit"],row["child_exit"])

    def test_owned_handle_cannot_finish_foreign_queue_session(self):
        self.seed()
        self.engine.tick()
        proc=next(iter(self.engine._procs.values()))
        proc.wait(timeout=15)
        doc=queue.load(self.root,self.cfg)
        queue.get(doc,"block-1")["session_id"]="foreign"
        queue.save(self.root,self.cfg,doc)
        with patch.object(self.engine,"_verify") as verify:
            with self.assertRaisesRegex(module.EngineError,"identity conflict"):
                self.engine.poll()
            verify.assert_not_called()
        self.assertEqual(self.current()["session_id"],"foreign")
        self.assertEqual(len(self.engine._procs),1)

    def test_missing_queue_identity_preserves_recovery_marker(self):
        self.seed()
        sessions.save(self.root,self.cfg,self.row(task_id="missing",state="interrupted",recovery_pending=True))
        with self.assertRaisesRegex(module.EngineError,"conflicts"):
            self.engine.recover_interrupted()
        self.assertTrue(sessions.find(self.root,self.cfg,"orphan")["recovery_pending"])

    def test_bounded_frontier_preserves_progress_under_continuous_append(self):
        self.seed()
        for i in range(2,8):
            queue.add(self.doc,make_item(f"block-{i}",title=f"work {i}"))
        queue.save(self.root,self.cfg,self.doc)
        self.cfg["engine"]["max_dispatch_checks_per_tick"]=2
        self.engine.adapters=[]
        seen=[]
        real=self.engine.dispatch
        def dispatch(item,doc):
            seen.append(item["id"])
            return real(item,doc)
        with patch.object(self.engine,"dispatch",side_effect=dispatch), \
             patch.object(self.engine,"heartbeat",wraps=self.engine.heartbeat) as heart:
            for i in range(4):
                report=self.engine.tick()
                self.assertLessEqual(report["examined"],2)
                queue.append_items(self.root,self.cfg,[make_item(f"new-{i}",
                    title=f"higher priority {i}",priority="P0")])
            self.assertEqual(heart.call_count,4)
            self.assertEqual(set(seen),{f"block-{i}" for i in range(1,8)})
            self.assertEqual(len(seen),7)
            self.assertEqual(report["frontier_remaining"],0)
            self.engine.tick()
            self.assertTrue(any(x.startswith("new-") for x in seen))

    def test_stop_observed_inside_run_tick_prevents_launch(self):
        self.seed()
        real=self.engine.heartbeat
        def heartbeat():
            result=real()
            self.engine.request("stopped")
            return result
        with patch.object(self.engine,"heartbeat",side_effect=heartbeat), \
             patch.object(self.engine,"dispatch") as dispatch:
            result=self.engine.run(max_ticks=3)
            dispatch.assert_not_called()
        self.assertEqual(result["queue"]["pending"],1)
        self.assertEqual(self.current()["attempts"],0)
        self.assertEqual(self.engine.state["mode"],"stopped")

    def test_pause_received_in_tick_prevents_dispatch(self):
        self.seed()
        from granada_engine import control
        control.request_action(self.root,self.cfg,action="pause")
        with patch.object(self.engine,"dispatch") as dispatch:
            result=self.engine.tick()
            dispatch.assert_not_called()
        self.assertEqual(result["dispatched"],0)
        self.assertEqual(self.engine.state["mode"],"paused")


    def test_idle_with_full_unresolved_capacity_reports_review_not_drained(self):
        self.seed()
        self.cfg["engine"]["max_developers"]=1
        sessions.save(self.root,self.cfg,self.row(task_id="other-task",
            repository="other/repo",state="interrupted",launch_phase="spawned",
            capacity_hold=True,local=False,ram_mb=256))
        with patch.object(self.engine,"_record",wraps=self.engine._record) as record:
            result=self.engine.run(exit_when_idle=True,max_ticks=3)
        events=[call.args[0] for call in record.call_args_list]
        self.assertIn("queue.review_required",events)
        self.assertNotIn("queue.drained",events)
        self.assertEqual(result["work_status"]["state"],"review_required")
        self.assertEqual(result["work_status"]["reserved_slots"],1)
        self.assertEqual(self.current()["state"],"pending")
        self.assertEqual(self.current()["attempts"],0)

    def test_idle_distinguishes_done_from_blocked(self):
        self.seed()
        self.assertEqual(self.engine._work_status()["state"],"work_remaining")
        queue.touch(self.item,state="blocked",reason="review")
        queue.save(self.root,self.cfg,self.doc)
        self.assertEqual(self.engine._work_status()["state"],"review_required")
        # A separate disposable root with a genuinely empty queue is drained.
        with tempfile.TemporaryDirectory() as other:
            isolated={**self.cfg,"state_dir":str(Path(other)/"state")}
            empty=module.Engine(Path(other),isolated,adapters=[])
            self.assertEqual(empty._work_status()["state"],"drained")

    def test_interruption_ack_rejects_uncommitted_and_changed_queue(self):
        self.seed()
        self.running()
        sessions.save(self.root,self.cfg,self.row(state="interrupted",
            launch_phase="spawned",recovery_pending=True,local=False,ram_mb=256))
        retained=sessions.find(self.root,self.cfg,"orphan")
        with self.assertRaisesRegex(ValueError,"checked acknowledgment"):
            sessions.update(self.root,self.cfg,"orphan",recovery_pending=False)
        with self.assertRaisesRegex(ValueError,"not committed"):
            sessions.acknowledge_interruption(self.root,self.cfg,retained,self.current())
        actual=sessions.acknowledge_interruption
        def replace_after_publication(root,config,session,expected_item):
            live=queue.load(root,config)
            row=queue.get(live,"block-1")
            row["session_id"]="foreign"
            queue.save(root,config,live)
            return actual(root,config,session,expected_item)
        with patch.object(sessions,"acknowledge_interruption",side_effect=replace_after_publication):
            with self.assertRaisesRegex(ValueError,"preimage conflict"):
                self.engine.recover_interrupted()
        self.assertEqual(sessions.find(self.root,self.cfg,"orphan"),retained)
        self.assertEqual(self.current()["session_id"],"foreign")
        self.assertTrue(sessions.capacity_reserved(retained))
        with self.assertRaisesRegex(module.EngineError,"ownership"):
            self.engine.recover_interrupted()

    def test_interruption_ack_accepts_independent_append_and_preserves_capacity(self):
        self.seed()
        self.running()
        sessions.save(self.root,self.cfg,self.row(state="interrupted",
            launch_phase="spawned",recovery_pending=True,local=False,ram_mb=256))
        actual=sessions.acknowledge_interruption
        def append_after_publication(root,config,session,expected_item):
            queue.append_items(root,config,[make_item("independent",repository="lab/other")])
            return actual(root,config,session,expected_item)
        with patch.object(sessions,"acknowledge_interruption",side_effect=append_after_publication):
            self.assertEqual(len(self.engine.recover_interrupted()),1)
        row=sessions.find(self.root,self.cfg,"orphan")
        self.assertFalse(row["recovery_pending"])
        self.assertTrue(row["capacity_hold"])
        self.assertEqual(queue.get(queue.load(self.root,self.cfg),"independent")["state"],"pending")
        self.assertEqual(self.engine.recover_interrupted(),[])

    def test_restart_retains_capacity_after_queue_settlement(self):
        self.seed()
        self.running()
        sessions.save(self.root,self.cfg,self.row(pid=None,launch_phase="launch_intent",
                      repository="acme/Demo",local=True,ram_mb=4096))
        self.engine.recover_interrupted()
        row=sessions.find(self.root,self.cfg,"orphan")
        self.assertFalse(row["recovery_pending"])
        self.assertTrue(row["capacity_hold"])
        self.assertTrue(sessions.capacity_reserved(row))
        self.assertEqual(self.current()["state"],"blocked")
        self.assertEqual(self.engine.recover_interrupted(),[])
        with self.assertRaisesRegex(ValueError,"capacity hold"):
            sessions.update(self.root,self.cfg,"orphan",capacity_hold=False)
        self.assertTrue(sessions.find(self.root,self.cfg,"orphan")["capacity_hold"])

    def test_interrupted_checkpoint_keeps_capacity_for_already_written_session(self):
        self.seed()
        self.running()
        sessions.save(self.root,self.cfg,self.row(state="interrupted",launch_phase="spawned",
                      recovery_pending=True,local=False,ram_mb=256))
        self.engine.recover_interrupted()
        self.assertTrue(sessions.find(self.root,self.cfg,"orphan")["capacity_hold"])

    def test_session_identity_and_terminal_transition_are_immutable(self):
        self.seed()
        row=self.row(repository="acme/Demo",local=True,ram_mb=4096,launch_phase="spawned")
        sessions.save(self.root,self.cfg,row)
        path=sessions.path(self.root,self.cfg,"orphan")
        before=path.read_bytes()
        for changed in ({"provider":"other"},{"repository":"other/repo"},{"ram_mb":0},
                        {"local":False},{"pid":123},{"launch_phase":"launch_intent","pid":None}):
            with self.assertRaises(ValueError):
                sessions.update(self.root,self.cfg,"orphan",**changed)
            self.assertEqual(before,path.read_bytes())
        sessions.update(self.root,self.cfg,"orphan",state="interrupted",capacity_hold=True)
        with self.assertRaises(ValueError):
            sessions.update(self.root,self.cfg,"orphan",state="running")

    def test_same_task_or_held_repository_cannot_redispatch(self):
        self.seed()
        sessions.save(self.root,self.cfg,self.row(state="interrupted",capacity_hold=True,
                      repository="ACME/demo",local=False,ram_mb=0))
        with patch.object(self.engine,"_prepare_worktree") as prepare:
            outcome,_=self.engine.dispatch(self.item,self.doc)
            self.assertEqual(outcome,"blocked")
            self.assertEqual(self.item["state"],"blocked")
            queue.save(self.root,self.cfg,self.doc)
            other=make_item("other",repository="acme/Demo")
            queue.add(self.doc,other)
            queue.save(self.root,self.cfg,self.doc)
            outcome,reason=self.engine.dispatch(other,self.doc)
            self.assertEqual(outcome,"blocked")
            self.assertIn("repository held",reason)
            self.assertEqual(other["state"],"pending")
            prepare.assert_not_called()

    def test_transient_hold_does_not_starve_next_task(self):
        self.seed()
        second=make_item("block-2")
        queue.add(self.doc,second)
        queue.save(self.root,self.cfg,self.doc)
        calls=[]
        def dispatch(item,doc):
            calls.append(item["id"])
            return "blocked","temporary resource hold"
        with patch.object(self.engine,"dispatch",side_effect=dispatch):
            result=self.engine.tick()
        self.assertEqual(set(calls),{"block-1","block-2"})
        self.assertEqual(len(calls),2)
        self.assertEqual(len(result["blocked"]),2)


class EngineFenceTests(unittest.TestCase):
    def test_real_process_cannot_take_lock_even_if_marker_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "engine.lock"
            with self.assertRaisesRegex(ValueError, "marker identity or bytes changed"):
                with store.EngineLock(path):
                    path.unlink()
                    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent))
                    code = ("from pathlib import Path; from granada_engine.store import EngineLock, LockHeldError; "
                            "import sys; p=Path(sys.argv[1]); "
                            "\ntry:\n with EngineLock(p): pass\nexcept LockHeldError: sys.exit(7)")
                    proc = subprocess.run([sys.executable, "-B", "-c", code, str(path)],
                                          env=env, capture_output=True, timeout=15)
                    self.assertEqual(proc.returncode, 7, proc.stderr.decode(errors="replace"))
            with store.EngineLock(path):
                self.assertTrue(path.exists())

    def test_corrupt_legacy_marker_is_not_destroyed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "engine.lock"
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(store.LockHeldError):
                store.EngineLock(path).acquire()
            self.assertEqual(path.read_text(encoding="utf-8"), "{broken")

    def test_state_store_rejects_duplicate_keys_and_nonfinite_exponents(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"state.json"
            for raw in (b'{"mode":"paused","mode":"running"}',b'{"ram":1e999}',b'{"ram":NaN}'):
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    store.load_json(path,{})
                self.assertEqual(path.read_bytes(),raw)
            with self.assertRaises(ValueError):
                store.save_json(path,{"ram":float("inf")})
            self.assertEqual(path.read_bytes(),raw)

    def test_state_store_rejects_serialized_key_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"state.json"
            store.save_json(path,{"existing":True})
            before=path.read_bytes()
            with self.assertRaises(ValueError):
                store.save_json(path,{"nested":{1:"first","1":"second"}})
            self.assertEqual(path.read_bytes(),before)
            self.assertEqual(store.load_json(path,{}),{"existing":True})

    def test_state_store_rejects_oversize_without_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"state.json"
            path.write_bytes(b'{"value":"valid"}')
            before=path.read_bytes()
            with patch.object(store,"MAX_STATE_BYTES",4):
                with self.assertRaises(ValueError):
                    store.load_json(path,{})
                with self.assertRaises(ValueError):
                    store.save_json(path,{"new":"value"})
            self.assertEqual(path.read_bytes(),before)



if __name__ == "__main__":
    unittest.main()
