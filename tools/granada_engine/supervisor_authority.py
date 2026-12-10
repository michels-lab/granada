"""Reservation-free, package-bound supervisor authority projection.

A normalized observation is not authentication. This planner does not fetch,
push, create branches, reserve tasks or launch agents. Schema 2 describes a
future adapter contract; each accepted package pins its source and proposed
branch head. Historical claims never constitute a new execution permission.
"""
from __future__ import annotations

import re
from . import development_plan, source_contract, product_policy, master_bridge

BRANCH = re.compile(r"granada/[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
MODE = "reservation_free_package_v2"
FIELDS = ("authority_mode", "contract_sha256", "base_sha", "branch", "expected_head")
MAX_PACKAGES = 100


def valid_binding(value):
    return (value.get("authority_mode") == MODE
            and isinstance(value.get("contract_sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", value["contract_sha256"]) is not None
            and isinstance(value.get("base_sha"), str)
            and source_contract.SHA.fullmatch(value["base_sha"]) is not None
            and value.get("expected_head") == value["base_sha"]
            and isinstance(value.get("branch"), str)
            and BRANCH.fullmatch(value["branch"]) is not None
            and ".." not in value["branch"] and not value["branch"].endswith((".", ".lock"))
            and value.get("repository") in product_policy.SOURCE_APPS)


def select(master, now, *, snapshot_at):
    """Return reviewed work in priority order, plus precise withholding reasons."""
    from .supervisor import SupervisorError, _fresh, _id
    from .supervisor_intent import stamp
    claims = master.get("claims")
    if not isinstance(claims, dict) or claims.get("reservation_mode") != "disabled":
        return [], {"authority": "reservation-free policy not observed"}
    excluded = master.get("excluded")
    if not isinstance(excluded, list):
        raise SupervisorError("invalid exclusions")
    for task in excluded:
        _id(task, "excluded task")
    try:
        projected = development_plan.project(master["queue"], claims, master["registry"],
                                             master["handoffs"], excluded=excluded)
    except (KeyError, TypeError, ValueError, master_bridge.BridgeError) as exc:
        raise SupervisorError("invalid reservation-free authority inventory") from exc
    rows = {row["id"]: row for row in projected["tasks"]}
    packages = master.get("reviewed_packages")
    if not isinstance(packages, list) or len(packages) > MAX_PACKAGES:
        raise SupervisorError("invalid reviewed package inventory")
    candidates, withheld, seen = [], {}, set()
    for entry in packages:
        if not isinstance(entry, dict) or set(entry) != {
                "contract", "source_proof", "observed_at", "master_sha",
                "branch", "expected_head", "git_conflict_state"}:
            raise SupervisorError("invalid reviewed package observation")
        contract = source_contract.decode(entry["contract"])
        task = contract.task_id
        if task in seen:
            raise SupervisorError("duplicate reviewed package")
        seen.add(task)
        binding = {"authority_mode": MODE, "contract_sha256": contract.digest,
                   "base_sha": contract.base_sha, "branch": entry["branch"],
                   "expected_head": entry["expected_head"]}
        row = rows.get(task)
        if not valid_binding({**binding, "repository": contract.repository}):
            raise SupervisorError("invalid package branch binding")
        if entry["source_proof"] != contract.source_proof():
            raise SupervisorError("package source proof mismatch")
        if entry["git_conflict_state"] not in ("clear", "active", "unknown"):
            raise SupervisorError("invalid Git conflict observation")
        if row is None or row["repository"] != contract.repository:
            withheld[task] = "task or repository not in authority"
        elif not row["human_candidate"] or product_policy.blocked_reason(contract.repository, master["registry"]):
            withheld[task] = "task not eligible for reviewed work"
        elif row["existing_evidence_review"]:
            withheld[task] = "existing evidence requires reconciliation"
        elif entry["master_sha"] != master["sha"] or not _fresh(entry["observed_at"], now):
            withheld[task] = "stale source or master review"
        elif not stamp(master["observed_at"]) <= stamp(entry["observed_at"]) <= stamp(snapshot_at):
            withheld[task] = "source observation outside master/runtime window"
        elif entry["git_conflict_state"] != "clear":
            withheld[task] = "Git conflict not cleared"
        else:
            candidates.append({"id": task, "repository": contract.repository,
                               "priority": row["priority"], **binding})
    for row in rows.values():
        if row["human_candidate"] and row["id"] not in seen:
            withheld[row["id"]] = "missing reviewed bounded package"
    candidates.sort(key=lambda row: (master_bridge.PRIORITY[row["priority"]], row["id"]))
    return candidates, withheld
