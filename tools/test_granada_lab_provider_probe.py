"""Provider observation: exact native fixtures and actual local HTTP transport."""
import copy
import io
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from datetime import datetime,timedelta,timezone
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path
from unittest.mock import Mock,patch

from granada_engine import lab_provider_probe as probe, lab_provider_review as review
from granada_engine import resources, cli, lab_preflight, lab_evidence_review
from granada_engine.supervisor import LAB
import test_granada_orca_request_receipt as fx
import test_granada_lab_evidence_review as bundle_fx
import test_granada_lab_preflight as pre_fx
import test_granada_orca_capture_review as capture_fx

MODEL={"name":probe.MODEL,"model":probe.MODEL,"digest":"a"*64,"size":4200000000}
OTHER={"name":"private-model","digest":"b"*64,"size":10}


def native_rows():
    status=fx.fixture()[0]
    agents=fx.env({"agents":[{"id":"grok","name":"private-name","default":True},
            {"id":"mistral-vibe","name":"Mistral","default":False},
            {"id":"opencode","name":"OpenCode","default":False},
            {"id":"muse","name":"private-extra","default":False}]})
    return [status,agents,copy.deepcopy(agents),copy.deepcopy(status)]


def local_rows(*,tags=None,ps=None):
    tags=[MODEL,OTHER] if tags is None else tags
    ps=[] if ps is None else ps
    return [{"version":"0.40.18"},{"models":tags},{"models":ps},
            {"models":copy.deepcopy(ps)},{"models":copy.deepcopy(tags)},{"version":"0.40.18"}]


def observe(*,native=None,local=None,ram=8192):
    runner=fx.run_payloads(native if native is not None else native_rows())
    getter=Mock(side_effect=local if local is not None else local_rows())
    memory=Mock(return_value=resources.MemoryInfo(16384,ram,"fixture","unused"))
    result=probe.observe(hostname=LAB,runner=runner,get=getter,memory=memory)
    return result,runner,getter


