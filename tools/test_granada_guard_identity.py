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
