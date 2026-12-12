"""Capture output behavior: no real host, no network."""
import io
from concurrent.futures import ThreadPoolExecutor
import json
import hashlib
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from granada_engine import (cli, lab_preflight, local_diagnostics,
    lab_provider_review, lab_evidence_review, orca_capture_review, store)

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
            with patch.object(store.os, "fsync", side_effect=OSError("fixture failure")):
                with self.assertRaises(OSError):
                    lab_preflight.save_capture(path, REPORT)
            self.assertFalse(path.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_capture_publication_retires_alias_and_refuses_collapsed_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "capture.json"
            with self.assertRaises(ValueError):
                lab_preflight.save_capture(path, {"dispatch_allowed": False, 1: 1, "1": 2})
            self.assertFalse(path.exists())
            lab_preflight.save_capture(path, REPORT)
            self.assertEqual(path.stat().st_nlink, 1)
            self.assertEqual(list(Path(tmp).iterdir()), [path])

    def test_capture_publication_preserves_replaced_staging_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "capture.json"
            original = root / "original-stage"
            actual_link = os.link
            def swapped(src, dst):
                src = Path(src)
                src.rename(original)
                src.write_bytes(b"foreign")
                actual_link(src, dst)
            with patch.object(store.os, "link", side_effect=swapped):
                with self.assertRaises(ValueError):
                    lab_preflight.save_capture(path, REPORT)
            self.assertEqual(json.loads(original.read_bytes()), REPORT)
            self.assertEqual(path.read_bytes(), b"foreign")
            self.assertEqual(path.stat().st_nlink, 2)
            self.assertEqual(len(list(root.glob(".granada-capture-*.tmp"))), 1)

    def test_capture_failure_never_cleans_replaced_staging_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "capture.json"
            original = root / "original-stage"
            # On Windows an open file may not be renameable; an extra link
            # reproduces the ambiguous ownership without renaming the handle.
            def ambiguous_failure(fd):
                stage = next(root.glob(".granada-capture-*.tmp"))
                os.link(stage, original)
                raise OSError("synthetic flush failure with alias")
            with patch.object(store.os, "fsync", side_effect=ambiguous_failure):
                with self.assertRaises(OSError):
                    lab_preflight.save_capture(path, REPORT)
            self.assertFalse(path.exists())
            self.assertEqual(original.stat().st_nlink, 2)
            self.assertEqual(len(list(root.glob(".granada-capture-*.tmp"))), 1)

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


    def test_known_capture_output_respects_reader_limit_before_publication(self):
        from granada_engine import lab_provider_probe
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for module,mode in ((lab_provider_probe,"development_provider_observation"),
                                (lab_provider_probe,"development_local_provider_observation"),
                                (local_diagnostics,"development_local_observer"),
                                (lab_evidence_review,"development_lab_preflight")):
                report={"mode":mode,"dispatch_allowed":False,"note":"á"}
                raw=(json.dumps(report,indent=2,ensure_ascii=False)+"\n").encode("utf-8")
                path=root/"report.json"
                with patch.object(module,"MAX_BYTES",len(raw)-1):
                    with self.assertRaises(ValueError):
                        lab_preflight.save_capture(path,report)
                    self.assertEqual(list(root.iterdir()),[])
                with patch.object(module,"MAX_BYTES",len(raw)):
                    lab_preflight.save_capture(path,report)
                self.assertEqual(path.read_bytes(),raw)
                path.unlink()

    def test_standalone_orca_captures_use_exact_reader_bound(self):
        from granada_engine import capture_io
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "capture.json"
            for mode in ("development_diagnostics", "development_local_diagnostics"):
                report = {"mode":mode, "dispatch_allowed":False, "note":"á"}
                raw = (json.dumps(report,indent=2,ensure_ascii=False)+"\n").encode("utf-8")
                with patch.object(orca_capture_review,"MAX_CAPTURE_BYTES",len(raw)-1):
                    with self.assertRaises(ValueError):
                        capture_io.publish(path,report)
                    self.assertFalse(path.exists())
                with patch.object(orca_capture_review,"MAX_CAPTURE_BYTES",len(raw)):
                    capture_io.publish(path,report)
                    self.assertEqual(path.read_bytes(),raw)
                path.unlink()

    def test_unsafe_report_not_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            with self.assertRaises(lab_preflight.PreflightError):
                lab_preflight.save_capture(path, {"dispatch_allowed": True})
            self.assertFalse(path.exists())


class CaptureReadIdentityTests(unittest.TestCase):
    def assert_rejected(self, path):
        for review in (local_diagnostics.review_file, lab_provider_review.review_file,
                       lab_evidence_review.review_file):
            with self.subTest(review=review.__module__):
                result = review(path)
                self.assertFalse(result["dispatch_allowed"])
                self.assertNotIn("sha256", result)
                self.assertTrue(any("unreadable_or_oversized" in code
                                    for code in result["findings"]))
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(orca_capture_review.main([str(path)]), 2)
        self.assertIn("invalid_report", json.loads(output.getvalue())["findings"])

    def test_all_review_entrypoints_refuse_hardlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.json"
            alias = Path(tmp) / "report.json"
            source.write_bytes(b"{}")
            os.link(source, alias)
            self.assert_rejected(alias)
            self.assertEqual(source.read_bytes(), b"{}")
            self.assertEqual(source.stat().st_nlink, 2)

    def test_all_review_entrypoints_refuse_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.json"
            alias = Path(tmp) / "report.json"
            source.write_bytes(b"{}")
            try:
                alias.symlink_to(source)
            except OSError:
                self.skipTest("symlink creation not available")
            self.assert_rejected(alias)
            self.assertEqual(source.read_bytes(), b"{}")

    def test_missing_or_directory_not_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assert_rejected(Path(tmp) / "missing.json")
            self.assert_rejected(Path(tmp))

    def test_identical_bytes_from_different_open_file_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            foreign = Path(tmp) / "foreign.json"
            path.write_bytes(b"{}")
            foreign.write_bytes(b"{}")
            original = os.open
            def redirected(p, *args, **kwargs):
                return original(foreign if p == path else p, *args, **kwargs)
            with patch.object(os, "open", side_effect=redirected):
                self.assert_rejected(path)

    def test_valid_independent_bytes_are_hashed_even_if_schema_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            raw = b"{}"
            path.write_bytes(raw)
            for review in (local_diagnostics.review_file, lab_provider_review.review_file,
                           lab_evidence_review.review_file):
                result = review(path)
                self.assertEqual(result["sha256"], hashlib.sha256(raw).hexdigest())
                self.assertFalse(result["dispatch_allowed"])
            self.assertEqual(store.read_existing_bytes(path, 2), raw)
            with self.assertRaises(ValueError):
                store.read_existing_bytes(path, 1)


    def test_review_rejects_equal_bytes_from_replaced_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/"report.json"
            foreign=root/"replacement.json"
            for module in (local_diagnostics,lab_provider_review,lab_evidence_review,orca_capture_review):
                path.write_bytes(b"{}")
                foreign.write_bytes(b"{}")
                original=module.review
                def replaced(doc,**kwargs):
                    result=original(doc,**kwargs)
                    if doc is not None:
                        os.replace(foreign,path)
                    return result
                with patch.object(module,"review",side_effect=replaced):
                    if module is orca_capture_review:
                        with redirect_stdout(io.StringIO()) as output:
                            self.assertEqual(module.main([str(path)]),2)
                        result=json.loads(output.getvalue())
                        self.assertIn("invalid_report",result["findings"])
                    else:
                        result=module.review_file(path)
                        self.assertTrue(any("unreadable_or_oversized" in x for x in result["findings"]))
                        self.assertNotIn("sha256",result)
                    self.assertFalse(result["dispatch_allowed"])
                self.assertEqual(path.read_bytes(),b"{}")

    def test_review_rejects_changed_bytes_and_withholds_old_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"report.json"
            for module in (local_diagnostics,lab_provider_review,lab_evidence_review):
                path.write_bytes(b"{}")
                original=module.review
                def changed(doc,**kwargs):
                    result=original(doc,**kwargs)
                    if doc is not None:
                        path.write_bytes(b'{"foreign":true}')
                    return result
                with patch.object(module,"review",side_effect=changed):
                    result=module.review_file(path)
                self.assertNotIn("sha256",result)
                self.assertFalse(result["dispatch_allowed"])
                self.assertEqual(path.read_bytes(),b'{"foreign":true}')

    def test_duplicate_key_not_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            path.write_bytes(b'{"schema":1,"schema":2}')
            self.assert_rejected(path)


if __name__ == "__main__":
    unittest.main()
