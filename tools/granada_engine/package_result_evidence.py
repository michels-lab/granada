"""Immutable historical result evidence, never an executable supervisor receipt.

Use the same commitment produced by the native/Git/QA review. The owner
must retain the returned file digest independently. Offline recovery only
checks retained bytes and context; it cannot attest live process exit or QA.
"""
from __future__ import annotations

import hashlib
import json
import re

from . import store, strict_json
from .supervisor import SupervisorError

NAME = "package-result.json"
MAX_BYTES = 8192
KIND = "granada-historical-package-result"
KEYS = frozenset(("envelope","candidate","scope","master","watch",
                  "process_inventory","process_reference","qa","handoff"))
JOB_KEYS=frozenset(("owned_job_review","owned_job_marker"))
SHA = re.compile(r"[0-9a-f]{40}")
HASH = re.compile(r"[0-9a-f]{64}")


def _matches(value, pattern):
    return isinstance(value,str) and pattern.fullmatch(value) is not None


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical(doc):
    return json.dumps(doc,sort_keys=True,separators=(",",":"),ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def commitment_digest(value):
    if (not isinstance(value,dict) or set(value) not in (KEYS,KEYS|JOB_KEYS)
            or any(not _matches(value[k],SHA) for k in ("candidate","master"))
            or any(not _matches(value[k],HASH) for k in ("envelope","scope","watch"))
            or any(value[k] is not None and not _matches(value[k],HASH)
                   for k in ("process_inventory","process_reference","qa","handoff"))
            or (value["process_inventory"] is None)!=(value["process_reference"] is None)
            or (value["handoff"] is not None and value["qa"] is None)
            or (JOB_KEYS.issubset(value) and (value["process_reference"] is None
                  or any(not _matches(value[k],HASH) for k in JOB_KEYS)))):
        raise SupervisorError("invalid retained result evidence commitment")
    return _hash(_canonical(value))


def _document(commitment):
    digest=commitment_digest(commitment)
    return {"schema":2 if JOB_KEYS.issubset(commitment) else 1,"kind":KIND,"commitment":dict(commitment),
            "result_evidence_sha256":digest,"historical_only":True,
            "functional_qa_verified":False,"worker_exit_verified":False,
            "dispatch_allowed":False,"release_allowed":False,"production_hold":True}


def _encoded(doc):
    raw=_canonical(doc)+b"\n"
    if len(raw)>MAX_BYTES:
        raise SupervisorError("result evidence exceeds bound")
    return raw


def validate_document(doc):
    """Validate the entire closed schema, including every non-authority flag."""
    if not isinstance(doc,dict):
        raise SupervisorError("invalid historical result")
    expected=_document(doc.get("commitment"))
    if type(doc.get("schema")) is not int or doc!=expected or any(
            type(doc.get(key)) is not bool for key in ("historical_only","functional_qa_verified",
                "worker_exit_verified","dispatch_allowed","release_allowed","production_hold")):
        raise SupervisorError("invalid historical result")
    return expected


def validate_terminal_watch(watch_raw):
    """Validate retained bytes directly, never an in-memory legacy migration."""
    from . import orca_request_watch as journal
    if not isinstance(watch_raw,bytes) or len(watch_raw)>journal.MAX_JOURNAL:
        raise SupervisorError("retained watch exceeds bound or is missing")
    try:
        doc=journal.validate(strict_json.loads(watch_raw.decode("utf-8")))
    except (ValueError,TypeError,RecursionError) as exc:
        raise SupervisorError("exact retained terminal watch invalid; preserve legacy bytes for review") from exc
    if (not doc["exit_seen"] or doc["quarantined"] or not doc["completed_seen"]
            or not journal._hash(doc.get("custody_digest"))):
        raise SupervisorError("historical result lacks exact retained terminal watch")
    return doc


def validate_bytes(raw,watch_raw):
    """Exact paired evidence check shared by publication, status and recovery.

    Does not resolve a worktree, authenticate a result or consume an
    independently retained digest. A vault copy is historical evidence.
    """
    if not isinstance(raw,bytes) or len(raw)>MAX_BYTES:
        raise SupervisorError("result evidence exceeds bound")
    doc=validate_document(strict_json.loads(raw.decode("ascii")))
    validate_terminal_watch(watch_raw)
    if raw!=_encoded(doc) or doc["commitment"]["watch"]!=_hash(watch_raw):
        raise SupervisorError("historical result does not match exact retained terminal watch")
    return doc


def review_owned_job_attachment(commitment,review_path,reference_path):
    """Recheck separately retained exact historical Job artifacts.

    The result commitment pins both data/marker bytes and the exact
    process reference; a matching digest is not runtime authentication.
    """
    from . import owned_job_review as job, cohort_recovery
    commitment_digest(commitment)
    if not JOB_KEYS.issubset(commitment):
        raise SupervisorError("result contains no committed owned Job attachment")
    snapshot=job.review_snapshot(review_path,commitment["owned_job_review"],
                                 reference_path,commitment["process_reference"])
    raw,marker,reference=snapshot
    doc=job._validate(strict_json.loads(raw.decode("utf-8")),reference,
                      commitment["process_reference"])
    if (doc["schema"]!=2 or _hash(marker)!=commitment["owned_job_marker"]
            or cohort_recovery.digest(reference[1][0])!=commitment["process_inventory"]):
        raise SupervisorError("owned Job attachment differs from committed historical coverage")
    return snapshot


def _path(path):
    if path.name!=NAME:
        raise SupervisorError("dedicated package-result.json required")
    return path


def retain(path,commitment,*,recheck):
    path=_path(path)
    doc=_document(commitment)
    raw=_encoded(doc)
    published=(raw,store.publish_new_bytes(path,raw,prefix=".granada-result-",before_link=recheck))
    # An ambiguous post-publication failure preserves the new file for
    # independent review, never rewrites or deletes it.
    recheck()
    _require_custody(path,published)
    return _hash(raw)


def _require_custody(path,retained):
    try:
        store.verify_retained_state(path,MAX_BYTES,retained)
    except (OSError,ValueError) as exc:
        raise SupervisorError("retained result changed; preserve evidence") from exc


def recover(path,expected_digest,*,envelope_digest,watch_raw,base_sha):
    path=_path(path)
    if not _matches(expected_digest,HASH):
        raise SupervisorError("independently retained result file digest required")
    retained=store.retain_state(path,MAX_BYTES)
    raw=retained[0]
    if raw is None or _hash(raw)!=expected_digest:
        raise SupervisorError("result file digest differs from retained evidence")
    expected=validate_bytes(raw,watch_raw)
    proof=expected["commitment"]
    if (proof["envelope"]!=envelope_digest or proof["candidate"]==base_sha):
        raise SupervisorError("historical result does not match retained package/watch")
    _require_custody(path,retained)
    return {"historical_result_retained":True,"result_file_sha256":expected_digest,
            "result_evidence_sha256":expected["result_evidence_sha256"],
            "historical_candidate_sha":proof["candidate"],
            "historical_reviewed_master_sha":proof["master"],
            "historical_scope_sha256":proof["scope"],
            "historical_process_reference_sha256":proof["process_reference"],
            "historical_owned_job_review_sha256":proof.get("owned_job_review"),
            "historical_owned_job_marker_sha256":proof.get("owned_job_marker"),
            "current_owned_job_attachment_revalidated":False,
            "historical_qa_evidence_sha256":proof["qa"],
            "historical_handoff_sha256":proof["handoff"],
            "current_process_evidence_revalidated":False,
            "current_workflow_evidence_revalidated":False,
            "current_handoff_revalidated":False,
            "result_authenticity_verified":False,
            "functional_qa_verified":False,"worker_exit_verified":False,
            "dispatch_allowed":False,"release_allowed":False,"production_hold":True}
