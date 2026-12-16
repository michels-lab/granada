"""Persistent supervisor cycle, development-only fixture adapter.

Combines task selection, one outstanding intent, quota-group quarantine and
settlement into a single OS-locked atomic journal. No provider, GitHub, Orca
or shell invocation. Real receipt authentication and runtime fencing remain
production gates; this implementation never grants dispatch permission.
"""
from __future__ import annotations

import copy
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import supervisor, supervisor_intent, master_bridge, supervisor_authority, supervisor_provider_policy
from .store import file_lock, save_json

MODE = "development_supervisor_cycle"
LIMIT = 1000


def _empty(version=1):
    doc = {"version": version, "mode": MODE, "pending": None, "last": None,
           "quota_holds": [], "excluded": [], "history": []}
    if version == 2:
        doc["account_edges"] = []
    return doc


def _load(path, version=1, *, with_raw=False, with_custody=False):
    doc, retained = supervisor_intent.read_journal(path, _empty(version), with_custody=True)
    doc = validate(doc)
    if doc["version"] != version:
        raise supervisor.SupervisorError("cycle authority version changed; preserve original journal")
    supervisor_intent.require_custody(path, retained)
    return (doc, retained) if with_custody else (doc, retained[0]) if with_raw else doc


def _package_identity(row):
    return {key: row[key] for key in ("repository", *supervisor_authority.FIELDS)}


def _retry_bindings(doc):
    """Recover exact package scope from append-only attempts; no new state store."""
    if doc["version"] != 2:
        return {}
    bindings = {}
    for row in doc["history"]:
        if row["status"] == "rejected_no_effect" and row["task_id"] not in doc["excluded"]:
            bindings[row["task_id"]] = _package_identity(row)
    return bindings


def validate(doc):
    """Shared structural validation; no writes and no authority inference."""
    if (not isinstance(doc, dict) or type(doc.get("version")) is not int or doc.get("version") not in (1, 2) or doc.get("mode") != MODE
            or "pending" not in doc or "last" not in doc
            or (doc["pending"] is not None and not isinstance(doc["pending"], dict))
            or any(not isinstance(doc.get(k), list) for k in ("quota_holds", "excluded", "history"))
            or any(len(doc[k]) > LIMIT for k in ("quota_holds", "excluded", "history"))):
        raise supervisor.SupervisorError("invalid cycle journal; preserve for review")
    package_bound = doc["version"] == 2
    fields = set(_empty())
    # Old schema-2 records remain readable; absent history is not invented.
    if not fields <= set(doc) <= fields | ({"account_edges","capacity_review_required"} if package_bound else set()):
        raise supervisor.SupervisorError("invalid cycle journal fields")
    if "capacity_review_required" in doc and doc["capacity_review_required"] is not True:
        raise supervisor.SupervisorError("invalid capacity review marker")
    if "account_edges" in doc:
        if not isinstance(doc["account_edges"], list):
            raise supervisor.SupervisorError("invalid account edge history")
        supervisor_provider_policy.edge_pairs(doc["account_edges"])
    if doc["pending"] is not None:
        supervisor_intent.validate_row(doc["pending"], cycle=True, package_bound=package_bound)
    if doc["last"] is not None:
        supervisor_intent.validate_row(doc["last"], cycle=True, terminal=True, package_bound=package_bound)
    held = set()
    for r in doc["quota_holds"]:
        if (not isinstance(r, dict) or set(r) != {"agent", "group", "reason"}
                or r.get("agent") not in supervisor.ORDER
                or not isinstance(r.get("group"), str) or not supervisor.SAFE_ID.fullmatch(r["group"])
                or r.get("reason") not in ("quota_exhausted", "billing_required")
                or ((r["agent"], r["group"], r["reason"]) if package_bound else
                    (r["agent"], r["group"])) in held):
            raise supervisor.SupervisorError("invalid quota hold journal")
        held.add((r["agent"], r["group"], r["reason"]) if package_bound else
                 (r["agent"], r["group"]))
    if (any(not isinstance(v, str) or not supervisor.SAFE_ID.fullmatch(v) for v in doc["excluded"])
            or len(set(doc["excluded"])) != len(doc["excluded"])):
        raise supervisor.SupervisorError("invalid exclusion journal")
    seen, dispatches, packages = set(), set(), {}
    previous_resolution = None
    finished = set()
    expected_excluded, legacy_rejected = set(), set()
    for row in doc["history"]:
        if package_bound:
            supervisor_intent.validate_row(row, cycle=True, terminal=True, package_bound=True)
            if row["request_id"] in seen:
                raise supervisor.SupervisorError("duplicate package settlement history")
            seen.add(row["request_id"])
            identity = _package_identity(row)
            task = row["task_id"]
            if (task in finished or (task in packages and packages[task] != identity)
                    or (previous_resolution is not None and _stamp(row["created_at"]) < previous_resolution)):
                raise supervisor.SupervisorError("package attempt history identity or chronology changed")
            packages[task] = identity
            previous_resolution = _stamp(row["resolved_at"])
            if row["status"] == "settled_no_live_worker":
                dispatch = (row["runtime_id"], row["dispatch_id"])
                if dispatch in dispatches or task not in doc["excluded"]:
                    raise supervisor.SupervisorError("duplicate dispatch or missing settled task exclusion")
                dispatches.add(dispatch)
                finished.add(task)
                expected_excluded.add(task)
            elif "rejection_reason" not in row:
                # An earlier legacy quota rejection can precede a later
                # terminal completion of the same task. Its missing reason
                # cannot be inferred from the final exclusion inventory.
                legacy_rejected.add(task)
            elif row["rejection_reason"]=="rejected":
                expected_excluded.add(task)
                finished.add(task)
            elif {"agent":row["coordinator"],"group":row["quota_group"],
                  "reason":row["rejection_reason"]} not in doc["quota_holds"]:
                raise supervisor.SupervisorError("quota rejection lacks durable direct hold")
            continue
        if (not isinstance(row, dict) or set(row) != {"task_id", "agent", "status", "request_id"}
                or not isinstance(row.get("task_id"), str) or not supervisor.SAFE_ID.fullmatch(row["task_id"])
                or row.get("agent") not in supervisor.ORDER
                or row.get("status") not in ("rejected_no_effect", "settled_no_live_worker")
                or not isinstance(row.get("request_id"), str)
                or not supervisor_intent.REQUEST.fullmatch(row["request_id"])
                or row["request_id"] in seen):
            raise supervisor.SupervisorError("invalid cycle history")
        seen.add(row["request_id"])
    if package_bound and (not expected_excluded.issubset(doc["excluded"])
            or not set(doc["excluded"]).issubset(expected_excluded | legacy_rejected)):
        raise supervisor.SupervisorError("cycle exclusions contradict terminal receipt history")
    if doc["pending"] is not None and doc["pending"]["request_id"] in seen:
        raise supervisor.SupervisorError("pending request already settled")
    if package_bound and doc["pending"] is not None:
        row = doc["pending"]
        task = row["task_id"]
        if (task in doc["excluded"] or (task in packages and packages[task] != _package_identity(row))
                or (previous_resolution is not None and _stamp(row["created_at"]) < previous_resolution)
                or (row.get("status") == "accepted" and (row["runtime_id"], row["dispatch_id"]) in dispatches)):
            raise supervisor.SupervisorError("pending package contradicts settled attempt history")
    if bool(doc["history"]) != (doc["last"] is not None):
        raise supervisor.SupervisorError("cycle settlement checkpoint missing")
    if doc["last"] is not None:
        last = doc["last"]
        expected = last if package_bound else {"task_id": last["task_id"], "agent": last["coordinator"],
                                  "status": last["status"], "request_id": last["request_id"]}
        if doc["history"][-1] != expected:
            raise supervisor.SupervisorError("cycle settlement checkpoint mismatch")
    return doc


