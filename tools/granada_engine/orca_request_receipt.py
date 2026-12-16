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

from . import orca_observe as orca, orca_worker_receipt as worker, strict_json, orca_custody
from . import store, orca_fleet_pages, native_receipt_reader
from .config import resolve_command
from .supervisor import LAB, SupervisorError
from .util import iso

UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
MAX_DURATION = 165
# The common Orca observer holds starting/stopping and unverified stages.
# A pre-check cannot exclude internal reconciliation if the runtime races.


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
        # A receipt-bearing absence contradicts the no-row projection.
        if result.get("receipt") is not None:
            return "unverifiable",None
        return "absent", None
    if result.get("method") != "orchestration.workerStart":
        return "unverifiable", None
    if state == "pending":
        # Pinned worker-dispatch-start atomically stores accepted task/dispatch
        # even if the runtime dies before its completed mutation receipt.
        checkpoint = result.get("receipt")
        accepted = checkpoint.get("accepted") if isinstance(checkpoint,dict) else None
        if accepted is None:
            if checkpoint is not None and not isinstance(checkpoint,dict):
                return "unverifiable",None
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
    findings, observations = [], []

    reader = native_receipt_reader.Reader(runner, resolve_command, expected["runtime_id"], MAX_DURATION,
                                          findings, observations, wall_clock=iso)
    call = reader.call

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
            rows, fleet_finding = orca_fleet_pages.collect(call, fleet)
            if fleet_finding:
                findings.append(fleet_finding)
                rows = []
            else:
                matches = [row for row in rows if row["dispatchId"] == dispatch]
                if len(matches) != 1:
                    findings.append("fleet_dispatch_not_unique")
                elif matches[0].get("taskId") != expected["task_id"] or matches[0].get("runId") != expected["run_id"]:
                    findings.append("fleet_task_run_mismatch")
                else:
                    fleet_row = matches[0]
                    fleet_state = orca.worker_observation(fleet_row)
            stage = orca.worker_show_stage(fleet_row)
            if stage is None:
                findings.append("native_worker_transition_or_stage_unverified")
                custody = orca_custody.prequery_report(fleet_row)
                if custody is not None:
                    findings.extend(custody["findings"])
                direct = None
            else:
                direct = call("worker", "orchestration", "worker-show", "--dispatch", dispatch, "--full")
            if direct is not None:
                result = direct.get("result")
                row = result.get("dispatch") if isinstance(result, dict) else None
                if (isinstance(row, dict) and row.get("taskId") == expected["task_id"]
                        and row.get("runId") == expected["run_id"]):
                    direct_row = result
                    evidence = orca.correlate_worker(rows, fleet_row, direct, dispatch, stage)
                    direct_state = evidence["direct_liveness"]
                    custody = evidence["custody"]
                    if not evidence["stage_matches"]:
                        findings.append("native_worker_stage_changed_during_observation")
                else:
                    findings.append("direct_task_run_mismatch")
            if fleet_row is not None and direct_row is not None:
                if custody is not None:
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
            # An absent/pending record is a durable regression only inside
            # a stable source-pinned runtime window. A failed bookend is not
            # evidence that a previously accepted request disappeared.
            if state in ("absent","pending"):
                state="unverifiable"
    observed_at = reader.finish()
    if any(item in findings for item in ("observation_wall_window_invalid","observation_window_exceeded")):
        if state in ("absent","pending"):
            state="unverifiable"
    binding = binding and not findings
    report = {"schema": 1, "mode": "development_request_correlation",
              "capture_started_at": reader.started_at,
              "observed_at": observed_at, "source_contract": orca.SOURCE_COMMIT,
              "status": "correlated_observation" if binding else "review_required",
              "request_state": state, "fleet_liveness": fleet_state,
              "direct_liveness": direct_state, "observations": observations,
              "findings": findings, "transport_failures":reader.transport_failures,
              "custody": custody, "request_binding_observed": binding,
              "native_task_spec_observed": spec_observed and binding,
              "contract_binding_verified": False, "authenticity_verified": False,
              "native_internal_reconciliation_excluded": False,
              "exit_confirmed": False, "retry_allowed": False,
              "dispatch_allowed": False, "claim_mutation_allowed": False, "production_hold": True}
    # Private in-process correlation for the watcher's monotonic identity check.
    # Never include raw selectors or dispatch IDs in exported reports.
    if _private:
        if expected_worktree is not None:
            report["native_worktree_path_correlated"] = binding and path_observed
        if binding and fleet_row is not None and direct_row is not None:
            report["_custody_identity"] = orca_custody.private_identity(fleet_row, direct_row, dispatch)
        return report, dispatch if binding else None
    return report


