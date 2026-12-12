"""Real disposable child processes, never an Orca runtime."""
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from granada_engine import observation_transport as transport


class ObservationTransportTests(unittest.TestCase):
    def run_child(self, source, *, limit=4096, timeout=5):
        return transport.run([sys.executable, "-B", "-c", source],
                             timeout=timeout, max_bytes=limit)

    def test_exact_limit_and_nonzero_exit(self):
        out = self.run_child("import sys; sys.stdout.buffer.write(b'x'*4096); sys.exit(7)")
        self.assertEqual(out.returncode, 7)
        self.assertEqual(out.stdout, "x"*4096)
        self.assertEqual(out.stderr, "")

    def test_oversized_live_child_is_terminated_without_buffering_all_output(self):
        start = time.monotonic()
        with self.assertRaises(transport.OutputLimit):
            self.run_child("import os,time; os.write(1,b'x'*8192); time.sleep(8)", timeout=4)
        self.assertLess(time.monotonic()-start, 4)

    def test_large_stderr_does_not_block_or_enter_receipt(self):
        out = self.run_child("import sys; sys.stderr.buffer.write(b'z'*2000000); print('{}')")
        self.assertEqual(out.returncode, 0)
        self.assertEqual(out.stdout.strip(), "{}")
        self.assertEqual(out.stderr, "")

    def test_strict_utf8_and_timeout(self):
        with self.assertRaises(UnicodeDecodeError):
            self.run_child("import sys; sys.stdout.buffer.write(bytes([255]))")
        start = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_child("import time; time.sleep(5)", timeout=0.4)
        self.assertLess(time.monotonic()-start, 3)

    def test_pipe_eof_without_root_exit_is_not_completion(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_child("import os,time; os.close(1); time.sleep(5)", timeout=0.4)

    def test_root_exit_without_pipe_eof_is_not_completion(self):
        source = ("import subprocess,sys; subprocess.Popen([sys.executable,'-c',"
                  "'import time; time.sleep(1.5)'],stdout=sys.stdout,stderr=subprocess.DEVNULL)")
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_child(source, timeout=0.5)

    def test_invalid_options_never_launch(self):
        with patch.object(transport.quiet_process,"Popen") as launch:
            for limit in (0,True,8_000_001):
                with self.assertRaises(ValueError):
                    transport.run(["fixture"],timeout=1,max_bytes=limit)
            launch.assert_not_called()