def inspect_file(path):
    """Read-only structural inspection of an existing fixture journal."""
    from . import coordination_status
    try:
        doc = supervisor_intent.read_journal(path, None)
    except supervisor.SupervisorError:
        doc = {}
    return coordination_status.supervisor(doc)


def _output(decision, **fields):
    return {"mode": MODE, "decision": decision, "dispatch_allowed": False,
            "production_hold": True, **fields}


def _stamp(value):
    if not isinstance(value, str):
        raise supervisor.SupervisorError("receipt timestamp missing")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        raise supervisor.SupervisorError("invalid receipt timestamp") from None
    if dt.tzinfo is None:
        raise supervisor.SupervisorError("receipt timestamp must be timezone aware")
    return dt


def _receipt_census(snapshot, row, receipt, now):
    """A receipt must agree with the complete independent fixture census.

    Missing rows alone cannot prove rejection; the explicit no-effect
    receipt is still required. Any contradictory worker evidence preserves
    the durable request. Active independent work never becomes a retry
    authorization merely because the target is settled.
    """
    status = receipt.get("status")
    # Terminal no-effect/exit claims require observations at or after the
    # receipt, not merely TTL-fresh observations from before it. Acceptance
    # itself does not release capacity and may retain partial observations.
    boundary = (_stamp(receipt["observed_at"])
                if status in ("rejected_no_effect", "settled_no_live_worker") else None)
    census = supervisor.runtime_census(snapshot, row["runtime_id"], now, schema=2,
                                      not_before=boundary)
    if status == "rejected_no_effect":
        if (not census["manual_complete"] or census["uncertain_dispatches"]
                or census["uncertain_sessions"]):
            raise supervisor.SupervisorError("no-effect rejection requires complete unambiguous census")
        # A worker for this exact request proves effects even after exit.
        # An unbound same-task worker is ambiguous, not evidence of absence.
        for kind, records, active in (
                ("worker",census["workers"],census["active_dispatches"]),
                ("manual session",census["sessions"],census["active_sessions"])):
            for ident,value in records.items():
                request=value.get("request_id")
                task=value.get("task_id")
                repo=value.get("repository")
                same_repo=repo is not None and repo.casefold()==row["repository"].casefold()
                if (request==row["request_id"]
                        or (request is None and task==row["task_id"])
                        or (ident in active and (same_repo or repo is None or task==row["task_id"]))):
                    raise supervisor.SupervisorError("rejection contradicts observed "+kind)
    elif status in ("accepted", "settled_no_live_worker"):
        if status == "settled_no_live_worker":
            if (not census["manual_complete"] or census["uncertain_dispatches"]
                    or census["uncertain_sessions"]):
                raise supervisor.SupervisorError("settlement requires complete unambiguous census")
            # The target's exit is insufficient if another active writer can
            # still be touching that task or repository. Known independent
            # work is preserved and is not an obstacle to recording closure.
            def conflicts(value):
                repository = value.get("repository")
                task = value.get("task_id")
                return (value.get("request_id") == row["request_id"]
                        or task == row["task_id"]
                        or repository is None
                        or repository.casefold() == row["repository"].casefold())
            if (any(conflicts(census["workers"][ident]) for ident in census["active_dispatches"])
                    or any(conflicts(census["sessions"][ident]) for ident in census["active_sessions"])):
                raise supervisor.SupervisorError("settlement scope still has active or unbound work")
        # Correlated manual observations are a separate census surface.
        # They cannot contradict the identity of an accepted/settled request.
        for ident,manual in census["sessions"].items():
            if manual.get("request_id")==row["request_id"]:
                if (any(manual.get(key)!=row[key] for key in ("task_id","repository","runtime_id"))
                        or ident in census["uncertain_sessions"]):
                    raise supervisor.SupervisorError("receipt contradicts correlated manual session")
        dispatch = receipt.get("dispatch_id")
        for ident, worker in census["workers"].items():
            if ident == dispatch or worker.get("request_id") == row["request_id"]:
                if (ident != dispatch or worker.get("runtime_id") != row["runtime_id"]
                        or any(worker.get(key) != row[key] for key in
                               ("request_id", "task_id", "repository"))):
                    raise supervisor.SupervisorError("receipt contradicts observed dispatch identity")
                if ident in census["uncertain_dispatches"]:
                    raise supervisor.SupervisorError("receipt dispatch observation uncertain")
    return census


