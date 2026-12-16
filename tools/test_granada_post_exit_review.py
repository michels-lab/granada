"""Native exit review using actual linked Git candidate, fixture runtime and authority."""
import copy
import json
import unittest
from contextlib import nullcontext
from unittest.mock import Mock,patch

from granada_engine import post_exit_review as review, orca_bound_watch as bound
from granada_engine import master_bridge as bridge
from granada_engine.supervisor import LAB
import test_granada_workspace_preparation as fixture
import test_granada_orca_request_receipt as fx
import test_granada_orca_request_watch as watchfx


class PostExitTests(unittest.TestCase):
    def setUp(self):
        base=fixture.WorkspaceTests(methodName="test_actual_linked_worktree_clean_base_and_original_dirty_preserved")
        self.addCleanup(base.doCleanups)
        base.setUp()
        for name in ("app","dest","authority","contract","claim"):
            setattr(self,name,getattr(base,name))
        self.authority.root=self.dest.parent/"master"
        self.authority.transaction.side_effect=nullcontext
        self.journal=self.dest.parent/"watch.json"
        with patch.object(review.binding,"_authority_check",return_value="a"*40):
            base.prepare()
            bound.watch(self.authority,self.contract,self.claim,fx.SEL,self.journal,
                        hostname=LAB,ticks=1,interval=15,observer=self.observe)
        (self.dest/"helper.py").write_text("raise RuntimeError('must not execute')\n",encoding="utf-8")
        review.git._git(self.dest,"add","--","helper.py")
        review.git._git(self.dest,"-c","commit.gpgsign=false","commit","-m","candidate")
        self.sha=review.git._text(self.dest,"rev-parse","HEAD")

    def observe(self,selector,**kwargs):
        report,dispatch=watchfx.obs(live="exit_reported_not_authorized")
        report["native_task_spec_observed"]=True
        report["fleet_liveness"]=report["direct_liveness"]
        from granada_engine.util import iso
        report.update(schema=1,mode="development_request_correlation",source_contract=review.native.orca.SOURCE_COMMIT,
                      status="correlated_observation",findings=[],observed_at=iso(),
                      observations=["status","request","fleet","worker","native_task","request_end","status_end"],
                      authenticity_verified=False,claim_mutation_allowed=False,production_hold=True)
        return report,dispatch

    def run_review(self,**kw):
        with patch.object(review.binding,"_authority_check",
                          return_value="a"*40,side_effect=kw.pop("authority",None)):
            return review.review(self.authority,self.contract,self.claim,
                 kw.pop("selector",fx.SEL),self.journal,self.app.root,
                 kw.pop("destination",self.dest),kw.pop("sha",self.sha),
                 hostname=kw.pop("hostname",LAB),observer=kw.pop("observer",self.observe),**kw)

    def test_candidate_review_binds_exit_without_execution_or_claim_change(self):
        old=self.journal.read_bytes()
        result=self.run_review()
        self.assertEqual(result["status"],"candidate_ready_for_independent_qa")
        self.assertTrue(result["syntax_verified"])
        self.assertFalse(result["exit_confirmed"])
        self.assertFalse(result["functional_qa_verified"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertEqual(old,self.journal.read_bytes())
        self.assertNotIn(self.contract.brief,json.dumps(result))
        self.assertNotIn(fx.DISPATCH,json.dumps(result))

    def test_live_or_changed_dispatch_cannot_close_review(self):
        for status,dispatch in (("live",fx.DISPATCH),("exit_reported_not_authorized","different")):
            report,_=self.observe(fx.SEL)
            report["direct_liveness"]=report["fleet_liveness"]=status
            with self.assertRaises(ValueError):
                self.run_review(observer=Mock(return_value=(report,dispatch)))

    def test_unfinished_request_or_native_spec_mismatch_held(self):
        for change in ({"request_state":"pending_accepted"},{"native_task_spec_observed":False},
                       {"fleet_liveness":"unverifiable"}):
            report,dispatch=self.observe(fx.SEL)
            with self.assertRaises(ValueError):
                self.run_review(observer=Mock(return_value=({**report,**change},dispatch)))

    def test_stale_or_partial_native_projection_cannot_authorize_candidate_review(self):
        for fields in ({"observed_at":"2026-01-01T00:00:00+00:00"},
                       {"source_contract":"a"*40},{"findings":["runtime_changed"]},
                       {"observations":["status","worker"]},{"claim_mutation_allowed":True},
                       {"contract_binding_verified":True}):
            report,dispatch=self.observe(fx.SEL)
            with self.assertRaises(ValueError):
                self.run_review(observer=Mock(return_value=({**report,**fields},dispatch)))
        self.assertEqual(self.run_review()["status"],"candidate_ready_for_independent_qa")

    def test_dirty_or_ignored_files_preserved(self):
        path=self.dest/"helper.py"
        old=path.read_bytes()
        path.write_bytes(old+b"x=1\n")
        with self.assertRaises(ValueError):
            self.run_review()
        self.assertEqual(path.read_bytes(),old+b"x=1\n")
        path.write_bytes(old)
        exclude=review.workspace._common(self.app.root)/"info"/"exclude"
        with exclude.open("a",encoding="utf-8") as stream:
            stream.write("\nignored.txt\n")
        (self.dest/"ignored.txt").write_text("operator data",encoding="utf-8")
        with self.assertRaises(ValueError):
            self.run_review()

    def test_journal_selector_and_authority_drift_hold(self):
        with self.assertRaises(ValueError):
            self.run_review(selector={**fx.SEL,"task_id":"different"})
        with self.assertRaises(ValueError):
            self.run_review(authority=["a"*40,"b"*40])
        with self.assertRaises(ValueError):
            self.run_review(hostname="other")

    def test_candidate_changed_during_observation_hold(self):
        def changed(*args,**kw):
            (self.dest/"changed.txt").write_text("operator data",encoding="utf-8")
            return self.observe(*args,**kw)
        with self.assertRaises(ValueError):
            self.run_review(observer=changed)
        self.assertTrue((self.dest/"changed.txt").exists())

    def test_candidate_scope_mismatch_held(self):
        review.git._git(self.dest,"-c","commit.gpgsign=false","commit","--allow-empty","-m","extra")
        sha=review.git._text(self.dest,"rev-parse","HEAD")
        with self.assertRaises(ValueError):
            self.run_review(sha=sha)

    def snapshot(self, *, prior_claim_history=(), prior_handoff_history=()):
        prior={**self.claim,"claimed_at":"2026-12-08T10:00:00+00:00",
               "heartbeat_at":"2026-12-08T10:00:00+00:00","role":"app-maintainer","source":"automation"}
        del prior["claim_commit"]
        handoff={"handoff_id":"fixture-handoff","task_id":self.contract.task_id,
                 "repository":self.contract.repository,"from_owner":self.claim["owner"],
                 "branch":self.claim["branch"],"from_role":"app-maintainer","status":"completed","evidence_status":"verified",
                 "created_at":"2026-12-08T10:01:00+00:00","commits":[self.sha],
                 "validations":["independent test"],"blockers":[],"remaining_work":[]}
        closed={**prior,"status":"completed","closed_at":handoff["created_at"],"handoff_id":handoff["handoff_id"]}
        claims={"version":1,"claims":{},"history":[*copy.deepcopy(prior_claim_history),closed]}
        past={**claims,"history":list(copy.deepcopy(prior_claim_history)),"claims":{self.contract.task_id:prior}}
        previous_handoffs={"version":1,"latest":{},"history":list(copy.deepcopy(prior_handoff_history))}
        snapshot={"sha":"b"*40,"observed_at":"2026-12-08T10:02:00+00:00",
                  "claims":claims,"handoffs":{"version":1,"latest":{self.contract.task_id:handoff},
                                             "history":[*copy.deepcopy(prior_handoff_history),handoff]}}
        def git(*args):
            if args[0]=="show":
                return json.dumps(past if args[1].endswith(bridge.CLAIMS) else previous_handoffs)
            return ""
        self.authority.git.side_effect=git
        return snapshot

    def published(self,snapshot):
        with patch.object(review.lab_preflight,"_authority_snapshot_locked",return_value=snapshot),patch.object(
                review.lab_preflight,"_remote_head",return_value=snapshot["sha"]):
            return self.run_review(published=True)

    def test_published_handoff_is_correlated_not_worker_exit_authentication(self):
        result=self.published(self.snapshot())
        self.assertTrue(result["published_handoff_observed"])
        self.assertEqual(result["status"],"published_handoff_correlated")
        self.assertFalse(result["exit_confirmed"])
        self.assertFalse(result["claim_mutation_allowed"])

    def test_published_handoff_wrong_commit_blockers_or_chronology_held(self):
        for change in ({"commits":["c"*40]},{"blockers":["pending"]},{"status":"released"},
                       {"created_at":"2026-12-08T09:00:00+00:00"},{"validations":[]}):
            snapshot=self.snapshot()
            snapshot["handoffs"]["latest"][self.contract.task_id].update(change)
            with self.assertRaises(ValueError):
                self.published(snapshot)

    def test_duplicate_handoff_or_active_claim_hold(self):
        snapshot=self.snapshot()
        snapshot["handoffs"]["history"].append(copy.deepcopy(snapshot["handoffs"]["history"][0]))
        with self.assertRaises(ValueError):
            self.published(snapshot)
        snapshot=self.snapshot()
        snapshot["claims"]["claims"][self.contract.task_id]={**self.claim}
        with self.assertRaises(ValueError):
            self.published(snapshot)

    def test_missing_duplicate_or_tampered_claim_archive_held(self):
        for case in ("missing","duplicate","role","package","time"):
            snapshot=self.snapshot()
            rows=snapshot["claims"]["history"]
            if case=="missing":
                rows.clear()
            elif case=="duplicate":
                rows.append(copy.deepcopy(rows[0]))
            elif case=="role":
                rows[0]["role"]="qa-regression"
            elif case=="package":
                rows[0]["granada_contract"]={}
            else:
                rows[0]["closed_at"]="2026-12-08T10:01:01+00:00"
            with self.assertRaises(ValueError):
                self.published(snapshot)

    def test_actual_local_remote_claim_and_published_handoff_roundtrip(self):
        from granada_engine.cluster import node_profile
        from granada_engine.util import iso
        import test_granada_authority_git_integration as git_fixture
        master=git_fixture.LocalGitAuthorityTests(
            methodName="test_real_claim_roundtrip_and_fresh_verification")
        self.addCleanup(master.doCleanups)
        master.setUp()
        reservation=master.checkout.claim(self.contract.task_id,self.claim["owner"],
            self.claim["branch"],approved=(self.contract.task_id,),
            node=node_profile("lab"),contract=self.contract)
        claim={k:reservation[k] for k in self.claim}
        journal=self.dest.parent/"real-claim-watch.json"
        bound.watch(master.checkout,self.contract,claim,fx.SEL,journal,
                    hostname=LAB,ticks=1,interval=15,observer=self.observe)
        def check(published=False):
            return review.review(master.checkout,self.contract,claim,fx.SEL,journal,
                       self.app.root,self.dest,self.sha,hostname=LAB,
                       observer=self.observe,published=published)
        self.assertEqual(check()["status"],"candidate_ready_for_independent_qa")
        with self.assertRaises(ValueError):
            check(published=True)
        master.git("-C",str(master.seed),"pull","--ff-only","origin","main")
        claims_path=master.seed/bridge.CLAIMS
        claims=json.loads(claims_path.read_text(encoding="utf-8"))
        original=claims["claims"].pop(self.contract.task_id)
        handoff={"handoff_id":"local-fixture-handoff","task_id":self.contract.task_id,
                 "repository":self.contract.repository,"from_owner":claim["owner"],
                 "branch":claim["branch"],"from_role":"app-maintainer","status":"completed","evidence_status":"verified",
                 "created_at":iso(),"commits":[self.sha],"validations":["local fixture syntax"],
                 "blockers":[],"remaining_work":[]}
        claims["history"].append({**original,"status":"completed","closed_at":handoff["created_at"],
                                  "handoff_id":handoff["handoff_id"]})
        claims_path.write_text(json.dumps(claims),encoding="utf-8")
        handoffs_path=master.seed/bridge.HANDOFFS
        handoffs=json.loads(handoffs_path.read_text(encoding="utf-8"))
        handoffs["history"]=[handoff]
        handoffs["latest"][self.contract.task_id]=handoff
        handoffs_path.write_text(json.dumps(handoffs),encoding="utf-8")
        master.commit(master.seed)
        master.git("-C",str(master.seed),"push","origin","main")
        before=journal.read_bytes()
        result=check(published=True)
        self.assertTrue(result["published_handoff_observed"])
        self.assertFalse(result["exit_confirmed"])
        self.assertEqual(before,journal.read_bytes())
        self.assertEqual(result["master_sha"],master.git("-C",str(master.seed),"rev-parse","HEAD"))

    def process_fixture(self, *, missing=True):
        from datetime import datetime, timezone
        from granada_engine import process_cohort as c
        from test_granada_process_cohort import Reader
        path=self.dest.parent/c.NAME
        selector={"runtime_id":fx.SEL["runtime_id"],"dispatch_id":fx.DISPATCH,
                  "root_pid":101,"root_created":1000}
        now=datetime.now(timezone.utc)
        c.initialize(selector,path,hostname=LAB,reader=Reader({101:1},{101:1000}),now=now)
        if missing:
            c.sample(selector,path,hostname=LAB,reader=Reader({},{}),now=now)
        return path,selector

    def test_post_exit_optional_cohort_binds_fresh_missing_observations_without_exit_proof(self):
        from test_granada_process_cohort import Reader
        path,selector=self.process_fixture()
        before=path.read_bytes()
        result=self.run_review(process_selector=selector,process_journal=path,process_reader=Reader({},{}))
        self.assertTrue(result["process_cohort_reviewed"])
        self.assertTrue(result["process_cohort"]["fresh_targeted_census_matches"])
        self.assertFalse(result["exit_confirmed"])
        self.assertFalse(result["complete_process_tree_verified"])
        self.assertFalse(result["process_cohort"]["operator_association_verified"])
        self.assertEqual(path.read_bytes(),before)

    def test_native_exit_cannot_override_observed_or_reused_known_process(self):
        from test_granada_process_cohort import Reader
        path,selector=self.process_fixture()
        before=path.read_bytes()
        for times in ({101:1000},{101:9000},{101:None}):
            with self.assertRaises(ValueError):
                self.run_review(process_selector=selector,process_journal=path,
                                process_reader=Reader({101:1},times))
        self.assertEqual(path.read_bytes(),before)

    def test_post_exit_rejects_unsettled_cohort_or_wrong_binding_and_partial_inputs(self):
        from test_granada_process_cohort import Reader
        path,selector=self.process_fixture(missing=False)
        with self.assertRaises(ValueError):
            self.run_review(process_selector=selector,process_journal=path,process_reader=Reader({},{}))
        with self.assertRaises(ValueError):
            self.run_review(process_selector={**selector,"dispatch_id":"another"},process_journal=path,
                            process_reader=Reader({},{}))
        with self.assertRaises(ValueError):
            self.run_review(process_selector=selector)

    def test_cohort_drift_between_post_exit_bookends_preserves_candidate_and_journal(self):
        from test_granada_process_cohort import Reader
        path,selector=self.process_fixture()
        class Drift(Reader):
            calls=0
            def parents(self):
                self.calls+=1
                return {} if self.calls<=2 else {101:1}
        before=path.read_bytes()
        with self.assertRaises(ValueError):
            self.run_review(process_selector=selector,process_journal=path,process_reader=Drift({}, {101:1000}))
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual(review.git._text(self.dest,"rev-parse","HEAD"),self.sha)

    def test_published_native_review_requires_unchanged_prior_claim_and_handoff_prefix(self):
        earlier={"task_id":"earlier","handoff_id":"old-closure"}
        for key in ("claims","handoffs"):
            snapshot=self.snapshot(prior_claim_history=[earlier],prior_handoff_history=[earlier])
            self.assertTrue(self.published(snapshot)["published_handoff_observed"])
            snapshot[key]["history"].pop(0)
            with self.assertRaises(ValueError):
                self.published(snapshot)

    def test_published_native_review_rejects_history_reused_closure_identity(self):
        earlier={"task_id":"earlier","handoff_id":"fixture-handoff"}
        snapshot=self.snapshot(prior_claim_history=[earlier])
        with self.assertRaises(ValueError):
            self.published(snapshot)

    def test_post_exit_requires_retention_of_independent_reference(self):
        import tempfile
        from pathlib import Path
        from datetime import datetime,timezone
        from granada_engine import process_cohort as c, cohort_bundle as b
        from test_granada_process_cohort import Reader
        path,selector=self.process_fixture()
        initial={name:path.with_name(name).read_bytes() for name in (c.NAME,c.ORIGIN,c.WITNESS)}
        c.sample(selector,path,hostname=LAB,reader=Reader({},{}),now=datetime.now(timezone.utc))
        with tempfile.TemporaryDirectory() as tmp:
            reference=Path(tmp).resolve()/"cohort-review-reference.json"
            receipt=b.export(path,reference)
            sha=receipt["bundle_sha256"]
            args=dict(process_selector=selector,process_journal=path,process_reader=Reader({},{}),
                      process_reference=reference,process_reference_sha256=sha)
            result=self.run_review(**args)
            self.assertTrue(result["independent_process_reference_checked"])
            self.assertFalse(result["exit_confirmed"])
            for name,raw in initial.items():
                path.with_name(name).write_bytes(raw)
            with self.assertRaises(ValueError):
                self.run_review(**args)

    def test_post_exit_reference_and_exact_cohort_bytes_are_bookended(self):
        import tempfile
        from pathlib import Path
        from granada_engine import process_cohort as c, cohort_bundle as b
        from test_granada_process_cohort import Reader
        path,selector=self.process_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            reference=Path(tmp).resolve()/"cohort-review-reference.json"
            receipt=b.export(path,reference)
            def changed(sel,**kwargs):
                witness=path.with_name(c.WITNESS)
                witness.write_bytes(witness.read_bytes()+b" ")
                return self.observe(sel,**kwargs)
            with self.assertRaises(ValueError):
                self.run_review(process_selector=selector,process_journal=path,process_reader=Reader({},{}),
                    process_reference=reference,process_reference_sha256=receipt["bundle_sha256"],observer=changed)

    def test_reference_without_cohort_or_sha_is_refused(self):
        with self.assertRaises(ValueError):
            self.run_review(process_reference="missing",process_reference_sha256="a"*64)
        path,selector=self.process_fixture()
        with self.assertRaises(ValueError):
            self.run_review(process_selector=selector,process_journal=path,process_reference="missing")


    def test_anchored_public_custody_required_in_fresh_candidate_review(self):
        from granada_engine import orca_request_watch as watch, orca_custody
        from test_granada_orca_custody import complete
        _, fleet, direct = complete()
        ident=orca_custody.private_identity(fleet,direct,fx.DISPATCH)
        self.assertIsNotNone(ident)
        report,dispatch=self.observe(fx.SEL)
        report["custody"]=orca_custody.compare(fleet,direct,dispatch)
        report["_custody_identity"]=ident
        # Generate a separate terminal journal using the actual recorder.
        self.journal.unlink()
        context=review.campaign._slot_identity(self.contract,self.claim,fx.SEL)
        doc=watch._read(self.journal,context)
        watch._record(doc,report,dispatch)
        watch.validate(doc,selector=context)
        watch.save_json(self.journal,doc)
        previous=self.journal.read_bytes()
        def fresh(identity):
            out, dispatch=self.observe(fx.SEL)
            out["custody"]=report["custody"]
            if identity is not None:
                out["_custody_identity"]=identity
            return out,dispatch
        for value in (None,"e"*64):
            with self.assertRaisesRegex(ValueError,"custody"):
                self.run_review(observer=lambda *a,**k:fresh(value))
        result=self.run_review(observer=lambda *a,**k:fresh(ident))
        self.assertTrue(result["public_custody_anchor_matched"])
        self.assertFalse(result["os_identity_verified"])
        self.assertFalse(result["provider_root_verified"])
        self.assertEqual(previous,self.journal.read_bytes())
