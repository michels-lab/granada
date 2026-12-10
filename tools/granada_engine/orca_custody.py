"""Source-pinned public Orca custody correlation, never OS ownership proof."""
from __future__ import annotations

import re
import hashlib
import json

RELEASE_STATES = ("not_requested","retained","requested","releasing","released","unknown")
OWNERSHIP_STATES = ("owned","transferred","user_owned","external","released")
FINDINGS = frozenset({
    "custody_dispatch_mismatch","custody_runId_mismatch","custody_taskId_mismatch",
    "custody_task_alias_mismatch","custody_resource_mismatch","custody_owner_mismatch",
    "custody_release_state_mismatch","custody_projection_state_mismatch",
    "custody_host_kind_mismatch","custody_host_id_mismatch","custody_transferred_or_remote",
    "custody_non_native_scope","custody_non_local_host","custody_handle_mismatch",
    "custody_worktree_mismatch","custody_incarnation_invalid",
    "custody_incarnation_mismatch_or_legacy","custody_terminal_not_exact",
    "custody_release_state_invalid","custody_ownership_state_invalid","custody_terminal_observation_invalid",
})

FLEET_FINDINGS = frozenset({
    "fleet_custody_inventory_invalid", "fleet_resource_custody_conflict",
    "fleet_terminal_custody_conflict", "fleet_worktree_custody_conflict",
})
FINDINGS = FINDINGS | FLEET_FINDINGS

