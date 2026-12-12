#!/usr/bin/env python3
"""Select and optionally claim the next Michel's Lab agent task."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from parallel_agent_planner import build_batch_packet, claimed_repositories, select_batch, suggested_branch

ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / "reports" / "action-queue.json"
REGISTRY = ROOT / ".michelslab" / "agent-registry.json"
CLAIMS = ROOT / ".michelslab" / "task-claims.json"

PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
EXECUTION_ORDER = {"ready": 0, "hybrid": 1, "manual": 2, "waiting": 3}


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def task_sort_key(item: dict) -> tuple:
    return (
        PRIORITY_ORDER.get(item.get("priority", "P3"), 9),
        EXECUTION_ORDER.get(item.get("execution", "manual"), 9),
        item.get("repository", ""),
        item.get("title", ""),
    )


def select_next(
    items: list[dict],
    *,
    authority_repository: str,
    scope: str = "any",
    repository: str | None = None,
    include_stale: bool = False,
    claims_doc: dict | None = None,
) -> dict | None:
    """Return the highest-priority eligible task without stealing repository work."""

    reserved_repositories = claimed_repositories(claims_doc)
    candidates: list[dict] = []
    for item in items:
        if item.get("execution") != "ready":
            continue
        claim_status = item.get("claim_status", "unclaimed")
        if claim_status == "active":
            continue
        if claim_status == "stale" and not include_stale:
            continue

        repo = item.get("repository")
        if repository and repo != repository:
            continue
        if scope == "master" and repo != authority_repository:
            continue
        if scope == "child" and repo == authority_repository:
            continue
        if repo in reserved_repositories:
            continue

        candidates.append(item)

    return min(candidates, key=task_sort_key) if candidates else None

def build_packet(item: dict, authority_repository: str) -> dict:
    repository = item["repository"]
    scope = "master" if repository == authority_repository else "child"
    packet = {
        "task_id": item["id"],
        "title": item.get("title"),
        "repository": repository,
        "scope": scope,
        "priority": item.get("priority"),
        "capability": item.get("capability"),
        "execution": item.get("execution"),
        "recommended_agent": item.get("recommended_agent"),
        "claim_status": item.get("claim_status", "unclaimed"),
        "evidence": item.get("evidence"),
        "next_action": item.get("next_action"),
        "last_handoff": item.get("last_handoff"),
        "lifecycle": [
            "freshness_check",
            "claim",
            "delegate_or_implement",
            "validate_current_head",
            "complete_or_release_with_handoff",
            "select_next",
        ],
        "coordination_rule": (
            "Never edit a task with another owner's non-stale active claim. "
            "Stale claims require a freshness check before reclaiming."
        ),
    }
    if scope == "master":
        packet["execution_boundary"] = (
            "Implement in the standards repository or delegate to the routed master specialist."
        )
    else:
        packet["execution_boundary"] = (
            "Coordinate/claim here, then execute in the child repository under its local AGENTS.md."
        )
    return packet


def claim_task(item: dict, owner: str, branch: str, source: str) -> None:
    from manage_task_claims import require_legacy_claim_mode
    require_legacy_claim_mode(load_json(CLAIMS))
    if item.get("claim_status", "unclaimed") != "unclaimed":
        raise SystemExit(
            f"Refusing automatic claim: {item['id']} is {item.get('claim_status')}. "
            "Freshness-check stale work or coordinate active work first."
        )
    cmd = [
        sys.executable,
        str(ROOT / "tools" / "manage_task_claims.py"),
        "claim",
        item["id"],
        "--owner",
        owner,
        "--role",
        item.get("recommended_agent") or "unknown",
        "--branch",
        branch,
        "--source",
        source,
        "--note",
        "Claimed by tools/agent_orchestrator.py after deterministic queue selection.",
    ]
    subprocess.run(cmd, cwd=ROOT, check=True)
    subprocess.run(
        [sys.executable, str(ROOT / "tools" / "build_action_queue.py")],
        cwd=ROOT,
        check=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Select the next Michel's Lab task and optionally claim it atomically."
    )
    parser.add_argument("--scope", choices=["any", "master", "child"], default="any")
    parser.add_argument("--repository")
    parser.add_argument("--task-id")
    parser.add_argument("--include-stale", action="store_true")
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--claim", action="store_true")
    parser.add_argument("--owner")
    parser.add_argument("--branch")
    parser.add_argument("--branch-prefix", default="agents")
    parser.add_argument(
        "--source",
        choices=["chatgpt", "custom-agent", "human", "automation"],
        default="custom-agent",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if args.batch_size < 1:
        raise SystemExit("--batch-size must be >= 1")
    if args.task_id and args.batch_size != 1:
        raise SystemExit("--task-id cannot be combined with --batch-size > 1")

    queue = load_json(QUEUE)
    registry = load_json(REGISTRY)
    claims = load_json(CLAIMS)
    if (ROOT / ".michelslab" / "standalone-granada.json").exists() or claims.get("reservation_mode") is not None:
        raise SystemExit("Legacy claim planner retired; use tools/granada_master_plan.py with a committed master checkout.")
    authority = registry["authority_repository"]
    items = queue.get("items", [])

    if args.batch_size > 1:
        selected = select_batch(
            items,
            authority_repository=authority,
            claims_doc=claims,
            limit=args.batch_size,
            scope=args.scope,
            repository=args.repository,
            include_stale=args.include_stale,
        )
        if not selected:
            payload = {"status": "idle", "message": "No collision-safe ready batch found."}
            print(json.dumps(payload, indent=2) if args.json else payload["message"])
            return 0

        if args.claim:
            if not args.owner:
                raise SystemExit("--claim with --batch-size > 1 requires --owner")
            for selected_item in selected:
                claim_task(
                    selected_item,
                    args.owner,
                    suggested_branch(selected_item, args.branch_prefix),
                    args.source,
                )

        payload = build_batch_packet(
            selected,
            authority,
            branch_prefix=args.branch_prefix,
            status="claimed" if args.claim else "planned",
            owner=args.owner if args.claim else None,
        )
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            for packet in payload["dispatch"]:
                print(
                    f"{packet['task_id']} -> {packet['recommended_agent']} "
                    f"({packet['repository']}, {packet['branch']})"
                )
        return 0

    if args.task_id:
        item = next((x for x in items if x.get("id") == args.task_id), None)
    else:
        item = select_next(
            items,
            authority_repository=authority,
            scope=args.scope,
            repository=args.repository,
            include_stale=args.include_stale,
            claims_doc=claims,
        )

    if item is None:
        payload = {"status": "idle", "message": "No eligible ready task found."}
        print(json.dumps(payload, indent=2) if args.json else payload["message"])
        return 0

    if args.claim:
        if not args.owner or not args.branch:
            raise SystemExit("--claim requires --owner and --branch")
        claim_task(item, args.owner, args.branch, args.source)

    packet = build_packet(item, authority)
    packet["status"] = "claimed" if args.claim else "selected"
    if args.claim:
        packet["claimed_by"] = args.owner
        packet["branch"] = args.branch

    if args.json:
        print(json.dumps(packet, indent=2, ensure_ascii=False))
    else:
        print(
            f"{packet['task_id']} -> {packet['recommended_agent']} "
            f"({packet['repository']}, {packet['priority']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
