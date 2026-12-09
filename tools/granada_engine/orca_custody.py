"""Source-pinned public Orca custody correlation, never OS ownership proof."""
from __future__ import annotations

import re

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
            findings.append(label)
        return len(observed) == len(values) and bool(observed) and label not in findings

    same("custody_dispatch_mismatch", dispatch, fleet.get("dispatchId"), dp.get("id"),
         dw.get("dispatchId"), fp.get("dispatchId"), sp.get("dispatchId"))
    for key in ("runId", "taskId"):
        same("custody_" + key + "_mismatch", fleet.get(key), fp.get(key), dp.get(key),
             dw.get(key), sp.get(key), direct.get(key))
    same("custody_task_alias_mismatch", dp.get("taskId"), dp.get("task_id"))
    resource = same("custody_resource_mismatch", fr.get("id"), sr.get("id"), tr.get("id"))
    owner = same("custody_owner_mismatch", dispatch, fr.get("ownerDispatchId"),
                 sr.get("ownerDispatchId"), tr.get("ownerDispatchId"))
    same("custody_release_state_mismatch", fr.get("releaseState"), sr.get("releaseState"),
         tr.get("releaseState"))
    same("custody_projection_state_mismatch", fr.get("state"), sr.get("state"))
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
    same("custody_worktree_mismatch", dw.get("worktreeId"), tr.get("worktreeId"), terminal.get("worktreeId"))
    incarnation = dp.get("processIncarnation")
    pty, generation = terminal.get("ptyId"), terminal.get("incarnationId")
    exact = (_identity(incarnation) and MINTED.fullmatch(incarnation) is not None
             and _identity(pty) and _identity(generation) and incarnation == pty + ":" + generation)
    if incarnation is not None and not _identity(incarnation):
        findings.append("custody_incarnation_invalid")
    if incarnation is not None and pty is not None and generation is not None and not exact:
        findings.append("custody_incarnation_mismatch_or_legacy")
    if observation.get("exactWorker") is False and terminal:
        findings.append("custody_terminal_not_exact")
    owned = (fr.get("state") == sr.get("state") == tr.get("ownershipState") == "owned"
             and fr.get("releaseState") == sr.get("releaseState") == tr.get("releaseState") == "not_requested")
    matched = (resource and owner and local and handles and exact and owned
               and observation.get("exactWorker") is True)
    return {"status": "contradictory" if findings else "public_pty_matched" if matched else "incomplete",
            "findings": findings, "provider_root_verified": False,
            "os_identity_verified": False, "exit_confirmed": False,
            "dispatch_allowed": False, "claim_mutation_allowed": False}
