"""Reservation-free private package handoff for human-reviewed development.

Read live Git and authority; prepare a private, non-executable review envelope
for an existing isolated worktree. Never create a branch/worktree, run Orca,
execute candidate code, make a claim, or grant dispatch or publication.
"""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
import os
import re
from pathlib import Path

from . import campaign_preflight as campaign, source_contract, supervisor_authority
from . import workspace_preparation as workspace, candidate_review as git
from . import store, strict_json, development_ref
from .recovery_profile import _private_directory
from .supervisor import SupervisorError

MAX_ENVELOPE = 32000
KIND = "granada-private-package-review"


def _binding(contract, branch):
    if not isinstance(contract,source_contract.PackageContract):
        raise SupervisorError("reviewed schema-2 package required")
    value = {"authority_mode":supervisor_authority.MODE,
             "repository":contract.repository,"contract_sha256":contract.digest,
             "base_sha":contract.base_sha,"branch":branch,"expected_head":contract.base_sha}
    if not supervisor_authority.valid_binding(value):
        raise SupervisorError("invalid reviewed package identity")
    return value


def _authority(authority, root, contract, binding, *, published_head=None):
    opts={}
    if published_head is not None:
        opts["branch_check"]=lambda root,contract,binding: campaign.check_branch(
            root,contract,binding,published_head=published_head)
    report = campaign.plan(authority, [(root,contract,binding)],**opts)
    rows = report.get("tasks")
    if (report.get("authority_mode")!="reservation_free"
            or report.get("master_bookends_match") is not True
            or not isinstance(report.get("master_sha"),str)
            or not source_contract.SHA.fullmatch(report["master_sha"])
            or not isinstance(rows,list) or len(rows)!=1):
        raise SupervisorError("reservation-free authority review unavailable")
    row = rows[0]
    if (row.get("task_id")!=contract.task_id or row.get("repository")!=contract.repository
            or row.get("contract_sha256")!=contract.digest or row.get("base_sha")!=contract.base_sha
            or row.get("branch")!=binding["branch"] or row.get("expected_head")!=binding["expected_head"]
            or row.get("status")!="source_reviewed" or row.get("source_proof")!=contract.source_proof()
            or row.get("git_conflict_state")!="unknown"):
        raise SupervisorError("package source/authority not independently reviewed")
    return report["master_sha"]


def _completed_authority(authority,root,contract,binding,*,published_head,original_master):
    """Observe an independently recorded closure instead of reopening intake.

    Require historical eligibility, append-only handoff history, and a later
    exact completed handoff. No claim lookup, closure write or QA approval.
    The app main still has to be at the reviewed base (pre-merge review).
    """
    from . import lab_preflight as preflight, master_bridge as bridge, development_plan, product_policy
    from .supervisor_intent import stamp
    if (not isinstance(original_master,str) or not source_contract.SHA.fullmatch(original_master)
            or not isinstance(published_head,str) or not source_contract.SHA.fullmatch(published_head)
            or published_head==contract.base_sha):
        raise SupervisorError("exact original authority and published candidate required")
    with authority.transaction():
        snap=preflight._authority_snapshot_locked(authority,development=True)
        sha=snap["sha"]
        if (not isinstance(sha,str) or not source_contract.SHA.fullmatch(sha)
                or sha==original_master or snap.get("fresh_fetch") is not True):
            raise SupervisorError("later fresh master handoff required")
        authority.git("merge-base","--is-ancestor",original_master,sha)
        prior={key:preflight._read_doc(authority,original_master,file) for key,file in
               (("queue",bridge.QUEUE),("claims",bridge.CLAIMS),("registry",bridge.APPS),("handoffs",bridge.HANDOFFS))}
        for view in (prior,snap):
            if (view["claims"].get("reservation_mode")!="disabled"
                    or product_policy.blocked_reason(contract.repository,view["registry"])):
                raise SupervisorError("reservation-free product authority unavailable")
        try:
            original=development_plan.project(prior["queue"],prior["claims"],prior["registry"],prior["handoffs"])
            current=bridge.index_items(snap["queue"]).get(contract.task_id)
            latest=development_plan.index_handoffs(snap["handoffs"])
        except bridge.BridgeError as exc:
            raise SupervisorError("invalid completed authority inventory") from exc
        row=next((r for r in original["tasks"] if r["id"]==contract.task_id),None)
        if (row is None or row["repository"]!=contract.repository or not row["human_candidate"]
                or row["existing_evidence_review"]):
            raise SupervisorError("original authority did not admit reviewed package")
        # The master rebuild removes completed tasks from its active queue.
        # The original task plus the append-only exact latest handoff remains
        # the identity. A current conflicting queue row is still a hold.
        if current is not None and current.get("repository")!=contract.repository:
            raise SupervisorError("current queue reuses the reviewed task identity")
        old_history=prior["handoffs"]["history"]
        history=snap["handoffs"]["history"]
        handoff=latest.get(contract.task_id)
        if (not isinstance(handoff,dict) or len(history)<=len(old_history)
                or history[:len(old_history)]!=old_history
                or handoff not in history[len(old_history):]
                or handoff.get("repository")!=contract.repository
                or handoff.get("branch")!=binding["branch"]
                or handoff.get("from_role")!="app-maintainer"
                or not isinstance(handoff.get("from_owner"),str) or not handoff["from_owner"].strip()
                or handoff.get("status")!="completed" or handoff.get("evidence_status")!="verified"
                or handoff.get("blockers")!=[] or handoff.get("remaining_work")!=[]
                or not isinstance(handoff.get("outcome"),str) or not handoff["outcome"].strip()
                or not isinstance(handoff.get("areas_changed"),list)
                or any(not isinstance(v,str) or not v.strip() for v in handoff["areas_changed"])
                or not isinstance(handoff.get("commits"),list) or handoff["commits"]!=[published_head]
                or not isinstance(handoff.get("validations"),list) or not handoff["validations"]
                or any(not isinstance(v,str) or not v.strip() for v in handoff["validations"])
                or stamp(handoff.get("created_at"))>stamp(snap["observed_at"])):
            raise SupervisorError("exact new completed handoff not retained")
        if campaign.check_branch(root,contract,binding,published_head=published_head)!=contract.source_proof():
            raise SupervisorError("published candidate source changed during handoff review")
        if preflight._remote_head(authority)!=sha:
            raise SupervisorError("master moved during completed handoff review")
        digest=hashlib.sha256(json.dumps(handoff,sort_keys=True,separators=(",",":"),
                                         ensure_ascii=False,allow_nan=False).encode("utf-8")).hexdigest()
        return sha,digest


