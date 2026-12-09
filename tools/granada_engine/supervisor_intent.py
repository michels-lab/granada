"""Local durable intent interlock for a future Orca adapter.

This module is not called by the production engine or public preview. It
records no commands and cannot dispatch anything. Tests use temporary paths.
An unresolved request is never cleared by a timer or a missing observation.
"""
from __future__ import annotations

import uuid
import re
from datetime import datetime
from pathlib import Path
from .store import file_lock, save_json
from . import strict_json
from .util import iso
from .supervisor import SupervisorError, SAFE_ID, SHA, ORDER


MAX_JOURNAL_BYTES = 2_000_000
REQUEST = re.compile(r"[0-9a-f]{32}")


def read_journal(path, default):
    """Do not replace malformed or ambiguous durable evidence."""
    try:
        path=Path(path)
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("unsafe journal path")
        with path.open("rb") as stream:
            raw = stream.read(MAX_JOURNAL_BYTES + 1)
        if len(raw) > MAX_JOURNAL_BYTES:
            raise ValueError("journal too large")
        doc = strict_json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError, RecursionError) as exc:
        raise SupervisorError("journal unreadable; preserve for review") from exc
    if not isinstance(doc, dict):
        raise SupervisorError("invalid journal; preserve for review")
    return doc


def stamp(value):
    if not isinstance(value, str):
        raise SupervisorError("invalid intent timestamp")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, OverflowError) as exc:
        raise SupervisorError("invalid intent timestamp") from exc
    if dt.tzinfo is None:
        raise SupervisorError("invalid intent timezone")
    return dt


def validate_row(row, *, cycle=False, terminal=False):
    if not isinstance(row, dict):
        raise SupervisorError("invalid intent record")
    for key in ("task_id", "repository", "coordinator", "runtime_id", "master_sha"):
        if not isinstance(row.get(key), str) or not SAFE_ID.fullmatch(row[key]):
            raise SupervisorError("invalid durable intent identity")
    if (not SHA.fullmatch(row["master_sha"]) or row["coordinator"] not in ORDER
            or not isinstance(row.get("request_id"), str) or not REQUEST.fullmatch(row["request_id"])):
        raise SupervisorError("invalid durable request identity")
    created = stamp(row.get("created_at"))
    if cycle and (not isinstance(row.get("quota_group"), str) or not SAFE_ID.fullmatch(row["quota_group"])):
        raise SupervisorError("invalid durable quota group")
    status = row.get("status")
    dispatch = row.get("dispatch_id")
    if terminal:
        if status not in ("rejected_no_effect", "settled_no_live_worker"):
            raise SupervisorError("invalid terminal intent")
        resolved=stamp(row.get("resolved_at"))
        if resolved<created or (row.get("accepted_at") is not None and resolved<stamp(row["accepted_at"])):
            raise SupervisorError("invalid durable settlement chronology")
    elif status not in (None, "accepted"):
        raise SupervisorError("invalid pending intent status")
    if status in ("accepted", "settled_no_live_worker"):
        if not isinstance(dispatch, str) or not SAFE_ID.fullmatch(dispatch):
            raise SupervisorError("missing durable dispatch identity")
        if cycle and stamp(row.get("accepted_at")) < created:
            raise SupervisorError("invalid durable acceptance chronology")
    elif dispatch is not None or row.get("accepted_at") is not None:
        raise SupervisorError("contradictory durable intent")
    return row


def _load(path):
    doc = read_journal(path, {"version": 1, "pending": None, "last": None})
    if set(doc) != {"version", "pending", "last"} or type(doc["version"]) is not int or doc["version"] != 1:
        raise SupervisorError("invalid intent journal")
    if doc["pending"] is not None:
        validate_row(doc["pending"])
    if doc["last"] is not None:
        validate_row(doc["last"], terminal=True)
    if doc["pending"] is not None and doc["last"] is not None and doc["pending"]["request_id"] == doc["last"]["request_id"]:
        raise SupervisorError("duplicate outstanding request")
    return doc


