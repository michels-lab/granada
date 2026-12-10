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


def evaluate(snapshot: dict, *, now: datetime | None = None) -> dict:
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

    workers = _array(s.get("workers"), "workers")
    seen = set()
    active = []
    uncertain = []
    for value in workers:
        w = _object(value, "worker")
        ident = _id(w.get("dispatch_id"), "dispatch id")
        if ident in seen:
            raise SupervisorError("duplicate dispatch id")
        seen.add(ident)
        if w.get("state") not in WORKER_STATES:
            raise SupervisorError("unknown worker state")
        if (w.get("runtime_id") != runtime or
                not _fresh(w.get("observed_at"), now) or
                w["state"] in ("unknown", "lost") or
                (w["state"] == "stopped" and w.get("exit_confirmed") is not True)):
            uncertain.append(ident)
        elif w["state"] in ("running", "waiting"):
            active.append(ident)
    if uncertain:
        return _result("hold", "unconfirmed worker exit or stale worker observation",
                       uncertain_dispatches=sorted(uncertain))
    if active:
        return _result("preserve", "existing worker or coordinator is active/waiting",
                       active_dispatches=sorted(active))
    # Orca also hosts manual sessions outside supervised dispatches. Never
    # treat an empty orchestration task list as an idle execution host.
    if s.get("manual_inventory_complete") is not True:
        return _result("hold", "manual Orca session inventory not verified")
    manual = _array(s.get("manual_sessions"), "manual sessions")
    manual_seen = set()
    manual_active = []
    for value in manual:
        row = _object(value, "manual session")
        ident = _id(row.get("session_id"), "manual session id")
        if ident in manual_seen:
            raise SupervisorError("duplicate manual session id")
        manual_seen.add(ident)
        state = row.get("state")
        if (row.get("runtime_id") != runtime or
                not _fresh(row.get("observed_at"), now) or
                state not in ("running", "waiting", "stopped") or
                (state == "stopped" and row.get("exit_confirmed") is not True)):
            return _result("hold", "manual session liveness unconfirmed")
        if state in ("running", "waiting"):
            manual_active.append(ident)
    if manual_active:
        return _result("preserve", "manual Orca session active or waiting",
                       active_sessions=sorted(manual_active))
    if s.get("unresolved_intents") != []:
        return _result("hold", "dispatch intent unresolved or inventory missing")

    # Schema 1 is the historical fixture planner. Schema 2 has a single
    # package-bound authority path and never consults claim status for admission.
    task_withheld = {}
    if schema == 2:
        from . import supervisor_authority
        try:
            tasks, task_withheld = supervisor_authority.select(master, now, snapshot_at=s["observed_at"])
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

    health = _array(s.get("providers"), "provider health")
    eligible = {}
    withheld = {}
    groups = set()
    seen_agents = set()
    for value in health:
        p = _object(value, "provider")
        agent = _id(p.get("agent"), "agent")
        group = _id(p.get("quota_group"), "quota group")
        if agent not in ORDER or agent in seen_agents:
            raise SupervisorError("unknown or duplicate agent")
        seen_agents.add(agent)
        state = p.get("state")
        if state not in HEALTH:
            raise SupervisorError("unknown provider health state")
        if state in ("quota_exhausted", "billing_required"):
            groups.add(group)
        if state != "ready":
            withheld[agent] = state
        elif not _fresh(p.get("checked_at"), now):
            withheld[agent] = "stale readiness"
        elif p.get("no_extra_cost") is not True:
            withheld[agent] = "cost not authorized"
        elif p.get("coordinator_verified") is not True:
            withheld[agent] = "coordination capability not verified"
        elif p.get("runtime_id") != runtime:
            withheld[agent] = "different runtime"
        else:
            eligible[agent] = group
    for agent, group in list(eligible.items()):
        if group in groups:
            withheld[agent] = "shared account quota/billing hold"
            del eligible[agent]
    choice = next((a for a in ORDER if a in eligible), None)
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
