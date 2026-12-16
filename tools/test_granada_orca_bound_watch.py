"""Bound request watch: native specification, claim bookends and durable holds."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from granada_engine import orca_bound_watch as bound,orca_request_watch as journal
from granada_engine import source_contract as scope
from granada_engine.supervisor import LAB
import test_granada_orca_request_receipt as fx
import test_granada_orca_request_watch as watchfx


class BoundWatchTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"watch.json"
        self.authority=Mock()
        self.contract=scope.PackageContract("photo","michels-lab/FoamLens","a"*40,
                     (scope.Change("helper.py","add","python"),),"private review")
        self.claim={"task_id":"photo","repository":self.contract.repository,
                    "owner":"granada-lab-fixture","branch":"granada/review",
                    "claim_commit":"b"*40,"granada_contract":self.contract.claim_metadata()}

    def sample(self,state="completed",spec=True):
        report,dispatch=watchfx.obs(state)
        report["native_task_spec_observed"]=spec
        return report,dispatch

    def run_bound(self,observer,auth=None,ticks=2,claim=None):
        with patch.object(bound.binding,"_authority_check",
                          return_value="c"*40,side_effect=auth):
            return bound.watch(self.authority,self.contract,claim or self.claim,
                         fx.SEL,self.path,ticks=ticks,interval=15,hostname=LAB,
                         observer=observer,sleep=Mock())

    def test_exact_spec_every_tick_and_private_scope(self):
        # A fresh native projection is captured inside each observation window.
        # Reusing a precomputed timestamp crosses a second boundary on slow CI.
        obs=Mock(side_effect=lambda *args,**kwargs:self.sample())
        out=self.run_bound(obs)
        self.assertEqual(out["ticks_this_run"],2)
        self.assertTrue(out["contract_authority_required_each_tick"])
        self.assertFalse(out["dispatch_allowed"])
        for call in obs.call_args_list:
            self.assertEqual(call.kwargs["expected_spec"],
                             bound.binding.task_spec(self.contract,self.claim))
        self.assertNotIn(self.contract.brief,self.path.read_text())
        self.assertNotIn(fx.DISPATCH,self.path.read_text())

    def test_authority_changed_during_observation_persists_hold(self):
        out=self.run_bound(Mock(side_effect=lambda *args,**kwargs:self.sample()),auth=["c"*40,"d"*40])
        self.assertTrue(out["identity_quarantined"])
        self.assertEqual(out["last"]["status"],"authority_review_required")
        obs=Mock()
        self.assertEqual(self.run_bound(obs)["ticks_this_run"],0)
        obs.assert_not_called()

    def test_missing_native_spec_never_counts_as_bound(self):
        out=self.run_bound(Mock(side_effect=lambda *args,**kwargs:self.sample(spec=False)))
        self.assertTrue(out["identity_quarantined"])
        self.assertFalse(out["last"]["binding"])

    def test_stale_partial_or_contradictory_projection_quarantines(self):
        for i,change in enumerate(({"observed_at":"2026-01-01T00:00:00+00:00"},
                                   {"source_contract":"a"*40},{"observations":["status"]},
                                   {"fleet_liveness":"unverifiable"},{"claim_mutation_allowed":True})):
            self.path=self.path.with_name(f"watch-{i}.json")
            report,dispatch=self.sample()
            out=self.run_bound(Mock(return_value=({**report,**change},dispatch)))
            self.assertTrue(out["identity_quarantined"])
            self.assertFalse(out["last"]["binding"])
            observer=Mock()
            self.assertEqual(self.run_bound(observer)["ticks_this_run"],0)
            observer.assert_not_called()

    def test_generic_watch_cannot_reuse_bound_journal(self):
        self.run_bound(Mock(side_effect=lambda *args,**kwargs:self.sample()),ticks=1)
        before=self.path.read_bytes()
        obs=Mock()
        with self.assertRaises(ValueError):
            journal.watch(fx.SEL,self.path,ticks=1,interval=15,hostname=LAB,observer=obs)
        obs.assert_not_called()
        self.assertEqual(before,self.path.read_bytes())

    def test_changed_claim_cannot_reuse_journal(self):
        self.run_bound(Mock(side_effect=lambda *args,**kwargs:self.sample()),ticks=1)
        obs=Mock()
        with self.assertRaises(ValueError):
            self.run_bound(obs,claim={**self.claim,"claim_commit":"e"*40})
        obs.assert_not_called()

    def test_pending_without_spec_then_correlated(self):
        states=iter((("pending",False),("completed",True)))
        out=self.run_bound(Mock(side_effect=lambda *args,**kwargs:self.sample(*next(states))))
        self.assertFalse(out["identity_quarantined"])
        self.assertEqual(out["total_ticks"],2)
        self.assertTrue(out["last"]["binding"])


    def test_previous_tick_projection_reuse_is_rejected_across_second_boundary(self):
        from datetime import datetime, timedelta, timezone
        base=datetime(2026,12,9,12,0,0,tzinfo=timezone.utc)
        report,dispatch=self.sample()
        report["observed_at"]=base.isoformat()
        # The same report is inside the first bookend, but stale on the next.
        with patch.object(bound,"datetime") as clock:
            clock.now.side_effect=[base,base+timedelta(milliseconds=200),
                                   base+timedelta(seconds=1),base+timedelta(seconds=1,milliseconds=200)]
            obs=Mock(return_value=(report,dispatch))
            result=self.run_bound(obs)
        self.assertEqual(obs.call_count,2)
        self.assertEqual(result["ticks_this_run"],2)
        self.assertTrue(result["identity_quarantined"])
        self.assertEqual(result["last"]["status"],"authority_review_required")
