"""Source-pinned public Orca custody correlation, never OS ownership proof."""
from __future__ import annotations

import re
import hashlib
import os
import stat
from pathlib import Path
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
    "fleet_incarnation_custody_conflict",
})
FINDINGS = FINDINGS | FLEET_FINDINGS

MINTED = re.compile(r"^.+:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def _row(value):
    return value if isinstance(value, dict) else {}


def _identity(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and value == value.strip() and not any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value)


def _identity_conflict(*values):
    observed = [value for value in values if value is not None]
    return (any(not _identity(value) for value in observed)
            or any(value != observed[0] for value in observed[1:]))


def terminal_incarnation(terminal):
    """Pinned native PTY + minted incarnation identity; never an OS PID."""
    terminal = _row(terminal)
    pty, generation = terminal.get("ptyId"), terminal.get("incarnationId")
    if not _identity(pty) or not _identity(generation):
        return None
    candidate = pty + ":" + generation
    return candidate if _identity(candidate) and MINTED.fullmatch(candidate) else None


def fleet_resource(row):
    """Read Orca v1.4.286's split worker-list resource representation.

    The fleet projection intentionally emits only ownership state for a
    materialized resource. The row's resource object carries the durable
    id, owner, release state and handles. Legacy full projections remain
    readable. Never resolve contradictions by choosing one representation.
    """
    row = _row(row)
    projection = _row(row.get("projection"))
    projected = _row(projection.get("resource"))
    durable = _row(row.get("resource"))
    combined = dict(projected)
    findings = []
    if "resource" in projection and not isinstance(projection["resource"], dict):
        findings.append("custody_resource_mismatch")
    for field, source, label in (
            ("id", "id", "custody_resource_mismatch"),
            ("ownerDispatchId", "ownerDispatchId", "custody_owner_mismatch"),
            ("terminalHandle", "terminalHandle", "custody_handle_mismatch"),
            ("worktreeId", "worktreeId", "custody_worktree_mismatch"),
            ("releaseState", "releaseState", "custody_release_state_mismatch"),
            ("state", "ownershipState", "custody_projection_state_mismatch")):
        first, second = projected.get(field), durable.get(source)
        if first is not None and second is not None and first != second:
            findings.append(label)
        # Validate each representation independently, not just equality.
        # A single malformed value is evidence even when its peer is absent.
        for value in (first, second):
            if value is None:
                continue
            if field in ("id", "ownerDispatchId", "terminalHandle", "worktreeId") and not _identity(value):
                findings.append(label)
            elif field == "releaseState" and value not in RELEASE_STATES:
                findings.append("custody_release_state_invalid")
            elif field == "state" and value not in OWNERSHIP_STATES + ("absent",):
                findings.append("custody_ownership_state_invalid")
        if field != "state" and first is None and second is not None:
            combined[field] = second
    # A missing projected state is not materialized proof, even if the
    # durable row exists. An explicitly absent projection cannot carry
    # a materialized identity without requiring review.
    if projected.get("state") == "absent" and (durable or any(
            projected.get(k) is not None for k in ("id", "ownerDispatchId", "terminalHandle", "worktreeId", "releaseState"))):
        findings.append("custody_projection_state_mismatch")
    if row.get("resource") is not None and not isinstance(row["resource"], dict):
        findings.append("custody_resource_mismatch")
    for label, values in (
            ("custody_owner_mismatch", (row.get("dispatchId"), projected.get("ownerDispatchId"), durable.get("ownerDispatchId"))),
            ("custody_handle_mismatch", (row.get("agentTerminalHandle"), projected.get("terminalHandle"), durable.get("terminalHandle"))),
            ("custody_worktree_mismatch", (row.get("worktreeId"), _row(projection.get("workspace")).get("id"),
                                           projected.get("worktreeId"), durable.get("worktreeId"))),
            ("custody_incarnation_mismatch_or_legacy", (row.get("processIncarnation"), projection.get("processIncarnation")))):
        if _identity_conflict(*values):
            findings.append(label)
    return combined, list(dict.fromkeys(findings))


def _report(findings, matched=False):
    findings = list(dict.fromkeys(findings))
    return {"status": "contradictory" if findings else "public_pty_matched" if matched else "incomplete",
            "findings": findings, "provider_root_verified": False,
            "os_identity_verified": False, "exit_confirmed": False,
            "dispatch_allowed": False, "claim_mutation_allowed": False}


def prequery_report(row):
    """Preserve explicit split-custody contradictions without a native query.

    Missing evidence alone does not create a durable identity conflict.
    """
    _, findings = fleet_resource(row)
    return _report(findings) if findings else None


def compare(fleet, direct, dispatch):
    """Compare the public durable resource, owner, host and exact PTY incarnation.

    Absent legacy fields remain unobserved. Explicit contradictions hold the
    enclosing request. Raw handles, IDs and output never leave this function.
    Public terminal summaries have no provider-owned root PID.
    """
    fleet, direct = _row(fleet), _row(direct)
    dp, dw = _row(direct.get("dispatch")), _row(direct.get("worker"))
    fp, sp = _row(fleet.get("projection")), _row(direct.get("projection"))
    fr, findings = fleet_resource(fleet)
    sr = _row(sp.get("resource"))
    durable = _row(fleet.get("resource"))
    fh, sh = _row(fp.get("host")), _row(sp.get("host"))
    tr, terminal = _row(direct.get("terminalResource")), _row(direct.get("terminal"))
    observation = _row(direct.get("observation"))

    def same(label, *values):
        observed = [v for v in values if v is not None]
        if _identity_conflict(*observed):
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
    same("custody_projection_state_mismatch", fr.get("state"), sr.get("state"),
         tr.get("ownershipState"), durable.get("ownershipState"))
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
    # Optional fleet fields are not required for legacy observations, but
    # must never contradict the direct worker/terminal identity when present.
    same("custody_handle_mismatch", fleet.get("agentTerminalHandle"),
         dp.get("assigneeHandle"), dw.get("agentTerminalHandle"), tr.get("terminalHandle"),
         durable.get("terminalHandle"), fr.get("terminalHandle"), sr.get("terminalHandle"))
    same("custody_worktree_mismatch", fleet.get("worktreeId"), durable.get("worktreeId"),
         fr.get("worktreeId"), sr.get("worktreeId"),
         _row(fp.get("workspace")).get("id"), _row(sp.get("workspace")).get("id"),
         dw.get("worktreeId"), tr.get("worktreeId"))
    incarnation = dp.get("processIncarnation")
    same("custody_incarnation_mismatch_or_legacy", incarnation,
         fleet.get("processIncarnation"), fp.get("processIncarnation"),
         dw.get("processIncarnation"), sp.get("processIncarnation"))
    pty, generation = terminal.get("ptyId"), terminal.get("incarnationId")
    terminal_key = terminal_incarnation(terminal)
    exact = terminal_key is not None and incarnation == terminal_key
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
    return _report(findings, matched)


def _identities(row, direct=None):
    """Compare only source-projected identifiers, never publish their values."""
    projection = _row(row.get("projection"))
    resource = _row(projection.get("resource"))
    durable = _row(row.get("resource"))
    direct = _row(direct)
    dp, dw = _row(direct.get("dispatch")), _row(direct.get("worker"))
    tr, terminal = _row(direct.get("terminalResource")), _row(direct.get("terminal"))
    def observed(*values):
        return {v for v in values if _identity(v)}
    return (
        observed(resource.get("id"), durable.get("id"), tr.get("id")),
        observed(resource.get("ownerDispatchId"), durable.get("ownerDispatchId"), tr.get("ownerDispatchId")),
        observed(row.get("agentTerminalHandle"), durable.get("terminalHandle"), resource.get("terminalHandle"),
                 dp.get("assigneeHandle"), dw.get("agentTerminalHandle"), tr.get("terminalHandle"), terminal.get("handle"),
                 _row(_row(direct.get("projection")).get("resource")).get("terminalHandle")),
        observed(row.get("worktreeId"), durable.get("worktreeId"), resource.get("worktreeId"),
                 _row(projection.get("workspace")).get("id"), dw.get("worktreeId"), tr.get("worktreeId"), terminal.get("worktreeId"),
                 _row(_row(direct.get("projection")).get("workspace")).get("id"),
                 _row(_row(direct.get("projection")).get("resource")).get("worktreeId")),
        observed(row.get("processIncarnation"), projection.get("processIncarnation"),
                 dp.get("processIncarnation"), dw.get("processIncarnation"),
                 _row(direct.get("projection")).get("processIncarnation")),
    )


def fleet_conflicts(rows, selected, direct=None):
    """Check exclusive current custody across a complete, already read fleet.

    Directly observed handles/worktrees fill missing fleet fields, but do
    not authenticate OS ownership. A supposedly retired row still reporting
    live is not proof of free capacity. Fixed codes only leave this function.
    """
    if not isinstance(rows, list) or not isinstance(selected, dict):
        return ["fleet_custody_inventory_invalid"]
    selected_id = selected.get("dispatchId")
    if (not _identity(selected_id) or any(not isinstance(row, dict) or not _identity(row.get("dispatchId"))
                                         for row in rows)):
        return ["fleet_custody_inventory_invalid"]
    ids = [row["dispatchId"] for row in rows]
    if len(set(ids)) != len(ids) or ids.count(selected_id) != 1 or rows[ids.index(selected_id)] != selected:
        return ["fleet_custody_inventory_invalid"]
    target = _identities(selected, direct)
    claims = []
    for row in rows:
        if row["dispatchId"] == selected_id:
            continue
        p = _row(row.get("projection"))
        resource, split_findings = fleet_resource(row)
        # Unknown or omitted liveness cannot retire custody. A historical
        # collision may be ignored only when the same native projection
        # explicitly reports local exit AND resource release; transferred
        # ownership or an absent row is not proof of free capacity.
        host = _row(p.get("host"))
        retired = (not split_findings and resource.get("state") == "released"
                   and resource.get("releaseState") == "released"
                   and _row(p.get("liveness")).get("verdict") == "exited"
                   and host.get("kind") == host.get("id") == "local"
                   and p.get("dispatchId") == row["dispatchId"]
                   and resource.get("ownerDispatchId") == row["dispatchId"]
                   and row.get("server") is None and not row.get("coordinatedFrom")
                   and not row.get("handedOnTo"))
        if retired:
            continue
        other = _identities(row)
        if target[0] & other[0] or target[1] & other[1]:
            claims.append("fleet_resource_custody_conflict")
        if target[2] & other[2]:
            claims.append("fleet_terminal_custody_conflict")
        if target[3] & other[3]:
            claims.append("fleet_worktree_custody_conflict")
        if target[4] & other[4]:
            claims.append("fleet_incarnation_custody_conflict")
    return sorted(set(claims))


def compare_fleet(rows, selected, direct, dispatch):
    """A conflict in another fleet row survives as contradictory custody."""
    report = compare(selected, direct, dispatch)
    report["findings"] = list(dict.fromkeys(report["findings"] + fleet_conflicts(rows, selected, direct)))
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
    fr, _ = fleet_resource(fleet)
    sr = _row(sp.get("resource"))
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


def worktree_path_matches(direct, expected):
    """Compare the pinned Orca repoId::path and exact terminal path to local Git.

    This is structural path correlation, not cwd, process or repo ownership.
    Folder-workspace instance suffixes, UNC/device paths and aliases are
    deliberately not accepted as native isolated Git checkout identity.
    """
    if not isinstance(direct,dict):
        return False
    worker = _row(direct.get("worker"))
    resource = _row(direct.get("terminalResource"))
    ident = worker.get("worktreeId")
    if (not _identity(ident) or ident!=resource.get("worktreeId")
            or "::" not in ident):
        return False
    repo_id,raw = ident.split("::",1)
    if not _identity(repo_id) or "::" in raw:
        return False
    def matches(value):
        if not _identity(value) or "\\" in value and os.name!="nt":
            return False
        if value.startswith(("//","\\\\")) or any(ord(ch)<32 for ch in value):
            return False
        # Reject traversal before pathlib can normalize away ".".
        parts=value.replace("\\","/").split("/")
        if any(part in (".","..") or part.endswith((" ",".")) for part in parts):
            return False
        try:
            path=Path(value)
            target=Path(expected)
            if not path.is_absolute() or not target.is_absolute():
                return False
            if os.name=="nt" and (len(path.drive)!=2 or path.drive[1]!=":"
                    or any(":" in part for part in path.parts[1:])):
                return False
            if os.path.normcase(str(path))!=os.path.normcase(str(target)):
                return False
            for member in (path,*path.parents,target,*target.parents):
                info=member.lstat()
                if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
                        or getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0x400)):
                    return False
            return path.samefile(target)
        except (OSError,ValueError,TypeError):
            return False
    if not matches(raw):
        return False
    terminal=direct.get("terminal")
    if terminal is None:
        # Orca can lose a terminal after exit. The durable exact worktree ID
        # still names its historical checkout, but no current terminal path.
        return _row(_row(direct.get("projection")).get("liveness")).get("verdict")=="exited"
    return (isinstance(terminal,dict) and terminal.get("worktreeId")==ident
            and matches(terminal.get("worktreePath")))
