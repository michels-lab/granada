"""Independent offline review of an exported lab preflight bundle.

The byte fingerprint aids handoff, not authenticity. Nothing here can
authorize a provider, mutate a claim, inspect a machine or launch a worker.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from . import orca_capture_review, strict_json, store

MAX_BYTES = 8_000_000
MAX_BUNDLE_SECONDS = 600
MAX_CROSS_OBSERVATION_SECONDS = 300
MAX_AGE_SECONDS = 300
SHA = re.compile(r"^[0-9a-f]{40}$")
REQUIRED_FIELDS = {"schema","mode","status","started_at","completed_at",
                   "production_hold","scope_complete","dispatch_allowed",
                   "claim_mutation_allowed","authority_authenticity_verified",
                   "orca","master"}
OPTIONAL_FIELDS = {"capture","provider_capture","provider_review","findings","master_advisories","budget_exhausted","runtime_closing"}
PRODUCER_FINDINGS = frozenset(("production_hold","live_dispatch_not_certified",
    "master_not_observed","expected_claim_not_supplied","master_observation_failed",
    "master_legacy_advisory_state_unobserved","master_summary_invalid",
    "claim_review_requires_attention","master_revision_not_observed"))


def master_summary(master):
    """Common producer/reviewer contract; distinguish historical advisories."""
    if not isinstance(master,dict) or master.get("status") != "revision_observed":
        return ["master_revision_not_observed"], []
    common={"status","sha","supported_tasks","approved_tasks","observed_at"}
    disabled={"reservation_mode","legacy_launches_disabled","human_candidates",
              "historical_reservation_records"}
    advisory_fields={"historical_records_status","pending_legacy_transaction"}
    fields=set(master)-{"claim_review"}
    findings, advisories = [], []
    def count(value):
        return type(value) is int and value >= 0
    valid=(isinstance(master.get("sha"),str) and SHA.fullmatch(master["sha"]) is not None
           and count(master.get("supported_tasks")) and type(master.get("approved_tasks")) is int
           and master["approved_tasks"] == 0
           and orca_capture_review._stamp(master.get("observed_at")) is not None)
    current=master.get("reservation_mode") == "disabled"
    if current:
        history=master.get("historical_records_status")
        pending=master.get("pending_legacy_transaction")
        historical=master.get("historical_reservation_records")
        valid=(valid and master.get("legacy_launches_disabled") is True
               and count(master.get("human_candidates"))
               and master["human_candidates"]<=master["supported_tasks"])
        if fields == common | disabled:
            # Already exported historical shape lacks the new advisory
            # bookends. Preserve it; do not pretend they were observed.
            valid=valid and count(historical)
            findings.append("master_legacy_advisory_state_unobserved")
        else:
            valid=(valid and fields == common | disabled | advisory_fields
                   and ((history=="observed" and count(historical))
                        or (history=="review_required" and historical is None))
                   and pending in ("none","present","review_required"))
            if history=="review_required":
                advisories.append("historical_reservation_records_require_review")
            if pending in ("present","review_required"):
                advisories.append("legacy_transaction_requires_review")
    else:
        valid=(valid and fields == common | {"active_reservations"}
               and count(master.get("active_reservations")))
    if not valid:
        findings.append("master_summary_invalid")
    if "claim_review" in master:
        claim=master["claim_review"]
        expected_status="review_required" if current else "structural_match"
        expected_findings=["reservations_disabled"] if current else []
        if (not isinstance(claim,dict)
                or set(claim)!={"mode","status","findings","authenticity_verified","dispatch_allowed","claim_mutation_allowed"}
                or any(claim.get(k) is not False for k in
                       ("authenticity_verified","dispatch_allowed","claim_mutation_allowed"))
                or claim.get("mode")!="offline_authority_review"
                or claim.get("status")!=expected_status or claim.get("findings")!=expected_findings):
            findings.append("claim_review_requires_attention")
        elif current:
            advisories.append("legacy_claim_not_current_authority")
    return findings, advisories


def closing_findings(close, rows, completed, provider_end, master_at=None):
    """Shared structural continuity rule; no raw identity or authority."""
    if (not isinstance(close,dict)
            or set(close)!={"status","started_at","completed_at","runtime_alias"}
            or close.get("status") not in ("matched","changed","unverified","budget_exhausted")
            or (close["status"]!="matched" and close["runtime_alias"] is not None)):
        return ["closing_runtime_contract_invalid"]
    findings=[]
    cs=orca_capture_review._stamp(close["started_at"])
    ce=orca_capture_review._stamp(close["completed_at"])
    if (None in (cs,ce,provider_end,completed) or not provider_end<=cs<=ce<=completed
            or (ce-cs).total_seconds()>20
            or (master_at is not None and master_at>cs)):
        findings.append("closing_runtime_time_invalid")
    last=rows[-1] if isinstance(rows,list) and rows else None
    if (close["status"]!="matched" or not orca_capture_review._alias(close["runtime_alias"])
            or not isinstance(last,dict) or last.get("command")!="status_end"
            or close["runtime_alias"]!=last.get("runtime_alias")):
        findings.append("closing_runtime_continuity_unverified")
    return findings


def provider_binding_findings(provider, rows):
    """A matched flag alone cannot bind a provider export to this bundle."""
    last=rows[-1] if isinstance(rows,list) and rows else None
    alias=provider.get("runtime_alias") if isinstance(provider,dict) else None
    if (not orca_capture_review._alias(alias) or not isinstance(last,dict)
            or last.get("command")!="status_end" or alias!=last.get("runtime_alias")):
        return ["provider_runtime_alias_unverified"]
    return []


def review(document, *, now=None):
    now = now or datetime.now(timezone.utc)
    findings = []
    def add(reason):
        if reason not in findings:
            findings.append(reason)

    if not isinstance(document, dict):
        document = {}
        add("invalid_preflight")
    if now.tzinfo is None:
        add("review_clock_invalid")
    if (not REQUIRED_FIELDS <= set(document) <= REQUIRED_FIELDS | OPTIONAL_FIELDS
            or document.get("mode") != "development_lab_preflight"
            or type(document.get("schema")) is not int or document["schema"] != 1
            or document.get("status") != "hold"
            or document.get("production_hold") is not True
            or any(document.get(k) is not False for k in
                   ("dispatch_allowed", "claim_mutation_allowed", "scope_complete",
                    "authority_authenticity_verified"))):
        add("preflight_contract_invalid")

    if "budget_exhausted" in document:
        if type(document["budget_exhausted"]) is not bool:
            add("preflight_contract_invalid")
        elif document["budget_exhausted"]:
            add("preflight_monotonic_budget_exhausted")

    capture = document.get("capture")
    recomputed = orca_capture_review.review(capture)
    if not isinstance(capture, dict):
        add("included_capture_missing")
    if document.get("orca") != recomputed:
        add("stored_orca_review_mismatch")
    if recomputed["status"] != "structural_checks_passed":
        add("orca_review_requires_attention")

    master = document.get("master")
    master_findings, advisories = master_summary(master)
    for reason in master_findings:
        add(reason)
    # Older exported shapes may omit these advisory projections. If present,
    # they cannot contain unreviewed data or contradict the independent
    # structural checks. Do not echo input findings or private values.
    if "findings" in document:
        saved = document["findings"]
        expected = ["production_hold","live_dispatch_not_certified"]
        if isinstance(master,dict) and master.get("status")=="revision_observed":
            if master.get("reservation_mode")!="disabled" and "claim_review" not in master:
                expected.append("expected_claim_not_supplied")
            expected.extend(master_findings)
        elif isinstance(master,dict) and master.get("status")=="not_requested":
            expected.append("master_not_observed")
        else:
            expected.append("master_observation_failed")
        if (not isinstance(saved,list) or
                any(not isinstance(v,str) or v not in PRODUCER_FINDINGS for v in saved)
                or saved != expected):
            add("stored_preflight_findings_mismatch")
    if "master_advisories" in document and document["master_advisories"]!=advisories:
        add("stored_master_advisories_mismatch")
    master_at = (orca_capture_review._stamp(master.get("observed_at"))
                 if isinstance(master,dict) and master.get("status")=="revision_observed" else None)

    started = orca_capture_review._stamp(document.get("started_at"))
    completed = orca_capture_review._stamp(document.get("completed_at"))
    orca_at = orca_capture_review._stamp(capture.get("observed_at")) if isinstance(capture, dict) else None
    rows = capture.get("observations") if isinstance(capture,dict) else None
    first = orca_capture_review._stamp(rows[0].get("started_at")) if (
        isinstance(rows,list) and rows and isinstance(rows[0],dict)) else None
    freshness = "unknown"
    if (None in (started,first,completed,orca_at)
            or not started <= first <= orca_at <= completed
            or (completed-started).total_seconds() > MAX_BUNDLE_SECONDS):
        add("preflight_time_window_invalid")
    elif now.tzinfo is not None:
        age = (now-completed).total_seconds()
        if age < 0:
            freshness = "future"
            add("preflight_time_in_future")
        else:
            freshness = "fresh" if age <= MAX_AGE_SECONDS else "historical"
        if (master_at is None or not orca_at <= master_at <= completed
                or (master_at-orca_at).total_seconds() > MAX_CROSS_OBSERVATION_SECONDS):
            add("master_orca_time_correlation_unverified")

    # Optional provider evidence is recomputed, not trusted as a stored
    # readiness verdict. It remains independent of Orca/master authority.
    provider_review=None
    if "provider_capture" in document or "provider_review" in document:
        from . import lab_provider_review
        provider_review=lab_provider_review.review(document.get("provider_capture"),now=now)
        saved=document.get("provider_review")
        # Freshness can legitimately age between export and offline review.
        if (not isinstance(saved,dict) or
                {k:v for k,v in saved.items() if k!="freshness"}!=
                {k:v for k,v in provider_review.items() if k!="freshness"}):
            add("stored_provider_review_mismatch")
        if provider_review["capture_runtime_correlation"]!="matched":
            add("provider_runtime_not_correlated_to_capture")
        if provider_review["status"]!="structural_checks_passed":
            add("provider_review_requires_attention")
        provider_doc=document.get("provider_capture")
        if isinstance(provider_doc,dict):
            pstart=lab_provider_review._stamp(provider_doc.get("started_at"))
            pend=lab_provider_review._stamp(provider_doc.get("completed_at"))
            if (started is None or completed is None or orca_at is None
                    or pstart is None or pend is None or master_at is None
                    or not started<=orca_at<=pstart<=pend<=master_at<=completed):
                add("provider_bundle_time_correlation_unverified")
        else:
            add("provider_bundle_time_correlation_unverified")

    # Current composed evidence must close after all required observations.
    if "runtime_closing" in document or ("budget_exhausted" in document and "provider_capture" in document):
        provider_doc=document.get("provider_capture")
        pe=(orca_capture_review._stamp(provider_doc.get("completed_at"))
            if isinstance(provider_doc,dict) else None)
        for reason in closing_findings(document.get("runtime_closing"), rows,
                                       completed, pe, master_at)+provider_binding_findings(provider_doc,rows):
            add(reason)

    return {
        "mode": "offline_lab_bundle_review",
        "status": "hold",
        "structural_status": "review_required" if findings else "structural_checks_passed",
        "freshness": freshness,
        "findings": findings,
        **({"master_advisories":advisories} if advisories else {}),
        "orca_findings": recomputed["findings"],
        **({"provider_review":provider_review} if provider_review is not None else {}),
        "authenticity_verified": False,
        "dispatch_allowed": False,
        "claim_mutation_allowed": False,
        "production_hold": True,
    }


def review_file(path, *, now=None):
    from .capture_io import review_snapshot
    return review_snapshot(path, MAX_BYTES, lambda doc: review(doc,now=now),
                           failure="bundle_unreadable_or_oversized")
