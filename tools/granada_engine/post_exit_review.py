"""Close the evidence gap between native exit observation and candidate review.

This is an operator-invoked development review. It never launches or releases
a worker, publishes a claim, executes candidate code, or grants production
admission. A native exited projection is not independent OS exit proof.
"""
from __future__ import annotations

import hashlib
import json
import socket
from datetime import datetime, timezone
from pathlib import Path

from . import (candidate_review as git, workspace_preparation as workspace,
               orca_task_binding as binding, orca_request_receipt as native,
               orca_request_watch as watch, orca_campaign_watch as campaign,
               master_bridge as bridge, lab_preflight)
from .store import EngineLock
from . import strict_json
from .supervisor import LAB, SupervisorError


def _journal(path, contract, claim, selector):
    if not path.is_file() or path.is_symlink():
        raise SupervisorError("existing private bound journal required")
    doc=watch._read(path,campaign._slot_identity(contract,claim,selector))
    last=doc["history"][-1] if doc["history"] else {}
    if (doc["quarantined"] or not doc["exit_seen"]
            or not doc["dispatch_digest"] or last.get("status")!="exit_review_required"
            or last.get("binding") is not True
            or last.get("liveness")!="exit_reported_not_authorized"):
        raise SupervisorError("exact native exit-review checkpoint required")
    return doc


def _stamp(value):
    if not isinstance(value,str):
        raise SupervisorError("historical claim or handoff time missing")
    dt=datetime.fromisoformat(value.replace("Z","+00:00"))
    if dt.tzinfo is None:
        raise SupervisorError("historical claim or handoff time invalid")
    return dt


def _published(authority, contract, claim, candidate_sha):
    """Verify a later published completed handoff, not a worker exit proof."""
    with authority.transaction():
        snapshot=lab_preflight._authority_snapshot_locked(authority)
        authority.git("merge-base","--is-ancestor",claim["claim_commit"],snapshot["sha"])
        original=bridge.validate_claims(strict_json.loads(authority.git("show",
                    claim["claim_commit"]+":"+bridge.CLAIMS))).get(contract.task_id,{})
        if any(original.get(k)!=claim[k] for k in
               ("task_id","repository","owner","branch","granada_contract")):
            raise SupervisorError("historical reviewed claim differs")
        if original.get("role")!="app-maintainer" or original.get("source")!="automation":
            raise SupervisorError("historical claim role or source mismatch")
        active=bridge.validate_claims(snapshot["claims"])
        if contract.task_id in active or any(
                c["repository"].casefold()==contract.repository.casefold() for c in active.values()):
            raise SupervisorError("repository remains reserved")
        history=snapshot["handoffs"].get("history")
        handoff=snapshot["handoffs"]["latest"].get(contract.task_id)
        if not isinstance(history,list) or not isinstance(handoff,dict):
            raise SupervisorError("published handoff history missing")
        ident=handoff.get("handoff_id")
        if (not isinstance(ident,str) or not ident
                or [r for r in history if isinstance(r,dict) and r.get("handoff_id")==ident]!=[handoff]
                or any(handoff.get(k)!=claim[v] for k,v in
                       (("task_id","task_id"),("repository","repository"),("from_owner","owner"),("branch","branch")))
                or handoff.get("from_role")!=original["role"]
                or handoff.get("status")!="completed" or handoff.get("evidence_status")!="verified"
                or handoff.get("blockers") or handoff.get("remaining_work")
                or not isinstance(handoff.get("commits"),list) or candidate_sha not in handoff["commits"]
                or not isinstance(handoff.get("validations"),list) or not handoff["validations"]
                or any(not isinstance(v,str) or not v.strip() for v in handoff["validations"])
                or not _stamp(original.get("claimed_at"))<=_stamp(handoff.get("created_at"))<=_stamp(snapshot["observed_at"])):
            raise SupervisorError("independent completed handoff does not match candidate")
        # A previously published handoff at the claim revision cannot settle
        # a new transaction even if owner/branch happen to be reused.
        old=strict_json.loads(authority.git("show",claim["claim_commit"]+":"+bridge.HANDOFFS))
        if any(isinstance(r,dict) and r.get("handoff_id")==ident for r in old.get("history",[])):
            raise SupervisorError("handoff predates reviewed claim")
        # The matching handoff alone cannot settle a missing claim. Require
        # its unique archived closure, with original identity and scope intact.
        archived=[r for r in snapshot["claims"]["history"] if isinstance(r,dict)
                  and r.get("handoff_id")==ident]
        if len(archived)!=1:
            raise SupervisorError("unique archived claim closure required")
        closed=archived[0]
        if (any(closed.get(k)!=v for k,v in original.items() if k!="heartbeat_at")
                or closed.get("status")!="completed"
                or not _stamp(original.get("heartbeat_at"))<=_stamp(closed.get("heartbeat_at"))<=_stamp(closed.get("closed_at"))
                or _stamp(closed.get("closed_at"))!=_stamp(handoff.get("created_at"))):
            raise SupervisorError("archived claim closure does not match handoff")
        if lab_preflight._remote_head(authority)!=snapshot["sha"]:
            raise SupervisorError("master moved during handoff review")
        return snapshot["sha"],hashlib.sha256(ident.encode("utf-8")).hexdigest()


