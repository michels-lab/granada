"""Managed profile and legacy migration fixtures: no real application data."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from granada_engine import cli, config, ledger, queue, recovery_profile as profile, state_recovery as recovery
from granada_engine.store import save_json


class RecoveryProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        self.legacy = config.default_config()
        self.legacy["worktree_root"] = str(self.base / "jobs")
        self.dest = self.base / "profile"
        self.vault = self.base / "vault"

    def create(self):
        result = profile.create(self.root, self.legacy, self.dest, self.vault)
        self.assertEqual(result["status"], "profile_ready")
        return config.load(self.root, Path(result["config"]))

    def add(self, cfg, ident):
        doc = ledger.load(self.root, cfg)
        ledger.add_task(doc, task_id=ident, title="fixture " + ident, repository="fixture/app")
        ledger.save(self.root, cfg, doc)

    def test_aliased_managed_anchor_and_binding_are_not_authority(self):
        cfg = self.create()
        state = config.state_dir(self.root, cfg)
        for index, target in enumerate((self.vault / profile.ANCHOR,
                                        state / profile.BINDING,
                                        self.vault / profile.BINDING)):
            alias = self.base / ("alias-" + str(index))
            os.link(target, alias)
            try:
                with self.assertRaises(ValueError):
                    profile.verify(self.root, cfg, self.vault)
                result = profile.status(self.root, cfg)
                self.assertEqual(result["status"], "recovery_required")
                self.assertFalse(result["checkpoint_current"])
                self.assertFalse(result["activation_allowed"])
                self.assertEqual(target.read_bytes(), alias.read_bytes())
            finally:
                alias.unlink()

    def test_equal_byte_binding_replacement_inside_verification_is_held(self):
        cfg=self.create()
        state=config.state_dir(self.root,cfg)
        target=state/profile.BINDING
        raw=target.read_bytes()
        retain=recovery._retain_archive
        def competing(*args,**kwargs):
            result=retain(*args,**kwargs)
            replacement=state/"replacement.tmp"
            replacement.write_bytes(raw)
            replacement.replace(target)
            return result
        with patch.object(recovery,"_retain_archive",side_effect=competing):
            with self.assertRaisesRegex(ValueError,"managed profile identity changed"):
                profile.verify(self.root,cfg,self.vault)
        self.assertEqual(target.read_bytes(),raw)

    def test_live_gate_holds_equal_byte_anchor_replacement_after_chain_read(self):
        cfg=self.create()
        target=self.vault/profile.ANCHOR
        raw=target.read_bytes()
        chain=recovery._generation_chain
        def competing(*args,**kwargs):
            result=chain(*args,**kwargs)
            replacement=self.vault/"replacement.tmp"
            replacement.write_bytes(raw)
            replacement.replace(target)
            return result
        with patch.object(recovery,"_generation_chain",side_effect=competing):
            with self.assertRaisesRegex(ValueError,"managed profile identity changed"):
                ledger.load(self.root,cfg)
        self.assertEqual(target.read_bytes(),raw)

    def test_anchor_does_not_bind_unvalidated_archive_bytes(self):
        cfg = self.create()
        target = next(self.vault.glob("generation-*.json"))
        anchor = self.vault / profile.ANCHOR
        before = anchor.read_bytes()
        target.write_bytes(b'{"invalid": true}')
        with self.assertRaises(ValueError):
            profile.write_anchor(self.vault, target, cfg["recovery_profile_id"],
                                 expected_raw=before, expected_archive_sha256=json.loads(before)["archive_sha256"])
        self.assertEqual(anchor.read_bytes(), before)

    def test_anchor_preimage_change_after_generation_publication_preserved(self):
        cfg = self.create()
        self.add(cfg, "one")
        anchor = self.vault / profile.ANCHOR
        before = anchor.read_bytes()
        publish = recovery._write_generation
        def competing(*args, **kwargs):
            target = publish(*args, **kwargs)
            anchor.write_bytes(before+b" ")
            return target
        with patch.object(recovery, "_write_generation", side_effect=competing):
            with self.assertRaisesRegex(ValueError, "profile preimage changed"):
                recovery.checkpoint(self.root, cfg)
        self.assertEqual(anchor.read_bytes(), before+b" ")
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),2)

    def test_anchor_write_checks_exact_preimage_at_store_boundary(self):
        cfg = self.create()
        self.add(cfg, "one")
        anchor = self.vault / profile.ANCHOR
        before = anchor.read_bytes()
        original = profile.save_json
        def competing(path, payload, **kwargs):
            if path == anchor:
                path.write_bytes(before+b" ")
            return original(path, payload, **kwargs)
        with patch.object(profile, "save_json", side_effect=competing):
            with self.assertRaisesRegex(ValueError, "state preimage changed"):
                recovery.checkpoint(self.root, cfg)
        self.assertEqual(anchor.read_bytes(), before+b" ")
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),2)

    def test_binding_byte_change_during_anchor_publication_prevents_rotation(self):
        cfg = self.create()
        self.add(cfg, "one")
        recovery.checkpoint(self.root, cfg)
        self.add(cfg, "two")
        recovery.checkpoint(self.root, cfg)
        old = list(self.vault.glob("generation-*.json"))
        self.add(cfg, "three")
        binding = self.vault / profile.BINDING
        before = binding.read_bytes()
        write = profile.write_anchor
        def competing(*args, **kwargs):
            raw = write(*args, **kwargs)
            binding.write_bytes(before+b" ")
            return raw
        with patch.object(profile, "write_anchor", side_effect=competing):
            with self.assertRaisesRegex(ValueError, "anchor or binding changed before retention"):
                recovery.checkpoint(self.root, cfg)
        self.assertEqual(binding.read_bytes(),before+b" ")
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),4)
        self.assertTrue(all(path.exists() for path in old))

    def test_private_profile_relaunch_and_checkout_replacement_preserve_state(self):
        cfg = self.create()
        self.assertTrue(cfg["managed_recovery"])
        self.assertTrue(all(not row["enabled"] for row in cfg["providers"]))
        self.add(cfg, "one")
        recovery.checkpoint(self.root, cfg)
        shutil.rmtree(self.root)
        self.root.mkdir()
        with patch.dict(os.environ, {"GRANADA_OLLAMA_URL": "http://127.0.0.1:11434"}):
            reopened = config.load(self.root, self.dest / "config.json")
        self.assertEqual(len(ledger.load(self.root, reopened)["tasks"]), 1)
        self.assertTrue(all(not row["enabled"] for row in reopened["providers"]))
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))), 2)

    def test_all_generations_deleted_never_means_fresh_profile(self):
        cfg = self.create()
        for path in self.vault.glob("generation-*.json"):
            path.unlink()
        before = (self.dest / "state" / "ledger.json").read_bytes()
        with self.assertRaises(ValueError):
            ledger.load(self.root, cfg)
        with self.assertRaises(ValueError):
            recovery.checkpoint(self.root, cfg)
        self.assertEqual((self.dest / "state" / "ledger.json").read_bytes(), before)
        self.assertEqual(list(self.vault.glob("generation-*.json")), [])

    def test_latest_generation_deletion_or_binding_loss_fails_closed(self):
        cfg = self.create()
        self.add(cfg, "one")
        name = recovery.checkpoint(self.root, cfg)["generation"]
        (self.vault / name).unlink()
        with self.assertRaises(ValueError):
            ledger.load(self.root, cfg)
        with self.assertRaises(ValueError):
            recovery.checkpoint(self.root, cfg)

    def test_managed_cannot_be_opened_as_legacy_or_relocated_silently(self):
        cfg = self.create()
        with self.assertRaises(ValueError):
            ledger.load(self.root, {**cfg, "managed_recovery": False, "recovery_vault": None})
        other = self.base / "copy"
        shutil.copytree(self.dest / "state", other)
        with self.assertRaises(ValueError):
            ledger.load(self.root, {**cfg, "state_dir": str(other)})

    def test_interrupted_bootstrap_stays_quarantined_and_cannot_overwrite(self):
        with patch.object(recovery, "_write_generation", side_effect=OSError("fixture disk full")):
            with self.assertRaises(OSError):
                profile.create(self.root, self.legacy, self.dest, self.vault)
        self.assertTrue((self.dest / profile.INITIALIZING).exists())
        self.assertFalse((self.dest / "config.json").exists())
        with self.assertRaises(ValueError):
            config.state_dir(self.root, {**self.legacy, "state_dir": str(self.dest / "state")})
        with self.assertRaises(ValueError):
            profile.create(self.root, self.legacy, self.dest, self.vault)

    def test_bootstrap_late_state_mutation_keeps_initialization_quarantine(self):
        def write(path, payload, **kwargs):
            save_json(path, payload, **kwargs)
            if path == self.dest / "config.json":
                (self.dest / "state" / "ledger.json").write_bytes(b"interrupted")
        with patch.object(profile, "save_json", side_effect=write):
            with self.assertRaises(ValueError):
                profile.create(self.root, self.legacy, self.dest, self.vault)
        self.assertTrue((self.dest / profile.INITIALIZING).exists())
        self.assertEqual((self.dest / "state" / "ledger.json").read_bytes(), b"interrupted")
        with self.assertRaises(ValueError):
            config.state_dir(self.root, {**self.legacy, "state_dir": str(self.dest / "state")})

    def test_migration_late_destination_change_stays_incomplete(self):
        self.add(self.legacy, "one")
        original = ledger.path(self.root, self.legacy).read_bytes()
        preview = profile.migration_preview(self.root, self.legacy)
        restore = recovery._restore_records
        def changed(*args, **kwargs):
            result = restore(*args, **kwargs)
            (self.dest / "data" / "ledger.json").write_bytes(b"changed")
            return result
        with patch.object(recovery, "_restore_records", side_effect=changed):
            with self.assertRaises(ValueError):
                profile.stage_migration(self.root, self.legacy, preview["source_digest"], self.dest)
        self.assertEqual(ledger.path(self.root, self.legacy).read_bytes(), original)
        self.assertEqual(json.loads((self.dest / recovery.REVIEW_MARKER).read_text())["status"], "incomplete")

    def test_migration_equal_byte_replacement_of_source_or_quarantine_is_held(self):
        for kind in ("source", "member", "marker"):
            with self.subTest(kind=kind):
                if kind == "source":
                    self.add(self.legacy, "one")
                source = ledger.path(self.root, self.legacy)
                preview = profile.migration_preview(self.root, self.legacy)
                dest = self.base / ("migration-" + kind)
                original = recovery._restore_records
                def swapped(*args, **kwargs):
                    out = original(*args, **kwargs)
                    target = source if kind == "source" else (
                        dest / "data" / "ledger.json" if kind == "member" else
                        dest / recovery.REVIEW_MARKER)
                    replacement = self.base / "replacement.tmp"
                    replacement.write_bytes(target.read_bytes())
                    replacement.replace(target)
                    return out
                with patch.object(recovery, "_restore_records", side_effect=swapped):
                    with self.assertRaises(ValueError):
                        profile.stage_migration(self.root, self.legacy, preview["source_digest"], dest)
                self.assertEqual(json.loads((dest / recovery.REVIEW_MARKER).read_text())["status"], "incomplete")
                self.assertEqual(len(ledger.load(self.root, self.legacy)["tasks"]), 1)

    def test_migration_marker_equal_byte_swap_at_publication_is_held(self):
        self.add(self.legacy, "one")
        preview = profile.migration_preview(self.root, self.legacy)
        marker = self.dest / recovery.REVIEW_MARKER
        original = profile.save_json
        def swapped(path, payload, **kwargs):
            if path == marker:
                other = self.base / "replacement.tmp"
                other.write_bytes(path.read_bytes())
                other.replace(path)
            return original(path, payload, **kwargs)
        with patch.object(profile, "save_json", side_effect=swapped):
            with self.assertRaisesRegex(ValueError, "preimage changed"):
                profile.stage_migration(self.root, self.legacy, preview["source_digest"], self.dest)
        self.assertEqual(json.loads(marker.read_text())["status"], "incomplete")

    def test_normalized_candidate_equal_byte_replacement_is_held(self):
        self.legacy_queue()
        preview = profile.migration_preview(self.root, self.legacy)
        original = recovery._validate_files
        changed = []
        def swap(records, *args, **kwargs):
            result = original(records, *args, **kwargs)
            candidate = self.dest / "normalized" / "queue.json"
            if candidate.exists() and not changed:
                other = self.base / "replacement.tmp"
                other.write_bytes(candidate.read_bytes())
                other.replace(candidate)
                changed.append(True)
            return result
        with patch.object(recovery, "_validate_files", side_effect=swap):
            with self.assertRaises(ValueError):
                profile.stage_migration(self.root, self.legacy, preview["source_digest"], self.dest)
        self.assertTrue(changed)
        self.assertEqual(json.loads((self.dest / recovery.REVIEW_MARKER).read_text())["status"], "incomplete")

    def test_normalization_extra_member_keeps_migration_incomplete(self):
        source = self.legacy_queue()
        before = source.read_bytes()
        preview = profile.migration_preview(self.root, self.legacy)
        def write(path, payload, **kwargs):
            save_json(path, payload, **kwargs)
            if path.parent.name == "normalized":
                (path.parent / "unexpected.json").write_text("{}", encoding="utf-8")
        with patch.object(profile, "save_json", side_effect=write):
            with self.assertRaises(ValueError):
                profile.stage_migration(self.root, self.legacy, preview["source_digest"], self.dest)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(json.loads((self.dest / recovery.REVIEW_MARKER).read_text())["status"], "incomplete")

    def test_legacy_preview_and_stage_are_exact_and_nonactivating(self):
        self.add(self.legacy, "old")
        source = ledger.path(self.root, self.legacy)
        before = source.read_bytes()
        with self.assertRaises(ValueError):
            profile.create(self.root, self.legacy, self.dest, self.vault)
        preview = profile.migration_preview(self.root, self.legacy)
        self.assertEqual(preview["status"], "migration_review_available")
        stage = profile.stage_migration(self.root, self.legacy, preview["source_digest"], self.dest)
        self.assertEqual(stage["status"], "migration_review_ready")
        self.assertFalse(stage["activation_allowed"])
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual((self.dest / "data" / "ledger.json").read_bytes(), before)
        with self.assertRaises(ValueError):
            ledger.load(self.root, {**self.legacy, "state_dir": str(self.dest / "data")})

    def legacy_queue(self):
        self.add(self.legacy, "one")
        source = queue.path(self.root, self.legacy)
        row = queue.make_item(item_id="unrelated", title="legacy item", repository="fixture/other", brief="legacy")
        row.pop("fingerprint")
        row.pop("depends_on")
        save_json(source, {"version": 1, "items": [row]})
        return source

    def test_legacy_queue_v1_migrates_only_in_quarantined_projection(self):
        source = self.legacy_queue()
        original = source.read_bytes()
        preview = profile.migration_preview(self.root, self.legacy)
        self.assertEqual(preview["source_queue_version"], 1)
        self.assertEqual(preview["candidate_queue_version"], 2)
        result = profile.stage_migration(self.root, self.legacy, preview["source_digest"], self.dest)
        self.assertEqual(result["status"], "migration_review_ready")
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual((self.dest / "data" / "queue.json").read_bytes(), original)
        normalized = json.loads((self.dest / "normalized" / "queue.json").read_text())
        self.assertEqual(normalized["version"], 2)
        self.assertEqual(normalized["items"][0]["depends_on"], [])
        self.assertEqual(normalized["items"][0]["fingerprint"],
                         queue.fingerprint("fixture/other", "legacy item"))
        self.assertFalse(result["activation_allowed"])
        self.assertEqual(queue.load(self.root, self.legacy), normalized)

    def test_unsupported_queue_version_never_initializes_or_stages(self):
        source = self.legacy_queue()
        doc = json.loads(source.read_text())
        doc["version"] = 3
        save_json(source, doc)
        before = source.read_bytes()
        with self.assertRaises(ValueError):
            profile.migration_preview(self.root, self.legacy)
        with self.assertRaises(ValueError):
            profile.stage_migration(self.root, self.legacy, "0" * 64, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertEqual(source.read_bytes(), before)

    def test_interrupted_legacy_normalization_never_marked_ready(self):
        source = self.legacy_queue()
        before = source.read_bytes()
        preview = profile.migration_preview(self.root, self.legacy)
        def write(path, payload, **kwargs):
            if path.parent.name == "normalized":
                raise OSError("fixture disk full")
            save_json(path, payload, **kwargs)
        with patch.object(profile, "save_json", side_effect=write):
            with self.assertRaises(OSError):
                profile.stage_migration(self.root, self.legacy, preview["source_digest"], self.dest)
        marker = json.loads((self.dest / recovery.REVIEW_MARKER).read_text())
        self.assertEqual(marker["status"], "incomplete")
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual((self.dest / "data" / "queue.json").read_bytes(), before)

    def test_stale_preview_and_unknown_inventory_refuse_staging(self):
        self.add(self.legacy, "one")
        preview = profile.migration_preview(self.root, self.legacy)
        self.add(self.legacy, "two")
        with self.assertRaises(ValueError):
            profile.stage_migration(self.root, self.legacy, preview["source_digest"], self.dest)
        self.assertFalse(self.dest.exists())
        unknown = ledger.path(self.root, self.legacy).parent / "unclassified-runtime.json"
        unknown.write_text("private state", encoding="utf-8")
        preview = profile.migration_preview(self.root, self.legacy)
        self.assertEqual(preview["excluded_count"], 1)
        self.assertNotIn("private state", json.dumps(preview))
        with self.assertRaises(ValueError):
            profile.stage_migration(self.root, self.legacy, preview["source_digest"], self.dest)
        self.assertFalse(self.dest.exists())

    def test_anchor_write_failure_after_publication_is_reconciled(self):
        cfg = self.create()
        self.add(cfg, "one")
        with patch.object(profile, "write_anchor", side_effect=OSError("fixture failure")):
            with self.assertRaises(OSError):
                recovery.checkpoint(self.root, cfg)
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))), 2)
        self.assertEqual(len(ledger.load(self.root, cfg)["tasks"]), 1)
        recovered = recovery.checkpoint(self.root, cfg)
        self.assertEqual(recovered["status"], "unchanged")
        self.assertEqual(profile.verify(self.root, cfg, self.vault)["generation"], recovered["generation"])

    def test_late_archive_change_during_anchor_write_prevents_rotation(self):
        cfg = self.create()
        self.add(cfg, "one")
        recovery.checkpoint(self.root, cfg)
        self.add(cfg, "two")
        recovery.checkpoint(self.root, cfg)
        old = sorted(self.vault.glob("generation-*.json"))
        self.assertEqual(len(old), 3)
        self.add(cfg, "three")
        write = profile.write_anchor
        def late_change(*args, **kwargs):
            write(*args, **kwargs)
            old[0].write_bytes(old[0].read_bytes() + b" ")
        with patch.object(profile, "write_anchor", side_effect=late_change):
            with self.assertRaisesRegex(ValueError, "generation chain changed before retention"):
                recovery.checkpoint(self.root, cfg)
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))), 4)
        self.assertTrue(all(path.is_file() for path in old))

    def test_equal_byte_archive_replacement_during_anchor_write_prevents_rotation(self):
        cfg=self.create()
        self.add(cfg,"one")
        recovery.checkpoint(self.root,cfg)
        self.add(cfg,"two")
        recovery.checkpoint(self.root,cfg)
        old=sorted(self.vault.glob("generation-*.json"))
        self.add(cfg,"three")
        before=old[0].read_bytes()
        write=profile.write_anchor
        def competing(*args,**kwargs):
            raw=write(*args,**kwargs)
            replacement=self.vault/"replacement.tmp"
            replacement.write_bytes(before)
            replacement.replace(old[0])
            return raw
        with patch.object(profile,"write_anchor",side_effect=competing):
            with self.assertRaisesRegex(ValueError,"generation chain changed"):
                recovery.checkpoint(self.root,cfg)
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),4)
        self.assertTrue(all(path.exists() for path in old))
        self.assertEqual(old[0].read_bytes(),before)

    def test_checkpoint_plan_distinguishes_dirty_and_published_state(self):
        cfg=self.create()
        self.assertEqual(profile.status(self.root,cfg)["checkpoint_plan"]["action"],"none")
        self.add(cfg,"one")
        dirty=profile.status(self.root,cfg)["checkpoint_plan"]
        self.assertEqual(dirty["action"],"checkpoint_current_state")
        self.assertGreater(dirty["changed_records"],0)
        self.assertFalse(dirty["latest_matches_primary"])
        with patch.object(profile,"write_anchor",side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                recovery.checkpoint(self.root,cfg)
        plan=profile.status(self.root,cfg)["checkpoint_plan"]
        self.assertEqual(plan["action"],"reconcile_published_checkpoint")
        self.assertEqual(plan["unanchored_generations"],1)
        self.assertTrue(plan["latest_matches_primary"])
        self.assertFalse(plan["automatic_retry_allowed"])
        recovery.checkpoint(self.root,cfg)
        self.assertEqual(profile.status(self.root,cfg)["checkpoint_plan"]["action"],"none")

    def test_recovery_plan_prioritizes_pending_schedule_over_replay(self):
        paths=[Path("initial"),Path("published")]
        for status in ("schedule_pending_review","schedule_invalid","schedule_clock_review"):
            plan=profile.checkpoint_plan(paths,{"generation":"initial"},{"ledger":b"current"},
                                         {"ledger":b"current"},schedule=status)
            self.assertEqual(plan["action"],"review_schedule")
            self.assertEqual(plan["unanchored_generations"],1)
            self.assertFalse(plan["automatic_retry_allowed"])
        plan=profile.checkpoint_plan(paths,{"generation":"initial"},{"ledger":b"current"},
                                    {"ledger":b"current"},schedule="schedule_ready")
        self.assertEqual(plan["action"],"reconcile_published_checkpoint")

    def test_profile_status_withholds_plan_on_equal_byte_replacement(self):
        cfg=self.create()
        state=config.state_dir(self.root,cfg)
        source=state/"ledger.json"
        original=source.read_bytes()
        project=profile.checkpoint_plan
        def competing(*args,**kwargs):
            plan=project(*args,**kwargs)
            temp=state/"replacement.tmp"
            temp.write_bytes(original)
            temp.replace(source)
            return plan
        with patch.object(profile,"checkpoint_plan",side_effect=competing):
            result=profile.status(self.root,cfg)
        self.assertEqual(result["status"],"recovery_required")
        self.assertNotIn("checkpoint_plan",result)
        self.assertFalse(result["checkpoint_current"])

    def test_late_anchor_corruption_prevents_rotation(self):
        cfg = self.create()
        self.add(cfg, "one")
        recovery.checkpoint(self.root, cfg)
        self.add(cfg, "two")
        recovery.checkpoint(self.root, cfg)
        old = list(self.vault.glob("generation-*.json"))
        self.add(cfg, "three")
        write = profile.write_anchor
        def corrupt(*args, **kwargs):
            write(*args, **kwargs)
            marker = self.vault / profile.ANCHOR
            doc = json.loads(marker.read_bytes())
            doc["archive_sha256"] = "f" * 64
            save_json(marker, doc)
        with patch.object(profile, "write_anchor", side_effect=corrupt):
            with self.assertRaises(ValueError):
                recovery.checkpoint(self.root, cfg)
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))), 4)
        self.assertTrue(all(path.is_file() for path in old))

    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--root", str(self.root), "--config", str(self.dest / "config.json"), *args])
        return code, out.getvalue(), err.getvalue()

    def test_checkpoint_debt_blocks_next_mutation_until_explicit_reconciliation(self):
        cfg = self.create()
        self.assertEqual(profile.status(self.root, cfg)["status"], "baseline_only")
        with patch.object(recovery, "checkpoint", side_effect=OSError("fixture disk full")):
            code, _, err = self.invoke("ledger", "add", "--id", "one", "--title", "one",
                                       "--repository", "fixture/app")
        self.assertEqual(code, 2)
        self.assertIn("do not replay", err)
        self.assertEqual(profile.status(self.root, cfg)["status"], "checkpoint_pending")
        code, _, err = self.invoke("ledger", "add", "--id", "two", "--title", "two",
                                   "--repository", "fixture/app")
        self.assertEqual(code, 1)
        self.assertIn("checkpoint_pending", err)
        self.assertEqual(len(ledger.load(self.root, cfg)["tasks"]), 1)
        self.assertEqual(self.invoke("state-recovery", "checkpoint")[0], 0)
        self.assertEqual(profile.status(self.root, cfg)["status"], "protected")
        self.assertEqual(self.invoke("ledger", "add", "--id", "two", "--title", "two",
                                     "--repository", "fixture/app")[0], 0)
        self.assertEqual(len(ledger.load(self.root, cfg)["tasks"]), 2)

    def test_managed_promotion_recovery_can_clear_intent_without_new_dispatch(self):
        from granada_engine import promotion_tx as tx
        cfg = self.create()
        self.assertEqual(self.invoke("ledger", "add", "--id", "one", "--title", "one",
                                     "--repository", "fixture/app")[0], 0)
        from test_granada_promotion_tx import assert_publication_preimage
        def write(path, payload, **kwargs):
            assert_publication_preimage(self,path,kwargs)
            if path == ledger.path(self.root, cfg):
                raise OSError("fixture interrupted ledger")
            return save_json(path, payload, **kwargs)
        with patch.object(tx, "save_json", side_effect=write):
            self.assertEqual(self.invoke("ledger", "promote", "--limit", "1")[0], 1)
        self.assertEqual(profile.status(self.root, cfg)["status"], "promotion_pending")
        self.assertEqual(self.invoke("ledger", "recover-promotion")[0], 0)
        self.assertEqual(profile.status(self.root, cfg)["status"], "protected")
        self.assertEqual(len(queue.load(self.root, cfg)["items"]), 1)
        self.assertEqual(queue.load(self.root, cfg)["items"][0]["state"], "pending")

    def test_manual_token_or_credential_is_rejected_before_managed_write(self):
        cfg = self.create()
        self.assertEqual(self.invoke("ledger", "add", "--id", "one", "--title", "one",
                                     "--repository", "fixture/app")[0], 0)
        before = ledger.path(self.root, cfg).read_bytes()
        self.assertEqual(self.invoke("ledger", "lease", "--id", "one", "--worker", "w1")[0], 1)
        doc = ledger.load(self.root, cfg)
        doc["tasks"][0]["password"] = "fixture-private"
        with self.assertRaises(ValueError):
            ledger.save(self.root, cfg, doc)
        self.assertEqual(ledger.path(self.root, cfg).read_bytes(), before)
        self.assertEqual(profile.status(self.root, cfg)["status"], "protected")

    def test_unclassified_state_is_not_certified_or_checkpointed(self):
        cfg = self.create()
        self.assertEqual(self.invoke("ledger", "add", "--id", "one", "--title", "one",
                                     "--repository", "fixture/app")[0], 0)
        private = self.dest / "state" / "unclassified-runtime.json"
        private.write_text("private-journal", encoding="utf-8")
        result = profile.status(self.root, cfg)
        self.assertEqual(result["status"], "inventory_review_required")
        self.assertEqual(result["unclassified_count"], 1)
        self.assertNotIn("private-journal", json.dumps(result))
        with self.assertRaises(ValueError):
            recovery.checkpoint(self.root, cfg)
        self.assertEqual(private.read_text(encoding="utf-8"), "private-journal")

    def test_profile_operation_guard_blocks_second_cli_writer(self):
        cfg = self.create()
        with profile.operation(self.root, cfg):
            self.assertEqual(self.invoke("ledger", "add", "--id", "one", "--title", "one",
                                         "--repository", "fixture/app")[0], 1)
        self.assertEqual(ledger.load(self.root, cfg)["tasks"], [])

    def test_actual_process_exit_after_ledger_commit_blocks_replay(self):
        import subprocess
        import sys
        cfg = self.create()
        code = ("import os,sys; from granada_engine import cli,state_recovery as r; "
                "r.checkpoint=lambda *a,**k: os._exit(24); "
                "cli.main(['--root',sys.argv[1],'--config',sys.argv[2],"
                "'ledger','add','--id','one','--title','one','--repository','fixture/app'])")
        child = subprocess.run([sys.executable, "-B", "-c", code, str(self.root),
                                str(self.dest / "config.json")], timeout=30,
                               capture_output=True,
                               env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent)))
        self.assertEqual(child.returncode, 24, child.stderr)
        self.assertEqual(profile.status(self.root, cfg)["status"], "checkpoint_pending")
        self.assertEqual(len(ledger.load(self.root, cfg)["tasks"]), 1)
        self.assertEqual(self.invoke("ledger", "add", "--id", "two", "--title", "two",
                                     "--repository", "fixture/app")[0], 1)
        self.assertEqual(self.invoke("state-recovery", "checkpoint")[0], 0)
        self.assertEqual(self.invoke("ledger", "add", "--id", "two", "--title", "two",
                                     "--repository", "fixture/app")[0], 0)
        self.assertEqual(len(ledger.load(self.root, cfg)["tasks"]), 2)

    def test_managed_profile_direct_engine_and_control_calls_are_held(self):
        from granada_engine import engine, control
        cfg = self.create()
        before = {p: p.read_bytes() for p in self.dest.rglob("*") if p.is_file()}
        instance = engine.Engine(self.root, cfg, adapters=[])
        for operation in (lambda: instance.run(max_ticks=1), instance.tick,
                          lambda: instance.request("running")):
            with self.assertRaises(engine.EngineError):
                operation()
        with self.assertRaises(control.ControlError):
            control.request_action(self.root, cfg, action="resume")
        calls = []
        with self.assertRaises(control.ControlError):
            control.consume(self.root, cfg, calls.append)
        with self.assertRaises(control.ControlError):
            control.drain(self.root, cfg)
        self.assertEqual(calls, [])
        self.assertEqual(control.status(self.root, cfg)["actions"], [])
        self.assertEqual({p: p.read_bytes() for p in self.dest.rglob("*") if p.is_file()}, before)

    def test_profile_status_exit_code_differentiates_held_from_verified(self):
        cfg = self.create()
        code, out, _ = self.invoke("state-recovery", "profile-status")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "baseline_only")
        (self.vault / profile.ANCHOR).unlink()
        code, out, _ = self.invoke("state-recovery", "profile-status")
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["status"], "recovery_required")

    def test_managed_configuration_cannot_enable_provider_or_publication(self):
        cfg = self.create()
        cfg["providers"][0]["enabled"] = True
        cfg["github"]["publish"] = "lifecycle"
        self.assertTrue(any("disabled" in x for x in config.validate(cfg)))
        self.assertTrue(any("cannot publish" in x for x in config.validate(cfg)))

    def test_duplicate_config_keys_are_not_silently_accepted(self):
        cfg = self.create()
        path = self.dest / "config.json"
        raw = path.read_text(encoding="utf-8")
        path.write_text(raw.replace('"managed_recovery": true', '"managed_recovery": true, "managed_recovery": false'), encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            config.load(self.root, path)


if __name__ == "__main__":
    unittest.main()
