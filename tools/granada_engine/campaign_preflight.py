"""Read-only campaign intake: explicit contracts, authority and source bookends.

No provider, checkout, claim, candidate execution, push or automatic approval.
The Git clones and private manifest are operator-selected trusted inputs.
"""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import candidate_review as review, lab_preflight, master_bridge as bridge
from . import source_contract, product_policy, development_plan, development_ref, supervisor_authority, strict_json
from .store import _read_state_bytes

MAX_MANIFEST = 100_000
MAX_TASKS = 6
REF = "refs/heads/main"


class CampaignError(ValueError):
    pass


def read_manifest(path):
    raw = _read_state_bytes(Path(path), MAX_MANIFEST)
    if raw is None:
        raise CampaignError("campaign manifest missing")
    doc = strict_json.loads(raw.decode("utf-8"))
    if (not isinstance(doc, dict) or set(doc) != {"schema", "entries"}
            or type(doc["schema"]) is not int or doc["schema"] not in (1, 2)
            or not isinstance(doc["entries"], list)
            or not 1 <= len(doc["entries"]) <= MAX_TASKS):
        raise CampaignError("invalid campaign manifest")
    entries = []
    seen = set()
    fields = {"checkout", "contract"} if doc["schema"] == 1 else {"checkout", "contract", "branch", "expected_head"}
    for row in doc["entries"]:
        if (not isinstance(row, dict) or set(row) != fields
                or not isinstance(row["checkout"], str)
                or not Path(row["checkout"]).is_absolute()):
            raise CampaignError("explicit absolute checkout required")
        contract = source_contract.decode(row["contract"])
        if contract.task_id in seen:
            raise CampaignError("duplicate campaign task")
        seen.add(contract.task_id)
        if doc["schema"] == 2:
            binding = {"authority_mode":supervisor_authority.MODE,"repository":contract.repository,
                       "contract_sha256":contract.digest,"base_sha":contract.base_sha,
                       "branch":row["branch"],"expected_head":row["expected_head"]}
            if not supervisor_authority.valid_binding(binding):
                raise CampaignError("invalid reviewed branch scope")
            entries.append((Path(row["checkout"]), contract, binding))
        else:
            entries.append((Path(row["checkout"]), contract))
    return entries


def _remote(root):
    fields = review._text(root, "ls-remote", "--exit-code", "origin", REF).split()
    if len(fields) != 2 or fields[1] != REF or not source_contract.SHA.fullmatch(fields[0]):
        raise CampaignError("source_remote_unverified")
    return fields[0]


