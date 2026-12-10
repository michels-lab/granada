"""Cross-census diagnostics using Orca 1.4.286 public terminal identities.

No inference of provider root PID, process-tree ownership or exit. A
terminal without a tracked worker is preserved, not declared free/manual.
Raw identities stay in memory. Only bounded counts and reason codes leave.
"""
from __future__ import annotations

from collections import Counter
from . import orca_observe

MAX_ROWS = 100
BUCKETS = ("tracked_unique_local_pty", "unmatched_worker", "ambiguous_worker",
           "remote_or_unverifiable_worker")
TERMINAL_BUCKETS = ("tracked_local_terminal", "unassociated_local_terminal",
                    "ambiguous_local_terminal", "remote_or_unverifiable_terminal")


def _id(value):
    return isinstance(value,str) and 0 < len(value) <= 512


def _obj(value):
    return value if isinstance(value,dict) else {}


def _rows(payload, key, runtime):
    if orca_observe.receipt_runtime(payload) != runtime or not runtime:
        return None
    rows = _obj(payload.get("result")).get(key)
    if not isinstance(rows,list) or len(rows)>MAX_ROWS or not all(isinstance(r,dict) for r in rows):
        return None
    return rows


def correlate(terminal_payload, worker_payload, runtime, *, stable=False):
    counts=dict.fromkeys(BUCKETS,0)
    terminals=dict.fromkeys(TERMINAL_BUCKETS,0)
    findings=[]
    trows=_rows(terminal_payload,"terminals",runtime)
    wrows=_rows(worker_payload,"workers",runtime)
    if stable is not True or trows is None or wrows is None:
        findings.append("cross_census_unavailable_or_runtime_changed")
        return _report(counts,terminals,findings,False)
    # Both lists must be reviewed as observations. Truncation, omitted hosts
    # or warnings do not make any observed terminal reusable.
    if (orca_observe.inventory_flags("terminal_list",terminal_payload)
            or orca_observe.inventory_flags("worker_list",worker_payload)):
        findings.append("cross_census_scope_partial")
    scope=_obj(_obj(terminal_payload.get("result")).get("hostScope"))
    if not isinstance(scope.get("hostIds"),list) or "local" not in scope["hostIds"]:
        findings.append("local_terminal_scope_unverified")
    local_by_handle={}
    worker_by_handle={}
    dispatches=Counter(r["dispatchId"] for r in wrows if _id(r.get("dispatchId")))
    ptys=Counter((r["ptyId"],r["incarnationId"]) for r in trows
        if r.get("executionHostId")=="local" and _id(r.get("ptyId")) and _id(r.get("incarnationId")))
    for row in trows:
        if row.get("executionHostId")=="local" and _id(row.get("handle")):
            local_by_handle.setdefault(row["handle"],[]).append(row)
    for row in wrows:
        if _id(row.get("agentTerminalHandle")):
            worker_by_handle.setdefault(row["agentTerminalHandle"],[]).append(row)
    matched=set()
    for row in wrows:
        projection=_obj(row.get("projection"))
        host=_obj(projection.get("host"))
        handle=row.get("agentTerminalHandle")
        dispatch=row.get("dispatchId")
        workspace=_obj(projection.get("workspace")).get("id")
        resource=_obj(row.get("resource")).get("worktreeId")
        if (host.get("id")!="local" or host.get("kind")!="local"
                or row.get("server") is not None or row.get("coordinatedFrom")
                or not _id(handle) or not _id(dispatch)):
            counts["remote_or_unverifiable_worker"]+=1
            continue
        if dispatches[dispatch]!=1 or len(worker_by_handle[handle])!=1:
            counts["ambiguous_worker"]+=1
            continue
        candidates=local_by_handle.get(handle,[])
        if not candidates:
            counts["unmatched_worker"]+=1
            continue
        terminal=candidates[0]
        pty=terminal.get("ptyId")
        incarnation=terminal.get("incarnationId")
        worktree=terminal.get("worktreeId")
        if (len(candidates)!=1 or not _id(pty) or not _id(incarnation)
                or ptys[(pty,incarnation)]!=1 or not _id(worktree)
                or not _id(workspace) or workspace!=worktree
                or (resource is not None and resource!=worktree)):
            counts["ambiguous_worker"]+=1
            continue
        counts["tracked_unique_local_pty"]+=1
        matched.add(handle)
    for row in trows:
        handle=row.get("handle")
        if row.get("executionHostId")!="local" or not _id(handle):
            terminals["remote_or_unverifiable_terminal"]+=1
        elif handle in matched:
            terminals["tracked_local_terminal"]+=1
        elif len(local_by_handle[handle])!=1 or handle in worker_by_handle:
            terminals["ambiguous_local_terminal"]+=1
        else:
            terminals["unassociated_local_terminal"]+=1
    if counts["ambiguous_worker"] or terminals["ambiguous_local_terminal"]:
        findings.append("cross_census_identity_ambiguous")
    if counts["unmatched_worker"]:
        findings.append("worker_terminal_not_observed")
    if terminals["unassociated_local_terminal"]:
        findings.append("unassociated_local_terminal_preserve")
    if counts["remote_or_unverifiable_worker"] or terminals["remote_or_unverifiable_terminal"]:
        findings.append("remote_or_unverifiable_resource_preserve")
    return _report(counts,terminals,findings,True)


