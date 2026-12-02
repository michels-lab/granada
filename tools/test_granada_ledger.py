"""Regression tests for the persistent multi-repository ledger.

No network, provider, worker launch or real coordinator state is touched.
"""

from __future__ import annotations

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
        ledger.renew_lease(self.doc, task_id="parent", worker_id="w1", ttl_seconds=60)
        now = utc_now() + timedelta(seconds=120)
        reclaimed = ledger.sweep_expired(self.doc, now=now)
        self.assertEqual(reclaimed, ["parent"])
        self.assertEqual(ledger.task(self.doc, "parent")["state"], "pending")
        self.assertEqual(ledger.task(self.doc, "parent")["lease"], None)

    def test_host_is_exclusive_across_workers(self):
        self.add("one", title="one")
        self.add("two", title="two")
        ledger.register_worker(self.doc, worker_id="w1", host="lab")
        ledger.register_worker(self.doc, worker_id="w2", host="lab")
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
        queue_module.add(
            queue_doc, queue_module.make_item(
                item_id="child", title="child", repository="lab/app",
                brief="child", depends_on=["parent"]))
        item = queue_module.get(queue_doc, "parent")
        queue_module.touch(item, state="done", reason="verified", outcome="ok")
        changed = ledger.sync_from_queue(self.doc, queue_doc)
        self.assertIn("parent", changed)
        self.assertEqual(ledger.task(self.doc, "parent")["state"], "done")
        self.assertEqual(ledger.task(self.doc, "child")["state"], "pending")
        self.assertEqual(ledger.ready_tasks(self.doc)[0]["id"], "child")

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
        self.assertEqual(ledger.task(doc, "cli-task")["state"], "leased")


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
