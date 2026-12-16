"""Real disposable Git result and durable journal; synthetic native receipts."""
import copy
import json
import unittest
from unittest.mock import Mock
from granada_engine import reviewed_package_watch as watch, orca_request_receipt as native
from granada_engine.supervisor import LAB
import test_granada_reviewed_package as base
import test_granada_orca_custody as custody
import test_granada_orca_request_receipt as fx


class PackageWatchTests(unittest.TestCase):
    def setUp(self):
        self.fx=base.ReviewedPackageTests(methodName="test_prepares_and_rechecks_existing_worktree_without_claim_or_edits")
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.fx.prepare()
        self.journal=self.fx.private/"request-watch.json"

    def observer(self,*,exited=False,changed=False,wrong_spec=False,stage_conflict=False):
        def observe(selector,*,hostname,_private,expected_spec,expected_worktree):
            data,fleet,direct=custody.complete()
            ident="fixture-repo::"+str(self.fx.dest)
            for row in (direct["worker"],direct["terminalResource"],direct["terminal"]):
                row["worktreeId"]=ident
            direct["terminal"]["worktreePath"]=str(self.fx.dest)
            state="succeeded" if exited else "ready"
            fleet["projection"]["stage"]={"worker":state}
            direct["worker"]["state"]=state
            # Fleet, worker and direct projection are independent source fields.
            # Only the deliberate negative fixture leaves the direct stage stale.
            if not stage_conflict:
                direct["projection"]["stage"]={"worker":state}
            if exited:
                for p in (fleet["projection"],direct["projection"]):
                    p["liveness"]["verdict"]="exited"
                direct["observation"]["status"]="exit_reported_not_authorized"
            if changed:
                direct["dispatch"]["processIncarnation"]="pty:private:ffffffff-ffff-ffff-ffff-ffffffffffff"
                direct["terminal"]["incarnationId"]="ffffffff-ffff-ffff-ffff-ffffffffffff"
            task=fx.env({"runId":fx.SEL["run_id"],"count":1,"tasks":[
                {"id":fx.SEL["task_id"],"spec":"wrong" if wrong_spec else expected_spec,"dispatch_id":fx.DISPATCH}]})
            data.insert(4,task)
            return native.observe(selector,hostname=hostname,_private=_private,
                                  expected_spec=expected_spec,expected_worktree=expected_worktree,
                                  runner=fx.run_payloads(data))
        return Mock(side_effect=observe)

    def run_watch(self,observer,*,ticks=1):
        f=self.fx
        return watch.watch(f.authority,f.app.root,f.dest,f.envelope,expected_digest=f.digest,
                           selector=fx.SEL,watch_path=self.journal,hostname=LAB,
                           observer=observer,ticks=ticks,sleep=Mock())

    def review(self,sha,observer,**kwargs):
        f=self.fx
        return watch.review_result(f.authority,f.app.root,f.dest,f.envelope,expected_digest=f.digest,
                          selector=fx.SEL,watch_path=self.journal,candidate_sha=sha,
                          hostname=LAB,observer=observer,**kwargs)

    def test_watch_restart_and_exit_candidate_correlation_never_authorize(self):
        self.assertEqual(self.run_watch(self.observer())["last"]["status"],"correlated")
        out=self.run_watch(self.observer(exited=True))
        self.assertTrue(out["exit_review_required"])
        self.assertTrue(out["public_custody_anchor_present"])
        sha=self.fx.candidate()
        raw=self.journal.read_bytes()
        obs=self.observer(exited=True)
        result=self.review(sha,obs)
        self.assertEqual(obs.call_count,2)
        self.assertEqual(result["status"],"native_exit_report_and_candidate_correlated")
        self.assertEqual(result["candidate_sha"],sha)
        self.assertTrue(result["native_worktree_path_correlated"])
        for key in ("exit_confirmed","dispatch_allowed","functional_qa_verified",
                    "worker_exit_verified","native_worktree_attribution_verified","merge_allowed"):
            self.assertIs(result[key],False)
        self.assertEqual(self.journal.read_bytes(),raw)
        for secret in (*fx.SEL.values(),fx.DISPATCH,"private reviewed brief"):
            self.assertNotIn(secret,json.dumps(result))
            self.assertNotIn(secret,raw.decode("utf-8"))

    def test_contradictory_exit_stage_cannot_establish_terminal_anchor(self):
        out=self.run_watch(self.observer(exited=True,stage_conflict=True))
        self.assertFalse(out["exit_review_required"])
        self.assertFalse(out["public_custody_anchor_present"])
        sha=self.fx.candidate()
        obs=self.observer(exited=True)
        with self.assertRaises(ValueError):
            self.review(sha,obs)
        obs.assert_not_called()

    def test_wrong_spec_and_changed_incarnation_quarantine(self):
        self.assertEqual(self.run_watch(self.observer())["last"]["status"],"correlated")
        out=self.run_watch(self.observer(changed=True))
        self.assertTrue(out["identity_quarantined"])
        obs=self.observer()
        self.assertEqual(self.run_watch(obs)["ticks_this_run"],0)
        obs.assert_not_called()

    def test_transient_native_transport_loss_keeps_bound_package_watch_running(self):
        import subprocess
        def timed_out(selector,*,hostname,_private,expected_spec,expected_worktree):
            data=fx.fixture()
            task=fx.env({"runId":fx.SEL["run_id"],"count":1,"tasks":[
                {"id":fx.SEL["task_id"],"spec":expected_spec,"dispatch_id":fx.DISPATCH}]})
            data.insert(4,task)
            runner=fx.run_payloads(data)
            from types import SimpleNamespace
            seq=[SimpleNamespace(returncode=0,stdout=json.dumps(p)) for p in data]
            seq[3]=subprocess.TimeoutExpired("private",20)
            runner.side_effect=seq
            return native.observe(selector,hostname=hostname,_private=_private,
                expected_spec=expected_spec,expected_worktree=expected_worktree,runner=runner)
        self.run_watch(self.observer())
        before=json.loads(self.journal.read_bytes())
        next_observer=self.observer()
        calls=Mock(side_effect=[None,None])
        def mixed(*args,**kwargs):
            calls()
            return timed_out(*args,**kwargs) if calls.call_count==1 else next_observer(*args,**kwargs)
        result=self.run_watch(mixed,ticks=2)
        saved=json.loads(self.journal.read_bytes())
        self.assertEqual(result["ticks_this_run"],2)
        self.assertFalse(result["identity_quarantined"])
        self.assertEqual(saved["history"][-2]["state"],"unverifiable")
        self.assertEqual(saved["history"][-2]["status"],"review_required")
        self.assertEqual(saved["history"][-1]["status"],"correlated")
        self.assertEqual(saved["dispatch_digest"],before["dispatch_digest"])
        self.assertEqual(saved["custody_digest"],before["custody_digest"])

    def test_exact_spec_mismatch_never_establishes_binding(self):
        out=self.run_watch(self.observer(wrong_spec=True))
        self.assertTrue(out["identity_quarantined"])
        self.assertFalse(out["public_custody_anchor_present"])

    def test_result_requires_exit_anchor_and_fresh_same_identity(self):
        self.run_watch(self.observer())
        sha=self.fx.candidate()
        obs=self.observer(exited=True)
        with self.assertRaises(ValueError):
            self.review(sha,obs)
        obs.assert_not_called()
        self.run_watch(self.observer(exited=True))
        raw=self.journal.read_bytes()
        for observer in (self.observer(),self.observer(exited=True,changed=True)):
            with self.assertRaises(ValueError):
                self.review(sha,observer)
        self.assertEqual(self.journal.read_bytes(),raw)

    def test_changed_envelope_and_wrong_host_do_not_poll(self):
        f=self.fx
        obs=self.observer()
        with self.assertRaises(ValueError):
            watch.watch(f.authority,f.app.root,f.dest,f.envelope,expected_digest=f.digest,
                        selector=fx.SEL,watch_path=self.journal,hostname="other",observer=obs)
        f.envelope.write_bytes(f.envelope.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            self.run_watch(obs)
        obs.assert_not_called()
        self.assertFalse(self.journal.exists())


    def test_status_matches_private_context_without_native_or_authority_call(self):
        from unittest.mock import patch
        f=self.fx
        def inspect():
            return watch.inspect(f.authority,f.app.root,f.dest,f.envelope,
                    expected_digest=f.digest,selector=fx.SEL,watch_path=self.journal)
        with patch.object(watch.package,"_authority",side_effect=AssertionError("must not fetch")), \
             patch.object(native,"observe",side_effect=AssertionError("must not observe")):
            missing=inspect()
            self.assertEqual(missing["state"],"not_observed")
            self.assertFalse(missing["retained_package_context_matched"])
            self.assertFalse(self.journal.exists())
        self.run_watch(self.observer(exited=True))
        raw=self.journal.read_bytes()
        with patch.object(watch.package,"_authority",side_effect=AssertionError("must not fetch")), \
             patch.object(native,"observe",side_effect=AssertionError("must not observe")):
            report=inspect()
        self.assertTrue(report["retained_package_context_matched"])
        self.assertTrue(report["public_custody_anchor_present"])
        self.assertTrue(report["native_request_completion_recorded"])
        self.assertEqual(report["state"],"watch_exit_review")
        self.assertFalse(report["live_authority_verified"])
        self.assertFalse(report["exit_confirmed"])
        self.assertEqual(self.journal.read_bytes(),raw)
        with self.assertRaises(ValueError):
            watch.inspect(f.authority,f.app.root,f.dest,f.envelope,expected_digest=f.digest,
                    selector={**fx.SEL,"task_id":"other"},watch_path=self.journal)


    def test_cli_status_retains_private_context_without_live_observation(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch
        from granada_engine import cli
        f=self.fx
        self.run_watch(self.observer(exited=True))
        selector=f.private/"selector.json"
        selector.write_text(json.dumps(fx.SEL),encoding="utf-8")
        args=["reviewed-package","status","--master-checkout",str(f.authority.root),
              "--source",str(f.app.root),"--worktree",str(f.dest),"--envelope",str(f.envelope),
              "--expected-envelope-sha256",f.digest,"--selector",str(selector),"--journal",str(self.journal)]
        before=self.journal.read_bytes()
        with patch.object(cli.master_bridge,"MasterCheckout",return_value=f.authority), \
             patch.object(watch.package,"_authority",side_effect=AssertionError("must not fetch")), \
             patch.object(native,"observe",side_effect=AssertionError("must not observe")), \
             redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(args),2)
        report=json.loads(out.getvalue())
        self.assertTrue(report["retained_package_context_matched"])
        self.assertEqual(report["state"],"watch_exit_review")
        self.assertFalse(report["dispatch_allowed"])
        self.assertEqual(self.journal.read_bytes(),before)


    def test_worktree_id_path_mismatch_refuses_exact_spec_and_custody(self):
        f=self.fx
        def observe(selector,*,hostname,_private,expected_spec,expected_worktree):
            data,fleet,direct=custody.complete()
            ident="fixture-repo::"+str(f.app.root)
            for row in (direct["worker"],direct["terminalResource"],direct["terminal"]):
                row["worktreeId"]=ident
            direct["terminal"]["worktreePath"]=str(f.app.root)
            fleet["projection"]["stage"]={"worker":"ready"}
            direct["worker"]["state"]="ready"
            data.insert(4,fx.env({"runId":fx.SEL["run_id"],"count":1,"tasks":[
                {"id":fx.SEL["task_id"],"spec":expected_spec,"dispatch_id":fx.DISPATCH}]}))
            return native.observe(selector,hostname=hostname,_private=_private,
                                  expected_spec=expected_spec,expected_worktree=expected_worktree,
                                  runner=fx.run_payloads(data))
        result=self.run_watch(observe)
        self.assertTrue(result["identity_quarantined"])
        self.assertFalse(result["public_custody_anchor_present"])

    def test_worktree_path_contract_rejects_alias_and_folder_instance(self):
        f=self.fx
        _,_,direct=custody.complete()
        ident="fixture-repo::"+str(f.dest)
        for row in (direct["worker"],direct["terminalResource"],direct["terminal"]):
            row["worktreeId"]=ident
        direct["terminal"]["worktreePath"]=str(f.dest)
        self.assertTrue(custody.orca_custody.worktree_path_matches(direct,f.dest))
        for value in (str(f.app.root),str(f.dest)+"/..",str(f.dest)+"::workspace:"+"a"*36,"relative"):
            direct["terminal"]["worktreePath"]=value
            self.assertFalse(custody.orca_custody.worktree_path_matches(direct,f.dest))
        direct["terminal"]=None
        self.assertFalse(custody.orca_custody.worktree_path_matches(direct,f.dest))
        direct["projection"]["liveness"]["verdict"]="exited"
        self.assertTrue(custody.orca_custody.worktree_path_matches(direct,f.dest))
        direct["worker"]["worktreeId"]=ident+"::workspace:"+"a"*36
        direct["terminalResource"]["worktreeId"]=direct["worker"]["worktreeId"]
        self.assertFalse(custody.orca_custody.worktree_path_matches(direct,f.dest))


    def process_fixture(self,missing=True):
        from datetime import datetime,timezone
        from granada_engine import process_cohort as c, cohort_bundle as b
        from test_granada_process_cohort import Reader
        import tempfile
        from pathlib import Path
        path=self.fx.private/c.NAME
        selector={"runtime_id":fx.SEL["runtime_id"],"dispatch_id":fx.DISPATCH,
                  "root_pid":101,"root_created":1000}
        now=datetime.now(timezone.utc)
        c.initialize(selector,path,hostname=LAB,reader=Reader({101:1},{101:1000}),now=now)
        if missing:
            c.sample(selector,path,hostname=LAB,reader=Reader({},{}),now=now)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        reference=Path(tmp.name).resolve()/"cohort-review-reference.json"
        proof=b.export(path,reference)
        return dict(process_selector=selector,process_journal=path,process_reference=reference,
                    process_reference_sha256=proof["bundle_sha256"])

    def test_result_cross_checks_known_process_cohort_and_independent_reference(self):
        from test_granada_process_cohort import Reader
        self.run_watch(self.observer(exited=True))
        sha=self.fx.candidate()
        inputs=self.process_fixture()
        raw=inputs["process_journal"].read_bytes()
        out=self.review(sha,self.observer(exited=True),process_reader=Reader({},{}),**inputs)
        self.assertTrue(out["process_cohort_reviewed"])
        self.assertTrue(out["independent_process_reference_checked"])
        self.assertTrue(out["process_cohort"]["fresh_targeted_census_matches"])
        self.assertFalse(out["complete_process_tree_verified"])
        self.assertFalse(out["exit_confirmed"])
        self.assertEqual(raw,inputs["process_journal"].read_bytes())

    def test_native_exit_cannot_override_live_or_reused_process_identity(self):
        from test_granada_process_cohort import Reader
        self.run_watch(self.observer(exited=True))
        sha=self.fx.candidate()
        inputs=self.process_fixture()
        for creation in (1000,9000,None):
            with self.assertRaises(ValueError):
                self.review(sha,self.observer(exited=True),process_reader=Reader({101:1},{101:creation}),**inputs)

    def test_process_reference_change_or_partial_input_held(self):
        from test_granada_process_cohort import Reader
        self.run_watch(self.observer(exited=True))
        sha=self.fx.candidate()
        inputs=self.process_fixture()
        with self.assertRaises(ValueError):
            self.review(sha,self.observer(exited=True),process_selector=inputs["process_selector"])
        raw=inputs["process_reference"].read_bytes()
        inputs["process_reference"].write_bytes(raw+b" ")
        with self.assertRaises(ValueError):
            self.review(sha,self.observer(exited=True),process_reader=Reader({},{}),**inputs)


    def test_known_transition_skips_worker_show_and_never_binds(self):
        f=self.fx
        for state in ("starting","stopping","start_unknown","stop_unknown",None):
            data,fleet,direct=custody.complete()
            fleet["projection"]["stage"]={"worker":state}
            # No worker-show response supplied: only task-list and final
            # request/status bookends after the fleet census.
            task=fx.env({"runId":fx.SEL["run_id"],"count":1,"tasks":[
                {"id":fx.SEL["task_id"],"spec":"spec","dispatch_id":fx.DISPATCH}]})
            runner=fx.run_payloads([*data[:3],task,*data[4:]])
            report,dispatch=native.observe(fx.SEL,hostname=LAB,_private=True,expected_spec="spec",
                                            expected_worktree=f.dest,runner=runner)
            self.assertIsNone(dispatch)
            self.assertIn("native_worker_transition_or_stage_unverified",report["findings"])
            self.assertFalse(report["native_worktree_path_correlated"])
            self.assertFalse(report["native_internal_reconciliation_excluded"])
            self.assertTrue(all("worker-show" not in call.args[0] for call in runner.call_args_list))


    def test_result_rejects_incomplete_or_mixed_published_policy_before_native_poll(self):
        self.run_watch(self.observer(exited=True))
        sha=self.fx.candidate()
        obs=self.observer(exited=True)
        for policy in ({"run_id":123},
                       {"run_id":True,"workflow":".github/workflows/qa.yml","workflow_blob":"a"*40,
                        "job_steps":{"Windows":["Tests"]}},
                       {"run_id":123,"workflow":"../not-a-workflow.yml","workflow_blob":"a"*40,
                        "job_steps":{"Windows":["Tests"]}},
                       {"run_id":123,"workflow":".github/workflows/qa.yml","workflow_blob":"a"*40,
                        "jobs":["Windows"],"steps":["Tests"],"job_steps":{"Windows":["Tests"]}}):
            with self.assertRaises(ValueError):
                self.review(sha,obs,qa_options=policy)
        obs.assert_not_called()


    def test_retained_result_recovers_without_native_or_authority_and_never_overwrites(self):
        from unittest.mock import patch
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        output=f.private/"package-result.json"
        report=self.review(sha,self.observer(exited=True),result_output=output)
        self.assertTrue(report["historical_result_retained"])
        self.assertEqual(output.stat().st_nlink,1)
        raw=output.read_bytes()
        digest=report["result_file_sha256"]
        def status():
            return watch.inspect(f.authority,f.app.root,f.dest,f.envelope,
                expected_digest=f.digest,selector=fx.SEL,watch_path=self.journal,
                result_file=output,expected_result_digest=digest)
        with patch.object(watch.package,"_authority",side_effect=AssertionError("must not fetch")), \
             patch.object(native,"observe",side_effect=AssertionError("must not observe")):
            recovered=status()
        self.assertTrue(recovered["historical_result_retained"])
        self.assertEqual(recovered["historical_candidate_sha"],sha)
        self.assertEqual(recovered["result_evidence_sha256"],report["result_evidence_sha256"])
        for key in ("current_process_evidence_revalidated","current_workflow_evidence_revalidated",
                    "result_authenticity_verified","exit_confirmed","worker_exit_verified","dispatch_allowed"):
            self.assertIs(recovered[key],False)
        obs=self.observer(exited=True)
        with self.assertRaises(FileExistsError):
            self.review(sha,obs,result_output=output)
        obs.assert_not_called()
        self.assertEqual(output.read_bytes(),raw)
        output.write_bytes(raw+b" ")
        with self.assertRaises(ValueError):
            status()

    def test_historical_result_rejects_different_watch_even_with_valid_file_digest(self):
        import hashlib
        from granada_engine import package_result_evidence as e
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        output=f.private/e.NAME
        self.review(sha,self.observer(exited=True),result_output=output)
        doc=json.loads(output.read_bytes())
        doc["commitment"]["watch"]="f"*64
        altered=e._encoded(e._document(doc["commitment"]))
        output.write_bytes(altered)
        with self.assertRaisesRegex(ValueError,"does not match"):
            watch.inspect(f.authority,f.app.root,f.dest,f.envelope,expected_digest=f.digest,
                selector=fx.SEL,watch_path=self.journal,result_file=output,
                expected_result_digest=hashlib.sha256(altered).hexdigest())

    def test_equal_byte_result_replacement_after_publication_has_no_receipt(self):
        from unittest.mock import patch
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        output=f.private/"package-result.json"
        original=watch.store.publish_new_bytes
        def publish(path,raw,**kwargs):
            info=original(path,raw,**kwargs)
            if path==output:
                other=output.with_suffix(".replacement")
                other.write_bytes(raw)
                other.replace(output)
            return info
        with patch.object(watch.store,"publish_new_bytes",side_effect=publish):
            with self.assertRaisesRegex(ValueError,"retained result changed"):
                self.review(sha,self.observer(exited=True),result_output=output)
        self.assertTrue(output.exists())

    def test_result_retention_failure_preserves_original_watch(self):
        from unittest.mock import patch
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        output=f.private/"package-result.json"
        before=self.journal.read_bytes()
        original=watch.store.publish_new_bytes
        def publish(path,raw,**kwargs):
            def fail():
                raise ValueError("changed before publication")
            return original(path,raw,prefix=kwargs["prefix"],before_link=fail)
        with patch.object(watch.store,"publish_new_bytes",side_effect=publish):
            with self.assertRaisesRegex(ValueError,"changed before publication"):
                self.review(sha,self.observer(exited=True),result_output=output)
        self.assertFalse(output.exists())
        self.assertEqual(self.journal.read_bytes(),before)


    def test_result_retention_refuses_worktree_change_at_publication(self):
        from unittest.mock import patch
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        output=f.private/"package-result.json"
        original=watch.store.publish_new_bytes
        def publish(path,raw,**kwargs):
            (f.dest/"operator-local.txt").write_text("preserve",encoding="utf-8")
            return original(path,raw,**kwargs)
        with patch.object(watch.store,"publish_new_bytes",side_effect=publish):
            with self.assertRaises(ValueError):
                self.review(sha,self.observer(exited=True),result_output=output)
        self.assertFalse(output.exists())
        self.assertEqual((f.dest/"operator-local.txt").read_text(encoding="utf-8"),"preserve")


    def test_new_result_must_share_watch_recovery_domain(self):
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        other=f.private/"other"
        other.mkdir(mode=0o700)
        observer=self.observer(exited=True)
        with self.assertRaisesRegex(ValueError,"share the private watch directory"):
            self.review(sha,observer,result_output=other/"package-result.json")
        observer.assert_not_called()


    def test_insecure_result_directory_rejected_before_observation(self):
        import os
        if os.name == "nt":
            self.skipTest("POSIX mode bits only")
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        other=f.private/"insecure"
        other.mkdir(mode=0o700)
        other.chmod(0o755)
        observer=self.observer(exited=True)
        before=self.journal.read_bytes()
        with self.assertRaisesRegex(ValueError,"owner-private"):
            self.review(sha,observer,result_output=other/"package-result.json")
        observer.assert_not_called()
        self.assertFalse((other/"package-result.json").exists())
        self.assertEqual(self.journal.read_bytes(),before)

    def test_retained_result_fences_missing_and_changed_watch_on_restart(self):
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        output=f.private/"package-result.json"
        self.review(sha,self.observer(exited=True),result_output=output)
        result_bytes=output.read_bytes()
        original=self.journal.read_bytes()
        observer=self.observer()
        self.assertEqual(self.run_watch(observer)["ticks_this_run"],0)
        observer.assert_not_called()
        self.journal.unlink()
        with self.assertRaisesRegex(ValueError,"retained package result/watch pair"):
            self.run_watch(observer)
        self.assertFalse(self.journal.exists())
        changed=original+b" "
        self.journal.write_bytes(changed)
        with self.assertRaisesRegex(ValueError,"retained package result/watch pair"):
            self.run_watch(observer)
        self.assertEqual(self.journal.read_bytes(),changed)
        self.assertEqual(output.read_bytes(),result_bytes)
        self.journal.write_bytes(original)
        output.write_bytes(result_bytes+b" ")
        with self.assertRaisesRegex(ValueError,"retained package result/watch pair"):
            self.run_watch(observer)
        self.assertEqual(self.journal.read_bytes(),original)
        self.assertEqual(output.read_bytes(),result_bytes+b" ")
        observer.assert_not_called()


    def test_legacy_watch_in_memory_migration_cannot_publish_unarchivable_result(self):
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        original=self.journal.read_bytes()
        legacy=json.loads(original)
        del legacy["exit_seen"]
        self.journal.write_text(json.dumps(legacy),encoding="utf-8")
        before=self.journal.read_bytes()
        output=f.private/"package-result.json"
        observer=self.observer(exited=True)
        with self.assertRaisesRegex(ValueError,"exact retained terminal watch invalid"):
            self.review(sha,observer,result_output=output)
        observer.assert_not_called()
        self.assertFalse(output.exists())
        self.assertEqual(self.journal.read_bytes(),before)

    def test_local_result_status_and_vault_agree_on_exact_legacy_watch_refusal(self):
        import hashlib
        from granada_engine import package_result_evidence as e
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        output=f.private/e.NAME
        self.review(sha,self.observer(exited=True),result_output=output)
        legacy=json.loads(self.journal.read_bytes())
        del legacy["completed_seen"]
        self.journal.write_text(json.dumps(legacy),encoding="utf-8")
        before=self.journal.read_bytes()
        proof=json.loads(output.read_bytes())["commitment"]
        proof["watch"]=hashlib.sha256(before).hexdigest()
        result=e._encoded(e._document(proof))
        output.write_bytes(result)
        with self.assertRaisesRegex(ValueError,"exact retained terminal watch invalid"):
            e.validate_bytes(result,before)
        with self.assertRaisesRegex(ValueError,"exact retained terminal watch invalid"):
            watch.inspect(f.authority,f.app.root,f.dest,f.envelope,
                expected_digest=f.digest,selector=fx.SEL,watch_path=self.journal,
                result_file=output,expected_result_digest=hashlib.sha256(result).hexdigest())
        self.assertEqual(output.read_bytes(),result)
        self.assertEqual(self.journal.read_bytes(),before)


    def test_status_without_result_digest_reports_pair_or_holds_orphan(self):
        from unittest.mock import patch
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        output=f.private/"package-result.json"
        def status():
            return watch.inspect(f.authority,f.app.root,f.dest,f.envelope,
                expected_digest=f.digest,selector=fx.SEL,watch_path=self.journal)
        self.assertFalse(status()["canonical_result_pair_present"])
        self.review(sha,self.observer(exited=True),result_output=output)
        original=self.journal.read_bytes()
        result=output.read_bytes()
        with patch.object(watch.package,"_authority",side_effect=AssertionError("must not fetch")), \
             patch.object(native,"observe",side_effect=AssertionError("must not observe")):
            report=status()
            self.assertTrue(report["canonical_result_pair_present"])
            self.assertTrue(report["canonical_result_pair_structurally_checked"])
            self.assertFalse(report["authenticity_verified"])
            self.assertNotIn("historical_candidate_sha",report)
            self.journal.unlink()
            with self.assertRaisesRegex(ValueError,"retained package result/watch pair"):
                status()
            self.assertFalse(self.journal.exists())
            self.journal.write_bytes(original+b" ")
            with self.assertRaisesRegex(ValueError,"retained package result/watch pair"):
                status()
        self.assertEqual(output.read_bytes(),result)
        self.assertEqual(self.journal.read_bytes(),original+b" ")

    def test_status_holds_equal_byte_watch_replacement_between_bookends(self):
        from unittest.mock import patch
        f=self.fx
        self.run_watch(self.observer(exited=True))
        before=self.journal.read_bytes()
        real=watch.journal._retained_result_preimage
        def changed(path,raw):
            result=real(path,raw)
            other=self.journal.with_suffix(".replacement")
            other.write_bytes(before)
            other.replace(self.journal)
            return result
        with patch.object(watch.journal,"_retained_result_preimage",side_effect=changed):
            with self.assertRaisesRegex(ValueError,"watch preimage changed"):
                watch.inspect(f.authority,f.app.root,f.dest,f.envelope,
                    expected_digest=f.digest,selector=fx.SEL,watch_path=self.journal)
        self.assertEqual(self.journal.read_bytes(),before)

    def test_status_holds_result_appearing_between_read_only_bookends(self):
        from unittest.mock import patch
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        output=f.private/"package-result.json"
        self.review(sha,self.observer(exited=True),result_output=output)
        result=output.read_bytes()
        output.unlink()
        before=self.journal.read_bytes()
        real=watch.journal._retained_result_preimage
        calls=0
        def changed(path,raw):
            nonlocal calls
            calls+=1
            if calls==2:
                output.write_bytes(result)
            return real(path,raw)
        with patch.object(watch.journal,"_retained_result_preimage",side_effect=changed):
            with self.assertRaisesRegex(ValueError,"retained result changed during historical status"):
                watch.inspect(f.authority,f.app.root,f.dest,f.envelope,
                    expected_digest=f.digest,selector=fx.SEL,watch_path=self.journal)
        self.assertEqual(self.journal.read_bytes(),before)
        self.assertEqual(output.read_bytes(),result)


    def job_fixture(self,inputs):
        from dataclasses import replace
        from granada_engine import owned_job_review as j, windows_job as win
        root=win.Sample(101,1000,False,True,win.KILL_ON_CLOSE,1,1,0,0,(101,))
        end=replace(root,root_signaled=True,active=0,root_exit_time=1200,member_pids=())
        witness=win.Witness(Mock(read=Mock(side_effect=[root,*([end]*4)])))
        target=inputs["process_reference"].with_name("owned-job-review-package.json")
        report=j.export(inputs["process_journal"],inputs["process_reference"],
                        inputs["process_reference_sha256"],inputs["process_selector"],witness,target)
        return dict(job_review=target,job_review_sha256=report["review_sha256"])

    def test_package_retains_exact_owned_job_attachment_without_authority(self):
        from test_granada_process_cohort import Reader
        from granada_engine import owned_job_review as j
        import hashlib
        f=self.fx
        self.run_watch(self.observer(exited=True))
        sha=f.candidate()
        inputs=self.process_fixture()
        job_inputs=self.job_fixture(inputs)
        output=f.private/"package-result.json"
        result=self.review(sha,self.observer(exited=True),process_reader=Reader({},{}),
                           result_output=output,**inputs,**job_inputs)
        self.assertTrue(result["historical_owned_job_attachment_checked"])
        self.assertFalse(result["provider_root_verified"])
        self.assertFalse(result["exit_confirmed"])
        doc=json.loads(output.read_bytes())
        self.assertEqual(doc["schema"],2)
        self.assertEqual(doc["commitment"]["owned_job_review"],job_inputs["job_review_sha256"])
        self.assertEqual(doc["commitment"]["owned_job_marker"],
                         hashlib.sha256(j._seal_path(job_inputs["job_review"]).read_bytes()).hexdigest())
        status=watch.inspect(f.authority,f.app.root,f.dest,f.envelope,expected_digest=f.digest,
                selector=fx.SEL,watch_path=self.journal,result_file=output,
                expected_result_digest=result["result_file_sha256"])
        self.assertEqual(status["historical_owned_job_review_sha256"],job_inputs["job_review_sha256"])
        self.assertFalse(status["current_owned_job_attachment_revalidated"])

    def test_package_job_attachment_requires_exact_reference_and_marker_before_poll(self):
        from datetime import datetime,timezone
        from test_granada_process_cohort import Reader
        from granada_engine import owned_job_review as j, process_cohort as c
        self.run_watch(self.observer(exited=True))
        sha=self.fx.candidate()
        inputs=self.process_fixture()
        job_inputs=self.job_fixture(inputs)
        obs=self.observer(exited=True)
        with self.assertRaises(ValueError):
            self.review(sha,obs,job_review=job_inputs["job_review"],**inputs)
        with self.assertRaises(ValueError):
            self.review(sha,obs,**job_inputs)
        marker=j._seal_path(job_inputs["job_review"])
        raw=marker.read_bytes()
        marker.unlink()
        with self.assertRaises((ValueError,OSError)):
            self.review(sha,obs,process_reader=Reader({},{}),**inputs,**job_inputs)
        marker.write_bytes(raw)
        c.sample(inputs["process_selector"],inputs["process_journal"],hostname=LAB,
                 reader=Reader({},{}),now=datetime.now(timezone.utc))
        with self.assertRaisesRegex(ValueError,"exact current cohort reference"):
            self.review(sha,obs,process_reader=Reader({},{}),**inputs,**job_inputs)
        obs.assert_not_called()

    def test_job_marker_change_during_native_bookend_prevents_result_publication(self):
        from test_granada_process_cohort import Reader
        from granada_engine import owned_job_review as j
        self.run_watch(self.observer(exited=True))
        sha=self.fx.candidate()
        inputs=self.process_fixture()
        job_inputs=self.job_fixture(inputs)
        output=self.fx.private/"package-result.json"
        marker=j._seal_path(job_inputs["job_review"])
        raw=marker.read_bytes()
        observer=self.observer(exited=True)
        def change(*args,**kwargs):
            out=observer(*args,**kwargs)
            marker.write_bytes(raw+b" ")
            return out
        with self.assertRaisesRegex(ValueError,"attachment changed"):
            self.review(sha,change,process_reader=Reader({},{}),result_output=output,**inputs,**job_inputs)
        self.assertFalse(output.exists())
        self.assertEqual(marker.read_bytes(),raw+b" ")
