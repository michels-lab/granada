"""Targeted direct Orca observation for a previously identified dispatch.

Never infer a request-to-dispatch binding from an ID supplied by an operator.
No receipt here authorizes worker exit, release, claim mutation or dispatch.
Raw selectors, process output and runtime identifiers remain local.
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import time
from pathlib import Path

from . import orca_observe as contract, quiet_process, strict_json, orca_custody
from .config import resolve_command
from .supervisor import LAB, SupervisorError
from .util import iso

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,179}")
MAX_SELECTOR = 4096
MAX_DURATION = 90


def validate_selector(doc):
    if (not isinstance(doc, dict) or set(doc) != {"runtime_id", "dispatch_id"}
            or not isinstance(doc["runtime_id"], str)
            or not ID.fullmatch(doc["runtime_id"])
            or not isinstance(doc["dispatch_id"], str)
            or not contract.DISPATCH_ID.fullmatch(doc["dispatch_id"])):
        raise ValueError("invalid private worker selector")
    return dict(doc)


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def read_selector(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("unsafe private worker selector")
    with path.open("rb") as stream:
        raw = stream.read(MAX_SELECTOR + 1)
    if len(raw) > MAX_SELECTOR:
        raise ValueError("worker selector too large")
    return validate_selector(strict_json.loads(raw.decode("utf-8")))


def observe(selector, *, runner=None, hostname=None):
    selector = validate_selector(selector)
    if (hostname or socket.gethostname()).casefold() != LAB:
        raise SupervisorError("worker observation must run on the lab host")
    runner = runner or quiet_process.run
    started = time.monotonic()
    findings = []
    observations = []
    expected_runtime = selector["runtime_id"]
    dispatch = selector["dispatch_id"]

    def call(label, *args):
        remaining=MAX_DURATION-(time.monotonic()-started)
        if remaining<=0:
            findings.append(label+"_budget_exhausted")
            return None
        try:
            proc = runner(resolve_command(["orca", *args, "--environment", "local", "--json"]), capture_output=True,
                          text=True, encoding="utf-8", errors="strict",
                          stdin=subprocess.DEVNULL, timeout=min(20,remaining))
            if proc.returncode != 0:
                findings.append(label + "_command_failed")
                return None
            if not isinstance(proc.stdout, str) or len(proc.stdout.encode("utf-8")) > contract.MAX_BYTES:
                findings.append(label + "_output_invalid")
                return None
            payload = strict_json.loads(proc.stdout)
            if contract.receipt_runtime(payload) != expected_runtime:
                findings.append(label + "_runtime_mismatch")
                return None
            observations.append(label)
            return payload
        except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
            findings.append(label + "_unavailable")
            return None

    opening = contract.runtime_identity(call("status", "status"))
    fleet_state = direct_state = "unverifiable"
    fleet_row = direct_row = None
    custody = None
    if opening is None or opening[1] != contract.SOURCE_VERSION:
        findings.append("opening_runtime_not_source_pinned")
    else:
        fleet = call("fleet", "orchestration", "worker-list", "--full", "--limit", "100")
        if fleet is not None:
            flags = contract.inventory_flags("worker_list", fleet)
            if flags:
                findings.append("fleet_scope_incomplete")
            else:
                rows = fleet["result"]["workers"]
                if any(not isinstance(row, dict) or not isinstance(row.get("dispatchId"), str)
                       or not contract.DISPATCH_ID.fullmatch(row["dispatchId"]) for row in rows):
                    findings.append("fleet_dispatch_identity_invalid")
                else:
                    ids = [row["dispatchId"] for row in rows]
                    matches = [row for row in rows if row["dispatchId"] == dispatch]
                    if len(set(ids)) != len(ids) or len(matches) != 1:
                        findings.append("fleet_dispatch_not_unique")
                    else:
                        fleet_row = matches[0]
                        findings.extend(orca_custody.fleet_conflicts(rows, fleet_row))
                        fleet_state = contract.worker_observation(fleet_row)
        direct = call("worker", "orchestration", "worker-show", "--dispatch", dispatch, "--full")
        if direct is not None:
            direct_state = contract.worker_summary(direct, dispatch=dispatch)["status"]
            direct_row = direct.get("result")
        if fleet_row is not None and direct_row is not None:
            custody = orca_custody.compare(fleet_row, direct_row, dispatch)
            findings.extend(custody["findings"])
        closing = contract.runtime_identity(call("status_end", "status"))
        if closing != opening:
            findings.append("runtime_changed_during_observation")
        if fleet_state != direct_state:
            findings.append("worker_observations_disagree")
        if direct_state not in ("live", "exit_reported_not_authorized"):
            findings.append("worker_liveness_unverifiable")
    if time.monotonic() - started > MAX_DURATION:
        findings.append("observation_window_exceeded")
    return {
        "schema": 1, "mode": "development_direct_worker_observation",
        "observed_at": iso(), "source_contract": contract.SOURCE_COMMIT,
        "status": "review_required" if findings else "consistent_observation",
        "fleet_liveness": fleet_state, "direct_liveness": direct_state,
        "observations": observations, "findings": findings,
        "custody": custody,
        "request_binding_verified": False, "authenticity_verified": False,
        "exit_confirmed": False, "dispatch_allowed": False,
        "claim_mutation_allowed": False, "production_hold": True,
    }
