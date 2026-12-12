"""Bounded local observer: read Orca plus provider inventory, never admit a host.

No master checkout, dispatch selector, queue, provider generation or lifecycle
mutation. Distinct evidence contracts cannot pass the lab bundle reviews.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone
from pathlib import Path

from . import (observation_scope, orca_observe, orca_capture_review,
               lab_provider_probe, lab_provider_review, strict_json, store)

MAX_BYTES = 8_000_000
MAX_SECONDS = 600
MODE = "development_local_observer"
NEGATIVE = ("dispatch_allowed", "claim_mutation_allowed", "lab_admission",
            "scope_complete", "authority_authenticity_verified")
FIELDS = {"schema", "mode", "production_hold", "started_at", "completed_at",
          "orca_capture", "provider_capture", *NEGATIVE}


def observe(*, hostname=None):
    from . import observation_budget
    started = datetime.now(timezone.utc)
    deadline=observation_budget.deadline(MAX_SECONDS)
    salt=secrets.token_bytes(32)
    capture, runtime = orca_observe.inspect(hostname=hostname,
        scope=observation_scope.LOCAL_OBSERVER, _private=True,observation_deadline=deadline,
        identity_salt=salt)
    providers = lab_provider_probe.observe(hostname=hostname,
        scope=observation_scope.LOCAL_OBSERVER, expected_runtime=runtime,observation_deadline=deadline,
        identity_salt=salt)
    closing=orca_observe.confirm_runtime(runtime,salt,hostname=hostname,
        scope=observation_scope.LOCAL_OBSERVER,observation_deadline=deadline)
    try:
        observation_budget.remaining(deadline)
        exhausted=False
    except TimeoutError:
        exhausted=True
    return {"schema": 1, "mode": MODE, "production_hold": True,
            "started_at": started.isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "orca_capture": capture, "provider_capture": providers,"budget_exhausted":exhausted,
            "runtime_closing":closing,
            **dict.fromkeys(NEGATIVE, False)}


def review(doc, *, now=None):
    now = now or datetime.now(timezone.utc)
    findings = []
    if not isinstance(doc, dict):
        doc = {}
    if (not FIELDS <= set(doc) <= FIELDS|{"budget_exhausted","runtime_closing"} or type(doc.get("schema")) is not int
            or doc.get("schema") != 1 or doc.get("mode") != MODE
            or doc.get("production_hold") is not True
            or any(doc.get(k) is not False for k in NEGATIVE)):
        findings.append("local_observer_contract_invalid")
    if "budget_exhausted" in doc:
        if type(doc["budget_exhausted"]) is not bool:
            findings.append("local_observer_contract_invalid")
        elif doc["budget_exhausted"]:
            findings.append("local_monotonic_budget_exhausted")
    capture, providers = doc.get("orca_capture"), doc.get("provider_capture")
    orca = orca_capture_review.review(capture, local_observer=True)
    provider = lab_provider_review.review(providers, now=now, local_observer=True)
    if orca["status"] != "structural_checks_passed":
        findings.append("orca_capture_requires_review")
    if provider["status"] != "structural_checks_passed":
        findings.append("provider_capture_requires_review")
    if provider["capture_runtime_correlation"] != "matched":
        findings.append("local_runtime_correlation_unverified")
    stamp = orca_capture_review._stamp
    start, end = stamp(doc.get("started_at")), stamp(doc.get("completed_at"))
    observed = stamp(capture.get("observed_at")) if isinstance(capture,dict) else None
    ps = stamp(providers.get("started_at")) if isinstance(providers,dict) else None
    pe = stamp(providers.get("completed_at")) if isinstance(providers,dict) else None
    rows = capture.get("observations") if isinstance(capture,dict) else None
    first = stamp(rows[0].get("started_at")) if (isinstance(rows,list) and rows
                                               and isinstance(rows[0],dict)) else None
    freshness = "unknown"
    if (None in (start, first, observed, ps, pe, end)
            or not start <= first <= observed <= ps <= pe <= end
            or (end-start).total_seconds() > MAX_SECONDS):
        findings.append("local_observation_window_invalid")
    elif now.tzinfo is None or end > now:
        findings.append("local_observation_clock_invalid")
    else:
        freshness = "fresh" if (now-end).total_seconds() <= 300 else "historical"
    # Legacy exports remain inspectable. A current composed report may
    # not claim structural continuity without a closing native receipt.
    if "runtime_closing" in doc or "budget_exhausted" in doc:
        from .lab_evidence_review import closing_findings, provider_binding_findings
        findings.extend(closing_findings(doc.get("runtime_closing"),rows,end,pe))
        findings.extend(provider_binding_findings(providers,rows))
    # Only validated, allowlisted provider state is exposed; no raw host
    # name, runtime identity, process identifier, or account value.
    local = providers.get("ollama") if isinstance(providers,dict) else None
    memory = None
    if (isinstance(local,dict) and "ollama_observation_invalid" not in provider["findings"]
            and "provider_observation_contract_invalid" not in provider["findings"]):
        memory = {k: local[k] for k in ("total_mb","available_mb","threshold_mb")}
    return {"schema": 1, "mode": "offline_local_observer_review",
            "status": "hold", "structural_status": "review_required" if findings else "structural_checks_passed",
            "freshness": freshness, "findings": findings, "orca": orca,
            "provider": provider, "memory_mb": memory,
            "production_hold": True, **dict.fromkeys(NEGATIVE, False)}


def review_file(path, *, now=None):
    from .capture_io import review_snapshot
    return review_snapshot(path,MAX_BYTES,lambda doc: review(doc,now=now),
                           failure="local_report_unreadable_or_oversized")