def _context(source, destination):
    root = workspace._root(source)
    dest = workspace._root(destination)
    common = workspace._common(root)
    if (dest==root or dest.is_relative_to(root) or root.is_relative_to(dest)
            or workspace._common(dest)!=common):
        raise SupervisorError("existing isolated linked worktree required")
    return root,dest,common


def _private(path, authority, root, common):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise SupervisorError("absolute private envelope path required")
    for member in (path,*path.parents):
        if member.is_symlink() or getattr(member,"is_junction",lambda:False)():
            raise SupervisorError("private envelope path contains an alias")
    if any(os.path.lexists(parent/".git") for parent in path.parents):
        raise SupervisorError("private envelope must be outside Git checkouts")
    resolved = path.resolve()
    forbidden = [common,Path(authority.root).resolve(),*[row["path"] for row in workspace._worktrees(root)]]
    if any(resolved.is_relative_to(parent) for parent in forbidden):
        raise SupervisorError("private envelope overlaps Git storage")
    _private_directory(resolved.parent)
    return resolved


def _clean(root,dest,common,contract,binding):
    workspace._check_prepared(root,common,dest,"refs/heads/"+binding["branch"],contract)
    if git._git(dest,"status","--porcelain","-z","--ignored","--untracked-files=all"):
        raise SupervisorError("worktree contains unreviewed local files")


def _envelope(contract,binding,master_sha):
    return {"schema":1,"kind":KIND,"master_sha":master_sha,
            "contract":{"schema":2,**asdict(contract)},
            "binding":binding,"dispatch_allowed":False,
            "production_hold":True,"actual_concurrent_writes_verified":False}


def _encoded(doc):
    raw = (json.dumps(doc,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)+"\n").encode("utf-8")
    if len(raw)>MAX_ENVELOPE:
        raise SupervisorError("private package envelope exceeds bound")
    strict_json.loads(raw.decode("utf-8"))
    return raw


