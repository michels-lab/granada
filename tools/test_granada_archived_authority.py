"""Historical archive/authority review using a disposable real local Git repo."""
import copy
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from granada_engine import archived_authority as a, config, master_bridge as b
from granada_engine import recovery_profile as profile, state_recovery as r, runtime_journals as j
from granada_engine.store import save_json

STAMP="2026-12-09T12:00:00Z"
LATER="2026-12-09T12:01:00Z"


@unittest.skipUnless(shutil.which("git"),"Git required")
class ArchivedAuthorityTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name).resolve()
        self.root=self.base/"engine"
        self.root.mkdir()
        self.master=self.base/"master"
        self.master.mkdir()
        self.git("init")
        self.git("config","user.email","fixture@example.invalid")
        self.git("config","user.name","fixture")
        self.claim={"task_id":"private-task","repository":"fixture/app","owner":"private-owner",
                    "branch":"granada/fixture","role":"app-maintainer","source":"automation",
                    "claimed_at":STAMP,"heartbeat_at":STAMP}
        self.claims={"version":1,"claims":{"private-task":self.claim},"history":[]}
        self.handoffs={"version":1,"latest":{},"history":[]}
        self.start=self.commit()
        legacy=config.default_config()
        legacy["worktree_root"]=str(self.base/"jobs")
        made=profile.create(self.root,legacy,self.base/"profile",self.base/"vault")
        self.cfg=config.load(self.root,Path(made["config"]))
        self.row={**{k:self.claim[k] for k in ("task_id","repository","owner","branch")},
                  "node_id":"lab","phase":"release_intent","claim_commit":self.start,
                  "result":{"state":"blocked","detail":"fixture","commit":None,"exit_confirmed":True}}
        self.path=config.state_dir(self.root,self.cfg)/j.CLUSTER
        save_json(self.path,{"version":1,"active":self.row,"attempted":["private-task"],"history":[]})
        self.generation=r.checkpoint(self.root,self.cfg)["generation"]

    def git(self,*args):
        return subprocess.check_output(["git","-C",str(self.master),*args],
                         stderr=subprocess.DEVNULL,encoding="utf-8").strip()

    def commit(self):
        save_json(self.master/b.CLAIMS,self.claims)
        save_json(self.master/b.HANDOFFS,self.handoffs)
        self.git("add",".")
        self.git("commit","-m","fixture")
        return self.git("rev-parse","HEAD")

    def close(self):
        handoff={"task_id":"private-task","repository":"fixture/app","from_owner":"private-owner",
                 "branch":"granada/fixture","from_role":"app-maintainer","handoff_id":"fixture-handoff",
                 "status":"released","evidence_status":"blocked","blockers":["fixture"],
                 "created_at":LATER}
        self.claims["claims"]={}
        self.claims["history"]=[{**self.claim,"handoff_id":"fixture-handoff","status":"released",
                                  "closed_at":LATER}]
        self.handoffs["latest"]["private-task"]=handoff
        self.handoffs["history"]=[handoff]
        return self.commit()

    def review(self,sha):
        return a.review_generation(self.root,self.cfg,self.generation,self.master,sha)

    def result_generation(self):
        import hashlib
        from granada_engine import development_plan, package_result_evidence as evidence
        handoff={"task_id":"private-task","repository":"fixture/app","from_owner":"private-owner",
                 "branch":"granada/fixture","from_role":"app-maintainer","handoff_id":"package-complete",
                 "status":"completed","evidence_status":"verified","blockers":[],"remaining_work":[],
                 "outcome":"Revisión terminada","areas_changed":["helper.py"],"validations":["QA fixture"],
                 "commits":["b"*40],"created_at":LATER}
        self.handoffs={"version":1,"latest":{"private-task":handoff},"history":[handoff]}
        master=self.commit()
        state=config.state_dir(self.root,self.cfg)
        from test_granada_runtime_recovery import watch_doc
        doc=watch_doc()
        doc.update(custody_digest="d"*64,completed_seen=True,exit_seen=True)
        doc["history"][0].update(state="completed",liveness="exit_reported_not_authorized",
                                  status="exit_review_required")
        save_json(state/j.WATCH,doc)
        proof={"envelope":"a"*64,"candidate":"b"*40,"scope":"c"*64,"master":master,
               "watch":hashlib.sha256((state/j.WATCH).read_bytes()).hexdigest(),
               "process_inventory":None,"process_reference":None,"qa":"e"*64,
               "handoff":development_plan.completed_handoff_digest(handoff)}
        digest=evidence.retain(state/j.RESULT,proof,recheck=lambda:None)
        self.generation=r.checkpoint(self.root,self.cfg)["generation"]
        archive_sha=hashlib.sha256((self.base/"vault"/self.generation).read_bytes()).hexdigest()
        return master,handoff,digest,archive_sha

    def test_package_handoff_local_git_verification_preserves_original_after_supersession(self):
        master,handoff,digest,archive=self.result_generation()
        def review(sha):
            return r.review_package_result(self.root,self.cfg,self.generation,
                     archive_sha256=archive,result_sha256=digest,master_checkout=self.master,master_sha=sha)
        report=review(master)
        self.assertTrue(report["historical_handoff_retained"])
        self.assertFalse(report["historical_handoff_superseded"])
        self.assertFalse(report["functional_qa_verified"])
        newer={**handoff,"handoff_id":"later","outcome":"later review"}
        self.handoffs["history"].append(newer)
        self.handoffs["latest"]["private-task"]=newer
        sha=self.commit()
        report=review(sha)
        self.assertTrue(report["historical_handoff_superseded"])
        self.assertFalse(report["live_authority_verified"])
        self.assertFalse(report["dispatch_allowed"])
        self.assertNotIn("private-task",json.dumps(report))
        self.assertEqual(self.git("status","--porcelain"),"")

    def test_package_handoff_rejects_pruned_or_rewritten_history_and_wrong_revision(self):
        master,handoff,digest,archive=self.result_generation()
        def review(sha):
            return r.review_package_result(self.root,self.cfg,self.generation,
                     archive_sha256=archive,result_sha256=digest,master_checkout=self.master,master_sha=sha)
        with self.assertRaises(ValueError):
            review(self.start)
        self.handoffs["history"][0]["outcome"]="changed"
        self.handoffs["latest"]["private-task"]=self.handoffs["history"][0]
        changed=self.commit()
        with self.assertRaises(ValueError):
            review(changed)
        self.handoffs={"version":1,"history":[],"latest":{}}
        with self.assertRaises(ValueError):
            review(self.commit())

    def test_package_handoff_rejects_partial_historical_master_inputs(self):
        master,handoff,digest,archive=self.result_generation()
        with self.assertRaises(ValueError):
            r.review_package_result(self.root,self.cfg,self.generation,
                 archive_sha256=archive,result_sha256=digest,master_checkout=self.master)

    def test_historical_matching_claim_is_not_live_authority(self):
        before=self.path.read_bytes()
        result=self.review(self.start)
        self.assertEqual(result["cluster_categories"],{"matching_claim_historical":1})
        self.assertFalse(result["fresh_fetch"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertFalse(result["authority_authenticity_verified"])
        self.assertNotIn("private-owner",json.dumps(result))
        self.assertNotIn("private-task",json.dumps(result))
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(self.git("rev-parse","HEAD"),self.start)
        self.assertEqual(self.git("status","--porcelain"),"")

    def test_closure_requires_unique_correlated_archive_and_handoff(self):
        closed=self.close()
        result=self.review(closed)
        self.assertEqual(result["cluster_categories"],{"closure_structure_matches":1})
        self.assertFalse(result["exit_confirmed"])
        self.assertFalse(result["claim_mutation_allowed"])
        self.claims["history"].append(copy.deepcopy(self.claims["history"][0]))
        changed=self.commit()
        self.assertEqual(self.review(changed)["cluster_categories"],{"closure_review_required":1})

    def test_reacquired_repository_claim_preserves_conflict(self):
        self.close()
        self.claims["claims"]["another"]={**self.claim,"task_id":"another","owner":"other"}
        changed=self.commit()
        self.assertEqual(self.review(changed)["cluster_categories"],{"conflicting_claim":1})

    def test_missing_object_and_non_sha_are_not_authority(self):
        for sha in ("HEAD","f"*40):
            with self.assertRaises(ValueError):
                self.review(sha)

    def test_wrong_handoff_owner_and_missing_archive_hold(self):
        self.close()
        self.claims["history"]=[]
        changed=self.commit()
        self.assertEqual(self.review(changed)["cluster_categories"],{"closure_review_required":1})

    def test_historical_heartbeat_regression_and_claim_identity_change(self):
        self.claim["heartbeat_at"]="2026-12-09T11:59:00Z"
        sha=self.commit()
        self.assertEqual(self.review(sha)["cluster_categories"],{"claim_chronology_review_required":1})
        self.claim["heartbeat_at"]=STAMP
        self.claim["branch"]="granada/changed"
        changed=self.commit()
        self.assertEqual(self.review(changed)["cluster_categories"],{"conflicting_claim":1})

    def test_historical_closure_rejects_pruned_prior_history(self):
        self.claims["history"]=[{"task_id":"earlier","status":"released","handoff_id":"earlier"}]
        self.start=self.commit()
        row={**self.row,"claim_commit":self.start}
        closed=self.close()  # fixture close replaces history, deliberately losing prior record
        reader=a.HistoricalGit(self.master)
        self.assertEqual(a._active_cluster(row,reader.snapshot(closed),reader),"closure_review_required")

    def terminal_generation(self, closed):
        row={**self.row,"phase":"released","handoff_sha":closed}
        save_json(self.path,{"version":1,"active":None,"attempted":["private-task"],"history":[row]})
        self.generation=r.checkpoint(self.root,self.cfg)["generation"]
        return row

    def test_terminal_history_remains_reviewable_at_descendant_with_new_reservation(self):
        closed=self.close()
        self.terminal_generation(closed)
        first=self.review(closed)
        self.assertEqual(first["terminal_categories"],{"terminal_closure_retained":1})
        self.assertTrue(first["complete_history_review"])
        self.claims["claims"]["another"]={**self.claim,"task_id":"another","owner":"other"}
        changed=self.commit()
        report=self.review(changed)
        self.assertEqual(report["terminal_categories"],{"terminal_retained_repository_reserved":1})
        self.assertFalse(report["retry_allowed"])
        self.assertFalse(report["exit_confirmed"])

    def test_terminal_history_survives_superseding_latest_but_not_deleted_pair(self):
        closed=self.close()
        self.terminal_generation(closed)
        newer={**self.handoffs["latest"]["private-task"],"handoff_id":"newer","from_owner":"later"}
        self.handoffs["history"].append(newer)
        self.handoffs["latest"]["private-task"]=newer
        changed=self.commit()
        self.assertEqual(self.review(changed)["terminal_categories"],{"terminal_closure_retained":1})
        self.claims["history"]=[]
        bad=self.commit()
        self.assertEqual(self.review(bad)["terminal_categories"],{"terminal_history_changed":1})

    def test_terminal_recorded_proof_mismatch_and_non_descendant_are_held(self):
        closed=self.close()
        row={**self.row,"phase":"released","handoff_sha":closed,"external_handoff":{"bad":"proof"}}
        reader=a.HistoricalGit(self.master)
        self.assertEqual(a._terminal_cluster(row,reader.snapshot(closed),reader),"terminal_recorded_proof_mismatch")
        self.assertEqual(a._terminal_cluster(row,reader.snapshot(self.start),reader),"terminal_revision_unproven")

    def test_terminal_pagination_bounds_and_no_fabricated_completion(self):
        closed=self.close()
        self.terminal_generation(closed)
        digest=self.review(closed)["archive_sha256"]
        result=a.review_generation(self.root,self.cfg,self.generation,self.master,closed,history_offset=1,
                                   history_limit=1,archive_sha256=digest)
        self.assertEqual(result["terminal_total"],1)
        self.assertEqual(result["terminal_reviewed"],0)
        self.assertFalse(result["complete_history_review"])
        for kwargs in ({"history_offset":2},{"history_limit":0},{"history_limit":17},{"history_offset":True}):
            with self.assertRaises(ValueError):
                a.review_generation(self.root,self.cfg,self.generation,self.master,closed,**kwargs)

    def test_historical_git_cache_stays_bounded(self):
        reader=a.HistoricalGit(self.master)
        for i in range(a.MAX_SNAPSHOTS+2):
            (self.master/"note").write_text(str(i))
            sha=self.commit()
            reader.snapshot(sha)
        self.assertLessEqual(len(reader.cache),a.MAX_SNAPSHOTS)

    def independent_export(self):
        dest=self.base/"independent"
        dest.mkdir(mode=0o700)
        result=r.export_generation(self.root,self.cfg,self.generation,dest)
        return dest/self.generation,result["archive_sha256"]

    def test_independent_archive_review_survives_primary_and_vault_loss(self):
        closed=self.close()
        self.terminal_generation(closed)
        archive,digest=self.independent_export()
        before=archive.read_bytes()
        shutil.rmtree(Path(self.cfg["recovery_vault"]))
        shutil.rmtree(config.state_dir(self.root,self.cfg))
        report=a.review_generation(self.root,self.cfg,None,self.master,closed,
                                   archive=archive,archive_sha256=digest)
        self.assertEqual(report["terminal_categories"],{"terminal_closure_retained":1})
        self.assertEqual(report["source_kind"],"independent_export")
        self.assertTrue(report["archive_digest_explicitly_matched"])
        self.assertEqual(archive.read_bytes(),before)
        self.assertFalse(Path(self.cfg["recovery_vault"]).exists())
        self.assertFalse(config.state_dir(self.root,self.cfg).exists())
        self.assertFalse(report["activation_allowed"])

    def test_export_selection_requires_digest_and_disjoint_private_location(self):
        archive,digest=self.independent_export()
        for path,sha in ((archive,None),(archive,"0"*64),
                         (Path(self.cfg["recovery_vault"])/self.generation,digest)):
            with self.assertRaises(ValueError):
                a.review_generation(self.root,self.cfg,None,self.master,self.start,
                                    archive=path,archive_sha256=sha)
        with self.assertRaises(ValueError):
            a.review_generation(self.root,self.cfg,self.generation,self.master,self.start,
                                archive=archive,archive_sha256=digest)
        self.assertEqual(a.review_generation(self.root,self.cfg,None,self.master,self.start,
                                            archive=archive,archive_sha256=digest)["source_kind"],"independent_export")

    def test_later_history_page_requires_same_archive_digest(self):
        closed=self.close()
        self.terminal_generation(closed)
        first=self.review(closed)
        for digest in (None,"0"*64):
            with self.assertRaises(ValueError):
                a.review_generation(self.root,self.cfg,self.generation,self.master,closed,
                                    history_offset=1,archive_sha256=digest)
        self.assertEqual(a.review_generation(self.root,self.cfg,self.generation,self.master,closed,
                         history_offset=1,archive_sha256=first["archive_sha256"])["terminal_reviewed"],0)

    def test_archive_changed_during_review_is_refused(self):
        from unittest.mock import patch
        archive,digest=self.independent_export()
        initial=archive.read_bytes()
        original=a._review_records
        def changed(*args,**kwargs):
            result=original(*args,**kwargs)
            archive.write_bytes(initial+b" ")
            return result
        with patch.object(a,"_review_records",side_effect=changed):
            with self.assertRaises(ValueError):
                a.review_generation(self.root,self.cfg,None,self.master,self.start,
                                    archive=archive,archive_sha256=digest)
        self.assertEqual(archive.read_bytes(),initial+b" ")

    def test_export_authority_review_real_isolated_cli(self):
        import sys
        archive,digest=self.independent_export()
        script=Path(__file__).resolve().parent/"granada.py"
        child=subprocess.run([sys.executable,"-I","-B",str(script),
            "--root",str(self.root),"--config",self.cfg["_config_path"],"state-recovery",
            "runtime-authority-review","--archive",str(archive),
            "--archive-sha256",digest,"--master-checkout",str(self.master),
            "--master-sha",self.start],capture_output=True,encoding="utf-8",timeout=45)
        self.assertEqual(child.returncode,0,child.stderr)
        report=json.loads(child.stdout)
        self.assertEqual(report["cluster_categories"],{"matching_claim_historical":1})
        self.assertFalse(report["dispatch_allowed"])

if __name__=="__main__":
    unittest.main()
