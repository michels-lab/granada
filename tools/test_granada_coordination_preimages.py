"""Exact commit preimages across ordinary coordination writers; disposable fixtures."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from granada_engine import control, ledger, promotion_tx, queue, store


class CoordinationPreimageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = {"state_dir": "state"}

    def queue_item(self, ident, repo="acme/Demo"):
        return queue.make_item(ident, repo, ident, "fixture")

    def add_ledger(self, doc, ident, repo="acme/Demo"):
        ledger.add_task(doc, task_id=ident, title=ident, repository=repo)

    def test_ledger_read_rejects_hardlink(self):
        doc = ledger.load(self.root, self.cfg)
        self.add_ledger(doc, "one")
        ledger.save(self.root, self.cfg, doc)
        target = ledger.path(self.root, self.cfg)
        alias = target.with_name("alias.json")
        import os
        os.link(target, alias)
        with self.assertRaises(ledger.LedgerError):
            ledger.read_file(target)
        self.assertEqual(target.read_bytes(), alias.read_bytes())

    def test_ledger_writer_preserves_changed_preimage(self):
        doc = ledger.load(self.root, self.cfg)
        self.add_ledger(doc, "one")
        ledger.save(self.root, self.cfg, doc)
        self.add_ledger(doc, "two")
        target = ledger.path(self.root, self.cfg)
        replacement = target.read_bytes() + b" "
        def change(path, payload, **kwargs):
            path.write_bytes(replacement)
            return store.save_json(path, payload, **kwargs)
        with patch.object(ledger, "save_json", side_effect=change):
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                ledger.save(self.root, self.cfg, doc)
        self.assertEqual(target.read_bytes(), replacement)
        self.assertEqual(doc["revision"], 1)

    def test_queue_writer_preserves_changed_preimage(self):
        doc = queue.load(self.root, self.cfg)
        queue.save(self.root, self.cfg, doc)
        target = queue.path(self.root, self.cfg)
        replacement = target.read_bytes() + b" "
        def change(path, payload, **kwargs):
            path.write_bytes(replacement)
            return store.save_json(path, payload, **kwargs)
        with patch.object(queue, "save_json", side_effect=change):
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                queue.save(self.root, self.cfg, doc)
        self.assertEqual(target.read_bytes(), replacement)

    def test_queue_snapshot_cannot_cross_profiles(self):
        doc = queue.load(self.root, self.cfg)
        other = {"state_dir": "other"}
        with self.assertRaisesRegex(queue.QueueError, "this source"):
            queue.save(self.root, other, doc)
        self.assertFalse(queue.path(self.root, other).exists())

    def test_queue_metadata_change_is_not_overwritten(self):
        doc = queue.load(self.root, self.cfg)
        queue.save(self.root, self.cfg, doc)
        target = queue.path(self.root, self.cfg)
        store.save_json(target, {**doc, "external_metadata": "preserve"})
        before = target.read_bytes()
        with self.assertRaisesRegex(queue.QueueError, "stale queue metadata"):
            queue.save(self.root, self.cfg, doc)
        self.assertEqual(target.read_bytes(), before)

    def test_control_callback_cannot_erase_changed_inbox(self):
        first = control.request_action(self.root, self.cfg, action="pause")
        target = control.path(self.root, self.cfg)
        replacement = target.read_bytes() + b" "
        def apply(entry):
            self.assertEqual(entry["id"], first["id"])
            target.write_bytes(replacement)
        with self.assertRaisesRegex(ValueError, "preimage changed"):
            control.consume(self.root, self.cfg, apply)
        self.assertEqual(target.read_bytes(), replacement)
        self.assertEqual(control.peek(self.root, self.cfg)[0]["id"], first["id"])

    def test_control_acknowledges_multiple_in_order(self):
        rows = [control.request_action(self.root, self.cfg, action=a)
                for a in ("pause", "resume", "pause")]
        applied = []
        control.consume(self.root, self.cfg, lambda row: applied.append(row["id"]))
        self.assertEqual(applied, [row["id"] for row in rows])
        self.assertEqual(control.peek(self.root, self.cfg), [])

    def test_promotion_preserves_queue_mutation_after_bookend(self):
        doc = ledger.load(self.root, self.cfg)
        self.add_ledger(doc, "one")
        ledger.save(self.root, self.cfg, doc)
        q = queue.load(self.root, self.cfg)
        queue.save(self.root, self.cfg, q)
        target = queue.path(self.root, self.cfg)
        replacement = target.read_bytes() + b" "
        def change(path, payload, **kwargs):
            if path == target:
                path.write_bytes(replacement)
            return store.save_json(path, payload, **kwargs)
        with ledger.writer(self.root, self.cfg), queue._writer(self.root, self.cfg):
            with patch.object(promotion_tx, "save_json", side_effect=change):
                with self.assertRaises(ledger.LedgerError):
                    promotion_tx.promote_locked(self.root, self.cfg,
                        ledger.load(self.root, self.cfg), queue.load(self.root, self.cfg), limit=1)
        self.assertEqual(target.read_bytes(), replacement)
        self.assertTrue(promotion_tx.path(self.root, self.cfg).exists())
        self.assertTrue(promotion_tx.witness_path(self.root, self.cfg).exists())


if __name__ == "__main__":
    unittest.main()
