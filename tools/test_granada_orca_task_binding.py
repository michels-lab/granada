"""Read-only structural native task/contract/master binding; disposable Git."""
import copy
import json
import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock,patch
from granada_engine import orca_task_binding as binding, orca_request_receipt as req
from granada_engine import source_contract as scope, cluster, master_bridge as bridge
from granada_engine import orca_worker_receipt as worker, candidate_review, store
from granada_engine.supervisor import LAB
import test_granada_authority_git_integration as gitfx
import test_granada_orca_request_receipt as fx
import test_granada_orca_request_watch as watchfx


class NativeSpecTests(unittest.TestCase):
    def test_exact_full_native_task_and_dispatch(self):
        data=fx.fixture()
        spec="private reviewed task body"
        task=fx.env({"runId":fx.SEL["run_id"],"count":1,"tasks":[
            {"id":fx.SEL["task_id"],"spec":spec,"dispatch_id":fx.DISPATCH}]})
        data.insert(4,task)
        runner=fx.run_payloads(data)
        out=req.observe(fx.SEL,runner=runner,hostname=LAB,expected_spec=spec)
        self.assertTrue(out["native_task_spec_observed"])
        self.assertTrue(out["request_binding_observed"])
        self.assertNotIn(spec,json.dumps(out))
        cmd=runner.call_args_list[4].args[0]
        self.assertIn("--full",cmd)
        self.assertNotIn("--brief",cmd)

    def test_full_spec_requires_complete_shared_task_inventory(self):
        for fields,row_fields in (({"nextCursor":"more"},{}),({"legacyReadOnly":True},{}),
                ({"warnings":["partial"]},{}),({},{"runId":"foreign"}),
                ({},{"spec_truncated":None}),({},{"dispatchId":"foreign"})):
            row={"id":fx.SEL["task_id"],"spec":"reviewed","dispatch_id":fx.DISPATCH,**row_fields}
            payload=fx.env({"runId":fx.SEL["run_id"],"count":1,"tasks":[row],**fields})
            self.assertFalse(req.native_task_matches(payload,fx.SEL,fx.DISPATCH,"reviewed"))

    def test_truncated_wrong_dispatch_and_duplicate_task_refused(self):
        for case in ("truncated","dispatch","duplicate","spec"):
            task={"id":fx.SEL["task_id"],"spec":"reviewed","dispatch_id":fx.DISPATCH}
            rows=[task]
            if case=="truncated":
                task["spec_truncated"]=True
            if case=="dispatch":
                task["dispatch_id"]="different"
            if case=="duplicate":
                rows.append(copy.deepcopy(task))
            if case=="spec":
                task["spec"]="different"
            payload=fx.env({"runId":fx.SEL["run_id"],"count":len(rows),"tasks":rows})
            self.assertFalse(req.native_task_matches(payload,fx.SEL,fx.DISPATCH,"reviewed"))


