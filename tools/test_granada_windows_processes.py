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



class RetainedProcessTests(unittest.TestCase):
    def test_sample_contract_rejects_invalid_chronology_and_boolean_counters(self):
        self.assertTrue(w.ProcessSample(1,100,False,0).valid())
        self.assertTrue(w.ProcessSample(1,100,True,101).valid())
        for row in (w.ProcessSample(True,100,False,0),w.ProcessSample(1,100,True,99),
                    w.ProcessSample(1,100,False,101),w.ProcessSample(1,100,True,True)):
            self.assertFalse(row.valid())

    @unittest.skipUnless(os.name=="nt","Windows native identity required")
    def test_exact_retained_handle_survives_exit_without_reopening_pid(self):
        from granada_engine import quiet_process
        from unittest.mock import patch
        reader=w.WindowsProcesses()
        with quiet_process.Popen([sys.executable,"-I","-B","-c","import sys; sys.stdin.read()"],
                                  stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL) as child:
            created=reader.identity(child.pid)
            self.assertTrue(w.valid_creation(created))
            with self.assertRaises(ValueError):
                reader.retain(child.pid,created+1)
            with reader.retain(child.pid,created) as retained:
                self.assertEqual(retained.observe()["status"],"same_handle_live")
                child.stdin.close()
                child.wait(timeout=15)
                with patch.object(reader,"_open",side_effect=AssertionError("must not reopen PID")):
                    report=retained.observe()
                    self.assertTrue(report["single_process_exit_observed"])
                    self.assertFalse(report["complete_process_tree_verified"])
                    self.assertFalse(report["exit_confirmed"])
                    self.assertFalse(report["release_allowed"])
            self.assertEqual(retained.observe()["status"],"retained_identity_review")


    def test_stable_handle_can_be_reobserved_after_normal_exit_transition(self):
        from unittest.mock import Mock
        import threading
        retained=object.__new__(w.RetainedProcess)
        retained.pid,retained.creation=1,100
        retained._guard=threading.RLock()
        retained.last=w.ProcessSample(1,100,False,0)
        retained.held=False
        exited=w.ProcessSample(1,100,True,101)
        retained._sample=Mock(side_effect=[w.ProcessChanging("transition"),
                                        retained.last,exited,exited,exited])
        self.assertEqual(retained.observe()["status"],"retained_process_changing")
        self.assertEqual(retained.observe()["status"],"retained_process_changing")
        self.assertTrue(retained.observe()["single_process_exit_observed"])

    def test_signaled_handle_cannot_regress_or_change_exit_time(self):
        from unittest.mock import Mock
        import threading
        for bad in (w.ProcessSample(1,100,False,0),w.ProcessSample(1,100,True,102),
                    w.ProcessSample(2,100,True,101)):
            retained=object.__new__(w.RetainedProcess)
            retained.pid,retained.creation=1,100
            retained._guard=threading.RLock()
            retained.last=w.ProcessSample(1,100,True,101)
            retained.held=False
            retained._sample=Mock(side_effect=[bad,bad,retained.last,retained.last])
            self.assertEqual(retained.observe()["status"],"retained_identity_review")
            self.assertFalse(retained.observe()["single_process_exit_observed"])


    def test_partial_bookend_cannot_erase_observed_exit(self):
        from unittest.mock import Mock
        import threading
        live=w.ProcessSample(1,100,False,0)
        exited=w.ProcessSample(1,100,True,101)
        for bad in (live,w.ProcessSample(1,100,True,102)):
            retained=object.__new__(w.RetainedProcess)
            retained.pid,retained.creation=1,100
            retained._guard=threading.RLock()
            retained.last=live
            retained.held=False
            retained._sample=Mock(side_effect=[exited,w.ProcessChanging("transition"),bad,bad])
            result=retained.observe()
            self.assertEqual(retained.last,exited)
            self.assertEqual(result["status"],"retained_identity_review")
            self.assertFalse(retained.observe()["single_process_exit_observed"])

    def test_bad_first_sample_is_never_replaced_by_second_read(self):
        from unittest.mock import Mock
        import threading
        retained=object.__new__(w.RetainedProcess)
        retained.pid,retained.creation=1,100
        retained._guard=threading.RLock()
        retained.last=w.ProcessSample(1,100,False,0)
        retained.held=False
        retained._sample=Mock(side_effect=[w.ProcessSample(2,100,False,0),
                                          w.ProcessChanging("transition")])
        self.assertEqual(retained.observe()["status"],"retained_identity_review")
        self.assertEqual(retained._sample.call_count,1)
