"""Recoverable local queue/ledger promotion under ledger -> queue locks.

The intent binds exact logical snapshots. No native worker, authority mutation,
rollback of a committed queue, or automatic replay of external side effects.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile

from . import ledger, queue
from .config import state_dir
from .store import MAX_STATE_BYTES, save_json
from . import strict_json
from .util import iso


def path(root, config):
    return state_dir(root,config)/"promotion-intent.json"


def witness_path(root, config):
    return state_dir(root, config) / "promotion-witness.json"


def _present(path):
    return path.exists() or path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def require_clear(root,config):
    if any(_present(p) for p in (path(root,config), witness_path(root,config))):
        raise ledger.LedgerError("pending queue promotion; use ledger recover-promotion")


def digest(doc):
    raw=json.dumps(doc,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _replay(before, before_queue, limit, stamp):
    """Reproduce the *whole* deterministic reservation, including history.

    No clock, external provider or dispatch effect is consulted during replay.
    """
    before = ledger.validate(before)
    before_queue = queue.validate(before_queue)
    if (type(limit) is not int or limit < 1
            or not isinstance(stamp, str) or ledger._moment(stamp) is None):
        raise ledger.LedgerError("invalid promotion replay inputs")
    doc, q = copy.deepcopy(before), copy.deepcopy(before_queue)
    created = ledger.enqueue_ready(None, {}, doc, q, limit=limit, stamp=stamp)
    if doc == before and q == before_queue:
        raise ledger.LedgerError("empty promotion intent")
    target = {**doc, "revision": before["revision"] + 1, "updated_at": stamp}
    ledger.validate_bridge(target, q)
    return target, q, created


def _decode(marker):
    fields = {"version", "before_ledger", "before_queue", "after_queue", "after_ledger",
              "after_ledger_sha", "base_revision", "before_ledger_doc", "before_queue_doc",
              "limit", "stamp"}
    if (not isinstance(marker, dict) or set(marker) != fields
            or type(marker["version"]) is not int or marker["version"] != 2
            or type(marker["base_revision"]) is not int or marker["base_revision"] < 0
            or any(not isinstance(marker[k], str) or not re.fullmatch(r"[a-f0-9]{64}", marker[k])
                   for k in ("before_ledger", "before_queue", "after_queue", "after_ledger_sha"))):
        raise ledger.LedgerError("invalid or legacy promotion intent; preserve for review")
    before, q = marker["before_ledger_doc"], marker["before_queue_doc"]
    target, after_q, _ = _replay(before, q, marker["limit"], marker["stamp"])
    if (before["revision"] != marker["base_revision"]
            or digest(before) != marker["before_ledger"] or digest(q) != marker["before_queue"]
            or digest(after_q) != marker["after_queue"] or target != marker["after_ledger"]
            or digest(target) != marker["after_ledger_sha"]):
        raise ledger.LedgerError("promotion transition differs from exact deterministic replay")
    return marker


def _snapshot(marker_path):
    if marker_path.is_symlink() or getattr(marker_path, "is_junction", lambda: False)():
        raise ledger.LedgerError("unsafe promotion marker")
    with marker_path.open("rb") as stream:
        if os.fstat(stream.fileno()).st_nlink != 1:
            raise ledger.LedgerError("aliased promotion marker")
        raw = stream.read(MAX_STATE_BYTES + 1)
    if len(raw) > MAX_STATE_BYTES:
        raise ledger.LedgerError("promotion intent exceeds bound")
    return raw, _decode(strict_json.loads(raw.decode("utf-8")))


def _publish_new(marker_path, marker):
    # Atomic no-clobber publication before either live file is changed.
    raw = (json.dumps(marker, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")
    if len(raw) > MAX_STATE_BYTES:
        raise ledger.LedgerError("promotion intent exceeds bound; no state changed")
    _decode(strict_json.loads(raw.decode("utf-8")))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=marker_path.parent, prefix=".promotion-intent-",
                                         suffix=".tmp", delete=False) as stream:
            temporary = marker_path.with_name(os.path.basename(stream.name))
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, marker_path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    if _snapshot(marker_path) != (raw, marker):
        raise ledger.LedgerError("published promotion intent changed")
    return raw, marker


def _pair(root, config):
    """Witness-first publication, marker-first retirement.

    A surviving witness can classify the exact transaction after a missing
    primary marker; a primary without its earlier witness is ambiguous.
    """
    marker_path, witness = path(root,config), witness_path(root,config)
    if not _present(witness):
        raise ledger.LedgerError("promotion witness missing; preserve all records")
    snapshot = _snapshot(witness)
    primary = _present(marker_path)
    if primary and _snapshot(marker_path) != snapshot:
        raise ledger.LedgerError("promotion copies disagree; preserve all records")
    if _snapshot(witness) != snapshot or _present(marker_path) != primary:
        raise ledger.LedgerError("promotion copies changed during observation")
    return (*snapshot, primary)


def _bookend(root, config, snapshot, expected_status):
    if _pair(root,config) != snapshot:
        raise ledger.LedgerError("promotion copies changed; preserve all records")
    current = ledger.load(root, config, allow_promotion=True)
    q = queue.load(root, config, allow_promotion=True)
    if classify(snapshot[1], current, q) != expected_status:
        raise ledger.LedgerError("promotion records changed; preserve all records")
    if _pair(root,config) != snapshot:
        raise ledger.LedgerError("promotion copies changed; preserve all records")


def _retire(root, config, snapshot, expected_status):
    _bookend(root, config, snapshot, expected_status)
    if snapshot[2]:
        path(root,config).unlink()
        snapshot = (*snapshot[:2], False)
    # A crash here leaves the witness to prevent unguarded new mutations.
    _bookend(root, config, snapshot, expected_status)
    witness_path(root,config).unlink()


def promote_locked(root,config,doc,q,*,limit):
    """Caller owns ledger and queue locks. Write intent, queue, ledger."""
    require_clear(root,config)
    before_ledger=ledger.load(root,config)
    before_queue=queue.load(root,config)
    if digest(before_ledger)!=digest(doc) or digest(before_queue)!=digest(q):
        raise ledger.LedgerError("stale promotion inputs")
    stamp = iso()
    staged, proposed = copy.deepcopy(dict(before_ledger)), copy.deepcopy(dict(before_queue))
    created = ledger.enqueue_ready(root, config, staged, proposed, limit=limit, stamp=stamp)
    if staged == before_ledger and proposed == before_queue:
        return created
    target, exact_queue, exact_created = _replay(before_ledger, dict(before_queue), limit, stamp)
    if proposed != exact_queue or created != exact_created:
        raise ledger.LedgerError("promotion staging differs from deterministic replay")
    if config.get("managed_recovery"):
        from .state_recovery import _no_secrets
        for value in (target, proposed, before_ledger, before_queue):
            _no_secrets(value)
    marker = {"version": 2, "before_ledger": digest(before_ledger),
              "before_queue": digest(before_queue), "after_queue": digest(proposed),
              "after_ledger": target, "after_ledger_sha": digest(target),
              "base_revision": before_ledger["revision"], "before_ledger_doc": dict(before_ledger),
              "before_queue_doc": dict(before_queue), "limit": limit, "stamp": stamp}
    try:
        witness = _publish_new(witness_path(root,config), marker)
        primary = _publish_new(path(root, config), marker)
        if witness != primary:
            raise ledger.LedgerError("promotion publication copies differ")
        snapshot = (*witness, True)
        _bookend(root, config, snapshot, "no_queue_commit" if marker["after_queue"] != marker["before_queue"] else "ledger_recoverable")
        if digest(proposed) != marker["before_queue"]:
            save_json(queue.path(root, config), proposed)
            _bookend(root, config, snapshot, "ledger_recoverable")
        else:
            # Adoption of a pre-existing matching queue has no queue effect.
            _bookend(root, config, snapshot, "ledger_recoverable")
        save_json(ledger.path(root, config), target)
        _retire(root, config, snapshot, "already_committed")
    except (OSError, ValueError, RecursionError) as exc:
        raise ledger.LedgerError("promotion interrupted; preserve intent and reconcile") from exc
    if isinstance(doc, ledger.LedgerSnapshot):
        doc.accept(target)
    else:
        doc.update(target)
    q.update(proposed)
    if isinstance(q, queue.QueueSnapshot):
        q.baseline = copy.deepcopy(dict(q))
    return created


def classify(marker,current,q):
    """Pure decision, shared by recovery and operator review."""
    marker=_decode(marker)
    lhash,qhash=digest(current),digest(q)
    if qhash==marker["after_queue"] and lhash==marker["after_ledger_sha"]:
        return "already_committed"
    if qhash==marker["after_queue"] and lhash==marker["before_ledger"]:
        return "ledger_recoverable"
    if qhash==marker["before_queue"] and lhash==marker["before_ledger"]:
        return "no_queue_commit"
    raise ledger.LedgerError("promotion snapshot conflict; preserve all records")


def inspect_locked(root,config):
    """Read-only, caller owns both locks; no raw task or worker data."""
    if not any(_present(p) for p in (path(root,config),witness_path(root,config))):
        return {"status":"no_pending_promotion","dispatch_allowed":False}
    try:
        snapshot = _pair(root,config)
        current=ledger.load(root,config,allow_promotion=True)
        q=queue.load(root,config,allow_promotion=True)
        status=classify(snapshot[1],current,q)
        _bookend(root, config, snapshot, status)
    except (OSError,ValueError,RecursionError):
        status="independent_review_required"
    return {"status":status,"dispatch_allowed":False}


def recover_locked(root,config):
    """Caller owns both locks. No writes on ambiguous or changed snapshots."""
    if not any(_present(p) for p in (path(root,config),witness_path(root,config))):
        return {"status":"no_pending_promotion","dispatch_allowed":False}
    try:
        snapshot = _pair(root,config)
        marker = snapshot[1]
        current=ledger.load(root,config,allow_promotion=True)
        q=queue.load(root,config,allow_promotion=True)
        status=classify(marker,current,q)
        _bookend(root, config, snapshot, status)
        if status=="ledger_recoverable":
            if config.get("managed_recovery"):
                from .state_recovery import _no_secrets
                _no_secrets(marker["after_ledger"])
                _no_secrets(q)
            save_json(ledger.path(root,config),marker["after_ledger"])
            _retire(root, config, snapshot, "already_committed")
            status="ledger_recovered"
        else:
            _retire(root, config, snapshot, status)
        return {"status":status,"dispatch_allowed":False}
    except (OSError,ValueError,RecursionError) as exc:
        raise ledger.LedgerError("promotion recovery requires independent review") from exc
