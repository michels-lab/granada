"""Lab-only read-only integration preflight.

Collects sanitized Orca diagnostics and a commit-pinned master snapshot.
No agent, task, claim, scheduler, checkout or push is performed. Git fetch
does update local object/ref metadata in the explicitly selected clone.
A successful report is still not permission to dispatch.
"""
from __future__ import annotations

import json
import re
import secrets
import socket
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import authority_review, master_bridge, orca_capture_review, orca_observe, strict_json, store
from .supervisor import LAB

SHA = re.compile(r"^[0-9a-f]{40}$")
REF = "refs/heads/main"
MAX_DOC_BYTES = 16_000_000
MAX_EXPECTED_BYTES = 32_000


class PreflightError(ValueError):
    pass


def _remote_head(checkout):
    raw = checkout.git("ls-remote", "--exit-code", "origin", REF)
    fields = raw.split()
    if len(fields) != 2 or fields[1] != REF or not SHA.fullmatch(fields[0]):
        raise PreflightError("master_head_unverified")
    return fields[0]


def _read_doc(checkout, sha, path):
    raw = checkout.git("show", sha + ":" + path)
    if len(raw.encode("utf-8")) > MAX_DOC_BYTES:
        raise PreflightError("master_document_too_large")
    result = strict_json.loads(raw)
    if not isinstance(result, dict):
        raise PreflightError("master_document_invalid")
    return result


def _pending_status(checkout):
    try:
        return "present" if checkout.pending_transaction() is not None else "none"
    except master_bridge.BridgeError:
        return "review_required"


def _capture_documents_locked(checkout, *, fetch=True):
    """Single revision-pinned document acquisition for all authority readers.

    Caller owns the short local Git transaction lock. This never resets,
    checks out, reconciles or publishes a mutation.
    """
    origin=checkout.verify_origin()
    if fetch:
        start = _remote_head(checkout)
        checkout.git("fetch", "--no-tags", "--no-recurse-submodules", "origin", REF)
        if checkout.git("rev-parse", "--verify", "FETCH_HEAD") != start:
            raise PreflightError("master_changed_during_fetch")
    else:
        start = checkout.git("rev-parse", "--verify", "refs/remotes/origin/main")
    if not isinstance(start, str) or not SHA.fullmatch(start):
        raise PreflightError("master_head_unverified")
    queue, claims, registry, handoffs = (
        _read_doc(checkout, start, path) for path in
        (master_bridge.QUEUE, master_bridge.CLAIMS, master_bridge.APPS, master_bridge.HANDOFFS))
    if fetch and _remote_head(checkout) != start:
        raise PreflightError("master_changed_during_capture")
    if checkout.verify_origin()!=origin:
        raise PreflightError("master_origin_changed_during_capture")
    return dict(authority=master_bridge.MASTER, ref=REF, fresh_fetch=fetch,
                observed_at=datetime.now(timezone.utc).isoformat(), sha=start,
                queue=queue, claims=claims, registry=registry, handoffs=handoffs)


def authority_snapshot(checkout, *, development=False):
    """Read one authority revision; historical mutation journals are advisory
    only for development inspection, never for legacy runtime reconciliation.
    """
    with checkout.transaction():
        return _authority_snapshot_locked(checkout, development=development)


def _authority_snapshot_locked(checkout, *, development=False):
    if development:
        before = _pending_status(checkout)
    else:
        if checkout.pending_transaction() is not None:
            raise PreflightError("master_transaction_unresolved")
        before = "none"
    snap = _capture_documents_locked(checkout)
    if development:
        after = _pending_status(checkout)
        states = {before, after}
        snap["pending_legacy_transaction"] = ("review_required" if "review_required" in states
                                               else "present" if "present" in states else "none")
    elif checkout.pending_transaction() is not None:
        raise PreflightError("master_transaction_unresolved")
    queue, claims, registry, handoffs = (snap[k] for k in ("queue","claims","registry","handoffs"))
    master_bridge.index_items(queue)
    if not development or claims.get("reservation_mode") != "disabled":
        master_bridge.validate_claims(claims)
    if (registry.get("version") != 2 or
            registry.get("authority_repository") != master_bridge.MASTER or
            not isinstance(registry.get("projects"), list) or
            handoffs.get("version") != 1 or
            not isinstance(handoffs.get("latest"), dict)):
        raise PreflightError("master_document_invalid")
    return snap


def read_expected(path):
    # The same independent, single-link, bounded snapshot reader as saved
    # evidence prevents following an alias or accepting changed bytes.
    try:
        data = store.read_existing_bytes(Path(path), MAX_EXPECTED_BYTES)
        doc = strict_json.loads(data.decode("utf-8"))
    except (OSError, ValueError, TypeError, RecursionError):
        raise PreflightError("expected_claim_unreadable_or_unsafe") from None
    if not isinstance(doc, dict):
        raise PreflightError("expected_claim_invalid")
    return doc


def save_capture(path, report):
    """Create a new UTF-8 report only; never overwrite an existing file."""
    if not isinstance(report, dict) or report.get("dispatch_allowed") is not False:
        raise PreflightError("unsafe_capture_report")
    from .capture_io import publish
    publish(path,report)


