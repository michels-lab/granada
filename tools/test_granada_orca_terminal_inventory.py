"""Public terminal/worker identity correlation, never process-tree proof."""
import copy
import json
import unittest
from unittest.mock import Mock,patch
from granada_engine import orca_terminal_inventory as inventory
from granada_engine import orca_observe as orca, observation_scope
import test_granada_orca_observe as ofx

RUNTIME="private-runtime"
TERMINAL={"executionHostId":"local","handle":"private-handle","ptyId":"private-pty",
          "incarnationId":"private-incarnation","worktreeId":"private-worktree",
          "verdict":"live","connected":True,"writable":True}
WORKER={"dispatchId":"private-dispatch","agentTerminalHandle":"private-handle",
        "projection":{"host":{"kind":"local","id":"local"},
                      "workspace":{"id":"private-worktree"},"liveness":{"verdict":"live"}},
        "resource":{"worktreeId":"private-worktree"}}


def receipts(trows=None,wrows=None):
    trows=copy.deepcopy([TERMINAL] if trows is None else trows)
    wrows=copy.deepcopy([WORKER] if wrows is None else wrows)
    def env(result):
        return {"ok":True,"_meta":{"runtimeId":RUNTIME},"result":result}
    return (env({"terminals":trows,"totalCount":len(trows),"truncated":False,
                 "hostScope":{"hostIds":["local"],"omittedHostIds":[]}}),
            env({"workers":wrows,"scope":{"source":"all"},"page":{"hasMore":False,
                "nextCursor":None,"total":len(wrows)}}))


