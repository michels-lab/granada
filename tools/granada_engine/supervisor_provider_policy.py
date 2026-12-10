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


def local_ready(row, runtime, now, snapshot_at):
    from .supervisor import _fresh
    from .supervisor_intent import stamp
    from .lab_provider_probe import MODEL, MIN_AVAILABLE_MB
    local = row.get("local_resources")
    if not isinstance(local, dict):
        return "local model resources unverified"
    if (local.get("runtime_id") != runtime or not _fresh(local.get("observed_at"), now)
            or stamp(local["observed_at"]) > stamp(snapshot_at)):
        return "local resource observation stale or different runtime"
    if (local.get("inventory_stable") is not True or local.get("model") != MODEL
            or local.get("model_present") is not True
            or type(local.get("running_models")) is not int or local["running_models"] != 0):
        return "local model unavailable or already loaded"
    available, total = local.get("available_mb"), local.get("total_mb")
    if (type(available) is not int or type(total) is not int
            or not MIN_AVAILABLE_MB <= available <= total <= 10**7):
        return "local memory admission held"
    return None


def choose(values, runtime, now, *, schema=1, snapshot_at=None, durable_holds=()):
    from . import supervisor as s
    from .supervisor_intent import stamp
    rows = inventory(values)
    held_agents = {hold["agent"] for hold in durable_holds}
    held_groups = {hold["group"] for hold in durable_holds}
    # Close the equivalence relation over previously held agents and current
    # groups. A renamed alias still holds the account now associated with it.
    held_groups.update(row["quota_group"] for agent, row in rows.items() if agent in held_agents)
    held_groups.update(row["quota_group"] for row in rows.values()
                       if row["state"] in ("quota_exhausted", "billing_required"))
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
        elif row.get("no_extra_cost") is not True:
            reason = "cost not authorized"
        elif row.get("coordinator_verified") is not True:
            reason = "coordination capability not verified"
        elif row.get("runtime_id") != runtime:
            reason = "different runtime"
        elif schema == 2 and agent == "ollama":
            reason = local_ready(row, runtime, now, snapshot_at)
        if reason is None:
            eligible[agent] = group
        else:
            withheld[agent] = reason
    return next((agent for agent in s.ORDER if agent in eligible), None), eligible, withheld


def rejection_holds(values, agent, group, reason, existing):
    """Persist the exact observed equivalence set before advancing a request."""
    from . import supervisor as s
    rows = inventory(values)
    agents = {agent} | {name for name, row in rows.items() if row["quota_group"] == group}
    if agent in rows and rows[agent]["quota_group"] != group:
        raise s.SupervisorError("rejection account identity changed")
    known = {(hold["agent"], hold["group"]) for hold in existing}
    return [{"agent": name, "group": group, "reason": reason}
            for name in sorted(agents) if (name, group) not in known]
