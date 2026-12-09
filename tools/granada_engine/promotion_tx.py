"""Recoverable local queue/ledger promotion under ledger -> queue locks.

The intent binds exact logical snapshots. No native worker, authority mutation,
rollback of a committed queue, or automatic replay of external side effects.
"""
from __future__ import annotations

import hashlib
import json
import re

from . import ledger, queue
from .config import state_dir
from .store import load_json, save_json
from .util import iso


def path(root, config):
    return state_dir(root,config)/"promotion-intent.json"


def require_clear(root,config):
    marker=path(root,config)
    if marker.exists() or marker.is_symlink():
        raise ledger.LedgerError("pending queue promotion; use ledger recover-promotion")


def digest(doc):
    raw=json.dumps(doc,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _decode(marker):
    fields={"version","before_ledger","before_queue","after_queue","after_ledger",
            "after_ledger_sha","base_revision"}
    if (not isinstance(marker,dict) or set(marker)!=fields
            or type(marker["version"]) is not int or marker["version"]!=1
            or type(marker["base_revision"]) is not int or marker["base_revision"]<0
            or any(not isinstance(marker[k],str) or not re.fullmatch(r"[a-f0-9]{64}",marker[k])
                   for k in ("before_ledger","before_queue","after_queue","after_ledger_sha"))):
        raise ledger.LedgerError("invalid promotion intent; preserve for review")
    target=ledger.validate(marker["after_ledger"])
    if target["revision"]!=marker["base_revision"]+1 or digest(target)!=marker["after_ledger_sha"]:
        raise ledger.LedgerError("promotion ledger target mismatch")
    return marker


def _verify_target(before, after, q):
    """The intended transition may only mark pending rows as queue-owned."""
    if before["revision"]+1!=after["revision"]:
        raise ledger.LedgerError("promotion revision mismatch")
    ledger.validate_bridge(after,q)
    if {k:v for k,v in before.items() if k not in ("tasks","history","revision","updated_at")} != {
            k:v for k,v in after.items() if k not in ("tasks","history","revision","updated_at")}:
        raise ledger.LedgerError("promotion changed non-task scope")
    if len(before["tasks"])!=len(after["tasks"]):
        raise ledger.LedgerError("promotion changed task inventory")
    changed=0
    for old,new in zip(before["tasks"],after["tasks"]):
        if old==new:
            continue
        if ({k:v for k,v in old.items() if k not in ("queued","queued_at","updated_at")} !=
                {k:v for k,v in new.items() if k not in ("queued","queued_at","updated_at")}
                or old["state"]!="pending" or old.get("queued") or new.get("queued") is not True):
            raise ledger.LedgerError("promotion changed task beyond reservation")
        item=queue.get(q,new["id"])
        if (item is None or item["state"]!="pending" or not ledger.queue_matches(new,item)
                or ledger.queue_repository_reserved(q,new,exclude_self=True)):
            raise ledger.LedgerError("promotion target lacks exclusive pending queue row")
        changed+=1
    if not changed:
        raise ledger.LedgerError("empty promotion intent")


def promote_locked(root,config,doc,q,*,limit):
    """Caller owns ledger and queue locks. Write intent, queue, ledger."""
    require_clear(root,config)
    before_ledger=ledger.load(root,config)
    before_queue=queue.load(root,config)
    if digest(before_ledger)!=digest(doc) or digest(before_queue)!=digest(q):
        raise ledger.LedgerError("stale promotion inputs")
    created=ledger.enqueue_ready(root,config,doc,q,limit=limit)
    if digest(doc)==digest(before_ledger) and digest(q)==digest(before_queue):
        return created
    target={**doc,"revision":doc["revision"]+1,"updated_at":iso()}
    ledger.validate(target)
    queue.validate(q)
    _verify_target(before_ledger,target,q)
    if config.get("managed_recovery"):
        from .state_recovery import _no_secrets
        _no_secrets(target)
        _no_secrets(q)
    marker={"version":1,"before_ledger":digest(before_ledger),
            "before_queue":digest(before_queue),"after_queue":digest(q),
            "after_ledger":target,"after_ledger_sha":digest(target),
            "base_revision":before_ledger["revision"]}
    try:
        save_json(path(root,config),marker)
        save_json(queue.path(root,config),q)
        save_json(ledger.path(root,config),target)
        path(root,config).unlink()
    except (OSError,ValueError,RecursionError) as exc:
        raise ledger.LedgerError("promotion interrupted; preserve intent and reconcile") from exc
    doc.update(target)
    return created


def classify(marker,current,q):
    """Pure decision, shared by recovery and operator review."""
    marker=_decode(marker)
    lhash,qhash=digest(current),digest(q)
    if qhash==marker["after_queue"] and lhash==marker["after_ledger_sha"]:
        return "already_committed"
    if qhash==marker["after_queue"] and lhash==marker["before_ledger"]:
        _verify_target(current,marker["after_ledger"],q)
        return "ledger_recoverable"
    if qhash==marker["before_queue"] and lhash==marker["before_ledger"]:
        return "no_queue_commit"
    raise ledger.LedgerError("promotion snapshot conflict; preserve all records")


def inspect_locked(root,config):
    """Read-only, caller owns both locks; no raw task or worker data."""
    marker_path=path(root,config)
    if not marker_path.exists() and not marker_path.is_symlink():
        return {"status":"no_pending_promotion","dispatch_allowed":False}
    try:
        marker=load_json(marker_path,None)
        current=ledger.load(root,config,allow_promotion=True)
        q=queue.load(root,config,allow_promotion=True)
        status=classify(marker,current,q)
    except (OSError,ValueError,RecursionError):
        status="independent_review_required"
    return {"status":status,"dispatch_allowed":False}


def recover_locked(root,config):
    """Caller owns both locks. No writes on ambiguous or changed snapshots."""
    marker_path=path(root,config)
    if not marker_path.exists() and not marker_path.is_symlink():
        return {"status":"no_pending_promotion","dispatch_allowed":False}
    try:
        marker=load_json(marker_path,None)
        current=ledger.load(root,config,allow_promotion=True)
        q=queue.load(root,config,allow_promotion=True)
        status=classify(marker,current,q)
        if status=="ledger_recoverable":
            if config.get("managed_recovery"):
                from .state_recovery import _no_secrets
                _no_secrets(marker["after_ledger"])
                _no_secrets(q)
            save_json(ledger.path(root,config),marker["after_ledger"])
            status="ledger_recovered"
        marker_path.unlink()
        return {"status":status,"dispatch_allowed":False}
    except (OSError,ValueError,RecursionError) as exc:
        raise ledger.LedgerError("promotion recovery requires independent review") from exc
