"""Read-only request-to-dispatch correlation using Orca's durable request ledger.

Pinned to v1.4.286. The runtime's caller-scoped request-show lookup is not
an independent attestation of the original task contract or worker exit.
Never retry a mutation, start a worker, or consume a manual terminal.
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import time
from pathlib import Path
from datetime import datetime, timezone

from . import orca_observe as orca, orca_worker_receipt as worker, quiet_process, strict_json, orca_custody
from . import store
from .config import resolve_command
from .supervisor import LAB, SupervisorError
from .util import iso

UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
MAX_DURATION = 165
# Pinned worker-show internally reconciles starting/stopping rows. Avoid
# the call in those or unknown states on the strict package path. This is
# not an atomic no-write guarantee: Orca may change state after the list.
OBSERVABLE_WORKER_STATES = frozenset({"ready","failed","succeeded","stopped","abandoned"})


def validate_selector(doc):
    if (not isinstance(doc, dict) or set(doc) != {"runtime_id", "request_id", "run_id", "task_id"}
            or not isinstance(doc["request_id"], str) or not UUID.fullmatch(doc["request_id"])
            or not isinstance(doc["runtime_id"], str) or not worker.ID.fullmatch(doc["runtime_id"])
            or any(not isinstance(doc[k], str) or not orca.RUN_ID.fullmatch(doc[k])
                   for k in ("run_id", "task_id"))):
        raise ValueError("invalid private request selector")
    return dict(doc)


def read_selector(path):
    try:
        raw = store.read_existing_bytes(Path(path), worker.MAX_SELECTOR)
    except (OSError, ValueError) as exc:
        raise ValueError("unsafe or unavailable private request selector") from exc
    return validate_selector(strict_json.loads(raw.decode("utf-8")))


def request_result(payload, expected):
    if orca.receipt_runtime(payload) != expected["runtime_id"]:
        return "unverifiable", None
    result = payload.get("result")
    if not isinstance(result, dict) or result.get("requestId") != expected["request_id"]:
        return "unverifiable", None
    state = result.get("state")
    if state == "absent":
        return "absent", None
    if result.get("method") != "orchestration.workerStart":
        return "unverifiable", None
    if state == "pending":
        # Pinned worker-dispatch-start atomically stores accepted task/dispatch
        # even if the runtime dies before its completed mutation receipt.
        checkpoint = result.get("receipt")
        accepted = checkpoint.get("accepted") if isinstance(checkpoint,dict) else None
        if accepted is None:
            return "pending", None
        if (not isinstance(accepted,dict) or accepted.get("taskId") != expected["task_id"]
                or ("runId" in accepted and accepted["runId"] != expected["run_id"])
                or not isinstance(accepted.get("dispatchId"),str)
                or not orca.DISPATCH_ID.fullmatch(accepted["dispatchId"])):
            return "unverifiable", None
        return "pending_accepted", accepted["dispatchId"]
    if state != "completed":
        return "unverifiable", None
    receipt = result.get("receipt")
    if not isinstance(receipt, dict):
        return "unverifiable", None
    mutation = receipt.get("mutation")
    if (not isinstance(mutation, dict) or mutation.get("requestId") != expected["request_id"]
            or type(mutation.get("replayed")) is not bool):
        return "unverifiable", None
    run = receipt.get("run")
    nested_run = run.get("id") if isinstance(run, dict) else None
    run_id = receipt.get("runId", nested_run)
    dispatch = receipt.get("dispatchId")
    if (run_id != expected["run_id"] or (nested_run is not None and nested_run != run_id)
            or receipt.get("taskId") != expected["task_id"]
            or not isinstance(dispatch, str) or not orca.DISPATCH_ID.fullmatch(dispatch)):
        return "unverifiable", None
    # Completed records may contain a failed launch or residual resources.
    # Preserve its dispatch identity without granting any exit or retry.
    return "completed", dispatch


def observe(selector, *, runner=None, hostname=None, _private=False, expected_spec=None,
            expected_worktree=None):
    expected = validate_selector(selector)
    if (hostname or socket.gethostname()).casefold() != LAB:
        raise SupervisorError("request observation must run on lab host")
    if expected_spec is not None and (not isinstance(expected_spec,str) or not 0 < len(expected_spec) <= 16000):
        raise ValueError("invalid expected native task specification")
    if expected_worktree is not None and (not _private or expected_spec is None):
        raise ValueError("worktree correlation requires private bound observation")
    runner = runner or quiet_process.run
    start = time.monotonic()
    findings, observations = [], []

    def call(label, *args):
        remaining=MAX_DURATION-(time.monotonic()-start)
        if remaining<=0:
            findings.append(label+"_budget_exhausted")
            return None
        try:
            proc = runner(resolve_command(["orca", *args, "--environment", "local", "--json"]),
                          capture_output=True, text=True, encoding="utf-8", errors="strict",
                          stdin=subprocess.DEVNULL, timeout=min(20,remaining))
            if (proc.returncode != 0 or not isinstance(proc.stdout, str)
                    or len(proc.stdout.encode("utf-8")) > orca.MAX_BYTES):
                findings.append(label + "_command_failed")
                return None
            data = strict_json.loads(proc.stdout)
            if orca.receipt_runtime(data) != expected["runtime_id"]:
                findings.append(label + "_runtime_mismatch")
                return None
            observations.append(label)
            return data
        except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
            findings.append(label + "_unavailable")
            return None

    def query(label):
        return request_result(call(label, "orchestration", "request-show",
                                   "--request", expected["request_id"], "--full"), expected)

    opening = orca.runtime_identity(call("status", "status"))
    state, dispatch = "unverifiable", None
    fleet_state = direct_state = "unverifiable"
    fleet_row = direct_row = None
    custody = None
    binding = False
    spec_observed = False
    path_observed = False
    if opening is None or opening[1] != orca.SOURCE_VERSION:
        findings.append("runtime_not_source_pinned")
    else:
        state, dispatch = query("request")
        if state in ("completed","pending_accepted"):
            rows = []
            fleet = call("fleet", "orchestration", "worker-list", "--full", "--limit", "100")
            if fleet is not None and not orca.inventory_flags("worker_list", fleet):
                rows = fleet["result"]["workers"]
                ids = [r.get("dispatchId") if isinstance(r, dict) else None for r in rows]
                if (all(isinstance(i, str) and orca.DISPATCH_ID.fullmatch(i) for i in ids)
                        and len(set(ids)) == len(ids) and ids.count(dispatch) == 1):
                    row = rows[ids.index(dispatch)]
                    if row.get("taskId") == expected["task_id"] and row.get("runId") == expected["run_id"]:
                        fleet_row = row
                        fleet_state = orca.worker_observation(row)
                    else:
                        findings.append("fleet_task_run_mismatch")
                else:
                    findings.append("fleet_dispatch_not_unique")
            else:
                findings.append("fleet_scope_incomplete")
            stage = orca_custody._row(orca_custody._row(
                orca_custody._row(fleet_row).get("projection")).get("stage")).get("worker")
            if expected_worktree is not None and (not isinstance(stage,str) or stage not in OBSERVABLE_WORKER_STATES):
                findings.append("native_worker_transition_or_stage_unverified")
                direct = None
            else:
                direct = call("worker", "orchestration", "worker-show", "--dispatch", dispatch, "--full")
            if direct is not None:
                result = direct.get("result")
                row = result.get("dispatch") if isinstance(result, dict) else None
                if (isinstance(row, dict) and row.get("taskId") == expected["task_id"]
                        and row.get("runId") == expected["run_id"]):
                    direct_row = result
                    direct_state = orca.worker_summary(direct, dispatch=dispatch)["status"]
                    if expected_worktree is not None and orca_custody._row(result.get("worker")).get("state")!=stage:
                        findings.append("native_worker_stage_changed_during_observation")
                else:
                    findings.append("direct_task_run_mismatch")
            if fleet_row is not None and direct_row is not None:
                custody = orca_custody.compare_fleet(rows, fleet_row, direct_row, dispatch)
                findings.extend(custody["findings"])
                if expected_worktree is not None:
                    path_observed = orca_custody.worktree_path_matches(direct_row,expected_worktree)
                    if not path_observed:
                        findings.append("native_worktree_path_mismatch_or_missing")
            if fleet_state != direct_state or direct_state not in ("live", "exit_reported_not_authorized"):
                findings.append("worker_liveness_unverified")
            if expected_spec is not None:
                task_payload = call("native_task", "orchestration", "task-list",
                                    "--run", expected["run_id"], "--full")
                spec_observed = native_task_matches(task_payload, expected, dispatch, expected_spec)
                if not spec_observed:
                    findings.append("native_task_spec_or_dispatch_mismatch")
            final_state, final_dispatch = query("request_end")
            if final_dispatch != dispatch or (final_state != state and
                    (state,final_state) != ("pending_accepted","completed")):
                findings.append("request_changed_during_observation")
            else:
                state = final_state
            binding = not findings
        else:
            findings.append("request_" + state + "_preserve_intent")
        closing = orca.runtime_identity(call("status_end", "status"))
        if closing != opening:
            findings.append("runtime_changed_during_observation")
            binding = False
    if time.monotonic() - start > MAX_DURATION:
        findings.append("observation_window_exceeded")
        binding = False
    report = {"schema": 1, "mode": "development_request_correlation",
              "observed_at": iso(), "source_contract": orca.SOURCE_COMMIT,
              "status": "correlated_observation" if binding else "review_required",
              "request_state": state, "fleet_liveness": fleet_state,
              "direct_liveness": direct_state, "observations": observations,
              "findings": findings, "custody": custody, "request_binding_observed": binding,
              "native_task_spec_observed": spec_observed and binding,
              "contract_binding_verified": False, "authenticity_verified": False,
              "exit_confirmed": False, "retry_allowed": False,
              "dispatch_allowed": False, "claim_mutation_allowed": False, "production_hold": True}
    # Private in-process correlation for the watcher's monotonic identity check.
    # Never include raw selectors or dispatch IDs in exported reports.
    if _private:
        if expected_worktree is not None:
            report["native_worktree_path_correlated"] = binding and path_observed
            report["native_internal_reconciliation_excluded"] = False
        if binding and fleet_row is not None and direct_row is not None:
            report["_custody_identity"] = orca_custody.private_identity(fleet_row, direct_row, dispatch)
        return report, dispatch if binding else None
    return report


def fresh_bound_projection(report, opening, closing):
    """Validate a positive bound read, never authenticate native exit or dispatch.

    All consumers use the same pinned source, exact ordered bookends, explicit
    negative permissions and observation window. A boolean alone is not proof.
    """
    if (not isinstance(report, dict) or type(report.get("schema")) is not int
            or report["schema"] != 1
            or report.get("mode") != "development_request_correlation"
            or report.get("source_contract") != orca.SOURCE_COMMIT
            or report.get("status") != "correlated_observation"
            or report.get("findings") != []
            or report.get("observations") != ["status", "request", "fleet", "worker",
                                              "native_task", "request_end", "status_end"]
            or report.get("request_state") not in ("completed", "pending_accepted")
            or report.get("request_binding_observed") is not True
            or report.get("native_task_spec_observed") is not True
            or report.get("direct_liveness") not in ("live", "exit_reported_not_authorized")
            or report.get("fleet_liveness") != report.get("direct_liveness")
            or report.get("production_hold") is not True
            or any(report.get(key) is not False for key in
                   ("authenticity_verified", "contract_binding_verified", "claim_mutation_allowed",
                    "exit_confirmed", "retry_allowed", "dispatch_allowed"))):
        return False
    if "custody" in report and (not orca_custody.valid_report(report["custody"])
                                or report["custody"]["status"] == "contradictory"):
        return False
    stamp = report.get("observed_at")
    if not isinstance(stamp, str):
        return False
    try:
        observed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        return observed.tzinfo is not None and opening <= observed <= closing
    except (ValueError, TypeError, OverflowError):
        return False


def native_task_matches(payload, expected, dispatch, spec):
    if orca.receipt_runtime(payload) != expected["runtime_id"]:
        return False
    result = payload.get("result")
    if not isinstance(result,dict) or result.get("runId") != expected["run_id"] or result.get("legacyReadOnly") not in (None,False) or ("legacyReadOnly" in result and result["legacyReadOnly"] is not False):
        return False
    tasks = result.get("tasks")
    if (not isinstance(tasks,list) or type(result.get("count")) is not int
            or result["count"] != len(tasks)):
        return False
    ids = [t.get("id") if isinstance(t,dict) else None for t in tasks]
    if (any(not isinstance(i,str) or not orca.RUN_ID.fullmatch(i) for i in ids)
            or len(set(ids)) != len(ids) or ids.count(expected["task_id"]) != 1):
        return False
    row = tasks[ids.index(expected["task_id"])]
    return (row.get("spec") == spec and (row.get("spec_truncated") is None or row.get("spec_truncated") is False)
            and row.get("dispatch_id") == dispatch)
