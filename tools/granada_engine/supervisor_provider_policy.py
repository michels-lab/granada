"""One provider admission policy for preview, durable holds and failover.

Provider installation is not readiness. Account-wide blocks survive alias
changes, and local Ollama additionally requires exact fresh resource evidence.
No probes, model downloads, billing, subprocesses or release of quota holds.
"""
from __future__ import annotations


def inventory(values):
    from . import supervisor as s
    rows = {}
    for value in s._array(values, "provider health"):
        row = s._object(value, "provider")
        agent = s._id(row.get("agent"), "agent")
        s._id(row.get("quota_group"), "quota group")
        if agent not in s.ORDER or agent in rows:
            raise s.SupervisorError("unknown or duplicate agent")
        if not isinstance(row.get("state"), str) or row["state"] not in s.HEALTH:
            raise s.SupervisorError("unknown provider health state")
        rows[agent] = row
    return rows


def local_ready(row, runtime, now, snapshot_at, *, not_before=None):
    from .supervisor import _fresh
    from .supervisor_intent import stamp
    from .lab_provider_probe import MODEL, MIN_AVAILABLE_MB
    local = row.get("local_resources")
    if not isinstance(local, dict):
        return "local model resources unverified"
    if (local.get("runtime_id") != runtime or not _fresh(local.get("observed_at"), now)
            or stamp(local["observed_at"]) > stamp(snapshot_at)):
        return "local resource observation stale or different runtime"
    if not_before is not None and stamp(local["observed_at"]) < not_before:
        return "local resource observation precedes durable resolution"
    if (local.get("inventory_stable") is not True or local.get("model") != MODEL
            or local.get("model_present") is not True
            or type(local.get("running_models")) is not int or local["running_models"] != 0):
        return "local model unavailable or already loaded"
    available, total = local.get("available_mb"), local.get("total_mb")
    if (type(available) is not int or type(total) is not int
            or not MIN_AVAILABLE_MB <= available <= total <= 10**7):
        return "local memory admission held"
    return None


def _verified(row, runtime, now, snapshot_at):
    """A durable negative observation requires the same verified census."""
    from .supervisor import _fresh
    from .supervisor_intent import stamp
    return (row.get("runtime_id") == runtime and row.get("coordinator_verified") is True
            and _fresh(row.get("checked_at"), now)
            and stamp(row["checked_at"]) <= stamp(snapshot_at))


def edge_pairs(edges):
    """Validate the bounded append-only relation, not provider availability."""
    from . import supervisor as s
    if not isinstance(edges, (list, tuple)) or len(edges) > 1000:
        raise s.SupervisorError("invalid account edge history")
    pairs = set()
    for edge in edges:
        if not isinstance(edge, dict) or set(edge) != {"agent", "group"}:
            raise s.SupervisorError("invalid account edge")
        agent = s._id(edge["agent"], "account agent")
        group = s._id(edge["group"], "account group")
        if agent not in s.ORDER or (agent, group) in pairs:
            raise s.SupervisorError("invalid or duplicate account edge")
        pairs.add((agent, group))
    return pairs


def verified_edges(values, runtime, now, snapshot_at, existing=()):
    """Retain verified aliases even BEFORE an account is exhausted."""
    known = edge_pairs(existing)
    return [{"agent": agent, "group": row["quota_group"]}
            for agent, row in sorted(inventory(values).items())
            if _verified(row, runtime, now, snapshot_at)
            and (agent, row["quota_group"]) not in known]


