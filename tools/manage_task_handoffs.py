#!/usr/bin/env python3
"""Manage Michel's Lab structured task handoffs.

A handoff records what happened at the end of a claimed task so another
chat/agent can continue without reconstructing history.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HANDOFFS = ROOT / ".michelslab" / "task-handoffs.json"
VALID_STATUSES = {"completed", "released"}
VALID_EVIDENCE = {"verified", "inferred", "blocked"}
MAX_HISTORY = 300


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


def load(path: Path = HANDOFFS) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(doc: dict) -> None:
    HANDOFFS.write_text(
        json.dumps(doc, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def validate_record(record: dict) -> list[str]:
    errors: list[str] = []
    required = {
        "handoff_id",
        "task_id",
        "repository",
        "from_owner",
        "from_role",
        "branch",
        "status",
        "outcome",
        "evidence_status",
        "created_at",
        "commits",
        "areas_changed",
        "validations",
        "remaining_work",
        "blockers",
    }
    missing = sorted(name for name in required if name not in record)
    if missing:
        errors.append(f"missing fields: {', '.join(missing)}")
        return errors

    for key in (
        "handoff_id",
        "task_id",
        "repository",
        "from_owner",
        "from_role",
        "branch",
        "outcome",
        "created_at",
    ):
        if not isinstance(record.get(key), str) or not record.get(key).strip():
            errors.append(f"{key} must be a non-empty string")

    if record.get("status") not in VALID_STATUSES:
        errors.append(f"invalid status {record.get('status')!r}")
    if record.get("evidence_status") not in VALID_EVIDENCE:
        errors.append(f"invalid evidence_status {record.get('evidence_status')!r}")

    for key in ("commits", "areas_changed", "validations", "remaining_work", "blockers"):
        value = record.get(key)
        if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
            errors.append(f"{key} must be an array of non-empty strings")

    if record.get("status") == "completed":
        if record.get("evidence_status") == "blocked":
            errors.append("completed handoff cannot use evidence_status=blocked")
        if record.get("blockers"):
            errors.append("completed handoff cannot retain blockers")
        if not record.get("validations"):
            errors.append("completed handoff requires at least one actual validation")

    if record.get("status") == "released":
        if not record.get("remaining_work") and not record.get("blockers"):
            errors.append("released handoff requires remaining_work or blockers")

    try:
        parse_time(record.get("created_at", ""))
    except Exception as exc:
        errors.append(f"invalid created_at: {exc}")

    return errors


def validate_doc(doc: dict) -> list[str]:
    errors: list[str] = []
    if doc.get("version") != 1:
        errors.append("version must be 1")

    latest = doc.get("latest")
    history = doc.get("history")
    if not isinstance(latest, dict):
        errors.append("latest must be an object")
        latest = {}
    if not isinstance(history, list):
        errors.append("history must be an array")
        history = []

    seen_ids: set[str] = set()
    for idx, record in enumerate(history):
        if not isinstance(record, dict):
            errors.append(f"history[{idx}] must be an object")
            continue
        rec_errors = validate_record(record)
        errors.extend(f"history[{idx}] {msg}" for msg in rec_errors)
        handoff_id = record.get("handoff_id")
        if handoff_id:
            if handoff_id in seen_ids:
                errors.append(f"duplicate handoff_id: {handoff_id}")
            seen_ids.add(handoff_id)

    for task_id, record in latest.items():
        if not isinstance(record, dict):
            errors.append(f"latest[{task_id}] must be an object")
            continue
        rec_errors = validate_record(record)
        errors.extend(f"latest[{task_id}] {msg}" for msg in rec_errors)
        if record.get("task_id") != task_id:
            errors.append(f"latest[{task_id}] task_id must match object key")
        if record.get("handoff_id") not in seen_ids:
            errors.append(
                f"latest[{task_id}] references handoff_id not present in history"
            )
    return errors


def build_handoff(
    *,
    task_id: str,
    repository: str,
    from_owner: str,
    from_role: str,
    branch: str,
    status: str,
    outcome: str,
    evidence_status: str,
    commits: list[str] | None = None,
    areas_changed: list[str] | None = None,
    validations: list[str] | None = None,
    remaining_work: list[str] | None = None,
    blockers: list[str] | None = None,
    next_owner: str | None = None,
    note: str | None = None,
    created_at: str | None = None,
) -> dict:
    now = created_at or iso(utc_now())
    timestamp = now.replace("-", "").replace(":", "").replace("+00:00", "Z")
    safe_owner = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in from_owner)
    handoff_id = f"{task_id}::{timestamp}::{safe_owner}"

    record = {
        "handoff_id": handoff_id,
        "task_id": task_id,
        "repository": repository,
        "from_owner": from_owner,
        "from_role": from_role,
        "branch": branch,
        "status": status,
        "outcome": outcome.strip(),
        "evidence_status": evidence_status,
        "created_at": now,
        "commits": list(commits or []),
        "areas_changed": list(areas_changed or []),
        "validations": list(validations or []),
        "remaining_work": list(remaining_work or []),
        "blockers": list(blockers or []),
    }
    if next_owner:
        record["next_owner"] = next_owner
    if note:
        record["note"] = note

    errors = validate_record(record)
    if errors:
        raise ValueError("; ".join(errors))
    return record


def append_handoff(doc: dict, record: dict) -> str:
    errors = validate_record(record)
    if errors:
        raise ValueError("; ".join(errors))

    history = doc.setdefault("history", [])
    latest = doc.setdefault("latest", {})
    history.append(record)
    if len(history) > MAX_HISTORY:
        del history[:-MAX_HISTORY]
    latest[record["task_id"]] = record

    errors = validate_doc(doc)
    if errors:
        raise ValueError("; ".join(errors))
    return record["handoff_id"]


def cmd_validate(_: argparse.Namespace) -> int:
    doc = load()
    errors = validate_doc(doc)
    if errors:
        print("Task-handoff validation failed:")
        for error in errors:
            print(f"- {error}")
        return 1
    print(
        f"Task handoffs valid: {len(doc.get('latest', {}))} latest, "
        f"{len(doc.get('history', []))} history record(s)."
    )
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    doc = load()
    latest = doc.get("latest", {})
    if args.task_id:
        record = latest.get(args.task_id)
        if not record:
            print("No handoff found.")
            return 0
        print(json.dumps(record, indent=2, ensure_ascii=False))
        return 0

    if not latest:
        print("No handoffs recorded.")
        return 0

    for task_id, record in sorted(latest.items()):
        print(
            f"{task_id}: {record['status']} by {record['from_owner']} "
            f"on {record['branch']} at {record['created_at']} — {record['outcome']}"
        )
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    doc = load()
    record = build_handoff(
        task_id=args.task_id,
        repository=args.repository,
        from_owner=args.owner,
        from_role=args.role,
        branch=args.branch,
        status=args.status,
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
    handoff_id = append_handoff(doc, record)
    save(doc)
    print(handoff_id)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Record and validate structured Michel's Lab task handoffs."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser("validate", help="validate handoff schema/state")
    validate.set_defaults(func=cmd_validate)

    show = sub.add_parser("show", help="show latest handoff(s)")
    show.add_argument("task_id", nargs="?")
    show.set_defaults(func=cmd_show)

    record = sub.add_parser("record", help="record a structured handoff")
    record.add_argument("task_id")
    record.add_argument("--repository", required=True)
    record.add_argument("--owner", required=True)
    record.add_argument("--role", required=True)
    record.add_argument("--branch", required=True)
    record.add_argument("--status", choices=sorted(VALID_STATUSES), required=True)
    record.add_argument("--outcome", required=True)
    record.add_argument("--evidence-status", choices=sorted(VALID_EVIDENCE), required=True)
    record.add_argument("--commit", action="append", default=[])
    record.add_argument("--area", action="append", default=[])
    record.add_argument("--validation", action="append", default=[])
    record.add_argument("--remaining", action="append", default=[])
    record.add_argument("--blocker", action="append", default=[])
    record.add_argument("--next-owner")
    record.add_argument("--note")
    record.set_defaults(func=cmd_record)
    return parser


def main() -> int:
    if not HANDOFFS.exists():
        raise SystemExit(".michelslab/task-handoffs.json is missing.")
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