class ProviderTests(unittest.TestCase):
    def test_native_mapping_and_local_prerequisites_not_ready(self):
        result,runner,getter=observe()
        self.assertTrue(result["native_inventory_stable"])
        self.assertEqual(result["native_agent_count"],4)
        rows={r["agent"]:r for r in result["providers"]}
        self.assertEqual(rows["vibe"]["inventory"],"detected_enabled")
        self.assertEqual(rows["copilot"]["inventory"],"not_listed")
        self.assertEqual(result["ollama"]["state"],"local_prerequisites_observed")
        self.assertFalse(result["coordinator_verified"])
        self.assertFalse(result["entitlement_verified"])
        self.assertFalse(result["dispatch_allowed"])
        self.assertEqual([c.args[0] for c in getter.call_args_list],
                         ["/api/version","/api/tags","/api/ps","/api/ps","/api/tags","/api/version"])
        for call in runner.call_args_list:
            self.assertIn("--environment",call.args[0])
            self.assertIn("local",call.args[0])
            self.assertNotIn("worker-start",call.args[0])
        for secret in ("private-model","private-name","private-extra","runtime-private","a"*64):
            self.assertNotIn(secret,json.dumps(result))
        self.assertEqual(review.review(result)["status"],"structural_checks_passed")

    def test_loaded_model_and_ram_are_independent_holds(self):
        for local,ram,state in ((local_rows(ps=[MODEL]),8192,"loaded_models_preserve"),
                                (local_rows(),2048,"memory_below_threshold"),
                                (local_rows(),None,"memory_unverified"),
                                (local_rows(tags=[OTHER]),8192,"reviewed_model_missing")):
            result,_,_=observe(local=local,ram=ram)
            self.assertEqual(result["ollama"]["state"],state)
            self.assertIn(state,review.review(result)["findings"])
            self.assertFalse(result["dispatch_allowed"])

    def test_catalog_version_or_loaded_inventory_changes_hold(self):
        for index,value in ((3,{"models":[MODEL]}),(4,{"models":[OTHER]}),
                            (5,{"version":"0.40.19"})):
            local=local_rows()
            local[index]=value
            result,_,_=observe(local=local)
            self.assertEqual(result["ollama"]["state"],"inventory_unverified")
            self.assertFalse(result["ollama"]["model_present"])

    def test_duplicate_and_malformed_models_hold(self):
        for tags in ([MODEL,MODEL],[{**MODEL,"size":True}],[{**MODEL,"digest":"bad"}]):
            result,_,_=observe(local=local_rows(tags=tags))
            self.assertFalse(result["ollama"]["inventory_stable"])

    def test_runtime_changed_or_duplicate_agent_never_detected(self):
        for field in ("runtime","agent"):
            rows=native_rows()
            if field=="runtime":
                rows[-1]["result"]["app"]["pid"]=43
            else:
                rows[1]["result"]["agents"].append(rows[1]["result"]["agents"][0])
            result,_,_=observe(native=rows)
            self.assertFalse(result["native_inventory_stable"])
            self.assertTrue(all(r["inventory"]=="unknown" for r in result["providers"]))
            self.assertEqual(result["ollama"]["state"],"local_prerequisites_observed")

    def test_failed_orca_does_not_hide_local_observation(self):
        result=probe.observe(hostname=LAB,runner=Mock(side_effect=OSError("private path")),
              get=Mock(side_effect=local_rows()),memory=Mock(return_value=resources.MemoryInfo(16384,8192,"fixture","")))
        self.assertFalse(result["native_inventory_stable"])
        self.assertTrue(result["ollama"]["inventory_stable"])
        self.assertNotIn("private path",json.dumps(result))

    def test_wrong_host_rejects_before_any_access(self):
        runner,get,memory=Mock(),Mock(),Mock()
        with self.assertRaises(ValueError):
            probe.observe(hostname="elsewhere",runner=runner,get=get,memory=memory)
        for fn in (runner,get,memory):
            fn.assert_not_called()

    def test_forged_ready_and_unbounded_fields_fail_review(self):
        result,_,_=observe()
        for changes in ({"coordinator_verified":True},{"native_agent_count":True},
                        {"private":"must-not-echo"}):
            out=review.review({**result,**changes})
            self.assertEqual(out["status"],"review_required")
            self.assertFalse(out["dispatch_allowed"])
            self.assertNotIn("must-not-echo",json.dumps(out))
        result["ollama"]["running_models"]=1
        self.assertIn("ollama_observation_invalid",review.review(result)["findings"])
        result["providers"][0]["quota_verified"]=True
        self.assertIn("native_agent_inventory_invalid",review.review(result)["findings"])

    def test_saved_review_freshness_and_duplicates(self):
        result,_,_=observe()
        end=datetime.fromisoformat(result["completed_at"])
        self.assertEqual(review.review(result,now=end+timedelta(hours=1))["freshness"],"historical")
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"provider.json"
            lab_preflight.save_capture(path,result)
            before=path.read_bytes()
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["supervisor-provider-review",str(path)]),2)
            self.assertFalse(json.loads(out.getvalue())["dispatch_allowed"])
            self.assertEqual(path.read_bytes(),before)
            path.write_text('{"schema":1,"schema":1}',encoding="utf-8")
            self.assertIn("provider_report_unreadable_or_oversized",review.review_file(path)["findings"])

    def test_combined_lab_bundle_recomputes_provider_review(self):
        doc=bundle_fx.bundle()
        observed,_,_=observe()
        observed["capture_runtime_correlation"]="matched"
        observed["started_at"]="2026-12-08T18:00:01Z"
        observed["completed_at"]="2026-12-08T18:00:04Z"
        doc["provider_capture"]=observed
        doc["provider_review"]=review.review(observed,now=bundle_fx.NOW)
        self.assertEqual(lab_evidence_review.review(doc,now=bundle_fx.NOW)["structural_status"],"structural_checks_passed")
        doc["provider_capture"]["ollama"]["state"]="memory_below_threshold"
        out=lab_evidence_review.review(doc,now=bundle_fx.NOW)
        self.assertIn("stored_provider_review_mismatch",out["findings"])
        self.assertFalse(out["dispatch_allowed"])

    def test_combined_preflight_opt_in_and_cli(self):
        observed,_,_=observe()
        identity=(fx.SEL["runtime_id"],probe.orca.SOURCE_VERSION,42)
        observed["capture_runtime_correlation"]="matched"
        with patch.object(lab_preflight.orca_observe,"inspect",return_value=(capture_fx.fixture(),identity)), \
             patch.object(lab_preflight.master_bridge,"MasterCheckout",return_value=pre_fx.checkout_fixture()), \
             patch.object(probe,"observe",return_value=observed) as fn, \
             patch.object(lab_preflight.orca_observe,"confirm_runtime",return_value={"status":"unverified"}) as closing:
            out=lab_preflight.run(hostname=LAB,master_checkout="fixture",include_capture=True,include_providers=True)
        fn.assert_called_once()
        closing.assert_called_once()
        self.assertEqual(closing.call_args.args[0],identity)
        self.assertEqual(closing.call_args.args[1],fn.call_args.kwargs["identity_salt"])
        self.assertEqual(closing.call_args.kwargs["observation_deadline"],fn.call_args.kwargs["observation_deadline"])
        self.assertEqual(out["runtime_closing"],{"status":"unverified"})
        self.assertEqual(fn.call_args.kwargs["hostname"],LAB)
        self.assertEqual(fn.call_args.kwargs["expected_runtime"],identity)
        self.assertIsInstance(fn.call_args.kwargs["observation_deadline"],float)
        self.assertIn("provider_capture",out)
        self.assertFalse(out["dispatch_allowed"])
        with patch.object(probe,"observe",return_value=observed),redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["supervisor-provider-probe"]),2)
        self.assertEqual(json.loads(out.getvalue())["mode"],"development_provider_observation")

    def test_actual_loopback_transport_only_get_no_redirect(self):
        calls=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                calls.append(("GET",self.path))
                if self.path=="/api/ps":
                    self.send_response(302)
                    self.send_header("Location","http://127.0.0.1:1/private")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.end_headers()
                self.wfile.write(b'{"version":"0.40.18"}')
        server=HTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with patch.object(probe,"PORT",server.server_port):
                self.assertEqual(probe.loopback_get("/api/version"),{"version":"0.40.18"})
                with self.assertRaises(ValueError):
                    probe.loopback_get("/api/ps")
                with self.assertRaises(ValueError):
                    probe.loopback_get("/api/generate")
            self.assertEqual(calls,[("GET","/api/version"),("GET","/api/ps")])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


    def test_native_runtime_must_match_primary_lab_capture(self):
        for expected,correlation in (((fx.SEL["runtime_id"],probe.orca.SOURCE_VERSION,42),"matched"),
                                     (("different",probe.orca.SOURCE_VERSION,42),"unverified"),
                                     (None,"unverified")):
            result=probe.observe(hostname=LAB,runner=fx.run_payloads(native_rows()),
                          get=Mock(side_effect=local_rows()),
                          memory=Mock(return_value=resources.MemoryInfo(16384,8192,"fixture","")),
                          expected_runtime=expected)
            self.assertEqual(result["capture_runtime_correlation"],correlation)
            self.assertNotIn("runtime-private",json.dumps(result))
            if correlation!="matched":
                self.assertIn("provider_runtime_correlation_unverified",review.review(result)["findings"])
            self.assertFalse(result["dispatch_allowed"])

    def test_composed_provider_alias_is_report_local_and_requires_exact_runtime(self):
        identity=(fx.SEL["runtime_id"],probe.orca.SOURCE_VERSION,42)
        for expected in (identity,("another",identity[1],42)):
            result=probe.observe(hostname=LAB,runner=fx.run_payloads(native_rows()),
                          get=Mock(side_effect=local_rows()),
                          memory=Mock(return_value=resources.MemoryInfo(16384,8192,"fixture","")),
                          expected_runtime=expected,identity_salt=b"x"*32)
            alias=probe.orca.identity_alias(identity[0],b"x"*32) if expected==identity else None
            self.assertEqual(result["runtime_alias"],alias)
            self.assertNotIn(identity[0],json.dumps(result))
            if alias is not None:
                self.assertEqual(review.review(result)["status"],"structural_checks_passed")
                result["runtime_alias"]="private-invalid-alias"
                self.assertIn("provider_runtime_alias_invalid",review.review(result)["findings"])

    def test_bundle_cannot_use_standalone_provider_report_as_correlated(self):
        doc=bundle_fx.bundle()
        observed,_,_=observe()
        observed["started_at"]="2026-12-08T18:00:01Z"
        observed["completed_at"]="2026-12-08T18:00:04Z"
        doc["provider_capture"]=observed
        doc["provider_review"]=review.review(observed,now=bundle_fx.NOW)
        result=lab_evidence_review.review(doc,now=bundle_fx.NOW)
        self.assertIn("provider_runtime_not_correlated_to_capture",result["findings"])
        self.assertFalse(result["dispatch_allowed"])


