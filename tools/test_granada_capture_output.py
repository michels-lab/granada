"""Capture output behavior: no real host, no network."""
import io
from concurrent.futures import ThreadPoolExecutor
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from granada_engine import cli, lab_preflight

REPORT = {"status": "hold", "dispatch_allowed": False, "note": "Revisión"}


class CaptureOutputTests(unittest.TestCase):
    def test_utf8_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            lab_preflight.save_capture(path, REPORT)
            original = path.read_bytes()
            self.assertEqual(json.loads(original.decode("utf-8")), REPORT)
            self.assertIn("Revisión", original.decode("utf-8"))
            with self.assertRaises(FileExistsError):
                lab_preflight.save_capture(path, {"dispatch_allowed": False})
            self.assertEqual(path.read_bytes(), original)

    def test_concurrent_capture_never_overwrites_or_exposes_partial_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            def save(index):
                report = {"dispatch_allowed": False, "index": index, "text": "x"*10000}
                try:
                    lab_preflight.save_capture(path, report)
                    return index
                except FileExistsError:
                    return None
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(save, [1, 2]))
            winners = [i for i in results if i is not None]
            self.assertEqual(len(winners), 1)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["index"], winners[0])
            self.assertEqual(list(Path(tmp).iterdir()), [path])

    def test_write_failure_does_not_publish_or_leave_temp(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            with patch.object(lab_preflight.os, "fsync", side_effect=OSError("fixture failure")):
                with self.assertRaises(OSError):
                    lab_preflight.save_capture(path, REPORT)
            self.assertFalse(path.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_cli_stores_capture_and_returns_hold(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            with patch.object(lab_preflight, "run", return_value=REPORT), redirect_stdout(io.StringIO()):
                code = cli.main(["supervisor-lab-preflight", "--output", str(path)])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), REPORT)

    def test_cli_existing_file_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            path.write_text("old", encoding="utf-8")
            with patch.object(lab_preflight, "run", return_value=REPORT), redirect_stderr(io.StringIO()):
                code = cli.main(["supervisor-lab-preflight", "--output", str(path)])
            self.assertEqual(code, 1)
            self.assertEqual(path.read_text(encoding="utf-8"), "old")

    def test_unsafe_report_not_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            with self.assertRaises(lab_preflight.PreflightError):
                lab_preflight.save_capture(path, {"dispatch_allowed": True})
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
