"""Offline cluster admission tests; no external writes or inference."""
import unittest
from unittest.mock import Mock, patch
from contextlib import nullcontext

from granada_engine import cluster, master_bridge as bridge


class ClusterTests(unittest.TestCase):
    def claim(self, node_id, use_lab=False):
        return {"owner": "granada-" + node_id + "-test",
                "granada_cluster": cluster.node_profile(node_id, use_lab).claim_metadata()}

    def test_three_independent_hosts(self):
        cluster.assert_capacity(cluster.node_profile("home"),
            {"a": self.claim("elitebook"), "b": self.claim("lab")})

    def test_shared_lab_endpoint_cannot_be_double_reserved(self):
        with self.assertRaises(cluster.ClusterError):
            cluster.assert_capacity(cluster.node_profile("lab"), {"a": self.claim("elitebook", True)})
        with self.assertRaises(cluster.ClusterError):
            cluster.assert_capacity(cluster.node_profile("home", True), {"a": self.claim("lab")})

    def test_same_node_cannot_run_twice(self):
        with self.assertRaises(cluster.ClusterError):
            cluster.assert_capacity(cluster.node_profile("elitebook", True), {"a": self.claim("elitebook")})

    def test_legacy_orca_claim_fails_closed(self):
        with self.assertRaises(cluster.ClusterError):
            cluster.assert_capacity(cluster.node_profile("home"), {"a": {"owner": "orca-antigravity"}})

    def test_local_inference_memory_and_orca_guard(self):
        node = cluster.node_profile("elitebook")
        self.assertFalse(cluster.admission(node, free_mb=6143, installed=True)[0])
        self.assertTrue(cluster.admission(node, free_mb=6144, installed=True)[0])
        self.assertFalse(cluster.admission(node, free_mb=7000, installed=True, orca_open=True)[0])
        self.assertFalse(cluster.admission(node, free_mb=7000, installed=True, other_inference=True)[0])

    def test_unknown_or_public_endpoints_rejected(self):
        with self.assertRaises(cluster.ClusterError):
            cluster.Node("home", "home", "http://public.example:11434")
        with self.assertRaises(cluster.ClusterError):
            cluster.node_profile("unknown")

    def test_task_and_host_claim_published_together(self):
        obj = object.__new__(bridge.MasterCheckout)
        obj.transaction = nullcontext
        obj.refresh = Mock(return_value="a" * 40)
        repo = "michels-lab/FoamLens"
        queue = {"version": 7, "items": [{"id": "photo", "repository": repo,
                 "priority": "P1", "execution": "ready", "claim_status": "unclaimed",
                 "capability": "implementation"}]}
        obj.current_queue = Mock(return_value=queue)
        claims = {"version": 1, "claims": {}, "history": []}
        registry = {"version": 2, "authority_repository": bridge.MASTER,
                    "projects": [{"repository": repo, "role": "application"}]}
        obj.document = Mock(side_effect=[claims, registry])
        obj.publish_claims = Mock(return_value="b" * 40)
        obj.git = Mock(return_value="b" * 40 + "\trefs/heads/main")
        with patch.object(bridge, "_legacy_fixture_enabled", return_value=True):
            result = obj.claim("photo", "granada-home-test", "granada/photo",
                               approved=("photo",), node=cluster.node_profile("home"))
        self.assertEqual(result["granada_cluster"]["inference_host"], "home")
        self.assertEqual(result["claim_commit"], "b" * 40)
        self.assertEqual(obj.publish_claims.call_args.args[0]["claims"]["photo"],
                         {k: v for k, v in result.items() if k != "claim_commit"})
        obj.publish_claims.assert_called_once()