def fresh_native_window(report, opening, closing):
    """A current native capture, positive or negative, belongs to this poll.

    A deadline/clock failure must not be promoted into a durable contradiction.
    Legacy injected fixture projections are handled by their callers, not here.
    """
    if (not isinstance(report,dict) or type(report.get("schema")) is not int
            or report["schema"]!=1 or report.get("mode")!="development_request_correlation"
            or report.get("source_contract")!=orca.SOURCE_COMMIT
            or not isinstance(report.get("findings"),list)
            or any(not isinstance(item,str) for item in report["findings"])
            or any(item=="observation_wall_window_invalid" or item=="observation_window_exceeded"
                   or item.endswith("_budget_exhausted") for item in report["findings"])):
        return False
    return native_receipt_reader.valid_window(report.get("capture_started_at"),
        report.get("observed_at"),MAX_DURATION,opening=opening,closing=closing)


def uncertain_sample():
    """A negative diagnostic with no claim about native request state."""
    return {"request_state":"unverifiable","direct_liveness":"unverifiable",
            "request_binding_observed":False,"dispatch_allowed":False,
            "exit_confirmed":False,"retry_allowed":False},None


def transient_transport_only(report, opening, closing):
    """Permit another read after transport loss, never after a contradiction.

    The failure labels originate at the runner boundary. Only the expected
    consequences of the missing observations are permitted; extra findings,
    invalid windows, or contradictory custody are not normalized away.
    """
    if (not fresh_native_window(report,opening,closing)
            or report.get("request_binding_observed") is not False
            or report.get("production_hold") is not True
            or any(report.get(k) is not False for k in
                   ("authenticity_verified","contract_binding_verified","claim_mutation_allowed",
                    "exit_confirmed","retry_allowed","dispatch_allowed"))
            or (report.get("custody") is not None and
                (not orca_custody.valid_report(report["custody"]) or
                 report["custody"]["status"]=="contradictory"))):
        return False
    failures=report.get("transport_failures")
    allowed={"status","request","fleet","worker","native_task","request_end","status_end",
             *("fleet_page_"+str(i) for i in range(2,orca_fleet_pages.MAX_PAGES+1))}
    if (not isinstance(failures,list) or not failures
            or any(not isinstance(v,str) or v not in allowed for v in failures)
            or len(set(failures))!=len(failures)
            or not isinstance(report.get("observations"),list)
            or any(v in report["observations"] for v in failures)):
        return False
    findings=set(report["findings"])
    required={v+"_unavailable" for v in failures}
    if not required.issubset(findings):
        return False
    permitted=set(required)
    if "status" in failures:
        permitted.add("runtime_not_source_pinned")
    if "request" in failures:
        permitted.add("request_unverifiable_preserve_intent")
    if any(v=="fleet" or v.startswith("fleet_page_") for v in failures):
        permitted.update(("fleet_scope_incomplete","native_worker_transition_or_stage_unverified",
                          "worker_liveness_unverified"))
    if "worker" in failures:
        permitted.add("worker_liveness_unverified")
    if "native_task" in failures:
        permitted.add("native_task_spec_or_dispatch_mismatch")
    if "request_end" in failures:
        permitted.add("request_changed_during_observation")
    if "status_end" in failures:
        permitted.add("runtime_changed_during_observation")
        if report.get("request_state")=="unverifiable":
            permitted.update(("request_absent_preserve_intent","request_pending_preserve_intent"))
    return findings.issubset(permitted)


def fresh_bound_projection(report, opening, closing, *, require_spec=True):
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
            or type(report.get("native_task_spec_observed")) is not bool
            or not orca_fleet_pages.bound_observations(report.get("observations"),
                    require_spec=report["native_task_spec_observed"])
            or report.get("request_state") not in ("completed", "pending_accepted")
            or report.get("request_binding_observed") is not True
            or (require_spec and report.get("native_task_spec_observed") is not True)
            or report.get("direct_liveness") not in ("live", "exit_reported_not_authorized")
            or report.get("fleet_liveness") != report.get("direct_liveness")
            or report.get("production_hold") is not True
            or any(report.get(key) is not False for key in
                   ("authenticity_verified", "contract_binding_verified", "claim_mutation_allowed",
                    "exit_confirmed", "retry_allowed", "dispatch_allowed"))):
        return False
    if ("custody" in report and (require_spec or report["custody"] is not None)
            and (not orca_custody.valid_report(report["custody"])
                 or report["custody"]["status"] == "contradictory")):
        return False
    stamp = report.get("observed_at")
    if not isinstance(stamp, str):
        return False
    try:
        observed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if observed.tzinfo is None or not opening <= observed <= closing:
            return False
        # Older injected fixture projections have no opening timestamp;
        # the current native reader always provides one.
        if "capture_started_at" in report:
            return fresh_native_window(report,opening,closing)
        return True
    except (ValueError, TypeError, OverflowError):
        return False


def native_task_matches(payload, expected, dispatch, spec):
    tasks,finding=orca.task_inventory(payload,expected["runtime_id"],expected["run_id"])
    if finding:
        return False
    matches=[row for row in tasks if row["id"]==expected["task_id"]]
    if len(matches)!=1:
        return False
    row=matches[0]
    return (row.get("spec")==spec
            and ("spec_truncated" not in row or row["spec_truncated"] is False)
            and row.get("dispatch_id")==dispatch
            and ("dispatchId" not in row or row["dispatchId"]==dispatch))
