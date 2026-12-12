"""Real disposable child processes, never an Orca runtime."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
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

    def test_command_source_rejects_changed_resolution_and_arguments(self):
        resolved=["one","status"]
        source=transport.CommandSource(lambda args:resolved[:])
        self.assertEqual(source.command(["orca","status"]),resolved)
        resolved[:]=["two","status"]
        with self.assertRaisesRegex(ValueError,"source changed"):
            source.command(["orca","status"])
        resolved[:]=["one","different"]
        with self.assertRaisesRegex(ValueError,"argument binding"):
            source.command(["orca","status"])

    def test_malformed_resolver_prefix_is_rejected(self):
        for prefix in ([None], [1, '/c', 'shim'], [''], ['bad\x00path']):
            with self.subTest(prefix=prefix):
                source=transport.CommandSource(lambda args:[*prefix,*args[1:]])
                with self.assertRaises(ValueError):
                    source.command(['orca','status'])

    def test_same_byte_executable_replacement_breaks_native_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            program=Path(tmp)/"orca.exe"
            program.write_bytes(b"fixture")
            source=transport.CommandSource(lambda args:[str(program),*args[1:]],physical=True)
            source.command(["orca","status"])
            source.check()
            other=Path(tmp)/"replacement"
            other.write_bytes(program.read_bytes())
            other.replace(program)
            with self.assertRaisesRegex(ValueError,"source changed"):
                source.check()
            with self.assertRaisesRegex(ValueError,"source changed"):
                source.command(["orca","status"])

    def test_expired_admission_never_starts_process_even_in_recovery_log_mode(self):
        quiet=transport.quiet_process
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"process.jsonl"
            with patch.dict(os.environ,{"GRANADA_RECOVERY_PROCESS_LOG":str(path)}), \
                 patch.object(quiet,"_last",time.monotonic()+60), \
                 patch.object(quiet.subprocess,"Popen") as launch:
                with self.assertRaises(subprocess.TimeoutExpired):
                    transport.run([sys.executable,"-c","pass"],timeout=0.01,max_bytes=128)
                launch.assert_not_called()
                self.assertFalse(path.exists())

    def test_invalid_options_never_launch(self):
        with patch.object(transport.quiet_process,"Popen") as launch:
            for limit in (0,True,8_000_001):
                with self.assertRaises(ValueError):
                    transport.run(["fixture"],timeout=1,max_bytes=limit)
            launch.assert_not_called()