def _read(path,expected_digest):
    if not isinstance(expected_digest,str) or not re.fullmatch(r"[0-9a-f]{64}",expected_digest):
        raise SupervisorError("independently retained envelope digest required")
    raw = store.read_existing_bytes(path,MAX_ENVELOPE)
    if hashlib.sha256(raw).hexdigest()!=expected_digest:
        raise SupervisorError("private envelope digest differs from reviewed handoff")
    doc = strict_json.loads(raw.decode("utf-8"))
    if (not isinstance(doc,dict) or set(doc)!={"schema","kind","master_sha","contract","binding",
            "dispatch_allowed","production_hold","actual_concurrent_writes_verified"}
            or type(doc["schema"]) is not int or doc["schema"]!=1 or doc["kind"]!=KIND
            or doc["dispatch_allowed"] is not False or doc["production_hold"] is not True
            or doc["actual_concurrent_writes_verified"] is not False
            or not isinstance(doc["master_sha"],str) or not source_contract.SHA.fullmatch(doc["master_sha"])
            or not isinstance(doc["binding"],dict)):
        raise SupervisorError("invalid private package envelope")
    contract = source_contract.decode(doc["contract"])
    binding = _binding(contract,doc["binding"].get("branch"))
    if doc["binding"]!=binding or _encoded(_envelope(contract,binding,doc["master_sha"]))!=raw:
        raise SupervisorError("private package envelope scope or bytes mismatch")
    return doc,contract,binding,raw


def _report(doc,raw,status,**details):
    return {"schema":1,"mode":"reservation_free_package_review","status":status,
            "task_id":doc["contract"]["task_id"],"repository":doc["binding"]["repository"],
            "contract_sha256":doc["binding"]["contract_sha256"],"base_sha":doc["binding"]["base_sha"],
            "branch":doc["binding"]["branch"],"master_sha":doc["master_sha"],
            "envelope_sha256":hashlib.sha256(raw).hexdigest(),**details,
            "actual_concurrent_writes_verified":False,"functional_qa_verified":False,
            "worker_exit_verified":False,"write_authorization":False,"dispatch_allowed":False,
            "claim_mutation_allowed":False,"merge_allowed":False,"release_allowed":False,
            "production_hold":True}


def prepare(authority,contract,branch,source,destination,output):
    """Seal one reviewed package at its clean already-existing worktree.

    No persistent reservation. Every bookend re-reads the master/source/ref
    and exact local base. Ambiguous publication leaves the envelope for review.
    """
    binding = _binding(contract,branch)
    root,dest,common = _context(source,destination)
    target = _private(output,authority,root,common)
    master_sha = _authority(authority,root,contract,binding)
    _clean(root,dest,common,contract,binding)
    doc = _envelope(contract,binding,master_sha)
    raw = _encoded(doc)

    def recheck():
        if (_private(output,authority,root,common)!=target
                or _context(source,destination)!=(root,dest,common)
                or _authority(authority,root,contract,binding)!=master_sha):
            raise SupervisorError("authority or worktree changed; preserve evidence")
        _clean(root,dest,common,contract,binding)

    store.publish_new_bytes(target,raw,prefix=".granada-package-",before_link=recheck)
    recheck()
    if store.read_existing_bytes(target,MAX_ENVELOPE)!=raw:
        raise SupervisorError("published envelope changed; preserve evidence")
    return _report(doc,raw,"private_package_prepared",worktree_clean=True)


def verify(authority,source,destination,envelope,*,expected_digest):
    """Re-evaluate an existing envelope before any human-reviewed edits."""
    root,dest,common = _context(source,destination)
    path = _private(envelope,authority,root,common)
    doc,contract,binding,raw = _read(path,expected_digest)
    first = _authority(authority,root,contract,binding)
    _clean(root,dest,common,contract,binding)
    if (first!=doc["master_sha"] or _authority(authority,root,contract,binding)!=first
            or _context(source,destination)!=(root,dest,common)
            or _private(envelope,authority,root,common)!=path):
        raise SupervisorError("package authority changed; new independent review required")
    _clean(root,dest,common,contract,binding)
    if store.read_existing_bytes(path,MAX_ENVELOPE)!=raw:
        raise SupervisorError("private envelope changed during review")
    return _report(doc,raw,"private_package_verified",worktree_clean=True)


