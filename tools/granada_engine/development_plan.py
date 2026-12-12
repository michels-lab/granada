"""Read-only development backlog under the owner's reservation-free policy.

No claim grants permission, no row is dispatch-eligible, no worker is probed.
A candidate is a prompt for human/chat live-Git inspection, not authority to
write or execute. Historical observations are retained as advisory counts.
"""
from __future__ import annotations

import re
import hashlib
import json
from . import master_bridge as bridge, product_policy

SHA = re.compile(r"^[0-9a-f]{40}$")
TASK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,179}$")
GRANADA = "michels-lab/granada"


def independent_batch(rows, *, limit=3):
    """Pick one highest-priority advisory task per repository.

    This is a bounded development review batch, not a scheduler, lease, or
    assignment to any live agent. Existing evidence is reviewed rather than
    silently starting duplicate work. All candidates still require live Git.
    """
    if type(limit) is not int or not 1 <= limit <= 6:
        raise bridge.BridgeError("invalid development batch limit")
    selected, deferred, seen = [], [], set()
    for row in sorted(rows, key=lambda item: (bridge.PRIORITY.get(item["priority"], 9), item["id"])):
        if not row["human_candidate"]:
            continue
        repo = row["repository"].casefold()
        item = {"id": row["id"], "repository": row["repository"], "priority": row["priority"],
                "next_action": "review_existing_evidence" if row["existing_evidence_review"] else "inspect_live_git",
                "dispatch_allowed": False, "write_authorization": False}
        if repo in seen:
            deferred.append({**item, "reason": "same_repository_serialization"})
        elif len(selected) == limit:
            deferred.append({**item, "reason": "batch_capacity"})
        else:
            selected.append(item)
            seen.add(repo)
    return {"limit": limit, "selected": selected, "deferred": deferred,
            "actual_concurrent_writes_verified": False, "reservation_required": False,
            "dispatch_allowed": False, "write_authorization": False}


def index_handoffs(handoffs):
    """Reconstruct canonical latest records from the append-only master log.

    A valid historical ID is not enough: a stale or missing latest pointer
    could turn a completed task back into duplicate implementation.
    """
    if (not isinstance(handoffs,dict) or type(handoffs.get("version")) is not int
            or handoffs["version"]!=1 or not isinstance(handoffs.get("history"),list)
            or not isinstance(handoffs.get("latest"),dict)):
        raise bridge.BridgeError("invalid handoff inventory")
    history_ids=set()
    latest={}
    for row in handoffs["history"]:
        if (not isinstance(row,dict) or not isinstance(row.get("handoff_id"),str)
                or not row["handoff_id"].strip() or not isinstance(row.get("task_id"),str)
                or not row["task_id"].strip() or not isinstance(row.get("repository"),str)
                or not product_policy.REPO.fullmatch(row["repository"])):
            raise bridge.BridgeError("invalid historical handoff")
        ident,task=row["handoff_id"],row["task_id"]
        if ident in history_ids:
            raise bridge.BridgeError("duplicate historical handoff")
        if task in latest and latest[task]["repository"]!=row["repository"]:
            raise bridge.BridgeError("historical handoff repository identity changed")
        history_ids.add(ident)
        latest[task]=row
    if handoffs["latest"]!=latest:
        raise bridge.BridgeError("latest handoff does not match final history record")
    return latest


# The queue is a generated projection, not an alternative closure ledger.
# next_owner is intentionally excluded: the current master generator may
# normalize that advisory field without changing the historical handoff.
HANDOFF_SUMMARY_FIELDS = ("status", "evidence_status", "branch", "commits",
                          "validations", "areas_changed")


def _handoff_evidence(row):
    """Classify the retained evidence, not a permission or actual Git state."""
    if row is None:
        return None
    if row.get("status") == "completed" or row.get("evidence_status") == "verified":
        return "retained_completed_or_verified_evidence"
    if row.get("status") != "released" or row.get("evidence_status") != "blocked":
        return "handoff_disposition_unverified"
    for key in ("commits", "validations", "areas_changed"):
        if key not in row:
            # Historical schemas may omit areas_changed, but a missing
            # commit or validation inventory is not proof of no effect.
            if key == "areas_changed":
                continue
            return "handoff_effects_unverified"
        values=row[key]
        if not isinstance(values,list) or any(not isinstance(v,str) or not v.strip() for v in values):
            return "handoff_effects_unverified"
        if key=="commits" and any(not SHA.fullmatch(v) for v in values):
            return "handoff_effects_unverified"
    if any(row.get(key) for key in ("commits","validations","areas_changed")):
        return "retained_partial_evidence"
    return None


def handoff_review_reason(item, latest, history):
    """A later empty release does not erase earlier candidate evidence.

    The human/chat executor can continue after live Git inspection. This
    deliberately withholds only fresh bounded-package selection, not work
    reservations or permission to resume human development.
    """
    summary=item.get("last_handoff")
    if summary is not None and (not isinstance(summary,dict)
            or latest is None or summary.get("handoff_id")!=latest["handoff_id"]
            or any(key in summary and summary[key]!=latest.get(key)
                   for key in HANDOFF_SUMMARY_FIELDS)):
        return "queue_handoff_projection_conflict"
    reason=_handoff_evidence(latest)
    if reason is not None:
        return reason
    if any(_handoff_evidence(row) is not None for row in history):
        return "earlier_handoff_evidence_requires_reconciliation"
    return None


