"""Durable watch: repeated samples, restart and identity quarantine."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from granada_engine import orca_request_watch as watch, orca_request_receipt as native
from granada_engine.util import iso
from granada_engine.supervisor import LAB
import test_granada_orca_request_receipt as fx


def obs(state="completed",live="live",dispatch=fx.DISPATCH):
    bound = state in ("completed","pending_accepted")
    return ({"request_state":state,"direct_liveness":live if bound else "unverifiable",
             "fleet_liveness":live if bound else "unverifiable",
             "schema":1,"mode":"development_request_correlation","source_contract":native.orca.SOURCE_COMMIT,
             "observed_at":iso(),"status":"correlated_observation" if bound else "review_required",
             "findings":[] if bound else ["fixture_pending"],
             "observations":["status","request","fleet","worker","native_task","request_end","status_end"],
             "native_task_spec_observed":bound,"authenticity_verified":False,
             "contract_binding_verified":False,"claim_mutation_allowed":False,"production_hold":True,
             "request_binding_observed":bound,"dispatch_allowed":False,
             "retry_allowed":False,"exit_confirmed":False},dispatch if bound else None)


class WatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"watch.json"

    def run_watch(self, observer, ticks=3, **kwargs):
        return watch.watch(fx.SEL,self.path,ticks=ticks,interval=15,
                           observer=observer,sleep=Mock(),hostname=LAB,**kwargs)

    def test_continues_after_pending_and_timeout_then_restart(self):
        worker = Mock(side_effect=[obs("pending"),OSError("private"),obs()])
        first = self.run_watch(worker)
        self.assertEqual(first["ticks_this_run"],3)
        second = self.run_watch(Mock(return_value=obs()),ticks=2)
        self.assertEqual(second["total_ticks"],5)
        self.assertFalse(second["dispatch_allowed"])
        self.assertNotIn(fx.DISPATCH,self.path.read_text())
        self.assertNotIn(fx.SEL["request_id"],self.path.read_text())

    def test_exit_stops_observation_budget_without_authorizing_release(self):
        worker = Mock(side_effect=[obs(),obs(live="exit_reported_not_authorized")])
        out = self.run_watch(worker,ticks=10)
        self.assertEqual(out["ticks_this_run"],2)
        self.assertEqual(out["last"]["status"],"exit_review_required")
        self.assertFalse(out["exit_confirmed"])

    def test_pending_accepted_exit_waits_for_completion_across_restart(self):
        from granada_engine import coordination_status
        first=self.run_watch(Mock(return_value=obs("pending_accepted","exit_reported_not_authorized")),ticks=1)
        self.assertTrue(first["exit_observed_awaiting_request_completion"])
        self.assertFalse(first["exit_review_required"])
        prior=json.loads(self.path.read_bytes())
        self.assertEqual(prior["pending_exit_tick"],1)
        self.assertEqual(coordination_status.request_watch(prior)["state"],
                         "watch_exit_awaiting_request_completion")
        final=self.run_watch(Mock(side_effect=[obs("unverifiable"),
            obs("pending_accepted","exit_reported_not_authorized"),
            obs("completed","exit_reported_not_authorized")]),ticks=3)
        self.assertEqual(final["ticks_this_run"],3)
        self.assertTrue(final["exit_review_required"])
        self.assertFalse(final["exit_confirmed"])
        saved=json.loads(self.path.read_bytes())
        self.assertEqual(saved["pending_exit_tick"],1)
        self.assertTrue(saved["completed_seen"])
        self.assertEqual(saved["dispatch_digest"],prior["dispatch_digest"])
        observer=Mock()
        self.assertEqual(self.run_watch(observer,ticks=2)["ticks_this_run"],0)
        observer.assert_not_called()

    def test_pending_exit_cannot_return_to_live_after_history_truncation(self):
        from granada_engine import runtime_journals
        self.run_watch(Mock(return_value=obs("pending_accepted","exit_reported_not_authorized")),ticks=1)
        old=json.loads(self.path.read_bytes())
        self.run_watch(Mock(return_value=obs("unverifiable")),ticks=watch.MAX_HISTORY)
        current=json.loads(self.path.read_bytes())
        self.assertEqual(current["pending_exit_tick"],1)
        watch.validate(current)
        runtime_journals._watch_progress(old,current)
        out=self.run_watch(Mock(return_value=obs("completed","live")),ticks=1)
        self.assertTrue(out["identity_quarantined"])
        saved=json.loads(self.path.read_bytes())
        self.assertFalse(saved["exit_seen"])
        self.assertEqual(saved["pending_exit_tick"],1)
        runtime_journals._watch_progress(current,saved)
        forged={**saved,"pending_exit_tick":2}
        with self.assertRaises(ValueError):
            runtime_journals._watch_progress(current,forged)

    def test_pending_acceptance_survives_restart_then_completed(self):
        self.run_watch(Mock(return_value=obs("pending_accepted")),ticks=1)
        result=self.run_watch(Mock(return_value=obs()),ticks=1)
        self.assertFalse(result["identity_quarantined"])
        self.assertTrue(json.loads(self.path.read_text())["completed_seen"])
        result=self.run_watch(Mock(return_value=obs("pending_accepted")),ticks=1)
        self.assertTrue(result["identity_quarantined"])

    def test_changed_dispatch_quarantines_and_restart_never_polls(self):
        self.run_watch(Mock(return_value=obs()),ticks=1)
        out = self.run_watch(Mock(return_value=obs(dispatch="different")),ticks=3)
        self.assertTrue(out["identity_quarantined"])
        worker = Mock()
        self.assertEqual(self.run_watch(worker)["ticks_this_run"],0)
        worker.assert_not_called()

    def test_failed_closing_status_cannot_quarantine_retained_request_as_absent(self):
        import subprocess
        from types import SimpleNamespace
        self.run_watch(Mock(return_value=obs()),ticks=1)
        before=json.loads(self.path.read_bytes())
        status=fx.fixture()[0]
        absent=fx.env({"requestId":fx.SEL["request_id"],"state":"absent"})
        runner=Mock(side_effect=[SimpleNamespace(returncode=0,stdout=json.dumps(status)),
            SimpleNamespace(returncode=0,stdout=json.dumps(absent)),
            subprocess.TimeoutExpired("private",20)])
        def observe(selector):
            return native.observe(selector,runner=runner,hostname=LAB,_private=True)
        n=[0]
        def poll(selector):
            n[0]+=1
            return observe(selector) if n[0]==1 else obs()
        result=self.run_watch(poll,ticks=2)
        doc=json.loads(self.path.read_bytes())
        self.assertFalse(result["identity_quarantined"])
        self.assertEqual(result["ticks_this_run"],2)
        self.assertEqual(doc["history"][-2]["state"],"unverifiable")
        self.assertEqual(doc["dispatch_digest"],before["dispatch_digest"])

    def test_absent_after_completed_preserves_identity(self):
        self.run_watch(Mock(return_value=obs()),ticks=1)
        prior = json.loads(self.path.read_text())["dispatch_digest"]
        out = self.run_watch(Mock(return_value=obs("absent")),ticks=3)
        self.assertTrue(out["identity_quarantined"])
        self.assertEqual(json.loads(self.path.read_text())["dispatch_digest"],prior)

    def test_aliased_watch_is_held_before_observation(self):
        self.run_watch(Mock(return_value=obs()), ticks=1)
        alias = self.path.with_name("alias.json")
        os.link(self.path, alias)
        before = self.path.read_bytes()
        observer = Mock()
        with self.assertRaises(ValueError):
            self.run_watch(observer, ticks=1)
        observer.assert_not_called()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(alias.read_bytes(), before)

    def test_watch_never_overwrites_changed_journal_during_observation(self):
        self.run_watch(Mock(return_value=obs()), ticks=1)
        before = self.path.read_bytes()
        changed = before + b" "
        def observer(_selector):
            self.path.write_bytes(changed)
            return obs()
        with self.assertRaisesRegex(ValueError, "preimage changed"):
            self.run_watch(observer, ticks=1)
        self.assertEqual(self.path.read_bytes(), changed)

    def test_watch_first_sample_never_overwrites_competing_creation(self):
        def observer(_selector):
            self.path.write_bytes(b"foreign journal")
            return obs()
        with self.assertRaisesRegex(ValueError, "preimage changed"):
            self.run_watch(observer, ticks=1)
        self.assertEqual(self.path.read_bytes(), b"foreign journal")

    def test_watch_checks_preimage_before_next_poll(self):
        observer = Mock(return_value=obs())
        def sleep(_interval):
            self.path.write_bytes(b"competing update")
        with self.assertRaises(ValueError):
            watch.watch(fx.SEL, self.path, ticks=2, interval=15, observer=observer, sleep=sleep, hostname=LAB)
        observer.assert_called_once()
        self.assertEqual(self.path.read_bytes(), b"competing update")


    def test_native_capture_predating_watch_cannot_advance_durable_history(self):
        self.run_watch(Mock(return_value=obs()),ticks=1)
        before=self.path.read_bytes()
        report,dispatch=obs(live="exit_reported_not_authorized")
        report["capture_started_at"]="2026-01-01T00:00:00+00:00"
        report["observed_at"]="2026-01-01T00:00:01+00:00"
        with self.assertRaisesRegex(ValueError,"outside watch observation window"):
            self.run_watch(Mock(return_value=(report,dispatch)),ticks=1)
        self.assertEqual(self.path.read_bytes(),before)

    def test_equal_byte_replacement_during_observation_cannot_advance_watch(self):
        self.run_watch(Mock(return_value=obs()), ticks=1)
        raw = self.path.read_bytes()
        def replace(_selector):
            other = self.path.with_suffix(".replacement")
            other.write_bytes(raw)
            other.replace(self.path)
            return obs()
        with self.assertRaisesRegex(ValueError, "preimage changed"):
            self.run_watch(replace, ticks=1)
        self.assertEqual(self.path.read_bytes(), raw)

    def test_equal_byte_replacement_after_final_sample_withholds_projection(self):
        original = watch.save_json
        retained = []
        def replace(path, doc, **kwargs):
            published = original(path, doc, **kwargs)
            raw = path.read_bytes()
            other = path.with_suffix(".replacement")
            other.write_bytes(raw)
            other.replace(path)
            retained.append(raw)
            return published
        with patch.object(watch, "save_json", side_effect=replace):
            with self.assertRaisesRegex(ValueError, "preimage changed before return"):
                self.run_watch(Mock(return_value=obs()), ticks=1)
        self.assertEqual(self.path.read_bytes(), retained[0])

    def test_last_tick_replacement_never_returns_stale_projection(self):
        original=watch.save_json
        retained=[]
        def write(path,doc,**kwargs):
            published=original(path,doc,**kwargs)
            raw=path.read_bytes()+b" "
            path.write_bytes(raw)
            retained.append(raw)
            return published
        with patch.object(watch,"save_json",side_effect=write):
            with self.assertRaisesRegex(ValueError,"preimage changed before return"):
                self.run_watch(Mock(return_value=obs()),ticks=1)
        self.assertEqual(self.path.read_bytes(),retained[0])

    def test_changed_selector_and_corrupt_journal_preserve_bytes(self):
        self.run_watch(Mock(return_value=obs()),ticks=1)
        old = self.path.read_bytes()
        with self.assertRaises(ValueError):
            watch.watch({**fx.SEL,"task_id":"changed"},self.path,hostname=LAB)
        self.assertEqual(self.path.read_bytes(),old)
        doc = json.loads(old)
        doc["ticks"] = 8
        self.path.write_text(json.dumps(doc))
        old = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.run_watch(Mock())
        self.assertEqual(self.path.read_bytes(),old)

    def test_interrupt_preserves_prior_tick_and_releases_lock(self):
        worker = Mock(side_effect=[obs(),KeyboardInterrupt()])
        with self.assertRaises(KeyboardInterrupt):
            self.run_watch(worker)
        self.assertEqual(self.run_watch(Mock(return_value=obs()),ticks=1)["total_ticks"],2)

    def test_exit_review_persists_across_restart(self):
        self.run_watch(Mock(return_value=obs(live="exit_reported_not_authorized")),ticks=1)
        worker=Mock(return_value=obs())
        out=self.run_watch(worker)
        worker.assert_not_called()
        self.assertEqual(out["ticks_this_run"],0)
        self.assertTrue(out["exit_review_required"])
        self.assertFalse(out["exit_confirmed"])

    def test_legacy_exit_history_migrates_to_hold(self):
        self.run_watch(Mock(return_value=obs(live="exit_reported_not_authorized")),ticks=1)
        doc=json.loads(self.path.read_text())
        del doc["exit_seen"]
        self.path.write_text(json.dumps(doc))
        worker=Mock()
        out=self.run_watch(worker)
        worker.assert_not_called()
        self.assertTrue(out["exit_review_required"])

    def test_duplicate_json_and_terminal_contradiction_preserved(self):
        self.run_watch(Mock(return_value=obs()),ticks=1)
        good=json.loads(self.path.read_bytes())
        for raw in (b'{"schema":1,"schema":1}',json.dumps({**good,"quarantined":True}).encode(),
                    json.dumps({**good,"exit_seen":True}).encode()):
            self.path.write_bytes(raw)
            observer=Mock()
            with self.assertRaises(ValueError):
                self.run_watch(observer,ticks=1)
            observer.assert_not_called()
            self.assertEqual(self.path.read_bytes(),raw)

    def test_clock_rollback_holds_before_native_observation(self):
        with patch.object(watch,"iso",return_value="2026-12-08T20:00:00+00:00"):
            self.run_watch(Mock(return_value=obs()),ticks=1)
        before=self.path.read_bytes()
        observer=Mock()
        with patch.object(watch,"iso",return_value="2026-12-08T19:59:59+00:00"):
            with self.assertRaises(ValueError):
                self.run_watch(observer,ticks=1)
        observer.assert_not_called()
        self.assertEqual(self.path.read_bytes(),before)

    def test_malformed_history_tick_and_timestamp_rejected(self):
        self.run_watch(Mock(return_value=obs()),ticks=1)
        good=json.loads(self.path.read_bytes())
        for field,value in (("tick",True),("at","2026-12-08T20:00:00"),("binding",False)):
            doc=json.loads(json.dumps(good))
            doc["history"][0][field]=value
            self.path.write_text(json.dumps(doc),encoding="utf-8")
            before=self.path.read_bytes()
            observer=Mock()
            with self.assertRaises(ValueError):
                self.run_watch(observer,ticks=1)
            observer.assert_not_called()
            self.assertEqual(self.path.read_bytes(),before)

    def test_forged_completion_marker_rejected_before_poll(self):
        self.run_watch(Mock(return_value=obs("pending_accepted")),ticks=1)
        doc=json.loads(self.path.read_bytes())
        doc["completed_seen"]=True
        self.path.write_text(json.dumps(doc),encoding="utf-8")
        before=self.path.read_bytes()
        observer=Mock()
        with self.assertRaises(ValueError):
            self.run_watch(observer,ticks=1)
        observer.assert_not_called()
        self.assertEqual(self.path.read_bytes(),before)

    def test_reader_rejects_unquarantined_request_regressions_before_poll(self):
        self.run_watch(Mock(return_value=obs()),ticks=2)
        original=json.loads(self.path.read_bytes())
        for changed in (
                {"state":"pending_accepted"},
                {"state":"absent","binding":False,"liveness":"unverifiable","status":"review_required"},
                {"state":"pending","binding":False,"liveness":"unverifiable","status":"review_required"}):
            with self.subTest(changed=changed):
                doc=json.loads(json.dumps(original))
                doc["history"][-1].update(changed)
                self.path.write_text(json.dumps(doc),encoding="utf-8")
                before=self.path.read_bytes()
                observer=Mock()
                with self.assertRaisesRegex(ValueError,"regressed without quarantine"):
                    self.run_watch(observer,ticks=1)
                observer.assert_not_called()
                self.assertEqual(self.path.read_bytes(),before)

    def test_truncated_completion_cannot_be_followed_by_correlated_pending(self):
        self.run_watch(Mock(return_value=obs()),ticks=watch.MAX_HISTORY+1)
        doc=json.loads(self.path.read_bytes())
        self.assertTrue(doc["completed_seen"])
        for row in doc["history"]:
            row["state"]="pending_accepted"
        self.path.write_text(json.dumps(doc),encoding="utf-8")
        before=self.path.read_bytes()
        observer=Mock()
        with self.assertRaisesRegex(ValueError,"regressed after retained completion"):
            self.run_watch(observer,ticks=1)
        observer.assert_not_called()
        self.assertEqual(self.path.read_bytes(),before)

    def test_full_history_cannot_invent_dispatch_anchor(self):
        self.run_watch(Mock(return_value=obs("pending")), ticks=1)
        doc=json.loads(self.path.read_bytes())
        doc["dispatch_digest"]="a"*64
        self.path.write_text(json.dumps(doc),encoding="utf-8")
        before=self.path.read_bytes()
        observer=Mock()
        with self.assertRaisesRegex(ValueError,"anchor lacks establishing observation"):
            self.run_watch(observer,ticks=1)
        observer.assert_not_called()
        self.assertEqual(self.path.read_bytes(),before)

    def test_truncated_accepted_anchor_refuses_unbound_request_regression(self):
        self.run_watch(Mock(return_value=obs("pending_accepted")),ticks=1)
        self.run_watch(Mock(return_value=obs("unverifiable")),ticks=watch.MAX_HISTORY)
        doc=json.loads(self.path.read_bytes())
        self.assertFalse(doc["completed_seen"])
        self.assertTrue(doc["dispatch_digest"])
        self.assertFalse(any(row["binding"] for row in doc["history"]))
        for state in ("absent","pending"):
            with self.subTest(state=state):
                changed=json.loads(json.dumps(doc))
                changed["history"][-1]["state"]=state
                self.path.write_text(json.dumps(changed),encoding="utf-8")
                before=self.path.read_bytes()
                observer=Mock()
                with self.assertRaisesRegex(ValueError,"lost bound request"):
                    self.run_watch(observer,ticks=1)
                observer.assert_not_called()
                self.assertEqual(self.path.read_bytes(),before)
        self.path.write_text(json.dumps(doc),encoding="utf-8")
        result=self.run_watch(Mock(return_value=obs("absent")),ticks=1)
        self.assertTrue(result["identity_quarantined"])

    def test_unbound_diagnostic_not_persisted_as_correlated_liveness(self):
        report,_=obs("pending")
        report["direct_liveness"]="live"
        result=self.run_watch(Mock(return_value=(report,None)),ticks=1)
        self.assertEqual(result["last"]["liveness"],"unverifiable")
        self.assertFalse(result["last"]["binding"])

    def test_conflicting_completed_after_pending_is_durable_hold(self):
        self.run_watch(Mock(return_value=obs("pending_accepted")),ticks=1)
        self.run_watch(Mock(return_value=obs(dispatch="different")),ticks=1)
        observer=Mock()
        result=self.run_watch(observer,ticks=1)
        observer.assert_not_called()
        self.assertTrue(result["identity_quarantined"])


    def native_observer(self, runner, check=None):
        """Invoke the native adapter inside the poll, never replay a cached report."""
        def observe(selector):
            result=native.observe(selector,runner=runner,hostname=LAB,_private=True)
            if check is not None:
                check(result)
            return result
        return observe


    def test_cached_negative_custody_cannot_quarantine_current_watch(self):
        from test_granada_orca_custody import complete
        self.run_watch(self.native_observer(fx.run_payloads(complete()[0])),ticks=1)
        before=self.path.read_bytes()
        data,_,direct=complete()
        direct["terminalResource"]["ownerDispatchId"]="other"
        report,identity=native.observe(fx.SEL,runner=fx.run_payloads(data),hostname=LAB,_private=True)
        self.assertEqual(report["custody"]["status"],"contradictory")
        with patch.object(watch,"iso",return_value="2099-01-01T00:00:00+00:00"):
            with self.assertRaisesRegex(ValueError,"outside watch observation window"):
                self.run_watch(Mock(return_value=(report,identity)),ticks=1)
        self.assertEqual(self.path.read_bytes(),before)

    def test_current_native_receipt_malformed_bookends_cannot_advance(self):
        def observe(selector):
            report,identity=native.observe(selector,runner=fx.run_payloads(fx.fixture()),
                                           hostname=LAB,_private=True)
            self.assertTrue(report["request_binding_observed"])
            report["observations"].remove("status_end")
            return report,identity
        with self.assertRaisesRegex(ValueError,"projection invalid"):
            self.run_watch(observe,ticks=1)
        self.assertFalse(self.path.exists())

    def test_native_deadline_failure_cannot_advance_watch(self):
        def observe(selector):
            report,identity=native.observe(selector,runner=fx.run_payloads(fx.fixture()),
                                           hostname=LAB,_private=True)
            report.update(request_binding_observed=False,status="review_required",
                          findings=["observation_window_exceeded"])
            return report,None
        with self.assertRaisesRegex(ValueError,"outside watch observation window"):
            self.run_watch(observe,ticks=1)
        self.assertFalse(self.path.exists())

    def test_native_custody_change_quarantines_across_restart(self):
        from test_granada_orca_custody import complete
        data, _, _ = complete()
        self.run_watch(self.native_observer(fx.run_payloads(data)),ticks=1)
        prior=json.loads(self.path.read_text())["custody_digest"]
        data,_,direct=complete()
        generation="ffffffff-ffff-ffff-ffff-ffffffffffff"
        direct["terminal"]["incarnationId"]=generation
        direct["dispatch"]["processIncarnation"]="pty:private:"+generation
        out=self.run_watch(self.native_observer(fx.run_payloads(data),
            lambda result:self.assertTrue(result[0]["request_binding_observed"])),ticks=1)
        self.assertTrue(out["identity_quarantined"])
        self.assertEqual(json.loads(self.path.read_text())["custody_digest"],prior)
        observer=Mock()
        self.run_watch(observer,ticks=1)
        observer.assert_not_called()

    def test_custody_missing_after_anchor_holds_and_preserves_digest(self):
        from test_granada_orca_custody import complete
        data,_,_=complete()
        self.run_watch(self.native_observer(fx.run_payloads(data)),ticks=1)
        prior=json.loads(self.path.read_text())["custody_digest"]
        out=self.run_watch(Mock(return_value=obs()),ticks=1)
        self.assertTrue(out["identity_quarantined"])
        self.assertEqual(json.loads(self.path.read_text())["custody_digest"],prior)

    def test_fleet_conflict_is_durable_quarantine_not_transient_timeout(self):
        from test_granada_orca_custody import complete
        import copy
        data,fleet,_=complete()
        self.run_watch(self.native_observer(fx.run_payloads(data)),ticks=1)
        before=json.loads(self.path.read_text())["custody_digest"]
        data,fleet,_=complete()
        other=copy.deepcopy(fleet)
        other["dispatchId"]="other-dispatch"
        other["projection"]["dispatchId"]="other-dispatch"
        other["projection"]["resource"]["ownerDispatchId"]="other-dispatch"
        data[2]["result"]["workers"].append(other)
        data[2]["result"]["page"]["total"]=2
        def check(observation):
            self.assertEqual(observation[0]["custody"]["status"],"contradictory")
            self.assertIsNone(observation[1])
        out=self.run_watch(self.native_observer(fx.run_payloads(data),check),ticks=4)
        self.assertTrue(out["identity_quarantined"])
        self.assertEqual(out["ticks_this_run"],1)
        self.assertEqual(json.loads(self.path.read_text())["custody_digest"],before)
        worker=Mock()
        self.run_watch(worker,ticks=2)
        worker.assert_not_called()

    def test_prequery_custody_conflict_quarantines_and_preserves_anchor(self):
        from test_granada_orca_custody import complete
        data,_,_=complete()
        self.run_watch(self.native_observer(fx.run_payloads(data)),ticks=1)
        before=json.loads(self.path.read_text())["custody_digest"]
        data,fleet,_=complete()
        fleet["resource"]={"ownershipState":"released"}
        runner=fx.run_payloads([*data[:3],*data[4:]])
        def check(observation):
            self.assertEqual(observation[0]["custody"]["status"],"contradictory")
            self.assertIsNone(observation[1])
            self.assertTrue(all("worker-show" not in call.args[0] for call in runner.call_args_list))
        out=self.run_watch(self.native_observer(runner,check),ticks=3)
        self.assertTrue(out["identity_quarantined"])
        self.assertEqual(out["ticks_this_run"],1)
        self.assertEqual(json.loads(self.path.read_text())["custody_digest"],before)
        fresh=Mock()
        self.run_watch(fresh,ticks=1)
        fresh.assert_not_called()

    def test_explicit_custody_conflict_quarantines_without_known_dispatch(self):
        from test_granada_orca_custody import complete
        data,_,direct=complete()
        direct["terminalResource"]["ownerDispatchId"]="other"
        out=self.run_watch(self.native_observer(fx.run_payloads(data)),ticks=3)
        self.assertTrue(out["identity_quarantined"])
        self.assertEqual(out["ticks_this_run"],1)
        self.assertIsNone(json.loads(self.path.read_text())["dispatch_digest"])



    def test_result_appearing_during_canonical_watch_preserves_preimage(self):
        self.path=self.path.with_name("request-watch.json")
        self.run_watch(Mock(return_value=obs()),ticks=1)
        before=self.path.read_bytes()
        result=self.path.with_name("package-result.json")
        def conflicting_observation(_selector):
            result.write_bytes(b'{"interrupted":true}')
            return obs()
        with self.assertRaisesRegex(ValueError,"retained package result/watch pair"):
            self.run_watch(Mock(side_effect=conflicting_observation),ticks=1)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(result.read_bytes(),b'{"interrupted":true}')
