"""Reservation-free observation of an existing Orca request, not a launcher.

Use the retained reviewed package and the existing durable watch journal.
Public native custody is not proof of Windows process/Job ownership or exit.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
from datetime import datetime, timezone
from contextlib import nullcontext
from . import process_cohort as cohort, cohort_recovery, cohort_bundle, owned_job_review
from pathlib import Path

from . import reviewed_package as package, orca_request_receipt as native
from . import orca_request_watch as journal, orca_custody, store, package_result_evidence as evidence
from .orca_bound_watch import _hold
from .supervisor import LAB, SupervisorError


def _host(hostname):
    host=(hostname or socket.gethostname()).casefold()
    if host!=LAB:
        raise SupervisorError("package request observation must run on lab")
    return host


class Context:
    """Private immutable identity for each observation and later review."""
    def __init__(self,authority,source,destination,envelope,expected_digest,selector,watch_path):
        self.authority=authority
        self.source,self.destination,self.envelope=source,destination,envelope
        self.expected_digest=expected_digest
        self.selector=native.validate_selector(selector)
        self.root,self.dest,self.common=package._context(source,destination)
        self.path=package._private(envelope,authority,self.root,self.common)
        self.watch_path=package._private(watch_path,authority,self.root,self.common)
        if self.watch_path==self.path or self.watch_path.name!= "request-watch.json":
            raise SupervisorError("separate recoverable request-watch.json required")
        self.envelope_custody=store.retain_state(self.path,package.MAX_ENVELOPE)
        self.doc,self.contract,self.binding,self.raw=package._read(self.path,expected_digest)
        if self.envelope_custody[0]!=self.raw:
            raise SupervisorError("package envelope changed during context capture")
        self.check_envelope()
        self.spec=package.native_spec(self.doc,self.raw)
        # Local workspace identity is private, not evidence of Orca's actual
        # native worktree path. The journal stores only a keyed selector hash.
        locations=[os.path.normcase(str(p)) for p in (self.root,self.dest,self.common)]
        payload=[expected_digest,hashlib.sha256(self.spec.encode("utf-8")).hexdigest(),locations]
        self.fingerprint=hashlib.sha256(json.dumps(payload,separators=(",",":"),ensure_ascii=False).encode("utf-8")).hexdigest()

    def check_envelope(self):
        try:
            store.verify_retained_state(self.path,package.MAX_ENVELOPE,self.envelope_custody)
        except (OSError,ValueError) as exc:
            raise SupervisorError("package envelope identity changed") from exc

    def check(self,*,published_head=None,completed_handoff=False):
        self.check_envelope()
        if (package._context(self.source,self.destination)!=(self.root,self.dest,self.common)
                or package._private(self.envelope,self.authority,self.root,self.common)!=self.path
                or package._private(self.watch_path,self.authority,self.root,self.common)!=self.watch_path
                or store.read_existing_bytes(self.path,package.MAX_ENVELOPE)!=self.raw):
            raise SupervisorError("package or private observation context changed")
        # Do not require a clean base while an existing worker is being
        # observed. Never treat Git identity as native worktree attribution.
        rows=package.workspace._worktrees(self.root)
        if len([r for r in rows if r["path"]==self.dest
                and r.get("branch")=="refs/heads/"+self.binding["branch"]
                and (published_head is None or r.get("head")==published_head)])!=1:
            raise SupervisorError("reviewed local worktree branch changed")
        if completed_handoff:
            return package._completed_authority(self.authority,self.root,self.contract,self.binding,
                   published_head=published_head,original_master=self.doc["master_sha"])[0]
        return package._authority(self.authority,self.root,self.contract,self.binding,published_head=published_head)

    def observe(self,host,observer,*,published_head=None,not_before=None,completed_handoff=False):
        before=self.check(published_head=published_head,completed_handoff=completed_handoff)
        opening=datetime.now(timezone.utc).replace(microsecond=0)
        report,dispatch=observer(self.selector,hostname=host,_private=True,expected_spec=self.spec,
                                 expected_worktree=self.dest)
        closing=datetime.now(timezone.utc)
        if self.check(published_head=published_head,completed_handoff=completed_handoff)!=before or not isinstance(report,dict):
            raise SupervisorError("authority changed during request observation")
        lower=max(opening,not_before) if not_before else opening
        if native.transient_transport_only(report,lower,closing):
            if dispatch is not None:
                raise SupervisorError("uncertain transport returned dispatch identity")
            report,dispatch=native.uncertain_sample()
            return report,dispatch,before
        if report.get("request_binding_observed") is True or report.get("request_state") in ("completed","pending_accepted"):
            if not native.fresh_bound_projection(report,lower,closing):
                raise SupervisorError("exact native package projection unavailable")
            if (not isinstance(dispatch,str) or not native.orca.DISPATCH_ID.fullmatch(dispatch)
                    or not orca_custody.valid_report(report.get("custody"))
                    or report.get("native_worktree_path_correlated") is not True
                    or not journal._hash(report.get("_custody_identity"))):
                raise SupervisorError("native custody identity unavailable")
        return report,dispatch,before


def watch(authority,source,destination,envelope,*,expected_digest,selector,watch_path,
          ticks=6,interval=30,hostname=None,observer=None,sleep=None):
    host=_host(hostname)
    ctx=Context(authority,source,destination,envelope,expected_digest,selector,watch_path)
    observer=observer or native.observe

    def observe(_selected):
        try:
            report,dispatch,_=ctx.observe(host,observer)
            return report,dispatch
        except (OSError,ValueError,TypeError,RuntimeError,RecursionError,subprocess.SubprocessError):
            return _hold()

    result=journal.watch(ctx.selector,ctx.watch_path,ticks=ticks,interval=interval,
                         hostname=host,observer=observe,sleep=sleep,binding_context=ctx.fingerprint)
    return {**result,"mode":"reservation_free_package_watch",
            "contract_sha256":ctx.contract.digest,"envelope_sha256":expected_digest,
            "authenticity_verified":False,"native_worktree_attribution_verified":False,
            "contract_authority_required_each_tick":True}


def review_result(authority,source,destination,envelope,*,expected_digest,selector,watch_path,
                  candidate_sha,hostname=None,observer=None,process_selector=None,
                  process_journal=None,process_reference=None,process_reference_sha256=None,
                  process_reader=None,qa_options=None,qa_runner=None,completed_handoff=False,result_output=None,
                  job_review=None,job_review_sha256=None):
    """Combine historical exit-report anchor, fresh observations and Git result.

    No lock/lease clearance, journal mutation, acceptance, or worker replay.
    This remains a diagnostic; an OS-owned root/Job and functional QA are
    independent missing evidence. Never feed this as a verified fixture.
    """
    host=_host(hostname)
    ctx=Context(authority,source,destination,envelope,expected_digest,selector,watch_path)
    inputs=(process_selector,process_journal,process_reference,process_reference_sha256)
    if any(v is not None for v in inputs) and not all(v is not None for v in inputs):
        raise SupervisorError("complete independently retained process reference inputs required")
    if (job_review is None)!=(job_review_sha256 is None) or (job_review is not None and not all(v is not None for v in inputs)):
        raise SupervisorError("complete owned Job attachment and process reference required")
    if type(completed_handoff) is not bool or (completed_handoff and qa_options is None):
        raise SupervisorError("completed handoff review requires published QA policy")
    if qa_options is not None:
        from . import published_qa
        if (not isinstance(qa_options,dict)
                or not {"run_id","workflow","workflow_blob"}.issubset(qa_options)
                or not set(qa_options).issubset({"run_id","workflow","workflow_blob","jobs","steps","job_steps"})):
            raise SupervisorError("explicit published QA policy required")
        policy=published_qa.review_policy(**qa_options)
        # Normalize to a detached policy so no mutable caller-owned mapping
        # can alter the test obligations between the native bookends.
        qa_options={key:qa_options[key] for key in ("run_id","workflow","workflow_blob")}
        qa_options["job_steps"]={job:sorted(steps) for job,steps in policy.items()}
        if not isinstance(candidate_sha,str) or not package.source_contract.SHA.fullmatch(candidate_sha):
            raise SupervisorError("exact published candidate required")
    observer=observer or native.observe
    if process_journal is not None:
        process_selector=cohort.validate_selector(process_selector)
        process_journal=cohort._private_path(process_journal,journal=True)
        process_reference=cohort_bundle._path(process_reference)
        for value in (process_journal,process_reference):
            package._private(value,authority,ctx.root,ctx.common)
        cohort_bundle._separate(process_journal,process_reference)
    if job_review is not None:
        job_review=owned_job_review._path(job_review)
        for value in (job_review,owned_job_review._seal_path(job_review)):
            package._private(value,authority,ctx.root,ctx.common)
            cohort_bundle._separate(process_journal,value)
    target=None
    if result_output is not None:
        target=evidence._path(package._private(result_output,authority,ctx.root,ctx.common))
        # Keep new results in the watch writer domain so one existing
        # recovery source captures both exact records under the same guard.
        if target.parent!=ctx.watch_path.parent:
            raise SupervisorError("new result must share the private watch directory")
        if os.path.lexists(target):
            raise FileExistsError("result already retained; recover it instead")
    guard=cohort.review_guard(process_journal) if process_journal is not None else nullcontext()
    from .runtime_journals import require_writable
    require_writable(ctx.watch_path)
    with store.EngineLock(ctx.watch_path.with_name(ctx.watch_path.name+".owner")),guard:
        return _review_result(ctx,candidate_sha,host,observer,process_selector,process_journal,
                              process_reference,process_reference_sha256,process_reader,qa_options,qa_runner,completed_handoff,target,
                              job_review,job_review_sha256)


def _review_result(ctx,candidate_sha,host,observer,process_selector,process_journal,
                   process_reference,process_reference_sha256,process_reader,qa_options,qa_runner,completed_handoff,target,
                   job_review,job_review_sha256):
    identity={"selector":ctx.selector,"binding":ctx.fingerprint}
    doc,watch_custody=journal._read(ctx.watch_path,identity,with_custody=True)
    raw=watch_custody[0]
    result_custody=journal._retained_result_preimage(ctx.watch_path,raw)
    if (raw is None or not doc["exit_seen"] or doc["quarantined"]
            or not doc["completed_seen"] or not journal._hash(doc.get("custody_digest"))):
        raise SupervisorError("durable bound exit review anchor required")
    if target is not None:
        # The vault reads exact bytes, not legacy flags inferred by _read.
        # Refuse an unarchivable publication before any native polling.
        evidence.validate_terminal_watch(raw)
    process_doc=process_snapshot=reference=job_snapshot=None
    process_custody=reference_custody=None
    if process_journal is not None:
        process_snapshot,process_custody=cohort_recovery.snapshot(process_journal,process_selector,with_custody=True)
        process_doc=process_snapshot[1][0].get(cohort.NAME)
        reference,reference_custody=cohort_bundle._read(process_reference,process_reference_sha256,process_selector,with_custody=True)
        docs=process_snapshot[1][0]
        if (process_doc is None or docs.get(cohort.WITNESS)!=process_doc
                or cohort_bundle.compare_records(process_snapshot[1],reference[1][1])!="reference_history_retained"):
            raise SupervisorError("independent process reference not retained")
    if job_review is not None:
        # An attachment covers the exact cohort membership/reference, not a
        # later appended history whose additional members were not checked.
        if process_snapshot!=reference[1]:
            raise SupervisorError("owned Job attachment requires exact current cohort reference")
        job_snapshot=owned_job_review.review_snapshot(job_review,job_review_sha256,
                                                      process_reference,process_reference_sha256)
        job_doc=owned_job_review._validate(
            owned_job_review.strict_json.loads(job_snapshot[0].decode("utf-8")),reference,process_reference_sha256)
        if job_snapshot[2]!=reference or job_doc["schema"]!=2:
            raise SupervisorError("owned Job attachment lacks exact cohort coverage")

    def check_inputs():
        ctx.check_envelope()
        journal._require_watch_custody(ctx.watch_path,watch_custody,"during package review")
        journal._require_result_custody(ctx.watch_path,raw,result_custody,boundary="during package review")
        if process_custody is not None:
            cohort_recovery.require_custody(process_journal,process_custody)
            cohort_bundle.require_custody(process_reference,reference_custody)

    def check_job():
        if job_snapshot is not None and owned_job_review.review_snapshot(job_review,job_review_sha256,
                 process_reference,process_reference_sha256)!=job_snapshot:
            raise SupervisorError("owned Job attachment changed during package review")

    published_head=candidate_sha if qa_options is not None else None
    last_at=journal._timestamp(doc["history"][-1]["at"])
    def bookend():
        check_inputs()
        report,dispatch,sha=ctx.observe(host,observer,published_head=published_head,not_before=last_at,
                                       completed_handoff=completed_handoff)
        if (report.get("request_state")!="completed"
                or report.get("direct_liveness")!="exit_reported_not_authorized"
                or not report.get("request_binding_observed")
                or journal.digest(doc["salt"],dispatch)!=doc["dispatch_digest"]
                or journal.digest(doc["salt"],report["_custody_identity"])!=doc["custody_digest"]
                or store.read_existing_bytes(ctx.watch_path,journal.MAX_JOURNAL)!=raw):
            raise SupervisorError("fresh native exit observation differs from retained watch")
        process_report=None
        if process_doc is not None:
            process_report=cohort.inspect_current(process_selector,process_doc,ctx.selector["runtime_id"],
                                                  dispatch,reader=process_reader)
            if (cohort_recovery.snapshot(process_journal,process_selector)!=process_snapshot
                    or cohort_bundle._read(process_reference,process_reference_sha256,process_selector)!=reference):
                raise SupervisorError("process cohort or independent reference changed")
        check_job()
        check_inputs()
        if store.read_existing_bytes(ctx.watch_path,journal.MAX_JOURNAL)!=raw:
            raise SupervisorError("native watch history changed during process review")
        return sha,process_report

    before,process_report=bookend()
    if qa_options is None:
        candidate=package.review_candidate(ctx.authority,ctx.source,ctx.destination,ctx.envelope,
                     expected_digest=ctx.expected_digest,candidate_sha=candidate_sha)
    else:
        from . import published_qa
        candidate=published_qa.review(ctx.authority,ctx.source,ctx.destination,ctx.envelope,
                     expected_digest=ctx.expected_digest,candidate_sha=candidate_sha,
                     runner=qa_runner,completed_handoff=completed_handoff,**qa_options)
    if candidate["reviewed_master_sha"]!=before or bookend()!=(before,process_report):
        raise SupervisorError("authority or process evidence changed across result review")
    # One evidence commitment binds all the exact correlated observations,
    # not just the independent CI report. It is not a signature or receipt
    # authorizing supervisor settlement.
    commitment={"envelope":ctx.expected_digest,"candidate":candidate_sha,
                "scope":candidate["scope_sha256"],"master":before,
                "watch":hashlib.sha256(raw).hexdigest(),
                "process_inventory":cohort_recovery.digest(process_snapshot[0]) if process_snapshot else None,
                "process_reference":process_reference_sha256,
                "qa":candidate.get("qa_evidence_sha256"),"handoff":candidate.get("handoff_sha256")}
    if job_snapshot is not None:
        commitment.update(owned_job_review=job_review_sha256,
                          owned_job_marker=hashlib.sha256(job_snapshot[1]).hexdigest())
    evidence_sha=evidence.commitment_digest(commitment)
    retained=None
    if target is not None:
        evidence.validate_bytes(evidence._encoded(evidence._document(commitment)),raw)
        def recheck():
            # The canonical result is absent until our own publication.
            ctx.check_envelope()
            journal._require_watch_custody(ctx.watch_path,watch_custody,"during result retention")
            if process_custody is not None:
                cohort_recovery.require_custody(process_journal,process_custody)
                cohort_bundle.require_custody(process_reference,reference_custody)
            if (package._private(target,ctx.authority,ctx.root,ctx.common)!=target
                    or store.read_existing_bytes(ctx.watch_path,journal.MAX_JOURNAL)!=raw
                    or ctx.check(published_head=published_head,completed_handoff=completed_handoff)!=before):
                raise SupervisorError("result context changed during retention")
            package.workspace._check_at_revision(ctx.root,ctx.common,ctx.dest,
                      "refs/heads/"+ctx.binding["branch"],candidate_sha)
            if package.git._git(ctx.dest,"status","--porcelain","-z","--ignored","--untracked-files=all"):
                raise SupervisorError("candidate worktree changed during result retention")
            if process_snapshot is not None and (
                    cohort_recovery.snapshot(process_journal,process_selector)!=process_snapshot
                    or cohort_bundle._read(process_reference,process_reference_sha256,process_selector)!=reference):
                raise SupervisorError("process evidence changed during result retention")
            check_job()
        check_inputs()
        retained=evidence.retain(target,commitment,recheck=recheck)
    else:
        check_inputs()
    return {**candidate,"result_file_sha256":retained,"historical_result_retained":retained is not None,"mode":"reservation_free_package_result_review",
            "result_evidence_sha256":evidence_sha,"evidence_authenticity_verified":False,
            "status":("native_exit_report_candidate_and_workflow_correlated" if qa_options is not None
                      else "native_exit_report_and_candidate_correlated"),
            "watch_sha256":hashlib.sha256(raw).hexdigest(),
            "native_exit_report_observed":True,"public_custody_continuity_observed":True,
            "native_worktree_path_correlated":True,
            "authenticity_verified":False,"native_worktree_attribution_verified":False,
            "provider_root_verified":False,"os_identity_verified":False,
            "process_cohort_reviewed":process_report is not None,
            "independent_process_reference_checked":reference is not None,
            "historical_owned_job_attachment_checked":job_snapshot is not None,
            "owned_job_exact_cohort_coverage_committed":job_snapshot is not None,
            "process_cohort":process_report,"complete_process_tree_verified":False,
            "exit_confirmed":False,"retry_allowed":False}


def inspect(authority,source,destination,envelope,*,expected_digest,selector,watch_path,
            result_file=None,expected_result_digest=None):
    """Read the exact private context and journal, even from a reserve host.

    No native request, live authority fetch, journal creation or state change.
    The local Git identity is only a context for matching the historical
    journal; it does not imply current ownership or execution readiness.
    """
    from . import coordination_status
    ctx=Context(authority,source,destination,envelope,expected_digest,selector,watch_path)
    identity={"selector":ctx.selector,"binding":ctx.fingerprint}
    doc,watch_custody=journal._read(ctx.watch_path,identity,with_custody=True)
    raw=watch_custody[0]
    report=coordination_status.request_watch(doc if raw is not None else None)
    historical={}
    if (result_file is None)!=(expected_result_digest is None):
        raise SupervisorError("result file and independently retained digest required together")
    if result_file is not None:
        if (raw is None or not doc["exit_seen"] or doc["quarantined"] or not doc["completed_seen"]
                or not journal._hash(doc.get("custody_digest"))):
            raise SupervisorError("retained terminal watch anchor required for result recovery")
        path=package._private(result_file,authority,ctx.root,ctx.common)
        historical=evidence.recover(path,expected_result_digest,envelope_digest=expected_digest,
                            watch_raw=raw,base_sha=ctx.contract.base_sha)
        if package._private(result_file,authority,ctx.root,ctx.common)!=path:
            raise SupervisorError("result evidence location changed")
    # Preserve the exact explicit-review diagnostic before checking the
    # implicit canonical sibling. Missing watch plus retained result is
    # never an unused observer, even without a supplied result digest.
    result_preimage=journal._retained_result_preimage(ctx.watch_path,raw)
    if (package._context(source,destination)!=(ctx.root,ctx.dest,ctx.common)
            or package._private(envelope,authority,ctx.root,ctx.common)!=ctx.path
            or package._private(watch_path,authority,ctx.root,ctx.common)!=ctx.watch_path
            or store.read_existing_bytes(ctx.path,package.MAX_ENVELOPE)!=ctx.raw
            or store._read_state_bytes(ctx.watch_path,journal.MAX_JOURNAL)!=raw):
        raise SupervisorError("historical package/watch snapshot changed")
    journal._require_result_custody(ctx.watch_path,raw,result_preimage,boundary="during historical status review")
    if result_file is not None and evidence.recover(path,expected_result_digest,
            envelope_digest=expected_digest,watch_raw=raw,
            base_sha=ctx.contract.base_sha)!=historical:
        raise SupervisorError("result evidence changed during status review")
    ctx.check_envelope()
    journal._require_watch_custody(ctx.watch_path,watch_custody,"during historical status review")
    journal._require_result_custody(ctx.watch_path,raw,result_preimage,boundary="during historical status review")
    present=journal.result_present(result_preimage)
    return {**report,**historical,"mode":"reservation_free_package_watch_status",
            "contract_sha256":ctx.contract.digest,"envelope_sha256":expected_digest,
            "retained_package_context_matched":raw is not None,
            "canonical_result_pair_present":present,
            "canonical_result_pair_structurally_checked":present,
            "native_worktree_attribution_verified":False,"authenticity_verified":False,
            "functional_qa_verified":False,"provider_root_verified":False,
            "os_identity_verified":False,"retry_allowed":False,"release_allowed":False,
            "live_authority_verified":False}
