"""Bounded projection of local coordination journals for the operator.

Never interpret persisted records as live liveness, authorized dispatch or
verified external handoff. Raw brief, detail, source, owner, token and paths
are deliberately absent. No process or remote query.
"""
from __future__ import annotations

import re

SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,179}")
SHA = re.compile(r"[0-9a-f]{40}")
CLUSTER_PHASES = {"claim_intent", "claimed", "executing", "review_required",
                  "release_intent", "released", "reconcile"}
PROVIDERS = {"grok", "antigravity", "codex", "opencode", "copilot", "kiro", "vibe", "ollama"}


def _safe(value, pattern=SAFE):
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _base(state, action):
    return {"state": state, "next_action": action, "dispatch_allowed": False,
            "production_hold": True, "live_worker_verified": False}


def cluster(doc):
    if doc is None:
        return _base("not_observed", "inspect_existing_journal")
    if (not isinstance(doc, dict) or doc.get("version") != 1
            or "active" not in doc or not isinstance(doc.get("attempted"), list)
            or not isinstance(doc.get("history"), list)):
        return _base("invalid", "preserve_journal")
    active = doc["active"]
    if active is None:
        return {**_base("no_outstanding_record", "verify_runtime_and_authority"),
                "attempted": len(doc["attempted"]), "history": len(doc["history"])}
    if (not isinstance(active, dict) or active.get("phase") not in CLUSTER_PHASES
            or not _safe(active.get("task_id")) or not _safe(active.get("repository"))
            or active["task_id"] not in doc["attempted"]):
        return _base("invalid", "preserve_journal")
    result = active.get("result") or {}
    if not isinstance(result, dict):
        return _base("invalid", "preserve_journal")
    proof = active.get("candidate_review") or {}
    syntax_recorded = (isinstance(proof, dict) and proof.get("status") == "syntax_verified"
        and _safe(result.get("commit"), SHA) is not None
        and proof.get("candidate_sha") == result.get("commit")
        and proof.get("task_id") == active["task_id"]
        and proof.get("repository") == active["repository"]
        and proof.get("branch") == active.get("branch")
        and proof.get("target") == active.get("target")
        and proof.get("base_sha") == active.get("base_sha"))
    if active.get("contract_schema") == 2:
        files = proof.get("files") if isinstance(proof, dict) else None
        syntax_recorded = (syntax_recorded and proof.get("schema") == 2
            and proof.get("contract_sha256") == active.get("contract_sha256")
            and isinstance(files, list) and all(isinstance(f, dict) for f in files)
            and [f.get("path") for f in files] == active.get("targets"))
    elif active.get("contract_schema") is not None or (
            isinstance(proof, dict) and proof.get("schema") == 2):
        syntax_recorded = False
    phase = active["phase"]
    if phase == "review_required" and result.get("state") == "candidate":
        if result.get("exit_confirmed") is not True:
            action = "verify_worker_exit"
        elif syntax_recorded:
            action = "independent_review_and_published_handoff"
        else:
            action = "record_exact_candidate_review"
    elif phase in ("release_intent", "released", "reconcile"):
        action = "reconcile_authority_and_worker"
    else:
        action = "verify_worker_and_preserve_claim"
    return {**_base(phase, action), "task_id": active["task_id"],
            "repository": active["repository"],
            "candidate_sha": _safe(result.get("commit"), SHA),
            "syntax_review_recorded": bool(syntax_recorded),
            "reviewed_target_count": len(active["targets"]) if (
                active.get("contract_schema") == 2 and isinstance(active.get("targets"), list)) else 1,
            "exit_receipt_recorded": result.get("exit_confirmed") is True,
            "attempted": len(doc["attempted"]), "history": len(doc["history"])}


def supervisor(doc):
    if doc is None:
        return {**_base("not_observed", "no_fixture_journal"), "fixture_only": True}
    if (not isinstance(doc, dict) or doc.get("mode") != "development_supervisor_cycle"
            or doc.get("version") != 1 or "pending" not in doc
            or any(not isinstance(doc.get(k), list) for k in ("history", "excluded", "quota_holds"))):
        return {**_base("invalid", "preserve_journal"), "fixture_only": True}
    pending = doc["pending"]
    if pending is not None and (not isinstance(pending, dict)
            or pending.get("coordinator") not in PROVIDERS
            or not _safe(pending.get("task_id"))):
        return {**_base("invalid", "preserve_journal"), "fixture_only": True}
    if any(not isinstance(h, dict) or h.get("agent") not in PROVIDERS
           or h.get("reason") not in ("quota_exhausted", "billing_required")
           for h in doc["quota_holds"]):
        return {**_base("invalid", "preserve_journal"), "fixture_only": True}
    return {**_base("fixture_pending" if pending else "fixture_no_outstanding_record",
                    "fixture_receipt_required" if pending else "fixture_next_tick"),
            "fixture_only": True, "coordinator": pending.get("coordinator") if pending else None,
            "quota_held_providers": sorted({h["agent"] for h in doc["quota_holds"]}),
            "history": len(doc["history"]), "excluded": len(doc["excluded"])}
