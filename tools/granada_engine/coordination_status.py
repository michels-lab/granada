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
    from .cluster_cycle import validate_journal
    from .cluster import ClusterError
    try:
        validate_journal(doc)
    except (ClusterError, ValueError, TypeError, KeyError, RecursionError):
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
    from . import supervisor_cycle, supervisor as planner
    if doc is None:
        return {**_base("not_observed", "no_fixture_journal"), "fixture_only": True}
    try:
        supervisor_cycle.validate(doc)
    except (planner.SupervisorError, TypeError, KeyError, RecursionError):
        return {**_base("invalid", "preserve_journal"), "fixture_only": True}
    from . import supervisor_intent, store
    try:
        normalized_bytes=len(store._json_bytes(doc))
    except (ValueError,TypeError,RecursionError):
        return {**_base("invalid","preserve_journal"),"fixture_only":True}
    pending = doc["pending"]
    accepted = pending is not None and pending.get("status") == "accepted"
    state = ("fixture_accepted" if accepted else "fixture_pending" if pending else
             "fixture_no_outstanding_record")
    held=doc.get("capacity_review_required") is True
    action = ("fixture_exit_reconciliation_required" if accepted else
              "fixture_receipt_required" if pending else
              "fixture_capacity_review_required" if held else "fixture_next_tick")
    return {**_base(state, action), "fixture_only": True,
            "coordinator": pending.get("coordinator") if pending else None,
            "capacity_review_required":held,
            "quota_held_providers": sorted({h["agent"] for h in doc["quota_holds"]}),
            "provider_holds": [{"agent": agent, "reasons": sorted({h["reason"] for h in doc["quota_holds"]
                                                                  if h["agent"] == agent})}
                               for agent in sorted({h["agent"] for h in doc["quota_holds"]})],
            "account_edge_count": len(doc.get("account_edges", [])),
            "account_edge_history_present": "account_edges" in doc,
            "history": len(doc["history"]), "excluded": len(doc["excluded"]),
            "journal_capacity":{"normalized_bytes":normalized_bytes,
                "byte_limit":supervisor_intent.MAX_JOURNAL_BYTES,
                "history_remaining":supervisor_cycle.LIMIT-len(doc["history"]),
                "exclusion_remaining":supervisor_cycle.LIMIT-len(doc["excluded"]),
                "quota_hold_remaining":supervisor_cycle.LIMIT-len(doc["quota_holds"]),
                "account_edge_remaining":supervisor_cycle.LIMIT-len(doc.get("account_edges",[])),
                "pending_terminal_capacity":(supervisor_cycle._terminal_headroom(doc,pending)
                    if pending is not None else None),
                "new_admission_verified":False},
            "exit_confirmed": False, "historical_only": True}


def request_watch(doc):
    """Project only fixed, non-authoritative historical watch information."""
    from . import orca_request_watch as watch
    if doc is None:
        return _base("not_observed", "inspect_existing_journal")
    invalid = _base("invalid", "preserve_journal")
    try:
        watch.validate(doc)
    except (ValueError,TypeError,KeyError,RecursionError):
        return invalid
    if doc["quarantined"]:
        state,action="watch_quarantined","preserve_journal"
    elif doc["exit_seen"]:
        state,action="watch_exit_review","verify_worker_exit"
    elif "pending_exit_tick" in doc:
        state,action="watch_exit_awaiting_request_completion","observe_existing_request"
    elif not doc["history"]:
        state,action="not_observed","inspect_existing_journal"
    else:
        state,action="watch_observation_recorded","verify_runtime_and_authority"
    return {**_base(state,action),"ticks":doc["ticks"],
            "last_state":doc["history"][-1]["state"] if doc["history"] else None,
            "last_liveness":doc["history"][-1]["liveness"] if doc["history"] else None,
            "public_custody_anchor_present":doc.get("custody_digest") is not None,
            "native_request_completion_recorded":doc["completed_seen"],
            "exit_observed_awaiting_request_completion":("pending_exit_tick" in doc
                and not doc["exit_seen"] and not doc["quarantined"]),
            "historical_only":True,"exit_confirmed":False,"selector_binding_verified":False,
            "provider_root_verified":False,"os_identity_verified":False}


def request_campaign(doc):
    """Read-only campaign summary, no manifest fingerprint or slot identifiers."""
    from . import orca_campaign_watch as campaign
    from . import orca_request_watch as watch
    if doc is None:
        return _base("not_observed","inspect_existing_journal")
    invalid=_base("invalid","preserve_journal")
    try:
        campaign.validate(doc)
    except (ValueError,TypeError,KeyError,RecursionError):
        return invalid
    slots=[{"slot":i+1,"state":row["state"],"ticks":row["ticks"]}
           for i,row in enumerate(doc["slots"])]
    all_held=all(row["state"] in campaign.TERMINAL for row in slots)
    return {**_base("campaign_held" if all_held else "campaign_history",
                    "preserve_journal" if all_held else "verify_runtime_and_authority"),
            "slots":slots,"total_attempts":doc["steps"],"historical_only":True,
            "sample_checkpoint_pending":doc.get("inflight") is not None,
            "exit_confirmed":False,"manifest_binding_verified":False,
            "slot_journals_verified":False}


