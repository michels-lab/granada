"""Session inventory transactions and recovery, with disposable state only."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from granada_engine import sessions, store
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


if __name__ == "__main__":
    unittest.main()
