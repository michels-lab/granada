"""Source-shaped bounded cursor traversal; fake CLI only."""
import base64
import copy
import json
import unittest
from unittest.mock import Mock
from granada_engine import orca_fleet_pages as pages, orca_request_receipt as req
from granada_engine.supervisor import LAB
from test_granada_orca_request_receipt import fixture, run_payloads, DISPATCH, SEL


def cursor(last, *, total=101, boundary=500, position=400):
    return base64.urlsafe_b64encode(json.dumps({
        "version":2, "snapshot":{"databaseId":boundary},
        "after":{"dispatchId":last,"createdAt":"2026-12-11","databaseId":position},
        "inventory":{"total":total,"counts":{"owned":total}}
    },separators=(",",":")).encode()).decode().rstrip("=")


def page(rows, total, next_cursor=None):
    doc={"scope":{"source":"all"},"workers":rows,"counts":{"owned":total},
         "page":{"limit":100,"total":total,"hasMore":next_cursor is not None,
                 "nextCursor":next_cursor}}
    if next_cursor is not None:
        doc["warnings"]=[f"Showing {len(rows)} of {total} Dispatches, newest first; more are on later pages. Follow page.nextCursor with --cursor."]
    return {"ok":True,"_meta":{"runtimeId":SEL["runtime_id"]},"result":doc}


def batch(prefix):
    return [{"dispatchId":f"{prefix}-{i:03d}"} for i in range(100)]


