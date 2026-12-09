"""Registered external runtime backup fixtures. No external worker or provider."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from granada_engine import config, recovery_profile as profile, state_recovery as r
from granada_engine import external_journals as ext, runtime_journals as j
from granada_engine.store import save_json, try_file_lock
from test_granada_runtime_recovery import watch_doc


class ExternalRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        legacy = config.default_config()
        legacy["worktree_root"] = str(self.base / "jobs")
        self.vault = self.base / "vault"
        made = profile.create(self.root, legacy, self.base/"profile", self.vault)
        self.cfg = config.load(self.root, Path(made["config"]))
        self.source = self.base / "runtime"
        self.source.mkdir(mode=0o700)
        save_json(self.source/j.WATCH, watch_doc())
        self.ident = "a"*32

    def register(self, source=None, ident=None):
        source = source or self.source
        preview = j.external_preview(self.root, self.cfg, source)
        self.cfg["external_recovery_sources"].append({"id": ident or self.ident,
            "path": str(source), "initial_digest": preview["source_digest"]})

    def checkpoint(self):
        return r.checkpoint(self.root, self.cfg)["generation"]

    def test_registered_source_roundtrip_two_generations_no_private_inputs(self):
        (self.source/"manifest.json").write_text("private credentials",encoding="utf-8")
        self.register()
        first = self.checkpoint()
        save_json(self.source/j.WATCH,watch_doc(2))
        second = self.checkpoint()
        self.assertNotEqual(first, second)
        records = r._decode(self.vault/second,self.cfg["recovery_profile_id"])
        prefix = "external/"+self.ident+"/"
        self.assertEqual(records[prefix+j.WATCH],(self.source/j.WATCH).read_bytes())
        self.assertNotIn(prefix+"manifest.json",records)
        binding = json.loads(records[prefix+ext.BINDING])
        self.assertNotIn(str(self.source),json.dumps(binding))
        review=self.base/"review"
        r.restore_review(self.root,self.cfg,second,review)
        self.assertEqual((review/"data"/prefix/j.WATCH).read_bytes(),records[prefix+j.WATCH])
        self.assertTrue((review/r.REVIEW_MARKER).exists())
        result=profile.status(self.root,self.cfg)
        self.assertTrue(result["checkpoint_current"])
        self.assertEqual(result["status"],"runtime_review_required")
        self.assertEqual(result["external_source_count"],1)
        self.assertEqual(r.preview(self.root,self.cfg,second)["external"]["matching"],2)

    def test_new_source_digest_must_match_before_first_generation(self):
        self.register()
        save_json(self.source/j.WATCH,watch_doc(2))
        before=list(self.vault.glob("generation-*.json"))
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertEqual(list(self.vault.glob("generation-*.json")),before)

    def test_external_removal_config_omission_and_rollback_held(self):
        self.register()
        name=self.checkpoint()
        original=copy.deepcopy(self.cfg)
        self.cfg["external_recovery_sources"]=[]
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.cfg=original
        save_json(self.source/j.WATCH,watch_doc(2))
        name=self.checkpoint()
        save_json(self.source/j.WATCH,watch_doc())
        with self.assertRaises(ValueError):
            self.checkpoint()
        (self.source/j.WATCH).unlink()
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/name).exists())

    def test_rebinding_and_overlap_rejected(self):
        self.register()
        self.checkpoint()
        other=self.base/"other"
        other.mkdir(mode=0o700)
        save_json(other/j.WATCH,watch_doc())
        self.cfg["external_recovery_sources"][0]["path"]=str(other)
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.cfg["external_recovery_sources"][0]["path"]=str(self.source)
        self.cfg["external_recovery_sources"].append({"id":"b"*32,"path":str(self.source),
                                                    "initial_digest":"c"*64})
        with self.assertRaises(ValueError):
            self.checkpoint()

    def test_guard_busy_and_export_destination_source_are_refused(self):
        self.register()
        name=self.checkpoint()
        with try_file_lock(self.source/"request-watch.json.owner.guard"):
            with self.assertRaises(RuntimeError):
                self.checkpoint()
        with self.assertRaises(ValueError):
            r.export_generation(self.root,self.cfg,name,self.source)

    def test_invalid_external_member_paths_and_incomplete_group(self):
        self.register()
        name=self.checkpoint()
        records=r._decode(self.vault/name,self.cfg["recovery_profile_id"])
        key="external/"+self.ident+"/"+ext.BINDING
        bad=dict(records)
        bad.pop(key)
        with self.assertRaises(ValueError):
            r._validate_files(bad)
        bad=dict(records)
        bad["external/"+self.ident+"/../ledger.json"]=b"{}"
        with self.assertRaises(ValueError):
            r._validate_files(bad)

    def test_read_only_source_plan_and_runtime_status(self):
        from granada_engine import cli
        import contextlib
        import io
        cfgpath=self.base/"profile"/"config.json"
        original=cfgpath.read_bytes()
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            code=cli.main(["--root",str(self.root),"--config",str(cfgpath),
                           "state-recovery","runtime-source-plan","--source",str(self.source)])
        self.assertEqual(code,0)
        plan=json.loads(out.getvalue())
        self.assertFalse(plan["registered"])
        self.assertNotIn(str(self.source),out.getvalue())
        self.assertEqual(cfgpath.read_bytes(),original)
        self.cfg["external_recovery_sources"]=[{"id":plan["source_id"],"path":str(self.source),
                                               "initial_digest":plan["initial_digest"]}]
        self.checkpoint()
        status=j.read_projection(self.root,self.cfg)
        self.assertEqual(status["external_source_count"],1)
        self.assertEqual(status["external_journal_count"],1)
        self.assertEqual(status["status"],"runtime_review_required")
        self.assertFalse(status["dispatch_allowed"])

    def test_bounded_checkpoint_series_rotates_only_verified_changes(self):
        self.register()
        called=[]
        def pause(seconds):
            called.append(seconds)
            save_json(self.source/j.WATCH,watch_doc(len(called)+1))
        result=r.checkpoint_series(self.root,self.cfg,samples=4,interval=15,sleep=pause)
        self.assertEqual(result["status"],"series_complete")
        self.assertEqual(result["completed"],4)
        self.assertEqual(result["new_generations"],4)
        self.assertEqual(called,[15,15,15])
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),3)
        result=r.checkpoint_series(self.root,self.cfg,samples=1)
        self.assertEqual(result["unchanged"],1)
        self.assertFalse(result["dispatch_allowed"])

    def test_checkpoint_series_stops_on_missing_source_without_retry(self):
        self.register()
        called=[]
        def pause(seconds):
            called.append(seconds)
            (self.source/j.WATCH).unlink()
        result=r.checkpoint_series(self.root,self.cfg,samples=4,interval=15,sleep=pause)
        self.assertEqual(result["status"],"series_held")
        self.assertEqual(result["completed"],1)
        self.assertEqual(called,[15])
        self.assertFalse(result["retry_allowed"])
        self.assertEqual(len(list(self.vault.glob("generation-*.json"))),2)

    def test_series_guard_and_budget(self):
        self.register()
        with try_file_lock(self.vault/".checkpoint-series.lock"):
            with self.assertRaises(RuntimeError):
                r.checkpoint_series(self.root,self.cfg,samples=1)
        for samples, interval in [(True,15),(13,15),(1,1)]:
            with self.assertRaises(ValueError):
                r.checkpoint_series(self.root,self.cfg,samples=samples,interval=interval)

    def test_explicit_descriptors_only_managed_and_bounded(self):
        self.register()
        self.assertFalse(config.validate(self.cfg))
        legacy={**self.cfg,"managed_recovery":False}
        self.assertTrue(config.validate(legacy))
        self.cfg["external_recovery_sources"]*=2
        self.assertTrue(config.validate(self.cfg))


if __name__=="__main__":
    unittest.main()
