"""Real Git integration with isolated local remotes; never contacts GitHub."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from granada_engine import lab_preflight as preflight, master_bridge as bridge


@unittest.skipUnless(shutil.which("git"), "Git required")
class LocalGitAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.remote = root / "master.git"
        self.seed = root / "seed"
        self.clone = root / "clone"
        self.git("init", "--bare", "--initial-branch=main", str(self.remote))
        self.git("init", "--initial-branch=main", str(self.seed))
        repo = "michels-lab/FoamLens"
        self.queue = {"version": 7, "items": [{"id": "photo", "repository": repo,
                      "priority": "P1", "execution": "ready", "capability": "qa",
                      "claim_status": "unclaimed", "title": "Revisión térmica"}]}
        documents = {
            bridge.QUEUE: self.queue,
            bridge.CLAIMS: {"version": 1, "claims": {}, "history": []},
            bridge.APPS: {"version": 2, "authority_repository": bridge.MASTER,
                          "projects": [{"repository": repo, "role": "application"}]},
            bridge.HANDOFFS: {"version": 1, "latest": {}, "history": []},
        }
        for relative, doc in documents.items():
            path = self.seed / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        self.commit(self.seed)
        self.url = self.remote.as_uri()
        self.git("-C", str(self.seed), "remote", "add", "origin", self.url)
        self.git("-C", str(self.seed), "push", "origin", "main")
        self.git("clone", self.url, str(self.clone))
        self.git("-C", str(self.clone), "config", "user.name", "Fixture")
        self.git("-C", str(self.clone), "config", "user.email", "fixture@example.invalid")
        self.sha = self.git("-C", str(self.seed), "rev-parse", "HEAD")
        # Production still requires GitHub's canonical origin; only the
        # fixture uses a private, disposable local file:// remote.
        patcher = patch.object(bridge, "REMOTE", self.url)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.checkout = bridge.MasterCheckout(self.clone)
        fixture = patch.object(bridge, "_legacy_fixture_enabled", return_value=True)
        fixture.start()
        self.addCleanup(fixture.stop)

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_TERMINAL_PROMPT="0")
        return subprocess.check_output(["git", "-c", "core.hooksPath=" + os.devnull,
            "-c", "commit.gpgsign=false", "-c", "user.name=Fixture",
            "-c", "user.email=fixture@example.invalid", *args],
            env=env, stderr=subprocess.PIPE, encoding="utf-8", timeout=30).strip()

    def commit(self, directory):
        self.git("-C", str(directory), "add", ".")
        self.git("-C", str(directory), "commit", "-m", "fixture")


    def test_extra_master_fetch_or_push_destination_is_never_observed(self):
        for option in ((),("--push",)):
            with self.subTest(option=option):
                self.git("-C",str(self.clone),"remote","set-url",*option,"--add","origin",
                         "https://github.com/foreign/foreign.git")
                with self.assertRaisesRegex(bridge.BridgeError,"origin inventory"):
                    self.checkout.read_plan(fetch=False)
                self.git("-C",str(self.clone),"remote","set-url",*option,"--delete","origin",
                         "https://github.com/foreign/foreign.git")
        self.assertEqual(self.checkout.read_plan(fetch=False)["master_sha"],self.sha)

    def test_master_origin_change_during_capture_withholds_snapshot(self):
        real=self.checkout.git
        dirty=self.clone/bridge.QUEUE
        dirty.write_text("operator edits",encoding="utf-8")
        def git(*args):
            value=real(*args)
            if args==("show",self.sha+":"+bridge.HANDOFFS):
                self.git("-C",str(self.clone),"remote","set-url","--add","--push","origin",
                         "https://github.com/foreign/foreign.git")
            return value
        with patch.object(self.checkout,"git",side_effect=git):
            with self.assertRaises(bridge.BridgeError):
                preflight.authority_snapshot(self.checkout,development=True)
        self.assertEqual(dirty.read_text(encoding="utf-8"),"operator edits")

    def test_pending_transaction_alias_is_not_valid_historical_evidence(self):
        path=self.checkout.pending_path
        raw=json.dumps({"base":self.sha,"commit":"b"*40}).encode("utf-8")
        path.write_bytes(raw)
        alias=path.with_suffix(".alias")
        os.link(path,alias)
        with self.assertRaisesRegex(bridge.BridgeError,"preserve"):
            self.checkout.pending_transaction()
        self.assertEqual(path.read_bytes(),raw)
        self.assertEqual(alias.read_bytes(),raw)
        alias.unlink()
        self.assertEqual(self.checkout.pending_transaction()["base"],self.sha)

    def test_plan_fetch_is_bookended_and_preserves_dirty_checkout(self):
        local=self.clone / bridge.QUEUE
        local.write_text("operator changes",encoding="utf-8")
        report=self.checkout.read_plan(approved=("photo",),fetch=True)
        self.assertFalse(report["tasks"][0]["eligible"])
        self.assertTrue(report["tasks"][0]["human_candidate"])
        self.assertEqual(report["policy"],"policy_not_verified")
        self.assertEqual(report["master_sha"],self.sha)
        self.assertEqual(local.read_text(encoding="utf-8"),"operator changes")

    def test_disabled_policy_live_git_plan_keeps_dirty_files_and_pending_marker(self):
        path=self.seed/bridge.CLAIMS
        doc=json.loads(path.read_text(encoding="utf-8"))
        doc["reservation_mode"]="disabled"
        doc["claims"]["photo"]={"task_id":"photo","repository":"michels-lab/FoamLens",
                                 "owner":"historical-owner"}
        path.write_text(json.dumps(doc),encoding="utf-8")
        self.commit(self.seed)
        self.git("-C",str(self.seed),"push","origin","main")
        latest=self.git("-C",str(self.seed),"rev-parse","HEAD")
        dirty=self.clone/bridge.QUEUE
        dirty.write_text("local edits",encoding="utf-8")
        raw=b'{"invalid":"historical intent"}'
        self.checkout.pending_path.write_bytes(raw)
        with patch.object(bridge,"_legacy_fixture_enabled",return_value=False):
            result=self.checkout.read_plan(fetch=True)
            self.assertEqual(result["policy"],"reservations_disabled")
            self.assertEqual(result["master_sha"],latest)
            self.assertEqual(result["pending_legacy_transaction"],"review_required")
            self.assertTrue(result["tasks"][0]["human_candidate"])
            self.assertFalse(result["tasks"][0]["eligible"])
            self.assertEqual(result["tasks"][0]["historical_repository_records"],1)
            with self.assertRaises(bridge.BridgeError):
                self.checkout.claim("photo","granada-test","granada/photo",approved=("photo",))
        self.assertEqual(self.checkout.pending_path.read_bytes(),raw)
        self.assertEqual(dirty.read_text(encoding="utf-8"),"local edits")
        self.assertEqual(self.git("-C",str(self.seed),"ls-remote","origin","refs/heads/main").split()[0],latest)

    def test_corrupt_marker_blocks_recovery_without_git_or_writes(self):
        for raw in (b'{"base":"a","base":"b"}',b'null',b'{"base":NaN}',b'{}'):
            self.checkout.pending_path.write_bytes(raw)
            with patch.object(self.checkout,"git") as git:
                with self.assertRaises(bridge.BridgeError):
                    self.checkout.recover_publication()
                git.assert_not_called()
            self.assertEqual(self.checkout.pending_path.read_bytes(),raw)

    def test_actual_published_claim_with_history_tamper_cannot_clear(self):
        path=self.clone / bridge.CLAIMS
        doc=json.loads(path.read_text(encoding="utf-8"))
        doc["claims"]["photo"]={"task_id":"photo","repository":"michels-lab/FoamLens",
                                "owner":"granada-test"}
        doc["history"].append({"task_id":"unrelated","status":"released"})
        path.write_text(json.dumps(doc),encoding="utf-8")
        self.git("-C",str(self.clone),"add",bridge.CLAIMS)
        self.git("-C",str(self.clone),"commit","-m","granada: claim photo")
        commit=self.git("-C",str(self.clone),"rev-parse","HEAD")
        self.git("-C",str(self.clone),"push","origin","HEAD:refs/heads/main")
        self.checkout.pending_path.write_text(json.dumps({"base":self.sha,"commit":commit,
                "phase":"push_intent","message":"claim photo"}),encoding="utf-8")
        before=self.checkout.pending_path.read_bytes()
        with self.assertRaises(bridge.BridgeError):
            self.checkout.recover_publication()
        self.assertEqual(self.checkout.pending_path.read_bytes(),before)

    def test_release_history_requires_unique_correlated_append(self):
        old={"task_id":"photo","repository":"michels-lab/FoamLens","owner":"granada-test",
             "role":"app-maintainer","branch":"granada/photo"}
        h={"task_id":"photo","repository":old["repository"],"from_owner":old["owner"],
           "from_role":old["role"],"branch":old["branch"],"status":"released",
           "evidence_status":"blocked","handoff_id":"id","blockers":["review"]}
        before={"history":[{"task_id":"other"}]}
        after={"history":before["history"]+[{**old,"status":"released","handoff_id":"id"}]}
        prior={"version":1,"latest":{},"history":[]}
        current={"version":1,"latest":{"photo":h},"history":[h]}
        self.checkout._verify_release_history("photo",old,before,after,prior,current)
        for bad in ({**current,"history":[h,h]},
                    {**current,"latest":{"photo":h,"other":h}}):
            with self.assertRaises(bridge.BridgeError):
                self.checkout._verify_release_history("photo",old,before,after,prior,bad)
        with self.assertRaises(bridge.BridgeError):
            self.checkout._verify_release_history("photo",old,before,{"history":after["history"][1:]},prior,current)

    def test_real_fetch_reads_commit_not_dirty_worktree(self):
        local = self.clone / bridge.QUEUE
        local.write_text("local changes must survive", encoding="utf-8")
        before = self.git("-C", str(self.clone), "status", "--porcelain")
        snapshot = preflight.authority_snapshot(self.checkout)
        self.assertEqual(snapshot["sha"], self.sha)
        self.assertEqual(snapshot["queue"], self.queue)
        self.assertEqual(local.read_text(encoding="utf-8"), "local changes must survive")
        self.assertEqual(self.git("-C", str(self.clone), "status", "--porcelain"), before)
        self.assertEqual(self.git("-C", str(self.clone), "rev-parse", "HEAD"), self.sha)

    def test_observation_uses_same_authority_transaction_guard(self):
        from contextlib import contextmanager
        original = self.checkout.transaction
        events = []
        @contextmanager
        def tracked():
            with original():
                events.append("entered")
                yield
                events.append("exited")
        git = self.checkout.git
        def guarded(*args):
            self.assertEqual(events, ["entered"])
            return git(*args)
        with patch.object(self.checkout, "transaction", side_effect=tracked), \
             patch.object(self.checkout, "git", side_effect=guarded):
            snapshot = preflight.authority_snapshot(self.checkout)
        self.assertEqual(snapshot["sha"], self.sha)
        self.assertEqual(events, ["entered", "exited"])

    def test_real_remote_update_holds_instead_of_mixing_revisions(self):
        original = self.checkout.git
        advanced = False

        def git(*args):
            nonlocal advanced
            if args[0] == "show" and not advanced:
                (self.seed / "new.txt").write_text("concurrent revision", encoding="utf-8")
                self.commit(self.seed)
                self.git("-C", str(self.seed), "push", "origin", "main")
                advanced = True
            return original(*args)

        with patch.object(self.checkout, "git", side_effect=git):
            with self.assertRaisesRegex(preflight.PreflightError, "master_changed_during_capture"):
                preflight.authority_snapshot(self.checkout)
        self.assertTrue(advanced)
        self.assertEqual(self.git("-C", str(self.clone), "rev-parse", "HEAD"), self.sha)

    def test_local_replace_ref_cannot_substitute_authority_commit(self):
        (self.clone / bridge.QUEUE).write_text(json.dumps({"version": 7, "items": []}),
                                               encoding="utf-8")
        self.commit(self.clone)
        replacement = self.git("-C", str(self.clone), "rev-parse", "HEAD")
        self.git("-C", str(self.clone), "replace", self.sha, replacement)
        snapshot = preflight.authority_snapshot(self.checkout)
        self.assertEqual(snapshot["sha"], self.sha)
        self.assertEqual(snapshot["queue"], self.queue)
        self.assertEqual(self.git("-C", str(self.clone), "rev-parse", "HEAD"), replacement)

    def test_pending_transaction_is_preserved_byte_for_byte(self):
        record = json.dumps({"base": self.sha, "commit": self.sha})
        self.checkout.pending_path.write_text(record, encoding="utf-8")
        with self.assertRaisesRegex(preflight.PreflightError, "master_transaction_unresolved"):
            preflight.authority_snapshot(self.checkout)
        self.assertEqual(self.checkout.pending_path.read_text(encoding="utf-8"), record)

    def test_real_claim_roundtrip_and_fresh_verification(self):
        claim = self.checkout.claim("photo", "granada-test", "granada/photo",
                                    approved=("photo",))
        remote_sha = self.git("-C", str(self.seed), "ls-remote", "origin",
                              "refs/heads/main").split()[0]
        self.assertEqual(claim["claim_commit"], remote_sha)
        original = self.checkout.transaction
        with patch.object(self.checkout, "transaction", side_effect=original) as lock:
            self.assertTrue(self.checkout.verify_claim(claim))
        lock.assert_called_once_with()
        self.assertIsNone(self.checkout.pending_transaction())

    def test_same_checkout_serializes_competing_claims(self):
        def acquire(owner):
            try:
                return self.checkout.claim("photo", owner, "granada/photo",
                                           approved=("photo",))["owner"]
            except bridge.BridgeError:
                return "refused"
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(acquire, ["granada-first", "granada-second"]))
        self.assertEqual(outcomes.count("refused"), 1)
        winner = next(x for x in outcomes if x != "refused")
        self.assertEqual(preflight.authority_snapshot(self.checkout)["claims"]["claims"]["photo"]["owner"], winner)

    def test_claim_proof_invalidated_by_remote_movement(self):
        claim = self.checkout.claim("photo", "granada-test", "granada/photo",
                                    approved=("photo",))
        self.git("-C", str(self.seed), "pull", "--ff-only", "origin", "main")
        (self.seed / "next.txt").write_text("next revision", encoding="utf-8")
        self.commit(self.seed)
        self.git("-C", str(self.seed), "push", "origin", "main")
        with self.assertRaisesRegex(bridge.BridgeError, "no longer matches"):
            self.checkout.verify_claim(claim)

    def test_commit_intent_survives_failure_before_git_commit(self):
        original = self.checkout.git
        def fail_commit(*args):
            if "commit" in args:
                raise bridge.BridgeError("fixture commit interruption")
            return original(*args)
        with patch.object(self.checkout, "git", side_effect=fail_commit):
            with self.assertRaisesRegex(bridge.BridgeError, "fixture commit interruption"):
                self.checkout.claim("photo", "granada-test", "granada/photo",
                                    approved=("photo",))
        self.assertEqual(json.loads(self.checkout.pending_path.read_text(encoding="utf-8"))["phase"],
                         "commit_intent")
        with self.assertRaises(bridge.BridgeError):
            self.checkout.refresh()

    def test_lost_push_response_recovers_without_repush_or_checkout(self):
        original = self.checkout.git
        def lost(*args):
            result = original(*args)
            if "push" in args:
                raise bridge.BridgeError("fixture lost response after push")
            return result
        with patch.object(self.checkout, "git", side_effect=lost):
            with self.assertRaisesRegex(bridge.BridgeError, "lost response"):
                self.checkout.claim("photo", "granada-test", "granada/photo", approved=("photo",))
        pending = self.checkout.pending_transaction()
        self.assertEqual(pending["phase"], "push_intent")
        local = self.clone / bridge.QUEUE
        local.write_text("operator edits", encoding="utf-8")
        def read_only(*args):
            self.assertNotIn("push", args)
            self.assertNotIn("checkout", args)
            self.assertNotIn("reset", args)
            return original(*args)
        with patch.object(self.checkout, "git", side_effect=read_only):
            result = self.checkout.recover_publication()
        self.assertEqual(result["commit"], pending["commit"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertIsNone(self.checkout.pending_transaction())
        self.assertEqual(local.read_text(encoding="utf-8"), "operator edits")

    def test_unpublished_transaction_is_not_replayed(self):
        original = self.checkout.git
        def lost(*args):
            if "push" in args:
                raise bridge.BridgeError("fixture push not performed")
            return original(*args)
        with patch.object(self.checkout, "git", side_effect=lost):
            with self.assertRaises(bridge.BridgeError):
                self.checkout.claim("photo", "granada-test", "granada/photo", approved=("photo",))
        before = self.checkout.pending_path.read_bytes()
        with self.assertRaises(bridge.BridgeError):
            self.checkout.recover_publication()
        self.assertEqual(self.checkout.pending_path.read_bytes(), before)

    def test_ancestry_alone_cannot_clear_wrong_scope(self):
        claim = self.checkout.claim("photo", "granada-test", "granada/photo", approved=("photo",))
        self.checkout.pending_path.write_text(json.dumps({
            "base": self.sha, "commit": claim["claim_commit"],
            "message": "heartbeat photo", "phase": "push_intent"}), encoding="utf-8")
        before = self.checkout.pending_path.read_bytes()
        with self.assertRaises(bridge.BridgeError):
            self.checkout.recover_publication()
        self.assertEqual(self.checkout.pending_path.read_bytes(), before)

    def test_precommit_marker_returns_hold_and_survives(self):
        self.checkout.pending_path.write_text(json.dumps({
            "base": self.sha, "commit": None, "message": "claim photo",
            "phase": "commit_intent"}), encoding="utf-8")
        before = self.checkout.pending_path.read_bytes()
        with self.assertRaisesRegex(bridge.BridgeError, "pre-commit"):
            self.checkout.recover_publication()
        self.assertEqual(self.checkout.pending_path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
