"""Snapshot and progress record identity fixtures, no real state."""
from contextlib import contextmanager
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

    def test_replaced_staging_name_is_not_published_or_deleted(self):
        store.save_json(self.path, {"v": 1})
        before = self.path.read_bytes()
        real_stage = store._stage_bytes
        foreign = self.root / "foreign.bin"
        foreign.write_bytes(b"foreign")
        residue = []
        @contextmanager
        def swapped(*args, **kwargs):
            with real_stage(*args, **kwargs) as (temporary, identity):
                # Keep the original inode alive so reuse cannot mask replacement.
                temporary.rename(self.root / "original-stage")
                os.replace(foreign, temporary)
                residue.append(temporary)
                yield temporary, identity
        with patch.object(store, "_stage_bytes", swapped):
            with self.assertRaises(ValueError):
                store.save_json(self.path, {"v": 2})
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(residue[0].read_bytes(), b"foreign")

    def test_same_inode_staging_rewrite_is_not_published(self):
        store.save_json(self.path, {"v": 1})
        before = self.path.read_bytes()
        real_stage = store._stage_bytes
        @contextmanager
        def changed(*args, **kwargs):
            with real_stage(*args, **kwargs) as (temporary, identity):
                raw = temporary.read_bytes()
                temporary.write_bytes(raw.replace(b"2", b"9"))
                yield temporary, identity
        with patch.object(store, "_stage_bytes", changed):
            with self.assertRaises(ValueError):
                store.save_json(self.path, {"v": 2})
        self.assertEqual(self.path.read_bytes(), before)

    def test_torn_journal_cannot_be_hidden_by_next_append(self):
        self.path.write_bytes(b'{"event":"first"}\n{"event":')
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "partial progress"):
            store.append_jsonl(self.path, {"event": "second"})
        self.assertEqual(self.path.read_bytes(), before)

    def test_reader_rejects_different_open_file_even_with_identical_bytes(self):
        self.path.write_bytes(b'{"v":1}')
        other = self.root / "other.json"
        other.write_bytes(self.path.read_bytes())
        real_open = Path.open
        def redirected(path, *args, **kwargs):
            return real_open(other if path == self.path else path, *args, **kwargs)
        with patch.object(Path, "open", redirected):
            with self.assertRaises(ValueError):
                store.load_json(self.path, {})

    def test_no_overwrite_publication_preserves_existing_file(self):
        self.path.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            store.publish_new_bytes(self.path, b"new")
        self.assertEqual(self.path.read_bytes(), b"existing")
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_no_overwrite_publication_is_independent_after_link(self):
        store.publish_new_bytes(self.path, b"exact")
        self.assertEqual(self.path.stat().st_nlink, 1)
        self.assertEqual(self.path.read_bytes(), b"exact")
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_no_overwrite_publication_rechecks_source_callback(self):
        def fail():
            raise ValueError("source changed")
        with self.assertRaisesRegex(ValueError, "source changed"):
            store.publish_new_bytes(self.path, b"exact", before_link=fail)
        self.assertFalse(self.path.exists())

    def test_stale_preimage_refuses_existing_and_new_snapshot(self):
        store.save_json(self.path, {"v": 1})
        first = self.path.read_bytes()
        store.save_json(self.path, {"v": 2})
        newer = self.path.read_bytes()
        for expected in (None, first):
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                store.save_json(self.path, {"v": 3}, expected_raw=expected)
            self.assertEqual(self.path.read_bytes(), newer)
        store.save_json(self.path, {"v": 3}, expected_raw=newer)
        self.assertEqual(store.load_json(self.path, {}), {"v": 3})

    def test_exact_append_detects_same_length_corruption_after_flush(self):
        before = b'{"event":"old"}\n'
        self.path.write_bytes(before)
        fsync = os.fsync
        def changed(fd):
            fsync(fd)
            self.path.write_bytes(self.path.read_bytes().replace(b"old", b"bad"))
        with patch.object(store.os, "fsync", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "progress append bytes changed"):
                store.append_jsonl(self.path, {"event": "new"}, expected_raw=before)
        self.assertEqual(self.path.read_bytes(), b'{"event":"bad"}\n{"event": "new"}\n')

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
