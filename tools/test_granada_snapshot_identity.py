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
        original = os.open
        def disappearing(path, *args, **kwargs):
            if path == self.path:
                path.unlink()
            return original(path, *args, **kwargs)
        with patch.object(os, "open", side_effect=disappearing):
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
        real_open = os.open
        def redirected(path, *args, **kwargs):
            return real_open(other if path == self.path else path, *args, **kwargs)
        with patch.object(os, "open", side_effect=redirected):
            with self.assertRaises(ValueError):
                store.load_json(self.path, {})


    @unittest.skipUnless(hasattr(os,"mkfifo"),"POSIX FIFO fixture")
    def test_snapshot_fifo_swap_is_rejected_before_buffering(self):
        self.path.write_bytes(b'{"v":1}')
        original=self.root/"original.json"
        real_open=os.open
        def swapped(path,flags,*args,**kwargs):
            if path==self.path:
                self.assertTrue(flags & os.O_NONBLOCK)
                self.path.rename(original)
                os.mkfifo(self.path)
            return real_open(path,flags,*args,**kwargs)
        with patch.object(os,"open",side_effect=swapped), patch.object(os,"fdopen") as buffered:
            with self.assertRaises(ValueError):
                store.read_existing_bytes(self.path,100)
            buffered.assert_not_called()
        self.assertEqual(original.read_bytes(),b'{"v":1}')
        self.assertTrue(self.path.exists())

    def test_snapshot_link_added_after_stat_is_not_read(self):
        self.path.write_bytes(b'{"v":1}')
        alias=self.root/"alias.json"
        real_open=os.open
        descriptors=[]
        def linked(path,flags,*args,**kwargs):
            if path==self.path:
                os.link(self.path,alias)
            fd=real_open(path,flags,*args,**kwargs)
            descriptors.append(fd)
            return fd
        with patch.object(os,"open",side_effect=linked), patch.object(os,"fdopen") as buffered:
            with self.assertRaises(ValueError):
                store.read_existing_bytes(self.path,100)
            buffered.assert_not_called()
        self.assertEqual(len(descriptors),1)
        with self.assertRaises(OSError):
            os.fstat(descriptors[0])
        self.assertEqual(self.path.read_bytes(),alias.read_bytes())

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


    def test_reader_specific_bound_rejects_before_publication(self):
        original={"v":"á"}
        exact=store._json_bytes(original)
        store.save_json(self.path,original,max_bytes=len(exact))
        self.assertEqual(store.read_existing_bytes(self.path,len(exact)),exact)
        for bound in (len(exact)-1,0,True,store.MAX_STATE_BYTES+1):
            with self.assertRaises(ValueError):
                store.save_json(self.path,original,expected_raw=exact,max_bytes=bound)
            self.assertEqual(self.path.read_bytes(),exact)
        missing=self.root/"missing.json"
        with self.assertRaises(ValueError):
            store.save_json(missing,original,expected_raw=None,max_bytes=len(exact)-1)
        self.assertFalse(missing.exists())
        self.assertEqual(list(self.root.glob("*.tmp")),[])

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

    def test_snapshot_final_syscall_collision(self):
        replace, link = os.replace, os.link
        def competing(fn):
            def call(src, dst, *args, **kwargs):
                if Path(dst) == self.path:
                    self.path.write_bytes(b"foreign")
                return fn(src, dst, *args, **kwargs)
            return call
        for kw in ({}, {"expected_raw": None}):
            with self.subTest(kw=kw):
                if self.path.exists():
                    self.path.unlink()
                with patch.object(store.os, "replace", side_effect=competing(replace)), patch.object(store.os, "link", side_effect=competing(link)):
                    with self.assertRaises(ValueError):
                        store.save_json(self.path, {"x": 1}, **kw)
                self.assertEqual(self.path.read_bytes(), b"foreign")
                self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_first_journal_cannot_adopt_competing_empty_file(self):
        real_link, real_open = os.link, store._open_guard
        def competing_link(src, dst, *args, **kwargs):
            if Path(dst) == self.path:
                self.path.touch()
            return real_link(src, dst, *args, **kwargs)
        def competing_open(path):
            if path == self.path:
                path.touch()
            return real_open(path)
        for kw in ({}, {"expected_raw": None}):
            with self.subTest(kw=kw):
                if self.path.exists():
                    self.path.unlink()
                with patch.object(store.os, "link", side_effect=competing_link), patch.object(store, "_open_guard", side_effect=competing_open):
                    with self.assertRaises(ValueError):
                        store.append_jsonl(self.path, {"x": 1}, **kw)
                self.assertEqual(self.path.read_bytes(), b"")
                self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_publication_returns_final_single_link_identity(self):
        raw = b"first"
        identity = store.publish_new_bytes(self.path, raw)
        self.assertTrue(store._same_snapshot(identity, store._state_stat(self.path)))
        self.assertEqual(self.path.stat().st_nlink, 1)
        self.assertEqual(self.path.read_bytes(), raw)

    def test_absent_snapshot_returns_final_identity(self):
        raw = store._json_bytes({"a": 1})
        identity = store._replace_json_bytes(self.path, raw, expected_raw=None)
        self.assertTrue(store._same_snapshot(identity, store._state_stat(self.path)))
        self.assertEqual(self.path.read_bytes(), raw)

    def test_first_append_failure_leaves_no_partial_record(self):
        with patch.object(store.os, "fsync", side_effect=OSError("fixture")):
            with self.assertRaises(OSError):
                store.append_jsonl(self.path, {"a": 1}, expected_raw=None)
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_empty_existing_journal_is_distinct_from_absent(self):
        self.path.touch()
        with self.assertRaises(ValueError):
            store.append_jsonl(self.path, {"a": 1}, expected_raw=None)
        store.append_jsonl(self.path, {"a": 1}, expected_raw=b"")
        self.assertEqual(self.path.read_bytes(), b'{"a": 1}\n')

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
