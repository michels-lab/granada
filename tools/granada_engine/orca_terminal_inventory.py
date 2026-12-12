"""Cross-census diagnostics using Orca 1.4.286 public terminal identities.

No inference of provider root PID, process-tree ownership or exit. A
terminal without a tracked worker is preserved, not declared free/manual.
Raw identities stay in memory. Only bounded counts and reason codes leave.
"""
from __future__ import annotations

from collections import Counter
import re
from . import orca_observe, orca_custody

MAX_ROWS = 100
BUCKETS = ("tracked_unique_local_pty", "unmatched_worker", "ambiguous_worker",
           "remote_or_unverifiable_worker")
TERMINAL_BUCKETS = ("tracked_local_terminal", "unassociated_local_terminal",
                    "ambiguous_local_terminal", "remote_or_unverifiable_terminal")


def _id(value):
    return orca_custody._identity(value)


def _obj(value):
    return value if isinstance(value,dict) else {}


def _rows(payload, key, runtime):
    if orca_observe.receipt_runtime(payload) != runtime or not runtime:
        return None
    rows = _obj(payload.get("result")).get(key)
    if not isinstance(rows,list) or len(rows)>MAX_ROWS or not all(isinstance(r,dict) for r in rows):
        return None
    return rows


def _worker_identity_conflict(row):
    """A public PTY match cannot erase contradictory native custody fields."""
    projection = _obj(row.get("projection"))
    resource = _obj(row.get("resource"))
    projected_resource = _obj(projection.get("resource"))
    _, conflicts = orca_custody.fleet_resource(row)
    if conflicts:
        return True
    for key in ("dispatchId", "runId", "taskId"):
        if key in projection and (not _id(projection[key]) or projection[key] != row.get(key)):
            return True
    for source in (resource, projected_resource):
        for key, target in (("ownerDispatchId", "dispatchId"), ("terminalHandle", "agentTerminalHandle")):
            if key in source and (not _id(source[key]) or source[key] != row.get(target)):
                return True

    # Do not classify an explicitly absent, transferred, released, unknown
    # or releasing resource as tracked current custody. Missing legacy fields
    # remain observations only and never prove ownership.
    for obj, key, allowed in (
            (projected_resource, "state", ("owned",)),
            (resource, "ownershipState", ("owned",)),
            (projected_resource, "releaseState", ("not_requested", "retained")),
            (resource, "releaseState", ("not_requested", "retained"))):
        if key in obj and obj[key] not in allowed:
            return True
    return False


def _resource_ids(row):
    """Both source representations contribute; a contradictory row is not free."""
    projection = _obj(row.get("projection"))
    return {value for value in (_obj(row.get("resource")).get("id"),
                                _obj(projection.get("resource")).get("id")) if _id(value)}


def _incarnation_ids(row):
    return {value for value in (row.get("processIncarnation"),
                                _obj(row.get("projection")).get("processIncarnation")) if _id(value)}


def correlate(terminal_payload, worker_payload, runtime, *, stable=False):
    return _correlate(terminal_payload, worker_payload, runtime, stable=stable,
                      terminal_key=orca_custody.terminal_incarnation)


