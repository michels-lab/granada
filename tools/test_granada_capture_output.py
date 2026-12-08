"""Capture output behavior: no real host, no network."""
import io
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
