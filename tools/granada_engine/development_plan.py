"""Read-only development backlog under the owner's reservation-free policy.

No claim grants permission, no row is dispatch-eligible, no worker is probed.
A candidate is a prompt for human/chat live-Git inspection, not authority to
write or execute. Historical observations are retained as advisory counts.
"""
from __future__ import annotations

import re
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
    if (not isinstance(handoffs, dict) or type(handoffs.get("version")) is not int
            or handoffs["version"] != 1 or not isinstance(handoffs.get("history"), list)
            or not isinstance(handoffs.get("latest"), dict)):
        raise bridge.BridgeError("invalid handoff inventory")
    history = {}
    for row in handoffs["history"]:
        if not isinstance(row, dict) or not isinstance(row.get("handoff_id"), str) or not row["handoff_id"]:
            raise bridge.BridgeError("invalid historical handoff")
        ident = row["handoff_id"]
        if ident in history:
            raise bridge.BridgeError("duplicate historical handoff")
        history[ident] = row
    for ident, row in handoffs["latest"].items():
        if (not isinstance(row, dict) or row.get("task_id") != ident
                or not isinstance(row.get("handoff_id"), str)
                or history.get(row["handoff_id"]) != row):
            raise bridge.BridgeError("latest handoff does not match history")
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
        latest = handoffs["latest"].get(ident)
        if latest is not None and latest.get("repository") != repo:
            raise bridge.BridgeError("handoff repository identity mismatch")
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
                     "existing_evidence_review": bool(latest and (latest.get("status") == "completed"
                                                        or latest.get("evidence_status") == "verified")),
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
    from .lab_preflight import _remote_head, _read_doc, PreflightError, REF
    try:
        # A previous uncertain mutation is reported, not cleared and not
        # allowed to prevent read-only human planning from committed Git.
        try:
            pending = "present" if checkout.pending_transaction() is not None else "none"
        except bridge.BridgeError:
            pending = "review_required"
        if fetch:
            base = _remote_head(checkout)
            checkout.git("fetch", "--no-tags", "--no-recurse-submodules", "origin", REF)
            if checkout.git("rev-parse", "--verify", "FETCH_HEAD") != base:
                raise bridge.BridgeError("master changed during development plan fetch")
        else:
            base = checkout.git("rev-parse", "--verify", "refs/remotes/origin/main")
        if not SHA.fullmatch(base):
            raise bridge.BridgeError("invalid master snapshot")
        queue, claims, registry, handoffs = (_read_doc(checkout, base, p) for p in
                                             (bridge.QUEUE, bridge.CLAIMS, bridge.APPS, bridge.HANDOFFS))
        result = project(queue, claims, registry, handoffs, excluded=excluded, batch_limit=batch_limit)
        if fetch and _remote_head(checkout) != base:
            raise bridge.BridgeError("master changed during development plan capture")
        result.update(master_sha=base, fetched=fetch, observation="fresh" if fetch else "cached",
                      pending_legacy_transaction=pending, actual_concurrent_writes_verified=False)
        return result
    except (PreflightError, ValueError, RecursionError, TypeError, AttributeError) as exc:
        raise bridge.BridgeError("development planning snapshot unavailable") from exc
