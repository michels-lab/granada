"""Real disposable Git checkout tests; no GitHub or provider requests."""
import copy
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import granada_ci_checkout as checkout

REPO = "fixture/project"


@unittest.skipUnless(shutil.which("git"), "Git required")
class ExactCheckoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.git("init", "--initial-branch=main")
        self.commit("source.txt", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-b", "candidate")
        self.commit("source.txt", "candidate")
        self.candidate = self.git("rev-parse", "HEAD")
        self.git("checkout", "main")
        self.merge = self.make_merge()
        self.event = self.event_for(self.base, self.candidate)

    def git(self, *args):
        env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_TERMINAL_PROMPT="0")
        return subprocess.check_output(["git", "-c", "core.hooksPath="+os.devnull,
            "-c", "commit.gpgsign=false", "-c", "user.name=Fixture",
            "-c", "user.email=fixture@example.invalid", "-C", str(self.root), *args],
            env=env, stderr=subprocess.PIPE, encoding="utf-8", timeout=30).strip()

    def commit(self, name, text):
        (self.root/name).write_text(text, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-m", text)

    def make_merge(self):
        self.git("merge", "--no-ff", "candidate", "-m", "fixture merge")
        return self.git("rev-parse", "HEAD")

    def event_for(self, base, head):
        return {"repository":{"full_name":REPO},"pull_request":{
            "base":{"sha":base,"repo":{"full_name":REPO}},
            "head":{"sha":head}}}

    def check(self, *, prepare=True, event=None, sha=None):
        return checkout.verify_checkout(self.root,"pull_request",sha or self.merge,
            self.event if event is None else event,REPO,prepare=prepare)

    def test_pr_prepare_selects_exact_head_and_final_verify(self):
        result=self.check()
        self.assertEqual(self.git("rev-parse","HEAD"),self.candidate)
        self.assertEqual(result["tested_sha"],self.candidate)
        self.assertEqual(result["tested_tree"],self.git("rev-parse",self.merge+"^{tree}"))
        self.assertTrue(result["integration_tree_equivalent"])
        self.assertFalse(result["functional_qa_verified"])
        self.assertEqual(self.check(prepare=False)["mode"],"verify")
        self.assertEqual(self.git("rev-parse","main"),self.merge)

    def test_different_merge_tree_cannot_be_credited_to_candidate(self):
        self.git("reset","--hard",self.base)
        self.commit("other.txt","new base content")
        base=self.git("rev-parse","HEAD")
        merged=self.make_merge()
        with self.assertRaisesRegex(checkout.CheckoutError,"merge tree differs"):
            self.check(event=self.event_for(base,self.candidate),sha=merged)
        self.assertEqual(self.git("rev-parse","HEAD"),merged)

    def test_swapped_or_wrong_event_parents_are_rejected(self):
        for event in (self.event_for(self.candidate,self.base),
                      self.event_for("f"*40,self.candidate)):
            with self.assertRaises(checkout.CheckoutError):
                self.check(event=event)
        self.assertEqual(self.git("rev-parse","HEAD"),self.merge)

    def test_final_check_rejects_merge_and_moved_head(self):
        with self.assertRaisesRegex(checkout.CheckoutError,"exact expected"):
            self.check(prepare=False)
        self.check()
        self.git("checkout","--detach",self.base)
        with self.assertRaisesRegex(checkout.CheckoutError,"exact expected"):
            self.check(prepare=False)

    def test_dirty_checkout_is_never_replaced(self):
        path=self.root/"source.txt"
        path.write_text("operator edits",encoding="utf-8")
        with self.assertRaisesRegex(checkout.CheckoutError,"local changes"):
            self.check()
        self.assertEqual(path.read_text(encoding="utf-8"),"operator edits")
        self.assertEqual(self.git("rev-parse","HEAD"),self.merge)
        self.git("restore","source.txt")
        self.check()
        (self.root/"extra.txt").write_text("unexpected",encoding="utf-8")
        with self.assertRaisesRegex(checkout.CheckoutError,"local changes"):
            self.check(prepare=False)


    def test_checkout_and_verifier_share_explicit_line_ending_policy(self):
        # Reproduce Windows-style conversion on any host without changing
        # global user Git settings. A touched CRLF worktree is dirty when
        # the verifier instead disables conversion.
        self.git("config","core.autocrlf","true")
        self.commit("line.txt","first\nsecond\n")
        head=self.git("rev-parse","HEAD")
        path=self.root/"line.txt"
        path.unlink()
        self.git("checkout","--","line.txt")
        self.assertEqual(path.read_bytes(),b"first\r\nsecond\r\n")
        os.utime(path,ns=(1_000_000_000,1_000_000_000))
        event={"repository":{"full_name":REPO},"after":head}
        with self.assertRaisesRegex(checkout.CheckoutError,"worktree=1"):
            checkout.verify_checkout(self.root,"push",head,event,REPO,prepare=True)
        self.assertEqual(path.read_bytes(),b"first\r\nsecond\r\n")
        # Model the workflow's config override on checkout, despite an
        # ambient checkout conversion setting.
        path.unlink()
        self.git("-c","core.autocrlf=false","-c","core.eol=lf","checkout","--","line.txt")
        self.assertEqual(path.read_bytes(),b"first\nsecond\n")
        self.assertEqual(checkout.verify_checkout(self.root,"push",head,event,REPO,
                                                 prepare=True)["tested_sha"],head)

    def test_dirty_diagnostics_do_not_echo_untracked_paths(self):
        (self.root/"private-operator-data.txt").write_text("private",encoding="utf-8")
        with self.assertRaisesRegex(checkout.CheckoutError,"untracked=1") as ctx:
            self.check()
        self.assertNotIn("private-operator-data",str(ctx.exception))

    def test_hidden_index_flags_cannot_mask_modified_source(self):
        self.check()
        for flag in ("--assume-unchanged", "--skip-worktree"):
            self.git("update-index", flag, "source.txt")
            (self.root/"source.txt").write_text("hidden edit",encoding="utf-8")
            with self.assertRaisesRegex(checkout.CheckoutError,"hidden tracked paths"):
                self.check(prepare=False)
            self.git("update-index", "--no-"+flag[2:], "source.txt")
            self.git("restore", "source.txt")
        self.assertEqual(self.check(prepare=False)["tested_sha"],self.candidate)

    def test_depth_two_shallow_pr_checkout_contains_both_parents(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        clone=Path(tmp.name)/"clone"
        subprocess.check_call(["git", "clone", "--depth", "2", "--branch", "main",
                               self.root.as_uri(), str(clone)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,timeout=30)
        result=checkout.verify_checkout(clone,"pull_request",self.merge,self.event,REPO,prepare=True)
        self.assertEqual(result["tested_sha"],self.candidate)
        self.assertEqual(checkout.verify_checkout(clone,"pull_request",self.merge,self.event,REPO)["tested_sha"],self.candidate)

    def test_push_and_dispatch_validate_event_commit_without_checkout(self):
        event={"repository":{"full_name":REPO},"after":self.merge}
        for name in ("push","workflow_dispatch"):
            for prepare in (True,False):
                out=checkout.verify_checkout(self.root,name,self.merge,event,REPO,prepare=prepare)
                self.assertEqual(out["tested_sha"],self.merge)
                self.assertIsNone(out["base_sha"])
        with self.assertRaisesRegex(checkout.CheckoutError,"push identity"):
            checkout.verify_checkout(self.root,"push",self.merge,{**event,"after":self.base},REPO)

    def test_wrong_repository_and_malformed_id_fail_before_checkout(self):
        event=copy.deepcopy(self.event)
        event["pull_request"]["base"]["repo"]["full_name"]="other/repo"
        with self.assertRaises(checkout.CheckoutError):
            self.check(event=event)
        with self.assertRaises(checkout.CheckoutError):
            self.check(sha="HEAD")
        self.assertEqual(self.git("rev-parse","HEAD"),self.merge)

    def test_cli_refuses_non_actions_workspace_and_duplicate_event(self):
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            self.assertEqual(checkout.main(["--prepare"]),1)
        with self.assertRaises(checkout.CheckoutError):
            checkout._unique_object([("sha","a"),("sha","b")])


if __name__ == "__main__":
    unittest.main()
