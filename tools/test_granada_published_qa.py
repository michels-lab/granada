"""Disposable published Git candidate, synthetic read-only GitHub API."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from granada_engine import published_qa as qa, reviewed_package as package
from granada_engine import campaign_preflight as campaign
import test_granada_reviewed_package as fixtures


class ExactAttemptMetadataTests(unittest.TestCase):
    def setUp(self):
        self.repo="fixture/repo"
        self.branch="granada/fixture"
        self.sha="a"*40
        self.workflow=".github/workflows/qa.yml"
        self.run={"id":123,"run_attempt":2,"workflow_id":456,"head_sha":self.sha,
                  "head_branch":self.branch,"path":self.workflow,"event":"push",
                  "status":"completed","conclusion":"success",
                  "repository":{"full_name":self.repo},"head_repository":{"full_name":self.repo},
                  "created_at":"2026-12-10T19:00:00Z","run_started_at":"2026-12-10T19:01:00Z",
                  "updated_at":"2026-12-10T20:00:00Z"}
        self.job={"id":789,"name":"Windows QA","run_id":123,"run_attempt":2,
                  "head_branch":self.branch,"head_sha":self.sha,"status":"completed","conclusion":"success",
                  "created_at":"2026-12-10T19:01:00Z","started_at":"2026-12-10T19:02:00Z",
                  "completed_at":"2026-12-10T19:10:00Z",
                  "steps":[{"name":"Compile","number":2,"status":"completed","conclusion":"success",
                            "started_at":"2026-12-10T19:03:00Z","completed_at":"2026-12-10T19:04:00Z"},
                           {"name":"Tests","number":3,"status":"completed","conclusion":"success",
                            "started_at":"2026-12-10T19:04:00Z","completed_at":"2026-12-10T19:09:00Z"}]}
        self.policy={"Windows QA":frozenset(("Compile","Tests"))}

    def opening(self,run=None):
        return qa._run(self.run if run is None else run,self.repo,self.branch,self.sha,123,self.workflow)

    def jobs(self,job=None):
        return qa._jobs({"total_count":1,"jobs":[self.job if job is None else job]},
                         self.policy,self.opening(),self.sha,self.branch)


    def test_future_run_completion_cannot_be_current_evidence(self):
        from datetime import datetime,timezone
        now=datetime(2026,12,10,19,59,59,tzinfo=timezone.utc)
        with self.assertRaisesRegex(ValueError,"newer than its observation"):
            qa._run(self.run,self.repo,self.branch,self.sha,123,self.workflow,observed_at=now)
        now=now.replace(hour=20,minute=0,second=0)
        self.assertEqual(qa._run(self.run,self.repo,self.branch,self.sha,123,self.workflow,
                                 observed_at=now),self.opening())

    def test_api_command_resolution_and_decode_share_review_budget(self):
        from datetime import datetime,timezone
        now=datetime(2026,12,12,tzinfo=timezone.utc)
        for stage in ("resolve","decode"):
            clock=[0]
            budget=qa.ReviewBudget(monotonic=lambda:clock[0],wall_clock=lambda:now)
            runner=Mock(return_value=SimpleNamespace(returncode=0,stdout="{}"))
            original=qa.strict_json.loads
            def resolve(args):
                if stage=="resolve":
                    clock[0]=qa.MAX_REVIEW_SECONDS
                return args
            def decode(raw):
                result=original(raw)
                if stage=="decode":
                    clock[0]=qa.MAX_REVIEW_SECONDS
                return result
            with patch.object(qa,"resolve_command",side_effect=resolve), \
                 patch.object(qa.strict_json,"loads",side_effect=decode):
                with self.assertRaisesRegex(ValueError,"budget exhausted"):
                    qa._get("repos/fixture/repo/actions/runs/123",runner,budget=budget)
            self.assertEqual(runner.call_count,0 if stage=="resolve" else 1)

    def test_wall_clock_rollback_expires_review_before_api(self):
        from datetime import datetime,timezone,timedelta
        now=datetime(2026,12,12,tzinfo=timezone.utc)
        clock=[now]
        budget=qa.ReviewBudget(monotonic=lambda:0,wall_clock=lambda:clock[0])
        clock[0]=now-timedelta(seconds=1)
        runner=Mock()
        with self.assertRaisesRegex(ValueError,"wall window invalid"):
            qa._get("repos/fixture/repo/actions/runs/123",runner,budget=budget)
        runner.assert_not_called()

    def test_run_attempt_identity_and_branch_are_mandatory(self):
        self.assertEqual(len(self.jobs()),1)
        for field,value in (("run_attempt",1),("run_attempt",True),("run_attempt",None),
                            ("head_branch","other"),("head_branch",None),("run_id",True)):
            with self.subTest(field=field,value=value):
                with self.assertRaises(ValueError):
                    self.jobs({**self.job,field:value})

    def test_run_chronology_is_strict_and_timezone_aware(self):
        for field,value in (("created_at","2026-12-10T19:02:00Z"),
                            ("run_started_at","2026-12-10T20:01:00Z"),
                            ("updated_at","2026-12-10T20:00:00"),("run_started_at",None)):
            with self.subTest(field=field,value=value):
                with self.assertRaises(ValueError):
                    self.opening({**self.run,field:value})

    def test_job_must_belong_to_exact_attempt_time_window(self):
        for field,value in (("created_at","2026-12-10T18:59:59Z"),
                            ("started_at","2026-12-10T19:00:00Z"),
                            ("completed_at","2026-12-10T20:01:00Z"),
                            ("completed_at","2026-12-10T19:01:00Z"),("started_at",None)):
            with self.subTest(field=field,value=value):
                with self.assertRaises(ValueError):
                    self.jobs({**self.job,field:value})

    def test_required_step_chronology_and_order(self):
        for field,value in (("started_at","2026-12-10T19:01:00Z"),
                            ("completed_at","2026-12-10T19:11:00Z"),
                            ("completed_at","2026-12-10T19:02:00Z"),
                            ("started_at","2026-12-10T19:03:00")):
            job=copy.deepcopy(self.job)
            job["steps"][0][field]=value
            with self.subTest(field=field,value=value):
                with self.assertRaises(ValueError):
                    self.jobs(job)
        job=copy.deepcopy(self.job)
        job["steps"][1]["started_at"]="2026-12-10T19:03:30Z"
        with self.assertRaisesRegex(ValueError,"overlaps"):
            self.jobs(job)

    def test_timestamp_changes_alter_evidence_but_array_order_does_not(self):
        base=self.jobs()
        changed=copy.deepcopy(self.job)
        changed["steps"].reverse()
        self.assertEqual(base,self.jobs(changed))
        changed["steps"][0]["completed_at"]="2026-12-10T19:08:00Z"
        self.assertNotEqual(base,self.jobs(changed))
        changed=copy.deepcopy(self.job)
        changed["completed_at"]="2026-12-10T19:11:00Z"
        self.assertNotEqual(base,self.jobs(changed))


class PublishedQATests(unittest.TestCase):
    def setUp(self):
        self.fx=fixtures.ReviewedPackageTests(methodName="test_prepares_and_rechecks_existing_worktree_without_claim_or_edits")
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        f=self.fx
        # The reviewed base includes the independent workflow before preparing.
        f.app.git("worktree","remove",str(f.dest))
        f.app.git("branch","-D",f.branch)
        workflow=f.app.root/".github"/"workflows"/"qa.yml"
        workflow.parent.mkdir(parents=True,exist_ok=True)
        workflow.write_text("name: Fixture QA\n",encoding="utf-8")
        f.app.git("add",".github/workflows/qa.yml")
        f.app.git("commit","-m","trusted fixture workflow")
        base=f.app.git("rev-parse","HEAD").strip()
        from granada_engine import source_contract as scope
        f.contract=scope.PackageContract(f.contract.task_id,f.contract.repository,base,
                        f.contract.changes,f.contract.brief)
        f.app.git("worktree","add","-b",f.branch,str(f.dest),base)
        self.workflow=".github/workflows/qa.yml"
        self.blob=package.git._text(f.dest,"rev-parse",base+":"+self.workflow)
        with patch.object(campaign,"_remote",return_value=base),patch.object(campaign.development_ref,"_remote",return_value=base):
            f.prepare()
        self.sha=f.candidate()
        for mod,return_value in ((campaign,base),(campaign.development_ref,self.sha)):
            p=patch.object(mod,"_remote",return_value=return_value)
            p.start()
            self.addCleanup(p.stop)
        repo=f.contract.repository
        self.run={"id":123,"run_attempt":1,"workflow_id":456,"head_sha":self.sha,
                  "head_branch":f.branch,"path":self.workflow,"event":"push",
                  "status":"completed","conclusion":"success","created_at":"2026-12-10T19:00:00Z",
                  "run_started_at":"2026-12-10T19:01:00Z","updated_at":"2026-12-10T20:00:00Z",
                  "repository":{"full_name":repo},"head_repository":{"full_name":repo}}
        self.matrix={"total_count":1,"jobs":[{"id":789,"name":"Windows QA","run_id":123,
            "head_sha":self.sha,"head_branch":f.branch,"run_attempt":1,
            "created_at":"2026-12-10T19:01:00Z","started_at":"2026-12-10T19:02:00Z",
            "completed_at":"2026-12-10T19:10:00Z","status":"completed","conclusion":"success",
            "steps":[{"name":"Functional tests","number":2,"status":"completed","conclusion":"success",
                      "started_at":"2026-12-10T19:03:00Z","completed_at":"2026-12-10T19:09:00Z"}]}]}

    def observe(self,rows=None,**kwargs):
        f=self.fx
        rows=rows or [self.run,self.matrix,self.matrix,self.run]
        runner=Mock(side_effect=[SimpleNamespace(returncode=0,stdout=json.dumps(x)) for x in rows])
        opts=dict(expected_digest=f.digest,candidate_sha=self.sha,run_id=123,workflow=self.workflow,
                  workflow_blob=self.blob,jobs=["Windows QA"],steps=["Functional tests"],runner=runner)
        opts.update(kwargs)
        result=qa.review(f.authority,f.app.root,f.dest,f.envelope,**opts)
        for call in runner.call_args_list:
            self.assertIn("GET",call.args[0])
        return result

    def test_exact_published_candidate_and_ci_metadata(self):
        report=self.observe()
        self.assertTrue(report["remote_branch_at_candidate_observed"])
        self.assertTrue(report["workflow_metadata_verified"])
        self.assertFalse(report["functional_qa_verified"])
        self.assertFalse(report["dispatch_allowed"])

    def test_wrong_sha_fork_pr_and_rerun_never_succeed(self):
        for change in ({"head_sha":"a"*40},{"head_repository":{"full_name":"other/fork"}},
                       {"event":"pull_request"},{"run_attempt":2}):
            changed={**self.run,**change}
            with self.assertRaises(ValueError):
                self.observe([self.run,self.matrix,self.matrix,changed])

    def test_exact_attempt_rejects_stale_jobs_even_with_stable_run(self):
        run={**self.run,"run_attempt":2}
        with self.assertRaisesRegex(ValueError,"not exact candidate"):
            self.observe([run,self.matrix,self.matrix,run])
        current=copy.deepcopy(self.matrix)
        current["jobs"][0]["run_attempt"]=2
        result=self.observe([run,current,current,run])
        self.assertEqual(result["workflow_run_attempt"],2)
        self.assertNotEqual(result["qa_evidence_sha256"],self.observe()["qa_evidence_sha256"])

    def test_changed_required_step_time_is_detected_at_bookend(self):
        changed=copy.deepcopy(self.matrix)
        changed["jobs"][0]["steps"][0]["completed_at"]="2026-12-10T19:08:00Z"
        with self.assertRaisesRegex(ValueError,"matrix changed"):
            self.observe([self.run,self.matrix,changed,self.run])
        self.assertNotEqual(self.observe()["qa_evidence_sha256"],
                            self.observe([self.run,changed,changed,self.run])["qa_evidence_sha256"])

    def test_missing_matrix_and_skipped_functional_step_refused(self):
        for key in ("partial","skipped","wrong_sha"):
            matrix=copy.deepcopy(self.matrix)
            if key=="partial":
                matrix["total_count"]=2
            elif key=="skipped":
                matrix["jobs"][0]["steps"][0]["conclusion"]="skipped"
            else:
                matrix["jobs"][0]["head_sha"]="b"*40
            with self.assertRaises(ValueError):
                self.observe([self.run,matrix,matrix,self.run])

    def test_wrong_workflow_blob_or_changed_remote_ref_prevents_observation(self):
        with self.assertRaises(ValueError):
            self.observe(workflow_blob="a"*40)
        with patch.object(campaign.development_ref,"_remote",return_value="c"*40):
            with self.assertRaises(ValueError):
                self.observe()


    def test_distinct_windows_and_linux_required_steps(self):
        matrix=copy.deepcopy(self.matrix)
        second=copy.deepcopy(matrix["jobs"][0])
        second.update(id=790,name="Linux compatibility")
        second["steps"][0]["name"]="Compatibility tests"
        matrix["jobs"].append(second)
        matrix["total_count"]=2
        opts=dict(jobs=None,steps=None,job_steps={"Windows QA":["Functional tests"],
                                                "Linux compatibility":["Compatibility tests"]})
        report=self.observe([self.run,matrix,matrix,self.run],**opts)
        self.assertEqual(report["required_job_count"],2)
        self.assertEqual(report["required_job_step_count"],2)
        matrix["jobs"][1]["steps"][0]["conclusion"]="skipped"
        with self.assertRaises(ValueError):
            self.observe([self.run,matrix,matrix,self.run],**opts)

    def test_policy_rejects_mixed_modes_duplicate_steps_and_numbers(self):
        for opts in ({"jobs":["Windows QA"],"steps":["Functional tests"],"job_steps":{"Windows QA":["Functional tests"]}},
                     {"jobs":None,"steps":None,"job_steps":{"Windows QA":["Functional tests","Functional tests"]}}):
            with self.assertRaises(ValueError):
                self.observe(**opts)
        matrix=copy.deepcopy(self.matrix)
        matrix["jobs"][0]["steps"].append({"name":"Other","number":2,"status":"completed","conclusion":"success"})
        with self.assertRaises(ValueError):
            self.observe([self.run,matrix,matrix,self.run])


    def _native_result_fixture(self):
        from test_granada_reviewed_package_watch import PackageWatchTests
        helper=PackageWatchTests(methodName="test_watch_restart_and_exit_candidate_correlation_never_authorize")
        self.addCleanup(helper.doCleanups)
        helper.fx=self.fx
        helper.journal=self.fx.private/"request-watch.json"
        # Before publication, an externally observed existing native worker
        # has reported exit. No task is dispatched by this fixture.
        with patch.object(campaign.development_ref,"_remote",return_value=self.fx.contract.base_sha):
            recorded=helper.run_watch(helper.observer(exited=True))
        self.assertTrue(recorded["exit_review_required"])
        return helper

    def _qa_options(self):
        return dict(run_id=123,workflow=self.workflow,workflow_blob=self.blob,
                    job_steps={"Windows QA":["Functional tests"]})

    def _runner(self,rows=None):
        return Mock(side_effect=[SimpleNamespace(returncode=0,stdout=json.dumps(x))
                    for x in (rows or [self.run,self.matrix,self.matrix,self.run])])

    def test_full_result_pipeline_keeps_same_watch_after_publication(self):
        from test_granada_process_cohort import Reader
        helper=self._native_result_fixture()
        inputs=helper.process_fixture()
        raw=helper.journal.read_bytes()
        cohort_raw=inputs["process_journal"].read_bytes()
        obs=helper.observer(exited=True)
        result=helper.review(self.sha,obs,qa_options=self._qa_options(),qa_runner=self._runner(),
                             process_reader=Reader({},{}),**inputs)
        self.assertEqual(obs.call_count,2)
        self.assertEqual(result["status"],"native_exit_report_candidate_and_workflow_correlated")
        self.assertTrue(result["remote_branch_at_candidate_observed"])
        self.assertTrue(result["workflow_metadata_verified"])
        self.assertTrue(result["process_cohort_reviewed"])
        self.assertEqual(result["envelope_sha256"],self.fx.digest)
        self.assertEqual(len(result["result_evidence_sha256"]),64)
        for key in ("evidence_authenticity_verified","functional_qa_verified","exit_confirmed",
                    "worker_exit_verified","dispatch_allowed","release_allowed"):
            self.assertIs(result[key],False)
        self.assertEqual(helper.journal.read_bytes(),raw)
        self.assertEqual(inputs["process_journal"].read_bytes(),cohort_raw)
        again=helper.review(self.sha,helper.observer(exited=True),qa_options=self._qa_options(),
                            qa_runner=self._runner(),process_reader=Reader({},{}),**inputs)
        self.assertEqual(again["result_evidence_sha256"],result["result_evidence_sha256"])

    def test_pipeline_refuses_wrong_qa_attempt_or_new_native_identity(self):
        helper=self._native_result_fixture()
        raw=helper.journal.read_bytes()
        bad={**self.run,"run_attempt":2}
        with self.assertRaises(ValueError):
            helper.review(self.sha,helper.observer(exited=True),qa_options=self._qa_options(),
                          qa_runner=self._runner([self.run,self.matrix,self.matrix,bad]))
        from unittest.mock import Mock
        first=helper.observer(exited=True)
        changed=helper.observer(exited=True,changed=True)
        def observe(*args,**kwargs):
            return (changed if first.call_count else first)(*args,**kwargs)
        with self.assertRaises(ValueError):
            helper.review(self.sha,observe,qa_options=self._qa_options(),qa_runner=self._runner())
        self.assertEqual(helper.journal.read_bytes(),raw)


    def test_late_candidate_review_does_not_start_github_observation(self):
        from datetime import datetime,timezone
        clock=[0]
        now=datetime(2026,12,12,tzinfo=timezone.utc)
        budget=qa.ReviewBudget(monotonic=lambda:clock[0],wall_clock=lambda:now)
        runner=self._runner()
        def candidate(*args,**kwargs):
            clock[0]=qa.MAX_REVIEW_SECONDS
            return {"base_sha":self.fx.contract.base_sha}
        f=self.fx
        with patch.object(qa,"ReviewBudget",return_value=budget), \
             patch.object(package,"review_candidate",side_effect=candidate):
            with self.assertRaisesRegex(ValueError,"budget exhausted"):
                qa.review(f.authority,f.app.root,f.dest,f.envelope,
                        expected_digest=f.digest,candidate_sha=self.sha,runner=runner,**self._qa_options())
        runner.assert_not_called()

    def test_qa_bookend_detects_git_change_after_final_run(self):
        runner=self._runner()
        real=runner.side_effect
        from granada_engine import published_qa
        original=package.review_candidate
        calls=[]
        def candidate(*args,**kwargs):
            calls.append(1)
            result=original(*args,**kwargs)
            if len(calls)==3:
                result["reviewed_master_sha"]="f"*40
            return result
        f=self.fx
        with patch.object(package,"review_candidate",side_effect=candidate):
            with self.assertRaises(ValueError):
                published_qa.review(f.authority,f.app.root,f.dest,f.envelope,
                        expected_digest=f.digest,candidate_sha=self.sha,runner=runner,**self._qa_options())
        self.assertEqual(len(calls),3)


    def completed_master(self):
        from datetime import datetime,timezone
        from contextlib import nullcontext
        from granada_engine import master_bridge as bridge
        f=self.fx
        prior=copy.deepcopy(f.snapshot)
        now=datetime.now(timezone.utc).isoformat()
        current=copy.deepcopy(prior)
        current.update(sha="f"*40,fresh_fetch=True,observed_at=now)
        handoff={"handoff_id":"fixture-complete","task_id":f.contract.task_id,
                 "repository":f.contract.repository,"branch":f.branch,
                 "from_owner":"independent-maintainer","from_role":"app-maintainer",
                 "status":"completed","evidence_status":"verified","created_at":now,
                 "outcome":"fixture candidate reviewed","areas_changed":["helper.py"],
                 "commits":[self.sha],"validations":["fixture QA metadata"],
                 "blockers":[],"remaining_work":[]}
        current["handoffs"]["history"].append(handoff)
        current["handoffs"]["latest"][f.contract.task_id]=handoff
        current["queue"]["items"][0]["execution"]="done"
        f.authority.transaction.side_effect=lambda: nullcontext()
        historical={bridge.QUEUE:prior["queue"],bridge.CLAIMS:prior["claims"],
                    bridge.APPS:prior["registry"],bridge.HANDOFFS:prior["handoffs"]}
        for target,name,kwargs in (
            (campaign.lab_preflight,"_authority_snapshot_locked",{"return_value":current}),
            (campaign.lab_preflight,"_read_doc",{"side_effect":lambda auth,sha,path:historical[path]}),
            (campaign.lab_preflight,"_remote_head",{"return_value":current["sha"]})):
            p=patch.object(target,name,**kwargs);p.start();self.addCleanup(p.stop)
        return current,handoff

    def test_completed_handoff_is_observed_without_reopening_admission(self):
        helper=self._native_result_fixture()
        current,handoff=self.completed_master()
        with patch.object(campaign.lab_preflight,"authority_snapshot",return_value=current):
            with self.assertRaises(ValueError):
                self.observe()
        raw=helper.journal.read_bytes()
        out=helper.review(self.sha,helper.observer(exited=True),qa_options=self._qa_options(),
                          qa_runner=self._runner(),completed_handoff=True)
        self.assertTrue(out["completed_handoff_observed"])
        self.assertEqual(out["reviewed_master_sha"],current["sha"])
        self.assertEqual(len(out["handoff_sha256"]),64)
        self.assertFalse(out["functional_qa_verified"])
        self.assertFalse(out["exit_confirmed"])
        self.assertEqual(helper.journal.read_bytes(),raw)

    def test_completed_handoff_rejects_wrong_candidate_or_noncompleted_evidence(self):
        current,handoff=self.completed_master()
        for key,value in (("commits",["b"*40]),("status","released"),
                          ("evidence_status","blocked"),("branch","granada/wrong"),
                          ("validations",[]),("remaining_work",["unfinished"])):
            old=handoff[key];handoff[key]=value
            with self.assertRaises(ValueError):
                self.observe(completed_handoff=True)
            handoff[key]=old


    def test_published_result_retains_all_evidence_and_recovers_historical_state(self):
        from test_granada_process_cohort import Reader
        from granada_engine import reviewed_package_watch as watch
        import test_granada_orca_request_receipt as native_fixture
        helper=self._native_result_fixture()
        f=self.fx
        inputs=helper.process_fixture()
        output=f.private/"package-result.json"
        result=helper.review(self.sha,helper.observer(exited=True),qa_options=self._qa_options(),
                       qa_runner=self._runner(),process_reader=Reader({},{}),result_output=output,**inputs)
        status=watch.inspect(f.authority,f.app.root,f.dest,f.envelope,expected_digest=f.digest,
                 selector=native_fixture.SEL,watch_path=helper.journal,result_file=output,
                 expected_result_digest=result["result_file_sha256"])
        self.assertEqual(status["historical_qa_evidence_sha256"],result["qa_evidence_sha256"])
        self.assertEqual(status["historical_process_reference_sha256"],inputs["process_reference_sha256"])
        self.assertFalse(status["functional_qa_verified"])
        self.assertFalse(status["current_workflow_evidence_revalidated"])


    def test_completed_task_removed_from_active_queue_remains_reviewable(self):
        helper=self._native_result_fixture()
        current,handoff=self.completed_master()
        current["queue"]["items"]=[r for r in current["queue"]["items"]
                                  if r["id"]!=self.fx.contract.task_id]
        out=helper.review(self.sha,helper.observer(exited=True),qa_options=self._qa_options(),
                          qa_runner=self._runner(),completed_handoff=True)
        self.assertTrue(out["completed_handoff_observed"])
        self.assertFalse(out["dispatch_allowed"])
        self.assertFalse(out["functional_qa_verified"])

    def test_completed_handoff_cannot_ignore_newer_history_or_conflicting_current_queue(self):
        current,handoff=self.completed_master()
        row=current["queue"]["items"][0]
        row["repository"]="michels-lab/IG-Cleaner-Pro"
        with self.assertRaises(ValueError):
            self.observe(completed_handoff=True)
        row["repository"]=self.fx.contract.repository
        current["handoffs"]["history"].append({**handoff,"handoff_id":"later",
                                                 "status":"released","evidence_status":"blocked"})
        with self.assertRaises(ValueError):
            self.observe(completed_handoff=True)

    def test_completed_handoff_missing_required_closure_fields_is_refused(self):
        current,handoff=self.completed_master()
        for key in ("outcome","areas_changed","blockers","remaining_work"):
            value=handoff.pop(key)
            with self.assertRaises(ValueError):
                self.observe(completed_handoff=True)
            handoff[key]=value
