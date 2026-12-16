"""Real local Git authority round-trip plus persistent review journal."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from granada_engine import cluster, cluster_review, master_bridge as bridge, source_contract
from granada_engine.cluster_cycle import Contract, Cycle, Journal, Result
import test_granada_authority_git_integration as git_fixture
import test_granada_candidate_review as app_fixture


@unittest.skipUnless(shutil.which("git") and shutil.which("node"), "Git and Node required")
class ReviewFlowTests(unittest.TestCase):
    def setUp(self):
        self.master = git_fixture.LocalGitAuthorityTests(methodName="test_real_claim_roundtrip_and_fresh_verification")
        self.addCleanup(self.master.doCleanups)
        self.master.setUp()
        self.app = app_fixture.CandidateReviewTests(methodName="test_valid_commit_no_execution_and_dirty_edits_preserved")
        self.addCleanup(self.app.doCleanups)
        self.app.setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "cluster.json"
        self.contract = self.app.contract
        self.node = cluster.node_profile("lab")
        self.claim = None
        # The public plan is deliberately non-dispatchable after migration.
        # Keep historical round-trips in this disposable file:// fixture only.
        self.public_plan = self.master.checkout.read_plan
        adapter = patch.object(self.master.checkout, "read_plan", side_effect=self.historical_plan)
        adapter.start()
        self.addCleanup(adapter.stop)

    def historical_plan(self, approved=(), excluded=(), *, fetch=False):
        checkout = self.master.checkout
        self.assertEqual(checkout.git("remote", "get-url", "origin"), self.master.url)
        with checkout.transaction():
            if fetch:
                checkout.refresh()
            claims = checkout.document(bridge.CLAIMS)
            if "reservation_mode" in claims:
                raise bridge.BridgeError("historical fixture requires pre-migration policy")
            return {"tasks": bridge.plan(checkout.current_queue(), claims,
                         checkout.document(bridge.APPS), approved, excluded)}

    def test_public_plan_never_uses_historical_fixture_eligibility(self):
        public = self.public_plan(approved=(self.contract.task_id,), fetch=True)
        self.assertTrue(public["tasks"][0]["human_candidate"])
        self.assertFalse(public["tasks"][0]["eligible"])
        self.assertFalse(public["dispatch_allowed"])
        fixture = self.historical_plan(approved=(self.contract.task_id,), fetch=True)
        self.assertTrue(fixture["tasks"][0]["eligible"])

    def test_historical_fixture_refuses_explicit_migrated_policy(self):
        path = self.master.seed / bridge.CLAIMS
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["reservation_mode"] = "disabled"
        path.write_text(json.dumps(doc), encoding="utf-8")
        self.master.commit(self.master.seed)
        self.master.git("-C", str(self.master.seed), "push", "origin", "main")
        with self.assertRaises(bridge.BridgeError):
            self.historical_plan(approved=(self.contract.task_id,), fetch=True)
        self.assertFalse(self.path.exists())

    def cycle(self, executor):
        return Cycle(self.master.checkout, self.node, Journal(self.path),
                     [self.contract], lambda _: (True, "fixture"), executor,
                     source_check=lambda c: c.source_proof())

    def execute(self, contract, node, reservation):
        self.claim = reservation
        self.app.git("switch", "-c", reservation["branch"])
        sha = self.app.commit("throw new Error('never execute');")
        return Result("candidate", "fixture candidate", sha, exit_confirmed=True)

    def published_handoff(self, *, archive=True, archive_changes=None, **changes):
        """External reviewer fixture writes a real commit to disposable remote."""
        m = self.master
        m.git("-C", str(m.seed), "pull", "--ff-only", "origin", "main")
        row = Journal(self.path).doc["active"]
        handoff = {"task_id": row["task_id"], "repository": row["repository"],
                   "from_owner": row["owner"], "branch": row["branch"],
                   "handoff_id": "fixture-handoff-" + row["task_id"], "status": "completed",
                   "evidence_status": "verified", "commits": [row["result"]["commit"]],
                   "validations": ["independent fixture test"], "blockers": [], **changes}
        claims_path = m.seed / bridge.CLAIMS
        claims = json.loads(claims_path.read_text(encoding="utf-8"))
        original = claims["claims"].pop(row["task_id"])
        handoff.setdefault("from_role", original["role"])
        # Explicit fixture closure: same timestamp, paired histories, original
        # reservation preserved. A handoff alone must not settle the journal.
        handoff.setdefault("created_at", original["heartbeat_at"])
        if archive:
            claims["history"].append({**original, "status": handoff["status"],
                "handoff_id": handoff["handoff_id"], "closed_at": handoff["created_at"],
                **(archive_changes or {})})
        claims_path.write_text(json.dumps(claims), encoding="utf-8")
        handoffs_path = m.seed / bridge.HANDOFFS
        handoffs = json.loads(handoffs_path.read_text(encoding="utf-8"))
        handoffs.setdefault("history", []).append(handoff)
        handoffs["latest"][row["task_id"]] = handoff
        handoffs_path.write_text(json.dumps(handoffs), encoding="utf-8")
        m.commit(m.seed)
        m.git("-C", str(m.seed), "push", "origin", "main")

    def test_real_claim_candidate_review_external_handoff_restart(self):
        calls = Mock(side_effect=self.execute)
        self.assertEqual(self.cycle(calls).tick()["state"], "review_required")
        self.assertEqual(self.cycle(calls).tick()["state"], "reconcile")
        before = self.path.read_bytes()
        with self.assertRaises(bridge.BridgeError):
            cluster_review.reconcile(self.path, self.master.checkout)
        self.assertEqual(self.path.read_bytes(), before)
        report = cluster_review.record_candidate(self.path, self.app.root, self.contract)
        self.assertEqual(report["candidate"]["status"], "syntax_verified")
        self.assertFalse(report["claim_mutation_allowed"])
        self.published_handoff()
        result = cluster_review.reconcile(self.path, self.master.checkout)
        self.assertEqual(result["state"], "reconciled")
        self.assertFalse(result["dispatch_allowed"])
        self.assertIsNone(Journal(self.path).doc["active"])
        self.assertEqual(Journal(self.path).doc["history"][0]["external_handoff"]["status"], "completed")
        self.assertEqual(self.cycle(calls).tick()["state"], "idle")
        calls.assert_called_once()

    def test_two_independent_repositories_real_worktree_processes_and_restart(self):
        # Explicit local fixture: real subprocesses and Git, no AI or external
        # network. A second repository has a different reviewed base and scope.
        second = app_fixture.CandidateReviewTests(methodName="test_valid_commit_no_execution_and_dirty_edits_preserved")
        self.addCleanup(second.doCleanups)
        second.setUp()
        other_repo = "michels-lab/IG-Cleaner-Pro"
        second.git("remote", "set-url", "origin", "https://github.com/" + other_repo + ".git")
        second_contract = Contract("next", other_repo, second.base, "next.js", "second fixture")
        m = self.master
        queue_path = m.seed / bridge.QUEUE
        queue = json.loads(queue_path.read_text(encoding="utf-8"))
        queue["items"].append({"id": "next", "repository": other_repo,
            "priority": "P2", "execution": "ready", "capability": "implementation",
            "claim_status": "unclaimed"})
        queue_path.write_text(json.dumps(queue), encoding="utf-8")
        apps_path = m.seed / bridge.APPS
        apps = json.loads(apps_path.read_text(encoding="utf-8"))
        apps["projects"].append({"repository": other_repo, "role": "application"})
        apps_path.write_text(json.dumps(apps), encoding="utf-8")
        m.commit(m.seed)
        m.git("-C", str(m.seed), "push", "origin", "main")
        contracts = [self.contract, second_contract]
        apps_by_repo = {self.contract.repository: self.app, other_repo: second}
        worktrees = {}
        executed = []
        def executor(contract, node, claim):
            source = apps_by_repo[contract.repository]
            target = self.path.parent / ("worktree-" + contract.task_id)
            source.git("worktree", "add", "-b", claim["branch"], str(target), contract.base_sha)
            def git(*args):
                return subprocess.check_output(["git", "-C", str(target),
                    "-c", "commit.gpgsign=false", *args],
                    encoding="utf-8", stderr=subprocess.PIPE, timeout=30).strip()
            proc = subprocess.run([sys.executable, "-I", "-B", "-c",
                "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('module.exports = 1;', encoding='utf-8')",
                contract.target], cwd=target, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            git("add", "--", contract.target)
            git("commit", "-m", "fixture isolated candidate")
            sha = git("rev-parse", "HEAD")
            worktrees[contract.task_id] = target
            executed.append(contract.task_id)
            return Result("candidate", "fixture process exited", sha, exit_confirmed=True)
        def new_cycle():
            return Cycle(m.checkout, self.node, Journal(self.path), contracts,
                         lambda _: (True, "fixture"), executor)
        for contract in contracts:
            proposal = new_cycle().tick()
            self.assertEqual(proposal["task_id"], contract.task_id)
            self.assertEqual(proposal["state"], "review_required")
            # Repeated ticks or process restart cannot relaunch outstanding work.
            self.assertEqual(new_cycle().tick()["state"], "reconcile")
            review = cluster_review.record_candidate(self.path, worktrees[contract.task_id], contract)
            self.assertEqual(review["candidate"]["status"], "syntax_verified")
            self.published_handoff()
            self.assertEqual(cluster_review.reconcile(self.path, m.checkout)["state"], "reconciled")
        self.assertEqual(new_cycle().tick()["state"], "idle")
        self.assertEqual(executed, ["photo", "next"])
        journal = Journal(self.path).doc
        self.assertEqual(journal["attempted"], executed)
        self.assertEqual(len(journal["history"]), 2)
        for contract in contracts:
            source = apps_by_repo[contract.repository]
            self.assertFalse((source.root / contract.target).exists())
            self.assertTrue((worktrees[contract.task_id] / contract.target).is_file())

    def test_package_review_and_handoff_bind_exact_scope(self):
        changes = (source_contract.Change("first.py", "add", "python"),
                   source_contract.Change("second.js", "add", "commonjs"))
        self.contract = source_contract.PackageContract("photo", self.app.contract.repository,
            self.app.base, changes, "reviewed package")
        def execute(contract, node, reservation):
            self.app.git("switch", "-c", reservation["branch"])
            (self.app.root / "first.py").write_text("x = 1", encoding="utf-8")
            (self.app.root / "second.js").write_text("module.exports = 1;", encoding="utf-8")
            self.app.git("add", ".")
            self.app.git("commit", "-m", "package")
            return Result("candidate", "fixture", self.app.git("rev-parse", "HEAD"), exit_confirmed=True)
        self.assertEqual(self.cycle(execute).tick()["state"], "review_required")
        row = Journal(self.path).doc["active"]
        self.assertEqual(row["contract_sha256"], self.contract.digest)
        observed = self.master.checkout.git("show", row["claim_commit"] + ":" + bridge.CLAIMS)
        self.assertEqual(json.loads(observed)["claims"]["photo"]["granada_contract"],
                         self.contract.claim_metadata())
        changed = source_contract.PackageContract("photo", self.contract.repository,
            self.contract.base_sha, changes, "changed brief")
        before = self.path.read_bytes()
        with self.assertRaises(cluster.ClusterError):
            cluster_review.record_candidate(self.path, self.app.root, changed)
        self.assertEqual(self.path.read_bytes(), before)
        proof = cluster_review.record_candidate(self.path, self.app.root, self.contract)["candidate"]
        self.assertEqual(proof["contract_sha256"], self.contract.digest)
        self.published_handoff()
        self.assertEqual(cluster_review.reconcile(self.path, self.master.checkout)["state"], "reconciled")
        self.assertIsNone(Journal(self.path).doc["active"])

    def test_package_missing_source_proof_does_not_claim(self):
        self.contract = source_contract.PackageContract("photo", self.app.contract.repository,
            self.app.base, (source_contract.Change("first.py", "add", "python"),), "scope")
        worker = Mock()
        cycle = Cycle(self.master.checkout, self.node, Journal(self.path),
                      [self.contract], lambda _: (True, "fixture"), worker)
        self.assertEqual(cycle.tick()["state"], "unavailable")
        self.assertFalse(self.path.exists())
        worker.assert_not_called()

    def test_wrong_handoff_commit_preserves_journal(self):
        self.cycle(self.execute).tick()
        cluster_review.record_candidate(self.path, self.app.root, self.contract)
        self.published_handoff(commits=["f"*40])
        before = self.path.read_bytes()
        with self.assertRaises(bridge.BridgeError):
            cluster_review.reconcile(self.path, self.master.checkout)
        self.assertEqual(self.path.read_bytes(), before)

    def test_wrong_owner_preserves_journal(self):
        self.cycle(self.execute).tick()
        cluster_review.record_candidate(self.path, self.app.root, self.contract)
        self.published_handoff(from_owner="granada-other")
        before = self.path.read_bytes()
        with self.assertRaises(bridge.BridgeError):
            cluster_review.reconcile(self.path, self.master.checkout)
        self.assertEqual(self.path.read_bytes(), before)

    def test_unconfirmed_exit_cannot_review_or_settle(self):
        def uncertain(*args):
            result = self.execute(*args)
            return Result(result.state, result.detail, result.commit)
        self.cycle(uncertain).tick()
        before = self.path.read_bytes()
        with self.assertRaises(cluster.ClusterError):
            cluster_review.record_candidate(self.path, self.app.root, self.contract)
        with self.assertRaises(cluster.ClusterError):
            cluster_review.reconcile(self.path, self.master.checkout)
        self.assertEqual(self.path.read_bytes(), before)

    def test_unpaired_handoff_never_clears_active_journal(self):
        self.cycle(self.execute).tick()
        cluster_review.record_candidate(self.path, self.app.root, self.contract)
        self.published_handoff(archive=False)
        before = self.path.read_bytes()
        with self.assertRaises(bridge.BridgeError):
            cluster_review.reconcile(self.path, self.master.checkout)
        self.assertEqual(self.path.read_bytes(), before)

    def test_paired_handoff_changed_archive_owner_or_timestamp_held(self):
        self.cycle(self.execute).tick()
        cluster_review.record_candidate(self.path, self.app.root, self.contract)
        self.published_handoff(archive_changes={"owner": "granada-foreign"})
        before = self.path.read_bytes()
        with self.assertRaises(bridge.BridgeError):
            cluster_review.reconcile(self.path, self.master.checkout)
        self.assertEqual(self.path.read_bytes(), before)
        m=self.master
        claims_path=m.seed/bridge.CLAIMS
        doc=json.loads(claims_path.read_text(encoding="utf-8"))
        doc["history"][-1]["owner"]=self.claim["owner"]
        doc["history"][-1]["closed_at"]="2000-01-01T00:00:00Z"
        claims_path.write_text(json.dumps(doc),encoding="utf-8")
        m.commit(m.seed)
        m.git("-C",str(m.seed),"push","origin","main")
        with self.assertRaises(bridge.BridgeError):
            cluster_review.reconcile(self.path, self.master.checkout)
        self.assertEqual(self.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
