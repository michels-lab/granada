"""Recovery of fixed coordination journals without runtime or remote effects."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from granada_engine import config, ledger, state_recovery as r, runtime_journals as j
from granada_engine import supervisor_cycle, orca_request_watch as watch, orca_campaign_watch as campaign
from granada_engine.store import save_json, try_file_lock

def watch_doc(ticks=1):
    return {"schema": 1, "salt": "a"*64, "selector_digest": "b"*64,
            "dispatch_digest": "c"*64, "ticks": ticks, "quarantined": False,
            "completed_seen": False, "exit_seen": False,
            "history": [{"tick": i, "at": "2026-12-09T12:00:00+00:00",
                         "state": "pending_accepted", "liveness": "live",
                         "binding": True, "status": "correlated"}
                        for i in range(max(1,ticks-watch.MAX_HISTORY+1), ticks+1)]}

class RuntimeRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        self.state = self.base / "state"
        self.state.mkdir()
        self.vault = self.base / "vault"
        self.vault.mkdir(mode=0o700)
        self.cfg = config.default_config()
        self.cfg.update(state_dir=str(self.state), recovery_vault=str(self.vault),
                        recovery_profile_id="a"*32, worktree_root=str(self.base/"jobs"))
        doc = ledger.load(self.root, self.cfg)
        ledger.add_task(doc, task_id="one", title="one", repository="fixture/app")
        ledger.save(self.root,self.cfg,doc)

    def put(self, name, doc):
        save_json(self.state/name,doc)

    def checkpoint(self):
        return r.checkpoint(self.root,self.cfg)["generation"]

    def test_collection_rejects_equal_byte_replacement_after_validation(self):
        from unittest.mock import patch
        self.put(j.WATCH,watch_doc())
        path=self.state/j.WATCH
        original=path.read_bytes()
        real=j.validate_set
        def replace(docs):
            real(docs)
            fresh=self.state/"replacement.tmp"
            fresh.write_bytes(original)
            fresh.replace(path)
        with patch.object(j,"validate_set",side_effect=replace):
            with self.assertRaisesRegex(ValueError,"generation changed"):
                j.collect(self.state)
        self.assertEqual(path.read_bytes(),original)

    def test_retained_generation_rejects_new_fixed_member(self):
        self.put(j.WATCH,watch_doc())
        records,generation=j.collect(self.state,with_generation=True)
        self.assertEqual(set(records),{j.WATCH})
        self.put(j.SUPERVISOR,supervisor_cycle._empty())
        with self.assertRaisesRegex(ValueError,"generation changed"):
            j.verify_generation(self.state,generation)
        self.assertTrue((self.state/j.SUPERVISOR).exists())

    def test_runtime_projection_withholds_changed_generation_after_projection(self):
        from unittest.mock import patch
        self.put(j.WATCH,watch_doc())
        path=self.state/j.WATCH
        original=path.read_bytes()
        real=j.projection
        def replace(docs):
            result=real(docs)
            fresh=self.state/"replacement.tmp"
            fresh.write_bytes(original)
            fresh.replace(path)
            return result
        with patch.object(j,"projection",side_effect=replace):
            out=j.read_projection(self.root,self.cfg)
        self.assertEqual(out["status"],"runtime_review_required")
        self.assertIsNone(out["journal_count"])
        self.assertFalse(out["dispatch_allowed"])
        self.assertEqual(path.read_bytes(),original)

    def test_roundtrip_coordination_inventory_preserves_exact_bytes(self):
        self.put(j.CLUSTER, {"version":1,"active":None,"attempted":[],"history":[]})
        self.put(j.SUPERVISOR, supervisor_cycle._empty())
        self.put(j.WATCH,watch_doc())
        self.put(j.CAMPAIGN,{"schema":1,"fingerprint":"d"*64,"cursor":0,"steps":1,
                           "slots":[{"state":"observed","ticks":1}],"inflight":None})
        self.put(j.SLOTS[0],watch_doc())
        name=self.checkpoint()
        dest=self.base/"review"
        report=r.restore_review(self.root,self.cfg,name,dest)
        self.assertFalse(report["dispatch_allowed"])
        for member in (j.CLUSTER,j.SUPERVISOR,j.WATCH,j.CAMPAIGN,j.SLOTS[0]):
            self.assertEqual((dest/"data"/member).read_bytes(),(self.state/member).read_bytes())

    def test_missing_or_rolled_back_watch_cannot_replace_good_backup(self):
        self.put(j.WATCH,watch_doc(2))
        name=self.checkpoint()
        self.put(j.WATCH,watch_doc(1))
        with self.assertRaises(ValueError):
            ledger.load(self.root,self.cfg)
        with self.assertRaises(ValueError):
            self.checkpoint()
        (self.state/j.WATCH).unlink()
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/name).exists())

    def test_checkpoint_accepts_adjacent_bounded_watch_history(self):
        self.put(j.WATCH,watch_doc(2))
        original=self.checkpoint()
        self.put(j.WATCH,watch_doc(2+watch.MAX_HISTORY))
        successor=self.checkpoint()
        self.assertNotEqual(original,successor)
        self.assertTrue((self.vault/original).exists())

    def test_checkpoint_preserves_pending_exit_and_allows_exact_completed_successor(self):
        previous=watch_doc()
        previous["pending_exit_tick"]=1
        previous["history"][0].update(liveness="exit_reported_not_authorized",
                                      status="exit_pending_completion")
        self.put(j.WATCH,previous)
        original=self.checkpoint()
        self.assertEqual(j.projection({j.WATCH:previous})["watch_exit_awaiting_completion_count"],1)
        current=copy.deepcopy(previous)
        current["ticks"]=2
        current["history"].append({**previous["history"][0],"tick":2,
            "state":"completed","status":"exit_review_required"})
        current.update(completed_seen=True,exit_seen=True)
        self.put(j.WATCH,current)
        successor=self.checkpoint()
        self.assertNotEqual(original,successor)
        self.assertEqual(j.projection({j.WATCH:current})["watch_exit_awaiting_completion_count"],0)
        dest=self.base/"pending-exit-review"
        r.restore_review(self.root,self.cfg,successor,dest)
        self.assertEqual((dest/"data"/j.WATCH).read_bytes(),(self.state/j.WATCH).read_bytes())

    def test_checkpoint_refuses_unobserved_watch_gap_preserving_generation(self):
        self.put(j.WATCH,watch_doc(2))
        original=self.checkpoint()
        current=watch_doc(3+watch.MAX_HISTORY)
        self.put(j.WATCH,current)
        before=(self.state/j.WATCH).read_bytes()
        with self.assertRaisesRegex(ValueError,"watch history gap"):
            self.checkpoint()
        self.assertTrue((self.vault/original).exists())
        self.assertEqual((self.state/j.WATCH).read_bytes(),before)

    def test_adjacent_history_cannot_hide_clock_rollback_before_last_tick(self):
        self.put(j.WATCH,watch_doc(2))
        original=self.checkpoint()
        current=watch_doc(2+watch.MAX_HISTORY)
        current["history"][0]["at"]="2026-12-09T11:59:59+00:00"
        self.put(j.WATCH,current)
        with self.assertRaisesRegex(ValueError,"watch clock regressed"):
            self.checkpoint()
        self.assertTrue((self.vault/original).exists())

    def test_checkpoint_refuses_request_regression_after_prior_completion(self):
        previous=watch_doc(2)
        previous["history"][-1]["state"]="completed"
        previous["completed_seen"]=True
        self.put(j.WATCH,previous)
        original=self.checkpoint()
        current=watch_doc(2+watch.MAX_HISTORY)
        # The next suffix appears self-consistent (a later completion),
        # but its first accepted-pending samples follow the archived completion.
        current["history"][-1]["state"]="completed"
        current["completed_seen"]=True
        self.put(j.WATCH,current)
        with self.assertRaisesRegex(ValueError,"completion regressed across generations"):
            self.checkpoint()
        self.assertTrue((self.vault/original).exists())

    def test_checkpoint_refuses_lost_accepted_identity_even_with_later_binding(self):
        self.put(j.WATCH,watch_doc(2))
        original=self.checkpoint()
        for state in ("absent","pending"):
            with self.subTest(state=state):
                current=watch_doc(2+watch.MAX_HISTORY)
                current["history"][0].update(state=state, binding=False,
                    liveness="unverifiable", status="review_required")
                # The bounded suffix alone permits unbound -> bound; the
                # previous generation proves that binding preceded this loss.
                watch.validate(current)
                self.put(j.WATCH,current)
                before=(self.state/j.WATCH).read_bytes()
                with self.assertRaisesRegex(ValueError,"bound request regressed across generations"):
                    self.checkpoint()
                self.assertTrue((self.vault/original).exists())
                self.assertEqual((self.state/j.WATCH).read_bytes(),before)

    def test_reserved_unknown_slot_cannot_be_silently_omitted_from_primary_or_external(self):
        name=self.checkpoint()
        for foreign_name in ("request-slot-99.json","REQUEST-SLOT-1.JSON"):
            foreign=self.state/foreign_name
            foreign.write_bytes(b"private unknown slot")
            with self.assertRaisesRegex(ValueError,"unexpected campaign slot"):
                self.checkpoint()
            with self.assertRaisesRegex(ValueError,"unexpected campaign slot"):
                j.collect(self.state)
            self.assertEqual(foreign.read_bytes(),b"private unknown slot")
            self.assertTrue((self.vault/name).exists())
            foreign.unlink()

    def test_campaign_rejects_orphan_missing_or_unowned_advanced_slot(self):
        self.put(j.SLOTS[0],watch_doc())
        with self.assertRaises(ValueError):
            self.checkpoint()
        c={"schema":1,"fingerprint":"d"*64,"cursor":0,"steps":1,
           "slots":[{"state":"observed","ticks":1}],"inflight":None}
        self.put(j.CAMPAIGN,c)
        name=self.checkpoint()
        self.put(j.SLOTS[0],watch_doc(2))
        with self.assertRaises(ValueError):
            self.checkpoint()
        (self.state/j.SLOTS[0]).unlink()
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/name).exists())

    def test_campaign_owned_interrupted_sample_can_be_preserved_not_replayed(self):
        w=watch_doc()
        intent=campaign._intent(0,{"ticks":1},w)
        c={"schema":1,"fingerprint":"d"*64,"cursor":0,"steps":1,
           "slots":[{"state":"observed","ticks":1}],"inflight":intent}
        self.put(j.CAMPAIGN,c)
        w2=watch_doc(2)
        watch.seal_sample(w2,intent["token"],intent["baseline"])
        self.put(j.SLOTS[0],w2)
        name=self.checkpoint()
        report=r.restore_review(self.root,self.cfg,name,self.base/"review")
        self.assertFalse(report["dispatch_allowed"])
        self.assertEqual(json.loads((self.base/"review"/"data"/j.CAMPAIGN).read_text()),c)

    def test_supervisor_quota_hold_cannot_disappear(self):
        doc=supervisor_cycle._empty()
        doc["quota_holds"]=[{"agent":"codex","group":"fixture","reason":"quota_exhausted"}]
        self.put(j.SUPERVISOR,doc)
        name=self.checkpoint()
        self.put(j.SUPERVISOR,supervisor_cycle._empty())
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/name).exists())

    def test_supervisor_healthy_account_history_cannot_disappear_or_reorder(self):
        doc=supervisor_cycle._empty(2)
        doc["account_edges"]=[{"agent":"grok","group":"shared"},
                              {"agent":"antigravity","group":"shared"}]
        self.put(j.SUPERVISOR,doc)
        name=self.checkpoint()
        for changed in ({k:v for k,v in doc.items() if k!="account_edges"},
                        {**doc,"account_edges":[]},
                        {**doc,"account_edges":list(reversed(doc["account_edges"]))}):
            with self.subTest(changed=changed):
                self.put(j.SUPERVISOR,changed)
                before=(self.state/j.SUPERVISOR).read_bytes()
                with self.assertRaisesRegex(ValueError,"account edge"):
                    self.checkpoint()
                self.assertEqual((self.state/j.SUPERVISOR).read_bytes(),before)
                self.assertTrue((self.vault/name).exists())
        self.put(j.SUPERVISOR,{**doc,"account_edges":doc["account_edges"]+
                 [{"agent":"opencode","group":"shared"}]})
        self.checkpoint()

    def test_active_cluster_intent_cannot_disappear(self):
        row={"task_id":"task","repository":"fixture/app","owner":"fixture","branch":"fixture",
             "node_id":"lab","phase":"claim_intent"}
        self.put(j.CLUSTER,{"version":1,"active":row,"attempted":["task"],"history":[]})
        name=self.checkpoint()
        self.put(j.CLUSTER,{"version":1,"active":None,"attempted":[],"history":[]})
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/name).exists())

    def test_writer_lock_and_stale_marker_hold_checkpoint(self):
        name=self.checkpoint()
        with try_file_lock(self.state/"request-campaign.owner.guard"):
            with self.assertRaises(RuntimeError):
                self.checkpoint()
        self.put("request-campaign.owner",{"pid":1})
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.state/"request-campaign.owner").exists())
        self.assertTrue((self.vault/name).exists())

    def test_direct_writers_cannot_replay_quarantined_runtime_records(self):
        from granada_engine import cluster_cycle, cluster, supervisor_intent
        self.put(j.CLUSTER, {"version":1,"active":None,"attempted":[],"history":[]})
        self.put(j.SUPERVISOR,supervisor_cycle._empty())
        self.put(j.WATCH,watch_doc())
        name=self.checkpoint()
        dest=self.base/"review"
        r.restore_review(self.root,self.cfg,name,dest)
        state=dest/"data"
        before={p.name:p.read_bytes() for p in state.iterdir()}
        authority=Mock()
        probe=Mock()
        execute=Mock()
        cycle=cluster_cycle.Cycle(authority,cluster.node_profile("lab"),
                                 cluster_cycle.Journal(state/j.CLUSTER),[],probe,execute)
        with self.assertRaises(ValueError):
            cycle.tick()
        with self.assertRaises(ValueError):
            supervisor_cycle.tick(state/j.SUPERVISOR,supervisor_cycle.fixture(
                __import__("datetime").datetime.now(__import__("datetime").timezone.utc)))
        authority.read_plan.assert_not_called()
        probe.assert_not_called()
        execute.assert_not_called()
        self.assertEqual({p.name:p.read_bytes() for p in state.iterdir()},before)

    def test_runtime_status_no_identity_and_invalid_is_not_idle(self):
        from granada_engine import cli
        import contextlib
        import io
        self.put(j.WATCH,watch_doc())
        cfgfile=self.base/"config.json"
        save_json(cfgfile,self.cfg)
        output=io.StringIO()
        with contextlib.redirect_stdout(output):
            code=cli.main(["--root",str(self.root),"--config",str(cfgfile),
                           "state-recovery","runtime-status"])
        self.assertEqual(code,2)
        report=json.loads(output.getvalue())
        self.assertEqual(report["status"],"runtime_review_required")
        self.assertEqual(report["watch_count"],1)
        self.assertFalse(report["retry_allowed"])
        self.assertNotIn("a"*64,output.getvalue())
        self.assertNotIn(str(self.base),output.getvalue())
        (self.state/j.WATCH).write_bytes(b"{corrupt")
        self.assertIsNone(j.read_projection(self.root,self.cfg)["journal_count"])

    def test_external_runtime_preview_and_stage_keep_unknown_private_inputs_out(self):
        source=self.base/"runtime"
        source.mkdir(mode=0o700)
        save_json(source/j.WATCH,watch_doc())
        (source/"private-manifest.json").write_text("credential-like private input")
        original=(source/j.WATCH).read_bytes()
        preview=j.external_preview(self.root,self.cfg,source)
        self.assertEqual(preview["status"],"partial_review_available")
        self.assertEqual(preview["excluded_count"],1)
        self.assertNotIn("private-manifest",json.dumps(preview))
        dest=self.base/"review"
        result=j.external_stage(self.root,self.cfg,source,preview["source_digest"],dest)
        self.assertEqual(result["status"],"partial_review_ready")
        self.assertFalse(result["activation_allowed"])
        self.assertEqual((dest/"data"/j.WATCH).read_bytes(),original)
        self.assertEqual((source/j.WATCH).read_bytes(),original)
        self.assertFalse((dest/"data"/"private-manifest.json").exists())
        self.assertEqual((source/"private-manifest.json").read_text(),"credential-like private input")

    def test_external_stage_stale_digest_or_overlap_never_creates_destination(self):
        source=self.base/"runtime"
        source.mkdir(mode=0o700)
        save_json(source/j.WATCH,watch_doc())
        preview=j.external_preview(self.root,self.cfg,source)
        save_json(source/j.WATCH,watch_doc(2))
        dest=self.base/"review"
        with self.assertRaises(ValueError):
            j.external_stage(self.root,self.cfg,source,preview["source_digest"],dest)
        self.assertFalse(dest.exists())
        with self.assertRaises(ValueError):
            j.external_stage(self.root,self.cfg,source,preview["source_digest"],source/"review")
        self.assertFalse((source/"review").exists())

    def test_runtime_status_detects_loss_against_previous_generation(self):
        self.put(j.WATCH,watch_doc())
        self.checkpoint()
        (self.state/j.WATCH).unlink()
        report=j.read_projection(self.root,self.cfg)
        self.assertEqual(report["status"],"runtime_review_required")
        self.assertIsNone(report["journal_count"])

    def test_cluster_phase_rollback_without_identity_change_is_rejected(self):
        row={"task_id":"task","repository":"fixture/app","owner":"fixture","branch":"fixture",
             "node_id":"lab","phase":"executing"}
        self.put(j.CLUSTER,{"version":1,"active":row,"attempted":["task"],"history":[]})
        self.checkpoint()
        row["phase"]="claim_intent"
        self.put(j.CLUSTER,{"version":1,"active":row,"attempted":["task"],"history":[]})
        with self.assertRaises(ValueError):
            self.checkpoint()

    def test_cluster_release_after_checkpoint_preserves_attempt_history(self):
        from granada_engine import cluster_cycle, cluster
        path=self.state/j.CLUSTER
        journal=cluster_cycle.Journal(path)
        journal.begin({"id":"task","repository":"fixture/app"},"fixture","granada/fixture",
                      cluster.node_profile("lab"))
        journal.phase("claimed", claim_commit="a"*40)
        first=self.checkpoint()
        journal.phase("released", handoff_sha="b"*40)
        journal.finish()
        second=self.checkpoint()
        self.assertNotEqual(first,second)
        restored=r._decode(self.vault/second,"a"*32)
        doc=json.loads(restored[j.CLUSTER])
        self.assertEqual(doc["attempted"],["task"])
        self.assertEqual(doc["history"][0]["handoff_sha"],"b"*40)
        self.assertIsNone(doc["active"])

    def test_secret_or_corrupt_runtime_record_preserves_prior_generation(self):
        name=self.checkpoint()
        doc=supervisor_cycle._empty()
        doc["token"]="not-a-sample-nonce"
        self.put(j.SUPERVISOR,doc)
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/name).exists())



    def test_custody_anchor_cannot_disappear_or_change_across_backup(self):
        first={**watch_doc(),"custody_digest":"d"*64}
        self.put(j.WATCH,first)
        name=self.checkpoint()
        for changed in (watch_doc(2),{**watch_doc(2),"custody_digest":"e"*64}):
            self.put(j.WATCH,changed)
            with self.assertRaises(ValueError):
                self.checkpoint()
            self.assertTrue((self.vault/name).exists())
        good={**watch_doc(2),"custody_digest":"d"*64}
        self.put(j.WATCH,good)
        self.checkpoint()

    def test_custody_digest_does_not_appear_in_runtime_summary(self):
        self.put(j.WATCH,{**watch_doc(),"custody_digest":"d"*64})
        name=self.checkpoint()
        dest=self.base/"review-custody"
        report=r.restore_review(self.root,self.cfg,name,dest)
        self.assertFalse(report["dispatch_allowed"])
        self.assertNotIn("d"*64,json.dumps(report))
        self.assertEqual(json.loads((dest/"data"/j.WATCH).read_text())["custody_digest"],"d"*64)


    def test_backup_refuses_changed_committed_slot_digest(self):
        self.put(j.SLOTS[0],watch_doc())
        baseline=watch.snapshot_digest(watch_doc())
        campaign_doc={"schema":1,"fingerprint":"d"*64,"cursor":0,"steps":1,
                      "slots":[{"state":"observed","ticks":1,"journal_digest":baseline}],"inflight":None}
        self.put(j.CAMPAIGN,campaign_doc)
        name=self.checkpoint()
        self.put(j.SLOTS[0],{**watch_doc(),"dispatch_digest":"f"*64})
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/name).exists())

    def test_backup_refuses_lost_slot_digest_even_with_same_sample(self):
        doc=watch_doc()
        self.put(j.SLOTS[0],doc)
        summary={"schema":1,"fingerprint":"d"*64,"cursor":0,"steps":1,
                 "slots":[{"state":"observed","ticks":1,"journal_digest":watch.snapshot_digest(doc)}],"inflight":None}
        self.put(j.CAMPAIGN,summary)
        name=self.checkpoint()
        del summary["slots"][0]["journal_digest"]
        self.put(j.CAMPAIGN,summary)
        with self.assertRaises(ValueError):
            self.checkpoint()
        self.assertTrue((self.vault/name).exists())

    def test_runtime_projection_counts_anchored_and_legacy_campaign_slots(self):
        one=watch_doc()
        two=watch_doc()
        docs={j.SLOTS[0]:one,j.SLOTS[1]:two,j.CAMPAIGN:{
            "schema":1,"fingerprint":"d"*64,"cursor":0,"steps":2,
            "slots":[{"state":"observed","ticks":1,"journal_digest":watch.snapshot_digest(one)},
                     {"state":"observed","ticks":1}],"inflight":None}}
        result=j.projection(docs)
        self.assertEqual(result["campaign_anchored_slots"],1)
        self.assertEqual(result["campaign_legacy_slots"],1)
        self.assertNotIn(watch.snapshot_digest(one),json.dumps(result))


if __name__=="__main__":
    unittest.main()
