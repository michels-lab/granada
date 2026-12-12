"""Explicit, offline repair of a missing/lagging process-cohort primary.

The witness is a structural continuity copy, not independent authentication
or proof of current process liveness. Never select between divergent histories,
overwrite a witness, adopt a legacy origin-only pair, or grant dispatch.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import process_cohort as c, strict_json
from .runtime_journals import require_writable
from .store import try_file_lock, save_json

FILES = (c.NAME, c.ORIGIN, c.WITNESS)
LIMITS = {c.NAME:c.MAX_BYTES, c.ORIGIN:4096, c.WITNESS:c.MAX_BYTES}


def snapshot(path, selector=None):
    path=c._private_path(path,journal=True)
    records={}
    for name in FILES:
        member=path.with_name(name)
        if member.exists() or member.is_symlink():
            records[name]=c._raw(member,LIMITS[name])
    return records, decode(records,selector)


def decode(records, selector=None):
    if not isinstance(records,dict) or not set(records).issubset(FILES):
        c._fail()
    docs={}
    for name,raw in records.items():
        if not isinstance(raw,bytes) or len(raw)>LIMITS[name]:
            c._fail()
        doc=strict_json.loads(raw.decode("utf-8"))
        docs[name]=c.validate_origin(doc) if name==c.ORIGIN else c.validate(doc,selector)
    report=c.inventory_projection(*(docs.get(name) for name in FILES))
    return docs,report


def digest(records):
    inventory={name:hashlib.sha256(raw).hexdigest() for name,raw in sorted(records.items())}
    return hashlib.sha256(json.dumps(inventory,sort_keys=True,separators=(",",":")).encode("ascii")).hexdigest()


def _plan(records, decoded):
    docs,report=decoded
    status=(report or {}).get("status","not_observed")
    eligible=status in ("primary_missing_review","witness_ahead_review")
    return {**c._missing_report(status),"review_digest":digest(records),
            "repair_primary_eligible":eligible,
            "missing_copy_reference_required":(
                status=="witness_missing_review" and set(records)=={c.NAME,c.ORIGIN}
                or status=="origin_missing_review" and set(records)=={c.NAME,c.WITNESS}),
            "retained_samples":len(docs[c.WITNESS]["history"]) if c.WITNESS in docs else None,
            "historical_only":True,"source_authenticity_verified":False}


def review(journal, selector):
    """No locks or writes: compare exact inventories twice."""
    path=c._private_path(journal,journal=True)
    selector=c.validate_selector(selector)
    first=snapshot(path,selector)
    result=_plan(*first)
    if snapshot(path,selector)!=first:
        c._fail()
    return result


def recover(journal, selector, expected_digest, *, reference_bundle=None, reference_sha256=None):
    """Explicitly repair only an absent primary or a proven strict prefix.

    The full witness contains every prior member and sample. No observer
    runs, no new sample is added, and no claim or authority is settled.
    """
    if (not c._hex(expected_digest) or (reference_bundle is None)!=(reference_sha256 is None)):
        c._fail()
    path=c._private_path(journal,journal=True)
    selector=c.validate_selector(selector)
    for name in FILES:
        require_writable(path.with_name(name))
    with try_file_lock(path.with_name(c.GUARD)):
        before=snapshot(path,selector)
        records,(docs,_)=before
        plan=_plan(*before)
        if not plan["repair_primary_eligible"] or plan["review_digest"]!=expected_digest:
            c._fail()
        witness=docs[c.WITNESS]
        if c.NAME in docs:
            c.guard_continuity(docs[c.NAME],witness)
            if docs[c.NAME]==witness:
                c._fail()
        reference=None
        if reference_bundle is not None:
            from . import cohort_bundle as bundle
            target=bundle._path(reference_bundle)
            bundle._separate(path,target)
            reference=bundle._read(target,reference_sha256,selector)
            # Compare the proposed repaired inventory, not the missing or
            # interrupted primary, against the independent retained reference.
            proposed=({**docs,c.NAME:witness},None)
            if bundle.compare_records(proposed,reference[1][1])!="reference_history_retained":
                c._fail()
            if bundle._read(target,reference_sha256,selector)!=reference:
                c._fail()
        if snapshot(path,selector)!=before:
            c._fail()
        if c.NAME in docs:
            save_json(path,witness,expected_raw=records[c.NAME],max_bytes=c.MAX_BYTES)
        else:
            # Copy the retained witness exactly; do not reserialize it.
            c._publish_bytes_new(path,records[c.WITNESS])
        after, (current,report)=snapshot(path,selector)
        if (current.get(c.NAME)!=witness or after.get(c.ORIGIN)!=records[c.ORIGIN]
                or after.get(c.WITNESS)!=records[c.WITNESS] or c.read(path,selector)!=witness):
            c._fail()
        if reference is not None and bundle._read(target,reference_sha256,selector)!=reference:
            c._fail()
        return {**report,"repair_status":"primary_recovered_for_review",
                "prior_primary_present":c.NAME in records,
                "recovered_samples":len(witness["history"]),"historical_only":True,
                "source_authenticity_verified":False,
                "independent_reference_checked":reference is not None}


def recover_missing_copy(journal, selector, component, expected_digest, *,
                         reference_bundle, reference_sha256):
    """Restore exactly one missing origin or witness from an exact reference.

    Both other original files must still exist and match the complete
    reference byte-for-byte. The reference is never synthesized from the
    surviving files. No existing file is changed, even if it is invalid.
    """
    from . import cohort_bundle as bundle
    if component not in ("origin","witness") or not c._hex(expected_digest):
        c._fail()
    path=c._private_path(journal,journal=True)
    selector=c.validate_selector(selector)
    target=bundle._path(reference_bundle)
    bundle._separate(path,target)
    missing=c.ORIGIN if component=="origin" else c.WITNESS
    required=set(FILES)-{missing}
    for name in FILES:
        require_writable(path.with_name(name))
    with try_file_lock(path.with_name(c.GUARD)):
        before=snapshot(path,selector)
        records,(docs,report)=before
        if set(records)!=required or digest(records)!=expected_digest:
            c._fail()
        reference=bundle._read(target,reference_sha256,selector)
        ref_records,(ref_docs,ref_report)=reference[1]
        if (set(ref_records)!=set(FILES) or ref_docs[c.NAME]!=ref_docs[c.WITNESS]
                or any(records[name]!=ref_records[name] for name in required)):
            c._fail()
        if snapshot(path,selector)!=before or bundle._read(target,reference_sha256,selector)!=reference:
            c._fail()
        c._publish_bytes_new(path.with_name(missing),ref_records[missing])
        after=snapshot(path,selector)
        if (after[0]!=ref_records or c.read(path,selector)!=ref_docs[c.NAME]
                or bundle._read(target,reference_sha256,selector)!=reference):
            c._fail()
        return {**after[1][1],"repair_status":"missing_copy_recovered_for_review",
                "recovered_component":component,"independent_reference_checked":True,
                "historical_only":True,"source_authenticity_verified":False}
