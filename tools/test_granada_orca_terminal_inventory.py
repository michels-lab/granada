"""Public terminal/worker identity correlation, never process-tree proof."""
import copy
import json
import random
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
        self.assertEqual(evidence["schema"],inventory.EVIDENCE_SCHEMA)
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

    def test_identity_conflict_and_partial_scope_are_independent(self):
        worker=copy.deepcopy(WORKER)
        worker["projection"]["dispatchId"]="other-dispatch"
        t,w=receipts([TERMINAL],[worker])
        for partial in (False,True):
            with self.subTest(partial=partial):
                w["result"]["page"]["hasMore"]=partial
                flags=orca.inventory_flags("worker_list",w)
                self.assertIn(orca.WORKER_IDENTITY_FINDING,flags)
                self.assertEqual(orca.inventory_scope_partial(flags),partial)
                out=inventory.correlate(t,w,RUNTIME,stable=True)
                self.assertIn("cross_census_identity_ambiguous",out["findings"])
                self.assertEqual("cross_census_scope_partial" in out["findings"],partial)
                evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
                self.assertEqual(evidence["partial"],partial)
                self.assertEqual(inventory.recompute(evidence,terminal_count=1,worker_count=1,
                    source_stable=True,partial=partial),out)

    def test_split_resource_contradictions_match_shared_custody_and_offline_review(self):
        from granada_engine import orca_custody
        for projected,durable in (
            ({"id":"private-first"},{"id":"private-second"}),
            ({"ownerDispatchId":"private-dispatch"},{"ownerDispatchId":"other-owner"}),
            ({"releaseState":"retained"},{"releaseState":"not_requested"}),
            ({"id":42},{}), ({},{"id":" bad "}), (None,{"id":"private-resource"}),
            ({"ownerDispatchId":"other-owner"},{}),
            ({"terminalHandle":"other-terminal"},{}),
            ({"worktreeId":"other-worktree"},{})):
            with self.subTest(projected=projected,durable=durable):
                worker=copy.deepcopy(WORKER)
                worker["projection"]["resource"]=projected
                worker["resource"].update(durable)
                t,w=receipts([TERMINAL],[worker])
                out=inventory.correlate(t,w,RUNTIME,stable=True)
                self.assertEqual(out["workers"]["ambiguous_worker"],1)
                self.assertEqual(out["workers"]["tracked_unique_local_pty"],0)
                evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
                self.assertNotIn("private-",json.dumps(evidence))
                self.assertEqual(inventory.recompute(evidence,terminal_count=1,worker_count=1,
                    source_stable=True,partial=False),out)
                if orca_custody.prequery_report(worker):
                    self.assertIn("cross_census_identity_ambiguous",out["findings"])

    def test_shared_resource_id_with_distinct_handles_is_ambiguous(self):
        first=copy.deepcopy(WORKER)
        first["resource"]["id"]="private-shared"
        second=copy.deepcopy(WORKER)
        second.update(dispatchId="other-dispatch",agentTerminalHandle="other-handle")
        second["projection"]["resource"]={"id":"private-shared"}
        second["projection"]["workspace"]["id"]="other-worktree"
        second["resource"]["worktreeId"]="other-worktree"
        terminal=dict(TERMINAL,handle="other-handle",ptyId="other-pty",worktreeId="other-worktree")
        for malformed in (False,True):
            if malformed:
                second["resource"]=False
            t,w=receipts([TERMINAL,terminal],[first,second])
            out=inventory.correlate(t,w,RUNTIME,stable=True)
            self.assertEqual(out["workers"]["ambiguous_worker"],2)
            self.assertEqual(out["terminals"]["ambiguous_local_terminal"],2)
            evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
            self.assertEqual(inventory.recompute(evidence,terminal_count=2,worker_count=2,
                source_stable=True,partial=False),out)

    def test_same_resource_in_both_representations_is_not_duplicate(self):
        worker=copy.deepcopy(WORKER)
        worker["resource"]["id"]="private-resource"
        worker["projection"]["resource"]={"id":"private-resource"}
        worker["worktreeId"]=worker["resource"]["worktreeId"]
        t,w=receipts([TERMINAL],[worker])
        self.assertEqual(inventory.correlate(t,w,RUNTIME,stable=True)["workers"]["tracked_unique_local_pty"],1)
        worker["worktreeId"]="other-worktree"
        t,w=receipts([TERMINAL],[worker])
        self.assertEqual(inventory.correlate(t,w,RUNTIME,stable=True)["workers"]["ambiguous_worker"],1)
        self.assertEqual(inventory.recompute(inventory.project(t,w,RUNTIME,b"fixture",stable=True),
            terminal_count=1,worker_count=1,source_stable=True,partial=False),
            inventory.correlate(t,w,RUNTIME,stable=True))

    def test_explicit_process_incarnation_must_match_current_terminal(self):
        terminal=dict(TERMINAL,incarnationId="01234567-1234-1234-1234-0123456789ab")
        key=terminal["ptyId"]+":"+terminal["incarnationId"]
        for row_key,projection_key,expected in (
                (key,key,1),(key,None,1),(None,key,1),(None,None,1),
                ("old",None,0),(key,"other",0),(42,None,0),(None,[],0)):
            worker=copy.deepcopy(WORKER)
            worker["processIncarnation"]=row_key
            worker["projection"]["processIncarnation"]=projection_key
            t,w=receipts([terminal],[worker])
            out=inventory.correlate(t,w,RUNTIME,stable=True)
            self.assertEqual(out["workers"]["tracked_unique_local_pty"],expected)
            evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
            self.assertNotIn("private-",json.dumps(evidence))
            self.assertEqual(inventory.recompute(evidence,terminal_count=1,worker_count=1,
                source_stable=True,partial=False),out)
        worker=copy.deepcopy(WORKER)
        worker["processIncarnation"]=key
        t,w=receipts([dict(terminal,incarnationId="ffffffff-ffff-ffff-ffff-ffffffffffff")],[worker])
        self.assertEqual(inventory.correlate(t,w,RUNTIME,stable=True)["workers"]["ambiguous_worker"],1)

    def test_other_worker_claiming_terminal_incarnation_holds_unbound_row(self):
        terminal=dict(TERMINAL,incarnationId="01234567-1234-1234-1234-0123456789ab")
        key=terminal["ptyId"]+":"+terminal["incarnationId"]
        other=copy.deepcopy(WORKER)
        other.update(dispatchId="other-dispatch",agentTerminalHandle="other-handle",processIncarnation=key)
        other["projection"]["workspace"]["id"]="other-worktree"
        other["resource"]["worktreeId"]="other-worktree"
        t,w=receipts([terminal],[WORKER,other])
        out=inventory.correlate(t,w,RUNTIME,stable=True)
        self.assertEqual(out["workers"]["ambiguous_worker"],1)
        self.assertEqual(out["workers"]["tracked_unique_local_pty"],0)
        self.assertEqual(out["workers"]["unmatched_worker"],1)
        evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
        self.assertEqual(inventory.recompute(evidence,terminal_count=1,worker_count=2,
            source_stable=True,partial=False),out)

    def test_forged_composite_alias_mapping_is_unreviewable(self):
        terminal=dict(TERMINAL,incarnationId="01234567-1234-1234-1234-0123456789ab")
        t,w=receipts([terminal,dict(terminal,ptyId="other-pty",handle="other-handle")],[])
        evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
        evidence["terminals"][1]["process_incarnation"]=evidence["terminals"][0]["process_incarnation"]
        self.assertIsNone(inventory.recompute(evidence,terminal_count=2,worker_count=0,
            source_stable=True,partial=False))

    def test_malformed_workspace_is_not_missing_when_terminal_absent(self):
        for value in (42, [], " ", "\ud800"):
            worker=copy.deepcopy(WORKER)
            worker["projection"]["workspace"]["id"]=value
            t,w=receipts([],[worker])
            out=inventory.correlate(t,w,RUNTIME,stable=True)
            self.assertEqual(out["workers"]["ambiguous_worker"],1)
            evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
            self.assertIs(evidence["workers"][0]["workspace"],False)
            self.assertEqual(inventory.recompute(evidence,terminal_count=0,worker_count=1,
                source_stable=True,partial=False),out)

    def test_non_scalar_unicode_custody_identity_does_not_escape_or_crash(self):
        worker=copy.deepcopy(WORKER)
        worker["resource"]["id"]="\ud800"
        t,w=receipts([TERMINAL],[worker])
        out=inventory.correlate(t,w,RUNTIME,stable=True)
        self.assertEqual(out["workers"]["ambiguous_worker"],1)
        evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
        self.assertIs(evidence["workers"][0]["resource_id"],False)
        self.assertEqual(inventory.recompute(evidence,terminal_count=1,worker_count=1,
            source_stable=True,partial=False),out)

    def test_deterministic_malformed_and_incarnation_projection_parity(self):
        rng=random.Random(20261212)
        terminal=dict(TERMINAL,incarnationId="01234567-1234-1234-1234-0123456789ab")
        key=terminal["ptyId"]+":"+terminal["incarnationId"]
        values=[None,False,0,42,{},[],""," wrong ","private-worktree","private-resource",
                "private-dispatch","private-handle","owned","released","not_requested","retained","\ud800"]
        for i in range(500):
            worker=copy.deepcopy(WORKER)
            term=dict(terminal)
            for target,state in ((worker,"ownershipState"),(worker["projection"],"state")):
                if rng.randrange(10)==0:
                    target["resource"]=rng.choice([None,False,[],42])
                else:
                    target.setdefault("resource",{})
                    for field in ("id","ownerDispatchId","terminalHandle","worktreeId","releaseState",state):
                        if rng.randrange(3)==0:
                            target["resource"][field]=rng.choice(values)
            if rng.randrange(2)==0:
                worker["projection"]["workspace"]["id"]=rng.choice(values)
            if rng.randrange(2)==0:
                worker["processIncarnation"]=rng.choice(values+[key])
            if rng.randrange(2)==0:
                worker["projection"]["processIncarnation"]=rng.choice(values+[key])
            if rng.randrange(2)==0:
                term["incarnationId"]=rng.choice(values+[terminal["incarnationId"]])
            trows=[term] if i%3 else []
            t,w=receipts(trows,[worker])
            partial=bool(i%2)
            t["result"]["truncated"]=partial
            with self.subTest(case=i):
                out=inventory.correlate(t,w,RUNTIME,stable=True)
                evidence=inventory.project(t,w,RUNTIME,b"fixture",stable=True)
                self.assertNotIn("private-",json.dumps(evidence))
                self.assertEqual(inventory.recompute(evidence,terminal_count=len(trows),worker_count=1,
                    source_stable=True,partial=partial),out)
                self.assertTrue(all(out[k] is False for k in inventory.NEGATIVE))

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
        for schema in (1,2,3):
            legacy["schema"]=schema
            self.assertIsNone(recompute(legacy))
        for field,value in (("resource_owner","private-id"),("resource_state",True),
                            ("projection_dispatch",[]),("resource_shape_valid",1),
                            ("projected_shape_valid",1),("projected_id","raw-private-id"),
                            ("projected_release","future")):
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
