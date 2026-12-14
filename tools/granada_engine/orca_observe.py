"""Bounded read-only Orca diagnostics on the lab host.

No command output is a dispatch authorization. Only a redacted structural
summary is returned; real schema/coverage must be verified separately.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import re
import socket
import subprocess
import time
from datetime import datetime, timezone
from . import observation_transport, strict_json, orca_custody
from .config import resolve_command
from .supervisor import LAB, SupervisorError
from . import observation_scope
from .util import iso

COMMANDS = (
    ("status", ("status", "--json")),
    ("host_list", ("host", "list", "--json")),
    ("agent_list", ("agent", "list", "--json")),
    ("agent_installed", ("agent", "installed", "--json")),
    ("terminal_list", ("terminal", "list", "--json")),
    ("worktree_ps", ("worktree", "ps", "--json")),
    ("run_list", ("orchestration", "run-list", "--full", "--limit", "100", "--json")),
    ("worker_list", ("orchestration", "worker-list", "--full", "--limit", "100", "--json")),
    ("task_list", ()),  # Expanded into explicitly scoped read-only calls below.
    ("automation_list", ("automations", "list", "--json")),
)
DISPATCH_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,119}$")
MAX_BYTES = 2_000_000
MAX_SHAPE_NODES = 3000
MAX_TASK_RUNS = 8
MAX_CAPTURE_SECONDS = 300
RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,119}$")
# Source-pinned contract, not proof of the installed version.
SOURCE_VERSION = "1.4.286"
SOURCE_COMMIT = "761f5274edab678710c2a97e797de6f827b9e301"
VERSION = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,4}$")
# Only safe status enums are surfaced. Never emit arbitrary prompt text,
# paths, environment values, credentials or receipt IDs.
ENUMS = frozenset(("running", "waiting", "idle", "ready", "pending", "completed",
                   "failed", "blocked", "dispatched", "stopped", "lost", "exited",
                   "unknown", "unverifiable", "settled", "active", "inactive",
                   "working", "done", "succeeded", "alive", "dead", "enabled", "disabled",
                   "local", "remote", "none", "success", "error", "not_running",
                   "stale_bootstrap", "graph_not_ready", "starting", "bound", "flag", "all",
                   "environment", "ssh", "live", "transferred", "owned", "user_owned", "external", "reclaimable", "retained", "release_pending",
                   "release_unknown", "released", "abandoned"))
KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,45}$")
KNOWN = frozenset(("ok", "result", "data", "status", "state", "scope", "coverage",
    "complete", "runtime", "runtimeId", "runtime_id", "host", "hostId",
    "environment", "environmentId", "hosts", "items", "tasks", "task", "dispatches",
    "dispatch", "workers", "worker", "worktrees", "worktree", "sessions",
    "session", "agents", "agent", "processes", "terminals", "id", "taskId",
    "dispatchId", "worktreeId", "stopReason", "liveness", "outcome",
    "nextCursor", "hasMore", "total", "count", "message", "error", "code",
    "hostScope", "hostIds", "omittedHostIds", "executionHostId", "sessionId",
    "agentId", "runId", "kind", "version", "runtimeVersion", "truncated",
    "automations", "automation", "enabled", "provider", "providerId",
    "covered", "omitted", "environments", "terminal", "terminalId",
    "_meta", "target", "app", "graph", "reachable", "appVersion", "runs",
    "page", "partialHostErrors", "warnings", "totalCount", "source",
    "dispatch_id", "task_id", "run_id", "orcaSessionId", "handle",
    "agentTerminalHandle", "workerState", "dispatchStatus", "terminalState",
    "projection", "verdict", "resource", "releaseState", "agentIdentity",
    "exitCause", "connected", "orphaned", "stage", "activity", "agentWait",
    "observation", "terminalResource", "dispatchIds", "caller", "pid", "running",
    "handedOnTo", "coordinatedFrom", "server", "backgroundWait"))
IDENTITIES = frozenset(("id", "runtimeId", "runtime_id", "hostId",
    "executionHostId", "environmentId", "sessionId", "agentId", "taskId",
    "dispatchId", "worktreeId", "runId", "terminalId", "hostIds",
    "omittedHostIds", "dispatch_id", "task_id", "run_id", "orcaSessionId",
    "handle", "agentTerminalHandle", "dispatchIds", "handedOnTo", "coordinatedFrom"))
PROVIDERS = frozenset(("codex", "grok", "antigravity", "opencode", "copilot",
    "kiro", "vibe", "ollama", "claude", "gemini"))


def shape(value, depth=0, *, key="", salt=None, budget=None):
    """Bounded, privacy-preserving shape; correlate opaque IDs only per report."""
    if salt is None:
        salt = secrets.token_bytes(32)
    if budget is None:
        budget = [MAX_SHAPE_NODES]
    budget[0] -= 1
    if depth >= 9 or budget[0] < 0:
        return {"type": "truncated"}
    if isinstance(value, dict):
        fields = {}
        for k, v in value.items():
            if k in KNOWN and budget[0] > 0:
                fields[k] = shape(v, depth+1, key=k, salt=salt, budget=budget)
        return {"type": "object", "fields": fields,
                "unknown_field_count": len(value)-len(fields)}
    if isinstance(value, list):
        # Report up to 20 rows, with explicit truncation. Never infer full
        # inventory from a bounded diagnostic sample.
        sample = []
        for v in value[:20]:
            if budget[0] <= 0:
                break
            sample.append(shape(v, depth+1, key=key, salt=salt, budget=budget))
        return {"type": "array", "count": len(value),
                "truncated": len(sample) < len(value), "sample": sample}
    if key == "pid":
        # A positive PID is correlated only inside this capture. Never
        # export the numeric identifier or make it a stable cross-report ID.
        if type(value) is int and 0 < value <= 2**64 - 1:
            return {"type": "string", "alias": identity_alias("runtime-pid:" + str(value), salt)}
        return {"type": "invalid"}
    if type(value) is bool:
        return {"type": "boolean", "value": value}
    if isinstance(value, str):
        if key in IDENTITIES:
            digest = hmac.new(salt, value.encode("utf-8"), hashlib.sha256).hexdigest()
            return {"type": "string", "alias": digest[:24]}
        if key == "appVersion" and VERSION.fullmatch(value):
            return {"type": "string", "version": value}
        if key in ("provider", "providerId", "agent") and value in PROVIDERS:
            return {"type": "string", "enum": value}
        return {"type": "string", **({"enum": value} if value in ENUMS else {})}
    return {"type": "null" if value is None else "number"}


def identity_alias(value, salt):
    return hmac.new(salt, value.encode("utf-8"), hashlib.sha256).hexdigest()[:24]


def receipt_runtime(payload):
    """Only a successful, explicitly identified runtime receipt is evidence."""
    meta = payload.get("_meta") if isinstance(payload, dict) else None
    ident = meta.get("runtimeId") if isinstance(meta, dict) else None
    if (not isinstance(payload, dict) or payload.get("ok") is not True
            or not isinstance(ident, str) or not ident):
        return None
    return ident


def local_host_catalog(payload):
    """Pinned host list uses localSuccess, not a runtime RPC envelope."""
    if receipt_runtime(payload) != "local" or payload.get("id") != "local":
        return None
    result = payload.get("result")
    rows = result.get("hosts") if isinstance(result, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 20:
        return None
    ids = []
    for row in rows:
        if not isinstance(row, dict):
            return None
        kind, ident = row.get("kind"), row.get("id")
        if (kind not in ("local", "ssh", "environment") or not isinstance(ident, str)
                or not ident or (kind == "local" and ident != "local")):
            return None
        ids.append((kind, ident))
    if ids.count(("local", "local")) != 1 or len(set(ids)) != len(rows):
        return None
    return {"count": len(rows), "local_count": 1, "live_readiness_verified": False}


def runtime_identity(payload):
    """Orca v1.4.286 status can be ok:true while the runtime is offline.

    Keep raw runtime/process identity in memory only. Never confuse an
    environment selected through the CLI with the local lab runtime.
    """
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return None
    result = payload.get("result")
    if not isinstance(result, dict):
        return None
    app, runtime, graph, target = (result.get(k) for k in
                                    ("app", "runtime", "graph", "target"))
    if not all(isinstance(x, dict) for x in (app, runtime, graph, target)):
        return None
    runtime_id, version, pid = runtime.get("runtimeId"), runtime.get("appVersion"), app.get("pid")
    if (target.get("kind") != "local" or app.get("running") is not True
            or runtime.get("reachable") is not True or runtime.get("state") != "ready"
            or graph.get("state") != "ready" or not isinstance(runtime_id, str)
            or not runtime_id or not isinstance(version, str) or not VERSION.fullmatch(version)
            or type(pid) is not int or not 0 < pid <= 2**64 - 1):
        return None
    meta = payload.get("_meta")
    if not isinstance(meta, dict) or meta.get("runtimeId") != runtime_id:
        return None
    return (runtime_id, version, pid)


# worker-show is classified as a read in the public RPC, but the pinned
# handler may reconcile a starting/stopping worker. Never deliberately
# query a missing, transitioning, remote or contradictory worker row.
OBSERVABLE_WORKER_STATES = frozenset({"ready", "failed", "succeeded", "stopped", "abandoned"})


def all_run_scope(scope):
    """The pinned CLI emits exactly {source: all} for an unbound inventory."""
    return isinstance(scope, dict) and scope == {"source": "all"}


def fleet_counts(value, total):
    """Validate source inventory counts, allowing omission of zero buckets."""
    if (not isinstance(value, dict) or type(total) is not int or total < 0
            or any(not isinstance(k, str) or not k or type(v) is not int
                   or not 0 <= v <= total for k, v in value.items())
            or sum(value.values()) > total):
        return None
    return {k: v for k, v in value.items() if v}


def worker_show_stage(row):
    if not isinstance(row, dict) or row.get("server") is not None or row.get("coordinatedFrom") or row.get("handedOnTo"):
        return None
    projection = row.get("projection")
    if not isinstance(projection, dict):
        return None
    if not isinstance(row.get("dispatchId"), str) or not DISPATCH_ID.fullmatch(row["dispatchId"]):
        return None
    for key in ("dispatchId", "runId", "taskId"):
        if key in projection and (not isinstance(projection[key], str)
                or not projection[key] or projection[key] != row.get(key)):
            return None
    # Do not query even a stable-stage worker if its existing public
    # resource projections already disagree. worker-show can reconcile
    # native state; this admission guard precedes that call in all callers.
    if orca_custody.prequery_report(row) is not None:
        return None
    stage = projection.get("stage")
    host = projection.get("host")
    state = stage.get("worker") if isinstance(stage, dict) else None
    if (not isinstance(state, str) or state not in OBSERVABLE_WORKER_STATES
            or ("workerState" in row and row["workerState"] != state)
            or not isinstance(host, dict) or host.get("kind") != "local"
            or host.get("id") not in (None, "local")):
        return None
    return state


def worker_show_matches(payload, state):
    result = payload.get("result") if isinstance(payload, dict) else None
    worker = result.get("worker") if isinstance(result, dict) else None
    if not isinstance(worker, dict) or worker.get("state") != state:
        return False
    projection = result.get("projection")
    if not isinstance(projection, dict):
        return False
    stage = projection.get("stage")
    # Legacy direct fixtures may omit the stage; an explicit projection
    # must never contradict the independently reported worker state.
    return "stage" not in projection or (isinstance(stage, dict) and stage.get("worker") == state)


def classify_worker_liveness(verdict, host_kind, resource_state, *, remote):
    """Common conservative liveness rule for native and redacted evidence."""
    if verdict == "live":
        return "live"
    if (verdict != "exited" or host_kind != "local" or remote
            or resource_state not in ("owned", "released")):
        return "unverifiable"
    return "exit_reported_not_authorized"


def worker_observation(row):
    """Inspect the upstream fleet projection, independent of task outcome.

    Diagnostic only: even an exit verdict is not authorization to reuse
    a workspace, clear a claim, or declare a lab runtime idle.
    """
    if not isinstance(row, dict):
        return "unverifiable"
    projection = row.get("projection")
    if not isinstance(projection, dict):
        return "unverifiable"
    liveness = projection.get("liveness")
    host = projection.get("host")
    resource = projection.get("resource")
    if not isinstance(liveness, dict):
        return "unverifiable"
    return classify_worker_liveness(
        liveness.get("verdict"),
        host.get("kind") if isinstance(host, dict) else None,
        resource.get("state") if isinstance(resource, dict) else None,
        remote=(row.get("server") is not None
                or bool(row.get("coordinatedFrom")) or bool(row.get("handedOnTo"))))


def worker_summary(payload, *, dispatch=None):
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict):
        return {"status": "unverifiable"}
    if dispatch is not None:
        returned = result.get("dispatch")
        worker = result.get("worker")
        if (not isinstance(returned, dict) or returned.get("id") != dispatch
                or not isinstance(worker, dict) or worker.get("dispatchId") != dispatch):
            return {"status": "dispatch_identity_mismatch"}
        # Nested dispatch/worker rows must not contradict each other or the
        # top-level projection. A handoff/remote marker on either row makes
        # an exit verdict insufficient even if the projection says local.
        for key in ("taskId","runId"):
            projection = result.get("projection")
            projection = projection if isinstance(projection, dict) else {}
            values=[r[key] for r in (result,returned,worker,projection) if key in r]
            if (any(not isinstance(v,str) or not v for v in values)
                    or any(v!=values[0] for v in values[1:])):
                return {"status":"dispatch_identity_mismatch"}
        projection = result.get("projection")
        if isinstance(projection, dict) and "dispatchId" in projection and projection["dispatchId"] != dispatch:
            return {"status":"dispatch_identity_mismatch"}
        state=worker_observation(result)
        if state=="exit_reported_not_authorized" and any(
                r.get("server") is not None or r.get("coordinatedFrom") or r.get("handedOnTo")
                for r in (returned,worker)):
            state="unverifiable"
        return {"status":state}
    rows = result.get("workers")
    if not isinstance(rows, list):
        return {"status": "unverifiable"}
    counts = {"live": 0, "unverifiable": 0, "exit_reported_not_authorized": 0}
    for row in rows:
        counts[worker_observation(row)] += 1
    return {"status": "observed_rows_only", "counts": counts}


def correlate_worker(rows, selected, payload, dispatch, stage):
    """One fleet/direct correlation for broad and targeted native reads.

    A direct reply alone cannot replace the selected fleet row. Custody
    disagreements in any retained fleet member and changing liveness are
    reported separately. None of these observations proves process exit.
    """
    result = payload.get("result") if isinstance(payload, dict) else None
    direct = worker_summary(payload, dispatch=dispatch)["status"]
    fleet = worker_observation(selected)
    stage_matches = worker_show_matches(payload, stage)
    custody = (orca_custody.compare_fleet(rows, selected, result, dispatch)
               if isinstance(selected, dict) and result is not None else None)
    consistent = (stage_matches and fleet == direct
                  and direct in ("live", "exit_reported_not_authorized")
                  and custody is not None and not custody["findings"])
    return {"fleet_liveness": fleet, "direct_liveness": direct,
            "stage_matches": stage_matches, "custody": custody,
            "consistent": consistent}


WORKER_IDENTITY_FINDING = "worker_inventory_identity_unverified"


def inventory_scope_partial(flags):
    """Identity disagreement is not a pagination/coverage gap.

    Both require review, but the cross-census evidence separately recomputes
    identity ambiguity and must not infer missing rows from that finding.
    Unknown flags stay conservative.
    """
    return any(flag != WORKER_IDENTITY_FINDING for flag in flags)


def inventory_flags(label, payload):
    """Report source-contract gaps, not a complete-scope verdict."""
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict):
        return ["result_envelope_missing"]
    if label == "terminal_list":
        flags = []
        rows, scope = result.get("terminals"), result.get("hostScope")
        total = result.get("totalCount")
        if (not isinstance(rows, list) or type(total) is not int
                or total != len(rows) or result.get("truncated") is not False):
            flags.append("terminal_census_partial_or_unknown")
        if (not isinstance(scope, dict) or not isinstance(scope.get("hostIds"), list)
                or not scope["hostIds"] or not isinstance(scope.get("omittedHostIds"), list)):
            flags.append("host_scope_missing_or_unknown")
        elif scope["omittedHostIds"]:
            flags.append("omitted_hosts_need_identity_review")
        if isinstance(rows, list) and any(not isinstance(r, dict) or not r.get("executionHostId")
                                          for r in rows):
            flags.append("terminal_host_identity_unknown")
        return flags
    if label == "run_list":
        flags = []
        if not isinstance(result.get("runs"), list) or "nextCursor" not in result:
            flags.append("run_page_unknown")
        elif result["nextCursor"] is not None:
            flags.append("more_runs")
        return flags
    if label == "worker_list":
        flags = []
        rows, page, scope = (result.get(k) for k in ("workers", "page", "scope"))
        if not all_run_scope(scope):
            flags.append("worker_list_run_scope_not_all")
        if (not isinstance(rows, list) or not isinstance(page, dict)
                or page.get("hasMore") is not False or page.get("nextCursor") is not None
                or type(page.get("total")) is not int or page["total"] != len(rows)
                or len(rows) > 100
                or ("limit" in page and (type(page["limit"]) is not int or page["limit"] != 100))):
            flags.append("worker_page_partial_or_unknown")
        if isinstance(rows, list):
            ids = [row.get("dispatchId") if isinstance(row, dict) else None for row in rows]
            if (any(not isinstance(ident, str) or not DISPATCH_ID.fullmatch(ident) for ident in ids)
                    or len(set(ids)) != len(ids)
                    or any(isinstance(row.get("projection"), dict)
                           and "dispatchId" in row["projection"]
                           and row["projection"]["dispatchId"] != row["dispatchId"]
                           for row in rows if isinstance(row, dict) and "dispatchId" in row)):
                flags.append(WORKER_IDENTITY_FINDING)
        if "counts" in result and fleet_counts(result["counts"], page.get("total") if isinstance(page, dict) else None) is None:
            flags.append("worker_inventory_warning")
        if (result.get("partialHostErrors") or result.get("warnings")) and "worker_inventory_warning" not in flags:
            flags.append("worker_inventory_warning")
        return flags
    if label == "task_list":
        # Without explicit run selectors the CLI can bind to the calling Run.
        return ["task_list_caller_run_scope_unverified"]
    return []


def task_run_scope(payload, runtime_id):
    """Use only unique, safe Run IDs from the observed local runtime."""
    result = payload.get("result") if isinstance(payload, dict) else None
    meta = payload.get("_meta") if isinstance(payload, dict) else None
    if (not isinstance(result, dict) or not isinstance(meta, dict)
            or not runtime_id or meta.get("runtimeId") != runtime_id
            or payload.get("ok") is not True or not isinstance(result.get("runs"), list)):
        return [], ["task_run_inventory_unverified"]
    rows = result["runs"]
    ids = [row.get("id") if isinstance(row, dict) else None for row in rows]
    if any(not isinstance(ident, str) or not RUN_ID.fullmatch(ident) for ident in ids):
        return [], ["task_run_identity_invalid"]
    if len(set(ids)) != len(ids):
        return [], ["task_run_identity_duplicate"]
    flags = []
    if "nextCursor" not in result or result["nextCursor"] is not None:
        flags.append("task_run_page_partial_or_unknown")
    if len(ids) > MAX_TASK_RUNS:
        flags.append("task_run_budget_exceeded")
    return ids[:MAX_TASK_RUNS], flags


def task_inventory(payload, runtime_id, run_id):
    """One exact Run task inventory contract for broad and targeted reads.

    A count alone cannot certify coverage: duplicate or unaddressable IDs,
    a partial page, a legacy-only projection or conflicting row scope hold
    the entire Run. Missing optional row scope remains legacy-compatible.
    """
    if receipt_runtime(payload)!=runtime_id or not runtime_id:
        return None,"task_run_receipt_identity_unverified"
    result=payload.get("result")
    if not isinstance(result,dict) or result.get("runId")!=run_id:
        return None,"task_run_receipt_identity_unverified"
    tasks=result.get("tasks")
    if (not isinstance(tasks,list) or type(result.get("count")) is not int
            or result["count"]!=len(tasks)
            or ("legacyReadOnly" in result and result["legacyReadOnly"] is not False)
            or result.get("nextCursor") is not None
            or ("truncated" in result and result["truncated"] is not False)
            or result.get("warnings") or result.get("partialHostErrors")):
        return None,"task_run_inventory_unverified"
    ids=[row.get("id") if isinstance(row,dict) else None for row in tasks]
    if (any(not isinstance(i,str) or not RUN_ID.fullmatch(i) for i in ids)
            or len(set(ids))!=len(ids)
            or any("runId" in row and row["runId"]!=run_id for row in tasks)):
        return None,"task_run_inventory_unverified"
    return tasks,None


def observation_stamp(value):
    """Strict offset-aware wall time; never infer UTC for a naive timestamp."""
    if not isinstance(value,str):
        return None
    try:
        dt=datetime.fromisoformat(value.replace("Z","+00:00"))
        return dt.astimezone(timezone.utc) if dt.utcoffset() is not None else None
    except (TypeError,ValueError,OverflowError):
        return None


def capture_window_findings(rows, observed_at):
    """Shared producer/reviewer chronology: preserve partial rows, reject clock jumps."""
    first=previous=None
    invalid=False
    for row in rows:
        if not isinstance(row,dict):
            invalid=True
            continue
        start=observation_stamp(row.get("started_at"))
        end=observation_stamp(row.get("finished_at"))
        if start is None or end is None or end<start or (previous is not None and start<previous):
            invalid=True
            continue
        first=first or start
        previous=end
    captured=observation_stamp(observed_at)
    findings=["observation_time_invalid"] if invalid else []
    if (first is None or previous is None or captured is None or captured<previous
            or (captured-first).total_seconds()>MAX_CAPTURE_SECONDS):
        findings.append("capture_window_invalid")
    return findings


def observe_scoped_tasks(runner, run_payload, runtime_id, salt, *, deadline=None,
                         scope=observation_scope.LAB_ONLY, command_source=None):
    """Never use caller-bound task-list; preserve bounded per-Run evidence."""
    source = command_source or observation_transport.CommandSource(resolve_command)
    ids, flags = task_run_scope(run_payload, runtime_id)
    responses = []
    successful = 0
    for ident in ids:
        remaining = 20 if deadline is None else min(20, deadline-time.monotonic())
        if remaining <= 0:
            flags.append("task_capture_budget_exhausted")
            break
        try:
            command=source.command(observation_scope.local_args(
                ["orca", "orchestration", "task-list", "--run", ident, "--full", "--brief", "--json"], scope))
            if deadline is not None:
                remaining=min(20,deadline-time.monotonic())
                if remaining<=0:
                    flags.append("task_capture_budget_exhausted")
                    break
            proc = runner(command,capture_output=True, text=True, encoding="utf-8", errors="strict",
                          timeout=remaining, stdin=subprocess.DEVNULL)
            source.check()
            if deadline is not None and time.monotonic()>=deadline:
                flags.append("task_capture_budget_exhausted")
                break
            if proc.returncode != 0:
                flags.append("task_run_command_failed")
                continue
            if len((proc.stdout or "").encode("utf-8")) > MAX_BYTES:
                flags.append("task_run_output_too_large")
                continue
            payload = strict_json.loads(proc.stdout)
            tasks,finding=task_inventory(payload,runtime_id,ident)
            if finding:
                flags.append(finding)
                continue
            if deadline is not None and time.monotonic()>=deadline:
                flags.append("task_capture_budget_exhausted")
                break
            successful += 1
            responses.append({"runId": ident, "tasks": tasks})
        except observation_transport.OutputLimit:
            flags.append("task_run_output_too_large")
        except subprocess.TimeoutExpired:
            flags.append("task_run_timeout")
        except (OSError, ValueError, TypeError, RecursionError):
            flags.append("task_run_unavailable_or_invalid_json")
    flags = list(dict.fromkeys(flags))
    return {"status": "json_observed" if successful == len(ids) and not flags else "task_scope_requires_review",
            "returncode": 0 if successful == len(ids) and not flags else 1,
            "shape": shape({"runs": responses}, salt=salt),
            "inventory_flags": flags,
            "task_run_coverage": {"requested": len(ids), "observed": successful,
                                  "limit": MAX_TASK_RUNS,
                                  "requested_aliases": [identity_alias(i, salt) for i in ids],
                                  "observed_aliases": [identity_alias(r["runId"], salt) for r in responses]}}


def inspect(*, dispatch_ids=(), runner=None, hostname=None, _private=False,
            scope=observation_scope.LAB_ONLY, observation_deadline=None, identity_salt=None):
    from . import observation_budget
    host = observation_scope.admit(hostname, scope)
    if identity_salt is not None and (not _private or not isinstance(identity_salt,bytes)
                                       or len(identity_salt)!=32):
        raise SupervisorError("invalid private capture correlation context")
    if scope == observation_scope.LOCAL_OBSERVER and dispatch_ids:
        raise SupervisorError("local observer does not accept dispatch selectors")
    if len(dispatch_ids) > 8 or len(set(dispatch_ids)) != len(dispatch_ids):
        raise SupervisorError("invalid dispatch inspection count")
    for value in dispatch_ids:
        if not isinstance(value, str) or not DISPATCH_ID.fullmatch(value):
            raise SupervisorError("invalid dispatch selector")
    source = observation_transport.CommandSource(resolve_command, physical=runner is None)
    runner = runner or observation_transport.runner(MAX_BYTES)
    commands = list(COMMANDS) + [
        ("worker_show_" + str(i+1),
         ("orchestration", "worker-show", "--dispatch", ident, "--full", "--json"))
        for i, ident in enumerate(dispatch_ids)]
    # Status is sampled again at the end; version/runtime changes and partial
    # coverage must be reviewed before any normalized snapshot is trusted.
    commands.append(("status_end", ("status", "--json")))
    observations = []
    deadline = observation_budget.deadline(MAX_CAPTURE_SECONDS,observation_deadline)
    salt = identity_salt if identity_salt is not None else secrets.token_bytes(32)
    opening_identity = None
    runtime_stable = False
    run_payload = None
    terminal_payload = worker_payload = None
    direct_inventory = None
    for label, args in commands:
        remaining = min(20, deadline-time.monotonic())
        if remaining <= 0:
            observations.append({"command": label, "started_at": iso(),
                                 "finished_at": iso(), "status": "capture_budget_exhausted"})
            break
        row = {"command": label, "started_at": iso()}
        if label == "task_list":
            row.update(observe_scoped_tasks(runner, run_payload,
                        opening_identity[0] if opening_identity else None, salt, deadline=deadline,
                        scope=scope, command_source=source))
            if opening_identity and row["status"] == "json_observed":
                row["runtime_alias"] = identity_alias(opening_identity[0], salt)
            row["finished_at"] = iso()
            observations.append(row)
            continue
        stage = selected = None
        if label.startswith("worker_show_"):
            # Broad diagnostics do not page or infer missing custody. Only
            # targeted observers may traverse bounded native cursor pages.
            matches = ([v for v in direct_inventory if v.get("dispatchId") == args[3]]
                       if direct_inventory is not None else [])
            selected = matches[0] if len(matches) == 1 else None
            stage = worker_show_stage(selected)
            if stage is None:
                row.update(status="worker_show_withheld", finished_at=iso())
                observations.append(row)
                continue
        try:
            command=source.command(observation_scope.local_args(["orca", *args], scope))
            remaining=min(20,deadline-time.monotonic())
            if remaining<=0:
                row.update(status="capture_budget_exhausted",finished_at=iso())
                observations.append(row)
                break
            proc = runner(command,capture_output=True,text=True, encoding="utf-8",
                          errors="strict", timeout=remaining,stdin=subprocess.DEVNULL)
            source.check()
            if time.monotonic()>=deadline:
                # subprocess timeouts do not necessarily include every part
                # of process creation; late successful payloads are not evidence.
                row.update(status="capture_budget_exhausted",finished_at=iso())
                observations.append(row)
                break
            row["returncode"] = proc.returncode
            if proc.returncode != 0:
                row["status"] = "command_failed"
            elif len((proc.stdout or "").encode("utf-8")) > MAX_BYTES:
                row["status"] = "output_too_large"
            else:
                payload = strict_json.loads(proc.stdout)
                if time.monotonic()>=deadline:
                    row={"command":label,"started_at":row["started_at"],
                         "finished_at":iso(),"status":"capture_budget_exhausted"}
                    observations.append(row)
                    break
                if not isinstance(payload, (dict, list)):
                    row["status"] = "unexpected_json"
                else:
                    row["status"] = ("reported_failure" if isinstance(payload, dict)
                                     and payload.get("ok") is False else "json_observed")
                    row["shape"] = shape(payload, salt=salt)
                    if row["status"] == "json_observed":
                        if label in ("status", "status_end"):
                            identity = runtime_identity(payload)
                            if identity is None:
                                row["status"] = "runtime_not_verified_ready"
                            elif label == "status":
                                opening_identity = identity
                            elif identity != opening_identity:
                                row["status"] = "runtime_changed_during_capture"
                            else:
                                runtime_stable = True
                        elif label == "host_list":
                            catalog = local_host_catalog(payload)
                            if catalog is None:
                                row["status"] = "receipt_runtime_unverified"
                            else:
                                row["receipt_kind"] = "local_pairing_store"
                                row["host_catalog"] = catalog
                                row["inventory_flags"] = []
                        elif not opening_identity or receipt_runtime(payload) != opening_identity[0]:
                            row["status"] = "receipt_runtime_unverified"
                        else:
                            row["inventory_flags"] = inventory_flags(label, payload)
                            if label == "run_list":
                                run_payload = payload
                            if label == "terminal_list" and scope == observation_scope.LOCAL_OBSERVER:
                                terminal_payload = payload
                            if label == "worker_list":
                                if scope == observation_scope.LOCAL_OBSERVER:
                                    worker_payload = payload
                                row["worker_liveness"] = worker_summary(payload)
                                if opening_identity[1] == SOURCE_VERSION and not row["inventory_flags"]:
                                    rows = payload["result"]["workers"]
                                    ids = [v.get("dispatchId") if isinstance(v, dict) else None for v in rows]
                                    if (all(isinstance(i, str) and DISPATCH_ID.fullmatch(i) for i in ids)
                                            and len(ids) == len(set(ids))):
                                        direct_inventory = rows
                            elif label.startswith("worker_show_"):
                                evidence = correlate_worker(direct_inventory, selected, payload, args[3], stage)
                                row["selected_dispatch_alias"] = identity_alias(args[3], salt)
                                row["worker_custody"] = evidence["custody"]
                                row["worker_liveness"] = {"status": evidence["direct_liveness"]}
                                if not evidence["stage_matches"]:
                                    row["status"] = "worker_stage_changed_during_observation"
                                elif not evidence["consistent"]:
                                    row["status"] = "worker_correlation_review_required"
            if (row.get("status") == "json_observed" and opening_identity
                    and label != "host_list"):
                row["runtime_alias"] = identity_alias(opening_identity[0], salt)
        except observation_transport.OutputLimit:
            row["status"] = "output_too_large"
        except subprocess.TimeoutExpired:
            row["status"] = "timeout"
        except (OSError, ValueError, TypeError, RecursionError):
            row["status"] = "unavailable_or_invalid_json"
        row["finished_at"] = iso()
        observations.append(row)
        if label == "status" and row["status"] != "json_observed":
            break
    observed_at=iso()
    if time.monotonic()>=deadline or capture_window_findings(observations,observed_at):
        runtime_stable = False
    report = {"mode": ("development_local_diagnostics" if scope == observation_scope.LOCAL_OBSERVER
                       else "development_diagnostics"), "host": host,
            "observed_at": observed_at, "scope_complete": False,
            "dispatch_allowed": False, "observations": observations,
            "diagnostic_only": True,
            "native_internal_reconciliation_excluded": False,
            "runtime_bookends_match": runtime_stable,
            "source_contract": {"version": SOURCE_VERSION, "commit": SOURCE_COMMIT,
                "observed_version_matches": bool(opening_identity and opening_identity[1] == SOURCE_VERSION)},
            "note": "aliases are report-local; installed does not prove quota or readiness"}
    if scope == observation_scope.LOCAL_OBSERVER:
        from . import orca_terminal_inventory
        binding_stable = bool(runtime_stable and opening_identity and opening_identity[1] == SOURCE_VERSION)
        binding_runtime = opening_identity[0] if opening_identity else None
        report["terminal_binding"] = orca_terminal_inventory.correlate(
            terminal_payload, worker_payload, binding_runtime, stable=binding_stable)
        report["terminal_binding_evidence"] = orca_terminal_inventory.project(
            terminal_payload, worker_payload, binding_runtime, salt, stable=binding_stable)
    if _private:
        identity=opening_identity if runtime_stable and opening_identity[1]==SOURCE_VERSION else None
        return report,identity
    return report


def confirm_runtime(expected, salt, *, hostname=None, runner=None, observation_deadline=None,
                    scope=observation_scope.LAB_ONLY):
    """Close a composed capture with one fresh, read-only local status receipt.

    PID, runtime ID and version must all match the opening private identity.
    Export only the existing report-local alias, never the raw identity.
    """
    from . import observation_budget
    observation_scope.admit(hostname, scope)
    if not isinstance(salt,bytes) or len(salt)!=32:
        raise SupervisorError("invalid private capture correlation context")
    deadline=observation_budget.deadline(20,observation_deadline)
    started=datetime.now(timezone.utc)
    status="unverified"
    alias=None
    if (isinstance(expected,tuple) and len(expected)==3
            and isinstance(expected[0],str) and expected[0]
            and expected[1]==SOURCE_VERSION and type(expected[2]) is int and expected[2]>0):
        source=observation_transport.CommandSource(resolve_command, physical=runner is None)
        runner=runner or observation_transport.runner(MAX_BYTES)
        try:
            observation_budget.remaining(deadline)
            command=source.command(observation_scope.local_args(
                ["orca","status","--json"],scope))
            proc=runner(command,capture_output=True,text=True,encoding="utf-8",errors="strict",
                        stdin=subprocess.DEVNULL,timeout=observation_budget.remaining(deadline,20))
            source.check()
            observation_budget.remaining(deadline)
            if (proc.returncode==0 and isinstance(proc.stdout,str)
                    and len(proc.stdout.encode("utf-8"))<=MAX_BYTES):
                identity=runtime_identity(strict_json.loads(proc.stdout))
                observation_budget.remaining(deadline)
                if identity==expected:
                    status="matched"
                    alias=identity_alias(expected[0],salt)
                elif identity is not None:
                    status="changed"
        except TimeoutError:
            status="budget_exhausted"
        except (OSError,ValueError,TypeError,RecursionError,subprocess.SubprocessError):
            status="unverified"
    completed=datetime.now(timezone.utc)
    try:
        observation_budget.remaining(deadline)
    except TimeoutError:
        status="budget_exhausted"
    if not 0<=(completed-started).total_seconds()<=20:
        status="unverified"
    return {"status":status,"started_at":started.isoformat(),
            "completed_at":completed.isoformat(),"runtime_alias":alias if status=="matched" else None}