def _settlement_worker(snapshot, row, observed, now):
    # Do not settle against an empty list, duplicate identity, partial scope,
    # stale census or a receipt that contradicts the target worker.
    workers = supervisor._array(snapshot.get("workers"), "workers")
    seen = set()
    match = None
    for value in workers:
        w = supervisor._object(value, "worker")
        ident = supervisor._id(w.get("dispatch_id"), "dispatch id")
        if ident in seen:
            raise supervisor.SupervisorError("duplicate dispatch in settlement census")
        seen.add(ident)
        if ident == row.get("dispatch_id"):
            match = w
    if (match is None or match.get("runtime_id") != row["runtime_id"]
            or match.get("state") != "stopped" or match.get("exit_confirmed") is not True
            or match.get("request_id") != row["request_id"] or match.get("task_id")!=row["task_id"]
            or match.get("repository")!=row["repository"]
            or not supervisor._fresh(match.get("observed_at"), now)
            or _stamp(match["observed_at"]) < observed
            or _stamp(match["observed_at"]) > _stamp(snapshot["observed_at"])):
        raise supervisor.SupervisorError("independent stopped-worker observation required")


def _settlement_authority(snapshot,row,receipt,observed,now):
    master=snapshot.get("master")
    if (not isinstance(master,dict) or master.get("fresh_fetch") is not True
            or not supervisor._fresh(master.get("observed_at"),now)
            or not isinstance(master.get("sha"),str) or not supervisor.SHA.fullmatch(master["sha"])
            or master["sha"]==row["master_sha"] or receipt.get("settled_master_sha")!=master["sha"]
            or _stamp(master["observed_at"])<_stamp(row["accepted_at"])
            or _stamp(master["observed_at"])>_stamp(snapshot["observed_at"])):
        raise supervisor.SupervisorError("fresh later handoff authority missing")
    claims=master.get("claims")
    if not isinstance(claims,dict):
        raise supervisor.SupervisorError("claim archive missing")
    active=master_bridge.validate_claims(claims)
    if row["task_id"] in active or any(c["repository"].casefold()==row["repository"].casefold()
                                       for c in active.values()):
        raise supervisor.SupervisorError("repository claim remains active")
    handoffs=master.get("handoffs")
    if not isinstance(handoffs,dict) or not isinstance(handoffs.get("latest"),dict) or not isinstance(handoffs.get("history"),list):
        raise supervisor.SupervisorError("handoff archive missing")
    handoff=handoffs["latest"].get(row["task_id"])
    ident=receipt.get("settled_handoff_id")
    if (not isinstance(ident,str) or not supervisor.SAFE_ID.fullmatch(ident)
            or not isinstance(handoff,dict) or handoff.get("handoff_id")!=ident
            or [v for v in handoffs["history"] if isinstance(v,dict) and v.get("handoff_id")==ident]!=[handoff]
            or handoff.get("task_id")!=row["task_id"] or handoff.get("repository")!=row["repository"]
            or (handoff.get("status"),handoff.get("evidence_status")) not in (("completed","verified"),("released","blocked"))
            or not isinstance(handoff.get("from_owner"),str) or not handoff["from_owner"]
            or handoff.get("from_role")!="app-maintainer"
            or not isinstance(handoff.get("branch"),str) or not handoff["branch"]
            or not _stamp(row["accepted_at"])<=_stamp(handoff.get("created_at"))<=_stamp(master["observed_at"])):
        raise supervisor.SupervisorError("unique correlated handoff missing")
    archived=[v for v in claims["history"] if isinstance(v,dict) and v.get("handoff_id")==ident]
    if len(archived)!=1:
        raise supervisor.SupervisorError("unique archived claim closure missing")
    claim=archived[0]
    if (any(claim.get(k)!=v for k,v in (("task_id",row["task_id"]),("repository",row["repository"]),
                    ("owner",handoff["from_owner"]),("branch",handoff["branch"]),("role",handoff["from_role"]),
                    ("status",handoff["status"])))
            or not _stamp(row["created_at"])<=_stamp(claim.get("claimed_at"))<=_stamp(claim.get("heartbeat_at"))<=_stamp(claim.get("closed_at"))
            or _stamp(claim["closed_at"])!=_stamp(handoff["created_at"])):
        raise supervisor.SupervisorError("archived closure identity or chronology conflict")
    if handoff["status"]=="completed" and (handoff.get("blockers") or handoff.get("remaining_work")
            or not isinstance(handoff.get("validations"),list) or not handoff["validations"]):
        raise supervisor.SupervisorError("completed fixture handoff lacks verification")


def _receipt_digest(receipt):
    """Commit the semantic identity of a terminal fixture receipt.

    Unknown extension fields have no effect. The exact observation time,
    request scope, disposition and its required evidence fields are retained.
    """
    import hashlib
    import json
    fields=("source","status","request_id","runtime_id","task_id","repository",
            "coordinator","master_sha","quota_group","created_at","observed_at","dispatch_id",
            *supervisor_authority.FIELDS)
    status=receipt.get("status")
    if status=="rejected_no_effect":
        fields+=("reason","no_effect_confirmed")
    elif status=="settled_no_live_worker":
        fields+=("exit_confirmed","master_reconciled","settled_master_sha","settled_handoff_id")
    else:
        raise supervisor.SupervisorError("terminal fixture receipt required")
    try:
        value={key:receipt.get(key) for key in fields}
        if any(v is not None and type(v) not in (str,bool) for v in value.values()):
            raise ValueError("invalid receipt identity")
        raw=json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,
                       allow_nan=False).encode("ascii")
        if len(raw)>16384:
            raise ValueError("receipt identity exceeds bound")
        return hashlib.sha256(raw).hexdigest()
    except (ValueError,TypeError,RecursionError) as exc:
        raise supervisor.SupervisorError("invalid terminal receipt identity") from exc


def _replayed_receipt(doc,receipt):
    """Acknowledge a previously committed exact terminal receipt without writing.

    This is a historical acknowledgement, not a renewed runtime observation
    or permission to proceed. Never apply it to a different pending request.
    """
    if doc["version"]!=2 or not isinstance(receipt,dict):
        return None
    matches=[row for row in doc["history"] if row["request_id"]==receipt.get("request_id")]
    if not matches:
        return None
    row=matches[0]
    digest=row.get("receipt_sha256")
    if digest is None or _receipt_digest(receipt)!=digest:
        raise supervisor.SupervisorError("historical receipt differs or requires independent review")
    return _output("receipt_already_recorded",reason=row["status"],
                   request_id=row["request_id"],historical_only=True,
                   pending_preserved=doc["pending"] is not None,
                   continuation=_output("hold",reason="historical acknowledgement; use fresh tick"))


