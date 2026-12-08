"""Local durable intent interlock for a future Orca adapter.

This module is not called by the production engine or public preview. It
records no commands and cannot dispatch anything. Tests use temporary paths.
An unresolved request is never cleared by a timer or a missing observation.
"""
from __future__ import annotations

import uuid
from pathlib import Path
from .store import file_lock, load_json, save_json
from .util import iso
from .supervisor import SupervisorError, SAFE_ID


def _load(path):
    doc = load_json(path, {"version": 1, "pending": None, "last": None})
    if not isinstance(doc, dict) or doc.get("version") != 1 or "pending" not in doc:
        raise SupervisorError("invalid intent journal")
    if doc["pending"] is not None and not isinstance(doc["pending"], dict):
        raise SupervisorError("invalid pending intent")
    return doc


def reserve(path: Path, decision: dict) -> dict:
    """Serialize a simulated request before a future side effect."""
    if decision.get("mode") != "development_preview" or decision.get("dispatch_allowed") is not False:
        raise SupervisorError("expected development preview")
    if decision.get("decision") != "propose_coordinator":
        raise SupervisorError("no proposal to reserve")
    fields = ("task_id", "repository", "coordinator", "runtime_id", "master_sha")
    for field in fields:
        if not isinstance(decision.get(field), str) or not SAFE_ID.fullmatch(decision[field]):
            raise SupervisorError("invalid intent " + field)
    with file_lock(path.with_suffix(".lock")):
        doc = _load(path)
        if doc["pending"] is not None:
            raise SupervisorError("unresolved intent; inspect authoritative receipt")
        # This journal guards one request, not master task ownership. Never
        # treat a local reservation as permission to execute a task.
        row = {k: decision[k] for k in fields}
        row.update(request_id=uuid.uuid4().hex, created_at=iso())
        doc["pending"] = row
        save_json(path, doc)
        return row


def unresolved(path: Path) -> list[dict]:
    with file_lock(path.with_suffix(".lock")):
        row = _load(path)["pending"]
        return [row] if row is not None else []


def reconcile(path: Path, receipt: dict) -> None:
    """Clear only an exactly correlated, explicit simulation receipt.

    Real-runtime authenticity, dispatch ownership and durable master claims
    must be checked by a future adapter before calling this API.
    """
    with file_lock(path.with_suffix(".lock")):
        doc = _load(path)
        row = doc["pending"]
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
        elif status == "rejected_no_effect":
            if receipt.get("dispatch_id") is not None:
                raise SupervisorError("contradictory receipt")
        else:
            raise SupervisorError("uncertain receipt; preserve intent")
        doc["last"] = {**row, "status": status,
                       "dispatch_id": receipt.get("dispatch_id"), "resolved_at": iso()}
        doc["pending"] = None
        save_json(path, doc)