def _report(workers,terminals,findings,observed):
    return {"mode":"public_cross_census_diagnostic","observed":observed,
            "workers":workers,"terminals":terminals,"findings":findings,
            "scope_complete":False,"provider_root_verified":False,
            "worker_exit_verified":False,"dispatch_allowed":False}


FINDINGS = frozenset(("cross_census_unavailable_or_runtime_changed",
    "cross_census_scope_partial", "local_terminal_scope_unverified",
    "cross_census_identity_ambiguous", "worker_terminal_not_observed",
    "unassociated_local_terminal_preserve", "remote_or_unverifiable_resource_preserve"))
NEGATIVE = ("scope_complete","provider_root_verified","worker_exit_verified","dispatch_allowed")


def review(value, *, terminal_count, worker_count, source_stable):
    """Review a sanitized public summary; do not echo arbitrary report strings."""
    blank = _report(dict.fromkeys(BUCKETS,0),dict.fromkeys(TERMINAL_BUCKETS,0),
                    ["cross_census_summary_invalid"],False)
    if (not isinstance(value,dict) or set(value)!=set(blank)
            or value.get("mode")!="public_cross_census_diagnostic"
            or type(value.get("observed")) is not bool
            or any(value.get(k) is not False for k in NEGATIVE)):
        return blank
    wc,tc=value.get("workers"),value.get("terminals")
    reasons=value.get("findings")
    if (not isinstance(wc,dict) or set(wc)!=set(BUCKETS)
            or not isinstance(tc,dict) or set(tc)!=set(TERMINAL_BUCKETS)
            or any(type(n) is not int or not 0<=n<=MAX_ROWS for n in (*wc.values(),*tc.values()))
            or not isinstance(reasons,list) or len(reasons)>len(FINDINGS)
            or any(not isinstance(x,str) or x not in FINDINGS for x in reasons)
            or len(set(reasons))!=len(reasons)):
        return blank
    if value["observed"]:
        if (source_stable is not True or type(terminal_count) is not int or type(worker_count) is not int
                or sum(wc.values())!=worker_count or sum(tc.values())!=terminal_count
                or wc["tracked_unique_local_pty"]!=tc["tracked_local_terminal"]
                or "cross_census_unavailable_or_runtime_changed" in reasons):
            return blank
    elif (sum(wc.values()) or sum(tc.values())
          or reasons!=["cross_census_unavailable_or_runtime_changed"]):
        return blank
    required = set()
    if wc["ambiguous_worker"] or tc["ambiguous_local_terminal"]:
        required.add("cross_census_identity_ambiguous")
    if wc["unmatched_worker"]:
        required.add("worker_terminal_not_observed")
    if tc["unassociated_local_terminal"]:
        required.add("unassociated_local_terminal_preserve")
    if wc["remote_or_unverifiable_worker"] or tc["remote_or_unverifiable_terminal"]:
        required.add("remote_or_unverifiable_resource_preserve")
    if not required.issubset(reasons):
        return blank
    return _report(dict(wc),dict(tc),list(reasons),value["observed"])