def _receipt(doc, snapshot, receipt, now):
    row = doc["pending"]
    if not isinstance(receipt, dict) or row is None:
        raise supervisor.SupervisorError("no matching outstanding request")
    package_bound = doc["version"] == 2
    fields = ("request_id", "runtime_id", "task_id", "repository", "coordinator", "master_sha", "quota_group")
    if package_bound:
        fields += supervisor_authority.FIELDS
    for key in fields:
        if receipt.get(key) != row.get(key) or not isinstance(row.get(key), str):
            raise supervisor.SupervisorError("receipt identity mismatch")
    if (receipt.get("source") != "verified_fixture"
            or snapshot.get("runtime_id") != row["runtime_id"]
            or snapshot.get("scope_complete") is not True
            or not supervisor._fresh(receipt.get("observed_at"), now)
            or not supervisor._fresh(snapshot.get("observed_at"), now)
            or str(snapshot.get("host", "")).casefold() != supervisor.LAB):
        raise supervisor.SupervisorError("receipt observation not verified")
    observed = _stamp(receipt["observed_at"])
    created = _stamp(row.get("created_at"))
    if (receipt.get("created_at") != row.get("created_at")
            or observed < created or observed > _stamp(snapshot["observed_at"])
            or (row.get("accepted_at") is not None and observed < _stamp(row["accepted_at"]))):
        raise supervisor.SupervisorError("receipt chronology contradicts durable intent")
    status = receipt.get("status")
    if package_bound:
        _receipt_census(snapshot, row, receipt, now)
    if status == "rejected_no_effect":
        if receipt.get("no_effect_confirmed") is not True:
            raise supervisor.SupervisorError("absence of side effects unconfirmed")
        reason = receipt.get("reason")
        if reason not in ("quota_exhausted", "billing_required", "rejected"):
            raise supervisor.SupervisorError("unknown rejection reason")
    elif status == "settled_no_live_worker":
        _settlement_worker(snapshot, row, observed, now)
        if package_bound:
            proof = supervisor_authority.settlement(snapshot, row, receipt, observed, now)
        else:
            _settlement_authority(snapshot,row,receipt,observed,now)
    elif status != "accepted":
        raise supervisor.SupervisorError("uncertain receipt; preserve intent")

    supervisor_intent.reconcile_document(doc, receipt, now=now)
    if package_bound and status == "settled_no_live_worker":
        doc["last"]["settlement_proof"] = proof
    if status == "accepted":
        # Preserve the first acceptance time; repeated same-dispatch receipt
        # cannot move the original acceptance boundary forward.
        row.setdefault("accepted_at", receipt["observed_at"])
        return _output("preserve", request_id=row["request_id"],
                       reason="accepted request remains outstanding")
    if package_bound:
        doc["last"]["receipt_sha256"]=_receipt_digest(receipt)
        if status=="rejected_no_effect":
            doc["last"]["rejection_reason"]=receipt["reason"]
    if len(doc["history"]) >= LIMIT:
        raise supervisor.SupervisorError("cycle history full; manual archive required")
    if status == "rejected_no_effect" and receipt["reason"] in ("quota_exhausted", "billing_required"):
        # Quarantine every known alias of the same account at rejection.
        # A later inventory rename must not restore an already held agent.
        providers=snapshot.get("providers")
        if package_bound:
            # The terminal receipt must fit the graph reserved at admission.
            # Newly observed edges are optional growth, handled separately.
            census=supervisor_provider_policy.inventory(providers)
            current=census.get(row["coordinator"])
            if current is not None and current["quota_group"]!=row["quota_group"]:
                raise supervisor.SupervisorError("rejection account identity changed")
            providers=[]
        new = supervisor_provider_policy.rejection_holds(
            providers, row["coordinator"], row["quota_group"],
            receipt["reason"], doc["quota_holds"],
            **({"runtime": row["runtime_id"], "now": now,
                "snapshot_at": snapshot["observed_at"],
                "account_edges": doc.get("account_edges", [])} if package_bound else {}))
        if len(doc["quota_holds"]) + len(new) > LIMIT:
            raise supervisor.SupervisorError("quota history full")
        doc["quota_holds"].extend(new)
    elif row["task_id"] not in doc["excluded"]:
        if len(doc["excluded"]) >= LIMIT:
            raise supervisor.SupervisorError("exclusion history full")
        doc["excluded"].append(row["task_id"])
    doc["history"].append(copy.deepcopy(doc["last"]) if package_bound else
                           {"task_id": row["task_id"], "agent": row["coordinator"],
                            "status": status, "request_id": row["request_id"]})
    return _output("reconciled", reason=status)


def _mark_capacity_review(doc):
    """Persist a one-way hold instead of pretending omitted evidence is complete."""
    from .store import _json_bytes
    if doc.get("capacity_review_required") is True:
        return False
    candidate={**doc,"capacity_review_required":True}
    _json_bytes(candidate,max_bytes=supervisor_intent.MAX_JOURNAL_BYTES)
    doc["capacity_review_required"]=True
    return True


def _observe_quota(doc, snapshot, now):
    if (doc["version"] != 2 or snapshot.get("source") != "verified_fixture"
            or str(snapshot.get("host", "")).casefold() != supervisor.LAB
            or snapshot.get("scope_complete") is not True
            or not supervisor._fresh(snapshot.get("observed_at"), now)):
        return []
    runtime = supervisor._id(snapshot.get("runtime_id"), "runtime id")
    pending = doc["pending"]
    if pending is not None and (runtime != pending["runtime_id"]
            or _stamp(snapshot["observed_at"]) < _stamp(pending["created_at"])):
        return []
    existing = doc.get("account_edges", [])
    edges = supervisor_provider_policy.verified_edges(
        snapshot.get("providers"), runtime, now, snapshot["observed_at"], existing)
    if doc.get("capacity_review_required") is True:
        return False
    if len(existing) + len(edges) > LIMIT:
        return _mark_capacity_review(doc)
    expanded = supervisor_provider_policy.expand_holds(
        snapshot.get("providers"), runtime, now, snapshot["observed_at"], doc["quota_holds"],
        account_edges=existing + edges)
    if len(doc["quota_holds"]) + len(expanded) > LIMIT:
        return _mark_capacity_review(doc)
    if not (edges or expanded):
        return False
    candidate=copy.deepcopy(doc)
    if edges:
        candidate.setdefault("account_edges", []).extend(edges)
    candidate["quota_holds"].extend(expanded)
    from .store import _json_bytes
    try:
        # Leave space for an explicit incomplete-evidence marker, even idle.
        _json_bytes({**candidate,"capacity_review_required":True},
                    max_bytes=supervisor_intent.MAX_JOURNAL_BYTES)
    except ValueError:
        return _mark_capacity_review(doc)
    if pending is not None and not _terminal_headroom(candidate,pending):
        return _mark_capacity_review(doc)
    doc.update(candidate)
    return True


