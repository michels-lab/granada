#!/usr/bin/env python3
"""Collision-safe batch planning for Michel's Lab agent tasks."""

from __future__ import annotations

import re

PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
EXECUTION_ORDER = {"ready": 0, "hybrid": 1, "manual": 2, "waiting": 3}


def task_sort_key(item: dict) -> tuple:
    return (
        PRIORITY_ORDER.get(item.get("priority", "P3"), 9),
        EXECUTION_ORDER.get(item.get("execution", "manual"), 9),
        item.get("repository", ""),
        item.get("title", ""),
    )


def claimed_repositories(claims_doc: dict | None) -> set[str]:
    """Reserve every repository with an unresolved claim, stale or fresh."""
    active = (claims_doc or {}).get("claims", {})
    if not isinstance(active, dict):
        return set()
    return {
        claim.get("repository")
        for claim in active.values()
        if isinstance(claim, dict) and claim.get("repository")
    }


def parallel_scope(item: dict) -> str | None:
    value = item.get("parallel_scope")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _eligible(
    item: dict,
    *,
    authority_repository: str,
    scope: str,
    repository: str | None,
    include_stale: bool,
    reserved_repositories: set[str],
) -> bool:
    if item.get("execution") != "ready":
        return False
    status = item.get("claim_status", "unclaimed")
    if status == "active":
        return False
    if status == "stale" and not include_stale:
        return False

    repo = item.get("repository")
    if not repo or repo in reserved_repositories:
        return False
    if repository and repo != repository:
        return False
    if scope == "master" and repo != authority_repository:
        return False
    if scope == "child" and repo == authority_repository:
        return False
    return True


def _can_share_repository(item: dict, selected: list[dict]) -> bool:
    same_repo = [x for x in selected if x.get("repository") == item.get("repository")]
    if not same_repo:
        return True

    scope = parallel_scope(item)
    if item.get("parallel_safe") is not True or not scope:
        return False

    for other in same_repo:
        other_scope = parallel_scope(other)
        if other.get("parallel_safe") is not True or not other_scope:
            return False
        if other_scope == scope:
            return False
    return True


def select_batch(
    items: list[dict],
    *,
    authority_repository: str,
    claims_doc: dict | None = None,
    limit: int = 3,
    scope: str = "any",
    repository: str | None = None,
    include_stale: bool = False,
) -> list[dict]:
    """Select independent ready tasks without colliding with unresolved work."""
    if limit < 1:
        raise ValueError("limit must be >= 1")

    reserved = claimed_repositories(claims_doc)
    selected: list[dict] = []
    for item in sorted(items, key=task_sort_key):
        if len(selected) >= limit:
            break
        if not _eligible(
            item,
            authority_repository=authority_repository,
            scope=scope,
            repository=repository,
            include_stale=include_stale,
            reserved_repositories=reserved,
        ):
            continue
        if not _can_share_repository(item, selected):
            continue
        selected.append(item)
    return selected


def _slugify(value: str, limit: int = 72) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-._")
    text = re.sub(r"-{2,}", "-", text)
    return (text or "task")[:limit].rstrip("-._")


def suggested_branch(item: dict, prefix: str = "agents") -> str:
    return f"{prefix.rstrip('/')}/{_slugify(item['id'])}"


def build_batch_packet(
    items: list[dict],
    authority_repository: str,
    *,
    branch_prefix: str = "agents",
    status: str = "planned",
    owner: str | None = None,
) -> dict:
    dispatch = []
    for item in items:
        repo = item["repository"]
        packet = {
            "task_id": item["id"],
            "title": item.get("title"),
            "repository": repo,
            "scope": "master" if repo == authority_repository else "child",
            "priority": item.get("priority"),
            "capability": item.get("capability"),
            "execution": item.get("execution"),
            "recommended_agent": item.get("recommended_agent"),
            "branch": suggested_branch(item, branch_prefix),
            "parallel_safe": item.get("parallel_safe") is True,
            "parallel_scope": parallel_scope(item),
            "evidence": item.get("evidence"),
            "next_action": item.get("next_action"),
        }
        if owner:
            packet["claimed_by"] = owner
        dispatch.append(packet)

    return {
        "status": status,
        "mode": "parallel_batch",
        "max_parallel": len(dispatch),
        "dispatch": dispatch,
        "safety": {
            "unresolved_claims_reserve_repository": True,
            "default_repository_exclusive": True,
            "same_repository_requires_explicit_non_overlapping_scopes": True,
            "release_permission_is_never_inferred": True,
            "manual_provider_device_evidence_is_never_upgraded": True,
        },
    }
