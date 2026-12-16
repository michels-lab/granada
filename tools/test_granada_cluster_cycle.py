"""Scheduler regression tests with fake workers and a disposable real Git remote."""
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from granada_engine import cluster, master_bridge as bridge, source_contract
from granada_engine.cluster_cycle import Contract, Result, Journal, Cycle, run_bounded

A = "a" * 40
B = "b" * 40
REPO = "michels-lab/FoamLens"


def item(task_id, repo=REPO):
    return {"id": task_id, "repository": repo, "priority": "P1",
            "execution": "ready", "claim_status": "unclaimed",
            "capability": "implementation", "eligible": True}


class CycleTests(unittest.TestCase):
    def setUp(self):
        fixture=patch.object(bridge,"_legacy_fixture_enabled",return_value=True)
        fixture.start()
        self.addCleanup(fixture.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "journal.json"
        self.node = cluster.node_profile("lab")
        self.authority = Mock()
        self.authority.read_plan.return_value = {"tasks": [item("photo")]}
        self.authority.claim.side_effect = lambda task, owner, branch, **kw: {
            "task_id": task, "repository": REPO, "owner": owner,
            "branch": branch, "claim_commit": B,
            "granada_cluster": self.node.claim_metadata()}
        self.authority.verify_claim.return_value = True
        self.authority.release.return_value = B
        self.probe = Mock(return_value=(True, "ready"))
        self.executor = Mock(return_value=Result("candidate", "syntax only", A))
        self.contract = Contract("photo", REPO, A, "frontend/helper.js", "bounded change")

    def cycle(self):
        return Cycle(self.authority, self.node, Journal(self.path),
                     [self.contract], self.probe, self.executor)

    def test_migration_holds_before_probe_or_new_journal(self):
        with patch.object(bridge,"_legacy_fixture_enabled",return_value=False):
            result=self.cycle().tick()
        self.assertEqual(result["state"],"migration_hold")
        self.assertFalse(result["dispatch_allowed"])
        self.probe.assert_not_called()
        self.executor.assert_not_called()
        self.authority.claim.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_success_stays_reserved_for_review(self):
        self.assertEqual(self.cycle().tick()["state"], "review_required")
        self.assertEqual(Journal(self.path).doc["active"]["result"]["commit"], A)
        self.authority.release.assert_not_called()
        self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.executor.assert_called_once()

    def test_uncertain_claim_never_dispatches_or_retries(self):
        self.authority.claim.side_effect = bridge.BridgeError("ambiguous transport")
        self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.executor.assert_not_called()
        self.authority.claim.assert_called_once()

    def test_failed_finish_keeps_released_record_and_never_repeats_release(self):
        from granada_engine import cluster_cycle
        self.executor.return_value = Result("blocked", "test failed", exit_confirmed=True)
        original = cluster_cycle.save_json
        def write(path, doc, **kwargs):
            if doc["active"] is None and doc["history"]:
                raise OSError("fixture disk full during finish")
            return original(path, doc, **kwargs)
        with unittest.mock.patch.object(cluster_cycle, "save_json", side_effect=write):
            self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.assertEqual(Journal(self.path).doc["active"]["phase"], "released")
        self.assertEqual(Journal(self.path).doc["active"]["handoff_sha"], B)
        self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.authority.release.assert_called_once()
        self.executor.assert_called_once()

    def test_stale_journal_writer_preserves_newer_durable_intent(self):
        stale = Journal(self.path)
        current = Journal(self.path)
        current.begin(item("photo"), "fixture-owner", "granada/fixture", self.node, self.contract)
        before = self.path.read_bytes()
        with self.assertRaises(cluster.ClusterError):
            stale.begin(item("other"), "other-owner", "granada/other", self.node)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertIsNone(stale.doc["active"])


    def test_byte_equal_semantics_are_not_an_exact_cluster_preimage(self):
        journal=Journal(self.path)
        journal.begin(item("photo"),"fixture-owner","granada/fixture",self.node,self.contract)
        self.path.write_bytes(self.path.read_bytes()+b" ")
        before=self.path.read_bytes()
        with self.assertRaises(cluster.ClusterError):
            journal.phase("claimed",claim_commit=B)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(journal.doc["active"]["phase"],"claim_intent")

    def test_failed_phase_write_does_not_advance_in_memory(self):
        from granada_engine import cluster_cycle
        journal = Journal(self.path)
        journal.begin(item("photo"), "fixture-owner", "granada/fixture", self.node, self.contract)
        before = self.path.read_bytes()
        with unittest.mock.patch.object(cluster_cycle, "save_json", side_effect=OSError("fixture failure")):
            with self.assertRaises(OSError):
                journal.phase("claimed", claim_commit=B)
        self.assertEqual(journal.doc["active"]["phase"], "claim_intent")
        self.assertEqual(self.path.read_bytes(), before)

    def test_executor_error_preserves_reservation(self):
        self.executor.side_effect = OSError("worker lost")
        self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.authority.release.assert_not_called()

    def test_blocked_handoff_then_independent_selection(self):
        self.executor.return_value = Result("blocked", "test failed", exit_confirmed=True)
        self.authority.read_plan.side_effect = [{"tasks": [item("photo")]}, {"tasks": []}]
        results = run_bounded(self.cycle(), 3)
        self.assertEqual([r["state"] for r in results], ["blocked", "idle"])
        doc = Journal(self.path).doc
        self.assertIsNone(doc["active"])
        self.assertEqual(doc["history"][0]["handoff_sha"], B)
        self.assertEqual(doc["attempted"], ["photo"])

    def test_unconfirmed_blocked_worker_is_not_released(self):
        self.executor.return_value = Result("blocked", "worker lost")
        self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.authority.release.assert_not_called()
        self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.executor.assert_called_once()

    def test_fresh_claim_fence_before_executor(self):
        self.authority.verify_claim.side_effect = bridge.BridgeError("master moved")
        self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.executor.assert_not_called()
        self.authority.release.assert_not_called()

    def test_missing_claim_commit_never_executes(self):
        original = self.authority.claim.side_effect
        def no_commit(*args, **kwargs):
            row = original(*args, **kwargs)
            row.pop("claim_commit")
            return row
        self.authority.claim.side_effect = no_commit
        self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.executor.assert_not_called()

    def test_no_contract_no_dispatch(self):
        cycle = Cycle(self.authority, self.node, Journal(self.path), [], self.probe, self.executor)
        self.assertEqual(cycle.tick()["state"], "idle")
        self.authority.claim.assert_not_called()

    def test_unavailable_no_claim(self):
        self.probe.return_value = (False, "RAM")
        self.assertEqual(self.cycle().tick()["state"], "unavailable")
        self.authority.claim.assert_not_called()

    def test_missing_release_proof_preserves_active(self):
        self.executor.return_value = Result("blocked", "verification failed", exit_confirmed=True)
        self.authority.release.return_value = ""
        self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.assertIsNotNone(Journal(self.path).doc["active"])

    def test_crashed_release_requires_fresh_external_reconciliation(self):
        self.executor.return_value = Result("blocked", "test failed", exit_confirmed=True)
        with unittest.mock.patch.object(Journal, "finish", side_effect=SystemExit("crash")):
            with self.assertRaises(SystemExit):
                self.cycle().tick()
        before = self.path.read_bytes()
        self.assertEqual(Journal(self.path).doc["active"]["phase"], "released")
        self.assertEqual(self.cycle().tick()["state"], "reconcile")
        self.assertEqual(self.path.read_bytes(), before)
        self.executor.assert_called_once()
        self.authority.release.assert_called_once()

    def test_invalid_attempt_history_rejected_without_dispatch(self):
        for doc in (
            {"version": True, "active": None, "attempted": [], "history": []},
            {"version": 1, "attempted": [], "history": []},
            {"version": 1, "active": None, "attempted": ["photo"], "history": []},
            {"version": 1, "active": None, "attempted": ["photo", "photo"], "history": []},
            {"version": 1, "active": {"phase": "released"}, "attempted": [], "history": []},
        ):
            self.path.write_text(json.dumps(doc), encoding="utf-8")
            before = self.path.read_bytes()
            with self.assertRaises(cluster.ClusterError):
                self.cycle()
            self.assertEqual(self.path.read_bytes(), before)
        self.executor.assert_not_called()
        self.authority.claim.assert_not_called()

    def test_package_source_moves_after_claim_no_worker_launch(self):
        package = source_contract.PackageContract("photo", REPO, A,
            (source_contract.Change("helper.py", "add", "python"),), "scope")
        original = self.authority.claim.side_effect
        def claim(*args, **kwargs):
            return {**original(*args, **kwargs), "granada_contract": package.claim_metadata()}
        self.authority.claim.side_effect = claim
        check = Mock(side_effect=[package.source_proof(), {}])
        cycle = Cycle(self.authority, self.node, Journal(self.path), [package],
                      self.probe, self.executor, source_check=check)
        self.assertEqual(cycle.tick()["state"], "blocked")
        self.executor.assert_not_called()
        self.authority.release.assert_called_once()

    def test_package_mismatched_published_digest_never_launches(self):
        package = source_contract.PackageContract("photo", REPO, A,
            (source_contract.Change("helper.py", "add", "python"),), "scope")
        cycle = Cycle(self.authority, self.node, Journal(self.path), [package],
                      self.probe, self.executor, source_check=lambda c: c.source_proof())
        self.assertEqual(cycle.tick()["state"], "reconcile")
        self.executor.assert_not_called()
        self.authority.release.assert_not_called()

    def test_unsafe_contract_rejected(self):
        for path in ("../helper.js", "x/../../evil.js", "file.py", "x/y.js;cmd"):
            with self.assertRaises(ValueError):
                Contract("photo", REPO, A, path, "brief")


@unittest.skipUnless(shutil.which("git"), "Git required")
class GitRaceTests(unittest.TestCase):
    """Competing non-force pushes to a real disposable bare repo."""
    def test_only_one_claim_wins(self):
        fixture=patch.object(bridge,"_legacy_fixture_enabled",return_value=True)
        fixture.start()
        self.addCleanup(fixture.stop)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            remote, seed = root / "remote.git", root / "seed"
            def git(cwd, *args):
                return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                    capture_output=True, text=True, timeout=30).stdout.strip()
            git(root, "init", "--bare", str(remote))
            git(root, "init", "-b", "main", str(seed))
            git(seed, "config", "user.name", "Granada fixture")
            git(seed, "config", "user.email", "fixture@example.invalid")
            docs = {
                bridge.QUEUE: {"version": 7, "items": [item("photo")]},
                bridge.CLAIMS: {"version": 1, "claims": {}, "history": []},
                bridge.HANDOFFS: {"latest": {}},
                bridge.APPS: {"version": 2, "authority_repository": bridge.MASTER,
                              "projects": [{"repository": REPO, "role": "application"}]},
            }
            for path, doc in docs.items():
                target = seed / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(doc), encoding="utf-8")
            git(seed, "add", ".")
            git(seed, "commit", "-m", "fixture")
            git(seed, "push", str(remote), "HEAD:refs/heads/main")
            barrier = threading.Barrier(2, timeout=30)
            class LocalFixture(bridge.MasterCheckout):
                def __init__(self, path):
                    self.root = path
                def git(self, *args):
                    if "push" in args:
                        barrier.wait()
                    return super().git(*args)
            checkouts = []
            for name in ("lab", "home"):
                local = root / name
                git(root, "clone", "-b", "main", str(remote), str(local))
                git(local, "config", "user.name", "Granada fixture")
                git(local, "config", "user.email", "fixture@example.invalid")
                checkouts.append((name, LocalFixture(local)))
            outcomes = {}
            def run(name, authority):
                try:
                    authority.claim("photo", "granada-" + name + "-test",
                        "granada/" + name, approved=("photo",),
                        node=cluster.node_profile(name))
                    outcomes[name] = "won"
                except bridge.BridgeError:
                    outcomes[name] = "refused"
                except Exception as exc:
                    outcomes[name] = type(exc).__name__
            threads = [threading.Thread(target=run, args=x) for x in checkouts]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=60)
            self.assertFalse(any(t.is_alive() for t in threads))
            self.assertCountEqual(outcomes.values(), ["won", "refused"])
            actual = json.loads(git(remote, "show", "refs/heads/main:" + bridge.CLAIMS))
            self.assertEqual(len(actual["claims"]), 1)
            winner = next(n for n, value in outcomes.items() if value == "won")
            self.assertEqual(actual["claims"]["photo"]["owner"], "granada-" + winner + "-test")
            loser = next(obj for n, obj in checkouts if n != winner)
            self.assertIsNotNone(loser.pending_transaction())
            with self.assertRaises(bridge.BridgeError):
                loser.refresh()