def review_candidate(authority,source,destination,envelope,*,expected_digest,candidate_sha,published=False,completed_handoff=False):
    """Join one retained private package to an independently reviewed Git result.

    An existing local candidate must be an exact direct child, with reviewed
    changes only, a clean linked worktree, and the remote branch still at the
    recorded base. Syntax is verified but candidate code is never executed.
    The current master may have advanced since preparation; its fresh task
    eligibility must still hold and remain stable throughout this review.
    """
    root,dest,common = _context(source,destination)
    path = _private(envelope,authority,root,common)
    doc,contract,binding,raw = _read(path,expected_digest)
    if (not isinstance(candidate_sha,str) or not source_contract.SHA.fullmatch(candidate_sha)
            or candidate_sha==contract.base_sha):
        raise SupervisorError("exact changed candidate SHA required")
    if type(published) is not bool or type(completed_handoff) is not bool or (completed_handoff and not published):
        raise SupervisorError("explicit published candidate review mode required")
    branch = binding["branch"]
    def authority_check():
        if completed_handoff:
            return _completed_authority(authority,root,contract,binding,published_head=candidate_sha,
                                        original_master=doc["master_sha"])
        return _authority(authority,root,contract,binding,published_head=candidate_sha if published else None),None
    master_sha,handoff_digest = authority_check()

    def check_candidate():
        if _context(source,destination)!=(root,dest,common):
            raise SupervisorError("candidate worktree identity changed")
        workspace._check_at_revision(root,common,dest,"refs/heads/"+branch,candidate_sha)
        if git._git(dest,"status","--porcelain","-z","--ignored","--untracked-files=all"):
            raise SupervisorError("candidate worktree contains unreviewed local files")
        scope = development_ref.compare(dest,contract.repository,branch,binding["expected_head"],
                 candidate_sha,expected_paths=[change.path for change in contract.changes],remote_at_candidate=published)
        if (scope.get("status")!=("observed_published_successor" if published else "observed_exact_successor") or scope.get("scope_matches") is not True
                or scope.get("observations_match") is not True
                or scope.get("changed_path_count")!=len(contract.changes)
                or scope.get("commit_count")!=1
                or not isinstance(scope.get("committed_scope_sha256"),str)
                or not re.fullmatch(r"[0-9a-f]{64}",scope["committed_scope_sha256"])):
            raise SupervisorError("candidate remote/source scope not verified")
        reviewed = git.review(dest,contract,branch=branch,candidate_sha=candidate_sha)
        if (reviewed.get("status")!="syntax_verified" or reviewed.get("contract_sha256")!=contract.digest
                or reviewed.get("candidate_sha")!=candidate_sha):
            raise SupervisorError("candidate exact source review unavailable")
        return scope["committed_scope_sha256"],reviewed

    first = check_candidate()
    if authority_check()!=(master_sha,handoff_digest):
        raise SupervisorError("master changed during candidate review")
    second = check_candidate()
    if (first!=second or _private(envelope,authority,root,common)!=path
            or store.read_existing_bytes(path,MAX_ENVELOPE)!=raw
            or authority_check()!=(master_sha,handoff_digest)):
        raise SupervisorError("candidate or envelope changed during review")
    # This is Git/syntax evidence, not functional QA or a worker exit receipt.
    return _report(doc,raw,"published_candidate_scope_and_syntax_observed" if published else "candidate_scope_and_syntax_observed",
                   reviewed_master_sha=master_sha,candidate_sha=candidate_sha,
                   scope_sha256=first[0],file_count=len(contract.changes),
                   source_bytes=first[1]["source_bytes"],worktree_clean=True,
                   syntax_verified=True,remote_branch_at_base_observed=not published,
                   remote_branch_at_candidate_observed=published,
                   completed_handoff_observed=completed_handoff,handoff_sha256=handoff_digest)


def native_spec(doc, raw):
    """Exact, inert native task description derived from the retained envelope.

    No command, submission, or authorization. The digest ties the full
    private package (including original authority revision) to the text.
    """
    if _encoded(doc)!=raw:
        raise SupervisorError("native spec envelope mismatch")
    body = ("Granada reviewed package v2; development hold. "
            "This description is not execution or publication authority.\n"
            "envelope_sha256="+hashlib.sha256(raw).hexdigest()+"\n"
            +raw.decode("utf-8").rstrip("\n"))
    if len(body.encode("utf-8"))>16000:
        raise SupervisorError("native package spec exceeds bound")
    return body


def prepare_native_spec(authority,source,destination,envelope,output,*,expected_digest):
    """Create a private exact text for comparison with an existing Orca task."""
    root,dest,common = _context(source,destination)
    path = _private(envelope,authority,root,common)
    target = _private(output,authority,root,common)
    if target==path:
        raise SupervisorError("separate private native spec required")
    doc,contract,binding,raw = _read(path,expected_digest)
    spec = native_spec(doc,raw).encode("utf-8")

    def recheck():
        if (_private(output,authority,root,common)!=target
                or _private(envelope,authority,root,common)!=path):
            raise SupervisorError("private package/spec location changed")
        verify(authority,source,destination,envelope,expected_digest=expected_digest)

    recheck()
    store.publish_new_bytes(target,spec,prefix=".granada-native-spec-",before_link=recheck)
    recheck()
    if store.read_existing_bytes(target,16000)!=spec:
        raise SupervisorError("native spec changed; preserve file")
    return _report(doc,raw,"private_native_spec_prepared",
                   native_spec_sha256=hashlib.sha256(spec).hexdigest(),
                   native_spec_bytes=len(spec))
