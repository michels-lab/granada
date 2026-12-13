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
from datetime import datetime

from .config import state_dir
from . import strict_json
from .store import file_lock, load_json_custody, save_json, verify_retained_state, MAX_STATE_BYTES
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


def _time(value):
    if not isinstance(value,str):
        raise ControlError("invalid control timestamp")
    try:
        result = datetime.fromisoformat(value.replace("Z","+00:00"))
    except (ValueError,OverflowError) as exc:
        raise ControlError("invalid control timestamp") from exc
    if result.tzinfo is None:
        raise ControlError("control timestamp requires timezone")
    return result


def validate(doc):
    if (not isinstance(doc,dict) or type(doc.get("version")) is not int
            or doc["version"] != VERSION or not isinstance(doc.get("pending"),list)
            or not isinstance(doc.get("history"),list) or len(doc["pending"]) > MAX_PENDING
            or len(doc["history"]) > MAX_HISTORY):
        raise ControlError("invalid durable control inbox")
    ids=set()
    for consumed, rows in ((True,doc["history"]),(False,doc["pending"])):
        for entry in rows:
            if (not isinstance(entry,dict) or not isinstance(entry.get("id"),str)
                    or not re.fullmatch(r"[0-9a-f]{16}",entry["id"]) or entry["id"] in ids
                    or entry.get("action") not in ACTIONS
                    or not isinstance(entry.get("actor"),str) or not ACTOR_RE.fullmatch(entry["actor"])
                    or (entry.get("campaign") is not None and
                        (not isinstance(entry["campaign"],str) or len(entry["campaign"])>300))
                    or (entry.get("note") is not None and
                        (not isinstance(entry["note"],str) or len(entry["note"])>300))):
                raise ControlError("invalid or duplicate control request")
            requested=_time(entry.get("requested_at"))
            if consumed:
                if (not isinstance(entry.get("consumed_by"),str) or not ACTOR_RE.fullmatch(entry["consumed_by"])
                        or _time(entry.get("consumed_at"))<requested):
                    raise ControlError("invalid control acknowledgement")
            elif "consumed_at" in entry or "consumed_by" in entry:
                raise ControlError("pending control already acknowledged")
            ids.add(entry["id"])
    return doc


def guard_continuity(old, new):
    """Compare durable FIFO receipts to a retained generation.

    The bounded consumed history may rotate only with a verifiable exact
    overlapping suffix. A completely rotated history is not proof of a
    request's acknowledgement; hold rather than infer.
    """
    old, new = validate(old), validate(new)
    before, after = old["history"], new["history"]
    overlap = next((n for n in range(min(len(before), len(after)), 0, -1)
                    if before[-n:] == after[:n]), 0)
    if before and (not overlap or (overlap < len(before) and len(after) != MAX_HISTORY)):
        raise ControlError("retained control receipt history lost")
    additions = after[overlap:]
    prior_ids = {row["id"] for row in before}
    if any(row["id"] in prior_ids for row in additions + new["pending"]):
        raise ControlError("consumed request identity reused")
    pending = old["pending"]
    settled = 0
    for row in additions:
        if settled == len(pending):
            break
        original = {key: value for key, value in row.items()
                    if key not in ("consumed_at", "consumed_by")}
        if original != pending[settled]:
            raise ControlError("control request overtaken or rewritten")
        settled += 1
    remaining = pending[settled:]
    if new["pending"][:len(remaining)] != remaining:
        raise ControlError("pending request lost or rewritten")
    if any(row["id"] in {entry["id"] for entry in pending} for row in additions[settled:]):
        raise ControlError("pending request replayed")
    return new


def _load_snapshot(root: Path, config: dict):
    target = path(root, config)
    if config.get("recovery_vault"):
        from . import state_recovery
        state_recovery.require_primary(root, config)
    retained,doc=load_json_custody(target,_empty())
    validate(doc)
    _require_custody(root,config,retained)
    return retained,doc

    
def _require_custody(root,config,retained):
    try:
        verify_retained_state(path(root,config),MAX_STATE_BYTES,retained)
    except (OSError,ValueError) as exc:
        raise ControlError("control preimage changed; preserve inbox") from exc


