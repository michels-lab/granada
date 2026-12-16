"""Regression tests for the persistent multi-repository ledger.

No network, provider, worker launch or real coordinator state is touched.
"""

from __future__ import annotations

import multiprocessing
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from granada_engine import cli as cli_module
from granada_engine import config as config_module
from granada_engine import ledger
from granada_engine import queue as queue_module
from granada_engine.util import utc_now


def ledger_config(root: Path) -> dict:
    config = config_module.default_config()
    config["state_dir"] = str(root / "state")
    return config


def concurrent_cli(root, argv, barrier, results):
    """Spawn-safe top-level worker; no real state or provider."""
    try:
        barrier.wait(timeout=20)
        if argv == ["fixture-append"]:
            item = queue_module.make_item(item_id="external", title="external",
                                          repository="LAB/APP", brief="race")
            try:
                queue_module.append_items(Path(root), config_module.load(Path(root)), [item])
            except ledger.LedgerError:
                results.put(1)
            else:
                results.put(0)
            return
        results.put(cli_module.main(["ledger", *argv, "--root", root]))
    except BaseException as error:
        results.put(repr(error))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = ledger_config(self.root)
        self.doc = ledger.load(self.root, self.config)

    def add(self, task_id, repository="lab/app", title=None, **kwargs):
        return ledger.add_task(
            self.doc, task_id=task_id, title=title or task_id,
            repository=repository, **kwargs)

    def external(self, ident="external", repository="LAB/APP"):
        return queue_module.make_item(item_id=ident, title=ident, repository=repository, brief="offline")

    def test_direct_snapshot_saves_cannot_bypass_cross_inventory_admission(self):
        self.add("one")
        ledger.register_worker(self.doc, worker_id="w1", host="lab")
        ledger.save(self.root, self.config, self.doc)
        ledger.lease_task(self.doc, task_id="one", worker_id="w1")
        q = queue_module.load(self.root, self.config)
        queue_module.add(q, self.external())
        queue_module.save(self.root, self.config, q)
        with self.assertRaises(ledger.LedgerError):
            ledger.save(self.root, self.config, self.doc)
        self.assertEqual(ledger.load(self.root, self.config)["tasks"][0]["state"], "pending")
        queue_module.touch(q["items"][0], state="done")
        queue_module.save(self.root, self.config, q)
        ledger.save(self.root, self.config, self.doc)
        queue_module.add(q, self.external("second"))
        with self.assertRaises(ledger.LedgerError):
            queue_module.save(self.root, self.config, q)
        self.assertEqual(len(queue_module.load(self.root, self.config)["items"]), 1)

    def test_release_reacquire_and_finish_between_checkpoints_preserve_history(self):
        self.add("one")
        ledger.register_worker(self.doc, worker_id="w1", host="lab")
        first = ledger.lease_task(self.doc, task_id="one", worker_id="w1")["lease"]["token"]
        ledger.save(self.root, self.config, self.doc)
        before = ledger.snapshot(self.doc)
        ledger.release_lease(self.doc, task_id="one", worker_id="w1", lease_token=first)
        second = ledger.lease_task(self.doc, task_id="one", worker_id="w1")["lease"]["token"]
        ledger.save(self.root, self.config, self.doc)
        self.assertNotEqual(first, second)
        ledger.finish_task(self.doc, task_id="one", state="done", worker_id="w1", lease_token=second)
        ledger.save(self.root, self.config, self.doc)
        ledger.guard_continuity(before, self.doc)

    def test_release_then_unowned_finish_preserves_valid_batched_transition(self):
        self.add("one")
        ledger.register_worker(self.doc, worker_id="w1", host="lab")
        token = ledger.lease_task(self.doc, task_id="one", worker_id="w1")["lease"]["token"]
        ledger.save(self.root, self.config, self.doc)
        ledger.release_lease(self.doc, task_id="one", worker_id="w1", lease_token=token)
        ledger.finish_task(self.doc, task_id="one", state="done")
        before = ledger.path(self.root, self.config).read_bytes()
        self.doc["history"][-1]["worker"] = "w1"
        with self.assertRaises(ledger.LedgerError):
            ledger.save(self.root, self.config, self.doc)
        self.assertEqual(ledger.path(self.root, self.config).read_bytes(), before)
        self.doc["history"][-1]["worker"] = None
        ledger.save(self.root, self.config, self.doc)
        self.assertEqual(ledger.load(self.root, self.config)["tasks"][0]["state"], "done")

    def test_block_is_nonterminal_but_cannot_reuse_prior_worker(self):
        self.add("one")
        ledger.register_worker(self.doc, worker_id="w1", host="lab")
        token = ledger.lease_task(self.doc, task_id="one", worker_id="w1")["lease"]["token"]
        ledger.save(self.root, self.config, self.doc)
        ledger.finish_task(self.doc, task_id="one", state="blocked", worker_id="w1", lease_token=token)
        ledger.finish_task(self.doc, task_id="one", state="cancelled")
        self.doc["history"][-2]["state"] = "done"
        with self.assertRaises(ledger.LedgerError):
            ledger.save(self.root, self.config, self.doc)
        self.doc["history"][-2]["state"] = "blocked"
        ledger.save(self.root, self.config, self.doc)

    def test_first_acquisition_requires_new_event_with_matching_clocks(self):
        self.add("one")
        ledger.register_worker(self.doc, worker_id="w1", host="lab")
        ledger.save(self.root, self.config, self.doc)
        now = utc_now()
        ledger.lease_task(self.doc, task_id="one", worker_id="w1", now=now)
        event = self.doc["history"].pop()
        with self.assertRaises(ledger.LedgerError):
            ledger.save(self.root, self.config, self.doc)
        self.doc["history"].append(event)
        event["expires_at"] = ledger.iso(now + timedelta(seconds=61))
        with self.assertRaises(ledger.LedgerError):
            ledger.save(self.root, self.config, self.doc)
        event["expires_at"] = self.doc["tasks"][0]["lease"]["expires_at"]
        ledger.save(self.root, self.config, self.doc)

    def test_manual_lease_fences_external_append_atomically_and_survives_expiry(self):
        self.add("one")
        now = utc_now()
        ledger.register_worker(self.doc,worker_id="w1",host="lab",now=now)
        ledger.lease_task(self.doc,task_id="one",worker_id="w1",ttl_seconds=60,now=now)
        ledger.save(self.root,self.config,self.doc)
        queue_module.append_items(self.root,self.config,[self.external("seed","lab/seed")])
        target = queue_module.path(self.root,self.config)
        before = target.read_bytes()
        for expired in (False, True):
            if expired:
                ledger.sweep_expired(self.doc,now=now+timedelta(seconds=61))
                ledger.save(self.root,self.config,self.doc)
            with self.assertRaises(ledger.LedgerError):
                queue_module.append_items(self.root,self.config,[self.external("free","lab/free"),self.external()])
            self.assertEqual(before,target.read_bytes())
        queue_module.append_items(self.root,self.config,[self.external("free","lab/free")])

    def test_sync_rejects_independent_lease_collision_even_for_untracked_hold(self):
        self.add("one")
        ledger.register_worker(self.doc,worker_id="w1",host="lab")
        ledger.lease_task(self.doc,task_id="one",worker_id="w1")
        before=ledger.snapshot(self.doc)
        for state in ("pending","running","blocked"):
            item=self.external()
            item.update(state=state,attempts=1)
            with self.assertRaises(ledger.LedgerError):
                ledger.sync_from_queue(self.doc,{"version":2,"items":[item]})
            self.assertEqual(before,self.doc)

    def test_mirror_exit_review_excludes_foreign_queue_work(self):
        self.add("one")
        q=queue_module.load(self.root,self.config)
        ledger.enqueue_ready(self.root,self.config,self.doc,q)
        q["items"][0].update(state="blocked",attempts=1)
        queue_module.add(q,self.external())
        with self.assertRaises(ledger.LedgerError):
            ledger.validate_bridge(self.doc,q)

    def test_batch_promotion_and_validation_use_bounded_inventory_passes(self):
        from unittest.mock import patch
        for i in range(80):
            self.add("task"+str(i),repository="lab/app"+str(i))
        q=queue_module.load(self.root,self.config)
        with patch.object(ledger,"_queue_index",wraps=ledger._queue_index) as scans:
            self.assertEqual(len(ledger.enqueue_ready(self.root,self.config,self.doc,q,limit=80)),80)
            self.assertLessEqual(scans.call_count,4)
        self.assertEqual(ledger.sync_from_queue(self.doc,q),[])

    def test_old_renewal_cannot_authorize_new_expiry_or_token_replacement(self):
        self.add("one")
        now=utc_now()
        ledger.register_worker(self.doc,worker_id="w1",host="lab",now=now)
        lease=ledger.lease_task(self.doc,task_id="one",worker_id="w1",now=now)["lease"]
        ledger.renew_lease(self.doc,task_id="one",worker_id="w1",lease_token=lease["token"],now=now)
        ledger.save(self.root,self.config,self.doc)
        for change in ({"expires_at":ledger.iso(now+timedelta(seconds=2222))},{"token":"a"*32}, {"expires_at":ledger.iso(now+timedelta(days=2))}):
            edited=ledger.load(self.root,self.config)
            edited["tasks"][0]["lease"].update(change)
            with self.assertRaises(ledger.LedgerError):
                ledger.save(self.root,self.config,edited)
        ledger.renew_lease(self.doc,task_id="one",worker_id="w1",lease_token=lease["token"],ttl_seconds=61,now=now)
        ledger.save(self.root,self.config,self.doc)

    def test_reconcile_reverse_order_blocks_transitive_dependencies_in_one_pass(self):
        self.add("parent")
        self.add("child",depends_on=["parent"])
        self.add("grandchild",depends_on=["child"])
        self.add("independent",repository="lab/other")
        ledger.task(self.doc,"parent")["state"]="failed"
        self.doc["tasks"].reverse()
        self.assertEqual(set(ledger.reconcile(self.doc)),{"child","grandchild"})
        self.assertEqual(ledger.reconcile(self.doc),[])
        self.assertEqual([row["id"] for row in ledger.ready_tasks(self.doc)],["independent"])

    def test_equal_byte_ledger_replacement_cannot_adopt_stale_decision(self):
        self.add("one")
        ledger.save(self.root,self.config,self.doc)
        path=ledger.path(self.root,self.config)
        old=path.read_bytes()
        other=path.with_suffix(".replacement")
        other.write_bytes(old)
        other.replace(path)
        self.add("two")
        with self.assertRaisesRegex(ledger.LedgerError,"stale ledger generation"):
            ledger.save(self.root,self.config,self.doc)
        self.assertEqual(path.read_bytes(),old)

    def test_same_revision_replacement_rejects_stale_write(self):
        from granada_engine.store import save_json
        self.add("one")
        ledger.save(self.root,self.config,self.doc)
        stale=ledger.load(self.root,self.config)
        replacement=ledger.read_file(ledger.path(self.root,self.config))
        replacement["tasks"][0]["brief"]="different scope with same revision"
        save_json(ledger.path(self.root,self.config),replacement)
        ledger.add_task(stale,task_id="two",title="two",repository="lab/two")
        before=ledger.path(self.root,self.config).read_bytes()
        with self.assertRaises(ledger.LedgerError):
            ledger.save(self.root,self.config,stale)
        self.assertEqual(ledger.path(self.root,self.config).read_bytes(),before)

    def test_foreign_loaded_snapshot_cannot_write_another_state(self):
        other=self.root/"other"
        other_config=ledger_config(other)
        foreign=ledger.load(other,other_config)
        ledger.add_task(foreign,task_id="one",title="one",repository="lab/one")
        with self.assertRaises(ledger.LedgerError):
            ledger.save(self.root,self.config,foreign)
        self.assertFalse(ledger.path(self.root,self.config).exists())

    def test_terminal_scope_attempt_and_history_cannot_be_rewritten(self):
        self.add("one")
        ledger.finish_task(self.doc,task_id="one",state="done",outcome="verified")
        ledger.save(self.root,self.config,self.doc)
        for field,value in (("brief","other scope"),("outcome","different"),("attempts",1)):
            doc=ledger.load(self.root,self.config)
            doc["tasks"][0][field]=value
            with self.assertRaises(ledger.LedgerError):
                ledger.save(self.root,self.config,doc)
        doc=ledger.load(self.root,self.config)
        doc["history"].clear()
        with self.assertRaises(ledger.LedgerError):
            ledger.save(self.root,self.config,doc)

    def test_malformed_ledger_is_preserved_not_reinitialized(self):
        import json
        self.add("one")
        ledger.save(self.root,self.config,self.doc)
        path=ledger.path(self.root,self.config)
        good=json.loads(path.read_bytes())
        for raw in (b'{"version":1,"version":1}',b'{}',b'null',
                    json.dumps({**good,"tasks":good["tasks"]*2}).encode()):
            path.write_bytes(raw)
            with self.assertRaises(ledger.LedgerError):
                ledger.load(self.root,self.config)
            self.assertEqual(path.read_bytes(),raw)

    def test_cycle_and_orphan_are_rejected_on_save(self):
        self.add("one")
        self.add("two",depends_on=["one"])
        ledger.save(self.root,self.config,self.doc)
        path=ledger.path(self.root,self.config)
        before=path.read_bytes()
        for deps in (["two"],["missing"]):
            self.doc["tasks"][0]["depends_on"]=deps
            with self.assertRaises(ledger.LedgerError):
                ledger.save(self.root,self.config,self.doc)
            self.assertEqual(path.read_bytes(),before)

    def test_clock_rollback_cannot_renew_or_release(self):
        self.add("one")
        now=utc_now()
        ledger.register_worker(self.doc,worker_id="w1",host="lab",now=now)
        token=ledger.lease_task(self.doc,task_id="one",worker_id="w1",now=now)["lease"]["token"]
        before=ledger.snapshot(self.doc)
        for op in (ledger.renew_lease,ledger.release_lease):
            with self.assertRaises(ledger.LedgerError):
                op(self.doc,task_id="one",worker_id="w1",lease_token=token,
                   now=now-timedelta(seconds=5))
        self.assertEqual(before,self.doc)

    def test_worker_heartbeat_rollback_blocks_every_lease_disposition(self):
        self.add("one")
        now=utc_now()
        ledger.register_worker(self.doc,worker_id="w1",host="lab",now=now)
        token=ledger.lease_task(self.doc,task_id="one",worker_id="w1",now=now)["lease"]["token"]
        ledger.heartbeat_worker(self.doc,worker_id="w1",now=now+timedelta(seconds=20))
        before=ledger.snapshot(self.doc)
        for action in (ledger.renew_lease,ledger.release_lease,ledger.finish_task):
            kwargs={"state":"done"} if action is ledger.finish_task else {}
            with self.assertRaisesRegex(ledger.LedgerError,"heartbeat clock rollback"):
                action(self.doc,task_id="one",worker_id="w1",lease_token=token,
                       now=now+timedelta(seconds=10),**kwargs)
            self.assertEqual(self.doc,before)
        ledger.release_lease(self.doc,task_id="one",worker_id="w1",lease_token=token,
                             now=now+timedelta(seconds=21))
        self.assertEqual(ledger.task(self.doc,"one")["state"],"pending")

    def test_persisted_retained_lease_cannot_change_owner_or_acquisition(self):
        self.add("one")
        now=utc_now()
        ledger.register_worker(self.doc,worker_id="w1",host="lab",now=now)
        ledger.register_worker(self.doc,worker_id="w2",host="other",now=now)
        ledger.lease_task(self.doc,task_id="one",worker_id="w1",now=now)
        ledger.save(self.root,self.config,self.doc)
        path=ledger.path(self.root,self.config)
        raw=path.read_bytes()
        for fields in ({"worker_id":"w2","host":"other"},
                       {"acquired_at":ledger._stamp(now-timedelta(seconds=1))}):
            candidate=ledger.load(self.root,self.config)
            ledger.task(candidate,"one")["lease"].update(fields)
            with self.assertRaisesRegex(ledger.LedgerError,"retained lease identity"):
                ledger.save(self.root,self.config,candidate)
            self.assertEqual(path.read_bytes(),raw)
        candidate=ledger.load(self.root,self.config)
        candidate["workers"]["w1"]["capacity"]=2
        with self.assertRaisesRegex(ledger.LedgerError,"retained lease worker identity"):
            ledger.save(self.root,self.config,candidate)
        self.assertEqual(path.read_bytes(),raw)

    def test_worker_identity_cannot_change_with_active_lease(self):
        self.add("one")
        ledger.register_worker(self.doc,worker_id="w1",host="lab",node_id="one")
        ledger.lease_task(self.doc,task_id="one",worker_id="w1")
        before=ledger.snapshot(self.doc)
        for fields in ({"node_id":"other"},{"node_id":"one","capacity":2}):
            with self.assertRaises(ledger.LedgerError):
                ledger.register_worker(self.doc,worker_id="w1",host="lab",**fields)
        self.assertEqual(before,self.doc)

    def test_existing_queue_scope_excludes_only_same_repository(self):
        self.add("one")
        self.add("other",repository="lab/other")
        q=queue_module.load(self.root,self.config)
        queue_module.add(q,queue_module.make_item(item_id="external",title="external",
                         repository="LAB/APP",brief="external"))
        self.assertEqual(ledger.enqueue_ready(self.root,self.config,self.doc,q,limit=1),["other"])
        self.assertIsNone(queue_module.get(q,"one"))

    def test_queue_contract_tamper_and_terminal_regression_hold(self):
        self.add("one")
        q=queue_module.load(self.root,self.config)
        ledger.enqueue_ready(self.root,self.config,self.doc,q)
        row=queue_module.get(q,"one")
        row["brief"]="changed scope"
        with self.assertRaises(ledger.LedgerError):
            ledger.sync_from_queue(self.doc,q)
        row["brief"]="one"
        for key,value in (("native_target","src/a.js"),("depends_on",["unrelated"])):
            row[key]=value
            with self.assertRaises(ledger.LedgerError):
                ledger.sync_from_queue(self.doc,q)
            row.pop(key)
        row["depends_on"]=[]
        queue_module.touch(row,state="done")
        ledger.sync_from_queue(self.doc,q)
        queue_module.touch(row,state="pending")
        with self.assertRaises(ledger.LedgerError):
            ledger.sync_from_queue(self.doc,q)

    def test_cross_repository_priority_and_persistence(self):
        self.add("low", repository="lab/one", priority="P3")
        self.add("urgent", repository="lab/two", priority="P0")
        self.add("normal", repository="lab/one", priority="P2")
        self.assertEqual([row["id"] for row in ledger.ready_tasks(self.doc)],
                         ["urgent", "normal", "low"])
        self.assertEqual([row["id"] for row in ledger.ready_tasks(
            self.doc, repository="lab/one")], ["normal", "low"])
        ledger.save(self.root, self.config, self.doc)
        reloaded = ledger.load(self.root, self.config)
        self.assertEqual(len(reloaded["tasks"]), 3)
        self.assertEqual(ledger.summary(reloaded)["repositories"],
                         ["lab/one", "lab/two"])

    def test_duplicate_prevention_uses_semantic_fingerprint(self):
        self.add("fix-1", title="Fix Windows path normalization", source="issue-7")
        with self.assertRaises(ledger.LedgerError):
            self.add("fix-2", title="fix windows   path normalization!!", source="issue-7")
        with self.assertRaises(ledger.LedgerError):
            self.add("fix-2b", title="Fix Windows path normalization", source="another-issue")
        self.add("other-repo", repository="lab/other",
                 title="Fix Windows path normalization", source="issue-7")
        self.assertIsNotNone(ledger.find_duplicate(
            self.doc, repository="lab/app", title="Fix Windows path normalization",
            source="issue-7"))
        ledger.finish_task(self.doc, task_id="fix-1", state="done")
        self.add("fix-3", title="Fix Windows path normalization", source="issue-7")

    def test_dependencies_block_ready_until_parent_done(self):
        self.add("parent")
        self.add("child", depends_on=["parent"])
        self.add("grandchild", depends_on=["child"])
        self.assertEqual([row["id"] for row in ledger.ready_tasks(self.doc)], ["parent"])
        self.assertEqual(ledger.dependency_status(self.doc, ledger.task(self.doc, "child"))[0],
                         "waiting")
        ledger.finish_task(self.doc, task_id="parent", state="done")
        self.assertEqual([row["id"] for row in ledger.ready_tasks(self.doc)], ["child"])
        ledger.finish_task(self.doc, task_id="child", state="done")
        self.assertEqual([row["id"] for row in ledger.ready_tasks(self.doc)], ["grandchild"])

    def test_failed_dependency_blocks_descendants(self):
        self.add("parent")
        self.add("child", depends_on=["parent"])
        self.add("grandchild", depends_on=["child"])
        ledger.finish_task(self.doc, task_id="parent", state="failed", note="provider error")
        self.assertEqual(ledger.task(self.doc, "child")["state"], "blocked")
        self.assertEqual(ledger.task(self.doc, "grandchild")["state"], "blocked")
        self.assertEqual(ledger.ready_tasks(self.doc), [])

    def test_blocked_parent_blocks_descendants(self):
        self.add("parent")
        self.add("child", depends_on=["parent"])
        self.add("grandchild", depends_on=["child"])
        ledger.finish_task(self.doc, task_id="parent", state="blocked", note="parent blocked")
        self.assertEqual(ledger.task(self.doc, "child")["state"], "blocked")
        self.assertEqual(ledger.task(self.doc, "grandchild")["state"], "blocked")

    def test_unknown_dependency_and_cycle_are_rejected(self):
        with self.assertRaises(ledger.LedgerError):
            self.add("child", depends_on=["missing"])
        self.add("a")
        self.add("b", depends_on=["a"])
        with self.assertRaises(ledger.LedgerError):
            self.add("self", depends_on=["self"])
        # Defensive guard: a corrupted/imported document that already contains
        # a cycle cannot be extended into another cycle.
        ledger.task(self.doc, "a")["depends_on"] = ["b"]
        with self.assertRaises(ledger.LedgerError):
            ledger._check_cycle(self.doc, "a", ["b"])

    def test_worker_lease_host_exclusivity_capacity_and_expiry(self):
        self.add("parent")
        self.add("child", depends_on=["parent"])
        ledger.register_worker(self.doc, worker_id="w1", host="elitebook", capacity=2)
        ledger.register_worker(self.doc, worker_id="w2", host="lab", capacity=1)
        ledger.lease_task(self.doc, task_id="parent", worker_id="w1", ttl_seconds=60)
        self.assertEqual(ledger.task(self.doc, "parent")["state"], "leased")
        with self.assertRaises(ledger.LedgerError):
            ledger.lease_task(self.doc, task_id="child", worker_id="w2")
        with self.assertRaises(ledger.LedgerError):
            ledger.lease_task(self.doc, task_id="child", worker_id="w1")
        token = ledger.task(self.doc, "parent")["lease"]["token"]
        ledger.renew_lease(self.doc, task_id="parent", worker_id="w1",
                           lease_token=token, ttl_seconds=60)
        now = utc_now() + timedelta(seconds=120)
        reclaimed = ledger.sweep_expired(self.doc, now=now)
        self.assertEqual(reclaimed, ["parent"])
        self.assertEqual(ledger.task(self.doc, "parent")["state"], "leased")
        self.assertEqual(ledger.task(self.doc, "parent")["lease"]["token"], token)
        self.assertTrue(ledger.task(self.doc, "parent")["lease"]["quarantined_at"])
        self.assertEqual(ledger.sweep_expired(self.doc, now=now), [])

    def test_host_is_exclusive_across_workers(self):
        self.add("one", title="one")
        self.add("two", title="two")
        ledger.register_worker(self.doc, worker_id="w1", host="lab")
        ledger.register_worker(self.doc, worker_id="w2", host="LAB")
        ledger.lease_task(self.doc, task_id="one", worker_id="w1", ttl_seconds=600)
        with self.assertRaises(ledger.LedgerError):
            ledger.lease_task(self.doc, task_id="two", worker_id="w2", ttl_seconds=600)

    def test_promote_and_sync_engine_queue(self):
        self.add("parent")
        self.add("child", depends_on=["parent"])
        queue_doc = queue_module.load(self.root, self.config)
        created = ledger.enqueue_ready(self.root, self.config, self.doc, queue_doc)
        self.assertEqual(created, ["parent"])
        self.assertIsNotNone(queue_module.get(queue_doc, "parent"))
        item = queue_module.get(queue_doc, "parent")
        queue_module.touch(item, state="done", reason="verified", outcome="ok")
        changed = ledger.sync_from_queue(self.doc, queue_doc)
        self.assertIn("parent", changed)
        self.assertEqual(ledger.task(self.doc, "parent")["state"], "done")
        self.assertEqual(ledger.task(self.doc, "child")["state"], "pending")
        self.assertEqual(ledger.ready_tasks(self.doc)[0]["id"], "child")

    def test_stale_snapshots_cannot_overwrite_existing_rows(self):
        self.add("one")
        ledger.save(self.root, self.config, self.doc)
        a = ledger.load(self.root, self.config)
        b = ledger.load(self.root, self.config)
        ledger.finish_task(a, task_id="one", state="done")
        ledger.save(self.root, self.config, a)
        ledger.add_task(b, task_id="two", title="two", repository="lab/app")
        with self.assertRaisesRegex(ledger.LedgerError, "stale ledger"):
            ledger.save(self.root, self.config, b)
        final = ledger.load(self.root, self.config)
        self.assertEqual(ledger.task(final, "one")["state"], "done")
        self.assertIsNone(ledger.task(final, "two"))

    def test_expired_lease_retains_host_scope_and_rejects_stale_token(self):
        self.add("one")
        self.add("same", repository="LAB/APP")
        self.add("other", repository="lab/other")
        self.add("independent", repository="lab/independent")
        ledger.register_worker(self.doc, worker_id="w1", host="lab")
        ledger.register_worker(self.doc, worker_id="w2", host="other")
        ledger.register_worker(self.doc, worker_id="w3", host="lab")
        now = utc_now()
        old = ledger.lease_task(self.doc, task_id="one", worker_id="w1",
                                ttl_seconds=60, now=now)["lease"]["token"]
        later = now + timedelta(seconds=61)
        with self.assertRaises(ledger.LedgerError):
            ledger.finish_task(self.doc, task_id="one", state="done",
                               worker_id="w1", lease_token=old, now=later)
        self.assertEqual(ledger.sweep_expired(self.doc, now=later), ["one"])
        self.assertEqual(ledger.summary(self.doc)["quarantined_leases"], 1)
        # A clock rollback cannot make an explicitly quarantined token live.
        for operation in (ledger.renew_lease, ledger.release_lease):
            with self.assertRaises(ledger.LedgerError):
                operation(self.doc, task_id="one", worker_id="w1",
                          lease_token=old, now=now)
        for ident, worker in (("one", "w2"), ("same", "w2"), ("other", "w3")):
            with self.assertRaises(ledger.LedgerError):
                ledger.lease_task(self.doc, task_id=ident, worker_id=worker, now=later)
        self.assertNotIn("same", [r["id"] for r in ledger.ready_tasks(self.doc)])
        ledger.lease_task(self.doc, task_id="independent", worker_id="w2", now=later)
        self.assertEqual(ledger.task(self.doc, "one")["lease"]["token"], old)

    def test_explicit_live_release_reissues_new_token(self):
        self.add("one")
        ledger.register_worker(self.doc, worker_id="w1", host="lab")
        now = utc_now()
        old = ledger.lease_task(self.doc, task_id="one", worker_id="w1",
                                ttl_seconds=60, now=now)["lease"]["token"]
        ledger.release_lease(self.doc, task_id="one", worker_id="w1", lease_token=old, now=now)
        new = ledger.lease_task(self.doc, task_id="one", worker_id="w1",
                                ttl_seconds=60, now=now)["lease"]["token"]
        self.assertNotEqual(old, new)
        for operation in (ledger.renew_lease, ledger.release_lease):
            with self.assertRaises(ledger.LedgerError):
                operation(self.doc, task_id="one", worker_id="w1",
                          lease_token=old, now=now)
        with self.assertRaises(ledger.LedgerError):
            ledger.finish_task(self.doc, task_id="one", state="done", now=now)
        ledger.finish_task(self.doc, task_id="one", state="done",
                           worker_id="w1", lease_token=new, now=now)
        self.assertEqual(ledger.task(self.doc, "one")["state"], "done")

    def test_promote_does_not_overlap_repository_or_manual_lease(self):
        self.add("one", priority="P0")
        self.add("same", repository="LAB/APP")
        self.add("independent", repository="lab/other")
        ledger.register_worker(self.doc, worker_id="w1", host="lab")
        ledger.lease_task(self.doc, task_id="one", worker_id="w1")
        q = queue_module.load(self.root, self.config)
        self.assertEqual(ledger.enqueue_ready(self.root, self.config, self.doc, q), ["independent"])
        self.assertIsNone(queue_module.get(q, "same"))

    def test_promote_admits_one_per_repository(self):
        self.add("one", priority="P0")
        self.add("same", repository="LAB/APP")
        self.add("independent", repository="lab/other")
        q = queue_module.load(self.root, self.config)
        self.assertEqual(set(ledger.enqueue_ready(self.root, self.config, self.doc, q)),
                         {"one", "independent"})
        self.assertFalse(ledger.task(self.doc, "same").get("queued", False))

    def _race(self, commands):
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(len(commands))
        results = ctx.Queue()
        children = [ctx.Process(target=concurrent_cli,
                    args=(str(self.root), command, barrier, results))
                    for command in commands]
        try:
            for child in children:
                child.start()
            outcomes = [results.get(timeout=40) for _ in children]
            for child in children:
                child.join(timeout=10)
                self.assertEqual(child.exitcode, 0)
            return sorted(outcomes, key=str)
        finally:
            for child in children:
                if child.is_alive():
                    child.terminate()
                child.join(timeout=10)
            results.close()
            results.join_thread()

    def test_concurrent_lease_and_external_append_have_one_owner(self):
        cfg = config_module.load(self.root)
        doc = ledger.load(self.root, cfg)
        ledger.add_task(doc, task_id="one", title="one", repository="lab/app")
        ledger.register_worker(doc, worker_id="w1", host="lab")
        ledger.save(self.root, cfg, doc)
        self.assertEqual(self._race([["lease", "--id", "one", "--worker", "w1"],
                                     ["fixture-append"]]), [0, 1])
        doc = ledger.load(self.root, cfg)
        q = queue_module.load(self.root, cfg)
        ledger.validate_bridge(doc, q)
        self.assertEqual(ledger.summary(doc)["active_leases"] + len(q["items"]), 1)

    def test_concurrent_cli_same_task_has_one_lease(self):
        for command in (["add", "--id", "one", "--title", "one",
                         "--repository", "lab/app"],
                        ["worker-register", "--worker", "w1", "--host", "lab"],
                        ["worker-register", "--worker", "w2", "--host", "other"]):
            self.assertEqual(cli_module.main(["ledger", *command,
                                             "--root", str(self.root)]), 0)
        self.assertEqual(self._race([
            ["lease", "--id", "one", "--worker", "w1"],
            ["lease", "--id", "one", "--worker", "w2"]]), [0, 1])
        doc = ledger.load(self.root, config_module.load(self.root))
        self.assertEqual(ledger.summary(doc)["active_leases"], 1)

    def test_concurrent_cli_semantic_duplicate_has_one_task(self):
        self.assertEqual(self._race([
            ["add", "--id", "a", "--title", "same title", "--repository", "lab/app"],
            ["add", "--id", "b", "--title", "Same Title!", "--repository", "lab/app"]
        ]), [0, 1])
        doc = ledger.load(self.root, config_module.load(self.root))
        self.assertEqual(len(doc["tasks"]), 1)

    def test_queue_identity_conflict_fails_closed(self):
        self.add("one")
        queue_doc = queue_module.load(self.root, self.config)
        queue_module.add(queue_doc, queue_module.make_item(
            item_id="one", title="unrelated", repository="lab/app", brief="x"))
        with self.assertRaises(ledger.LedgerError):
            ledger.enqueue_ready(self.root, self.config, self.doc, queue_doc)
        with self.assertRaises(ledger.LedgerError):
            ledger.sync_from_queue(self.doc, queue_doc)

    def test_late_queue_conflict_preserves_both_in_memory_inventories(self):
        self.add("first",repository="lab/first",priority="P0")
        self.add("second",repository="lab/second")
        q=queue_module.load(self.root,self.config)
        queue_module.add(q,queue_module.make_item(item_id="second",title="different",
                         repository="lab/second",brief="different"))
        before=ledger.snapshot(self.doc)
        prior=queue_module.snapshot(q)
        with self.assertRaises(ledger.LedgerError):
            ledger.enqueue_ready(self.root,self.config,self.doc,q)
        self.assertEqual(self.doc,before)
        self.assertEqual(q,prior)

    def test_late_sync_conflict_does_not_adopt_earlier_outcome(self):
        self.add("first",repository="lab/first")
        self.add("second",repository="lab/second")
        q=queue_module.load(self.root,self.config)
        ledger.enqueue_ready(self.root,self.config,self.doc,q)
        queue_module.touch(queue_module.get(q,"first"),state="done")
        queue_module.get(q,"second")["brief"]="changed scope"
        before=ledger.snapshot(self.doc)
        with self.assertRaises(ledger.LedgerError):
            ledger.sync_from_queue(self.doc,q)
        self.assertEqual(self.doc,before)

    def test_adoption_requires_pending_and_exact_default_branch(self):
        self.add("one")
        before=ledger.snapshot(self.doc)
        q=queue_module.load(self.root,self.config)
        ledger.enqueue_ready(self.root,self.config,self.doc,q)
        item=queue_module.get(q,"one")
        item["branch"]="other/branch"
        with self.assertRaises(ledger.LedgerError):
            ledger.enqueue_ready(self.root,self.config,before,q)
        item["branch"]="granada/one"
        queue_module.touch(item,state="done")
        with self.assertRaises(ledger.LedgerError):
            ledger.enqueue_ready(self.root,self.config,before,q)
        self.assertFalse(ledger.task(before,"one").get("queued",False))
        ledger.sync_from_queue(before,q)
        self.assertEqual(ledger.task(before,"one")["state"],"done")

    def test_blocked_attempt_holds_repository_until_independent_review(self):
        self.add("one",priority="P0")
        self.add("same",repository="LAB/APP")
        self.add("other",repository="lab/other")
        ledger.register_worker(self.doc,worker_id="w1",host="lab")
        q=queue_module.load(self.root,self.config)
        ledger.enqueue_ready(self.root,self.config,self.doc,q,limit=1)
        item=queue_module.get(q,"one")
        item["attempts"]=1
        queue_module.touch(item,state="blocked",outcome="recovery_review")
        self.assertEqual(ledger.sync_from_queue(self.doc,q),["one"])
        row=ledger.task(self.doc,"one")
        self.assertEqual(row["state"],"leased")
        self.assertTrue(row["lease"]["quarantined_at"])
        self.assertEqual(ledger.summary(self.doc)["quarantined_leases"],1)
        before=ledger.snapshot(self.doc)
        self.assertEqual(ledger.sync_from_queue(self.doc,q),[])
        self.assertEqual(before,self.doc)
        with self.assertRaises(ledger.LedgerError):
            ledger.lease_task(self.doc,task_id="same",worker_id="w1")
        self.assertEqual(ledger.enqueue_ready(self.root,self.config,self.doc,q),["other"])
        item=queue_module.get(q,"one")
        queue_module.touch(item,state="done")
        before=ledger.snapshot(self.doc)
        with self.assertRaises(ledger.LedgerError):
            ledger.sync_from_queue(self.doc,q)
        self.assertEqual(self.doc,before)

    def test_never_started_dependency_block_does_not_claim_exit(self):
        self.add("one")
        q=queue_module.load(self.root,self.config)
        ledger.enqueue_ready(self.root,self.config,self.doc,q)
        queue_module.touch(queue_module.get(q,"one"),state="blocked",outcome="dependency_failed")
        ledger.sync_from_queue(self.doc,q)
        self.assertEqual(ledger.task(self.doc,"one")["state"],"blocked")
        self.assertEqual(ledger.summary(self.doc)["quarantined_leases"],0)

    def test_terminal_completion_is_idempotent_not_rewrite(self):
        self.add("one")
        ledger.finish_task(self.doc,task_id="one",state="done",outcome="verified",note="proof")
        before=ledger.snapshot(self.doc)
        ledger.finish_task(self.doc,task_id="one",state="done")
        self.assertEqual(self.doc,before)
        with self.assertRaises(ledger.LedgerError):
            ledger.finish_task(self.doc,task_id="one",state="done",note="replacement")
        self.assertEqual(self.doc,before)

    def test_missing_projected_dependency_blocks_queue_adoption(self):
        self.add("parent")
        self.add("child",depends_on=["parent"])
        q=queue_module.load(self.root,self.config)
        ledger.enqueue_ready(self.root,self.config,self.doc,q)
        queue_module.touch(queue_module.get(q,"parent"),state="done")
        ledger.sync_from_queue(self.doc,q)
        ledger.enqueue_ready(self.root,self.config,self.doc,q)
        child=queue_module.get(q,"child")
        self.assertEqual(child["depends_on"],["parent"])
        child["depends_on"]=[]
        before=ledger.snapshot(self.doc)
        with self.assertRaises(ledger.LedgerError):
            ledger.sync_from_queue(self.doc,q)
        self.assertEqual(self.doc,before)

    def test_orphan_queue_origin_cannot_be_silently_ignored(self):
        self.add("one")
        q=queue_module.load(self.root,self.config)
        item=queue_module.make_item(item_id="unknown",title="unknown",
                 repository="lab/other",brief="unknown",branch="granada/unknown")
        item["ledger_origin"]="unknown"
        queue_module.add(q,item)
        before=ledger.snapshot(self.doc)
        with self.assertRaises(ledger.LedgerError):
            ledger.enqueue_ready(self.root,self.config,self.doc,q)
        with self.assertRaises(ledger.LedgerError):
            ledger.sync_from_queue(self.doc,q)
        self.assertEqual(self.doc,before)

    def test_manual_and_forged_queue_completion_require_completed_parent(self):
        self.add("parent",repository="lab/parent")
        self.add("child",repository="lab/child",depends_on=["parent"])
        before=ledger.snapshot(self.doc)
        with self.assertRaises(ledger.LedgerError):
            ledger.finish_task(self.doc,task_id="child",state="done")
        q=queue_module.load(self.root,self.config)
        item=queue_module.make_item(item_id="child",title="child",
                 repository="lab/child",brief="child",branch="granada/child")
        item["ledger_origin"]="child"
        queue_module.add(q,item)
        queue_module.touch(item,state="done")
        with self.assertRaises(ledger.LedgerError):
            ledger.sync_from_queue(self.doc,q)
        self.assertEqual(self.doc,before)

    def test_queue_crash_window_recovers_marker_without_manual_lease(self):
        self.add("one")
        ledger.register_worker(self.doc, worker_id="w1", host="lab")
        before = ledger.snapshot(self.doc)
        queue_doc = queue_module.load(self.root, self.config)
        ledger.enqueue_ready(self.root, self.config, self.doc, queue_doc)
        ledger.sync_from_queue(before, queue_doc)
        self.assertTrue(ledger.task(before, "one")["queued"])
        with self.assertRaises(ledger.LedgerError):
            ledger.lease_task(before, task_id="one", worker_id="w1")
        queue_module.touch(queue_module.get(queue_doc, "one"), state="running")
        ledger.sync_from_queue(before, queue_doc)
        self.assertEqual(ledger.sweep_expired(
            before, now=utc_now() + timedelta(days=2)), [])
        queue_module.touch(queue_module.get(queue_doc, "one"), state="pending")
        ledger.sync_from_queue(before, queue_doc)
        self.assertEqual(ledger.task(before, "one")["state"], "pending")
        self.assertTrue(ledger.task(before, "one")["queued"])
        self.assertIsNone(ledger.task(before, "one")["lease"])
        queue_module.touch(queue_module.get(queue_doc, "one"), state="done")
        ledger.sync_from_queue(before, queue_doc)
        self.assertEqual(ledger.task(before, "one")["state"], "done")
        self.assertEqual(ledger.sync_from_queue(before, queue_doc), [])

    def test_cli_ledger_round_trip(self):
        code = cli_module.main([
            "ledger", "add", "--root", str(self.root),
            "--id", "cli-task", "--title", "CLI task",
            "--repository", "lab/app", "--priority", "P0",
        ])
        self.assertEqual(code, 0)
        code = cli_module.main([
            "ledger", "worker-register", "--root", str(self.root),
            "--worker", "w1", "--host", "elitebook",
        ])
        self.assertEqual(code, 0)
        code = cli_module.main([
            "ledger", "lease", "--root", str(self.root),
            "--id", "cli-task", "--worker", "w1", "--ttl", "120",
        ])
        self.assertEqual(code, 0)
        cli_config = config_module.load(self.root)
        doc = ledger.load(self.root, cli_config)
        row = ledger.task(doc, "cli-task")
        self.assertEqual(row["state"], "leased")
        self.assertEqual(cli_module.main([
            "ledger", "complete", "--root", str(self.root), "--id", "cli-task",
            "--worker", "w1", "--lease-token", row["lease"]["token"],
        ]), 0)
        self.assertEqual(ledger.task(ledger.load(self.root, cli_config),
                                     "cli-task")["state"], "done")


class QueueDependencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = ledger_config(self.root)
        self.doc = queue_module.load(self.root, self.config)

    def item(self, item_id, **kwargs):
        defaults = dict(item_id=item_id, title=item_id, repository="lab/app",
                        brief=item_id)
        defaults.update(kwargs)
        return queue_module.make_item(**defaults)

    def test_reverse_order_long_dependency_chain_reconciles_in_one_pass(self):
        # Import order is arbitrary; use a real bounded queue document.
        rows=[self.item("item-"+str(i),depends_on=["item-"+str(i-1)] if i else [])
              for i in range(1500)]
        queue_module.touch(rows[0],state="failed")
        self.doc["items"]=[self.item("independent"),*reversed(rows)]
        queue_module.validate(self.doc)
        changed=queue_module.reconcile_dependencies(self.doc)
        self.assertEqual(len(changed),1499)
        self.assertEqual(queue_module.reconcile_dependencies(self.doc),[])
        self.assertEqual([row["id"] for row in queue_module.pending(self.doc)],["independent"])

    def test_concurrent_duplicate_fingerprint_is_rejected_without_losing_first_writer(self):
        a=queue_module.load(self.root,self.config)
        b=queue_module.load(self.root,self.config)
        queue_module.add(a,self.item("first",title="Same work"))
        queue_module.add(b,self.item("second",title="same WORK",repository="LAB/APP"))
        queue_module.save(self.root,self.config,a)
        path=queue_module.path(self.root,self.config)
        before=path.read_bytes()
        with self.assertRaisesRegex(queue_module.QueueError,"duplicates active work"):
            queue_module.save(self.root,self.config,b)
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual([r["id"] for r in queue_module.load(self.root,self.config)["items"]],["first"])

    def test_queue_cannot_rewrite_task_scope_attempt_or_terminal_evidence(self):
        queue_module.add(self.doc,self.item("one"))
        queue_module.save(self.root,self.config,self.doc)
        path=queue_module.path(self.root,self.config)
        for key,value in (("brief","changed"),("priority","P3"),("verify_command",["other"])):
            stale=queue_module.load(self.root,self.config)
            before=path.read_bytes()
            stale["items"][0][key]=value
            with self.assertRaisesRegex(queue_module.QueueError,"durable queue identity"):
                queue_module.save(self.root,self.config,stale)
            self.assertEqual(path.read_bytes(),before)
        self.doc["items"][0]["branch"]="granada/one"
        self.doc["items"][0]["attempts"]=1
        queue_module.save(self.root,self.config,self.doc)
        stale=queue_module.load(self.root,self.config)
        stale["items"][0]["attempts"]=0
        with self.assertRaisesRegex(queue_module.QueueError,"attempt counter"):
            queue_module.save(self.root,self.config,stale)
        queue_module.touch(self.doc["items"][0],state="done",outcome="ok")
        queue_module.save(self.root,self.config,self.doc)
        before=path.read_bytes()
        self.doc["items"][0]["last_outcome"]="other"
        with self.assertRaisesRegex(queue_module.QueueError,"terminal queue evidence"):
            queue_module.save(self.root,self.config,self.doc)
        self.assertEqual(path.read_bytes(),before)

    def test_equal_byte_queue_replacement_does_not_authorize_stale_transition(self):
        queue_module.add(self.doc,self.item("one"))
        queue_module.save(self.root,self.config,self.doc)
        path=queue_module.path(self.root,self.config)
        before=path.read_bytes()
        other=path.with_suffix(".replacement")
        other.write_bytes(before)
        other.replace(path)
        queue_module.touch(queue_module.get(self.doc,"one"),state="running")
        with self.assertRaisesRegex(queue_module.QueueError,"stale queue generation"):
            queue_module.save(self.root,self.config,self.doc)
        self.assertEqual(path.read_bytes(),before)

    def test_concurrent_real_append_still_merges_without_rewriting_existing_rows(self):
        queue_module.add(self.doc,self.item("one"))
        queue_module.save(self.root,self.config,self.doc)
        queue_module.append_items(self.root,self.config,[self.item("two")])
        queue_module.touch(queue_module.get(self.doc,"one"),state="done")
        queue_module.save(self.root,self.config,self.doc)
        self.assertEqual([row["id"] for row in self.doc["items"]],["one","two"])
        self.assertEqual(queue_module.get(self.doc,"one")["state"],"done")
        queue_module.save(self.root,self.config,self.doc)
        self.assertEqual(queue_module.load(self.root,self.config),self.doc)

    def test_pending_respects_dependencies(self):
        queue_module.add(self.doc, self.item("parent"))
        queue_module.add(self.doc, self.item("child", depends_on=["parent"]))
        self.assertEqual([row["id"] for row in queue_module.pending(self.doc)], ["parent"])
        queue_module.touch(queue_module.get(self.doc, "parent"), state="done")
        self.assertEqual([row["id"] for row in queue_module.pending(self.doc)], ["child"])

    def test_failed_dependency_blocks_dependents(self):
        queue_module.add(self.doc, self.item("parent"))
        queue_module.add(self.doc, self.item("child", depends_on=["parent"]))
        blocked = queue_module.block_dependents(self.doc, "parent", "quota exhausted")
        self.assertEqual(blocked, ["child"])
        self.assertEqual(queue_module.get(self.doc, "child")["state"], "blocked")

    def test_blocked_dependency_blocks_descendants_on_reconcile(self):
        queue_module.add(self.doc, self.item("parent"))
        queue_module.add(self.doc, self.item("child", depends_on=["parent"]))
        queue_module.add(self.doc, self.item("grandchild", depends_on=["child"]))
        queue_module.touch(queue_module.get(self.doc, "parent"), state="blocked")
        changed = queue_module.reconcile_dependencies(self.doc)
        self.assertEqual(changed, ["child", "grandchild"])
        self.assertEqual(queue_module.get(self.doc, "child")["state"], "blocked")
        self.assertEqual(queue_module.get(self.doc, "grandchild")["state"], "blocked")

    def test_fingerprint_duplicate_and_unknown_dependency(self):
        queue_module.add(self.doc, self.item("one", title="Same title"))
        with self.assertRaises(queue_module.QueueError):
            queue_module.add(self.doc, self.item("two", title="same TITLE"))
        queue_module.add(self.doc, self.item("copy", title="Same title"), allow_duplicate=True)
        with self.assertRaises(queue_module.QueueError):
            queue_module.add(self.doc, self.item("orphan", depends_on=["nope"]))

    def test_missing_dependency_is_reconciled(self):
        queue_module.add(self.doc, self.item("parent"))
        queue_module.add(self.doc, self.item("child", depends_on=["parent"]))
        self.doc["items"] = [row for row in self.doc["items"] if row["id"] != "parent"]
        changed = queue_module.reconcile_dependencies(self.doc)
        self.assertEqual(changed, ["child"])
        self.assertEqual(queue_module.get(self.doc, "child")["state"], "blocked")


if __name__ == "__main__":
    unittest.main()