class InventoryTests(unittest.TestCase):
    def test_unique_public_match_never_grants_root_or_exit(self):
        t,w=receipts()
        out=inventory.correlate(t,w,RUNTIME,stable=True)
        self.assertEqual(out["workers"]["tracked_unique_local_pty"],1)
        self.assertEqual(out["terminals"]["tracked_local_terminal"],1)
        self.assertEqual(out["findings"],[])
        self.assertTrue(all(out[k] is False for k in inventory.NEGATIVE))
        self.assertNotIn("private-",json.dumps(out))
        self.assertEqual(inventory.review(out,terminal_count=1,worker_count=1,source_stable=True),out)

    def test_unassociated_terminal_and_missing_worker_are_not_idle(self):
        extra=dict(TERMINAL,handle="manual-handle",ptyId="manual-pty")
        t,w=receipts([extra],[WORKER])
        out=inventory.correlate(t,w,RUNTIME,stable=True)
        self.assertEqual(out["workers"]["unmatched_worker"],1)
        self.assertEqual(out["terminals"]["unassociated_local_terminal"],1)
        self.assertIn("unassociated_local_terminal_preserve",out["findings"])
        self.assertFalse(out["scope_complete"])

    def test_duplicate_handle_dispatch_incarnation_and_worktree_hold(self):
        for trows,wrows in (
            ([TERMINAL,dict(TERMINAL,ptyId="other")],[WORKER]),
            ([TERMINAL,dict(TERMINAL,handle="other")],[WORKER]),
            ([TERMINAL],[WORKER,dict(WORKER,dispatchId="other")]),
            ([dict(TERMINAL,worktreeId="other")],[WORKER]),
            ([dict(TERMINAL,incarnationId=None)],[WORKER])):
            t,w=receipts(trows,wrows)
            out=inventory.correlate(t,w,RUNTIME,stable=True)
            self.assertEqual(out["workers"]["tracked_unique_local_pty"],0)
            self.assertIn("cross_census_identity_ambiguous",out["findings"])

    def test_remote_and_partial_scope_preserve(self):
        t,w=receipts([dict(TERMINAL,executionHostId="remote")],
                     [dict(WORKER,server={"name":"private-peer"})])
        t["result"]["truncated"]=True
        out=inventory.correlate(t,w,RUNTIME,stable=True)
        self.assertEqual(out["workers"]["remote_or_unverifiable_worker"],1)
        self.assertEqual(out["terminals"]["remote_or_unverifiable_terminal"],1)
        self.assertIn("cross_census_scope_partial",out["findings"])
        self.assertNotIn("private-peer",json.dumps(out))

    def test_source_shaped_custody_identity_matches_and_survives_review(self):
        worker=copy.deepcopy(WORKER)
        worker.update(runId="private-run",taskId="private-task")
        worker["projection"].update(dispatchId=worker["dispatchId"],runId=worker["runId"],
                                    taskId=worker["taskId"],resource={"state":"owned"})
        worker["resource"].update(ownerDispatchId=worker["dispatchId"],
            terminalHandle=worker["agentTerminalHandle"],ownershipState="owned",releaseState="not_requested")
        t,w=receipts([TERMINAL],[worker])
        out=inventory.correlate(t,w,RUNTIME,stable=True)
        self.assertEqual(out["workers"]["tracked_unique_local_pty"],1)
        evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
        self.assertEqual(evidence["schema"],2)
        self.assertNotIn("private-",json.dumps(evidence))
        self.assertEqual(inventory.recompute(evidence,terminal_count=1,worker_count=1,
            source_stable=True,partial=False),out)

    def test_contradictory_custody_is_never_hidden_by_matching_pty(self):
        for field,key,value in (
            ("projection","dispatchId","other-dispatch"),
            ("projection","runId","other-run"),
            ("projection","taskId",None),
            ("resource","ownerDispatchId","other-dispatch"),
            ("resource","terminalHandle","other-handle"),
            ("resource","ownershipState","user_owned"),
            ("resource","releaseState","releasing"),
            ("projection","resource",{"state":"released"}),
            ("projection","resource",[])):
            worker=copy.deepcopy(WORKER)
            worker[field][key]=value
            t,w=receipts([TERMINAL],[worker])
            out=inventory.correlate(t,w,RUNTIME,stable=True)
            self.assertEqual(out["workers"]["tracked_unique_local_pty"],0,(field,key,value))
            self.assertEqual(out["workers"]["ambiguous_worker"],1)
            self.assertIn("cross_census_identity_ambiguous",out["findings"])
            evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
            self.assertEqual(inventory.recompute(evidence,terminal_count=1,worker_count=1,
                source_stable=True,partial=False),out)

    def test_malformed_durable_resource_and_handoff_are_preserved(self):
        for changed in (dict(WORKER,resource=[]),dict(WORKER,resource="private-value"),
                        dict(WORKER,handedOnTo="private-next")):
            t,w=receipts([TERMINAL],[changed])
            out=inventory.correlate(t,w,RUNTIME,stable=True)
            self.assertEqual(out["workers"]["tracked_unique_local_pty"],0)
            evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
            self.assertNotIn("private-",json.dumps(evidence))
            self.assertEqual(inventory.recompute(evidence,terminal_count=1,worker_count=1,
                source_stable=True,partial=False),out)

    def test_legacy_schema_and_forged_identity_projection_require_review(self):
        t,w=receipts()
        evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
        def recompute(doc):
            return inventory.recompute(doc,terminal_count=1,worker_count=1,source_stable=True,partial=False)
        legacy=copy.deepcopy(evidence)
        legacy["schema"]=1
        self.assertIsNone(recompute(legacy))
        for field,value in (("resource_owner","private-id"),("resource_state",True),
                            ("projection_dispatch",[]),("resource_shape_valid",1)):
            malformed=copy.deepcopy(evidence)
            malformed["workers"][0][field]=value
            self.assertIsNone(recompute(malformed))

    def test_runtime_restart_or_wrong_receipt_is_unavailable(self):
        t,w=receipts()
        for runtime,stable in ((RUNTIME,False),("different",True)):
            out=inventory.correlate(t,w,runtime,stable=stable)
            self.assertFalse(out["observed"])
            self.assertEqual(sum(out["workers"].values()),0)
            self.assertIn("cross_census_unavailable_or_runtime_changed",out["findings"])

    def test_saved_counts_and_flags_are_independently_validated(self):
        t,w=receipts()
        report=inventory.correlate(t,w,RUNTIME,stable=True)
        for change in ("counts","permission","reason","clock"):
            out=copy.deepcopy(report)
            stable=True
            if change=="counts":
                out["workers"]["tracked_unique_local_pty"]=2
            elif change=="permission":
                out["provider_root_verified"]=True
            elif change=="reason":
                out["findings"]=["private-secret"]
            else:
                stable=False
            reviewed=inventory.review(out,terminal_count=1,worker_count=1,source_stable=stable)
            self.assertEqual(reviewed["findings"],["cross_census_summary_invalid"])
            self.assertNotIn("private-secret",json.dumps(reviewed))

    def test_projected_census_recomputes_exact_buckets_without_raw_identifiers(self):
        for ts, ws in (([TERMINAL], [WORKER]),
                       ([dict(TERMINAL, executionHostId="remote")], [WORKER]),
                       ([dict(TERMINAL, handle="other")], [WORKER]),
                       ([TERMINAL], [dict(WORKER, resource={"worktreeId": ""})]),
                       ([TERMINAL, dict(TERMINAL, handle="other")], [WORKER]),
                       ([], [])):
            t,w=receipts(ts,ws)
            for partial in (False,True):
                t["result"]["truncated"]=partial
                evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
                self.assertNotIn("private-",json.dumps(evidence))
                self.assertEqual(inventory.recompute(evidence,terminal_count=len(ts),
                    worker_count=len(ws),source_stable=True,partial=partial),
                    inventory.correlate(t,w,RUNTIME,stable=True))

    def test_projection_missing_or_invalid_cannot_recompute(self):
        t,w=receipts()
        evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
        def review(value, **kw):
            options=dict(terminal_count=1,worker_count=1,source_stable=True,partial=False)
            options.update(kw)
            return inventory.recompute(value,**options)
        self.assertIsNone(review(None))
        self.assertIsNone(review(evidence,worker_count=2))
        self.assertIsNone(review(evidence,source_stable=False))
        self.assertIsNone(review(evidence,partial=True))
        malformed=copy.deepcopy(evidence)
        malformed["workers"][0]["workspace"]="private-fake"
        self.assertIsNone(review(malformed))

    def test_live_readonly_collector_wires_exact_source_bookends(self):
        t,w=receipts()
        status=ofx.ready_status(runtime=RUNTIME)
        def invoke(args,**kwargs):
            if args[1:3]==["terminal","list"]:
                return ofx.output(t)
            if args[1:3]==["orchestration","worker-list"]:
                return ofx.output(w)
            return ofx.output(status)
        with patch.object(orca,"resolve_command",side_effect=lambda a:a):
            result=orca.inspect(hostname="not-lab",scope=observation_scope.LOCAL_OBSERVER,
                                runner=Mock(side_effect=invoke))
        self.assertEqual(result["terminal_binding"]["workers"]["tracked_unique_local_pty"],1)
        self.assertFalse(result["terminal_binding"]["worker_exit_verified"])
        self.assertNotIn("private-handle",json.dumps(result))
        self.assertEqual(inventory.recompute(result["terminal_binding_evidence"],
            terminal_count=1,worker_count=1,source_stable=True,partial=False),
            result["terminal_binding"])