def _candidate(root, common, dest, contract, claim, sha):
    branch="refs/heads/"+claim["branch"]
    if (workspace._root(dest)!=dest or workspace._common(dest)!=common
            or git._text(dest,"symbolic-ref","HEAD")!=branch
            or git._text(dest,"rev-parse","HEAD")!=sha
            or git._git(dest,"status","--porcelain","-z","--ignored","--untracked-files=all")):
        raise SupervisorError("reserved candidate worktree changed or contains local files")
    matches=[r for r in workspace._worktrees(root) if r["path"]==dest]
    if matches!=[{"path":dest,"branch":branch,"head":sha}]:
        raise SupervisorError("candidate worktree not uniquely registered")
    return git.review(dest,contract,branch=claim["branch"],candidate_sha=sha)


def review(authority, contract, claim, selector, journal, source, destination,
           candidate_sha, *, published=False, hostname=None, observer=None):
    binding._validate(contract,claim)
    selector=native.validate_selector(selector)
    host=(hostname or socket.gethostname()).casefold()
    if host!=LAB:
        raise SupervisorError("post-exit review must run on lab")
    if not isinstance(candidate_sha,str) or not git.SHA.fullmatch(candidate_sha):
        raise SupervisorError("full candidate commit SHA required")
    root=workspace._root(source)
    dest=workspace._root(destination)
    common=workspace._common(root)
    if dest==root or dest.is_relative_to(root) or root.is_relative_to(dest):
        raise SupervisorError("isolated candidate worktree required")
    if workspace._common(dest)!=common:
        raise SupervisorError("candidate not linked to reviewed source")
    path=Path(journal)
    if not path.is_absolute() or path.is_symlink():
        raise SupervisorError("absolute private journal required")
    path=path.resolve(strict=True)
    forbidden=[common,Path(authority.root).resolve(),*[r["path"] for r in workspace._worktrees(root)]]
    if any(path.is_relative_to(p) for p in forbidden):
        raise SupervisorError("journal must remain outside all worktrees")
    observer=observer or native.observe

    def authority_proof():
        if published:
            return _published(authority,contract,claim,candidate_sha)
        return binding._authority_check(authority,contract,claim),None

    with EngineLock(path.with_name(path.name+".owner")), EngineLock(common/"granada-prepare.owner"):
        initial=_journal(path,contract,claim,selector)
        before=authority_proof()
        first=_candidate(root,common,dest,contract,claim,candidate_sha)
        # Native timestamps are emitted at whole-second resolution. The
        # report must belong to this read window, not a cached projection.
        opening=datetime.now(timezone.utc).replace(microsecond=0)
        report,dispatch=observer(selector,hostname=host,_private=True,
                                 expected_spec=binding.task_spec(contract,claim))
        closing=datetime.now(timezone.utc)
        if (not isinstance(report,dict) or type(report.get("schema")) is not int or report["schema"]!=1
                or report.get("mode")!="development_request_correlation"
                or report.get("source_contract")!=native.orca.SOURCE_COMMIT
                or report.get("status")!="correlated_observation" or report.get("findings")!=[]
                or report.get("observations")!=["status","request","fleet","worker","native_task","request_end","status_end"]
                or not max(opening,_stamp(initial["history"][-1]["at"]))<=_stamp(report.get("observed_at"))<=closing
                or report.get("authenticity_verified") is not False
                or report.get("claim_mutation_allowed") is not False
                or report.get("production_hold") is not True
                or report.get("request_state")!="completed"
                or report.get("request_binding_observed") is not True
                or report.get("native_task_spec_observed") is not True
                or report.get("direct_liveness")!="exit_reported_not_authorized"
                or report.get("fleet_liveness")!="exit_reported_not_authorized"
                or report.get("dispatch_allowed") is not False
                or report.get("retry_allowed") is not False
                or report.get("exit_confirmed") is not False
                or not isinstance(dispatch,str) or not native.orca.DISPATCH_ID.fullmatch(dispatch)
                or watch.digest(initial["salt"],dispatch)!=initial["dispatch_digest"]):
            raise SupervisorError("fresh completed native exit projection does not match journal")
        second=_candidate(root,common,dest,contract,claim,candidate_sha)
        after=authority_proof()
        if before!=after or first!=second or _journal(path,contract,claim,selector)!=initial:
            raise SupervisorError("candidate or authority changed during review")
    return {"schema":1,"mode":"development_native_candidate_review",
            "status":"published_handoff_correlated" if published else "candidate_ready_for_independent_qa",
            "master_sha":before[0],"base_sha":contract.base_sha,
            "candidate_sha":candidate_sha,"contract_sha256":contract.digest,
            "file_count":len(contract.changes),"source_bytes":first["source_bytes"],
            "syntax_verified":True,"native_exit_projection_correlated":True,
            "published_handoff_observed":published,"handoff_digest":before[1],
            "functional_qa_verified":False,"authenticity_verified":False,
            "exit_confirmed":False,"dispatch_allowed":False,"retry_allowed":False,
            "claim_mutation_allowed":False,"release_allowed":False,
            "production_hold":True}
