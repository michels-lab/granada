"""Close a development scheduler journal only after independent published evidence.

Local candidate review is separate from an external reviewer accepting the
candidate and publishing an authoritative handoff. These operations never
start workers, mutate master claims, complete product work or publish code.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import candidate_review, master_bridge, recovery
from .cluster import ClusterError
from .cluster_cycle import Contract, Journal
from .source_contract import PackageContract

SHA = re.compile(r"[0-9a-f]{40}")


def _sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def _active(journal):
    row = journal.doc["active"]
    if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k]
            for k in ("task_id", "repository", "owner", "branch", "node_id")):
        raise ClusterError("no valid active transaction")
    if row["task_id"] not in journal.doc["attempted"] or not _sha(row.get("claim_commit")):
        raise ClusterError("claim identity not durable")
    return row


def record_candidate(path, checkout, contract, *, syntax="commonjs"):
    """Bind exact Git/Node evidence to the already finished worker journal."""
    path = Path(path)
    from .runtime_journals import require_writable
    require_writable(path)
    if not path.is_file():
        raise ClusterError("existing journal required")
    with recovery.exclusive(path.parent):
        journal = Journal(path)
        row = _active(journal)
        result = row.get("result")
        if (row.get("phase") != "review_required" or not isinstance(result, dict)
                or result.get("state") != "candidate" or result.get("exit_confirmed") is not True
                or not _sha(result.get("commit"))):
            raise ClusterError("candidate worker exit or result not confirmed")
        if not isinstance(contract, (Contract, PackageContract)) or any(row.get(k) != getattr(contract, k)
                for k in ("task_id", "repository", "base_sha", "target")):
            raise ClusterError("review contract differs from reserved scope")
        if isinstance(contract, PackageContract):
            if (row.get("contract_schema") != 2 or row.get("contract_sha256") != contract.digest
                    or row.get("targets") != [c.path for c in contract.changes]):
                raise ClusterError("package contract differs from reserved scope")
        elif row.get("contract_schema") is not None:
            raise ClusterError("package cannot be reviewed under legacy scope")
        proof = candidate_review.review(checkout, contract, branch=row["branch"],
                                        candidate_sha=result["commit"], syntax=syntax)
        previous = row.get("candidate_review")
        if previous is not None and previous != proof:
            raise ClusterError("candidate evidence changed; preserve prior review")
        journal.phase("review_required", candidate_review=proof)
        return {"state": "review_required", "candidate": proof, "dispatch_allowed": False,
                "production_hold": True, "claim_mutation_allowed": False}


def handoff_proof(row, snapshot):
    """Require exact historical owner/branch and current published handoff.

    Caller MasterCheckout independently fetches remote bookends and checks
    claim commit ancestry. This pure predicate does not authenticate inputs.
    """
    if not _sha(snapshot.get("sha")) or snapshot.get("fresh_fetch") is not True:
        raise master_bridge.BridgeError("fresh master handoff required")
    return handoff_structure(row, snapshot)


def handoff_structure(row, snapshot):
    """Shared historical structural predicate, deliberately no freshness claim."""
    if not _sha(snapshot.get("sha")):
        raise master_bridge.BridgeError("master revision missing")
    active = master_bridge.validate_claims(snapshot["claims"])
    if row["task_id"] in active or any(
            c["repository"].casefold() == row["repository"].casefold() for c in active.values()):
        raise master_bridge.BridgeError("repository reservation remains active")
    doc = snapshot.get("handoffs", {})
    latest, history = doc.get("latest"), doc.get("history")
    if not isinstance(latest, dict) or not isinstance(history, list):
        raise master_bridge.BridgeError("handoff history missing")
    handoff = latest.get(row["task_id"])
    if (not isinstance(handoff, dict) or any(handoff.get(k) != row[v] for k, v in (
            ("task_id", "task_id"), ("repository", "repository"),
            ("from_owner", "owner"), ("branch", "branch")))):
        raise master_bridge.BridgeError("handoff identity mismatch")
    ident = handoff.get("handoff_id")
    matches = [h for h in history if isinstance(h, dict) and h.get("handoff_id") == ident]
    if not isinstance(ident, str) or not ident or matches != [handoff]:
        raise master_bridge.BridgeError("handoff not uniquely recorded in history")
    result = row.get("result", {})
    if result.get("exit_confirmed") is not True:
        raise master_bridge.BridgeError("worker exit unconfirmed")
    if result.get("state") == "candidate":
        proof = row.get("candidate_review", {})
        commits = handoff.get("commits")
        if (not isinstance(proof, dict) or proof.get("status") != "syntax_verified"
                or proof.get("candidate_sha") != result.get("commit")
                or proof.get("base_sha") != row.get("base_sha")
                or proof.get("target") != row.get("target")
                or proof.get("branch") != row.get("branch")
                or proof.get("task_id") != row.get("task_id")
                or proof.get("repository") != row.get("repository")
                or not isinstance(commits, list) or result.get("commit") not in commits):
            raise master_bridge.BridgeError("candidate review and handoff commit required")
        if row.get("contract_schema") == 2:
            files = proof.get("files")
            if (proof.get("schema") != 2 or proof.get("contract_sha256") != row.get("contract_sha256")
                    or not isinstance(row.get("contract_sha256"), str)
                    or not re.fullmatch(r"[0-9a-f]{64}", row["contract_sha256"])
                    or not isinstance(files, list)
                    or any(not isinstance(f, dict) for f in files)
                    or [f.get("path") for f in files] != row.get("targets")):
                raise master_bridge.BridgeError("package review scope mismatch")
        elif proof.get("schema") == 2 or row.get("contract_schema") is not None:
            raise master_bridge.BridgeError("package review requires exact reservation")
        if handoff.get("status") == "completed":
            if (handoff.get("evidence_status") != "verified"
                    or not isinstance(handoff.get("validations"), list)
                    or not handoff["validations"] or handoff.get("blockers")):
                raise master_bridge.BridgeError("external verified review required")
        elif (handoff.get("status") != "released" or handoff.get("evidence_status") != "blocked"
              or not (handoff.get("blockers") or handoff.get("remaining_work"))):
            raise master_bridge.BridgeError("invalid candidate review handoff")
    elif result.get("state") == "blocked":
        if (handoff.get("status") != "released" or handoff.get("evidence_status") != "blocked"
                or not (handoff.get("blockers") or handoff.get("remaining_work"))):
            raise master_bridge.BridgeError("blocked release evidence required")
    else:
        raise master_bridge.BridgeError("unknown worker outcome")
    return {"master_sha": snapshot["sha"], "handoff_id": ident,
            "status": handoff["status"], "evidence_status": handoff["evidence_status"]}


def paired_handoff(row, prior, snapshot, *, require_fresh=False):
    """Correlate immutable claim origin, retained histories and exact closure.

    An apparently valid latest handoff is insufficient: both append-only
    histories must retain their original prefix and contain the same unique
    closure ID. This predicate never proves process-tree exit or authenticity.
    """
    from .supervisor_intent import stamp
    from .source_contract import valid_claim_metadata
    proof = handoff_proof(row, snapshot) if require_fresh else handoff_structure(row, snapshot)
    original = master_bridge.validate_claims(prior["claims"]).get(row["task_id"])
    if (not isinstance(original, dict)
            or any(original.get(k) != row.get(k) for k in ("task_id", "repository", "owner", "branch"))):
        raise master_bridge.BridgeError("historical claim identity mismatch")
    if row.get("contract_schema") == 2:
        expected = {"schema": 2, "sha256": row.get("contract_sha256"), "base_sha": row.get("base_sha")}
        if not valid_claim_metadata(expected) or original.get("granada_contract") != expected:
            raise master_bridge.BridgeError("historical package claim mismatch")
    elif "granada_contract" in original or row.get("contract_schema") is not None:
        raise master_bridge.BridgeError("package claim cannot use legacy reconciliation")
    closed, handoff = paired_claim_archive(original, row["task_id"], prior, snapshot,
                                          proof["handoff_id"], proof["status"])
    if require_fresh:
        from .supervisor_intent import stamp
        if stamp(handoff["created_at"]) > stamp(snapshot.get("observed_at")):
            raise master_bridge.BridgeError("closure timestamp exceeds current authority observation")
    return proof, closed, handoff


def paired_claim_archive(original, task_id, prior, snapshot, ident, status):
    """Shared archive predicate for cluster and native candidate review.

    Callers separately establish reservation identity, package scope, ancestry
    and outcome. This proves retained structure only, not worker exit.
    """
    from .supervisor_intent import stamp
    if not isinstance(ident,str) or not ident or status not in ("completed","released"):
        raise master_bridge.BridgeError("invalid closure identity")
    for key in ("claims","handoffs"):
        old_doc,new_doc=prior.get(key),snapshot.get(key)
        if (not all(isinstance(d,dict) and type(d.get("version")) is int and d["version"]==1
                    for d in (old_doc,new_doc))):
            raise master_bridge.BridgeError("invalid historical authority document")
        old,new=old_doc.get("history"),new_doc.get("history")
        if (not isinstance(old,list) or not isinstance(new,list) or new[:len(old)]!=old
                or any(isinstance(item,dict) and item.get("handoff_id")==ident for item in old)):
            raise master_bridge.BridgeError("authority history changed or closure predates claim")
    archived=[item for item in snapshot["claims"]["history"]
              if isinstance(item,dict) and item.get("handoff_id")==ident]
    handoff=snapshot["handoffs"].get("latest",{}).get(task_id)
    history=[item for item in snapshot["handoffs"]["history"]
             if isinstance(item,dict) and item.get("handoff_id")==ident]
    if len(archived)!=1 or not isinstance(handoff,dict) or history!=[handoff]:
        raise master_bridge.BridgeError("closure not uniquely paired in histories")
    closed=archived[0]
    if (any(closed.get(key)!=value for key,value in original.items() if key!="heartbeat_at")
            or closed.get("status")!=status or handoff.get("status")!=status
            or handoff.get("from_role")!=original.get("role")
            or not isinstance(original.get("role"),str) or not original["role"]):
        raise master_bridge.BridgeError("archived claim or reviewer role mismatch")
    try:
        chronology=(stamp(original["claimed_at"])<=stamp(original["heartbeat_at"])
                    <=stamp(closed["heartbeat_at"])<=stamp(closed["closed_at"])
                    ==stamp(handoff["created_at"]))
    except (ValueError,RuntimeError,KeyError,TypeError) as exc:
        raise master_bridge.BridgeError("invalid closure chronology") from exc
    if not chronology:
        raise master_bridge.BridgeError("invalid closure chronology")
    return closed,handoff


def reconcile(path, authority):
    """Resume after an external reviewer or an already published blocked release.

    No release call, worker launch, retry, or automatic claim takeover.
    A failed or missing proof leaves the journal byte-for-byte unchanged.
    """
    path = Path(path)
    from .runtime_journals import require_writable
    require_writable(path)
    if not path.is_file():
        raise ClusterError("existing journal required")
    with recovery.exclusive(path.parent):
        journal = Journal(path)
        row = _active(journal)
        result = row.get("result")
        if (row.get("phase") not in ("review_required", "release_intent", "released", "reconcile")
                or not isinstance(result, dict) or result.get("exit_confirmed") is not True
                or result.get("state") not in ("blocked", "candidate")):
            raise ClusterError("worker exit and outcome required")
        proof = authority.verify_handoff(row)
        if (not isinstance(proof, dict) or not _sha(proof.get("master_sha"))
                or not isinstance(proof.get("handoff_id"), str)
                or not proof["handoff_id"] or proof.get("status") not in ("released", "completed")):
            raise ClusterError("invalid remote handoff proof")
        journal.phase("released", handoff_sha=proof["master_sha"], external_handoff=proof)
        journal.finish()
        return {"state": "reconciled", "task_id": row["task_id"], "handoff": proof,
                "dispatch_allowed": False, "production_hold": True,
                "claim_mutation_allowed": False}
