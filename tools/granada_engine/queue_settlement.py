"""Exact queue-side completion evidence for disposable coordinator fixtures.

A receipt is not process-tree exit, live authority, or a provider invocation.
Recovery replays only a previously recorded local queue transition. It never
runs a verifier, a claim command, a model, or a worktree mutation.
"""
import copy
import hashlib
import json
import re

from . import queue
from .dependency_graph import Graph

HASH=re.compile(r"[0-9a-f]{64}")
MUTABLE=frozenset(("state","last_reason","last_outcome","updated_at","provider",
                   "model","session_id","native_expected","native_feedback",
                   "native_previous_model","candidate_provenance"))
DEPENDENT=frozenset(("state","last_reason","last_outcome","updated_at"))


def digest(row):
    return hashlib.sha256(json.dumps(row,sort_keys=True,separators=(",",":"),
        ensure_ascii=False,allow_nan=False).encode("utf-8")).hexdigest()


def validate(receipt,session):
    if (not isinstance(receipt,dict) or set(receipt)!={"version","session","task","rows"}
            or type(receipt["version"]) is not int or receipt["version"]!=1
            or receipt["session"]!=session["id"] or receipt["task"]!=session["task_id"]
            or session.get("tracked_task_id") or not isinstance(receipt["rows"],list)
            or not 1<=len(receipt["rows"])<=20000):
        raise ValueError("invalid fixture queue settlement")
    ids=set()
    primary=None
    for change in receipt["rows"]:
        if (not isinstance(change,dict) or set(change)!={"id","before","after","set"}
                or not isinstance(change["id"],str) or not change["id"] or change["id"] in ids
                or any(not isinstance(change[k],str) or not HASH.fullmatch(change[k]) for k in ("before","after"))
                or change["before"]==change["after"] or not isinstance(change["set"],dict)
                or not change["set"] or not set(change["set"])<=(MUTABLE if change["id"]==receipt["task"] else DEPENDENT)):
            raise ValueError("invalid fixture queue settlement row")
        if change["id"]!=receipt["task"] and (change["set"].get("state")!="blocked"
                or change["set"].get("last_outcome")!="dependency_failed"):
            raise ValueError("invalid fixture dependent settlement")
        if change["id"]==receipt["task"]:
            primary=change["set"].get("state")
        ids.add(change["id"])
    if primary not in ("done","failed","blocked","pending"):
        raise ValueError("fixture settlement lacks resolved primary outcome")
    if len(ids)>1 and primary!="failed":
        raise ValueError("fixture settlement may propagate only terminal failure")
    return receipt


def _scope(doc,root,changed):
    """A recorded failure can propagate only through changed descendants.

    A completed/running intermediate or an unchanged pending intermediate
    is not a valid path for this receipt. Later appends are not its effects.
    """
    graph=Graph(doc["items"],queue.DEPENDENCY_BLOCKING)
    seen={root}
    frontier=[root]
    while frontier:
        for row in graph.children.get(frontier.pop(),()):
            if row["id"] in changed and row["id"] not in seen:
                seen.add(row["id"])
                frontier.append(row["id"])
    if seen!=changed:
        raise ValueError("fixture settlement changed unrelated scope")
    return seen


def _target(row,session):
    if (row.get("repository")!=session.get("repository") or row.get("branch")!=session.get("branch")
            or row.get("tracked_task_id") or row["state"] not in ("done","failed","blocked","pending")):
        raise ValueError("fixture settlement target ownership conflict")
    if row["state"]=="pending":
        if any(row.get(k) is not None for k in ("session_id","provider","model")):
            raise ValueError("fixture retry retains stale session ownership")
    elif any(row.get(k)!=session.get(v) for k,v in
             (("session_id","id"),("provider","provider"),("model","model"))):
        raise ValueError("fixture settlement target ownership conflict")


def _ownership(row,session):
    if (row.get("state")!="running" or row.get("session_id")!=session["id"]
            or row.get("tracked_task_id") or any(row.get(k)!=session.get(k)
               for k in ("repository","branch","provider","model"))):
        raise ValueError("fixture settlement queue ownership conflict")


def prepare(session,before,after):
    queue.guard_continuity(before,after)
    old={r["id"]:r for r in before["items"]}
    new={r["id"]:r for r in after["items"]}
    if list(old)!=list(new) or {k:v for k,v in before.items() if k!="items"}!={k:v for k,v in after.items() if k!="items"}:
        raise ValueError("fixture settlement changed queue inventory")
    _ownership(old[session["task_id"]],session)
    _target(new[session["task_id"]],session)
    changed={ident for ident,row in old.items() if row!=new[ident]}
    permitted=_scope(before,session["task_id"],changed)
    if new[session["task_id"]]["state"]=="failed":
        # A receipt is the complete failure effect at prepare time, not a
        # selectable subset of descendants. Reuse the queue's actual traversal
        # on an isolated copy; later appends remain outside this receipt.
        shadow=copy.deepcopy(before["items"])
        descendants=Graph(shadow,queue.DEPENDENCY_BLOCKING).descendants(
            session["task_id"],lambda row: row.update(state="blocked"))
        if changed!={session["task_id"],*descendants}:
            raise ValueError("fixture settlement omitted pending descendants")
    rows=[]
    for ident,row in old.items():
        target=new[ident]
        if row==target:
            continue
        if ident not in permitted or not set(row)<=set(target):
            raise ValueError("fixture settlement changed unrelated scope")
        if ident!=session["task_id"] and row["state"]!="pending":
            raise ValueError("fixture dependent settlement requires pending preimage")
        delta={k:copy.deepcopy(v) for k,v in target.items() if k not in row or row[k]!=v}
        rows.append({"id":ident,"before":digest(row),"after":digest(target),"set":delta})
    result={"version":1,"session":session["id"],"task":session["task_id"],"rows":rows}
    validate(result,session)
    return result


def reconcile(doc,session):
    """Return a staged copy or exact already-applied state; no file effects."""
    queue.validate(doc)
    receipt=validate(session["queue_settlement"],session)
    permitted=_scope(doc,session["task_id"],{r["id"] for r in receipt["rows"]})
    live={r["id"]:r for r in doc["items"]}
    before,after=0,0
    staged=copy.deepcopy(dict(doc))
    staged_rows={r["id"]:r for r in staged["items"]}
    for change in receipt["rows"]:
        ident=change["id"]
        if ident not in permitted or ident not in live:
            raise ValueError("fixture settlement scope conflict")
        row=live[ident]
        value=digest(row)
        if value==change["after"]:
            if any(k not in row or row[k]!=v for k,v in change["set"].items()):
                raise ValueError("fixture settlement target fields mismatch")
            after+=1
        elif value==change["before"]:
            before+=1
            if ident==session["task_id"]:
                _ownership(row,session)
            elif row["state"]!="pending":
                raise ValueError("fixture dependent settlement requires pending preimage")
            target=staged_rows[ident]
            target.update(copy.deepcopy(change["set"]))
            if digest(target)!=change["after"]:
                raise ValueError("fixture settlement target digest mismatch")
        else:
            raise ValueError("fixture settlement queue preimage conflict")
    if before and after:
        raise ValueError("fixture settlement mixed queue generation")
    queue.guard_continuity(doc,staged)
    primary=staged_rows[session["task_id"]]
    _target(primary,session)
    if (session["state"]=="finished")!=(primary["state"]=="done"):
        raise ValueError("fixture settlement terminal outcome conflict")
    return staged, bool(before)