def run(*, master_checkout=None, expected=None, dispatch_ids=(), include_capture=False,
        hostname=None, include_providers=False):
    """Return fixed reason codes; preserve all live/manual workers."""
    host = (hostname or socket.gethostname()).casefold()
    if host != LAB:
        raise PreflightError("lab_host_required")
    from . import observation_budget
    from .lab_evidence_review import MAX_BUNDLE_SECONDS
    deadline=observation_budget.deadline(MAX_BUNDLE_SECONDS)
    result = dict(mode="development_lab_preflight", schema=1, status="hold",
                  started_at=datetime.now(timezone.utc).isoformat(),
                  dispatch_allowed=False, claim_mutation_allowed=False,
                  production_hold=True, scope_complete=False,
                  authority_authenticity_verified=False,
                  master={"status": "not_requested"},
                  findings=["production_hold", "live_dispatch_not_certified"])
    def finish():
        if include_providers:
            result["runtime_closing"]=orca_observe.confirm_runtime(runtime,correlation_salt,
                                 hostname=host,observation_deadline=deadline)
        result["completed_at"]=datetime.now(timezone.utc).isoformat()
        try:
            observation_budget.remaining(deadline)
            result["budget_exhausted"]=False
        except TimeoutError:
            result["budget_exhausted"]=True
        return result

    if expected is not None and master_checkout is None:
        raise PreflightError("expected_claim_requires_master_checkout")
    if include_providers and not include_capture:
        # A correlated provider report without the primary capture cannot
        # be independently reviewed. Never silently expose extra evidence.
        raise PreflightError("provider_observation_requires_included_capture")
    # The collector enforces read-only commands and lab host independently.
    if include_providers:
        correlation_salt=secrets.token_bytes(32)
        capture, runtime = orca_observe.inspect(dispatch_ids=dispatch_ids,hostname=host,_private=True,
                                                observation_deadline=deadline,identity_salt=correlation_salt)
    else:
        capture = orca_observe.inspect(dispatch_ids=dispatch_ids, hostname=host,
                                       observation_deadline=deadline)
    review = orca_capture_review.review(capture)
    result["orca"] = review
    if include_capture:
        result["capture"] = capture
    if include_providers:
        from . import lab_provider_probe, lab_provider_review
        providers=lab_provider_probe.observe(hostname=host,expected_runtime=runtime,
                                             observation_deadline=deadline,identity_salt=correlation_salt)
        result["provider_capture"]=providers
        result["provider_review"]=lab_provider_review.review(providers)
    if master_checkout is None:
        result["findings"].append("master_not_observed")
        return finish()
    try:
        observation_budget.remaining(deadline)
        checkout = master_bridge.MasterCheckout(master_checkout,observation_deadline=deadline)
        snapshot = authority_snapshot(checkout, development=True)
        observation_budget.remaining(deadline)
        # Current reservation-free authority is read-only. Legacy
        # transactions remain advisory; never reconcile or adopt them.
        if snapshot["claims"].get("reservation_mode") == "disabled":
            from .development_plan import project
            plan = project(snapshot["queue"], snapshot["claims"], snapshot["registry"], snapshot["handoffs"])
            master = dict(status="revision_observed", sha=snapshot["sha"],
                          observed_at=snapshot["observed_at"],
                          supported_tasks=len(plan["tasks"]),
                          human_candidates=sum(row["human_candidate"] for row in plan["tasks"]),
                          historical_reservation_records=plan["historical_records_count"],
                          historical_records_status=plan["historical_records_status"],
                          pending_legacy_transaction=snapshot["pending_legacy_transaction"],
                          reservation_mode="disabled", legacy_launches_disabled=True,
                          approved_tasks=0)
        else:
            # Preserve strict legacy semantics for historical authority.
            if snapshot["pending_legacy_transaction"] != "none":
                raise PreflightError("master_transaction_unresolved")
            claims = master_bridge.validate_claims(snapshot["claims"])
            rows = master_bridge.plan(snapshot["queue"], snapshot["claims"],
                                      snapshot["registry"], approved=())
            master = dict(status="revision_observed", sha=snapshot["sha"],
                          observed_at=snapshot["observed_at"],
                          supported_tasks=len(rows), active_reservations=len(claims),
                          approved_tasks=0)
        if expected is not None:
            master["claim_review"] = authority_review.review(expected, snapshot)
        elif master.get("reservation_mode") != "disabled":
            result["findings"].append("expected_claim_not_supplied")
        from .lab_evidence_review import master_summary
        structural, advisory = master_summary(master)
        if "master_summary_invalid" in structural:
            raise PreflightError("master_document_invalid")
        result["findings"].extend(structural)
        if advisory:
            result["master_advisories"] = advisory
        result["master"] = master
    except PreflightError as exc:
        # Only internally generated, fixed strings reach this branch.
        result["master"] = {"status": "hold", "reason": str(exc)}
        result["findings"].append("master_observation_failed")
    except (master_bridge.BridgeError, OSError, ValueError, TypeError,
            AttributeError, RecursionError, subprocess.SubprocessError):
        result["master"] = {"status": "hold", "reason": "master_observation_unavailable"}
        result["findings"].append("master_observation_failed")
    return finish()
