"""Bind a native Orca task's exact specification to a published reviewed claim.

Reads only. No creation, execution, retry or release. A matching spec is
structural evidence, not proof of who submitted it or what the agent did.
"""
from __future__ import annotations

import json
import socket
import subprocess
from pathlib import Path
from datetime import datetime, timezone
from . import orca_request_receipt as native, candidate_review, source_contract
from . import master_bridge as bridge, lab_preflight, authority_review, strict_json, store
from .supervisor import LAB, SupervisorError

MAX_EXPECTED = 16000


def read_claim(path):
    try:
        raw = store.read_existing_bytes(Path(path), MAX_EXPECTED)
    except (OSError, ValueError) as exc:
        raise ValueError("unsafe or unavailable private claim selector") from exc
    doc = strict_json.loads(raw.decode("utf-8"))
    if not isinstance(doc,dict) or set(doc) != {"task_id","repository","owner","branch","claim_commit","granada_contract"}:
        raise ValueError("invalid private package claim")
    return doc


def _validate(contract,claim):
    if (not isinstance(contract,source_contract.PackageContract) or not isinstance(claim,dict)
            or claim.get("task_id") != contract.task_id or claim.get("repository") != contract.repository
            or claim.get("granada_contract") != contract.claim_metadata()
            or not authority_review._matches(authority_review.OWNER,claim.get("owner"))
            or not authority_review._matches(authority_review.BRANCH,claim.get("branch"))
            or ".." in claim["branch"] or claim["branch"].endswith(".lock")
            or not authority_review._matches(authority_review.SHA,claim.get("claim_commit"))):
        raise SupervisorError("reviewed package claim mismatch")


def task_spec(contract,claim):
    """Deterministic exact native task body; no generated command strings."""
    _validate(contract,claim)
    from dataclasses import asdict
    envelope = {"protocol":"granada-reviewed-package-v2","master_task":contract.task_id,
                "repository":contract.repository,"base_sha":contract.base_sha,
                "branch":claim["branch"],"claim_commit":claim["claim_commit"],
                "contract_sha256":contract.digest,"changes":[asdict(c) for c in contract.changes],
                "brief":contract.brief}
    return ("Implement only the reviewed package below in its isolated reserved worktree. "
            "Verify the base before editing; do not change unrelated files, publish, merge, "
            "release, alter credentials or governance, or use paid services. "
            "Report the candidate commit, tests and blockers for independent review. "
            "Stop on scope or base mismatch.\n"+
            json.dumps(envelope,sort_keys=True,separators=(",",":"),ensure_ascii=False))


def _authority_check(authority,contract,claim,*,new_work=False):
    # The original claim commit may no longer be the latest main. Verify its
    # historical reservation and fresh current scope under one authority lock.
    with authority.transaction():
        snapshot = lab_preflight._authority_snapshot_locked(authority)
        if new_work and (snapshot["claims"].get("reservation_mode") is not None
                         or not bridge._legacy_fixture_enabled()):
            raise SupervisorError("legacy claim-based preparation disabled by owner")
        authority.git("merge-base","--is-ancestor",claim["claim_commit"],snapshot["sha"])
        past = bridge.validate_claims(strict_json.loads(authority.git("show",claim["claim_commit"]+":"+bridge.CLAIMS)))
        original = past.get(contract.task_id,{})
        active = bridge.validate_claims(snapshot["claims"]).get(contract.task_id,{})
        fields = ("task_id","repository","owner","branch","granada_contract")
        if any(original.get(k) != claim[k] or active.get(k) != claim[k] for k in fields):
            raise SupervisorError("historical_or_active_claim_mismatch")
        if original.get("role") != "app-maintainer" or original.get("source") != "automation":
            raise SupervisorError("historical claim role or source mismatch")
        if {k:v for k,v in original.items() if k!="heartbeat_at"} != {
                k:v for k,v in active.items() if k!="heartbeat_at"}:
            raise SupervisorError("active_claim_scope_changed")
        from .supervisor_intent import stamp
        if not (stamp(original.get("claimed_at")) <= stamp(original.get("heartbeat_at"))
                <= stamp(active.get("heartbeat_at")) <= stamp(snapshot.get("observed_at"))):
            raise SupervisorError("claim heartbeat chronology regressed")
        expected={**claim,"claim_commit":snapshot["sha"]}
        # Current disabled mode must block NEW work but still allow an exact,
        # independently pinned historical observation of an existing request.
        # Do not strip reservation_mode or pretend a historical claim is active.
        if snapshot["claims"].get("reservation_mode")=="disabled":
            checked=authority_review.review_historical(expected,snapshot)
            required="historical_structural_match"
        else:
            checked=authority_review.review(expected,snapshot)
            required="structural_match"
        if checked["status"] != required:
            raise SupervisorError("fresh_authority_review_failed")
        if lab_preflight._remote_head(authority) != snapshot["sha"]:
            raise SupervisorError("master_changed_during_claim_review")
        return snapshot["sha"]