def load(root: Path, config: dict) -> dict:
    return _load_snapshot(root, config)[1]


def _save(root: Path, config: dict, doc: dict, *, expected_retained):
    doc["updated_at"] = iso()
    doc["history"] = doc["history"][-MAX_HISTORY:]
    raw=expected_retained[0]
    before=_empty() if raw is None else strict_json.loads(raw.decode("utf-8"))
    guard_continuity(before,doc)
    published=save_json(path(root,config),doc,expected_retained=expected_retained)
    _require_custody(root,config,published)
    return published


def request_action(
    root: Path,
    config: dict,
    *,
    action: str,
    actor: str = "dashboard",
    campaign: str | None = None,
    note: str | None = None,
) -> dict:
    if config.get("managed_recovery"):
        raise ControlError("managed offline profile has no runtime control authority")
    if action not in ACTIONS:
        raise ControlError(f"action must be one of {list(ACTIONS)}")
    if not isinstance(actor, str) or not ACTOR_RE.fullmatch(actor):
        raise ControlError("actor must be a short safe identifier")
    if campaign is not None and (not isinstance(campaign, str) or len(campaign) > 300):
        raise ControlError("campaign selector is too long")
    with file_lock(path(root, config).with_suffix(".lock")):
        retained, doc = _load_snapshot(root, config)
        # The legacy consumer applies a global mode, even when a campaign
        # label is supplied. Only adjacent identical requests can collapse;
        # an intervening request for another label may change that mode.
        last = doc["pending"][-1] if doc["pending"] else None
        duplicate = last if last and last.get("campaign") == campaign and last["action"] == action else None
        if duplicate is not None:
            _require_custody(root,config,retained)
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
        _save(root, config, doc, expected_retained=retained)
        return entry


def consume(root: Path, config: dict, apply, *, consumer: str = "engine") -> list[dict]:
    """Apply each request before durable acknowledgement, under one inbox lock.

    The callback must be idempotent using the request ID. Failed application
    leaves the head pending; later requests never overtake it.
    """
    if config.get("managed_recovery"):
        raise ControlError("managed offline profile cannot consume control requests")
    if not isinstance(consumer,str) or not ACTOR_RE.fullmatch(consumer):
        raise ControlError("consumer must be a short safe identifier")
    applied=[]
    with file_lock(path(root, config).with_suffix(".lock")):
        retained, doc = _load_snapshot(root,config)
        while doc["pending"]:
            entry=dict(doc["pending"][0])
            stamp=iso()
            if (_time(stamp)<_time(entry["requested_at"]) or
                    (doc["history"] and _time(stamp)<_time(doc["history"][-1]["consumed_at"]))):
                raise ControlError("control clock rollback")
            _require_custody(root,config,retained)
            apply(entry)
            _require_custody(root,config,retained)
            taken=doc["pending"].pop(0)
            taken.update(consumed_at=stamp,consumed_by=consumer)
            doc["history"].append(taken)
            retained=_save(root,config,doc,expected_retained=retained)
            applied.append(taken)
        _require_custody(root,config,retained)
    return applied


def drain(root: Path, config: dict, *, consumer: str = "engine") -> list[dict]:
    """Legacy explicit receipt drain; not used to apply engine state."""
    if config.get("managed_recovery"):
        raise ControlError("managed offline profile cannot drain control requests")
    if not isinstance(consumer,str) or not ACTOR_RE.fullmatch(consumer):
        raise ControlError("consumer must be a short safe identifier")
    with file_lock(path(root, config).with_suffix(".lock")):
        retained, doc = _load_snapshot(root, config)
        taken = list(doc["pending"])
        if not taken:
            return []
        doc["pending"] = []
        for entry in taken:
            entry["consumed_at"] = iso()
            entry["consumed_by"] = consumer
            doc["history"].append(entry)
        _save(root, config, doc, expected_retained=retained)
        return taken


def peek(root: Path, config: dict) -> list[dict]:
    return list(load(root, config)["pending"])


def status(root: Path, config: dict) -> dict:
    doc = load(root, config)
    return {
        "pending": len(doc["pending"]),
        "recent": doc["history"][-10:],
        "actions": [] if config.get("managed_recovery") else list(ACTIONS),
    }