def reserve_document(doc: dict, decision: dict, *, now=None) -> dict:
    """Build one intent inside a caller-owned transaction."""
    if decision.get("mode") != "development_preview" or decision.get("dispatch_allowed") is not False:
        raise SupervisorError("expected development preview")
    if decision.get("decision") != "propose_coordinator":
        raise SupervisorError("no proposal to reserve")
    fields = ("task_id", "repository", "coordinator", "runtime_id", "master_sha")
    for field in fields:
        if not isinstance(decision.get(field), str) or not SAFE_ID.fullmatch(decision[field]):
            raise SupervisorError("invalid intent " + field)
    if not SHA.fullmatch(decision["master_sha"]) or decision["coordinator"] not in ORDER:
        raise SupervisorError("invalid authority SHA or coordinator")
    if doc["pending"] is not None:
        raise SupervisorError("unresolved intent; inspect authoritative receipt")
    row = {k: decision[k] for k in fields}
    row.update(request_id=uuid.uuid4().hex, created_at=now.isoformat() if now is not None else iso())
    doc["pending"] = row
    return row


def reserve(path: Path, decision: dict) -> dict:
    """Serialize a simulated request before a future side effect."""
    from .runtime_journals import require_writable
    require_writable(path)
    with file_lock(path.with_suffix(".lock")):
        doc = _load(path)
        row = reserve_document(doc, decision)
        save_json(path, doc)
        return row


def unresolved(path: Path) -> list[dict]:
    with file_lock(path.with_suffix(".lock")):
        row = _load(path)["pending"]
        return [row] if row is not None else []


def reconcile_document(doc: dict, receipt: dict, *, now=None) -> None:
    """Apply a correlated fixture receipt inside a caller-owned transaction."""
    row = doc["pending"]
    if not isinstance(receipt, dict):
        raise SupervisorError("invalid receipt")
    if row is None:
        raise SupervisorError("no pending intent")
    if (receipt.get("request_id") != row["request_id"] or
            receipt.get("runtime_id") != row["runtime_id"] or
            receipt.get("task_id") != row["task_id"] or
            receipt.get("source") != "verified_fixture"):
        raise SupervisorError("receipt does not match pending intent")
    status = receipt.get("status")
    if status == "accepted":
        dispatch = receipt.get("dispatch_id")
        if not isinstance(dispatch, str) or not SAFE_ID.fullmatch(dispatch):
            raise SupervisorError("accepted receipt needs dispatch id")
        if row.get("dispatch_id") not in (None, dispatch):
            raise SupervisorError("conflicting dispatch identity")
        row.update(status="accepted", dispatch_id=dispatch)
        return
    if status == "rejected_no_effect":
        if (receipt.get("dispatch_id") is not None or row.get("dispatch_id") is not None
                or receipt.get("no_effect_confirmed") is not True):
            raise SupervisorError("contradictory or unconfirmed rejection")
    elif status == "settled_no_live_worker":
        if (row.get("status") != "accepted" or not row.get("dispatch_id")
                or receipt.get("dispatch_id") != row["dispatch_id"]
                or receipt.get("exit_confirmed") is not True
                or receipt.get("master_reconciled") is not True):
            raise SupervisorError("dispatch exit and authority reconciliation required")
    else:
        raise SupervisorError("uncertain receipt; preserve intent")
    doc["last"] = {**row, "status": status,
                   "dispatch_id": receipt.get("dispatch_id"), "resolved_at": now.isoformat() if now is not None else iso()}
    doc["pending"] = None


def reconcile(path: Path, receipt: dict) -> None:
    """Reconcile a fixture receipt; accepted is not exited."""
    from .runtime_journals import require_writable
    require_writable(path)
    with file_lock(path.with_suffix(".lock")):
        doc = _load(path)
        reconcile_document(doc, receipt)
        save_json(path, doc)
