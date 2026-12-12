"""Offline correlation of a reviewed task and published master claim.

This is deliberately not a live GitHub adapter or permission to dispatch.
Inputs are fixtures or independently collected snapshots, not authenticated
by this module. Require exact revision equality; a changed master head must
be fetched and reconciled by a future authority adapter, never guessed safe.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from . import master_bridge, product_policy

SHA = re.compile(r"^[0-9a-f]{40}$")
OWNER = re.compile(r"^granada-[A-Za-z0-9_.-]{1,100}$")
BRANCH = re.compile(r"^granada/[A-Za-z0-9_.-]{1,120}$")
MAX_AGE = 300


def _fresh(value, now):
    if not isinstance(value, str):
        return False
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.tzinfo is not None and 0 <= (now-dt).total_seconds() <= MAX_AGE
    except (TypeError, ValueError, OverflowError):
        return False


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def review(expected, snapshot, *, now=None):
    """Current authority review; disabled reservations never match."""
    return _review(expected,snapshot,now=now,historical=False)


def review_historical(expected, snapshot, *, now=None):
    """Correlate a retained claim under disabled mode, never authorize it.

    The native caller must independently bind the original ancestor and
    retained record before using this read-only structural correlation.
    """
    return _review(expected,snapshot,now=now,historical=True)


def _review(expected, snapshot, *, now, historical):
    """Return reason codes without disclosing raw claims, owners or paths."""
    now = now or datetime.now(timezone.utc)
    reasons = []
    def add(code):
        if code not in reasons:
            reasons.append(code)

    if not isinstance(expected, dict) or not isinstance(snapshot, dict):
        expected, snapshot = {}, {}
        add("invalid_input")
    task, repo, owner, branch = (expected.get(k) for k in
                                 ("task_id", "repository", "owner", "branch"))
    sha = expected.get("claim_commit")
    identity_ok = (isinstance(task, str) and bool(task) and
                   isinstance(repo, str) and repo in master_bridge.SUPPORTED and
                   _matches(OWNER, owner) and _matches(BRANCH, branch) and
                   ".." not in branch and not branch.endswith(".lock") and
                   _matches(SHA, sha))
    if not identity_ok:
        add("invalid_expected_claim")
    if (snapshot.get("authority") != master_bridge.MASTER or
            snapshot.get("ref") != "refs/heads/main" or
            snapshot.get("fresh_fetch") is not True or
            not _fresh(snapshot.get("observed_at"), now)):
        add("authority_observation_unverified")
    if not _matches(SHA, snapshot.get("sha")) or snapshot.get("sha") != sha:
        add("master_revision_requires_reconciliation")

    queue = snapshot.get("queue")
    claims = snapshot.get("claims")
    disabled=isinstance(claims,dict) and claims.get("reservation_mode") == "disabled"
    if historical and not disabled:
        add("historical_policy_not_observed")
    if disabled and not historical:
        # Legacy claims are historical in the current authority contract.
        # A matching historical claim must not produce a current match.
        return {"mode": "offline_authority_review", "status": "review_required",
                "findings": ["reservations_disabled"], "authenticity_verified": False,
                "dispatch_allowed": False, "claim_mutation_allowed": False}
    registry = snapshot.get("registry")
    handoffs = snapshot.get("handoffs")
    try:
        if not all(isinstance(v, dict) for v in (queue, claims, registry, handoffs)):
            raise master_bridge.BridgeError("invalid document")
        items = master_bridge.index_items(queue)
        active = master_bridge.validate_claims(claims)
        if (registry.get("version") != 2 or
                registry.get("authority_repository") != master_bridge.MASTER or
                not isinstance(registry.get("projects"), list) or
                handoffs.get("version") != 1 or
                not isinstance(handoffs.get("latest"), dict)):
            raise master_bridge.BridgeError("invalid authority documents")
        if identity_ok:
            try:
                admitted = product_policy.blocked_reason(repo, registry) is None
            except ValueError:
                admitted = False
            if not admitted:
                add("repository_registry_mismatch")
            item = items.get(task)
            if (not item or item.get("repository") != repo or
                    item.get("execution") != "ready" or
                    item.get("capability") not in ("implementation", "qa") or
                    item.get("priority") not in master_bridge.PRIORITY):
                add("task_scope_not_reviewable")
            claim = active.get(task)
            if (not claim or claim.get("repository") != repo or
                    claim.get("owner") != owner or claim.get("branch") != branch):
                add("claim_identity_mismatch")
            elif not _fresh(claim.get("heartbeat_at"), now):
                add("claim_heartbeat_unverified")
            if claim and claim.get("granada_contract") != expected.get("granada_contract"):
                add("claim_package_scope_mismatch")
            if any(k != task and c["repository"].casefold() == repo.casefold()
                   for k, c in active.items()):
                add("competing_repository_claim")
            # A verified or completed handoff must be reconciled, not rerun.
            handoff = handoffs["latest"].get(task)
            if handoff is not None:
                if not isinstance(handoff, dict):
                    add("handoff_invalid")
                elif (handoff.get("status") == "completed" or
                      handoff.get("evidence_status") == "verified"):
                    add("existing_handoff_requires_reconciliation")
            if item and item.get("last_handoff") and task not in handoffs["latest"]:
                add("handoff_inventory_mismatch")
    except (master_bridge.BridgeError, TypeError, ValueError, AttributeError):
        add("authority_documents_invalid")
    return {"mode": "offline_historical_authority_review" if historical else "offline_authority_review",
            "status": "review_required" if reasons else ("historical_structural_match" if historical else "structural_match"),
            "findings": reasons, "authenticity_verified": False,
            "dispatch_allowed": False, "claim_mutation_allowed": False}
