#!/usr/bin/env python3
"""Manage Michel's Lab cross-chat/task work claims.

Claims are coordination locks, not proof that work is correct or complete.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from manage_task_handoffs import (
    append_handoff,
    build_handoff,
    load as load_handoffs,
    save as save_handoffs,
)

ROOT = Path(__file__).resolve().parents[1]
CLAIMS = ROOT / ".michelslab" / "task-claims.json"
QUEUE = ROOT / "reports" / "action-queue.json"
VALID_SOURCES = {"chatgpt", "custom-agent", "human", "automation"}
MAX_HISTORY = 200


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_time(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(doc: dict) -> None:
    CLAIMS.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def queue_items() -> dict[str, dict]:
    if not QUEUE.exists():
        return {}
    doc = load(QUEUE)
    return {item["id"]: item for item in doc.get("items", []) if item.get("id")}


def is_stale(claim: dict, stale_after_hours: float, now: datetime) -> bool:
    heartbeat = claim.get("heartbeat_at") or claim.get("claimed_at")
    if not heartbeat:
        return True
    age = now - parse_time(heartbeat)
    return age.total_seconds() > stale_after_hours * 3600


def validate_doc(doc: dict, queue: dict[str, dict] | None = None) -> list[str]:
    errors: list[str] = []
    if doc.get("version") != 1:
        errors.append("version must be 1")

    stale_after = doc.get("stale_after_hours")
    if not isinstance(stale_after, (int, float)) or stale_after <= 0:
        errors.append("stale_after_hours must be a positive number")

    claims = doc.get("claims")
    if not isinstance(claims, dict):
        errors.append("claims must be an object")
        claims = {}

    history = doc.get("history")
    if not isinstance(history, list):
        errors.append("history must be an array")

    required = {
        "task_id", "repository", "owner", "role", "branch",
        "source", "claimed_at", "heartbeat_at",
    }
    for task_id, claim in claims.items():
        if not isinstance(claim, dict):
            errors.append(f"claim {task_id}: must be an object")
            continue
        if claim.get("task_id") != task_id:
            errors.append(f"claim {task_id}: task_id field must match object key")
        missing = sorted(name for name in required if not claim.get(name))
        if missing:
            errors.append(f"claim {task_id}: missing {', '.join(missing)}")
        if claim.get("source") not in VALID_SOURCES:
            errors.append(f"claim {task_id}: invalid source {claim.get('source')!r}")
        for key in ("claimed_at", "heartbeat_at"):
            value = claim.get(key)
            if value:
                try:
                    parse_time(value)
                except Exception as exc:
                    errors.append(f"claim {task_id}: invalid {key}: {exc}")
        if queue is not None and task_id in queue:
            item = queue[task_id]
            if claim.get("repository") != item.get("repository"):
                errors.append(
                    f"claim {task_id}: repository {claim.get('repository')!r} "
                    f"does not match queue {item.get('repository')!r}"
                )
    return errors


def archive(
    doc: dict,
    claim: dict,
    status: str,
    now: datetime,
    note: str | None,
    handoff_id: str | None = None,
) -> None:
    record = dict(claim)
    record["status"] = status
    record["closed_at"] = iso(now)
    if note:
        record["closure_note"] = note
    if handoff_id:
        record["handoff_id"] = handoff_id
    history = doc.setdefault("history", [])
    history.append(record)
    if len(history) > MAX_HISTORY:
        del history[:-MAX_HISTORY]


def cmd_validate(_: argparse.Namespace) -> int:
    doc = load(CLAIMS)
    errors = validate_doc(doc, queue_items())
    if errors:
        print("Task-claim validation failed:")
        for error in errors:
            print(f"- {error}")
        return 1
    print(
        f"Task claims valid: {len(doc.get('claims', {}))} active, "
        f"{len(doc.get('history', []))} history record(s)."
    )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    doc = load(CLAIMS)
    errors = validate_doc(doc, queue_items())
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1

    now = utc_now()
    stale_after = float(doc["stale_after_hours"])
    claims = doc.get("claims", {})

    if args.task_id:
        claims = {args.task_id: claims[args.task_id]} if args.task_id in claims else {}

    if not claims:
        print("No matching active task claims.")
        return 0

    for task_id, claim in sorted(claims.items()):
        state = "STALE" if is_stale(claim, stale_after, now) else "ACTIVE"
        print(
            f"{task_id}: {state} owner={claim['owner']} role={claim['role']} "
            f"repo={claim['repository']} branch={claim['branch']} "
            f"heartbeat={claim['heartbeat_at']}"
        )
    return 0


def require_legacy_claim_mode(doc):
    # This imported compatibility tool may run in a historical disposable
    # fixture, but never recreate reservations in the standalone product or
    # a governed checkout whose owner disabled them.
    if (ROOT / ".michelslab" / "standalone-granada.json").exists() or doc.get("reservation_mode") is not None:
        raise SystemExit("Reservations disabled by owner; use live Git and structured handoff.")


def cmd_claim(args: argparse.Namespace) -> int:
    doc = load(CLAIMS)
    require_legacy_claim_mode(doc)
    queue = queue_items()
    if args.task_id not in queue:
        raise SystemExit(
            f"Task {args.task_id!r} is not present in reports/action-queue.json. "
            "Refresh the queue or use a tracked task ID."
        )

    now = utc_now()
    stale_after = float(doc["stale_after_hours"])
    existing = doc.setdefault("claims", {}).get(args.task_id)

    if existing:
        stale = is_stale(existing, stale_after, now)
        same_owner = existing.get("owner") == args.owner
        if not stale and not same_owner and not args.force:
            raise SystemExit(
                f"Task {args.task_id} is actively claimed by {existing.get('owner')} "
                f"({existing.get('role')}) on {existing.get('branch')}. "
                "Do not duplicate work. Use --force only after explicit coordination."
            )
        archive(
            doc,
            existing,
            "stale_replaced" if stale else "superseded",
            now,
            args.note,
        )

    item = queue[args.task_id]
    role = args.role or item.get("recommended_agent") or "unknown"
    branch = args.branch or os.environ.get("GITHUB_REF_NAME") or "unknown"
    record = {
        "task_id": args.task_id,
        "repository": item["repository"],
        "owner": args.owner,
        "role": role,
        "branch": branch,
        "source": args.source,
        "claimed_at": iso(now),
        "heartbeat_at": iso(now),
    }
    if args.note:
        record["note"] = args.note
    doc["claims"][args.task_id] = record

    errors = validate_doc(doc, queue)
    if errors:
        raise SystemExit("\n".join(errors))
    save(doc)
    print(
        f"Claimed {args.task_id} for {args.owner} ({role}) "
        f"on {record['repository']}:{branch}."
    )
    return 0


def cmd_heartbeat(args: argparse.Namespace) -> int:
    doc = load(CLAIMS)
    require_legacy_claim_mode(doc)
    claim = doc.setdefault("claims", {}).get(args.task_id)
    if not claim:
        raise SystemExit(f"Task {args.task_id!r} has no active claim.")
    if claim.get("owner") != args.owner and not args.force:
        raise SystemExit(
            f"Task {args.task_id} belongs to {claim.get('owner')}; "
            "refusing heartbeat from a different owner."
        )
    now = utc_now()
    claim["heartbeat_at"] = iso(now)
    if args.branch:
        claim["branch"] = args.branch
    if args.note:
        claim["note"] = args.note
    save(doc)
    print(f"Heartbeat refreshed for {args.task_id}.")
    return 0


def close_claim(args: argparse.Namespace, status: str) -> int:
    doc = load(CLAIMS)
    claim = doc.setdefault("claims", {}).get(args.task_id)
    if not claim:
        raise SystemExit(f"Task {args.task_id!r} has no active claim.")
    if claim.get("owner") != args.owner and not args.force:
        raise SystemExit(
            f"Task {args.task_id} belongs to {claim.get('owner')}; "
            f"refusing to mark it {status} from a different owner."
        )

    try:
        handoff = build_handoff(
            task_id=args.task_id,
            repository=claim["repository"],
            from_owner=claim["owner"],
            from_role=claim["role"],
            branch=claim["branch"],
            status=status,
            outcome=args.outcome,
            evidence_status=args.evidence_status,
            commits=args.commit,
            areas_changed=args.area,
            validations=args.validation,
            remaining_work=args.remaining,
            blockers=args.blocker,
            next_owner=args.next_owner,
            note=args.note,
        )
    except ValueError as exc:
        raise SystemExit(f"Cannot close claim without a valid handoff: {exc}") from exc

    handoffs = load_handoffs()
    try:
        handoff_id = append_handoff(handoffs, handoff)
    except ValueError as exc:
        raise SystemExit(f"Invalid handoff state: {exc}") from exc

    now = utc_now()
    archive(doc, claim, status, now, args.note, handoff_id=handoff_id)
    del doc["claims"][args.task_id]

    # Persist both coordination records only after both in-memory states validate.
    save_handoffs(handoffs)
    save(doc)
    print(f"{args.task_id}: claim {status}; handoff {handoff_id}.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Claim Michel's Lab queue tasks so concurrent chats/agents do not collide."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser("validate", help="validate claim schema/state")
    validate.set_defaults(func=cmd_validate)

    status = sub.add_parser("status", help="show active/stale claims")
    status.add_argument("task_id", nargs="?")
    status.set_defaults(func=cmd_status)

    claim = sub.add_parser("claim", help="claim a tracked queue task")
    claim.add_argument("task_id")
    claim.add_argument("--owner", required=True, help="chat/agent/human owner label")
    claim.add_argument("--role", help="agent/role; defaults to queue recommendation")
    claim.add_argument("--branch", help="working branch; defaults to GITHUB_REF_NAME/unknown")
    claim.add_argument("--source", choices=sorted(VALID_SOURCES), default="chatgpt")
    claim.add_argument("--note")
    claim.add_argument(
        "--force",
        action="store_true",
        help="replace a non-stale claim only after explicit coordination",
    )
    claim.set_defaults(func=cmd_claim)

    heartbeat = sub.add_parser("heartbeat", help="refresh an owned active claim")
    heartbeat.add_argument("task_id")
    heartbeat.add_argument("--owner", required=True)
    heartbeat.add_argument("--branch")
    heartbeat.add_argument("--note")
    heartbeat.add_argument("--force", action="store_true")
    heartbeat.set_defaults(func=cmd_heartbeat)

    for name, status_name in (("release", "released"), ("complete", "completed")):
        cmd = sub.add_parser(
            name,
            help=f"mark an active claim {status_name} and record its structured handoff",
        )
        cmd.add_argument("task_id")
        cmd.add_argument("--owner", required=True)
        cmd.add_argument("--outcome", required=True)
        cmd.add_argument(
            "--evidence-status",
            choices=["verified", "inferred", "blocked"],
            required=True,
        )
        cmd.add_argument("--commit", action="append", default=[])
        cmd.add_argument("--area", action="append", default=[])
        cmd.add_argument("--validation", action="append", default=[])
        cmd.add_argument("--remaining", action="append", default=[])
        cmd.add_argument("--blocker", action="append", default=[])
        cmd.add_argument("--next-owner")
        cmd.add_argument("--note")
        cmd.add_argument("--force", action="store_true")
        cmd.set_defaults(
            func=lambda args, state=status_name: close_claim(args, state)
        )

    return parser


def main() -> int:
    if not CLAIMS.exists():
        raise SystemExit(".michelslab/task-claims.json is missing.")
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
