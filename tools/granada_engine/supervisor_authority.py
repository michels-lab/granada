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


def select(master, now, *, snapshot_at, retry_bindings=None):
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
    retry_bindings = retry_bindings or {}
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
        if row is not None and row["repository"] != contract.repository:
            withheld[task] = "task or repository not in authority"
        elif task in excluded:
            # A settled task may have been removed by master queue rebuild.
            # Still validate the package shape and any present task identity.
            continue
        elif row is None:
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
        elif task in retry_bindings and retry_bindings[task] != {
                "repository": contract.repository, **binding}:
            # A definitive no-effect rejection permits a different provider,
            # not silently changing the reviewed task or its source boundary.
            withheld[task] = "retry package differs from durable intent"
        else:
            candidates.append({"id": task, "repository": contract.repository,
                               "priority": row["priority"], **binding})
    for row in rows.values():
        if row["human_candidate"] and row["id"] not in seen:
            withheld[row["id"]] = "missing reviewed bounded package"
    candidates.sort(key=lambda row: (master_bridge.PRIORITY[row["priority"]], row["id"]))
    return candidates, withheld



def handoff_digest(handoff):
    """Exact historical record commitment; not a signature."""
    import hashlib
    import json
    return hashlib.sha256(json.dumps(handoff,sort_keys=True,separators=(",",":"),
                             ensure_ascii=True,allow_nan=False).encode("ascii")).hexdigest()


def retained_settlements(master, history):
    """Revalidate every prior settlement before another fixture proposal.

    A later handoff may exist, but must not rewrite or remove the exact
    historical closure. Older journals without the digest remain readable,
    yet require independent review before any new proposal.
    """
    try:
        archive=master["handoffs"]
        development_plan.index_handoffs(archive)
        records={row["handoff_id"]:row for row in archive["history"]}
        items=master_bridge.index_items(master["queue"])
        for row in history:
            if row["status"]!="settled_no_live_worker":
                continue
            proof=row["settlement_proof"]
            original=records.get(proof["handoff_id"])
            current=items.get(row["task_id"])
            if (original is None or "handoff_sha256" not in proof
                    or any(original.get(key)!=row[key] for key in ("task_id","repository","branch"))
                    or handoff_digest(original)!=proof["handoff_sha256"]
                    or (current is not None and current.get("repository")!=row["repository"])):
                return False
        return True
    except (master_bridge.BridgeError,ValueError,TypeError,KeyError,RecursionError,AttributeError):
        return False


def settlement(snapshot, row, receipt, observed, now):
    """Correlate independent exit/authority/Git fixture evidence, not claims.

    An actual adapter must authenticate all three evidence sources. This
    pure contract rejects mismatched packages and does not authorize replay.
    """
    import hashlib
    import json
    from .supervisor import SupervisorError, _fresh, SHA, SAFE_ID
    from .supervisor_intent import stamp

    def fail():
        raise SupervisorError("exact reservation-free package settlement required")

    master = snapshot.get("master")
    if (not isinstance(master, dict) or master.get("fresh_fetch") is not True
            or not _fresh(master.get("observed_at"), now)
            or not isinstance(master.get("sha"), str) or not SHA.fullmatch(master["sha"])
            or master["sha"] == row["master_sha"] or receipt.get("settled_master_sha") != master["sha"]
            or not isinstance(master.get("claims"), dict)
            or master["claims"].get("reservation_mode") != "disabled"
            or row.get("status") != "accepted"
            or not stamp(row["accepted_at"]) <= stamp(master["observed_at"]) <= stamp(snapshot["observed_at"])):
        fail()
    handoffs = master.get("handoffs")
    if not isinstance(handoffs, dict) or not isinstance(handoffs.get("latest"), dict) or not isinstance(handoffs.get("history"), list):
        fail()
    try:
        latest = development_plan.index_handoffs(handoffs)
        active = master_bridge.index_items(master["queue"]).get(row["task_id"])
    except (master_bridge.BridgeError,ValueError,TypeError,KeyError,RecursionError):
        fail()
    if active is not None and active.get("repository") != row["repository"]:
        fail()
    handoff = latest.get(row["task_id"])
    ident = receipt.get("settled_handoff_id")
    if (not isinstance(ident, str) or not SAFE_ID.fullmatch(ident)
            or not isinstance(handoff, dict) or handoff.get("handoff_id") != ident
            or [h for h in handoffs["history"] if isinstance(h, dict) and h.get("handoff_id") == ident] != [handoff]
            or any(handoff.get(k) != row[k] for k in ("task_id", "repository", "branch"))
            or handoff.get("from_role") != "app-maintainer"
            or not isinstance(handoff.get("from_owner"), str) or not handoff["from_owner"]
            or not stamp(row["accepted_at"]) <= stamp(handoff.get("created_at")) <= stamp(master["observed_at"])):
        fail()
    evidence = snapshot.get("settlement_evidence")
    if (not isinstance(evidence, dict) or set(evidence) != {
            "request_id", "task_id", "repository", "branch", "contract_sha256", "base_sha",
            "candidate_sha", "master_sha", "observed_at", "scope_verified", "qa_verified"}
            or any(evidence[k] != row[k] for k in ("request_id", "task_id", "repository", "branch", "contract_sha256", "base_sha"))
            or evidence["master_sha"] != master["sha"]
            or not _fresh(evidence["observed_at"], now)
            or not observed <= stamp(evidence["observed_at"]) <= stamp(snapshot["observed_at"])
            or not isinstance(evidence["candidate_sha"], str) or not SHA.fullmatch(evidence["candidate_sha"])
            or evidence["scope_verified"] is not True or type(evidence["qa_verified"]) is not bool):
        fail()
    candidate = evidence["candidate_sha"]
    status = (handoff.get("status"), handoff.get("evidence_status"))
    if status == ("completed", "verified"):
        commits = handoff.get("commits")
        if (candidate == row["base_sha"] or not isinstance(commits, list)
                or commits != [candidate] or evidence["qa_verified"] is not True
                or not isinstance(handoff.get("validations"), list) or not handoff["validations"]
                or handoff.get("blockers") or handoff.get("remaining_work")):
            fail()
    elif status == ("released", "blocked"):
        if candidate != row["base_sha"] or handoff.get("commits") not in (None, []):
            fail()  # partial changed branch needs independent reconciliation
    else:
        fail()
    digest = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(",", ":"),
                                      ensure_ascii=True).encode("ascii")).hexdigest()
    return {"handoff_id": ident, "master_sha": master["sha"], "candidate_sha": candidate,
            "evidence_sha256": digest, "handoff_sha256":handoff_digest(handoff)}