def _terminal_headroom(doc, row):
    """Reserve capacity for normal settlement and known account failure.

    Model the current verified graph, including transitive aliases, without
    storing synthetic receipts or holds. Future graph expansion may require
    independent review; it does not authorize discarding historical evidence.
    """
    from .store import _json_bytes
    if len(doc["history"]) >= LIMIT or len(doc["excluded"]) >= LIMIT:
        return False
    projected = copy.deepcopy(doc)
    terminal = {**row, "status":"settled_no_live_worker",
                "dispatch_id":"d"*180,
                "accepted_at":"2000-01-01T00:00:00.000000+00:00",
                "resolved_at":"2000-01-01T00:00:00.000000+00:00"}
    if doc["version"] == 2:
        terminal.update(receipt_sha256="a"*64,
                        settlement_proof={"handoff_id":"h"*180,
                            "master_sha":"b"*40,"candidate_sha":"c"*40,
                            "evidence_sha256":"e"*64,"handoff_sha256":"f"*64})
        history=terminal
    else:
        history={"task_id":row["task_id"],"agent":row["coordinator"],
                 "status":"settled_no_live_worker","request_id":row["request_id"]}
    projected["pending"]=None
    projected["last"]=terminal
    projected["history"].append(history)
    if row["task_id"] not in projected["excluded"]:
        projected["excluded"].append(row["task_id"])
    try:
        if doc["version"] == 2:
            projected["capacity_review_required"]=True
            accepted=copy.deepcopy(doc)
            accepted["capacity_review_required"]=True
            accepted["pending"]={**row,"status":"accepted","dispatch_id":"d"*180,
                                 "accepted_at":terminal["accepted_at"]}
            _json_bytes(accepted,max_bytes=supervisor_intent.MAX_JOURNAL_BYTES)
        _json_bytes(projected,max_bytes=supervisor_intent.MAX_JOURNAL_BYTES)
        if doc["version"] == 2:
            # Quota/billing rejection can grow the journal more than ordinary
            # settlement if the verified account component has many aliases.
            for reason in ("quota_exhausted","billing_required"):
                rejected=copy.deepcopy(doc)
                rejected["capacity_review_required"]=True
                record={**row,"status":"rejected_no_effect","dispatch_id":None,
                        "resolved_at":terminal["resolved_at"],"receipt_sha256":"a"*64,
                        "rejection_reason":reason}
                rejected["pending"]=None
                rejected["last"]=record
                rejected["history"].append(record)
                rejected["quota_holds"].extend(supervisor_provider_policy.rejection_holds(
                    [],row["coordinator"],row["quota_group"],reason,rejected["quota_holds"],
                    runtime=row["runtime_id"],account_edges=rejected.get("account_edges",[])))
                if len(rejected["quota_holds"])>LIMIT:
                    return False
                _json_bytes(rejected,max_bytes=supervisor_intent.MAX_JOURNAL_BYTES)
    except ValueError:
        return False
    return True


def _propose(path, doc, retained, snapshot, now):
    """Plan from one fresh observation and commit at most one proposal."""
    def persist():
        nonlocal retained
        retained = save_json(path, doc, expected_retained=retained,
                             max_bytes=supervisor_intent.MAX_JOURNAL_BYTES)

    def finish(decision, **fields):
        supervisor_intent.require_custody(path, retained)
        return _output(decision, **fields)

    version = doc["version"]
    if (not isinstance(snapshot, dict) or snapshot.get("source") != "verified_fixture"
            or type(snapshot.get("schema")) is not int or snapshot["schema"] != version):
        raise supervisor.SupervisorError("development fixture adapter/version required")
    if doc["pending"] is not None:
        # Negative observations can be retained while a request is pending;
        # they cannot clear its identity or authorize a substitute.
        expanded = _observe_quota(doc, snapshot, now)
        if expanded:
            validate(doc)
            persist()
        return finish("hold", reason="outstanding intent; no duplicate proposal",
                       request_id=doc["pending"]["request_id"],
                       capacity_review_required=doc.get("capacity_review_required",False))

    if doc.get("capacity_review_required") is True:
        return finish("hold",reason="incomplete quota evidence; independent archive review required",
                       capacity_review_required=True)
    observed = copy.deepcopy(snapshot)
    master = observed.get("master")
    last = doc["last"]
    boundary = None
    if version == 2 and last is not None:
        # A new proposal must not be driven by an observation preceding the
        # durable resolution, even if the old observation is still TTL-fresh.
        boundary = _stamp(last["resolved_at"])
        if (not supervisor._fresh(observed.get("observed_at"), now)
                or _stamp(observed["observed_at"]) < boundary
                or not isinstance(master, dict)
                or not supervisor._fresh(master.get("observed_at"), now)
                or _stamp(master["observed_at"]) < boundary):
            return finish("hold", reason="fresh observation after durable resolution required")
        if (last["status"] == "settled_no_live_worker"
                and master.get("sha") == last["master_sha"]):
            return finish("hold", reason="master observation precedes settled handoff")
    if version == 2 and any(row["status"]=="rejected_no_effect" and "rejection_reason" not in row
                            for row in doc["history"]):
        return finish("hold",reason="historical rejection disposition requires independent review")
    if version == 2 and any(row["status"]=="settled_no_live_worker" for row in doc["history"]):
        if not isinstance(master,dict) or not supervisor_authority.retained_settlements(master,doc["history"]):
            return finish("hold",reason="retained settlement authority changed or requires independent review")
    if isinstance(master, dict) and isinstance(master.get("excluded"), list):
        master["excluded"] = master["excluded"] + doc["excluded"]
    decision = supervisor.evaluate(observed, now=now, quota_holds=doc["quota_holds"],
                                   retry_bindings=_retry_bindings(doc),
                                   account_edges=doc.get("account_edges", []), not_before=boundary)
    # Account evidence is independent of whether a task happens to be ready.
    # Preview uses the same closure before selecting a candidate.
    expanded = _observe_quota(doc, observed, now)
    if doc.get("capacity_review_required") is True:
        if expanded:
            validate(doc)
            persist()
        return finish("hold",reason="incomplete quota evidence; independent archive review required",
                       capacity_review_required=True)
    if decision["decision"] != "propose_coordinator":
        if expanded:
            validate(doc)
            persist()
        return finish(decision["decision"], reason=decision["reason"],
                       task_withheld=decision.get("task_withheld", {}), withheld=decision.get("withheld", {}))
    selected = next(p for p in observed["providers"] if p["agent"] == decision["coordinator"])
    row = supervisor_intent.reserve_document(doc, decision, now=now, package_bound=version == 2)
    row["quota_group"] = selected["quota_group"]
    if not _terminal_headroom(doc,row):
        # Retain independently observed account evidence, never a new
        # outstanding request that cannot record an ordinary closure.
        doc["pending"]=None
        if expanded:
            validate(doc)
            persist()
        return finish("hold",reason="insufficient durable terminal capacity; independent archive review required")
    validate(doc)
    persist()
    return finish("proposal_recorded", intent=copy.deepcopy(row))


