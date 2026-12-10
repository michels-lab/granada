"""Snapshot and progress record identity fixtures, no real state."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from granada_engine import store


class SnapshotIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "state.json"

    def test_existing_hardlink_refuses_read_replace_and_append(self):
        other = self.root / "other.json"
        other.write_bytes(b'{"v":1}\n')
        os.link(other, self.path)
        for operation in (lambda: store.load_json(self.path, {}),
                          lambda: store.save_json(self.path, {"v":2}),
                          lambda: store.append_jsonl(self.path, {"v":2})):
            with self.assertRaises(ValueError):
                operation()
            self.assertEqual(other.read_bytes(), b'{"v":1}\n')
            self.assertEqual(self.path.stat().st_nlink, 2)

    def test_absence_is_default_but_disappearance_during_open_is_not(self):
        self.assertEqual(store.load_json(self.path, {"empty":True}), {"empty":True})
        self.path.write_bytes(b'{"v":1}')
        original = Path.open
        def disappearing(path, *args, **kwargs):
            if path == self.path:
                path.unlink()
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", disappearing):
            with self.assertRaises(ValueError):
                store.load_json(self.path, {})

    def test_replace_after_staging_refuses_concurrent_snapshot(self):
        self.path.write_bytes(b'{"v":1}')
        fsync = os.fsync
        def changed(fd):
            fsync(fd)
            self.path.write_bytes(b'{"v":200}')
        with patch.object(store.os, "fsync", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "state changed before replacement"):
                store.save_json(self.path, {"v":2})
        self.assertEqual(self.path.read_bytes(), b'{"v":200}')
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_new_snapshot_created_during_staging_is_not_overwritten(self):
        fsync = os.fsync
        def changed(fd):
            fsync(fd)
            self.path.write_bytes(b'{"v":1}')
        with patch.object(store.os, "fsync", side_effect=changed):
            with self.assertRaises(ValueError):
                store.save_json(self.path, {"v":2})
        self.assertEqual(self.path.read_bytes(), b'{"v":1}')

    def test_append_refuses_changed_record_before_write(self):
        self.path.write_bytes(b'{"v":1}\n')
        open_guard = store._open_guard
        def changed(path):
            path.write_bytes(b'{"v":100}\n')
            return open_guard(path)
        with patch.object(store, "_open_guard", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "progress journal changed"):
                store.append_jsonl(self.path, {"v":2})
        self.assertEqual(self.path.read_bytes(), b'{"v":100}\n')

    def test_path_and_handle_timestamp_precision_are_not_cross_compared(self):
        store.save_json(self.path, {"v":1})
        real = os.fstat
        from types import SimpleNamespace
        def different_precision(fd):
            stat = real(fd)
            return SimpleNamespace(st_ino=stat.st_ino,st_dev=stat.st_dev,
                st_nlink=stat.st_nlink,st_mode=stat.st_mode,st_size=stat.st_size,
                st_mtime_ns=stat.st_mtime_ns+1,st_ctime_ns=stat.st_ctime_ns+1)
        with patch.object(store.os, "fstat", side_effect=different_precision):
            self.assertEqual(store.load_json(self.path, {}), {"v":1})

    def test_normal_snapshot_and_append(self):
        store.save_json(self.path, {"v":1})
        self.assertEqual(store.load_json(self.path, {}), {"v":1})
        store.save_json(self.path, {"v":2})
        self.assertEqual(store.load_json(self.path, {}), {"v":2})
        path = self.root / "progress.jsonl"
        store.append_jsonl(path, {"v":1})
        store.append_jsonl(path, {"v":2})
        self.assertEqual(path.read_bytes(), b'{"v": 1}\n{"v": 2}\n')


if __name__ == "__main__":
    unittest.main()
