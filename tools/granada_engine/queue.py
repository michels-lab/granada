"""Persistent work queue for the Granada Engine.

The queue survives process death: every transition is written atomically to
``queue.json`` so an interrupted engine resumes exactly where it stopped.
"""

from __future__ import annotations

import copy
import os
from contextlib import contextmanager
from pathlib import Path

from .config import state_dir
from .store import load_json, save_json
from .util import iso

VERSION = 1
STATES = ("pending", "running", "done", "blocked", "failed", "cancelled")
TERMINAL = ("done", "failed", "cancelled")
PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


class QueueError(ValueError):
    """Raised for an unusable queue mutation."""


def path(root: Path, config: dict) -> Path:
    return state_dir(root, config) / "queue.json"


def load(root: Path, config: dict) -> dict:
    doc = load_json(path(root, config), {"version": VERSION, "items": []})
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        raise QueueError(f"corrupt queue at {path(root, config)}")
    doc.setdefault("version", VERSION)
    return doc


def save(root: Path, config: dict, doc: dict) -> None:
    # Only the coordinator updates existing items. CLI processes may append
    # between its load and save, including while verification is running.
    with _writer(root, config):
        ids = {item["id"] for item in doc["items"]}
        new = [i for i in load(root, config)["items"] if i["id"] not in ids]
        save_json(path(root, config), {**doc, "items": doc["items"] + new})


@contextmanager
def _writer(root: Path, config: dict):
    lock = path(root, config).with_suffix(".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield  # Closing the handle releases the OS lock, also on process death.


def append_items(root: Path, config: dict, items: list[dict]) -> dict:
    with _writer(root, config):
        doc = load(root, config)
        for item in items:
            add(doc, item)
        save_json(path(root, config), doc)
    return doc


def make_item(
    *,
    item_id: str,
    title: str,
    repository: str,
    brief: str,
    source: str | None = None,
    branch: str | None = None,
    context: list[str] | None = None,
    priority: str = "P1",
    tracked_task_id: str | None = None,
    verify_command: list[str] | None = None,
    max_attempts: int = 3,
) -> dict:
    if not item_id or not str(item_id).strip():
        raise QueueError("queue item id is required")
    if priority not in PRIORITY_ORDER:
        raise QueueError(f"priority must be one of {sorted(PRIORITY_ORDER)}")
    if not brief or not str(brief).strip():
        raise QueueError(f"queue item {item_id} needs a non-empty brief")
    return {
        "id": item_id,
        "title": title or item_id,
        "repository": repository,
        "source": source,
        "branch": branch,
        "brief": brief,
        "context": list(context or []),
        "priority": priority,
        "tracked_task_id": tracked_task_id,
        "verify_command": list(verify_command) if verify_command else None,
        "state": "pending",
        "attempts": 0,
        "max_attempts": max_attempts,
        "provider": None,
        "model": None,
        "session_id": None,
        "created_at": iso(),
        "updated_at": iso(),
        "last_reason": None,
        "last_outcome": None,
    }


def add(doc: dict, item: dict) -> dict:
    existing = {entry.get("id") for entry in doc.get("items", [])}
    if item["id"] in existing:
        raise QueueError(f"queue item {item['id']} already exists")
    doc.setdefault("items", []).append(item)
    return item


def get(doc: dict, item_id: str) -> dict | None:
    return next((entry for entry in doc.get("items", []) if entry.get("id") == item_id), None)


def touch(item: dict, *, state: str | None = None, reason: str | None = None,
          outcome: str | None = None) -> None:
    if state is not None:
        if state not in STATES:
            raise QueueError(f"unknown queue state {state!r}")
        item["state"] = state
    if reason is not None:
        item["last_reason"] = reason
    if outcome is not None:
        item["last_outcome"] = outcome
    item["updated_at"] = iso()


def order_key(item: dict) -> tuple:
    return (
        PRIORITY_ORDER.get(item.get("priority", "P3"), 9),
        item.get("created_at", ""),
        item.get("id", ""),
    )


def pending(doc: dict, *, skip: set[str] | None = None) -> list[dict]:
    blocked = skip or set()
    return sorted(
        [entry for entry in doc.get("items", []) if entry.get("state") == "pending"
         and entry.get("id") not in blocked],
        key=order_key,
    )


def counts(doc: dict) -> dict[str, int]:
    tally = {state: 0 for state in STATES}
    for entry in doc.get("items", []):
        tally[entry.get("state", "pending")] = tally.get(entry.get("state"), 0) + 1
    tally["total"] = len(doc.get("items", []))
    return tally


def requeue(item: dict, reason: str) -> None:
    """Return an interrupted or retried item to the pending pool."""
    item["provider"] = None
    item["model"] = None
    item["session_id"] = None
    touch(item, state="pending", reason=reason)


def snapshot(doc: dict) -> dict:
    return copy.deepcopy(doc)
