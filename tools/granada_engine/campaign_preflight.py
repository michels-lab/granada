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
from . import source_contract, product_policy

MAX_MANIFEST = 100_000
MAX_TASKS = 6
REF = "refs/heads/main"


class CampaignError(ValueError):
    pass


def read_manifest(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_MANIFEST + 1)
    if len(raw) > MAX_MANIFEST:
        raise CampaignError("campaign manifest too large")
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=review._unique_pairs)
    if (not isinstance(doc, dict) or set(doc) != {"schema", "entries"}
            or type(doc["schema"]) is not int or doc["schema"] != 1
            or not isinstance(doc["entries"], list)
            or not 1 <= len(doc["entries"]) <= MAX_TASKS):
        raise CampaignError("invalid campaign manifest")
    entries = []
    seen = set()
    for row in doc["entries"]:
        if (not isinstance(row, dict) or set(row) != {"checkout", "contract"}
                or not isinstance(row["checkout"], str)
                or not Path(row["checkout"]).is_absolute()):
            raise CampaignError("explicit absolute checkout required")
        contract = source_contract.decode(row["contract"])
        if contract.task_id in seen:
            raise CampaignError("duplicate campaign task")
        seen.add(contract.task_id)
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
    origin = review._text(root, "remote", "get-url", "origin").rstrip("/")
    expected = "https://github.com/" + contract.repository
    if origin not in (expected, expected + ".git"):
        raise CampaignError("source_origin_mismatch")
    if _remote(root) != contract.base_sha:
        raise CampaignError("source_main_moved")
    if review._text(root, "cat-file", "-t", contract.base_sha) != "commit":
        raise CampaignError("source_commit_missing")
    review.verify_package_base(root, contract)
    if _remote(root) != contract.base_sha:
        raise CampaignError("source_main_changed_during_review")
    return {"base_sha": contract.base_sha, "contract_sha256": contract.digest,
            "file_count": len(contract.changes)}


def plan(authority, entries, *, source_check=None):
    source_check = source_check or check_source
    if not 1 <= len(entries) <= MAX_TASKS:
        raise CampaignError("invalid campaign size")
    if any(not isinstance(c, source_contract.PackageContract) for _, c in entries):
        raise CampaignError("reviewed package required")
    by_id = {c.task_id: (path, c) for path, c in entries}
    if len(by_id) != len(entries):
        raise CampaignError("duplicate campaign task")
    # Source observations are bounded and independently reported; blocked
    # work does not starve another explicitly reviewed task.
    snap = lab_preflight.authority_snapshot(authority)
    rows = bridge.index_items(snap["queue"])
    latest = snap["handoffs"]["latest"]
    queue = {**snap["queue"], "items": [
        {**r, **({"last_handoff": latest[k]} if k in latest else {})}
        for k, r in rows.items()]}
    planned = bridge.plan(queue, snap["claims"], snap["registry"], approved=tuple(by_id))
    planned = {r["id"]: r for r in planned}
    result = []
    for ident, (path, contract) in by_id.items():
        row = planned.get(ident)
        entry = {"task_id": ident, "repository": contract.repository,
                 "contract_sha256": contract.digest, "base_sha": contract.base_sha,
                 "file_count": len(contract.changes), "status": "blocked"}
        if row is None or row["repository"] != contract.repository:
            entry["reason"] = "task_or_repository_not_in_authority"
        elif product_policy.blocked_reason(contract.repository):
            entry["reason"] = "product_hold"
        elif row["eligible"] is not True:
            entry["reason"] = row["reason"]
        else:
            try:
                proof = source_check(path, contract)
                if proof != {"base_sha": contract.base_sha, "contract_sha256": contract.digest,
                             "file_count": len(contract.changes)}:
                    raise CampaignError("source_proof_mismatch")
                entry.update(status="source_reviewed", reason="scope_and_base_observed")
            except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
                entry["reason"] = "source_review_required"
        result.append(entry)
    # Re-read authority at the end: a concurrent queue/claim change
    # invalidates all prior eligibility observations, even for another repo.
    final = lab_preflight.authority_snapshot(authority)
    stable = final["sha"] == snap["sha"]
    if not stable:
        for entry in result:
            entry.update(status="blocked", reason="master_changed_during_campaign")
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
            "tasks": result, "reviewed_count": sum(r["status"] == "source_reviewed" for r in result),
            "dispatch_allowed": False, "claim_mutation_allowed": False,
            "production_hold": True, "release_allowed": False}
