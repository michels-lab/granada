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

from . import ledger, queue
from .config import state_dir
from .store import MAX_STATE_BYTES, save_json, retain_state, verify_retained_state, publish_new_bytes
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
    queue.guard_continuity(before_queue,q)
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


def _snapshot(marker_path, *, with_custody=False):
    try:
        retained = retain_state(marker_path,MAX_STATE_BYTES)
        raw = retained[0]
        if raw is None:
            raise ValueError("missing promotion marker")
        result=(raw,_decode(strict_json.loads(raw.decode("utf-8"))))
        verify_retained_state(marker_path,MAX_STATE_BYTES,retained)
    except (OSError,ValueError,RecursionError) as exc:
        raise ledger.LedgerError("unsafe or changed promotion marker; preserve for review") from exc
    return (result,retained) if with_custody else result


def _publish_new(marker_path, marker):
    # Atomic no-clobber publication before either live file is changed.
    raw = (json.dumps(marker, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")
    if len(raw) > MAX_STATE_BYTES:
        raise ledger.LedgerError("promotion intent exceeds bound; no state changed")
    _decode(strict_json.loads(raw.decode("utf-8")))
    retained=(raw,publish_new_bytes(marker_path,raw,prefix=".promotion-intent-"))
    verify_retained_state(marker_path,MAX_STATE_BYTES,retained)
    return (raw,marker),retained


def _pair(root, config):
    """Witness-first publication, marker-first retirement.

    A surviving witness can classify the exact transaction after a missing
    primary marker; a primary without its earlier witness is ambiguous.
    """
    marker_path, witness = path(root,config), witness_path(root,config)
    if not _present(witness):
        raise ledger.LedgerError("promotion witness missing; preserve all records")
    snapshot,witness_custody = _snapshot(witness,with_custody=True)
    primary_custody=retain_state(marker_path,MAX_STATE_BYTES)
    primary=primary_custody[0] is not None
    if primary and primary_custody[0]!=snapshot[0]:
        raise ledger.LedgerError("promotion copies disagree; preserve all records")
    result=(*snapshot,primary,{marker_path:primary_custody,witness:witness_custody})
    _require_pair(result)
    return result


def _require_pair(snapshot):
    for member,retained in snapshot[3].items():
        verify_retained_state(member,MAX_STATE_BYTES,retained)


def _bookend(root, config, snapshot, expected_status, *, previous=None):
    _require_pair(snapshot)
    current = ledger.load(root,config,allow_promotion=True)
    q = queue.load(root,config,allow_promotion=True)
    if classify(snapshot[1],current,q)!=expected_status:
        raise ledger.LedgerError("promotion records changed; preserve all records")
    if previous is not None:
        for source,retained in previous.items():
            verify_retained_state(source,MAX_STATE_BYTES,retained)
    current.require_custody()
    q.require_custody()
    _require_pair(snapshot)
    return current,q


def _retire(root,config,snapshot,expected_status,*,previous):
    _bookend(root,config,snapshot,expected_status,previous=previous)
    if snapshot[2]:
        path(root,config).unlink()
        snapshot[3][path(root,config)]=(None,None)
        snapshot=(*snapshot[:2],False,snapshot[3])
    # A crash here leaves the witness to prevent unguarded new mutations.
    _bookend(root,config,snapshot,expected_status,previous=previous)
    witness_path(root,config).unlink()


def promote_locked(root,config,doc,q,*,limit):
    """Caller owns ledger and queue locks. Write intent, queue, ledger."""
    require_clear(root,config)
    before_ledger=ledger.load(root,config)
    before_queue=queue.load(root,config)
    if digest(before_ledger)!=digest(doc) or digest(before_queue)!=digest(q):
        raise ledger.LedgerError("stale promotion inputs")
    if isinstance(doc,ledger.LedgerSnapshot):
        doc.require_custody()
    if isinstance(q,queue.QueueSnapshot):
        q.require_custody()
    before_ledger.require_custody()
    before_queue.require_custody()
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
        witness,witness_custody = _publish_new(witness_path(root,config),marker)
        primary,primary_custody = _publish_new(path(root,config),marker)
        if witness!=primary:
            raise ledger.LedgerError("promotion publication copies differ")
        snapshot=(*witness,True,{path(root,config):primary_custody,witness_path(root,config):witness_custody})
        lpath,qpath=ledger.path(root,config),queue.path(root,config)
        previous={lpath:before_ledger.retained,qpath:before_queue.retained}
        _bookend(root,config,snapshot,"no_queue_commit" if marker["after_queue"]!=marker["before_queue"] else "ledger_recoverable",previous=previous)
        if digest(proposed)!=marker["before_queue"]:
            previous[qpath]=save_json(qpath,proposed,expected_retained=previous[qpath])
        _bookend(root,config,snapshot,"ledger_recoverable",previous=previous)
        previous[lpath]=save_json(lpath,target,expected_retained=previous[lpath],max_bytes=ledger.MAX_LEDGER_BYTES)
        _retire(root,config,snapshot,"already_committed",previous=previous)
    except (OSError, ValueError, RecursionError) as exc:
        raise ledger.LedgerError("promotion interrupted; preserve intent and reconcile") from exc
    if isinstance(doc, ledger.LedgerSnapshot):
        doc.accept(target,previous[lpath])
    else:
        doc.update(target)
    q.update(proposed)
    if isinstance(q, queue.QueueSnapshot):
        q.accept(previous[qpath])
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
        _bookend(root,config,snapshot,status,previous={current.source:current.retained,q.source:q.retained})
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
        previous={current.source:current.retained,q.source:q.retained}
        _bookend(root,config,snapshot,status,previous=previous)
        if status=="ledger_recoverable":
            if config.get("managed_recovery"):
                from .state_recovery import _no_secrets
                _no_secrets(marker["after_ledger"])
                _no_secrets(q)
            previous[current.source]=save_json(current.source,marker["after_ledger"],expected_retained=previous[current.source],max_bytes=ledger.MAX_LEDGER_BYTES)
            _retire(root,config,snapshot,"already_committed",previous=previous)
            status="ledger_recovered"
        else:
            _retire(root,config,snapshot,status,previous=previous)
        return {"status":status,"dispatch_allowed":False}
    except (OSError,ValueError,RecursionError) as exc:
        raise ledger.LedgerError("promotion recovery requires independent review") from exc