class ProviderTransportFencingTests(unittest.TestCase):
    def test_native_default_and_name_changes_hold(self):
        for change in ("default", "name"):
            rows=native_rows()
            if change=="default":
                rows[2]["result"]["agents"][0]["default"]=False
                rows[2]["result"]["agents"][1]["default"]=True
            else:
                rows[2]["result"]["agents"][0]["name"]="changed-private-name"
            report,_,_=observe(native=rows)
            self.assertFalse(report["native_inventory_stable"])
            self.assertNotIn("changed-private-name",json.dumps(report))


    def test_expired_parent_provider_deadline_does_not_touch_runtime_or_memory(self):
        runner, getter, memory=Mock(),Mock(),Mock()
        with patch.object(probe.time,"monotonic",return_value=10):
            report=probe.observe(hostname=LAB,runner=runner,get=getter,memory=memory,
                                 observation_deadline=9)
        for adapter in (runner,getter,memory):
            adapter.assert_not_called()
        self.assertFalse(report["native_inventory_stable"])
        self.assertFalse(report["ollama"]["inventory_stable"])

    def test_observation_budget_prevents_further_native_commands(self):
        runner=fx.run_payloads(native_rows())
        getter=Mock(side_effect=local_rows())
        memory=Mock(return_value=resources.MemoryInfo(16384,8192,"fixture",""))
        ticks=iter([0])
        with patch.object(probe.time,"monotonic",side_effect=lambda:next(ticks,121)):
            result=probe.observe(hostname=LAB,runner=runner,get=getter,memory=memory)
        runner.assert_not_called()
        getter.assert_not_called()
        memory.assert_not_called()
        self.assertFalse(result["native_inventory_stable"])
        self.assertFalse(result["ollama"]["inventory_stable"])


    def test_real_transport_receives_one_absolute_capture_deadline(self):
        clock=[0]
        native=fx.run_payloads(native_rows())
        calls=[]
        def runner(*args,**kwargs):
            result=native(*args,**kwargs)
            if native.call_count==2:
                clock[0]=115
            return result
        payloads=iter(local_rows())
        def transport(path, *, observation_deadline):
            calls.append((path,observation_deadline))
            clock[0]+=2
            return next(payloads)
        memory=Mock(return_value=resources.MemoryInfo(16384,8192,"fixture",""))
        with patch.object(probe.time,"monotonic",side_effect=lambda:clock[0]), \
             patch.object(probe,"loopback_get",side_effect=transport):
            report=probe.observe(hostname=LAB,runner=runner,memory=memory)
        self.assertEqual(calls,[("/api/version",120),("/api/tags",120),("/api/ps",120)])
        self.assertEqual(native.call_count,2)
        self.assertEqual(memory.call_count,1)
        self.assertFalse(report["native_inventory_stable"])
        self.assertEqual(report["ollama"]["state"],"inventory_unverified")
        self.assertIsNone(report["ollama"]["available_mb"])
        self.assertFalse(report["dispatch_allowed"])

    def test_expired_or_invalid_parent_deadline_never_connects(self):
        with patch.object(probe.time,"monotonic",return_value=100), \
             patch.object(probe.http.client,"HTTPConnection") as connection:
            for invalid in (True,float("inf"),float("nan"),"100"):
                with self.assertRaises(ValueError):
                    probe.loopback_get("/api/version",observation_deadline=invalid)
            with self.assertRaises(TimeoutError):
                probe.loopback_get("/api/version",observation_deadline=100)
            connection.assert_not_called()
            connection.side_effect=TimeoutError("fixture connect")
            with self.assertRaises(TimeoutError):
                probe.loopback_get("/api/version",observation_deadline=100.25)
            connection.assert_called_once_with("127.0.0.1",probe.PORT,timeout=0.25)

    def test_wall_window_contract_is_shared_and_offset_aware(self):
        start=datetime(2026,12,8,18,0,tzinfo=timezone.utc)
        self.assertTrue(probe.valid_observation_window(start,start+timedelta(seconds=120)))
        self.assertFalse(probe.valid_observation_window(start,start+timedelta(seconds=121)))
        self.assertFalse(probe.valid_observation_window(start,start-timedelta(seconds=1)))
        self.assertFalse(probe.valid_observation_window(start,start.replace(tzinfo=None)))
        report,_,_=observe()
        report.update(started_at=start.isoformat(),
                      completed_at=(start+timedelta(seconds=121)).isoformat())
        result=review.review(report,now=start+timedelta(seconds=122))
        self.assertIn("observation_time_invalid",result["findings"])
        self.assertFalse(result["dispatch_allowed"])

    def test_http_truncation_conflicting_headers_and_deadline(self):
        import time
        body=b'{"version":"0.40.18"}'
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                if self.path=="/api/ps":
                    time.sleep(0.35)
                    return
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(body)+1))
                if self.path=="/api/tags":
                    self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server=HTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with patch.object(probe,"PORT",server.server_port):
                for endpoint in ("/api/version","/api/tags"):
                    with self.assertRaises((ValueError,OSError)):
                        probe.loopback_get(endpoint)
                with patch.object(probe,"HTTP_DEADLINE_SECONDS",0.1):
                    with self.assertRaises((OSError,probe.http.client.HTTPException)):
                        probe.loopback_get("/api/ps")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_provider_window_must_follow_primary_and_precede_master(self):
        for start,end in (("2026-12-08T17:59:56Z","2026-12-08T18:00:01Z"),
                          ("2026-12-08T18:00:01Z","2026-12-08T18:00:06Z")):
            doc=bundle_fx.bundle()
            observed,_,_=observe()
            observed.update(capture_runtime_correlation="matched",started_at=start,completed_at=end)
            doc["provider_capture"]=observed
            doc["provider_review"]=review.review(observed,now=bundle_fx.NOW)
            result=lab_evidence_review.review(doc,now=bundle_fx.NOW)
            self.assertIn("provider_bundle_time_correlation_unverified",result["findings"])
            self.assertFalse(result["dispatch_allowed"])
