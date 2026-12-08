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

from . import orca_capture_review

MAX_BYTES = 8_000_000
MAX_BUNDLE_SECONDS = 600
MAX_CROSS_OBSERVATION_SECONDS = 300
MAX_AGE_SECONDS = 300
SHA = re.compile(r"^[0-9a-f]{40}$")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate evidence key")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("non-finite evidence value")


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
    if (document.get("mode") != "development_lab_preflight"
            or type(document.get("schema")) is not int or document["schema"] != 1
            or document.get("status") != "hold"
            or document.get("production_hold") is not True
            or any(document.get(k) is not False for k in
                   ("dispatch_allowed", "claim_mutation_allowed", "scope_complete",
                    "authority_authenticity_verified"))):
        add("preflight_contract_invalid")

    capture = document.get("capture")
    recomputed = orca_capture_review.review(capture)
    if not isinstance(capture, dict):
        add("included_capture_missing")
    if document.get("orca") != recomputed:
        add("stored_orca_review_mismatch")
    if recomputed["status"] != "structural_checks_passed":
        add("orca_review_requires_attention")

    master = document.get("master")
    master_at = None
    if not isinstance(master, dict) or master.get("status") != "revision_observed":
        add("master_revision_not_observed")
    else:
        sha = master.get("sha")
        counts = [master.get(k) for k in ("supported_tasks", "active_reservations", "approved_tasks")]
        if (set(master)-{"status","sha","supported_tasks","active_reservations","approved_tasks","observed_at","claim_review"}
                or not isinstance(sha, str) or SHA.fullmatch(sha) is None
                or any(type(n) is not int or n < 0 for n in counts)
                or counts[2] != 0):
            add("master_summary_invalid")
        master_at = orca_capture_review._stamp(master.get("observed_at"))
        claim = master.get("claim_review")
        if "claim_review" in master:
            if (not isinstance(claim, dict)
                    or set(claim)!={"mode","status","findings","authenticity_verified","dispatch_allowed","claim_mutation_allowed"}
                    or any(claim.get(k) is not False for k in
                           ("authenticity_verified", "dispatch_allowed", "claim_mutation_allowed"))
                    or claim.get("mode") != "offline_authority_review"
                    or claim.get("status") != "structural_match"
                    or claim.get("findings") != []):
                add("claim_review_requires_attention")

    started = orca_capture_review._stamp(document.get("started_at"))
    completed = orca_capture_review._stamp(document.get("completed_at"))
    orca_at = orca_capture_review._stamp(capture.get("observed_at")) if isinstance(capture, dict) else None
    freshness = "unknown"
    if (started is None or completed is None or orca_at is None
            or not started <= orca_at <= completed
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

    return {
        "mode": "offline_lab_bundle_review",
        "status": "hold",
        "structural_status": "review_required" if findings else "structural_checks_passed",
        "freshness": freshness,
        "findings": findings,
        "orca_findings": recomputed["findings"],
        **({"provider_review":provider_review} if provider_review is not None else {}),
        "authenticity_verified": False,
        "dispatch_allowed": False,
        "claim_mutation_allowed": False,
        "production_hold": True,
    }


def review_file(path, *, now=None):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("bundle exceeds limit")
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                              parse_constant=_reject_constant)
    except (OSError, ValueError, UnicodeError, RecursionError):
        report = review(None, now=now)
        report["findings"].append("bundle_unreadable_or_oversized")
        return report
    report = review(document, now=now)
    report["sha256"] = hashlib.sha256(raw).hexdigest()
    return report
