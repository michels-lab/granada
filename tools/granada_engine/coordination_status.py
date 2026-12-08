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


def request_watch(doc):
    """Project only fixed, non-authoritative historical watch information."""
    from . import orca_request_watch as watch
    if doc is None:
        return _base("not_observed", "inspect_existing_journal")
    invalid = _base("invalid", "preserve_journal")
    if (not isinstance(doc,dict) or type(doc.get("schema")) is not int or doc["schema"]!=1
            or type(doc.get("ticks")) is not int or not 0<=doc["ticks"]<=10**9
            or not isinstance(doc.get("history"),list)
            or len(doc["history"])!=min(doc["ticks"],watch.MAX_HISTORY)
            or not watch._hash(doc.get("selector_digest")) or not watch._hash(doc.get("salt"))
            or type(doc.get("quarantined")) is not bool or type(doc.get("exit_seen")) is not bool
            or type(doc.get("completed_seen")) is not bool
            or (doc.get("dispatch_digest") is not None and not watch._hash(doc["dispatch_digest"]))
            or ((doc["completed_seen"] or doc["exit_seen"]) and doc.get("dispatch_digest") is None)):
        return invalid
    allowed={"correlated","review_required","identity_conflict","exit_review_required","authority_review_required"}
    for i,row in enumerate(doc["history"],doc["ticks"]-len(doc["history"])+1):
        if (not isinstance(row,dict) or row.get("tick")!=i or row.get("state") not in watch.STATES
                or row.get("liveness") not in watch.LIVENESS or type(row.get("binding")) is not bool
                or row.get("status") not in allowed):
            return invalid
        if row["status"]=="exit_review_required" and not doc["exit_seen"]:
            return invalid
        if row["status"] in ("identity_conflict","authority_review_required") and not doc["quarantined"]:
            return invalid
        if row["binding"] and row["state"]=="completed" and not doc["completed_seen"]:
            return invalid
    if doc["quarantined"]:
        state,action="watch_quarantined","preserve_journal"
    elif doc["exit_seen"]:
        state,action="watch_exit_review","verify_worker_exit"
    elif not doc["history"]:
        state,action="not_observed","inspect_existing_journal"
    else:
        state,action="watch_observation_recorded","verify_runtime_and_authority"
    return {**_base(state,action),"ticks":doc["ticks"],
            "last_state":doc["history"][-1]["state"] if doc["history"] else None,
            "historical_only":True,"exit_confirmed":False}


def request_campaign(doc):
    """Read-only campaign summary, no manifest fingerprint or slot identifiers."""
    from . import orca_campaign_watch as campaign
    from . import orca_request_watch as watch
    if doc is None:
        return _base("not_observed","inspect_existing_journal")
    invalid=_base("invalid","preserve_journal")
    if (not isinstance(doc,dict) or set(doc)!={"schema","fingerprint","cursor","steps","slots"}
            or not isinstance(doc.get("slots"),list)
            or not 1<=len(doc["slots"])<=campaign.MAX_ENTRIES
            or not watch._hash(doc.get("fingerprint"))
            or type(doc.get("schema")) is not int or doc["schema"]!=1
            or type(doc.get("cursor")) is not int or not 0<=doc["cursor"]<len(doc["slots"])
            or type(doc.get("steps")) is not int or not 0<=doc["steps"]<=10**9):
        return invalid
    slots=[]
    for i,row in enumerate(doc["slots"]):
        if (not isinstance(row,dict) or set(row)!={"state","ticks"}
                or not isinstance(row["state"],str) or row["state"] not in campaign.STATES
                or type(row["ticks"]) is not int or not 0<=row["ticks"]<=10**9
                or (row["state"]=="unobserved" and row["ticks"])):
            return invalid
        slots.append({"slot":i+1,"state":row["state"],"ticks":row["ticks"]})
    all_held=all(row["state"] in campaign.TERMINAL for row in slots)
    return {**_base("campaign_held" if all_held else "campaign_history",
                    "preserve_journal" if all_held else "verify_runtime_and_authority"),
            "slots":slots,"total_attempts":doc["steps"],"historical_only":True,
            "exit_confirmed":False}


def provider_observation(doc):
    """Project only reviewed local inventory; never display quota as ready."""
    from . import lab_provider_review
    if doc is None:
        return _base("not_observed","inspect_existing_journal")
    result=lab_provider_review.review(doc)
    invalid={"provider_observation_contract_invalid","observation_time_invalid",
             "observation_time_in_future","native_agent_inventory_invalid",
             "ollama_observation_invalid","provider_runtime_correlation_invalid"}
    if invalid.intersection(result["findings"]):
        return _base("invalid","preserve_journal")
    return {**_base("provider_observation","verify_runtime_and_authority"),
            "freshness":result["freshness"],"providers":result["providers"],
            "local_state":result["local_state"],"entitlement_verified":False,
            "coordinator_verified":False,"historical_only":True}


def lab_bundle(doc, *, now=None):
    """Independently review saved combined evidence; no runtime calls."""
    from . import lab_evidence_review
    if doc is None:
        return _base("not_observed","capture_lab_evidence")
    result=lab_evidence_review.review(doc,now=now)
    findings=set(result["findings"])
    orca_findings=set(result["orca_findings"])
    if findings.intersection({"preflight_contract_invalid","preflight_time_window_invalid",
                              "preflight_time_in_future","review_clock_invalid"}):
        return _base("invalid","preserve_lab_evidence")
    categories=[]
    orca_ok=not findings.intersection({"included_capture_missing",
                "stored_orca_review_mismatch","orca_review_requires_attention"})
    master_ok=not findings.intersection({"master_revision_not_observed",
                "master_summary_invalid","master_orca_time_correlation_unverified",
                "claim_review_requires_attention"})
    provider=result.get("provider_review")
    provider_ok=provider is not None and not findings.intersection({
                "stored_provider_review_mismatch","provider_runtime_not_correlated_to_capture",
                "provider_review_requires_attention","provider_bundle_time_correlation_unverified"})
    if not orca_ok:
        categories.append("runtime_capture_review")
    if "live_worker_reported" in orca_findings:
        categories.append("preserve_live_workers")
    if "worker_liveness_unverified" in orca_findings:
        categories.append("worker_liveness_review")
    if not master_ok:
        categories.append("master_authority_review")
    if not provider_ok:
        categories.append("provider_capture_missing" if provider is None else "provider_capture_review")
    if result["freshness"]!="fresh":
        categories.append("recapture_required")
    state="lab_evidence_review_required" if categories or findings else "lab_evidence_structural_only"
    return {**_base(state,"preserve_lab_evidence" if categories or findings else
                    "independent_runtime_acceptance"),
            "freshness":result["freshness"],"review_categories":categories,
            "orca_structural_checks":orca_ok,"master_structural_checks":master_ok,
            "provider_structural_checks":provider_ok,"historical_only":True,
            "authenticity_verified":False,"owner_acceptance":False}
