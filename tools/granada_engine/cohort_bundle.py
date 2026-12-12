"""Independent review bundle of exact process cohort bytes.

Never export a private selector, arbitrary file, command, or active authority.
The operator retains the returned SHA separately. Bundles are immutable
historical review material, never active journals or an activation mechanism.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
from pathlib import Path
import os

from . import process_cohort as c, cohort_recovery as recovery, strict_json
from .runtime_journals import require_writable
from .store import retain_state, verify_retained_state

MAX_BUNDLE = 3_000_000


def _path(value):
    path=c._private_path(value)
    if (path.suffix!=".json" or path.name in (*recovery.FILES,c.GUARD)
            or not path.name.startswith("cohort-review-")):
        c._fail()
    return path


def _separate(source,target):
    if target.parent.resolve().is_relative_to(source.parent.resolve()):
        c._fail()


def _envelope(records):
    return {"schema":1,"mode":"historical_process_cohort_review",
            "inventory_sha256":recovery.digest(records),
            "files":{name:base64.b64encode(raw).decode("ascii") for name,raw in sorted(records.items())}}


def _decode(raw,selector=None):
    doc=strict_json.loads(raw.decode("utf-8"))
    if (not isinstance(doc,dict) or set(doc)!={"schema","mode","inventory_sha256","files"}
            or type(doc["schema"]) is not int or doc["schema"]!=1
            or doc["mode"]!="historical_process_cohort_review"
            or not c._hex(doc["inventory_sha256"]) or not isinstance(doc["files"],dict)
            or not doc["files"] or not set(doc["files"]).issubset(recovery.FILES)):
        c._fail()
    records={}
    for name,encoded in doc["files"].items():
        if not isinstance(encoded,str) or len(encoded)>4*((recovery.LIMITS[name]+2)//3):
            c._fail()
        try:
            raw_member=base64.b64decode(encoded,validate=True)
        except (ValueError,binascii.Error):
            c._fail()
        if base64.b64encode(raw_member).decode("ascii")!=encoded:
            c._fail()
        records[name]=raw_member
    if recovery.digest(records)!=doc["inventory_sha256"]:
        c._fail()
    return records,recovery.decode(records,selector)


def require_custody(path, retained):
    try:
        verify_retained_state(path,MAX_BUNDLE,retained)
    except (OSError,ValueError,TypeError):
        c._fail()


def _read(path,expected,selector=None,*,with_custody=False):
    if not c._hex(expected):
        c._fail()
    try:
        retained=retain_state(path,MAX_BUNDLE)
        raw=retained[0]
        if raw is None or hashlib.sha256(raw).hexdigest()!=expected:
            c._fail()
        result=(raw,_decode(raw,selector))
        require_custody(path,retained)
    except (OSError,ValueError,TypeError,RecursionError):
        c._fail()
    return (result,retained) if with_custody else result


def _report(records,decoded,sha):
    plan=recovery._plan(records,decoded)
    return {**plan,"bundle_sha256":sha,"file_count":len(records),
            "repair_primary_eligible":False,"bundle_verified":True,
            "historical_only":True,"source_authenticity_verified":False}


def export(journal,destination):
    source=c._private_path(journal,journal=True)
    target=_path(destination)
    _separate(source,target)
    require_writable(target)
    if target.exists() or target.is_symlink():
        c._fail()
    first,custody=recovery.snapshot(source,with_custody=True)
    records,decoded=first
    if not records:
        c._fail()
    recovery.require_custody(source,custody)
    # The envelope contains two bounded journals plus an origin; its
    # base64 expansion has a separate reader limit, not the journal limit.
    payload=c._initial_bytes(_envelope(records),MAX_BUNDLE)
    published=c._publish_bytes_new(target,payload)
    raw=published[0]
    actual=_decode(raw)
    if actual!=first:
        c._fail()
    result=_report(records,decoded,hashlib.sha256(raw).hexdigest())
    require_custody(target,published)
    recovery.require_custody(source,custody)
    require_custody(target,published)
    return result


def verify(bundle,expected_sha256):
    path=_path(bundle)
    first,custody=_read(path,expected_sha256,with_custody=True)
    result=_report(*first[1],expected_sha256)
    require_custody(path,custody)
    return result


def compare_records(current,reference):
    """Require every retained member and no semantic history regression."""
    current_docs,_=current
    reference_docs,_=reference
    if not set(reference_docs).issubset(current_docs):
        return "reference_members_missing"
    for name,old in reference_docs.items():
        new=current_docs[name]
        if name==c.ORIGIN:
            if old!=new:
                return "reference_identity_changed"
        else:
            try:
                c.guard_continuity(old,new)
            except ValueError:
                return "reference_history_regressed_or_divergent"
    return "reference_history_retained"


def compare(journal,bundle,expected_sha256):
    source=c._private_path(journal,journal=True)
    target=_path(bundle)
    _separate(source,target)
    first,reference_custody=_read(target,expected_sha256,with_custody=True)
    current,source_custody=recovery.snapshot(source,with_custody=True)
    status=compare_records(current[1],first[1][1])
    recovery.require_custody(source,source_custody)
    require_custody(target,reference_custody)
    recovery.require_custody(source,source_custody)
    return {**c._missing_report(status),"reference_sha256":expected_sha256,
            "reference_history_retained":status=="reference_history_retained",
            "historical_only":True,"source_authenticity_verified":False}
