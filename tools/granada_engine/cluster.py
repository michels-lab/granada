"""Admission policy for a three-node Granada cluster (no launching or network writes)."""
from __future__ import annotations

from dataclasses import dataclass
import re

NODES = frozenset(("elitebook", "lab", "home"))
MODEL = "qwen3.5:4b"
LOCAL_ENDPOINT = "http://127.0.0.1:11434"
LAB_ENDPOINT = "http://100.69.41.77:11434"


class ClusterError(ValueError):
    pass


@dataclass(frozen=True)
class Node:
    node_id: str
    inference_host: str
    endpoint: str
    model: str = MODEL
    slots: int = 1

    def __post_init__(self):
        if self.node_id not in NODES or self.inference_host not in NODES:
            raise ClusterError("unknown cluster node")
        expected = LOCAL_ENDPOINT if self.inference_host == self.node_id else LAB_ENDPOINT
        if self.inference_host != self.node_id and self.inference_host != "lab":
            raise ClusterError("only the known private lab endpoint may be remote")
        if self.endpoint != expected or self.model != MODEL or self.slots != 1:
            raise ClusterError("unexpected cluster execution profile")

    def claim_metadata(self):
        return {"node_id": self.node_id, "inference_host": self.inference_host,
                "model": self.model}


def node_profile(node_id, use_lab=False):
    host = "lab" if use_lab else node_id
    return Node(node_id, host, LOCAL_ENDPOINT if host == node_id else LAB_ENDPOINT)


def assert_capacity(node, claims):
    """At most one task per execution machine AND physical inference host.

    Reservation records intentionally have no automatic expiry takeover:
    a missing heartbeat requires reconciliation rather than duplicate work.
    Legacy Granada or Orca claims have unknown inference placement and
    block cluster admission until the other worker's resource use is known.
    """
    for claim in claims.values():
        owner = claim.get("owner", "")
        cluster = claim.get("granada_cluster")
        if cluster is None:
            if owner.startswith(("granada-", "orca-")):
                raise ClusterError("legacy worker reservation has unknown host; reconcile first")
            continue
        if (not isinstance(cluster, dict) or cluster.get("node_id") not in NODES
                or cluster.get("inference_host") not in NODES
                or cluster.get("model") != MODEL):
            raise ClusterError("invalid cluster reservation")
        if cluster["node_id"] == node.node_id:
            raise ClusterError("execution node already reserved")
        if cluster["inference_host"] == node.inference_host:
            raise ClusterError("inference host already reserved")


def admission(node, *, free_mb, installed, other_inference=False, orca_open=False):
    if orca_open:
        return False, "Orca running: existing Windows incident hold remains"
    if not installed:
        return False, "selected model not reachable"
    if other_inference:
        return False, "selected inference host already has active model"
    threshold = 6144 if node.inference_host == node.node_id else 1024
    if type(free_mb) is not int or free_mb < threshold:
        return False, "insufficient available RAM (need %d MB)" % threshold
    return True, "local preflight passed; shared reservation still required"