def tick(path, snapshot, *, receipt=None, now=None, next_snapshot=None):
    """One restart-safe transition, optionally continuing a resolved schema-2 fixture.

    Two durable commits under the same writer guard: first settle the exact
    outstanding receipt, then plan at most one successor from a separately
    supplied observation. A failed or interrupted second commit must never
    erase a successful settlement. Accepted/ambiguous receipts never advance.
    No real adapter invocation or execution permission is provided.
    """
    if not isinstance(snapshot, dict) or snapshot.get("source") != "verified_fixture":
        raise supervisor.SupervisorError("development fixture adapter required")
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise supervisor.SupervisorError("clock must be timezone aware")
    version = snapshot.get("schema")
    if type(version) is not int or version not in (1, 2):
        raise supervisor.SupervisorError("unsupported fixture cycle schema")
    if next_snapshot is not None and (version != 2 or receipt is None):
        raise supervisor.SupervisorError("continuation requires a schema-2 receipt")
    path = Path(path)
    from .runtime_journals import require_writable
    require_writable(path)
    with file_lock(path.with_suffix(".lock")):
        doc, retained = _load(path, version, with_custody=True)
        if doc["last"] is not None and now < _stamp(doc["last"]["resolved_at"]):
            raise supervisor.SupervisorError("cycle clock precedes durable settlement")
        if doc["pending"] is not None and now < _stamp(doc["pending"]["created_at"]):
            raise supervisor.SupervisorError("cycle clock precedes durable intent")
        if receipt is None:
            return _propose(path, doc, retained, snapshot, now)
        replay = _replayed_receipt(doc,receipt)
        if replay is not None:
            supervisor_intent.require_custody(path, retained)
            return replay
        result = _receipt(doc, snapshot, receipt, now)
        _observe_quota(doc, snapshot, now)
        validate(doc)
        published = save_json(path, doc, expected_retained=retained,
                              max_bytes=supervisor_intent.MAX_JOURNAL_BYTES)
        supervisor_intent.require_custody(path, published)
        if doc.get("capacity_review_required") is True:
            result["capacity_review_required"]=True
        if next_snapshot is None:
            return result
        if doc["pending"] is not None:
            return _output("preserve", settlement=result,
                           continuation=_output("hold", reason="accepted request remains outstanding"))
        committed, new_retained = _load(path, version, with_custody=True)
        supervisor_intent.require_custody(path, published)
        if committed != doc or new_retained[0] != published[0]:
            raise supervisor.SupervisorError("settlement preimage changed; preserve journal")
        # Invalid next input cannot undo the already committed settlement.
        # Storage failures are deliberately propagated, not interpreted as
        # absence of a new proposal. Restart from the retained journal.
        try:
            following = _propose(path, committed, published, next_snapshot, now)
        except supervisor_intent.JournalCustodyError:
            raise
        except supervisor.SupervisorError:
            supervisor_intent.require_custody(path, published)
            following = _output("hold", reason="invalid continuation observation")
        return _output("reconciled", reason=result["reason"], settlement=result,
                       continuation=following)


def fixture(now, *, version=1):
    stamp = now.isoformat()
    repo = "michels-lab/FoamLens"
    other = "michels-lab/IG-Cleaner-Pro"
    snapshot = {"source": "verified_fixture", "schema": version, "host": supervisor.LAB,
            "scope_complete": True, "observed_at": stamp, "runtime_id": "fixture-runtime",
            "workers": [], "manual_inventory_complete": True, "manual_sessions": [],
            "unresolved_intents": [],
            "providers": [{"agent": agent, "quota_group": agent, "state": "ready",
                           "checked_at": stamp, "no_extra_cost": True,
                           "coordinator_verified": True, "runtime_id": "fixture-runtime"}
                          for agent in ("grok", "antigravity", "codex")],
            "master": {"fresh_fetch": True, "observed_at": stamp, "sha": "a"*40,
                       "approved": ["fixture-a", "fixture-b"], "excluded": [],
                       "queue": {"version": 7, "items": [
                           {"id": ident, "repository": r, "priority": priority,
                            "execution": "ready", "claim_status": "unclaimed",
                            "capability": "qa"}
                           for ident, r, priority in (("fixture-a", repo, "P0"),
                                                      ("fixture-b", other, "P1"))]},
                       "claims": {"version": 1, "claims": {}, "history": []},
                       "registry": {"version": 2, "authority_repository": master_bridge.MASTER,
                                    "projects": [{"repository": r, "role": "application"}
                                                 for r in (repo, other)]},
                       "handoffs": {"version": 1, "latest": {}}}}
    if version == 2:
        from .source_contract import decode
        master = snapshot["master"]
        master["claims"]["reservation_mode"] = "disabled"
        master["handoffs"]["history"] = []
        master["reviewed_packages"] = []
        for row in master["queue"]["items"]:
            contract = {"schema":2,"task_id":row["id"],"repository":row["repository"],
                        "base_sha":"b"*40,"brief":"Synthetic bounded task",
                        "changes":[{"path":"fixture.py","action":"add","syntax":"python","previous_blob":None}]}
            master["reviewed_packages"].append({"contract":contract,"source_proof":decode(contract).source_proof(),
                  "observed_at":stamp,"master_sha":master["sha"],"branch":"granada/"+row["id"],
                  "expected_head":"b"*40,"git_conflict_state":"clear"})
    return snapshot


