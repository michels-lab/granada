"""Native process reader tests; only disposable CI process fixtures."""
import os
import subprocess
import sys
import unittest

from granada_engine import windows_processes as w


class ProcessIdentityTests(unittest.TestCase):
    def test_pid_and_creation_bounds_are_strict_integers(self):
        for v in (0, -1, True, "10", w.MAX_PID+1):
            self.assertFalse(w.valid_pid(v))
        self.assertTrue(w.valid_pid(w.MAX_PID))
        for v in (0, -1, True, "10", w.MAX_TIME+1):
            self.assertFalse(w.valid_creation(v))
        self.assertTrue(w.valid_creation(w.MAX_TIME))

    @unittest.skipUnless(os.name == "nt", "Windows native identity required")
    def test_current_process_identity_stable_and_parent_inventory_contains_child(self):
        from granada_engine import quiet_process
        reader=w.WindowsProcesses()
        current=reader.identity(os.getpid())
        self.assertTrue(w.valid_creation(current))
        self.assertEqual(reader.identity(os.getpid()),current)
        with quiet_process.Popen([sys.executable,"-I","-B","-c","import sys; sys.stdin.read()"],
                                  stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL) as child:
            try:
                parents=reader.parents()
                self.assertEqual(parents[child.pid],os.getpid())
                identity=reader.identity(child.pid)
                self.assertTrue(w.valid_creation(identity))
                self.assertGreaterEqual(identity,current)
            finally:
                child.stdin.close()
                child.wait(timeout=15)

    @unittest.skipIf(os.name == "nt", "non-Windows refusal")
    def test_non_windows_refuses_native_reader_instead_of_emulating(self):
        with self.assertRaises(ValueError):
            w.WindowsProcesses()
