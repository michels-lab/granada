"""Deterministic, read-only supervisor planning for the standalone candidate.

Inputs are normalized observations, not proof that Orca emitted them. No
provider invocation, claim mutation, subprocess, or production dispatch.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from . import master_bridge, product_policy

LAB = "desktop-i00527m"
ORDER = ("grok", "antigravity", "codex", "opencode", "copilot", "kiro", "vibe", "ollama")
MAX_AGE_SECONDS = 300
WORKER_STATES = frozenset(("running", "waiting", "stopped", "unknown", "lost"))
HEALTH = frozenset(("ready", "quota_exhausted", "billing_required", "unconfigured",
                    "unavailable", "unknown", "resource_exhausted"))
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,179}$")
SHA = re.compile(r"^[0-9a-f]{40}$")


class SupervisorError(ValueError):
    pass


def _object(value, name):
    if not isinstance(value, dict):
        raise SupervisorError("invalid " + name)
    return value


def _array(value, name):
    if not isinstance(value, list):
        raise SupervisorError("invalid " + name)
    return value


def _id(value, name):
    if not isinstance(value, str) or not SAFE_ID.fullmatch(value):
        raise SupervisorError("invalid " + name)
    return value


def _repository(value,name):
    # A syntactically opaque observation is not proof of independent scope.
    # Reject URL/.git aliases and non-repository IDs before receipt settlement.
    if (not isinstance(value,str) or not product_policy.REPO.fullmatch(value)
            or any(part in (".","..") for part in value.split("/"))
            or value.casefold().endswith(".git")):
        raise SupervisorError("invalid "+name)
    return value


def _fresh(value, now):
    if not isinstance(value, str):
        return False
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return False
        return 0 <= (now - stamp).total_seconds() <= MAX_AGE_SECONDS
    except (ValueError, OverflowError, TypeError):
        return False


def _result(decision, reason, **details):
    return {"mode": "development_preview", "dispatch_allowed": False,
            "decision": decision, "reason": reason, **details}


def runtime_census(snapshot, runtime, now, *, schema, not_before=None):
    """One census validator for proposal and receipt paths.

    Keep unknown or changing observations distinct from an empty inventory.
    Schema 2 observations may not postdate the census that contains them.
    A stopped projection is still only fixture evidence, never an Orca
    process-tree exit or native receipt.
    """
    from .supervisor_intent import stamp
    cutoff = stamp(snapshot["observed_at"]) if schema == 2 else None
    if not_before is not None and (schema != 2 or cutoff is None or not_before > cutoff):
        raise SupervisorError("invalid census evidence boundary")

    def fresh(row):
        return (row.get("runtime_id") == runtime and _fresh(row.get("observed_at"), now)
                and (cutoff is None or stamp(row["observed_at"]) <= cutoff)
                and (not_before is None or stamp(row["observed_at"]) >= not_before))

    workers, active, uncertain, requests = {}, [], [], set()
    for value in _array(snapshot.get("workers"), "workers"):
        row = _object(value, "worker")
        ident = _id(row.get("dispatch_id"), "dispatch id")
        if ident in workers:
            raise SupervisorError("duplicate dispatch id")
        state = row.get("state")
        if not isinstance(state, str) or state not in WORKER_STATES:
            raise SupervisorError("unknown worker state")
        if schema == 2:
            request = row.get("request_id")
            if request is not None:
                _id(request, "request id")
                if request in requests:
                    raise SupervisorError("duplicate worker request identity")
                requests.add(request)
            if row.get("task_id") is not None:
                _id(row["task_id"],"worker task_id")
            if row.get("repository") is not None:
                _repository(row["repository"],"worker repository")
        workers[ident] = row
        if (not fresh(row) or state in ("unknown", "lost")
                or (state == "stopped" and row.get("exit_confirmed") is not True)):
            uncertain.append(ident)
        elif state in ("running", "waiting"):
            active.append(ident)

    manual_complete = snapshot.get("manual_inventory_complete") is True
    sessions, manual_active, manual_uncertain = {}, [], []
    manual_requests=set()
    if manual_complete:
        for value in _array(snapshot.get("manual_sessions"), "manual sessions"):
            row = _object(value, "manual session")
            ident = _id(row.get("session_id"), "manual session id")
            if ident in sessions:
                raise SupervisorError("duplicate manual session id")
            if schema == 2:
                request=row.get("request_id")
                if request is not None:
                    _id(request,"manual session request_id")
                    if request in manual_requests:
                        raise SupervisorError("duplicate manual session request identity")
                    manual_requests.add(request)
                if row.get("task_id") is not None:
                    _id(row["task_id"],"manual session task_id")
                if row.get("repository") is not None:
                    _repository(row["repository"],"manual session repository")
            sessions[ident] = row
            state = row.get("state")
            if (not fresh(row) or state not in ("running", "waiting", "stopped")
                    or (state == "stopped" and row.get("exit_confirmed") is not True)):
                manual_uncertain.append(ident)
            elif state in ("running", "waiting"):
                manual_active.append(ident)
    return {"workers": workers, "sessions": sessions, "manual_complete": manual_complete,
            "uncertain_dispatches": sorted(uncertain), "active_dispatches": sorted(active),
            "uncertain_sessions": sorted(manual_uncertain), "active_sessions": sorted(manual_active)}


def evaluate(snapshot: dict, *, now: datetime | None = None, quota_holds=(), retry_bindings=None,
             account_edges=(), not_before=None) -> dict:
    """Propose at most one coordinator wake; never start or retry a worker.

    All inventory, entitlement and authority observations must be supplied
    by a trusted host adapter in future. In this development build, even
    valid synthetic inputs yield a non-executable proposal.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise SupervisorError("clock must be timezone aware")
    s = _object(snapshot, "snapshot")
    schema = s.get("schema")
    if type(schema) is not int or schema not in (1, 2):
        raise SupervisorError("unsupported snapshot schema")
    if str(s.get("host", "")).casefold() != LAB:
        return _result("hold", "wrong host; laptop is remote/reserve only")
    if s.get("scope_complete") is not True or not _fresh(s.get("observed_at"), now):
        return _result("hold", "incomplete or stale runtime observation")
    runtime = _id(s.get("runtime_id"), "runtime id")
    master = _object(s.get("master"), "master observation")
    if master.get("fresh_fetch") is not True or not _fresh(master.get("observed_at"), now):
        return _result("hold", "master authority not freshly observed")
    sha = master.get("sha")
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise SupervisorError("invalid master SHA")

    if schema == 2:
        from .supervisor_intent import stamp
        if stamp(master["observed_at"]) > stamp(s["observed_at"]):
            return _result("hold", "master observation newer than runtime census")
        if not_before is not None and (stamp(s["observed_at"]) < not_before
                or stamp(master["observed_at"]) < not_before):
            return _result("hold", "fresh observation after durable resolution required")
    census = runtime_census(s, runtime, now, schema=schema, not_before=not_before)
    if census["uncertain_dispatches"]:
        return _result("hold", "unconfirmed worker exit or stale worker observation",
                       uncertain_dispatches=census["uncertain_dispatches"])
    if census["active_dispatches"]:
        return _result("preserve", "existing worker or coordinator is active/waiting",
                       active_dispatches=census["active_dispatches"])
    if not census["manual_complete"]:
        return _result("hold", "manual Orca session inventory not verified")
    if census["uncertain_sessions"]:
        return _result("hold", "manual session liveness unconfirmed")
    if census["active_sessions"]:
        return _result("preserve", "manual Orca session active or waiting",
                       active_sessions=census["active_sessions"])
    if s.get("unresolved_intents") != []:
        return _result("hold", "dispatch intent unresolved or inventory missing")

    # Schema 1 is the historical fixture planner. Schema 2 has a single
    # package-bound authority path and never consults claim status for admission.
    task_withheld = {}
    if schema == 2:
        from . import supervisor_authority
        try:
            tasks, task_withheld = supervisor_authority.select(master, now, snapshot_at=s["observed_at"],
                                                              retry_bindings=retry_bindings)
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            raise SupervisorError("invalid package-bound authority observation") from exc
        if not tasks:
            return _result("hold" if task_withheld else "idle",
                           "no eligible reviewed package", master_sha=sha,
                           task_withheld=task_withheld)
    else:
        approved = _array(master.get("approved"), "approved contracts")
        excluded = _array(master.get("excluded"), "excluded tasks")
        for item in approved + excluded:
            _id(item, "task id")
        queue = _object(master.get("queue"), "master queue")
        claims = _object(master.get("claims"), "master claims")
        registry = _object(master.get("registry"), "master registry")
        handoffs = _object(master.get("handoffs"), "master handoffs")
        latest = _object(handoffs.get("latest"), "latest handoffs")
        # Do not mutate the caller's snapshot; authoritative handoffs supersede
        # stale summary fields from the generated queue.
        rows = master_bridge.index_items(queue)
        merged = {**queue, "items": [
            {**row, **({"last_handoff": latest[ident]} if ident in latest else {})}
            for ident, row in rows.items()]}
        reservations = master_bridge.validate_claims(claims)
        # The authority planner excludes claimed repositories. A claim on an
        # independent scope must not starve all other apps after complete local
        # inventory confirms no workers are active.
        tasks = [r for r in master_bridge.plan(merged, claims, registry, approved, excluded)
                 if r["eligible"] and not product_policy.blocked_reason(r["repository"], registry)]
        if not tasks:
            if reservations:
                return _result("hold", "no eligible task; existing claims preserved",
                               claimed_tasks=sorted(reservations), master_sha=sha)
            return _result("idle", "no eligible reviewed task", master_sha=sha)

    from . import supervisor_provider_policy
    choice, eligible, withheld = supervisor_provider_policy.choose(
        s.get("providers"), runtime, now, schema=schema, snapshot_at=s["observed_at"],
        durable_holds=quota_holds, account_edges=account_edges, not_before=not_before)
    if choice is None:
        return _result("wait", "no verified no-extra-cost coordinator",
                       withheld=withheld, master_sha=sha)
    task = tasks[0]
    binding = {}
    if schema == 2:
        binding = {key: task[key] for key in supervisor_authority.FIELDS}
        binding["task_withheld"] = task_withheld
        binding["quota_group"] = eligible[choice]
    return _result("propose_coordinator", "eligible task and available coordinator",
                   coordinator=choice, task_id=task["id"], repository=task["repository"],
                   master_sha=sha, runtime_id=runtime, withheld=withheld, **binding)