def completed_handoff_matches(row,candidate):
    """Shared exact published-candidate closure shape (not QA or authority)."""
    return (isinstance(row,dict) and isinstance(candidate,str) and SHA.fullmatch(candidate) is not None
            and row.get("from_role")=="app-maintainer"
            and isinstance(row.get("from_owner"),str) and bool(row["from_owner"].strip())
            and row.get("status")=="completed" and row.get("evidence_status")=="verified"
            and row.get("blockers")==[] and row.get("remaining_work")==[]
            and isinstance(row.get("outcome"),str) and bool(row["outcome"].strip())
            and isinstance(row.get("areas_changed"),list)
            and all(isinstance(v,str) and bool(v.strip()) for v in row["areas_changed"])
            and row.get("commits")==[candidate]
            and isinstance(row.get("validations"),list) and bool(row["validations"])
            and all(isinstance(v,str) and bool(v.strip()) for v in row["validations"]))


def completed_handoff_digest(row):
    """Keep the published-package UTF-8 wire commitment byte-compatible."""
    return hashlib.sha256(json.dumps(row,sort_keys=True,separators=(",",":"),
                           ensure_ascii=False,allow_nan=False).encode("utf-8")).hexdigest()


def project(queue, claims, registry, handoffs, *, excluded=(), batch_limit=3):
    items = bridge.index_items(queue)
    apps = product_policy.registry_index(registry)
    if not isinstance(claims, dict):
        raise bridge.BridgeError("invalid historical reservation document")
    mode = claims.get("reservation_mode")
    policy = "reservations_disabled" if mode == "disabled" else "policy_not_verified"
    try:
        old = bridge.validate_claims(claims)
        advisory = list(old.values())
        history_status = "observed"
    except (bridge.BridgeError, ValueError, TypeError, AttributeError):
        advisory = []
        history_status = "review_required"
    latest_by_task = index_handoffs(handoffs)
    history_by_task={}
    for record in handoffs["history"]:
        history_by_task.setdefault(record["task_id"],[]).append(record)
    rows = []
    excluded = set(excluded)
    for ident, item in items.items():
        repo = item.get("repository")
        if not isinstance(repo, str) or not product_policy.REPO.fullmatch(repo) or not TASK.fullmatch(ident):
            raise bridge.BridgeError("invalid task identity")
        if repo not in product_policy.HUMAN_SOURCE_APPS:
            continue
        app = apps.get(repo.casefold())
        admitted = (app is not None and app["repository"] == repo and
                    app.get("development_admission", "active") == "active" and
                    ((repo == GRANADA and app["role"] == "library")
                     or (repo != GRANADA and app["role"] == "application")))
        priority = item.get("priority")
        cap, execution = item.get("capability"), item.get("execution")
        latest = latest_by_task.get(ident)
        if latest is not None and latest.get("repository") != repo:
            raise bridge.BridgeError("handoff repository identity mismatch")
        evidence_reason=handoff_review_reason(item,latest,history_by_task.get(ident,()))
        if not admitted:
            reason = "master_product_admission_held"
        elif ident in excluded:
            reason = "excluded_by_caller"
        elif not isinstance(priority, str) or priority not in bridge.PRIORITY or execution != "ready":
            reason = "backlog_not_ready"
        elif cap not in ("implementation", "qa"):
            reason = "different_capability"
        else:
            reason = "inspect_live_git_and_existing_work"
        count = sum(c["repository"].casefold() == repo.casefold() for c in advisory)
        rows.append({"id": ident, "repository": repo,
                     "priority": priority if isinstance(priority, str) and priority in bridge.PRIORITY else "unknown",
                     "human_candidate": reason == "inspect_live_git_and_existing_work",
                     "eligible": False, "reason": reason,
                     "historical_repository_records": count if history_status == "observed" else None,
                     "historical_handoff_present": latest is not None,
                     "existing_evidence_review": evidence_reason is not None,
                     "handoff_review_reason": evidence_reason,
                     "live_git_review_required": True, "dispatch_allowed": False})
    return {"policy": policy, "historical_records_status": history_status,
            "historical_records_count": len(advisory) if history_status == "observed" else None,
            "tasks": sorted(rows, key=lambda row: (bridge.PRIORITY.get(row["priority"], 9), row["id"])),
            "development_batch": independent_batch(rows, limit=batch_limit),
            "reservation_required": False, "reservation_creation_allowed": False,
            "dispatch_allowed": False, "claim_mutation_allowed": False,
            "production_hold": True, "write_authorization": False}


def observe_locked(checkout, *, fetch=False, excluded=(), batch_limit=3):
    """Pin all four documents to one ref; never reset/checkout or clear intent."""
    from .lab_preflight import _capture_documents_locked, _pending_status, PreflightError
    try:
        before = _pending_status(checkout)
        snapshot = _capture_documents_locked(checkout, fetch=fetch)
        after = _pending_status(checkout)
        states = {before, after}
        pending = ("review_required" if "review_required" in states
                   else "present" if "present" in states else "none")
        result = project(snapshot["queue"], snapshot["claims"], snapshot["registry"], snapshot["handoffs"],
                         excluded=excluded, batch_limit=batch_limit)
        result.update(master_sha=snapshot["sha"], fetched=fetch, observation="fresh" if fetch else "cached",
                      pending_legacy_transaction=pending, actual_concurrent_writes_verified=False)
        return result
    except (PreflightError, ValueError, RecursionError, TypeError, AttributeError) as exc:
        raise bridge.BridgeError("development planning snapshot unavailable") from exc
