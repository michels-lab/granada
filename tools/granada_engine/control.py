"""Durable operator control inbox.

The dashboard and other local clients never mutate engine journals directly.
They append a validated, non-destructive request to ``control.json`` and the
live engine consumes it on its next loop iteration. Only pause and resume are
accepted: start, stop, provider launches and releases remain explicit
operator/CLI decisions.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from .config import state_dir
from .store import file_lock, load_json, save_json
from .util import iso, redact

VERSION = 1
ACTIONS = ("pause", "resume")
MAX_PENDING = 20
MAX_HISTORY = 100
ACTOR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:-]{0,79}$")


class ControlError(ValueError):
    """Invalid or exhausted control inbox."""


def path(root: Path, config: dict) -> Path:
    return state_dir(root, config) / "control.json"


def _empty() -> dict:
    return {"version": VERSION, "pending": [], "history": [], "updated_at": None}


def load(root: Path, config: dict) -> dict:
    doc = load_json(path(root, config), _empty())
    if not isinstance(doc, dict):
        raise ControlError(f"corrupt control inbox at {path(root, config)}")
    doc.setdefault("version", VERSION)
    doc.setdefault("pending", [])
    doc.setdefault("history", [])
    if not isinstance(doc["pending"], list) or not isinstance(doc["history"], list):
        raise ControlError(f"corrupt control inbox at {path(root, config)}")
    return doc


def _save(root: Path, config: dict, doc: dict) -> None:
    doc["updated_at"] = iso()
    doc["history"] = doc["history"][-MAX_HISTORY:]
    save_json(path(root, config), doc)


def request_action(
    root: Path,
    config: dict,
    *,
    action: str,
    actor: str = "dashboard",
    campaign: str | None = None,
    note: str | None = None,
) -> dict:
    if action not in ACTIONS:
        raise ControlError(f"action must be one of {list(ACTIONS)}")
    if not isinstance(actor, str) or not ACTOR_RE.fullmatch(actor):
        raise ControlError("actor must be a short safe identifier")
    if campaign is not None and (not isinstance(campaign, str) or len(campaign) > 300):
        raise ControlError("campaign selector is too long")
    with file_lock(path(root, config).with_suffix(".lock")):
        doc = load(root, config)
        duplicate = next(
            (entry for entry in doc["pending"]
             if entry.get("action") == action and entry.get("campaign") == campaign),
            None,
        )
        if duplicate is not None:
            return duplicate
        if len(doc["pending"]) >= MAX_PENDING:
            raise ControlError("control inbox is full; wait for the engine to consume it")
        entry = {
            "id": uuid.uuid4().hex[:16],
            "action": action,
            "actor": actor,
            "campaign": campaign,
            "note": redact(note, 300) if note else None,
            "requested_at": iso(),
        }
        doc["pending"].append(entry)
        _save(root, config, doc)
        return entry


def drain(root: Path, config: dict, *, consumer: str = "engine") -> list[dict]:
    """Take every pending action exactly once; safe on repeated calls."""
    with file_lock(path(root, config).with_suffix(".lock")):
        doc = load(root, config)
        taken = list(doc["pending"])
        if not taken:
            return []
        doc["pending"] = []
        for entry in taken:
            entry["consumed_at"] = iso()
            entry["consumed_by"] = consumer
            doc["history"].append(entry)
        _save(root, config, doc)
        return taken


def peek(root: Path, config: dict) -> list[dict]:
    return list(load(root, config)["pending"])


def status(root: Path, config: dict) -> dict:
    doc = load(root, config)
    return {
        "pending": len(doc["pending"]),
        "recent": doc["history"][-10:],
        "actions": list(ACTIONS),
    }