class FleetPageTests(unittest.TestCase):
    def test_target_on_later_page_correlates_request(self):
        data=fixture()
        first=page(batch("other"),101,cursor("other-099"))
        last=page(data[2]["result"]["workers"],101)
        runner=run_payloads([data[0],data[1],first,last,*data[3:]])
        report=req.observe(SEL,runner=runner,hostname=LAB)
        self.assertTrue(report["request_binding_observed"])
        self.assertEqual(report["observations"],["status","request","fleet","fleet_page_2",
                         "worker","request_end","status_end"])
        self.assertIn("--cursor",runner.call_args_list[3].args[0])
        self.assertNotIn(cursor("other-099"),json.dumps(report))
        self.assertFalse(report["exit_confirmed"])

    def test_duplicate_ids_across_pages_are_never_complete(self):
        first=page(batch("one"),101,cursor("one-099"))
        call=Mock(return_value=page([{"dispatchId":"one-000"}],101))
        self.assertEqual(pages.collect(call,first),(None,"fleet_dispatch_not_unique"))

    def test_cursor_injection_and_unexpected_warning_never_call_cli(self):
        for token in ("abc&bad",cursor("different"),cursor("one-099",total=102)):
            call=Mock()
            self.assertIsNone(pages.collect(call,page(batch("one"),101,token))[0])
            call.assert_not_called()
        first=page(batch("one"),101,cursor("one-099"))
        first["result"]["warnings"].append("unverified warning")
        call=Mock()
        self.assertIsNone(pages.collect(call,first)[0])
        call.assert_not_called()

    def test_page_count_scope_and_snapshot_change_fail_closed(self):
        first=page(batch("one"),201,cursor("one-099",total=201))
        second=page(batch("two"),201,cursor("two-099",total=201,boundary=600,position=300))
        self.assertIsNone(pages.collect(Mock(return_value=second),first)[0])
        for bad in (page([{"dispatchId":"two"}],101),
                    page([{"dispatchId":"two"}],201)):
            self.assertIsNone(pages.collect(Mock(return_value=bad),first)[0])
        final=page([{"dispatchId":"two"},{"dispatchId":"three"}],201)
        final["result"]["scope"]["source"]="bound"
        self.assertIsNone(pages.collect(Mock(return_value=final),first)[0])

    def test_cursor_replay_and_position_regression_hold(self):
        first=page(batch("one"),201,cursor("one-099",total=201))
        second=page(batch("two"),201,cursor("two-099",total=201,position=400))
        self.assertIsNone(pages.collect(Mock(return_value=second),first)[0])

    def test_more_page_must_have_exact_source_page_size(self):
        call=Mock()
        first=page([{"dispatchId":"one"}],101,cursor("one"))
        self.assertIsNone(pages.collect(call,first)[0])
        call.assert_not_called()

    def test_complete_maximum_four_pages_and_no_fifth_call(self):
        first=page(batch("one"),400,cursor("one-099",total=400,boundary=500,position=400))
        second=page(batch("two"),400,cursor("two-099",total=400,boundary=500,position=300))
        third=page(batch("three"),400,cursor("three-099",total=400,boundary=500,position=200))
        last=page(batch("four"),400)
        call=Mock(side_effect=[second,third,last])
        result,finding=pages.collect(call,first)
        self.assertIsNone(finding)
        self.assertEqual(len(result),400)
        self.assertEqual(call.call_count,3)
        self.assertEqual(len({r["dispatchId"] for r in result}),400)
        self.assertEqual(call.call_args_list[-1].args[0],"fleet_page_4")

    def test_inventory_over_limit_never_follows_cursor(self):
        call=Mock()
        first=page(batch("one"),401,cursor("one-099",total=401))
        self.assertIsNone(pages.collect(call,first)[0])
        call.assert_not_called()

    def test_bound_observation_sequence_accepts_only_contiguous_pages(self):
        prefix=["status","request","fleet"]
        end=["worker","native_task","request_end","status_end"]
        self.assertTrue(pages.bound_observations(prefix+["fleet_page_2","fleet_page_3"]+end))
        self.assertFalse(pages.bound_observations(prefix+["fleet_page_3"]+end))
        self.assertFalse(pages.bound_observations(prefix+["fleet_page_2","fleet_page_2"]+end))

    def test_every_page_and_cursor_share_original_inventory_counts(self):
        first=page(batch("one"),101,cursor("one-099"))
        final=page([{"dispatchId":"two"}],101)
        for counts in (None, {}, {"owned":100}, {"owned":101,"other":1},
                       {"owned":True}, {"owned":101,"other":-1}):
            broken=copy.deepcopy(final)
            if counts is None:
                del broken["result"]["counts"]
            else:
                broken["result"]["counts"]=counts
            self.assertEqual(pages.collect(Mock(return_value=broken),first),
                             (None,"fleet_scope_incomplete"))
        first["result"]["counts"]={"other":101}
        call=Mock()
        self.assertEqual(pages.collect(call,first),(None,"fleet_scope_incomplete"))
        call.assert_not_called()

    def test_scope_and_runtime_are_checked_at_every_page(self):
        first=page(batch("one"),101,cursor("one-099"))
        final=page([{"dispatchId":"two"}],101)
        for bad in ({"source":"all","run":"run-private"},{"source":"all","terminalState":"live"}):
            broken=copy.deepcopy(first)
            broken["result"]["scope"]=bad
            call=Mock()
            self.assertIsNone(pages.collect(call,broken)[0])
            call.assert_not_called()
            broken=copy.deepcopy(final)
            broken["result"]["scope"]=bad
            self.assertIsNone(pages.collect(Mock(return_value=broken),first)[0])
        for key,value in (("ok",False),("_meta",{"runtimeId":"foreign"})):
            broken=copy.deepcopy(final)
            broken[key]=value
            self.assertIsNone(pages.collect(Mock(return_value=broken),first)[0])

    def test_zero_count_buckets_may_be_omitted_but_not_changed(self):
        first=page(batch("one"),101,cursor("one-099"))
        first["result"]["counts"]["stopped"]=0
        final=page([{"dispatchId":"two"}],101)
        rows,finding=pages.collect(Mock(return_value=final),first)
        self.assertIsNone(finding)
        self.assertEqual(len(rows),101)

    def test_flag_shaped_dispatch_never_follows_cursor(self):
        first=page(batch("one"),101,cursor("one-099"))
        first["result"]["workers"][0]["dispatchId"]="--full"
        call=Mock()
        self.assertEqual(pages.collect(call,first),(None,"fleet_dispatch_identity_invalid"))
        call.assert_not_called()