def review(authority,contract,claim,selector,*,hostname=None,observer=None):
    _validate(contract,claim)
    selector = native.validate_selector(selector)
    host = (hostname or socket.gethostname()).casefold()
    if host != LAB:
        raise SupervisorError("bound request review must run on lab")
    findings = []
    before = after = None
    observed = None
    try:
        before = _authority_check(authority,contract,claim)
    except (RuntimeError,OSError,ValueError,TypeError,RecursionError,subprocess.SubprocessError):
        findings.append("authority_before_unverified")
    if before:
        observer = observer or native.observe
        try:
            opening = datetime.now(timezone.utc).replace(microsecond=0)
            observed = observer(selector,hostname=host,expected_spec=task_spec(contract,claim))
            closing = datetime.now(timezone.utc)
            if not native.fresh_bound_projection(observed, opening, closing):
                findings.append("native_task_binding_unverified")
        except (OSError,ValueError,TypeError,RuntimeError,subprocess.SubprocessError):
            findings.append("native_task_observation_failed")
        try:
            after = _authority_check(authority,contract,claim)
            if after != before:
                findings.append("master_changed_during_native_observation")
        except (RuntimeError,OSError,ValueError,TypeError,RecursionError,subprocess.SubprocessError):
            findings.append("authority_after_unverified")
    return {"schema":1,"mode":"development_bound_request_review",
            "status":"structurally_correlated" if not findings else "review_required",
            "master_sha":before,"master_bookends_match":before is not None and before==after,
            "contract_sha256":contract.digest,"file_count":len(contract.changes),
            "request_binding_observed":not findings,
            "native_spec_matches_reviewed_contract":not findings,
            "findings":findings,
            "authenticity_verified":False,"functional_qa_verified":False,
            "exit_confirmed":False,"retry_allowed":False,"dispatch_allowed":False,
            "claim_mutation_allowed":False,"production_hold":True}


def prepare_spec(authority,contract,claim,output,*,hostname=None):
    """Create a new exact private task spec only after fresh authority review.

    The output is not a dispatch instruction or a new reservation. No Orca
    process is invoked. Never replace the operator's existing file.
    """
    _validate(contract,claim)
    if (hostname or socket.gethostname()).casefold()!=LAB:
        raise SupervisorError("spec preparation must run on lab")
    sha = _authority_check(authority,contract,claim,new_work=True)
    body = task_spec(contract,claim)
    if len(body.encode("utf-8")) > 16000:
        raise SupervisorError("native task specification exceeds bound")
    path = Path(output)
    def recheck():
        if _authority_check(authority,contract,claim,new_work=True)!=sha:
            raise SupervisorError("master changed during spec preparation")
    store.publish_new_bytes(path,body.encode("utf-8"),prefix=".granada-spec-",before_link=recheck)
    # Do not report success if authority moved after the no-clobber publish.
    # Preserve the already-published file for explicit historical review.
    recheck()
    return {"schema":1,"mode":"development_native_spec_preparation",
            "status":"private_spec_prepared","master_sha":sha,
            "contract_sha256":contract.digest,"file_count":len(contract.changes),
            "dispatch_allowed":False,"retry_allowed":False,"claim_mutation_allowed":False,
            "production_hold":True}