def check_source(checkout, contract):
    root = Path(checkout).resolve(strict=True)
    if not root.is_dir() or Path(review._text(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise CampaignError("source_checkout_root_required")
    # The full fetch/push URL sets must describe exactly the reviewed repo.
    # A valid first URL can hide an additional destination.
    try:
        origin = development_ref._origin(root, contract.repository)
    except development_ref.RefError as exc:
        raise CampaignError("source_origin_mismatch") from exc
    if _remote(root) != contract.base_sha:
        raise CampaignError("source_main_moved")
    if review._text(root, "cat-file", "-t", contract.base_sha) != "commit":
        raise CampaignError("source_commit_missing")
    review.verify_package_base(root, contract)
    if _remote(root) != contract.base_sha:
        raise CampaignError("source_main_changed_during_review")
    if development_ref._origin(root, contract.repository) != origin:
        raise CampaignError("source_origin_changed_during_review")
    return contract.source_proof()


def check_branch(checkout, contract, binding, *, published_head=None):
    """Read the exact base, reviewed blobs and existing branch, twice.

    A matching ref is not proof that no writer is working. Do not turn
    this evidence into a 'clear' conflict observation or create a branch.
    """
    root = Path(checkout).resolve(strict=True)
    if (not supervisor_authority.valid_binding(binding)
            or binding["contract_sha256"] != contract.digest
            or binding["repository"] != contract.repository
            or binding["base_sha"] != contract.base_sha):
        raise CampaignError("invalid branch contract identity")
    ref = "refs/heads/" + binding["branch"]
    origin = development_ref._origin(root, contract.repository)
    opening = development_ref._remote(root, ref)
    if published_head is not None and (not isinstance(published_head,str)
            or not source_contract.SHA.fullmatch(published_head) or published_head==contract.base_sha):
        raise CampaignError("invalid published candidate identity")
    expected = binding["expected_head"] if published_head is None else published_head
    if opening != expected:
        raise CampaignError("candidate_branch_moved")
    proof = check_source(root, contract)
    if development_ref._origin(root, contract.repository) != origin or development_ref._remote(root, ref) != opening:
        raise CampaignError("candidate_branch_changed_during_review")
    return proof


def plan(authority, entries, *, source_check=None, branch_check=None):
    source_check = source_check or check_source
    branch_check = branch_check or check_branch
    if not 1 <= len(entries) <= MAX_TASKS:
        raise CampaignError("invalid campaign size")
    if any(not isinstance(entry, (tuple, list)) or len(entry) not in (2, 3)
           or not isinstance(entry[1], source_contract.PackageContract) for entry in entries):
        raise CampaignError("reviewed package required")
    if len({len(entry) for entry in entries}) != 1:
        raise CampaignError("mixed manifest authority versions")
    by_id = {entry[1].task_id: entry for entry in entries}
    if len(by_id) != len(entries):
        raise CampaignError("duplicate campaign task")
    # Source observations are bounded and independently reported; blocked
    # work does not starve another explicitly reviewed task.
    snap = lab_preflight.authority_snapshot(authority, development=True)
    reservation_free = snap["claims"].get("reservation_mode") == "disabled"
    if reservation_free:
        projected = development_plan.project(snap["queue"], snap["claims"], snap["registry"], snap["handoffs"])
        planned = {row["id"]: {**row, "eligible": row["human_candidate"] and not row["existing_evidence_review"],
                   "reason": "existing evidence requires reconciliation" if row["existing_evidence_review"] else row["reason"]}
                   for row in projected["tasks"]}
    else:
        rows = bridge.index_items(snap["queue"])
        latest = snap["handoffs"]["latest"]
        queue = {**snap["queue"], "items": [
            {**r, **({"last_handoff": latest[k]} if k in latest else {})}
            for k, r in rows.items()]}
        planned = {r["id"]: r for r in bridge.plan(queue, snap["claims"], snap["registry"], approved=tuple(by_id))}
    def inspect(package):
        path, contract = package[:2]
        binding = package[2] if len(package) == 3 else None
        proof = source_check(path,contract) if binding is None else branch_check(path,contract,binding)
        if proof != contract.source_proof():
            raise CampaignError("source_proof_mismatch")
        return proof

    result = []
    for ident, package in by_id.items():
        path, contract = package[:2]
        binding = package[2] if len(package) == 3 else None
        row = planned.get(ident)
        entry = {"task_id": ident, "repository": contract.repository,
                 "contract_sha256": contract.digest, "base_sha": contract.base_sha,
                 "file_count": len(contract.changes), "status": "blocked"}
        if binding is not None and (not reservation_free or not supervisor_authority.valid_binding(binding)
                                    or binding["repository"] != contract.repository or binding["contract_sha256"] != contract.digest
                                    or binding["base_sha"] != contract.base_sha):
            entry["reason"] = "package_authority_not_verified"
        elif row is None or row["repository"] != contract.repository:
            entry["reason"] = "task_or_repository_not_in_authority"
        elif product_policy.blocked_reason(contract.repository, snap["registry"]):
            entry["reason"] = "product_hold"
        elif row["eligible"] is not True:
            entry["reason"] = row["reason"]
        else:
            try:
                proof = inspect(package)
                entry.update(status="source_reviewed", reason="scope_and_base_observed")
                if binding is not None:
                    entry.update(branch=binding["branch"], expected_head=binding["expected_head"],
                                 git_conflict_state="unknown", source_proof=proof,
                                 source_observed_at=datetime.now(timezone.utc).isoformat())
            except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
                entry["reason"] = "source_review_required"
        result.append(entry)
    # Each independently observed source must survive a second pass after
    # the last first-pass check. A late movement in one repository does not
    # discard another repository's current evidence.
    for entry in result:
        if entry["status"]!="source_reviewed":
            continue
        try:
            proof=inspect(by_id[entry["task_id"]])
            entry["source_bookends_match"]=True
            if "source_proof" in entry:
                entry.update(source_proof=proof,source_observed_at=datetime.now(timezone.utc).isoformat())
        except (OSError,ValueError,TypeError,RecursionError,subprocess.SubprocessError):
            entry.update(status="blocked",reason="source_changed_during_campaign",
                         source_bookends_match=False)
            entry.pop("source_proof",None)
            entry.pop("source_observed_at",None)
    # The authority bookends enclose both source passes. Same SHA but
    # contradictory retained document contents is also not stable evidence.
    final = lab_preflight.authority_snapshot(authority, development=True)
    stable = (final["sha"] == snap["sha"] and
              all(final.get(key)==snap.get(key) for key in ("queue","claims","registry","handoffs")))
    if not reservation_free and final.get("pending_legacy_transaction")!=snap.get("pending_legacy_transaction"):
        stable=False
    if not stable:
        for entry in result:
            entry.update(status="blocked", reason="master_changed_during_campaign")
            entry.pop("source_proof", None)
            entry.pop("source_observed_at", None)
    priority = {r["id"]: bridge.PRIORITY.get(r["priority"], 9) for r in planned.values()}
    result.sort(key=lambda r: (priority.get(r["task_id"], 9), r["task_id"]))
    seen_repos = set()
    for entry in result:
        if entry["status"] == "source_reviewed":
            repo = entry["repository"].casefold()
            if repo in seen_repos:
                entry.update(status="deferred", reason="same_repository_serialization")
            else:
                seen_repos.add(repo)
    return {"schema": 1, "mode": "development_campaign_preflight",
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "master_sha": snap["sha"], "master_bookends_match": stable,
            "authority_mode": "reservation_free" if reservation_free else "historical_fixture",
            "actual_concurrent_writes_verified": False,
            "master_observed_at": snap.get("observed_at"),
            "pending_legacy_transaction": final.get("pending_legacy_transaction","unknown"),
            "tasks": result, "reviewed_count": sum(r["status"] == "source_reviewed" for r in result),
            "dispatch_allowed": False, "claim_mutation_allowed": False,
            "production_hold": True, "release_allowed": False}
