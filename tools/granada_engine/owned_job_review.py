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


def _validate(doc, reference, reference_sha):
    bound=_bound(reference)
    required={"schema","mode","cohort_bundle_sha256","job_total_members",
              "job_limit_terminated","root_elapsed_100ns",*bound}
    if (not isinstance(doc,dict) or set(doc)!=required
            or type(doc["schema"]) is not int or doc["schema"]!=1 or doc["mode"]!=MODE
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
            "historical_only":True,"source_authenticity_verified":False,
            "provider_root_verified":False,"operator_association_verified":False,
            "release_allowed":False}


def export(journal,reference_bundle,reference_sha256,selector,witness,destination):
    source=cohort._private_path(journal,journal=True)
    target=_path(destination)
    refpath=bundle._path(reference_bundle)
    bundle._separate(source,target)
    bundle._separate(source,refpath)
    require_writable(target)
    selector=cohort.validate_selector(selector)
    if not isinstance(witness,windows_job.Witness) or target.exists() or target.is_symlink():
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
        pair=witness._review_samples(selector["root_pid"],selector["root_created"])
        initial,final=pair
        doc={"schema":1,"mode":MODE,"cohort_bundle_sha256":reference_sha256,**bound,
             "job_total_members":final.total,"job_limit_terminated":final.limit_terminated,
             "root_elapsed_100ns":final.root_exit_time-initial.created}
        _validate(doc,ref,reference_sha256)
        if recovery.snapshot(source,selector)!=before or bundle._read(refpath,reference_sha256,selector)!=ref:
            cohort._fail()
        cohort._publish_new(target,doc)
        raw=cohort._raw(target,MAX_BYTES)
        sha=hashlib.sha256(raw).hexdigest()
        if (_read(target,sha,ref,reference_sha256)[1]!=doc
                or witness._review_samples(selector["root_pid"],selector["root_created"])!=pair
                or recovery.snapshot(source,selector)!=before
                or bundle._read(refpath,reference_sha256,selector)!=ref):
            # A published ambiguous file remains evidence; don't delete,
            # replace or return a successful receipt for it.
            cohort._fail()
        return _report(doc,sha)


def verify(review,review_sha256,reference_bundle,reference_sha256):
    path=_path(review)
    refpath=bundle._path(reference_bundle)
    ref=bundle._read(refpath,reference_sha256)
    first=_read(path,review_sha256,ref,reference_sha256)
    if (bundle._read(refpath,reference_sha256)!=ref
            or _read(path,review_sha256,ref,reference_sha256)!=first):
        cohort._fail()
    return _report(first[1],review_sha256)
