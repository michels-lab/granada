"""Bounded scheduling core with persistent intent and explicit review boundary.

This module is deliberately not a CLI launcher. The executor and resource
probe must be supplied by a verified runtime adapter; no queue text is run.
A successful candidate is not a completed product task. Keep its reservation
until a review/handoff path is implemented and authorized.
"""
from __future__ import annotations

import copy
import json
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .cluster import Node, ClusterError
from .master_bridge import BridgeError
from .store import save_json, load_json_snapshot, _json_bytes

MAX_JOURNAL_BYTES = 2_000_000
from .source_contract import PackageContract


@dataclass(frozen=True)
class Contract:
    task_id: str
    repository: str
    base_sha: str
    target: str
    brief: str

    def __post_init__(self):
        from .master_bridge import SUPPORTED
        if not self.task_id or self.repository not in SUPPORTED:
            raise ValueError("invalid approved task identity")
        if not re.fullmatch(r"[0-9a-f]{40}", self.base_sha):
            raise ValueError("contract must pin a full source SHA")
        # Only reviewed new JS candidates in the initial scheduler. No
        # existing-file edit, paths escaping repo, or arbitrary commands.
        if not re.fullmatch(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.js", self.target):
            raise ValueError("invalid candidate target")
        if not self.brief.strip() or len(self.brief) > 4000:
            raise ValueError("invalid bounded task brief")


@dataclass(frozen=True)
class Result:
    state: str
    detail: str
    commit: str | None = None
    exit_confirmed: bool = False

    def __post_init__(self):
        if type(self.exit_confirmed) is not bool:
            raise ValueError("worker exit confirmation must be explicit")
        if self.state not in ("candidate", "blocked") or not self.detail.strip():
            raise ValueError("invalid worker result")
        if self.state == "candidate" and not re.fullmatch(r"[0-9a-f]{40}", self.commit or ""):
            raise ValueError("candidate requires commit evidence")
        if self.commit is not None and not re.fullmatch(r"[0-9a-f]{40}", self.commit):
            raise ValueError("invalid candidate SHA")


def validate_journal(doc):
    """Shared structural validation of persistent attempt/history evidence."""
    if (not isinstance(doc, dict) or type(doc.get("version")) is not int
            or doc["version"] != 1 or "active" not in doc
            or not isinstance(doc.get("attempted"), list)
            or not isinstance(doc.get("history"), list)
            or (doc["active"] is not None and not isinstance(doc["active"], dict))):
        raise ClusterError("invalid journal; manual recovery required")
    attempted, history, active = doc["attempted"], doc["history"], doc["active"]
    if (any(not isinstance(x, str) or not x for x in attempted)
            or len(set(attempted)) != len(attempted)
            or any(not isinstance(x, dict) or x.get("phase") != "released"
                   or not isinstance(x.get("task_id"), str) for x in history)):
        raise ClusterError("invalid journal history; manual recovery required")
    completed = [x["task_id"] for x in history]
    if active is not None:
        if (not all(isinstance(active.get(k), str) and active[k]
                    for k in ("task_id", "repository", "owner", "branch", "node_id"))
                or active.get("phase") not in ("claim_intent", "claimed", "executing",
                    "review_required", "release_intent", "released", "reconcile")):
            raise ClusterError("invalid active transaction; manual recovery required")
        completed.append(active["task_id"])
    if attempted != completed:
        raise ClusterError("journal attempt/history mismatch; manual recovery required")
    if len(attempted) > 20_000:
        raise ClusterError("journal history exceeds bound")
    for row in history:
        if (not all(isinstance(row.get(k), str) and row[k]
                    for k in ("task_id", "repository", "owner", "branch", "node_id"))
                or not re.fullmatch(r"[0-9a-f]{40}", row.get("handoff_sha") or "")):
            raise ClusterError("released journal lacks handoff identity")
    return doc


class Journal:
    """A single local node owns a persistent journal under a process lock."""
    def __init__(self, path):
        self.path = Path(path)
        try:
            self._raw, self.doc = load_json_snapshot(self.path,
                {"version": 1, "active": None, "attempted": [], "history": []},
                limit=MAX_JOURNAL_BYTES)
        except ValueError as exc:
            raise ClusterError("invalid journal; preserve for review") from exc
        self.doc = validate_journal(self.doc)
        self._baseline = copy.deepcopy(self.doc)

    def _commit(self, proposed):
        """Caller owns node guard; never update memory before durable publication."""
        from .runtime_journals import require_writable
        require_writable(self.path)
        proposed = validate_journal(copy.deepcopy(proposed))
        raw, current = load_json_snapshot(self.path, None, limit=MAX_JOURNAL_BYTES)
        if raw != self._raw or (raw is not None and current != self._baseline):
            raise ClusterError("stale cluster journal; preserve current evidence")
        encoded = _json_bytes(proposed, max_bytes=MAX_JOURNAL_BYTES)
        save_json(self.path, proposed, expected_raw=raw, max_bytes=MAX_JOURNAL_BYTES)
        self.doc = proposed
        self._baseline = copy.deepcopy(proposed)
        self._raw = encoded

    def save(self):
        self._commit(self.doc)

    def begin(self, row, owner, branch, node, contract=None):
        if self.doc["active"] or row["id"] in self.doc["attempted"]:
            raise ClusterError("work already active or attempted")
        proposed = copy.deepcopy(self.doc)
        proposed["active"] = {"task_id": row["id"], "repository": row["repository"],
                              "owner": owner, "branch": branch,
                              "node_id": node.node_id, "phase": "claim_intent"}
        if contract is not None:
            proposed["active"].update(base_sha=contract.base_sha, target=contract.target)
            if isinstance(contract, PackageContract):
                proposed["active"].update(contract_schema=2, contract_sha256=contract.digest,
                                          targets=[c.path for c in contract.changes])
        proposed["attempted"].append(row["id"])
        self._commit(proposed)

    def phase(self, phase, **fields):
        if not self.doc["active"]:
            raise ClusterError("no active transaction")
        proposed = copy.deepcopy(self.doc)
        proposed["active"].update(phase=phase, **fields)
        self._commit(proposed)

    def finish(self):
        if not self.doc["active"] or self.doc["active"].get("phase") != "released":
            raise ClusterError("cannot clear a reservation without remote release evidence")
        proposed = copy.deepcopy(self.doc)
        proposed["history"].append(proposed["active"])
        proposed["active"] = None
        self._commit(proposed)


class Cycle:
    def __init__(self, authority, node: Node, journal: Journal, contracts,
                 probe: Callable, executor: Callable, *, source_check: Callable | None = None):
        self.authority, self.node, self.journal = authority, node, journal
        self.contracts = {}
        for contract in contracts:
            if not isinstance(contract, (Contract, PackageContract)) or contract.task_id in self.contracts:
                raise ClusterError("invalid or duplicate approved contract")
            self.contracts[contract.task_id] = contract
        self.probe, self.executor = probe, executor
        self.source_check = source_check

    def _source_ready(self, contract):
        if not isinstance(contract, PackageContract):
            return True
        if self.source_check is None:
            return False
        try:
            return self.source_check(contract) == contract.source_proof()
        except (OSError, ValueError, TypeError, RuntimeError):
            return False

    def tick(self):
        """Lock the local node before reading or changing its durable intent."""
        from .recovery import exclusive
        from .runtime_journals import require_writable
        require_writable(self.journal.path)
        self.journal.path.parent.mkdir(parents=True, exist_ok=True)
        with exclusive(self.journal.path.parent):
            self.journal = Journal(self.journal.path)
            return self._tick_locked()

    def _tick_locked(self):
        """Select, claim, execute once, preserve evidence. No blind retry."""
        if self.journal.doc["active"]:
            # A crash may leave a locally recorded release. It is not remote
            # authority: the claim could have been reacquired or the record
            # corrupted. Require the existing independent reconciliation path,
            # rather than blindly clearing the journal and selecting another task.
            row = self.journal.doc["active"]
            return {"state": "reconcile", "active": row}
        from .master_bridge import _legacy_fixture_enabled
        if not _legacy_fixture_enabled():
            return {"state": "migration_hold", "reason": "legacy claim-based worker launches disabled",
                    "dispatch_allowed": False}
        ready, reason = self.probe(self.node)
        if not ready:
            return {"state": "unavailable", "reason": reason}
        snapshot = self.authority.read_plan(
            approved=tuple(self.contracts), excluded=self.journal.doc["attempted"], fetch=True)
        eligible = [row for row in snapshot["tasks"]
                    if row["eligible"] and row["id"] in self.contracts
                    and row["repository"] == self.contracts[row["id"]].repository]
        selected = next((row for row in eligible if self._source_ready(self.contracts[row["id"]])), None)
        if selected is None:
            if eligible:
                return {"state": "unavailable", "reason": "reviewed source proof unavailable"}
            return {"state": "idle", "reason": "no eligible approved tasks"}
        contract = self.contracts[selected["id"]]
        suffix = uuid.uuid4().hex
        owner = "granada-" + self.node.node_id + "-" + suffix
        branch = "granada/" + self.node.node_id + "-" + suffix
        self.journal.begin(selected, owner, branch, self.node, contract)
        try:
            extra = {"contract": contract} if isinstance(contract, PackageContract) else {}
            reservation = self.authority.claim(contract.task_id, owner, branch,
                       approved=(contract.task_id,), node=self.node, **extra)
            if (reservation.get("owner") != owner or reservation.get("task_id") != contract.task_id
                    or reservation.get("repository") != contract.repository
                    or reservation.get("branch") != branch
                    or not re.fullmatch(r"[0-9a-f]{40}", reservation.get("claim_commit") or "")
                    or reservation.get("granada_cluster") != self.node.claim_metadata()):
                raise ClusterError("unexpected published claim identity")
            if isinstance(contract, PackageContract) and reservation.get("granada_contract") != contract.claim_metadata():
                raise ClusterError("published package claim mismatch")
            self.journal.phase("claimed", claim_commit=reservation["claim_commit"])
            ready, reason = self.probe(self.node)
            if ready and not self._source_ready(contract):
                ready, reason = False, "reviewed source changed before execution"
            if not ready:
                result = Result("blocked", reason, exit_confirmed=True)
            else:
                if self.authority.verify_claim(reservation) is not True:
                    raise BridgeError("fresh claim proof missing")
                self.journal.phase("executing")
                # The adapter must honor the pinned base and exact reviewed targets,
                # exact commit scope, quiet execution and runtime lease.
                result = self.executor(contract, self.node, reservation)
                if not isinstance(result, Result):
                    raise ClusterError("invalid worker result")
            self.journal.phase("review_required", result={
                "state": result.state, "detail": result.detail, "commit": result.commit,
                "exit_confirmed": result.exit_confirmed})
            # A syntax-only candidate is not an integration or completion.
            # Preserve it under reservation until reviewed.
            if result.state == "candidate":
                return {"state": "review_required", "task_id": contract.task_id}
            if not result.exit_confirmed:
                self.journal.phase("reconcile", error="worker_exit_unconfirmed")
                return {"state": "reconcile", "task_id": contract.task_id}
            self.journal.phase("release_intent")
            released = self.authority.release(contract.task_id, owner,
                          outcome="Candidate blocked: " + result.detail,
                          blockers=[result.detail])
            if not re.fullmatch(r"[0-9a-f]{40}", released or ""):
                raise BridgeError("missing remote handoff SHA")
            self.journal.phase("released", handoff_sha=released)
            self.journal.finish()
            return {"state": "blocked", "task_id": contract.task_id}
        except Exception as exc:
            # Do not release or retry on ambiguous worker/transport failure.
            # The node might still be running or the remote push may have won.
            # A write can fail before or after the atomic replacement. Reload
            # the durable record before recording any diagnostic. Never use
            # a mutated in-memory object to erase a released transaction.
            try:
                self.journal = Journal(self.journal.path)
                active = self.journal.doc["active"]
                if (active is not None and active["task_id"] == contract.task_id
                        and active["owner"] == owner and active["branch"] == branch
                        and active["phase"] != "released"):
                    self.journal.phase("reconcile", error=type(exc).__name__,
                                       prior_phase=active["phase"])
            except (OSError, ValueError, RuntimeError, RecursionError):
                # Storage itself may be unavailable. Preserve any durable
                # intent; caller must inspect, never repeat the side effect.
                pass
            return {"state": "reconcile", "task_id": contract.task_id}


def run_bounded(cycle, max_tasks=3):
    """Continue independent blocked work; stop for idle, review or ambiguity."""
    if type(max_tasks) is not int or not 1 <= max_tasks <= 6:
        raise ValueError("campaign limit must be 1..6")
    results = []
    for _ in range(max_tasks):
        result = cycle.tick()
        results.append(result)
        if result["state"] != "blocked":
            break
    return results