def _correlate(terminal_payload, worker_payload, runtime, *, stable, terminal_key):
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
    if (orca_observe.inventory_scope_partial(orca_observe.inventory_flags("terminal_list",terminal_payload))
            or orca_observe.inventory_scope_partial(orca_observe.inventory_flags("worker_list",worker_payload))):
        findings.append("cross_census_scope_partial")
    scope=_obj(_obj(terminal_payload.get("result")).get("hostScope"))
    if not isinstance(scope.get("hostIds"),list) or "local" not in scope["hostIds"]:
        findings.append("local_terminal_scope_unverified")
    local_by_handle={}
    worker_by_handle={}
    dispatches=Counter(r["dispatchId"] for r in wrows if _id(r.get("dispatchId")))
    resources=Counter(ident for row in wrows for ident in _resource_ids(row))
    incarnations=Counter(ident for row in wrows for ident in _incarnation_ids(row))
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
                or row.get("server") is not None or row.get("coordinatedFrom") or row.get("handedOnTo")
                or not _id(handle) or not _id(dispatch)):
            counts["remote_or_unverifiable_worker"]+=1
            continue
        if (_worker_identity_conflict(row) or dispatches[dispatch]!=1
                or len(worker_by_handle[handle])!=1
                or any(resources[ident] != 1 for ident in _resource_ids(row))):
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
        exact_key = terminal_key(terminal)
        observed_keys = _incarnation_ids(row)
        # A reused handle may now name another incarnation. Even if this row
        # omits its key, another worker explicitly claiming the terminal's
        # current incarnation makes the association ambiguous.
        incarnation_conflict = ((bool(observed_keys) and
                                 (exact_key is None or observed_keys != {exact_key}))
                                or (exact_key is not None and
                                    incarnations[exact_key] > int(exact_key in observed_keys)))
        if (incarnation_conflict or len(candidates)!=1 or not _id(pty) or not _id(incarnation)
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


# Report-local pseudonyms retain identity equality, never private raw IDs.
ALIAS = re.compile(r"[0-9a-f]{24}")
TERMINAL_IDS = ("handle", "ptyId", "incarnationId", "worktreeId")
WORKER_IDS = ("dispatchId", "agentTerminalHandle", "workspace")
WORKER_FLAGS = ("local", "server_present", "coordinated", "handed_on", "resource_shape_valid", "projected_shape_valid")
# Schema 4 also retains an alias of the compound terminal incarnation,
# not a self-reported equality flag. Earlier schemas lack this evidence.
# False denotes a malformed present value; None an absent optional value.
EVIDENCE_SCHEMA = 4
WORKER_OPTIONAL_IDS = ("row_run", "row_task", "projection_dispatch",
                       "projection_run", "projection_task", "resource_owner", "resource_handle",
                       "resource_id", "projected_id", "projected_owner", "projected_handle",
                       "row_worktree", "projected_worktree", "row_incarnation", "projection_incarnation")
WORKER_STATES = ("projected_state", "resource_state", "release_state", "projected_release")


def project(terminal_payload, worker_payload, runtime, salt, *, stable):
    trows = _rows(terminal_payload, "terminals", runtime)
    wrows = _rows(worker_payload, "workers", runtime)
    if stable is not True or trows is None or wrows is None:
        return None

    def alias(value):
        return orca_observe.identity_alias(value, salt) if _id(value) else None

    def optional_alias(row, key):
        return (alias(row[key]) or False) if key in row else None

    def nullable_alias(row, key):
        return None if row.get(key) is None else (alias(row[key]) or False)

    def state(row, key, allowed):
        if key not in row:
            return None
        return row[key] if row[key] in allowed else False

    def terminal(row):
        return {"local": row.get("executionHostId") == "local",
                **{k: alias(row.get(k)) for k in TERMINAL_IDS},
                "process_incarnation": alias(orca_custody.terminal_incarnation(row))}

    def worker(row):
        projection = _obj(row.get("projection"))
        host = _obj(projection.get("host"))
        durable = _obj(row.get("resource"))
        projected = _obj(projection.get("resource"))
        resource = durable.get("worktreeId")
        return {"local": host.get("id") == "local" and host.get("kind") == "local",
                "dispatchId": alias(row.get("dispatchId")),
                "agentTerminalHandle": alias(row.get("agentTerminalHandle")),
                "workspace": nullable_alias(_obj(projection.get("workspace")), "id"),
                "resource": None if resource is None else (alias(resource) or False),
                "server_present": row.get("server") is not None,
                "coordinated": bool(row.get("coordinatedFrom")),
                "handed_on": bool(row.get("handedOnTo")),
                "resource_shape_valid": row.get("resource") is None or isinstance(row["resource"], dict),
                "projected_shape_valid": "resource" not in projection or isinstance(projection["resource"], dict),
                "row_run": optional_alias(row, "runId"),
                "row_task": optional_alias(row, "taskId"),
                "projection_dispatch": optional_alias(projection, "dispatchId"),
                "projection_run": optional_alias(projection, "runId"),
                "projection_task": optional_alias(projection, "taskId"),
                "resource_owner": optional_alias(durable, "ownerDispatchId"),
                "resource_handle": optional_alias(durable, "terminalHandle"),
                "resource_id": nullable_alias(durable, "id"),
                "projected_id": nullable_alias(projected, "id"),
                "projected_owner": optional_alias(projected, "ownerDispatchId"),
                "projected_handle": optional_alias(projected, "terminalHandle"),
                "row_worktree": nullable_alias(row, "worktreeId"),
                "projected_worktree": nullable_alias(projected, "worktreeId"),
                "row_incarnation": nullable_alias(row, "processIncarnation"),
                "projection_incarnation": nullable_alias(projection, "processIncarnation"),
                "projected_release": state(projected, "releaseState", ("not_requested", "retained")),
                "projected_state": state(projected, "state", ("owned",)),
                "resource_state": state(durable, "ownershipState", ("owned",)),
                "release_state": state(durable, "releaseState", ("not_requested", "retained"))}

    scope = _obj(_obj(terminal_payload.get("result")).get("hostScope"))
    hosts = scope.get("hostIds")
    return {"schema": EVIDENCE_SCHEMA,
            "local_scope": isinstance(hosts, list) and "local" in hosts,
            "partial": (orca_observe.inventory_scope_partial(orca_observe.inventory_flags("terminal_list", terminal_payload))
                        or orca_observe.inventory_scope_partial(orca_observe.inventory_flags("worker_list", worker_payload))),
            "terminals": [terminal(r) for r in trows],
            "workers": [worker(r) for r in wrows]}


def recompute(evidence, *, terminal_count, worker_count, source_stable, partial):
    """Recompute with the original classifier; refuse unreviewable projections."""
    def valid_alias(v):
        return v is None or isinstance(v, str) and ALIAS.fullmatch(v) is not None

    if (source_stable is not True or not isinstance(evidence, dict)
            or set(evidence) != {"schema", "local_scope", "partial", "terminals", "workers"}
            or type(evidence.get("schema")) is not int or evidence["schema"] != EVIDENCE_SCHEMA
            or type(evidence.get("local_scope")) is not bool
            or type(evidence.get("partial")) is not bool or evidence["partial"] is not partial
            or type(terminal_count) is not int or type(worker_count) is not int
            or not 0 <= terminal_count <= MAX_ROWS or not 0 <= worker_count <= MAX_ROWS):
        return None
    ts, ws = evidence["terminals"], evidence["workers"]
    if (not isinstance(ts, list) or len(ts) != terminal_count
            or not isinstance(ws, list) or len(ws) != worker_count):
        return None
    terminals, workers = [], []
    pairs, composite = {}, {}
    for r in ts:
        if (not isinstance(r, dict) or set(r) != {"local", *TERMINAL_IDS, "process_incarnation"}
                or type(r["local"]) is not bool
                or not all(valid_alias(r[k]) for k in (*TERMINAL_IDS, "process_incarnation"))):
            return None
        pair = (r["ptyId"], r["incarnationId"])
        key = r["process_incarnation"]
        if key is not None and (None in pair or (key in composite and composite[key] != pair)):
            return None
        if None not in pair:
            if pair in pairs and pairs[pair] != key:
                return None
            pairs[pair] = key
        if key is not None:
            composite[key] = pair
        terminals.append({"executionHostId": "local" if r["local"] else "remote",
                          **{k: r[k] for k in TERMINAL_IDS}, "processIncarnation": key})
    for r in ws:
        if (not isinstance(r, dict)
                or set(r) != {*WORKER_IDS, *WORKER_FLAGS, *WORKER_OPTIONAL_IDS, *WORKER_STATES, "resource"}
                or any(type(r[k]) is not bool for k in WORKER_FLAGS)
                or not all(valid_alias(r[k]) or (k == "workspace" and r[k] is False) for k in WORKER_IDS)
                or not all(r[k] is False or valid_alias(r[k]) for k in (*WORKER_OPTIONAL_IDS, "resource"))
                or any(r[k] is not None and r[k] is not False and r[k] not in allowed
                       for k, allowed in (("projected_state", ("owned",)),
                           ("resource_state", ("owned",)), ("release_state", ("not_requested", "retained")),
                           ("projected_release", ("not_requested", "retained"))))):
            return None
        def present(mapping):
            return {target:r[source] for target,source in mapping if r[source] is not None}
        projection = {"host": {"id": "local", "kind": "local"} if r["local"] else {},
                      "workspace": {"id": r["workspace"]},
                      **present((("dispatchId", "projection_dispatch"), ("runId", "projection_run"),
                                 ("taskId", "projection_task"), ("processIncarnation", "projection_incarnation"))),
                      "resource": present((("state", "projected_state"), ("id", "projected_id"),
                                           ("ownerDispatchId", "projected_owner"),
                                           ("terminalHandle", "projected_handle"),
                                           ("worktreeId", "projected_worktree"),
                                           ("releaseState", "projected_release")))}
        resource = {"worktreeId":r["resource"],
                    **present((("ownerDispatchId", "resource_owner"), ("terminalHandle", "resource_handle"),
                               ("ownershipState", "resource_state"), ("releaseState", "release_state"),
                               ("id", "resource_id")))}
        if not r["projected_shape_valid"]:
            if projection["resource"]:
                return None
            projection["resource"] = False
        if not r["resource_shape_valid"]:
            if any(value is not None for value in resource.values()):
                return None
            resource = False
        workers.append({"dispatchId": r["dispatchId"], "agentTerminalHandle": r["agentTerminalHandle"],
            **present((("runId", "row_run"), ("taskId", "row_task"), ("worktreeId", "row_worktree"),
                       ("processIncarnation", "row_incarnation"))),
            "projection": projection, "resource": resource,
            "server": {} if r["server_present"] else None, "coordinatedFrom": r["coordinated"],
            "handedOnTo": r["handed_on"]})
    # Internal normalized envelopes, not native receipts. Any coverage gap is
    # carried as a partial flag; no omitted host identifiers are published.
    runtime = "report-local"
    def receipt(result):
        return {"ok": True, "_meta": {"runtimeId": runtime}, "result": result}
    t = receipt({"terminals": terminals, "totalCount": terminal_count, "truncated": partial,
                 "hostScope": {"hostIds": ["local" if evidence["local_scope"] else "remote"],
                               "omittedHostIds": []}})
    w = receipt({"workers": workers, "scope": {"source": "all"},
                 "page": {"hasMore": False, "nextCursor": None, "total": worker_count}})
    return _correlate(t, w, runtime, stable=True, terminal_key=lambda row: row.get("processIncarnation"))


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
