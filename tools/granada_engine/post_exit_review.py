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
from contextlib import nullcontext
from pathlib import Path

from . import (candidate_review as git, workspace_preparation as workspace,
               orca_task_binding as binding, orca_request_receipt as native,
               orca_request_watch as watch, orca_campaign_watch as campaign,
               master_bridge as bridge, lab_preflight, process_cohort as cohort,
               cluster_review, cohort_recovery, cohort_bundle)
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
        prior={"claims":lab_preflight._read_doc(authority,claim["claim_commit"],bridge.CLAIMS),
               "handoffs":lab_preflight._read_doc(authority,claim["claim_commit"],bridge.HANDOFFS)}
        original=bridge.validate_claims(prior["claims"]).get(contract.task_id,{})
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
        # Apply the same paired, append-only archive contract as cluster
        # recovery; no alternate weaker native settlement path.
        try:
            cluster_review.paired_claim_archive(original,contract.task_id,prior,snapshot,ident,"completed")
        except bridge.BridgeError as exc:
            # The public supervisor review boundary has a stable held-input
            # exception contract. Do not reinterpret failed authority proof.
            raise SupervisorError("paired published authority closure requires review") from exc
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
           candidate_sha, *, published=False, hostname=None, observer=None,
           process_selector=None, process_journal=None, process_reader=None,
           process_reference=None, process_reference_sha256=None):
    binding._validate(contract,claim)
    selector=native.validate_selector(selector)
    if (process_selector is None)!=(process_journal is None):
        raise SupervisorError("both process cohort inputs required")
    if ((process_reference is None)!=(process_reference_sha256 is None)
            or process_reference is not None and process_journal is None):
        raise SupervisorError("paired process reference requires cohort inputs")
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

    process_report=None
    reference_path=None
    if process_reference is not None:
        reference_path=cohort_bundle._path(process_reference)
        cohort_bundle._separate(cohort._private_path(process_journal,journal=True),reference_path)
        if any(reference_path.resolve().is_relative_to(p) for p in forbidden):
            raise SupervisorError("process reference must remain outside worktrees")
    process_guard=cohort.review_guard(process_journal) if process_journal is not None else nullcontext()
    with EngineLock(path.with_name(path.name+".owner")), EngineLock(common/"granada-prepare.owner"), process_guard:
        initial=_journal(path,contract,claim,selector)
        process_doc=cohort.read(process_journal,process_selector) if process_journal is not None else None
        process_snapshot=cohort_recovery.snapshot(process_journal,process_selector) if process_doc is not None else None
        reference=None
        if process_snapshot is not None and (process_snapshot[1][0].get(cohort.NAME)!=process_doc
                or process_snapshot[1][0].get(cohort.WITNESS)!=process_doc):
            raise SupervisorError("process cohort changed before candidate review")
        if reference_path is not None:
            reference=cohort_bundle._read(reference_path,process_reference_sha256,process_selector)
            if cohort_bundle.compare_records(process_snapshot[1],reference[1][1])!="reference_history_retained":
                raise SupervisorError("independent process reference not retained")
        before=authority_proof()
        first=_candidate(root,common,dest,contract,claim,candidate_sha)
        # Native timestamps are emitted at whole-second resolution. The
        # report must belong to this read window, not a cached projection.
        opening=datetime.now(timezone.utc).replace(microsecond=0)
        report,dispatch=observer(selector,hostname=host,_private=True,
                                 expected_spec=binding.task_spec(contract,claim))
        closing=datetime.now(timezone.utc)
        if (not native.fresh_bound_projection(report,max(opening,_stamp(initial["history"][-1]["at"])),closing)
                or report.get("request_state")!="completed"
                or report.get("direct_liveness")!="exit_reported_not_authorized"
                or not isinstance(dispatch,str) or not native.orca.DISPATCH_ID.fullmatch(dispatch)
                or watch.digest(initial["salt"],dispatch)!=initial["dispatch_digest"]):
            raise SupervisorError("fresh completed native exit projection does not match journal")
        custody_anchor=initial.get("custody_digest")
        fresh_identity=report.get("_custody_identity")
        if custody_anchor is not None and (not watch._hash(fresh_identity)
                or not native.orca_custody.valid_report(report.get("custody"))
                or watch.digest(initial["salt"],fresh_identity)!=custody_anchor):
            raise SupervisorError("fresh native custody differs from durable watch anchor")
        if process_doc is not None:
            process_report=cohort.inspect_current(process_selector,process_doc,selector["runtime_id"],
                                                  dispatch,reader=process_reader)
        second=_candidate(root,common,dest,contract,claim,candidate_sha)
        after=authority_proof()
        if process_doc is not None:
            if (cohort.inspect_current(process_selector,process_doc,selector["runtime_id"],dispatch,
                                       reader=process_reader)!=process_report
                    or cohort.read(process_journal,process_selector)!=process_doc
                    or cohort_recovery.snapshot(process_journal,process_selector)!=process_snapshot):
                raise SupervisorError("process cohort changed during candidate review")
        if reference_path is not None and cohort_bundle._read(reference_path,process_reference_sha256,
                                                               process_selector)!=reference:
            raise SupervisorError("independent process reference changed during review")
        if before!=after or first!=second or _journal(path,contract,claim,selector)!=initial:
            raise SupervisorError("candidate or authority changed during review")
    return {"schema":1,"mode":"development_native_candidate_review",
            "status":"published_handoff_correlated" if published else "candidate_ready_for_independent_qa",
            "master_sha":before[0],"base_sha":contract.base_sha,
            "candidate_sha":candidate_sha,"contract_sha256":contract.digest,
            "file_count":len(contract.changes),"source_bytes":first["source_bytes"],
            "syntax_verified":True,"native_exit_projection_correlated":True,
            "published_handoff_observed":published,"handoff_digest":before[1],
            "public_custody_anchor_matched":custody_anchor is not None,
            "provider_root_verified":False,"os_identity_verified":False,
            "process_cohort_reviewed":process_report is not None,
            "independent_process_reference_checked":reference_path is not None,
            "process_cohort":process_report,"complete_process_tree_verified":False,
            "functional_qa_verified":False,"authenticity_verified":False,
            "exit_confirmed":False,"dispatch_allowed":False,"retry_allowed":False,
            "claim_mutation_allowed":False,"release_allowed":False,
            "production_hold":True}
