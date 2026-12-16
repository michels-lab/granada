"""Session inventory transactions and recovery, with disposable state only."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from granada_engine import sessions, store, queue, queue_settlement
from granada_engine.util import iso


class SessionTransactionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = {"state_dir": "state"}

    def row(self, **fields):
        return {"id": "one", "task_id": "task", "state": "running",
                "started_at": iso(), "engine_pid": os.getpid(), **fields}

    def create(self, **fields):
        row = self.row(**fields)
        sessions.save(self.root, self.cfg, row)
        return sessions.path(self.root, self.cfg, row["id"])

    def test_provider_output_pair_requires_original_bounded_files(self):
        row=self.row(launch_phase="launch_intent",repository="lab/app")
        sessions.save(self.root,self.cfg,row)
        paths=sessions.output_paths(self.root,self.cfg,row["id"])
        with paths["stdout"].open("xb") as out, paths["stderr"].open("xb") as err:
            bound=sessions.record_output_identity(self.root,self.cfg,row,
                {"stdout":out,"stderr":err})
            out.write(b"output")
            err.write(b"warning")
        self.assertEqual(sessions.read_provider_output(self.root,self.cfg,bound),
                         ("output","warning"))
        with self.assertRaisesRegex(ValueError,"owned handles"):
            sessions.update(self.root,self.cfg,row["id"],output_identity={})
        with patch.object(sessions,"MAX_PROVIDER_LOG_BYTES",4):
            with self.assertRaisesRegex(ValueError,"size bound"):
                sessions.read_provider_output(self.root,self.cfg,bound)
        paths["stderr"].unlink()
        with self.assertRaisesRegex(ValueError,"missing or replaced"):
            sessions.read_provider_output(self.root,self.cfg,bound)

    def test_launch_attempt_is_single_use_even_when_callback_raises(self):
        row=self.row(launch_phase="launch_intent",repository="lab/app")
        sessions.save(self.root,self.cfg,row)
        paths=sessions.output_paths(self.root,self.cfg,row["id"])
        with paths["stdout"].open("xb") as out,paths["stderr"].open("xb") as err:
            handles={"stdout":out,"stderr":err}
            row=sessions.record_output_identity(self.root,self.cfg,row,handles)
            launch=Mock(side_effect=RuntimeError("interrupted after invocation"))
            with self.assertRaisesRegex(RuntimeError,"interrupted"):
                sessions.launch_owned_child(self.root,self.cfg,row,handles,launch,recheck=lambda:None)
            current=sessions.find(self.root,self.cfg,row["id"])
            self.assertEqual(current["spawn_attempt"]["scope"],"owned_fixture_popen")
            self.assertTrue(sessions.capacity_reserved(current))
            self.assertIsNone(current.get("pid"))
            for preimage in (row,current):
                with self.assertRaises(ValueError):
                    sessions.launch_owned_child(self.root,self.cfg,preimage,handles,launch,recheck=lambda:None)
            launch.assert_called_once()
        with self.assertRaisesRegex(ValueError,"owned launch boundary"):
            sessions.update(self.root,self.cfg,row["id"],spawn_rejected=True)

    def test_spawn_rejection_is_durable_and_not_a_spawned_process(self):
        row=self.row(launch_phase="launch_intent",repository="lab/app")
        sessions.save(self.root,self.cfg,row)
        paths=sessions.output_paths(self.root,self.cfg,row["id"])
        with paths["stdout"].open("xb") as out,paths["stderr"].open("xb") as err:
            handles={"stdout":out,"stderr":err}
            row=sessions.record_output_identity(self.root,self.cfg,row,handles)
            rejected,proc=sessions.launch_owned_child(self.root,self.cfg,row,handles,
                lambda:None,recheck=lambda:None)
        self.assertIsNone(proc)
        self.assertTrue(rejected["spawn_rejected"])
        self.assertEqual(sessions.find(self.root,self.cfg,row["id"]),rejected)
        with self.assertRaisesRegex(ValueError,"exact owned launch intent"):
            sessions.record_spawn(self.root,self.cfg,rejected,Mock(pid=123))

    def test_generic_update_cannot_fabricate_fixture_settlement(self):
        path=self.create()
        before=path.read_bytes()
        with self.assertRaisesRegex(ValueError,"explicit completion"):
            sessions.update(self.root,self.cfg,"one",queue_settlement={})
        self.assertEqual(path.read_bytes(),before)

    def test_creation_cannot_replace_existing_or_case_alias(self):
        path = self.create()
        before = path.read_bytes()
        for row in (self.row(detail="replacement"), self.row(id="ONE", task_id="other")):
            with self.assertRaisesRegex(ValueError, "already exists"):
                sessions.save(self.root, self.cfg, row)
            self.assertEqual(path.read_bytes(), before)

    def test_creation_blocks_second_unresolved_task(self):
        self.create()
        with self.assertRaisesRegex(ValueError, "multiple unresolved"):
            sessions.save(self.root, self.cfg, self.row(id="second"))
        self.assertEqual(len(sessions.load_all(self.root, self.cfg)), 1)

    def test_new_launch_intent_checks_repository_under_writer_guard(self):
        self.create(repository="lab/app",launch_phase="launch_intent")
        before=sessions.path(self.root,self.cfg,"one").read_bytes()
        with self.assertRaisesRegex(ValueError,"repository already reserved"):
            sessions.save(self.root,self.cfg,self.row(id="two",task_id="other",
                repository="LAB/APP",launch_phase="launch_intent"))
        sessions.save(self.root,self.cfg,self.row(id="three",task_id="other",
            repository="lab/independent",launch_phase="launch_intent"))
        self.assertEqual(sessions.path(self.root,self.cfg,"one").read_bytes(),before)
        self.assertEqual(len(sessions.load_all(self.root,self.cfg)),2)

    def test_equal_byte_session_replacement_cannot_accept_update(self):
        path=self.create()
        before=path.read_bytes()
        actual=sessions.save_json
        def changed(target,doc,**kwargs):
            other=path.with_suffix(".replacement")
            other.write_bytes(before)
            other.replace(path)
            return actual(target,doc,**kwargs)
        with patch.object(sessions,"save_json",side_effect=changed):
            with self.assertRaisesRegex(ValueError,"preimage changed"):
                sessions.update(self.root,self.cfg,"one",detail="stale decision")
        self.assertEqual(path.read_bytes(),before)

    def test_explicit_update_requires_exact_preimage(self):
        path = self.create()
        actual = sessions.save_json
        replacement = store._json_bytes(self.row(detail="external evidence"))
        def changed(target, doc, **kwargs):
            target.write_bytes(replacement)
            return actual(target, doc, **kwargs)
        with patch.object(sessions, "save_json", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                sessions.update(self.root, self.cfg, "one", detail="stale decision")
        self.assertEqual(path.read_bytes(), replacement)

    def test_child_receipt_cannot_erase_concurrent_evidence(self):
        path = self.create(pid=123, launch_phase="spawned")
        current = sessions.find(self.root, self.cfg, "one")
        proc = Mock(pid=123)
        proc.poll.return_value = 0
        actual = sessions.save_json
        replacement = store._json_bytes({**current, "detail": "new evidence"})
        def changed(target, doc, **kwargs):
            target.write_bytes(replacement)
            return actual(target, doc, **kwargs)
        with patch.object(sessions, "save_json", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                sessions.record_child_exit(self.root, self.cfg, current, proc, 0)
        self.assertEqual(path.read_bytes(), replacement)

    def test_all_mutators_use_same_guard(self):
        path = self.create()
        before = path.read_bytes()
        operations = (
            lambda: sessions.save(self.root, self.cfg, self.row(id="new", task_id="other")),
            lambda: sessions.update(self.root, self.cfg, "one", detail="change"),
            lambda: sessions.recover(self.root, self.cfg, current_pid=os.getpid()),
            lambda: sessions.prune(self.root, self.cfg, keep=0),
            lambda: sessions.clear_all(self.root, self.cfg),
        )
        with sessions.writer(self.root, self.cfg):
            for operation in operations:
                with self.assertRaises(store.LockHeldError):
                    operation()
        self.assertEqual(path.read_bytes(), before)

    def test_recovery_preserves_external_update_during_liveness_observation(self):
        path = self.create(pid=123, engine_pid=456, launch_phase="spawned")
        replacement = store._json_bytes(self.row(pid=123, engine_pid=456,
                                                launch_phase="spawned", detail="external"))
        def changed(pid):
            path.write_bytes(replacement)
            return False
        with patch.object(sessions, "pid_alive", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                sessions.recover(self.root, self.cfg, current_pid=os.getpid())
        self.assertEqual(path.read_bytes(), replacement)

    def test_bulk_reset_never_discards_session_evidence(self):
        path = self.create(state="finished")
        before = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "discard durable evidence"):
            sessions.clear_all(self.root, self.cfg)
        self.assertEqual(path.read_bytes(), before)

    def test_prune_preserves_recovery_pending_and_changed_candidate(self):
        path = self.create(state="finished")
        replacement = store._json_bytes(self.row(state="finished", recovery_pending=True))
        actual = sessions.SessionInventory.require_custody
        count = 0
        def changed(inventory):
            nonlocal count
            count += 1
            if count == 2:
                path.write_bytes(replacement)
            return actual(inventory)
        with patch.object(sessions.SessionInventory,"require_custody",changed):
            with self.assertRaises(ValueError):
                sessions.prune(self.root, self.cfg, keep=0)
        self.assertEqual(path.read_bytes(), replacement)

    def test_archive_inventory_rejects_case_collision_and_duplicate_tasks(self):
        for rows in ([self.row(), self.row(id="ONE", task_id="other")],
                     [self.row(), self.row(id="second")]):
            with self.assertRaises(ValueError):
                sessions.validate_inventory(rows)

    def test_legacy_interruption_never_releases_capacity_by_omission(self):
        row = self.row(state="interrupted", launch_phase="spawned", pid=123,
                       recovery_pending=False)
        path = self.create(**row)
        saved = sessions.find(self.root, self.cfg, "one")
        self.assertTrue(sessions.capacity_reserved(saved))
        self.assertTrue(sessions.has_capacity_hold(saved))
        before = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "capacity hold"):
            sessions.update(self.root, self.cfg, "one", capacity_hold=False)
        self.assertEqual(path.read_bytes(), before)
        updated = sessions.update(self.root, self.cfg, "one", detail="review")
        self.assertTrue(updated["capacity_hold"])

    def test_generic_mutators_cannot_manufacture_child_exit(self):
        path = self.create(pid=123, launch_phase="spawned")
        before = path.read_bytes()
        receipt = {"scope": "owned_child_only", "pid": 123, "engine_pid": os.getpid(),
                   "returncode": 0, "observed_at": iso(), "descendants_confirmed": False}
        with self.assertRaisesRegex(ValueError, "owned process observation"):
            sessions.update(self.root, self.cfg, "one", child_exit=receipt)
        with self.assertRaisesRegex(ValueError, "owned process observation"):
            sessions.save(self.root, self.cfg, self.row(id="other", task_id="other",
                          pid=123, launch_phase="spawned", child_exit=receipt))
        with self.assertRaisesRegex(ValueError, "owned child exit receipt"):
            sessions.update(self.root, self.cfg, "one", state="finished")
        self.assertEqual(path.read_bytes(), before)

    def test_spawned_terminal_receipt_survives_legacy_retention(self):
        path = self.create(pid=123, launch_phase="spawned")
        current = sessions.find(self.root, self.cfg, "one")
        proc = Mock(pid=123)
        proc.poll.return_value = 0
        receipt = sessions.record_child_exit(self.root, self.cfg, current, proc, 0)
        sessions.update(self.root, self.cfg, "one", state="finished")
        self.assertEqual(sessions.prune(self.root, self.cfg, keep=0), 0)
        self.assertTrue(path.exists())
        self.assertEqual(sessions.find(self.root, self.cfg, "one")["child_exit"], receipt["child_exit"])

    def test_legacy_quota_evidence_is_not_pruned_or_reset_by_age(self):
        path=self.create(state="failed",outcome="quota_exhausted",provider="CoDeX")
        self.assertEqual(sessions.prune(self.root,self.cfg,keep=0),0)
        self.assertTrue(path.is_file())
        self.assertEqual(sessions.quota_held_providers(sessions.load_all(self.root,self.cfg)),{"codex"})
        with self.assertRaisesRegex(ValueError,"identity missing"):
            sessions.quota_held_providers([self.row(state="failed",outcome="quota_exhausted")])

    def test_normal_lifecycle_and_retention(self):
        path = self.create()
        current = sessions.update(self.root, self.cfg, "one", state="finished", recovery_pending=True)
        self.assertTrue(current["recovery_pending"])
        self.assertEqual(sessions.prune(self.root, self.cfg, keep=0), 0)
        sessions.update(self.root, self.cfg, "one", recovery_pending=False)
        self.assertEqual(sessions.prune(self.root, self.cfg, keep=0), 1)
        self.assertFalse(path.exists())


class QueueSettlementTests(unittest.TestCase):
    def fixture(self):
        import copy
        session={"id":"session-one","task_id":"root","repository":"lab/app",
                 "branch":"granada/root","provider":"codex","model":"fixture",
                 "state":"running"}
        rows=[]
        for ident,deps in (("root",[]),("child",["root"]),("grandchild",["child"]),
                           ("completed",["root"]),("behind-completed",["completed"]),
                           ("independent",[])):
            rows.append(queue.make_item(item_id=ident,title=ident,repository="lab/app",
                                        brief="fixture",depends_on=deps))
        doc={"version":queue.VERSION,"items":rows}
        queue.get(doc,"root").update(state="running",session_id=session["id"],
            branch=session["branch"],provider=session["provider"],model=session["model"],attempts=1)
        queue.touch(queue.get(doc,"completed"),state="done")
        target=copy.deepcopy(doc)
        queue.touch(queue.get(target,"root"),state="failed",reason="fixture error",outcome="error")
        queue.block_dependents(target,"root","fixture error")
        return session,doc,target

    def terminal(self,session,before,after):
        return {**session,"state":"failed","queue_settlement":queue_settlement.prepare(session,before,after)}

    def test_failure_replay_preserves_completed_and_independent_work(self):
        session,before,after=self.fixture()
        terminal=self.terminal(session,before,after)
        self.assertEqual({row["id"] for row in terminal["queue_settlement"]["rows"]},
                         {"root","child","grandchild"})
        staged,needed=queue_settlement.reconcile(before,terminal)
        self.assertTrue(needed)
        self.assertEqual(staged,after)
        self.assertEqual(queue.get(staged,"completed")["state"],"done")
        self.assertEqual(queue.get(staged,"behind-completed")["state"],"pending")
        self.assertEqual(queue.get(staged,"independent")["state"],"pending")
        self.assertEqual(queue_settlement.reconcile(staged,terminal),(after,False))

    def test_prepare_rejects_incomplete_failure_closure(self):
        import copy
        session,before,after=self.fixture()
        for omitted in ("child","grandchild"):
            target=copy.deepcopy(after)
            position=next(i for i,row in enumerate(target["items"]) if row["id"]==omitted)
            target["items"][position]=copy.deepcopy(before["items"][position])
            with self.subTest(omitted=omitted), self.assertRaisesRegex(
                    ValueError,"omitted pending descendants|unrelated scope"):
                self.terminal(session,before,target)
        # A valid receipt continues to exclude a task appended after prepare.
        terminal=self.terminal(session,before,after)
        later=copy.deepcopy(before)
        queue.add(later,queue.make_item(item_id="late",title="late",repository="lab/app",
                                       brief="fixture",depends_on=["root"]))
        staged,needed=queue_settlement.reconcile(later,terminal)
        self.assertTrue(needed)
        self.assertEqual(queue.get(staged,"late")["state"],"pending")
        self.assertEqual(queue.reconcile_dependencies(staged),["late"])

    def test_mixed_generation_refused_without_mutating_input(self):
        import copy
        session,before,after=self.fixture()
        terminal=self.terminal(session,before,after)
        mixed=copy.deepcopy(before)
        mixed["items"][0]=copy.deepcopy(after["items"][0])
        retained=copy.deepcopy(mixed)
        with self.assertRaisesRegex(ValueError,"mixed queue generation"):
            queue_settlement.reconcile(mixed,terminal)
        self.assertEqual(mixed,retained)

    def test_failure_cannot_cross_completed_intermediate(self):
        session,before,after=self.fixture()
        queue.touch(queue.get(after,"behind-completed"),state="blocked",
                    reason="forged propagation",outcome="dependency_failed")
        with self.assertRaisesRegex(ValueError,"unrelated scope"):
            self.terminal(session,before,after)

    def test_applied_digest_does_not_excuse_changed_delta(self):
        session,before,after=self.fixture()
        terminal=self.terminal(session,before,after)
        change=next(r for r in terminal["queue_settlement"]["rows"] if r["id"]=="child")
        change["set"]["last_reason"]="different"
        with self.assertRaisesRegex(ValueError,"target fields mismatch"):
            queue_settlement.reconcile(after,terminal)

    def test_retry_must_clear_previous_session_identity(self):
        import copy
        session,before,_=self.fixture()
        target=copy.deepcopy(before)
        queue.touch(queue.get(target,"root"),state="pending",outcome="quota_exhausted")
        with self.assertRaisesRegex(ValueError,"stale session ownership"):
            self.terminal(session,before,target)
        queue.requeue(queue.get(target,"root"),"fixture rotation")
        terminal=self.terminal(session,before,target)
        self.assertEqual(queue_settlement.reconcile(before,terminal),(target,True))


if __name__ == "__main__":
    unittest.main()