class PrivateInputIdentityTests(unittest.TestCase):
    def readers(self):
        return (worker.read_selector,req.read_selector,binding.read_claim,candidate_review.read_contract)

    def test_all_private_inputs_refuse_aliases_before_decoding(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"selector.json"
            source=Path(tmp)/"source.json"
            source.write_bytes(b"{}")
            os.link(source,path)
            with patch.object(store.strict_json,"loads",side_effect=AssertionError("must not decode alias")):
                for reader in self.readers():
                    with self.subTest(reader=reader.__module__), self.assertRaises(ValueError):
                        reader(path)
            self.assertEqual(source.read_bytes(),b"{}")
            self.assertEqual(path.stat().st_nlink,2)

    def test_private_input_substituted_with_same_bytes_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"selector.json"
            foreign=Path(tmp)/"foreign.json"
            raw=json.dumps(fx.SEL).encode("utf-8")
            path.write_bytes(raw)
            foreign.write_bytes(raw)
            original=os.open
            def redirected(p,*args,**kwargs):
                return original(foreign if p==path else p,*args,**kwargs)
            # The shared state reader now acquires a raw descriptor. The
            # fault must be injected at that boundary, before any decode.
            with patch.object(os,"open",side_effect=redirected) as opened, \
                 patch.object(store.strict_json,"loads",side_effect=AssertionError("must not decode replacement")):
                for reader in self.readers():
                    with self.subTest(reader=reader.__module__), self.assertRaises(ValueError):
                        reader(path)
                self.assertEqual(opened.call_count,len(self.readers()))
            self.assertEqual(req.read_selector(path),fx.SEL)
            self.assertEqual(path.read_bytes(),raw)
            self.assertEqual(foreign.read_bytes(),raw)

    def test_private_inputs_reject_missing_and_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            for reader in self.readers():
                for p in (Path(tmp),Path(tmp)/"missing.json"):
                    with self.subTest(reader=reader.__module__), self.assertRaises(ValueError):
                        reader(p)

    def test_legacy_contract_rejects_ambiguous_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"contract.json"
            path.write_bytes(b'{"schema":1,"schema":2}')
            with self.assertRaises(candidate_review.CandidateError):
                candidate_review.read_contract(path)


class BoundTests(unittest.TestCase):
    def setUp(self):
        self.master=gitfx.LocalGitAuthorityTests(methodName="test_real_claim_roundtrip_and_fresh_verification")
        self.addCleanup(self.master.doCleanups)
        self.master.setUp()
        self.contract=scope.PackageContract("photo","michels-lab/FoamLens","a"*40,
              (scope.Change("helper.py","add","python"),),"private review brief")
        self.authority=self.master.checkout
        self.claim=self.authority.claim("photo","granada-lab-test","granada/test",
              approved=("photo",),node=cluster.node_profile("lab"),contract=self.contract)

    def observed(self, selector, *, hostname, expected_spec):
        self.assertEqual(expected_spec,binding.task_spec(self.contract,self.claim))
        return watchfx.obs()[0]

    def test_real_claim_and_native_spec_correlate_no_mutations(self):
        before=self.authority.git("rev-parse","HEAD")
        out=binding.review(self.authority,self.contract,self.claim,fx.SEL,hostname=LAB,
                           observer=self.observed)
        self.assertEqual(out["status"],"structurally_correlated")
        self.assertFalse(out["authenticity_verified"])
        self.assertFalse(out["dispatch_allowed"])
        self.assertEqual(self.authority.git("rev-parse","HEAD"),before)
        self.assertNotIn("private review brief",json.dumps(out))

    def test_partial_stale_or_contradictory_projection_is_not_binding(self):
        for changes in ({"observed_at":"2026-01-01T00:00:00+00:00"},
                        {"source_contract":"a"*40},{"findings":["runtime_changed"]},
                        {"observations":["status","worker"]},{"fleet_liveness":"unverifiable"},
                        {"contract_binding_verified":True},{"production_hold":False}):
            def observe(*args,**kwargs):
                return {**self.observed(*args,**kwargs),**changes}
            out=binding.review(self.authority,self.contract,self.claim,fx.SEL,
                               hostname=LAB,observer=observe)
            self.assertFalse(out["request_binding_observed"])
            self.assertIn("native_task_binding_unverified",out["findings"])

    def test_prepare_exact_spec_no_overwrite_or_launch(self):
        path=self.master.clone.parent/"private-spec.txt"
        out=binding.prepare_spec(self.authority,self.contract,self.claim,path,hostname=LAB)
        self.assertEqual(path.read_bytes(),binding.task_spec(self.contract,self.claim).encode("utf-8"))
        self.assertFalse(out["dispatch_allowed"])
        self.assertNotIn("private review brief",json.dumps(out))
        before=path.read_bytes()
        with self.assertRaises(FileExistsError):
            binding.prepare_spec(self.authority,self.contract,self.claim,path,hostname=LAB)
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual(path.stat().st_nlink,1)

    def test_spec_publication_rechecks_authority_after_commit_and_preserves_bytes(self):
        path=self.master.clone.parent/"private-spec-late-change.txt"
        expected=binding.task_spec(self.contract,self.claim).encode("utf-8")
        with patch.object(binding,"_authority_check",side_effect=["a"*40,"a"*40,"b"*40]):
            with self.assertRaisesRegex(ValueError,"master changed"):
                binding.prepare_spec(self.authority,self.contract,self.claim,path,hostname=LAB)
        self.assertEqual(path.read_bytes(),expected)
        self.assertEqual(path.stat().st_nlink,1)

    def test_owner_disabled_mode_blocks_new_spec_but_keeps_historical_review(self):
        m=self.master
        m.git("-C",str(m.seed),"pull","--ff-only","origin","main")
        path=m.seed/bridge.CLAIMS
        doc=json.loads(path.read_text(encoding="utf-8"))
        doc["reservation_mode"]="disabled"
        path.write_text(json.dumps(doc),encoding="utf-8")
        m.commit(m.seed)
        m.git("-C",str(m.seed),"push","origin","main")
        output=m.clone.parent/"private-spec.txt"
        with self.assertRaisesRegex(ValueError,"preparation disabled"):
            binding.prepare_spec(self.authority,self.contract,self.claim,output,hostname=LAB)
        self.assertFalse(output.exists())
        report=binding.review(self.authority,self.contract,self.claim,fx.SEL,hostname=LAB,
                              observer=self.observed)
        self.assertEqual(report["status"],"structurally_correlated")
        self.assertFalse(report["dispatch_allowed"])
        self.assertFalse(report["retry_allowed"])
        self.assertFalse(report["claim_mutation_allowed"])
        from granada_engine import authority_review
        snapshot=binding.lab_preflight.authority_snapshot(self.authority)
        expected={**self.claim,"claim_commit":snapshot["sha"]}
        self.assertEqual(authority_review.review(expected,snapshot)["status"],"review_required")
        self.assertEqual(authority_review.review_historical(expected,snapshot)["status"],
                         "historical_structural_match")
        with patch.object(authority_review,"review_historical",
                          return_value={"status":"review_required"}) as historical:
            spy=Mock()
            held=binding.review(self.authority,self.contract,self.claim,fx.SEL,
                                hostname=LAB,observer=spy)
            historical.assert_called_once()
            spy.assert_not_called()
            self.assertIn("authority_before_unverified",held["findings"])

    def test_prepare_does_not_publish_when_master_moves(self):
        path=self.master.clone.parent/"private-spec.txt"
        with patch.object(binding,"_authority_check",side_effect=["a"*40,"b"*40]):
            with self.assertRaises(ValueError):
                binding.prepare_spec(self.authority,self.contract,self.claim,path,hostname=LAB)
        self.assertFalse(path.exists())

    def test_changed_master_during_native_read_holds(self):
        def moved(*args,**kwargs):
            out=self.observed(*args,**kwargs)
            m=self.master
            m.git("-C",str(m.seed),"pull","--ff-only","origin","main")
            (m.seed/"independent.txt").write_text("advance",encoding="utf-8")
            m.commit(m.seed)
            m.git("-C",str(m.seed),"push","origin","main")
            return out
        out=binding.review(self.authority,self.contract,self.claim,fx.SEL,hostname=LAB,observer=moved)
        self.assertFalse(out["request_binding_observed"])
        self.assertIn("master_changed_during_native_observation",out["findings"])

    def test_claim_selector_rejects_directory_and_symlink(self):
        path=self.master.clone.parent/"private-claim.json"
        selector={k:self.claim[k] for k in ("task_id","repository","owner","branch","claim_commit","granada_contract")}
        path.write_text(json.dumps(selector),encoding="utf-8")
        self.assertEqual(binding.read_claim(path),selector)
        with self.assertRaises(ValueError):
            binding.read_claim(path.parent)
        link=path.with_suffix(".link")
        try:
            link.symlink_to(path)
        except (OSError,NotImplementedError):
            self.skipTest("symlink creation unavailable")
        with self.assertRaises(ValueError):
            binding.read_claim(link)

    def test_wrong_claim_digest_refused_before_native_read(self):
        spy=Mock()
        with self.assertRaises(ValueError):
            binding.review(self.authority,self.contract,{**self.claim,"granada_contract":{}},
                           fx.SEL,hostname=LAB,observer=spy)
        spy.assert_not_called()

    def test_historical_non_automation_claim_does_not_authorize_native_read(self):
        m=self.master
        m.git("-C",str(m.seed),"pull","--ff-only","origin","main")
        path=m.seed/bridge.CLAIMS
        doc=json.loads(path.read_text(encoding="utf-8"))
        doc["claims"]["photo"]["source"]="manual"
        path.write_text(json.dumps(doc),encoding="utf-8")
        m.commit(m.seed)
        m.git("-C",str(m.seed),"push","origin","main")
        claim={**self.claim,"claim_commit":m.git("-C",str(m.seed),"rev-parse","HEAD")}
        spy=Mock()
        result=binding.review(self.authority,self.contract,claim,fx.SEL,hostname=LAB,observer=spy)
        self.assertFalse(result["request_binding_observed"])
        spy.assert_not_called()

    def test_fresh_but_regressed_claim_heartbeat_blocks_native_observation(self):
        from datetime import datetime,timedelta
        m=self.master
        m.git("-C",str(m.seed),"pull","--ff-only","origin","main")
        path=m.seed/bridge.CLAIMS
        doc=json.loads(path.read_text(encoding="utf-8"))
        original=doc["claims"]["photo"]["heartbeat_at"]
        doc["claims"]["photo"]["heartbeat_at"]=(datetime.fromisoformat(
            original.replace("Z","+00:00"))-timedelta(seconds=1)).isoformat()
        path.write_text(json.dumps(doc),encoding="utf-8")
        m.commit(m.seed)
        m.git("-C",str(m.seed),"push","origin","main")
        spy=Mock()
        result=binding.review(self.authority,self.contract,self.claim,fx.SEL,hostname=LAB,observer=spy)
        self.assertIn("authority_before_unverified",result["findings"])
        spy.assert_not_called()
