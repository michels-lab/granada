"""Promotion crash windows using private disposable journals only."""
import tempfile
import unittest
import multiprocessing
import os
import copy
from pathlib import Path
from unittest.mock import patch

from granada_engine import config, ledger, queue, promotion_tx as tx, store, cli


def assert_publication_preimage(test, path, kwargs):
    """All promotion fault injectors verify the same production custody contract."""
    test.assertIn("expected_retained",kwargs)
    retained=kwargs["expected_retained"]
    expected=path.read_bytes() if path.exists() else None
    test.assertEqual(retained[0],expected)
    store.verify_retained_state(path,store.MAX_STATE_BYTES,retained)


def crash_after_queue(root):
    """Spawn-safe process; actual abrupt exit after atomic queue replacement."""
    root=Path(root)
    cfg=config.load(root)
    real=store.save_json
    def write(path,payload,**kwargs):
        published=real(path,payload,**kwargs)
        if path==queue.path(root,cfg):
            os._exit(23)
        return published
    with ledger.writer(root,cfg),queue._writer(root,cfg),patch.object(tx,"save_json",side_effect=write):
        tx.promote_locked(root,cfg,ledger.load(root,cfg),queue.load(root,cfg),limit=1)


class PromotionTests(unittest.TestCase):
    def test_promotion_snapshot_refuses_aliased_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "marker.json"
            path.write_bytes(b"{}")
            alias = path.with_name("alias.json")
            os.link(path, alias)
            with self.assertRaises(ledger.LedgerError):
                tx._snapshot(path)
            self.assertEqual(path.read_bytes(), alias.read_bytes())


    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.cfg=config.load(self.root)
        doc=ledger.load(self.root,self.cfg)
        ledger.add_task(doc,task_id="one",title="one",repository="lab/one")
        ledger.add_task(doc,task_id="two",title="two",repository="lab/one")
        ledger.register_worker(doc,worker_id="w1",host="lab")
        ledger.save(self.root,self.cfg,doc)

    def promote(self):
        with ledger.writer(self.root,self.cfg),queue._writer(self.root,self.cfg):
            return tx.promote_locked(self.root,self.cfg,ledger.load(self.root,self.cfg),
                                     queue.load(self.root,self.cfg),limit=1)

    def recover(self):
        with ledger.writer(self.root,self.cfg),queue._writer(self.root,self.cfg):
            return tx.recover_locked(self.root,self.cfg)

    def interrupt(self, target):
        real=store.save_json
        def write(path, payload, **kwargs):
            if path==target:
                raise OSError("fixture interruption")
            return real(path,payload,**kwargs)
        with patch.object(tx,"save_json",side_effect=write):
            with self.assertRaises(ledger.LedgerError):
                self.promote()

    def test_equal_byte_witness_replacement_after_queue_commit_preserves_pending_intent(self):
        real=store.save_json
        witness=tx.witness_path(self.root,self.cfg)
        def write(path,payload,**kwargs):
            published=real(path,payload,**kwargs)
            if path==queue.path(self.root,self.cfg):
                other=witness.with_suffix(".replacement")
                other.write_bytes(witness.read_bytes())
                other.replace(witness)
            return published
        with patch.object(tx,"save_json",side_effect=write):
            with self.assertRaises(ledger.LedgerError):
                self.promote()
        self.assertTrue(witness.exists())
        self.assertTrue(tx.path(self.root,self.cfg).exists())
        before=ledger.load(self.root,self.cfg,allow_promotion=True)
        self.assertFalse(ledger.task(before,"one").get("queued",False))
        self.assertEqual([row["id"] for row in queue.load(self.root,self.cfg,allow_promotion=True)["items"]],["one"])
        self.assertEqual(self.recover()["status"],"ledger_recovered")
        self.assertTrue(ledger.task(ledger.load(self.root,self.cfg),"one")["queued"])
        self.assertEqual(self.recover()["status"],"no_pending_promotion")

    def test_intent_before_queue_commit_aborts_without_new_reservation(self):
        self.interrupt(queue.path(self.root,self.cfg))
        with self.assertRaises(ledger.LedgerError):
            ledger.load(self.root,self.cfg)
        self.assertEqual(self.recover()["status"],"no_queue_commit")
        self.assertFalse(ledger.task(ledger.load(self.root,self.cfg),"one").get("queued",False))
        self.assertEqual(self.promote(),["one"])

    def test_queue_committed_ledger_recovered_exactly_once(self):
        self.interrupt(ledger.path(self.root,self.cfg))
        marker=store.load_json(tx.path(self.root,self.cfg),None)
        with self.assertRaises(ledger.LedgerError):
            queue.append_items(self.root,self.cfg,[])
        self.assertEqual(self.recover()["status"],"ledger_recovered")
        self.assertEqual(ledger.load(self.root,self.cfg),marker["after_ledger"])
        self.assertEqual(self.recover()["status"],"no_pending_promotion")
        self.assertEqual(self.promote(),[])

    def test_both_committed_marker_reconciles_without_rewrite(self):
        marker=tx.path(self.root,self.cfg)
        real=Path.unlink
        def unlink(path,*args,**kwargs):
            if path==marker:
                raise OSError("fixture interruption")
            return real(path,*args,**kwargs)
        with patch.object(Path,"unlink",unlink):
            with self.assertRaises(ledger.LedgerError):
                self.promote()
        before=ledger.path(self.root,self.cfg).read_bytes()
        self.assertEqual(self.recover()["status"],"already_committed")
        self.assertEqual(ledger.path(self.root,self.cfg).read_bytes(),before)

    def test_changed_queue_preserves_all_records(self):
        self.interrupt(ledger.path(self.root,self.cfg))
        q=queue.load(self.root,self.cfg,allow_promotion=True)
        q["items"][0]["last_reason"]="external change"
        store.save_json(queue.path(self.root,self.cfg),q)
        files=[tx.path(self.root,self.cfg),queue.path(self.root,self.cfg),ledger.path(self.root,self.cfg)]
        before=[p.read_bytes() for p in files]
        with self.assertRaises(ledger.LedgerError):
            self.recover()
        self.assertEqual([p.read_bytes() for p in files],before)

    def test_real_child_exit_releases_locks_and_recovers_exact_reservation(self):
        child=multiprocessing.get_context("spawn").Process(target=crash_after_queue,
                                                           args=(str(self.root),))
        child.start()
        try:
            child.join(timeout=30)
            self.assertEqual(child.exitcode,23)
        finally:
            if child.is_alive():
                child.terminate()
                child.join(timeout=10)
        with ledger.writer(self.root,self.cfg),queue._writer(self.root,self.cfg):
            before=tx.path(self.root,self.cfg).read_bytes()
            self.assertEqual(tx.inspect_locked(self.root,self.cfg)["status"],"ledger_recoverable")
            self.assertEqual(tx.path(self.root,self.cfg).read_bytes(),before)
        self.assertEqual(self.recover()["status"],"ledger_recovered")
        doc=ledger.load(self.root,self.cfg)
        self.assertTrue(ledger.task(doc,"one")["queued"])
        self.assertEqual(len(queue.load(self.root,self.cfg)["items"]),1)
        self.assertEqual(self.promote(),[])

    def test_inspection_preserves_conflicting_marker_and_state(self):
        self.interrupt(ledger.path(self.root,self.cfg))
        marker=tx.path(self.root,self.cfg)
        marker.write_bytes(b'{"version":1,"version":1}')
        files=[marker,ledger.path(self.root,self.cfg),queue.path(self.root,self.cfg)]
        before=[p.read_bytes() for p in files]
        self.assertEqual(cli.main(["ledger","promotion-status","--root",str(self.root)]),2)
        self.assertEqual([p.read_bytes() for p in files],before)

    def test_legacy_queue_first_gap_blocks_different_task_same_repository(self):
        q=queue.load(self.root,self.cfg)
        doc=ledger.load(self.root,self.cfg)
        ledger.enqueue_ready(self.root,self.cfg,doc,q,limit=1)
        store.save_json(queue.path(self.root,self.cfg),q)
        self.assertEqual(cli.main(["ledger","lease","--root",str(self.root),
                                  "--id","two","--worker","w1"]),1)
        self.assertEqual(ledger.task(ledger.load(self.root,self.cfg),"two")["state"],"pending")

    def test_replay_binds_history_and_complete_target(self):
        self.interrupt(ledger.path(self.root,self.cfg))
        path=tx.path(self.root,self.cfg)
        original=path.read_bytes()
        marker=store.load_json(path,None)
        for field in ("history","updated_at"):
            forged=copy.deepcopy(marker)
            if field=="history":
                forged["after_ledger"]["history"][0]["event"]="rewritten"
            else:
                forged["after_ledger"]["updated_at"]="2026-12-09T00:00:00+00:00"
            forged["after_ledger_sha"]=tx.digest(forged["after_ledger"])
            with self.assertRaises(ledger.LedgerError):
                tx._decode(forged)
            store.save_json(tx.path(self.root,self.cfg),forged)
            with self.assertRaises(ledger.LedgerError):
                self.recover()
            self.assertFalse(ledger.task(ledger.read_file(ledger.path(self.root,self.cfg)),"one").get("queued",False))
        path.write_bytes(original)
        self.assertEqual(self.recover()["status"],"ledger_recovered")

    def test_forged_queue_append_cannot_be_adopted_by_intent(self):
        self.interrupt(ledger.path(self.root,self.cfg))
        marker=store.load_json(tx.path(self.root,self.cfg),None)
        q=queue.load(self.root,self.cfg,allow_promotion=True)
        q["items"][0]["attempts"]=1
        marker["after_queue"]=tx.digest(q)
        with self.assertRaises(ledger.LedgerError):
            tx._decode(marker)
        store.save_json(queue.path(self.root,self.cfg),q)
        store.save_json(tx.path(self.root,self.cfg),marker)
        with self.assertRaises(ledger.LedgerError):
            self.recover()
        self.assertTrue(tx.path(self.root,self.cfg).exists())

    def test_legacy_intent_held_without_rewriting_evidence(self):
        self.interrupt(ledger.path(self.root,self.cfg))
        path=tx.path(self.root,self.cfg)
        marker=store.load_json(path,None)
        for field in ("before_ledger_doc","before_queue_doc","limit","stamp"):
            marker.pop(field)
        marker["version"]=1
        store.save_json(path,marker)
        before=path.read_bytes()
        with self.assertRaises(ledger.LedgerError):
            self.recover()
        self.assertEqual(path.read_bytes(),before)

    def test_marker_replacement_after_queue_write_preserves_both_records(self):
        real=store.save_json
        marker_path=tx.path(self.root,self.cfg)
        def write(path,payload,**kwargs):
            published=real(path,payload,**kwargs)
            if path==queue.path(self.root,self.cfg):
                marker_path.write_bytes(marker_path.read_bytes()+b" ")
            return published
        with patch.object(tx,"save_json",side_effect=write):
            with self.assertRaises(ledger.LedgerError):
                self.promote()
        self.assertTrue(marker_path.exists())
        self.assertFalse(ledger.task(ledger.read_file(ledger.path(self.root,self.cfg)),"one").get("queued",False))
        with self.assertRaises(ledger.LedgerError):
            self.recover()
        marker_path.write_bytes(tx.witness_path(self.root,self.cfg).read_bytes())
        self.assertEqual(self.recover()["status"],"ledger_recovered")

    def test_matching_legacy_mirror_adoption_is_replayed_without_queue_write(self):
        q=queue.load(self.root,self.cfg)
        doc=ledger.load(self.root,self.cfg)
        ledger.enqueue_ready(self.root,self.cfg,doc,q,limit=1)
        store.save_json(queue.path(self.root,self.cfg),q)
        before=queue.path(self.root,self.cfg).read_bytes()
        self.assertEqual(self.promote(),[])
        self.assertEqual(queue.path(self.root,self.cfg).read_bytes(),before)
        self.assertTrue(ledger.task(ledger.load(self.root,self.cfg),"one")["queued"])

    def test_missing_primary_intent_retains_queue_reservation_and_recovers(self):
        self.interrupt(ledger.path(self.root,self.cfg))
        marker=tx.path(self.root,self.cfg)
        witness=tx.witness_path(self.root,self.cfg)
        self.assertEqual(marker.read_bytes(),witness.read_bytes())
        marker.unlink()
        for operation in (lambda: ledger.load(self.root,self.cfg),
                          lambda: queue.load(self.root,self.cfg)):
            with self.assertRaises(ledger.LedgerError):
                operation()
        with ledger.writer(self.root,self.cfg),queue._writer(self.root,self.cfg):
            self.assertEqual(tx.inspect_locked(self.root,self.cfg)["status"],"ledger_recoverable")
        self.assertEqual(self.recover()["status"],"ledger_recovered")
        self.assertFalse(witness.exists())
        self.assertTrue(ledger.task(ledger.load(self.root,self.cfg),"one")["queued"])

    def test_missing_witness_or_disagreement_does_not_authorize_recovery(self):
        self.interrupt(ledger.path(self.root,self.cfg))
        marker=tx.path(self.root,self.cfg)
        witness=tx.witness_path(self.root,self.cfg)
        original=witness.read_bytes()
        witness.unlink()
        with self.assertRaises(ledger.LedgerError):
            self.recover()
        witness.write_bytes(original+b" ")
        with self.assertRaises(ledger.LedgerError):
            self.recover()
        self.assertTrue(marker.exists())
        self.assertEqual(witness.read_bytes(),original+b" ")

    def test_interruption_between_witness_and_primary_publication(self):
        real=tx._publish_new
        def publish(path,marker):
            if path==tx.path(self.root,self.cfg):
                raise OSError("fixture interruption")
            return real(path,marker)
        with patch.object(tx,"_publish_new",side_effect=publish):
            with self.assertRaises(ledger.LedgerError):
                self.promote()
        self.assertFalse(tx.path(self.root,self.cfg).exists())
        self.assertTrue(tx.witness_path(self.root,self.cfg).exists())
        self.assertEqual(self.recover()["status"],"no_queue_commit")
        self.assertEqual(self.promote(),["one"])

    def test_interruption_after_primary_retirement_retains_witness(self):
        witness=tx.witness_path(self.root,self.cfg)
        real=Path.unlink
        def unlink(path,*a,**k):
            if path==witness:
                raise OSError("fixture interruption")
            return real(path,*a,**k)
        with patch.object(Path,"unlink",unlink):
            with self.assertRaises(ledger.LedgerError):
                self.promote()
        self.assertFalse(tx.path(self.root,self.cfg).exists())
        self.assertTrue(witness.exists())
        with self.assertRaises(ledger.LedgerError):
            self.promote()
        before=ledger.path(self.root,self.cfg).read_bytes()
        self.assertEqual(self.recover()["status"],"already_committed")
        self.assertEqual(ledger.path(self.root,self.cfg).read_bytes(),before)

    def test_pending_witness_holds_checkpoint_even_if_primary_deleted(self):
        from granada_engine import state_recovery
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        vault=Path(tmp.name).resolve()
        self.cfg.update(recovery_vault=str(vault),recovery_profile_id="a"*32,
                        worktree_root=str(self.root/"worktrees"))
        self.interrupt(ledger.path(self.root,self.cfg))
        tx.path(self.root,self.cfg).unlink()
        with self.assertRaises(ValueError):
            state_recovery.checkpoint(self.root,self.cfg)
        self.assertTrue(tx.witness_path(self.root,self.cfg).exists())
