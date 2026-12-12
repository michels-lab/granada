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
        actual = sessions._read_state_bytes
        count = 0
        def changed(target, limit):
            nonlocal count
            if target == path:
                count += 1
                if count == 3:
                    target.write_bytes(replacement)
            return actual(target, limit)
        with patch.object(sessions, "_read_state_bytes", side_effect=changed):
            with self.assertRaises(ValueError):
                sessions.prune(self.root, self.cfg, keep=0)
        self.assertEqual(path.read_bytes(), replacement)

    def test_archive_inventory_rejects_case_collision_and_duplicate_tasks(self):
        for rows in ([self.row(), self.row(id="ONE", task_id="other")],
                     [self.row(), self.row(id="second")]):
            with self.assertRaises(ValueError):
                sessions.validate_inventory(rows)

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
