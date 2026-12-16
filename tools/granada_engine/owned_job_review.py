"""Historical retained-job attachment to an exact independent cohort bundle.

Development-only evidence, never a runtime receipt or an active journal.
The caller supplies a retained native witness and a private operator
selector; neither proves Orca provider ownership. No PIDs, raw handles,
selector contents or absolute paths are written in the attachment.
"""
from __future__ import annotations

import hashlib

from . import cohort_bundle as bundle, cohort_recovery as recovery
from . import process_cohort as cohort, strict_json, windows_job
from .runtime_journals import require_writable
from .windows_processes import MAX_TIME

MAX_BYTES = 4096
MODE = "historical_owned_job_cohort_review"


def _path(value):
    path=cohort._private_path(value)
    if path.suffix!=".json" or not path.name.startswith("owned-job-review-"):
        cohort._fail()
    return path


def _seal_path(path):
    return cohort._private_path(path.with_name(path.stem+"-commit.json"))


def _seal(sha,reference_sha):
    return {"schema":1,"mode":"historical_owned_job_review_commit",
            "review_sha256":sha,"cohort_bundle_sha256":reference_sha}


def _read_seal(path,sha,reference_sha):
    raw=cohort._raw(path,MAX_BYTES)
    doc=strict_json.loads(raw.decode("utf-8"))
    if (not isinstance(doc,dict) or type(doc.get("schema")) is not int
            or doc!=_seal(sha,reference_sha)):
        cohort._fail()
    return raw


def _bound(reference):
    records,(docs,report)=reference[1]
    if (set(records)!=set(recovery.FILES) or docs[cohort.NAME]!=docs[cohort.WITNESS]
            or report is None or report["status"]!="known_members_not_observed"):
        cohort._fail()
    doc=docs[cohort.NAME]
    return {"inventory_sha256":recovery.digest(records),
            "selector_digest":doc["selector_digest"],
            "root_identity_digest":doc["members"][0]["identity_digest"],
            "cohort_samples":len(doc["history"]),
            "cohort_known_members":len(doc["members"])}


def _coverage(reference):
    doc=reference[1][1][0][cohort.NAME]
    members=sorted((row["pid_digest"],row["identity_digest"]) for row in doc["members"])
    # The digest covers the exact salted member set, not only its count.
    import json
    return hashlib.sha256(json.dumps(members,separators=(",",":")).encode("ascii")).hexdigest()


def _validate(doc, reference, reference_sha):
    bound=_bound(reference)
    required={"schema","mode","cohort_bundle_sha256","job_total_members",
              "job_limit_terminated","root_elapsed_100ns",*bound}
    if not isinstance(doc,dict) or type(doc.get("schema")) is not int:
        cohort._fail()
    version=doc["schema"]
    if version==2:
        required.add("cohort_exact_member_coverage_sha256")
    if (set(doc)!=required or version not in (1,2) or doc["mode"]!=MODE
            or (version==2 and doc["cohort_exact_member_coverage_sha256"]!=_coverage(reference))
            or doc["cohort_bundle_sha256"]!=reference_sha
            or any(type(doc[k]) is not type(v) or doc[k]!=v for k,v in bound.items())
            or not windows_job._uint(doc["job_total_members"])
            or not windows_job._uint(doc["job_limit_terminated"])
            or not bound["cohort_known_members"]<=doc["job_total_members"]
            or doc["job_limit_terminated"]>doc["job_total_members"]
            or type(doc["root_elapsed_100ns"]) is not int
            or not 0<=doc["root_elapsed_100ns"]<MAX_TIME):
        cohort._fail()
    return doc


def _read(path,expected,reference,reference_sha):
    if not cohort._hex(expected):
        cohort._fail()
    raw=cohort._raw(path,MAX_BYTES)
    if hashlib.sha256(raw).hexdigest()!=expected:
        cohort._fail()
    return raw,_validate(strict_json.loads(raw.decode("utf-8")),reference,reference_sha)


def _report(doc,sha):
    return {**cohort._missing_report("historical_owned_job_review_verified"),
            "review_sha256":sha,"cohort_bundle_sha256":doc["cohort_bundle_sha256"],
            "cohort_samples":doc["cohort_samples"],"cohort_known_members":doc["cohort_known_members"],
            "owned_job_total_members":doc["job_total_members"],
            "cohort_exact_member_coverage_committed":doc["schema"]==2,
            "legacy_count_only_review":doc["schema"]==1,
            "historical_only":True,"commit_marker_verified":True,"source_authenticity_verified":False,
            "provider_root_verified":False,"operator_association_verified":False,
            "release_allowed":False}


