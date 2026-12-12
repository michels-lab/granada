"""Progress persistence uses one strict contract with or without a vault."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from granada_engine import progress, state_recovery, store


class ProgressPersistenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = {"state_dir": "state"}
        self.path = progress.ledger_path(self.root, self.config)
        self.path.parent.mkdir()

    def test_legacy_and_vault_read_and_write_share_strict_validation(self):
        bad_rows = (
            b'{"event":"ok"}\nnot-json\n',
            b'{"event":"x","event":"y"}\n',
            b'{"event":"x","number":NaN}\n',
            b'{"event":"x"}\n{"event":',
            b'[]\n',
            b'{"missing":"event"}\n',
        )
        for vault in (False, True):
            config = dict(self.config, **({"recovery_vault": "fixture"} if vault else {}))
            with patch.object(state_recovery, "require_primary"):
                for raw in bad_rows:
                    with self.subTest(vault=vault, raw=raw):
                        self.path.write_bytes(raw)
                        with self.assertRaises(state_recovery.RecoveryError):
                            progress.history(self.root, config)
                        with self.assertRaises(state_recovery.RecoveryError):
                            progress.record(self.root, config, "next")
                        self.assertEqual(self.path.read_bytes(), raw)

    def test_new_invalid_event_does_not_create_journal(self):
        with self.assertRaises(state_recovery.RecoveryError):
            progress.record(self.root, self.config, None)
        self.assertFalse(self.path.exists())

    def test_no_vault_writer_respects_checkpoint_guard(self):
        with store.try_file_lock(self.path.with_suffix(".lock")):
            with self.assertRaises(store.LockHeldError):
                progress.record(self.root, self.config, "next")
        self.assertFalse(self.path.exists())

    def test_changed_valid_preimage_not_appended(self):
        progress.record(self.root, self.config, "original")
        replacement = b'{"event":"replacement"}\n'
        actual_append = store.append_jsonl

        def change(path, payload, **kwargs):
            path.write_bytes(replacement)
            return actual_append(path, payload, **kwargs)

        with patch.object(progress, "append_jsonl", side_effect=change):
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                progress.record(self.root, self.config, "next")
        self.assertEqual(self.path.read_bytes(), replacement)

    def test_new_and_existing_empty_preimages_are_distinct(self):
        self.path.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "preimage changed"):
            store.append_jsonl(self.path, {"event": "next"}, expected_raw=None)
        self.assertEqual(self.path.read_bytes(), b"")
        store.append_jsonl(self.path, {"event": "next"}, expected_raw=b"")
        self.assertEqual(progress.history(self.root, self.config), [{"event": "next"}])

    def test_round_trip_compatible_with_recovery_and_bounded_history(self):
        first = progress.record(self.root, self.config, "first", detail="á")
        last = progress.record(self.root, self.config, "last")
        self.assertEqual(state_recovery.validate_progress(self.path.read_bytes()), [first, last])
        self.assertEqual(progress.history(self.root, self.config, 1), [last])
        self.assertEqual(progress.history(self.root, self.config, 0), [])

    def test_alias_and_oversize_never_appear_as_empty_history(self):
        other = self.path.with_name("other.jsonl")
        other.write_bytes(b'{"event":"original"}\n')
        import os
        os.link(other, self.path)
        with self.assertRaises(ValueError):
            progress.history(self.root, self.config)
        with self.assertRaises(ValueError):
            progress.record(self.root, self.config, "next")
        self.path.unlink()
        self.path.write_bytes(b"x" * 128)
        with patch.object(progress, "MAX_STATE_BYTES", 64):
            with self.assertRaises(ValueError):
                progress.history(self.root, self.config)
        self.assertEqual(other.read_bytes(), b'{"event":"original"}\n')


if __name__ == "__main__":
    unittest.main()