def fixture_handoff(snapshot,row,now):
    """Build synthetic archived closure for the fixture adapter only."""
    stamp=now.isoformat()
    ident="fixture-handoff-"+row["request_id"]
    handoff={"handoff_id":ident,"task_id":row["task_id"],"repository":row["repository"],
             "from_owner":"fixture-maintainer","from_role":"app-maintainer","branch":"fixture/branch",
             "status":"completed","evidence_status":"verified","created_at":stamp,
             "validations":["fixture verification"],"blockers":[],"remaining_work":[]}
    snapshot["master"]["handoffs"]["latest"][row["task_id"]]=handoff
    snapshot["master"]["handoffs"].setdefault("history",[]).append(dict(handoff))
    snapshot["master"]["claims"]["history"].append({"handoff_id":ident,"task_id":row["task_id"],
        "repository":row["repository"],"owner":"fixture-maintainer","role":"app-maintainer",
        "branch":"fixture/branch","status":"completed","claimed_at":row["created_at"],
        "heartbeat_at":stamp,"closed_at":stamp})
    return ident


def fixture_worker(row,dispatch,now):
    return {"dispatch_id":dispatch,"request_id":row["request_id"],"task_id":row["task_id"],
            "repository":row["repository"],"runtime_id":row["runtime_id"],"state":"stopped",
            "exit_confirmed":True,"observed_at":now.isoformat()}


def rehearsal(*, version=1):
    """Run the full fixture cycle in a private temporary journal."""
    now = datetime.now(timezone.utc)
    snapshot = fixture(now, version=version)
    events = []
    with tempfile.TemporaryDirectory(prefix="granada-rehearsal-") as tmp:
        path = Path(tmp) / "cycle.json"
        first = tick(path, snapshot, now=now)
        row = first["intent"]
        events.append({"decision": first["decision"], "agent": row["coordinator"]})
        tick(path, snapshot, now=now, receipt={**row, "source": "verified_fixture",
             "observed_at": now.isoformat(), "status": "rejected_no_effect",
             "no_effect_confirmed": True, "reason": "quota_exhausted"})
        backup = tick(path, snapshot, now=now)
        row = backup["intent"]
        events.append({"decision": backup["decision"], "agent": row["coordinator"]})
        accepted = {**row, "source": "verified_fixture", "observed_at": now.isoformat(),
                    "status": "accepted", "dispatch_id": "fixture-dispatch"}
        tick(path, snapshot, now=now, receipt=accepted)
        events.append({"decision": tick(path, snapshot, now=now)["decision"]})
        snapshot["master"]["sha"] = "b"*40
        if version == 2:
            handoff = "fixture-package-" + row["request_id"]
            record={"handoff_id":handoff,"task_id":row["task_id"],"repository":row["repository"],
                    "branch":row["branch"],"from_owner":"fixture-maintainer","from_role":"app-maintainer",
                    "status":"completed","evidence_status":"verified","created_at":now.isoformat(),
                    "commits":["c"*40],"validations":["synthetic QA"],"blockers":[],"remaining_work":[]}
            snapshot["master"]["handoffs"]={"version":1,"latest":{row["task_id"]:record},"history":[record]}
            snapshot["settlement_evidence"]={key:row[key] for key in
                        ("request_id","task_id","repository","branch","contract_sha256","base_sha")}
            snapshot["settlement_evidence"].update(candidate_sha="c"*40,master_sha="b"*40,
                  observed_at=now.isoformat(),scope_verified=True,qa_verified=True)
            for package in snapshot["master"]["reviewed_packages"]:
                package["master_sha"]="b"*40
        else:
            handoff=fixture_handoff(snapshot,row,now)
        snapshot["workers"]=[fixture_worker(row,accepted["dispatch_id"],now)]
        tick(path, snapshot, now=now, receipt={**accepted, "status": "settled_no_live_worker",
             "exit_confirmed": True, "master_reconciled": True, "settled_master_sha": "b"*40,"settled_handoff_id":handoff})
        following = tick(path, snapshot, now=now)["intent"]
        events.append({"decision": "next_task", "agent": following["coordinator"],
                       "different_task": following["task_id"] != row["task_id"]})
    return _output("rehearsal_complete", evidence="synthetic_only", authority_schema=version, events=events)