def export(journal,reference_bundle,reference_sha256,selector,witness,destination):
    source=cohort._private_path(journal,journal=True)
    target=_path(destination)
    refpath=bundle._path(reference_bundle)
    bundle._separate(source,target)
    bundle._separate(source,refpath)
    sealpath=_seal_path(target)
    require_writable(target)
    require_writable(sealpath)
    selector=cohort.validate_selector(selector)
    if (not isinstance(witness,windows_job.Witness)
            or any(p.exists() or p.is_symlink() for p in (target,sealpath))):
        cohort._fail()
    # Hold the existing cooperative cohort writer guard; don't introduce
    # another authority or modify source state. Re-read exact source bytes
    # and the independent reference before and after no-clobber publication.
    with cohort.review_guard(source):
        ref=bundle._read(refpath,reference_sha256,selector)
        bound=_bound(ref)
        before=recovery.snapshot(source,selector)
        if before!=ref[1]:
            cohort._fail()
        pair=witness._review_identity_samples(selector["root_pid"],selector["root_created"])
        initial,final,seen=pair
        source_doc=ref[1][1][0][cohort.NAME]
        observed={(member["pid_digest"],member["identity_digest"])
                  for pid,created in seen for member in (cohort._member(source_doc["salt"],pid,created),)}
        required={(member["pid_digest"],member["identity_digest"]) for member in source_doc["members"]}
        if not required.issubset(observed):
            raise ValueError("exact cohort members not observed in retained job; preserve evidence")
        doc={"schema":2,"mode":MODE,"cohort_bundle_sha256":reference_sha256,**bound,
             "cohort_exact_member_coverage_sha256":_coverage(ref),
             "job_total_members":final.total,"job_limit_terminated":final.limit_terminated,
             "root_elapsed_100ns":final.root_exit_time-initial.created}
        _validate(doc,ref,reference_sha256)
        if recovery.snapshot(source,selector)!=before or bundle._read(refpath,reference_sha256,selector)!=ref:
            cohort._fail()
        cohort._publish_new(target,doc)
        raw=cohort._raw(target,MAX_BYTES)
        sha=hashlib.sha256(raw).hexdigest()
        if (_read(target,sha,ref,reference_sha256)[1]!=doc
                or witness._review_identity_samples(selector["root_pid"],selector["root_created"])!=pair
                or recovery.snapshot(source,selector)!=before
                or bundle._read(refpath,reference_sha256,selector)!=ref):
            # A published ambiguous file remains evidence; don't delete,
            # replace or return a successful receipt for it.
            cohort._fail()
        # Publication of the no-clobber commit marker is the historical
        # commit point, only AFTER the successful source/handle bookends.
        # A crash before this boundary cannot turn an unsealed file into
        # verified evidence even if its SHA is later reconstructed.
        cohort._publish_new(sealpath,_seal(sha,reference_sha256))
        marker=_read_seal(sealpath,sha,reference_sha256)
        if (_read(target,sha,ref,reference_sha256)[0]!=raw
                or _read_seal(sealpath,sha,reference_sha256)!=marker
                or bundle._read(refpath,reference_sha256,selector)!=ref):
            cohort._fail()
        return _report(doc,sha)


def review_snapshot(review,review_sha256,reference_bundle,reference_sha256):
    """Exact private byte bookends for composition with package review."""
    path=_path(review)
    refpath=bundle._path(reference_bundle)
    ref=bundle._read(refpath,reference_sha256)
    first=_read(path,review_sha256,ref,reference_sha256)
    sealpath=_seal_path(path)
    marker=_read_seal(sealpath,review_sha256,reference_sha256)
    if (bundle._read(refpath,reference_sha256)!=ref
            or _read(path,review_sha256,ref,reference_sha256)!=first
            or _read_seal(sealpath,review_sha256,reference_sha256)!=marker):
        cohort._fail()
    return first[0],marker,ref


def verify(review,review_sha256,reference_bundle,reference_sha256):
    raw,marker,ref=review_snapshot(review,review_sha256,reference_bundle,reference_sha256)
    doc=_validate(strict_json.loads(raw.decode("utf-8")),ref,reference_sha256)
    return _report(doc,review_sha256)