def request_campaign_snapshot(directory):
    """Bounded historical inventory check without a private manifest or writes."""
    from pathlib import Path
    from . import runtime_journals as j, orca_campaign_watch as campaign, strict_json, store
    root=Path(directory)
    doc=None
    raw=None
    result=request_campaign(None)
    try:
        if (not root.is_absolute() or ".." in root.parts
                or any(p.is_symlink() or getattr(p,"is_junction",lambda:False)()
                       for p in (root,*root.parents))):
            raise ValueError("unsafe campaign directory")
        names=j.slot_inventory(root)
        directory=j._directory_generation(root)
        summary=store.retain_state(root/j.CAMPAIGN,j.byte_limit(j.CAMPAIGN))
        raw=summary[0]
        if raw is None:
            if names:
                raise ValueError("orphaned campaign slot")
            j.verify_generation(root,(directory,names,{j.CAMPAIGN:summary}))
            return result
        doc=strict_json.loads(raw.decode("utf-8"))
        campaign.validate(doc)
        result=request_campaign(doc)
        if j.slot_inventory(root,len(doc["slots"]))!=names:
            raise ValueError("campaign membership changed")
        retained={j.CAMPAIGN:summary}
        docs={j.CAMPAIGN:doc}
        for name in sorted(names):
            retained[name]=store.retain_state(root/name,j.byte_limit(name))
            data=retained[name][0]
            if data is None:
                raise ValueError("slot disappeared")
            observed=strict_json.loads(data.decode("utf-8"))
            j.validate(name,observed)
            docs[name]=observed
        j.validate_set(docs)
        j.verify_generation(root,(directory,names,retained))
        intent=doc.get("inflight")
        result.update(slot_structure_verified=True, inventory_bookends_match=True,
                      checkpoint_proof="not_pending")
        if intent is not None:
            saved=docs.get(j.SLOTS[intent["slot"]])
            proof="sealed_pending" if campaign._matches_checkpoint(intent,saved) else "baseline_only"
            result.update(state="campaign_checkpoint_pending",
                          next_action="review_pending_sample",checkpoint_proof=proof)
        j.verify_generation(root,(directory,names,retained))
        return result
    except (OSError,ValueError,TypeError,KeyError,RecursionError,RuntimeError):
        # A malformed summary remains invalid; a valid summary cannot mask
        # missing, extra, aliased, changing or divergent individual records.
        state="invalid" if raw is not None and result["state"]=="not_observed" else "campaign_integrity_review"
        if result["state"]=="invalid":
            state="invalid"
        return {**result,**_base(state,"preserve_journal"),
                "slot_structure_verified":False,"inventory_bookends_match":False,
                "checkpoint_proof":"unavailable","slot_journals_verified":False,
                "manifest_binding_verified":False,"historical_only":True}


def provider_observation(doc):
    """Project only reviewed local inventory; never display quota as ready."""
    from . import lab_provider_review
    if doc is None:
        return _base("not_observed","inspect_existing_journal")
    result=lab_provider_review.review(doc)
    invalid={"provider_observation_contract_invalid","observation_time_invalid",
             "observation_time_in_future","native_agent_inventory_invalid",
             "ollama_observation_invalid","provider_runtime_correlation_invalid","provider_runtime_alias_invalid"}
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
                              "preflight_time_in_future","review_clock_invalid",
                              "preflight_monotonic_budget_exhausted","closing_runtime_contract_invalid",
                              "closing_runtime_time_invalid"}):
        return _base("invalid","preserve_lab_evidence")
    categories=[]
    orca_ok=not findings.intersection({"included_capture_missing",
                "stored_orca_review_mismatch","orca_review_requires_attention",
                "closing_runtime_continuity_unverified"})
    master_ok=not findings.intersection({"master_revision_not_observed",
                "master_summary_invalid","master_orca_time_correlation_unverified",
                "master_legacy_advisory_state_unobserved","claim_review_requires_attention"})
    provider=result.get("provider_review")
    provider_ok=provider is not None and not findings.intersection({
                "stored_provider_review_mismatch","provider_runtime_not_correlated_to_capture",
                "provider_review_requires_attention","provider_bundle_time_correlation_unverified",
                "provider_runtime_alias_unverified"})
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
            "master_advisories":[code for code in result.get("master_advisories",[]) if code in (
                "historical_reservation_records_require_review","legacy_transaction_requires_review",
                "legacy_claim_not_current_authority")],
            "orca_structural_checks":orca_ok,"master_structural_checks":master_ok,
            "provider_structural_checks":provider_ok,"historical_only":True,
            "authenticity_verified":False,"owner_acceptance":False}