def choose(values, runtime, now, *, schema=1, snapshot_at=None, durable_holds=(),
           account_edges=(), not_before=None):
    from . import supervisor as s
    from .supervisor_intent import stamp
    rows = inventory(values)
    # Use exactly the same closure as the durable supervisor. Preview cannot
    # select an alias that a subsequent journal commit would quarantine.
    holds = list(durable_holds)
    if schema == 2:
        holds += expand_holds(values, runtime, now, snapshot_at, holds,
                              account_edges=account_edges)
    held_agents = {hold["agent"] for hold in holds}
    held_groups = {hold["group"] for hold in holds}
    # Close the equivalence relation over previously held agents and current
    # groups. A renamed alias still holds the account now associated with it.
    if schema == 1:
        held_groups.update(row["quota_group"] for agent, row in rows.items() if agent in held_agents)
        held_groups.update(row["quota_group"] for row in rows.values()
                           if row["state"] in ("quota_exhausted", "billing_required"))
    # Schema 2 already closes the verified current and historical graph in
    # expand_holds. An unverified row may withhold itself, not manufacture
    # an account relationship that suppresses an independent ready agent.
    eligible, withheld = {}, {}
    for agent, row in rows.items():
        group = row["quota_group"]
        reason = None
        if agent in held_agents or group in held_groups:
            reason = "shared account quota/billing hold"
        elif row["state"] != "ready":
            reason = row["state"]
        elif not s._fresh(row.get("checked_at"), now):
            reason = "stale readiness"
        elif schema == 2 and stamp(row["checked_at"]) > stamp(snapshot_at):
            reason = "provider observation newer than runtime census"
        elif not_before is not None and stamp(row["checked_at"]) < not_before:
            reason = "provider observation precedes durable resolution"
        elif row.get("no_extra_cost") is not True:
            reason = "cost not authorized"
        elif row.get("coordinator_verified") is not True:
            reason = "coordination capability not verified"
        elif row.get("runtime_id") != runtime:
            reason = "different runtime"
        elif schema == 2 and agent == "ollama":
            reason = local_ready(row, runtime, now, snapshot_at, not_before=not_before)
        if reason is None:
            eligible[agent] = group
        else:
            withheld[agent] = reason
    return next((agent for agent in s.ORDER if agent in eligible), None), eligible, withheld


def rejection_holds(values, agent, group, reason, existing, *, runtime=None,
                    now=None, snapshot_at=None, account_edges=()):
    """Seed a confirmed request rejection, then close verified account edges.

    The receipt binds the direct agent/group even if the agent is missing
    from the new census. A different group for that agent is a conflict.
    Version-1 fixtures retain their original alias semantics.
    """
    from . import supervisor as s
    rows = inventory(values)
    if agent in rows and rows[agent]["quota_group"] != group:
        raise s.SupervisorError("rejection account identity changed")
    if runtime is None:
        known = {(hold["agent"], hold["group"]) for hold in existing}
        agents = {agent} | {name for name, row in rows.items() if row["quota_group"] == group}
        return [{"agent": name, "group": group, "reason": reason}
                for name in sorted(agents) if (name, group) not in known]
    direct = {"agent": agent, "group": group, "reason": reason}
    new = [] if direct in existing else [direct]
    return new + expand_holds(values, runtime, now, snapshot_at, list(existing) + new,
                              account_edges=account_edges)


def expand_holds(values, runtime, now, snapshot_at, existing, *, account_edges=()):
    """Close a verified historical agent/account graph, independent of census order.

    Preserve prior holds as edges and seeds even in legacy journals. Historical
    ready aliases are edges, not proof of current readiness or a quota reset.
    Billing is the stronger cause in each connected component. No unverified
    current row can add a durable edge or negative seed.
    """
    rows = inventory(values)
    known = {(hold["agent"], hold["group"], hold["reason"]) for hold in existing}
    pairs = edge_pairs(account_edges)
    pairs.update((agent, row["quota_group"]) for agent, row in rows.items()
                 if _verified(row, runtime, now, snapshot_at))
    pairs.update((hold["agent"], hold["group"]) for hold in existing)
    new = []
    seeds = dict()

    def add(agent, group, reason):
        key = (agent, group, reason)
        if key not in known:
            new.append({"agent": agent, "group": group, "reason": reason})
            known.add(key)

    def seed(agent, reason):
        if agent not in seeds or reason == "billing_required":
            seeds[agent] = reason

    for hold in existing:
        seed(hold["agent"], hold["reason"])
    for agent, row in sorted(rows.items()):
        reason = row["state"]
        if reason in ("quota_exhausted", "billing_required") and _verified(row, runtime, now, snapshot_at):
            add(agent, row["quota_group"], reason)
            seed(agent, reason)

    # Bipartite nodes distinguish an agent name from an equal group name.
    graph = {}
    for agent, group in sorted(pairs):
        a, b = ("agent", agent), ("group", group)
        graph.setdefault(a, set()).add(b)
        graph.setdefault(b, set()).add(a)
    visited = set()
    for start in sorted(graph):
        if start in visited:
            continue
        component = set()
        todo = [start]
        while todo:
            node = todo.pop()
            if node in component:
                continue
            component.add(node)
            todo.extend(graph[node] - component)
        visited.update(component)
        causes = {seeds[name] for kind, name in component if kind == "agent" and name in seeds}
        if not causes:
            continue
        reason = "billing_required" if "billing_required" in causes else "quota_exhausted"
        for kind, agent in sorted(component):
            if kind == "agent":
                for _, group in sorted(graph[(kind, agent)]):
                    add(agent, group, reason)
    return new
