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
    return {"version": version, "mode": MODE, "pending": None, "last": None,
            "quota_holds": [], "excluded": [], "history": []}


def _load(path, version=1, *, with_raw=False):
    doc, raw = supervisor_intent.read_journal(path, _empty(version), with_raw=True)
    doc = validate(doc)
    if doc["version"] != version:
        raise supervisor.SupervisorError("cycle authority version changed; preserve original journal")
    return (doc, raw) if with_raw else doc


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
    if set(doc) != set(_empty()):
        raise supervisor.SupervisorError("invalid cycle journal fields")
    package_bound = doc["version"] == 2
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
                or (r["agent"], r["group"]) in held):
            raise supervisor.SupervisorError("invalid quota hold journal")
        held.add((r["agent"], r["group"]))
    if (any(not isinstance(v, str) or not supervisor.SAFE_ID.fullmatch(v) for v in doc["excluded"])
            or len(set(doc["excluded"])) != len(doc["excluded"])):
        raise supervisor.SupervisorError("invalid exclusion journal")
    seen, dispatches, packages = set(), set(), {}
    previous_resolution = None
    finished = set()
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
    if len(doc["history"]) >= LIMIT:
        raise supervisor.SupervisorError("cycle history full; manual archive required")
    if status == "rejected_no_effect" and receipt["reason"] in ("quota_exhausted", "billing_required"):
        # Quarantine every known alias of the same account at rejection.
        # A later inventory rename must not restore an already held agent.
        new = supervisor_provider_policy.rejection_holds(
            snapshot.get("providers"), row["coordinator"], row["quota_group"],
            receipt["reason"], doc["quota_holds"])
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


def _propose(path, doc, raw, snapshot, now):
    """Plan from one fresh observation and commit at most one proposal."""
    version = doc["version"]
    if (not isinstance(snapshot, dict) or snapshot.get("source") != "verified_fixture"
            or type(snapshot.get("schema")) is not int or snapshot["schema"] != version):
        raise supervisor.SupervisorError("development fixture adapter/version required")
    if doc["pending"] is not None:
        return _output("hold", reason="outstanding intent; no duplicate proposal",
                       request_id=doc["pending"]["request_id"])

    observed = copy.deepcopy(snapshot)
    master = observed.get("master")
    last = doc["last"]
    if version == 2 and last is not None:
        # A new proposal must not be driven by an observation preceding the
        # durable resolution, even if the old observation is still TTL-fresh.
        boundary = _stamp(last["resolved_at"])
        if (not supervisor._fresh(observed.get("observed_at"), now)
                or _stamp(observed["observed_at"]) < boundary
                or not isinstance(master, dict)
                or not supervisor._fresh(master.get("observed_at"), now)
                or _stamp(master["observed_at"]) < boundary):
            return _output("hold", reason="fresh observation after durable resolution required")
        if (last["status"] == "settled_no_live_worker"
                and master.get("sha") == last["master_sha"]):
            return _output("hold", reason="master observation precedes settled handoff")
    if isinstance(master, dict) and isinstance(master.get("excluded"), list):
        master["excluded"] = master["excluded"] + doc["excluded"]
    decision = supervisor.evaluate(observed, now=now, quota_holds=doc["quota_holds"],
                                   retry_bindings=_retry_bindings(doc))
    if decision["decision"] != "propose_coordinator":
        return _output(decision["decision"], reason=decision["reason"],
                       task_withheld=decision.get("task_withheld", {}), withheld=decision.get("withheld", {}))
    selected = next(p for p in observed["providers"] if p["agent"] == decision["coordinator"])
    row = supervisor_intent.reserve_document(doc, decision, now=now, package_bound=version == 2)
    row["quota_group"] = selected["quota_group"]
    validate(doc)
    save_json(path, doc, expected_raw=raw)
    return _output("proposal_recorded", intent=copy.deepcopy(row))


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
        doc, raw = _load(path, version, with_raw=True)
        if doc["last"] is not None and now < _stamp(doc["last"]["resolved_at"]):
            raise supervisor.SupervisorError("cycle clock precedes durable settlement")
        if doc["pending"] is not None and now < _stamp(doc["pending"]["created_at"]):
            raise supervisor.SupervisorError("cycle clock precedes durable intent")
        if receipt is None:
            return _propose(path, doc, raw, snapshot, now)
        result = _receipt(doc, snapshot, receipt, now)
        validate(doc)
        save_json(path, doc, expected_raw=raw)
        if next_snapshot is None:
            return result
        if doc["pending"] is not None:
            return _output("preserve", settlement=result,
                           continuation=_output("hold", reason="accepted request remains outstanding"))
        committed, new_raw = _load(path, version, with_raw=True)
        from .store import _json_bytes
        if committed != doc or new_raw != _json_bytes(doc):
            raise supervisor.SupervisorError("settlement preimage changed; preserve journal")
        # Invalid next input cannot undo the already committed settlement.
        # Storage failures are deliberately propagated, not interpreted as
        # absence of a new proposal. Restart from the retained journal.
        try:
            following = _propose(path, committed, new_raw, next_snapshot, now)
        except supervisor.SupervisorError:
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