MINTED = re.compile(r"^.+:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def _row(value):
    return value if isinstance(value, dict) else {}


def _identity(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and value == value.strip() and not any(ord(c) < 32 for c in value)


def compare(fleet, direct, dispatch):
    """Compare the public durable resource, owner, host and exact PTY incarnation.

    Absent legacy fields remain unobserved. Explicit contradictions hold the
    enclosing request. Raw handles, IDs and output never leave this function.
    Public terminal summaries have no provider-owned root PID.
    """
    fleet, direct = _row(fleet), _row(direct)
    dp, dw = _row(direct.get("dispatch")), _row(direct.get("worker"))
    fp, sp = _row(fleet.get("projection")), _row(direct.get("projection"))
    fr, sr = _row(fp.get("resource")), _row(sp.get("resource"))
    fh, sh = _row(fp.get("host")), _row(sp.get("host"))
    tr, terminal = _row(direct.get("terminalResource")), _row(direct.get("terminal"))
    observation = _row(direct.get("observation"))
    findings = []

    def same(label, *values):
        observed = [v for v in values if v is not None]
        if any(not _identity(v) for v in observed) or any(v != observed[0] for v in observed[1:]):
            if label not in findings:
                findings.append(label)
        return len(observed) == len(values) and bool(observed) and label not in findings

    dispatch_complete = same("custody_dispatch_mismatch", dispatch, fleet.get("dispatchId"), dp.get("id"),
         dw.get("dispatchId"), fp.get("dispatchId"), sp.get("dispatchId"))
    scope_complete = True
    for key in ("runId", "taskId"):
        complete = same("custody_" + key + "_mismatch", fleet.get(key), fp.get(key), dp.get(key), sp.get(key))
        scope_complete = scope_complete and complete
        same("custody_" + key + "_mismatch", fleet.get(key), dp.get(key), dw.get(key), direct.get(key))
    same("custody_task_alias_mismatch", dp.get("taskId"), dp.get("task_id"))
    resource = same("custody_resource_mismatch", fr.get("id"), sr.get("id"), tr.get("id"))
    owner = same("custody_owner_mismatch", dispatch, fr.get("ownerDispatchId"),
                 sr.get("ownerDispatchId"), tr.get("ownerDispatchId"))
    same("custody_release_state_mismatch", fr.get("releaseState"), sr.get("releaseState"),
         tr.get("releaseState"))
    same("custody_projection_state_mismatch", fr.get("state"), sr.get("state"))
    if any(v is not None and v not in RELEASE_STATES for v in
           (fr.get("releaseState"),sr.get("releaseState"),tr.get("releaseState"))):
        findings.append("custody_release_state_invalid")
    if any(v is not None and v not in OWNERSHIP_STATES+("absent",) for v in
           (fr.get("state"),sr.get("state"),tr.get("ownershipState"))):
        findings.append("custody_ownership_state_invalid")
    same("custody_host_kind_mismatch", fh.get("kind"), sh.get("kind"))
    same("custody_host_id_mismatch", fh.get("id"), sh.get("id"))
    if any(r.get("handedOnTo") or r.get("coordinatedFrom") or r.get("server") is not None
           for r in (fleet, direct, dp, dw)):
        findings.append("custody_transferred_or_remote")
    scope = dp.get("hostScope")
    local = (scope == {"kind": "local", "hostId": "local"}
             and fh.get("kind") == sh.get("kind") == "local"
             and fh.get("id") == sh.get("id") == "local"
             and terminal.get("executionHostId") == "local")
    if scope is not None and scope != {"kind": "local", "hostId": "local"}:
        findings.append("custody_non_native_scope")
    if any(v not in (None, "local") for v in
           (fh.get("kind"), sh.get("kind"), fh.get("id"), sh.get("id"), terminal.get("executionHostId"))):
        findings.append("custody_non_local_host")
    handles = same("custody_handle_mismatch", dp.get("assigneeHandle"), dw.get("agentTerminalHandle"),
                   tr.get("terminalHandle"), terminal.get("handle"))
    worktree = same("custody_worktree_mismatch", dw.get("worktreeId"), tr.get("worktreeId"), terminal.get("worktreeId"))
    incarnation = dp.get("processIncarnation")
    pty, generation = terminal.get("ptyId"), terminal.get("incarnationId")
    exact = (_identity(incarnation) and MINTED.fullmatch(incarnation) is not None
             and _identity(pty) and _identity(generation) and incarnation == pty + ":" + generation)
    if incarnation is not None and not _identity(incarnation):
        findings.append("custody_incarnation_invalid")
    if incarnation is not None and pty is not None and generation is not None and not exact:
        findings.append("custody_incarnation_mismatch_or_legacy")
    if "exactWorker" in observation and type(observation["exactWorker"]) is not bool:
        findings.append("custody_terminal_observation_invalid")
    if observation.get("exactWorker") is False and terminal:
        findings.append("custody_terminal_not_exact")
    owned = (fr.get("state") == sr.get("state") == tr.get("ownershipState") == "owned"
             and fr.get("releaseState") == sr.get("releaseState") == tr.get("releaseState") == "not_requested")
    matched = (dispatch_complete and scope_complete and worktree and resource and owner and local and handles and exact and owned
               and observation.get("exactWorker") is True)
    return {"status": "contradictory" if findings else "public_pty_matched" if matched else "incomplete",
            "findings": findings, "provider_root_verified": False,
            "os_identity_verified": False, "exit_confirmed": False,
            "dispatch_allowed": False, "claim_mutation_allowed": False}


def fleet_conflicts(rows, selected):
    """Check exclusive current custody across a complete, already read fleet.

    Historical released/transferred rows do not establish simultaneous
    ownership. Unknown/malformed competing ownership is held, not treated
    as free. Only fixed diagnostic codes leave this function.
    """
    if not isinstance(rows, list) or not isinstance(selected, dict):
        return ["fleet_custody_inventory_invalid"]
    target = _row(selected.get("projection"))
    target_resource = _row(target.get("resource"))
    selected_id = selected.get("dispatchId")
    fields = ("id", "ownerDispatchId")
    claims = []
    for row in rows:
        if not isinstance(row, dict):
            return ["fleet_custody_inventory_invalid"]
        if row.get("dispatchId") == selected_id:
            continue
        p = _row(row.get("projection"))
        resource = _row(p.get("resource"))
        if resource.get("state") in ("released", "transferred", "absent"):
            continue
        shared = (
            any(_identity(target_resource.get(k)) and target_resource[k] == resource.get(k)
                for k in fields),
            _identity(selected.get("agentTerminalHandle")) and
                selected["agentTerminalHandle"] == row.get("agentTerminalHandle"),
            _identity(_row(selected.get("resource")).get("worktreeId")) and
                _row(selected.get("resource"))["worktreeId"] == _row(row.get("resource")).get("worktreeId"),
        )
        if shared[0]:
            claims.append("fleet_resource_custody_conflict")
        if shared[1]:
            claims.append("fleet_terminal_custody_conflict")
        if shared[2]:
            claims.append("fleet_worktree_custody_conflict")
    return sorted(set(claims))


def compare_fleet(rows, selected, direct, dispatch):
    """A conflict in another fleet row survives as contradictory custody."""
    report = compare(selected, direct, dispatch)
    report["findings"] = list(dict.fromkeys(report["findings"] + fleet_conflicts(rows, selected)))
    if report["findings"]:
        report["status"] = "contradictory"
    return report


def private_identity(fleet, direct, dispatch):
    """Digest the durable exact native custody, excluding mutable lifecycle.

    Only used in-process by private observers. Not an authentication token.
    A terminal may disappear after exit; durable ownership must still match.
    """
    report = compare(fleet, direct, dispatch)
    if report["findings"]:
        return None
    dp, dw = _row(direct.get("dispatch")), _row(direct.get("worker"))
    tr = _row(direct.get("terminalResource"))
    fp, sp = _row(fleet.get("projection")), _row(direct.get("projection"))
    fr, sr = _row(fp.get("resource")), _row(sp.get("resource"))
    fh, sh = _row(fp.get("host")), _row(sp.get("host"))
    groups = [
        (dispatch, fleet.get("dispatchId"), dp.get("id"), dw.get("dispatchId"),
         fp.get("dispatchId"), sp.get("dispatchId")),
        (dp.get("taskId"), fleet.get("taskId"), fp.get("taskId"), sp.get("taskId")),
        (dp.get("runId"), fleet.get("runId"), fp.get("runId"), sp.get("runId")),
        (tr.get("id"), fr.get("id"), sr.get("id")),
        (dispatch, tr.get("ownerDispatchId"), fr.get("ownerDispatchId"), sr.get("ownerDispatchId")),
        (dp.get("assigneeHandle"), dw.get("agentTerminalHandle"), tr.get("terminalHandle")),
        (dw.get("worktreeId"), tr.get("worktreeId")),
    ]
    if any(not all(_identity(v) and v == group[0] for v in group) for group in groups):
        return None
    inc = dp.get("processIncarnation")
    if (not _identity(inc) or not MINTED.fullmatch(inc)
            or dp.get("hostScope") != {"kind":"local","hostId":"local"}
            or fh != {"kind":"local","id":"local"} or sh != fh
            or fr.get("state") != sr.get("state") or fr.get("state") not in ("owned","released")
            or tr.get("ownershipState") != fr.get("state")
            or tr.get("releaseState") not in RELEASE_STATES
            or tr["releaseState"] != fr.get("releaseState") or tr["releaseState"] != sr.get("releaseState")):
        return None
    raw = json.dumps([group[0] for group in groups] + [inc],
                     ensure_ascii=False, separators=(",",":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def valid_report(value):
    """Validate the redacted diagnostic at independent observation boundaries."""
    return (isinstance(value, dict)
            and set(value) == {"status","findings","provider_root_verified","os_identity_verified",
                               "exit_confirmed","dispatch_allowed","claim_mutation_allowed"}
            and value.get("status") in ("public_pty_matched","incomplete","contradictory")
            and isinstance(value.get("findings"), list)
            and all(isinstance(v,str) and v in FINDINGS for v in value["findings"])
            and len(set(value["findings"]))==len(value["findings"])
            and bool(value["findings"]) == (value["status"] == "contradictory")
            and all(value[k] is False for k in ("provider_root_verified","os_identity_verified",
                                                "exit_confirmed","dispatch_allowed","claim_mutation_allowed")))
