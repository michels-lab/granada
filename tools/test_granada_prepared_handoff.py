"""Prepared handoff verification with real disposable linked worktrees."""
import json
import unittest
from unittest.mock import patch
from granada_engine import prepared_handoff as handoff
from granada_engine.supervisor import LAB
import test_granada_workspace_preparation as fixture


class PreparedHandoffTests(unittest.TestCase):
    def setUp(self):
        base = fixture.WorkspaceTests(methodName="test_actual_linked_worktree_clean_base_and_original_dirty_preserved")
        self.addCleanup(base.doCleanups)
        base.setUp()
        for name in ("app","dest","authority","contract","claim"):
            setattr(self,name,getattr(base,name))
        self.authority.root = self.dest.parent / "master"
        self.spec = self.dest.parent / "private-spec.txt"
        with patch.object(handoff.binding, "_authority_check", return_value="a"*40):
            base.prepare()
        self.spec.write_bytes(handoff.binding.task_spec(self.contract,self.claim).encode("utf-8"))

    def run_review(self, **kw):
        with patch.object(handoff.binding, "_authority_check",
                          side_effect=kw.pop("authority",None),return_value="a"*40):
            return handoff.verify(self.authority,self.contract,self.claim,
                                  self.app.root,self.dest,kw.pop("spec",self.spec),
                                  hostname=kw.pop("hostname",LAB),
                                  source_check=kw.pop("source_check",lambda p,c:c.source_proof()))

    def test_exact_prepared_handoff_is_structural_only(self):
        result=self.run_review()
        self.assertTrue(result["native_spec_matches"])
        self.assertTrue(result["worktree_clean"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertFalse(result["authenticity_verified"])
        self.assertNotIn(self.contract.brief,json.dumps(result))
        self.assertNotIn(str(self.dest),json.dumps(result))

    def test_modified_spec_and_worktree_hold(self):
        original=self.spec.read_bytes()
        self.spec.write_bytes(original+b"\n")
        with self.assertRaises(ValueError):
            self.run_review()
        self.spec.write_bytes(original)
        (self.dest/"unreviewed.txt").write_text("local",encoding="utf-8")
        with self.assertRaises(ValueError):
            self.run_review()
        self.assertTrue((self.dest/"unreviewed.txt").exists())

    def test_source_or_master_drift_holds(self):
        with self.assertRaises(ValueError):
            self.run_review(authority=["a"*40,"b"*40])
        with self.assertRaises(ValueError):
            self.run_review(source_check=lambda p,c:{})
        self.assertTrue(self.dest.exists())

    def test_wrong_host_and_spec_in_original_worktree_hold(self):
        with self.assertRaises(ValueError):
            self.run_review(hostname="other")
        inside=self.app.root/"private-spec.txt"
        inside.write_bytes(self.spec.read_bytes())
        with self.assertRaises(ValueError):
            self.run_review(spec=inside)
        self.assertTrue(inside.exists())

    def test_ignored_file_holds(self):
        exclude=handoff.workspace._common(self.app.root)/"info"/"exclude"
        with exclude.open("a",encoding="utf-8") as stream:
            stream.write("\nprivate-note.txt\n")
        (self.dest/"private-note.txt").write_text("private",encoding="utf-8")
        with self.assertRaises(ValueError):
            self.run_review()