def rehearsal_campaign(*, tasks=4):
    """Bounded multi-task fixture, including provider exhaustion and local fallback.

    No commands, external repository, host probe, real agent, or network.
    Uses the same durable tick and authority code as the single-cycle fixture.
    Synthetic readiness and receipts must never be used for live admission.
    """
    import hashlib
    from datetime import timedelta
    from .source_contract import decode
    from .lab_provider_probe import MODEL, MIN_AVAILABLE_MB

    if type(tasks) is not int or not 3 <= tasks <= 6:
        raise supervisor.SupervisorError("campaign requires 3 to 6 fixture tasks")
    now = datetime.now(timezone.utc)
    snapshot = fixture(now, version=2)
    master = snapshot["master"]
    repos = tuple(row["repository"] for row in master["queue"]["items"])
    master["queue"]["items"] = [
        {"id":f"fixture-{index:02d}", "repository":repos[(index-1)%len(repos)],
         "priority":"P0" if index==1 else "P1", "execution":"ready", "capability":"qa"}
        for index in range(1,tasks+1)]
    master["reviewed_packages"] = []
    for row in master["queue"]["items"]:
        contract = {"schema":2, "task_id":row["id"], "repository":row["repository"],
                    "base_sha":"b"*40, "brief":"Synthetic bounded campaign task",
                    "changes":[{"path":"fixture.py","action":"add","syntax":"python","previous_blob":None}]}
        master["reviewed_packages"].append({
            "contract":contract, "source_proof":decode(contract).source_proof(),
            "observed_at":now.isoformat(), "master_sha":master["sha"],
            "branch":"granada/"+row["id"], "expected_head":"b"*40, "git_conflict_state":"clear"})
    snapshot["providers"].append({
        "agent":"ollama", "quota_group":"local", "state":"ready",
        "checked_at":now.isoformat(), "no_extra_cost":True,
        "coordinator_verified":True, "runtime_id":snapshot["runtime_id"],
        "local_resources":{"runtime_id":snapshot["runtime_id"],"observed_at":now.isoformat(),
                           "inventory_stable":True,"model":MODEL,"model_present":True,
                           "running_models":0,"available_mb":MIN_AVAILABLE_MB,"total_mb":16384}})

    def refresh():
        nonlocal now
        now += timedelta(seconds=1)
        stamp = now.isoformat()
        snapshot["observed_at"] = master["observed_at"] = stamp
        for package in master["reviewed_packages"]:
            package.update(master_sha=master["sha"], observed_at=stamp)
        for provider in snapshot["providers"]:
            provider["checked_at"] = stamp
            if "local_resources" in provider:
                provider["local_resources"]["observed_at"] = stamp
        for worker in snapshot["workers"]:
            worker["observed_at"] = stamp
        return stamp

    def receipt(row, status, **fields):
        return {**row,"source":"verified_fixture","status":status,
                "observed_at":now.isoformat(),**fields}

    completed, rejected, failures, events = 0, 0, 0, []
    with tempfile.TemporaryDirectory(prefix="granada-campaign-fixture-") as tmp:
        path = Path(tmp) / "supervisor-cycle.json"
        result = tick(path,snapshot,now=now)
        # Exactly tasks + three provider rejections; no unbounded loop.
        for attempt in range(tasks+3):
            if result["decision"] != "proposal_recorded":
                raise supervisor.SupervisorError("fixture campaign stopped before expected queue drain")
            row = result["intent"]
            events.append({"task":row["task_id"],"provider":row["coordinator"],"event":"proposal"})
            stamp = refresh()
            if row["coordinator"] in ("grok","antigravity","codex"):
                reason = "billing_required" if row["coordinator"]=="antigravity" else "quota_exhausted"
                terminal = receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason=reason)
                failures += 1
                events.append({"task":row["task_id"],"provider":row["coordinator"],"event":reason})
            elif row["task_id"]=="fixture-02":
                terminal = receipt(row,"rejected_no_effect",no_effect_confirmed=True,reason="rejected")
                rejected += 1
                events.append({"task":row["task_id"],"provider":row["coordinator"],"event":"definite_rejection"})
            else:
                dispatch = f"fixture-dispatch-{attempt}"
                tick(path,snapshot,receipt=receipt(row,"accepted",dispatch_id=dispatch),now=now)
                if tick(path,snapshot,now=now)["decision"]!="hold":
                    raise supervisor.SupervisorError("accepted fixture lost outstanding intent")
                stamp = refresh()
                master["sha"] = hashlib.sha1(("fixture-master-"+str(attempt)).encode("ascii")).hexdigest()
                candidate = hashlib.sha1(("fixture-candidate-"+str(attempt)).encode("ascii")).hexdigest()
                handoff = {"handoff_id":"fixture-handoff-"+row["request_id"],
                           "task_id":row["task_id"],"repository":row["repository"],"branch":row["branch"],
                           "from_owner":"fixture-maintainer","from_role":"app-maintainer",
                           "status":"completed","evidence_status":"verified","created_at":stamp,
                           "commits":[candidate],"validations":["synthetic QA"],"blockers":[],"remaining_work":[]}
                master["handoffs"]["latest"][row["task_id"]]=handoff
                master["handoffs"]["history"].append(copy.deepcopy(handoff))
                # Reproduce the canonical queue rebuild: a completed task
                # disappears while its reviewed package and handoff survive.
                master["queue"]["items"] = [item for item in master["queue"]["items"]
                                            if item["id"] != row["task_id"]]
                snapshot["workers"].append(fixture_worker(row,dispatch,now))
                snapshot["settlement_evidence"]={key:row[key] for key in
                    ("request_id","task_id","repository","branch","contract_sha256","base_sha")}
                snapshot["settlement_evidence"].update(candidate_sha=candidate,master_sha=master["sha"],
                    observed_at=stamp,scope_verified=True,qa_verified=True)
                terminal = receipt(row,"settled_no_live_worker",dispatch_id=dispatch,
                                   exit_confirmed=True,master_reconciled=True,
                                   settled_master_sha=master["sha"],settled_handoff_id=handoff["handoff_id"])
                completed += 1
                events.append({"task":row["task_id"],"provider":row["coordinator"],"event":"settled"})
            # Next observation is independent of the receipt envelope. It
            # reflects the current authority and provider census, not a
            # replay of the old decision. Equal fixture timestamps are valid.
            following = copy.deepcopy(snapshot)
            for package in following["master"]["reviewed_packages"]:
                package.update(master_sha=master["sha"],observed_at=stamp)
            transition = tick(path,snapshot,receipt=terminal,now=now,next_snapshot=following)
            snapshot = following
            master = snapshot["master"]
            result = transition["continuation"]
        journal = _load(path,2)
        if (result["decision"]!="idle" or journal["pending"] is not None
                or len(journal["excluded"])!=tasks or completed+rejected!=tasks
                or failures!=3 or len(journal["history"])!=tasks+3):
            raise supervisor.SupervisorError("fixture campaign did not drain exactly")
        if len(master["queue"]["items"]) != rejected:
            raise supervisor.SupervisorError("fixture queue regeneration mismatch")
        return _output("rehearsal_campaign_complete",evidence="synthetic_only",
                       completed_tasks_removed_from_queue=completed,
                       authority_schema=2,tasks=tasks,completed=completed,
                       definite_rejections=rejected,provider_rejections=failures,
                       attempts=len(journal["history"]),held_providers=sorted({h["agent"] for h in journal["quota_holds"]}),
                       final_decision=result["decision"],pending=False,events=events)
