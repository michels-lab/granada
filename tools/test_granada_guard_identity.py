"""Real disposable guard identity and alias regressions; no runtime launch."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from granada_engine import store, recovery


class GuardIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.guard = self.root / "test.lock"

    def test_existing_hardlink_rejected_without_touching_target(self):
        for name, enter in (
            ("blocking.lock", lambda p: store.file_lock(p)),
            ("try.lock", lambda p: store.try_file_lock(p)),
            ("engine.lock.guard", lambda p: store.EngineLock(self.root / "engine.lock")),
            (".granada-recovery.lock", lambda p: recovery.exclusive(self.root)),
        ):
            with self.subTest(name=name):
                source = self.root / (name + ".original")
                source.write_bytes(b"")
                alias = self.root / name
                os.link(source, alias)
                with self.assertRaises(ValueError):
                    with enter(alias):
                        self.fail("aliased lock granted entry")
                self.assertEqual(source.read_bytes(), b"")
                self.assertEqual(source.stat().st_nlink, 2)
                self.assertFalse((self.root / "engine.lock").exists())

    def test_symlink_guard_preserves_target(self):
        source = self.root / "source"
        source.write_bytes(b"")
        try:
            self.guard.symlink_to(source)
        except OSError:
            self.skipTest("symlink creation not available")
        with self.assertRaises(ValueError):
            with store.try_file_lock(self.guard):
                self.fail("symlink granted entry")
        self.assertEqual(source.read_bytes(), b"")

    def test_invalid_engine_marker_cannot_be_reclaimed(self):
        path = self.root / "engine.lock"
        for raw in (b'{"pid":0}', b'{"pid":-1}', b'{"pid":true}', b'{"pid":4294967296}'):
            path.write_bytes(raw)
            with self.assertRaises(store.LockHeldError):
                store.EngineLock(path).acquire()
            self.assertEqual(path.read_bytes(), raw)

    def test_reclaim_requires_same_marker_bytes_after_liveness_check(self):
        path = self.root / "engine.lock"
        path.write_bytes(b'{"pid":123}')
        changed = b'{"pid":456}'

        def replace_marker(pid):
            path.write_bytes(changed)
            return False

        with patch.object(store, "pid_alive", side_effect=replace_marker):
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                store.EngineLock(path).acquire()
        self.assertEqual(path.read_bytes(), changed)
        with patch.object(store, "pid_alive", return_value=True):
            with self.assertRaises(store.LockHeldError):
                store.EngineLock(path).acquire()
        self.assertEqual(path.read_bytes(), changed)

    def test_engine_release_preserves_same_pid_changed_bytes(self):
        path = self.root / "engine.lock"
        lock = store.EngineLock(path)
        lock.acquire()
        self.addCleanup(lock.release)
        changed = ('{"pid":%d,"started_at":"different session"}' % os.getpid()).encode()
        path.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, "marker identity or bytes changed"):
            lock.release()
        self.assertEqual(path.read_bytes(), changed)
        self.assertFalse(lock.held)

    def test_engine_acquire_never_overwrites_competing_marker_at_publication(self):
        path = self.root / "engine.lock"
        lock = store.EngineLock(path)
        self.addCleanup(lock.release)
        foreign = b'{"pid": 123}'
        replace, link = os.replace, os.link
        def competing(fn):
            def call(src, dst, *args, **kwargs):
                if Path(dst) == path:
                    path.write_bytes(foreign)
                return fn(src, dst, *args, **kwargs)
            return call
        with patch.object(store.os, "replace", side_effect=competing(replace)), patch.object(store.os, "link", side_effect=competing(link)):
            with self.assertRaises(ValueError):
                lock.acquire()
        self.assertFalse(lock.held)
        self.assertEqual(path.read_bytes(), foreign)
        with store.try_file_lock(path.with_name(path.name + ".guard")):
            self.assertEqual(path.read_bytes(), foreign)

    def test_engine_release_preserves_replaced_identical_marker(self):
        path = self.root / "engine.lock"
        lock = store.EngineLock(path)
        lock.acquire()
        self.addCleanup(lock.release)
        original = self.root / "retained-original"
        path.rename(original)
        path.write_bytes(original.read_bytes())
        with self.assertRaisesRegex(ValueError, "marker identity or bytes changed"):
            lock.release()
        self.assertEqual(path.read_bytes(), original.read_bytes())
        self.assertFalse(lock.held)

    def test_engine_release_reports_missing_marker_without_recreating_it(self):
        path = self.root / "engine.lock"
        lock = store.EngineLock(path)
        lock.acquire()
        self.addCleanup(lock.release)
        path.unlink()
        with self.assertRaisesRegex(ValueError, "marker identity or bytes changed"):
            lock.release()
        self.assertFalse(path.exists())
        self.assertFalse(lock.held)
        # The existing OS guard is not left locked after an ambiguous exit.
        with store.try_file_lock(path.with_name(path.name + ".guard")):
            pass

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO fixture")
    def test_guard_fifo_swap_rejected_without_waiting(self):
        self.guard.write_bytes(b"x")
        original = self.root / "original"
        real_open = store.os.open

        def swapped(path, flags, mode):
            self.assertTrue(flags & os.O_NONBLOCK)
            self.guard.rename(original)
            os.mkfifo(self.guard)
            return real_open(path, flags, mode)

        with patch.object(store.os, "open", side_effect=swapped):
            with self.assertRaises(ValueError):
                with store.try_file_lock(self.guard):
                    self.fail("FIFO granted guard")
        self.assertEqual(original.read_bytes(), b"x")

    def test_guard_is_reusable_and_busy_is_not_unlinked(self):
        with store.try_file_lock(self.guard):
            with self.assertRaises(store.LockHeldError):
                with store.try_file_lock(self.guard):
                    self.fail("second owner acquired guard")
            before = self.guard.stat()
        with store.file_lock(self.guard):
            self.assertTrue(os.path.samestat(before, self.guard.stat()))

    @unittest.skipIf(os.name == "nt", "POSIX permits renaming an open file")
    def test_path_replaced_between_open_and_lock_is_held(self):
        self.guard.write_bytes(b"x")
        real_open = store._open_guard
        old = self.root / "old.lock"
        def moved(path):
            handle = real_open(path)
            path.rename(old)
            path.write_bytes(b"new")
            return handle
        with patch.object(store, "_open_guard", side_effect=moved):
            with self.assertRaises(ValueError):
                with store.file_lock(self.guard):
                    self.fail("different guard pathname granted entry")
        self.assertEqual(old.read_bytes(), b"x")
        self.assertEqual(self.guard.read_bytes(), b"new")

    @unittest.skipIf(os.name == "nt", "POSIX permits renaming an open file")
    def test_engine_release_preserves_marker_if_guard_replaced(self):
        path = self.root / "engine.lock"
        lock = store.EngineLock(path)
        lock.acquire()
        self.addCleanup(lock.release)
        guard = path.with_name(path.name + ".guard")
        guard.rename(self.root / "old.lock")
        guard.write_bytes(b"new")
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            lock.release()
        self.assertFalse(lock.held)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(guard.read_bytes(), b"new")


if __name__ == "__main__":
    unittest.main()
