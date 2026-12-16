"""Bounded, restartable observation of independent existing Orca requests.

No dispatch, scheduling of workers, release or claim mutation. A campaign
manifest is an explicitly reviewed private input, not a source of authority.
Each sample uses the existing authoritative bound-watch path.
"""
from __future__ import annotations

import hashlib
import json
import socket
import secrets
import time
from pathlib import Path
from contextlib import ExitStack

from . import orca_bound_watch as bound, orca_task_binding as binding
from . import orca_request_receipt as native, source_contract, orca_request_watch as journal_module
from .store import EngineLock, save_json, _read_state_bytes, retain_state, verify_retained_state, try_file_lock
from . import strict_json
from .supervisor import LAB, SupervisorError

MAX_ENTRIES = 3
MAX_MANIFEST = 100_000
MAX_STATE = 32_000
MAX_SAMPLES = 60
TERMINAL = {"quarantined", "exit_review", "journal_review"}
STATES = TERMINAL | {"unobserved", "observed", "review_required"}


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",",":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def _read_raw(path, limit):
    try:
        return _read_state_bytes(Path(path), limit)
    except (OSError, ValueError) as exc:
        raise SupervisorError("unsafe or changed campaign record; preserve evidence") from exc


def _read(path, limit):
    raw = _read_raw(path, limit)
    if raw is None:
        raise SupervisorError("missing campaign input")
    return strict_json.loads(raw.decode("utf-8"))


def decode(doc):
    if (not isinstance(doc,dict) or set(doc)!={"schema","entries"}
            or type(doc["schema"]) is not int or doc["schema"]!=1
            or not isinstance(doc["entries"],list)
            or not 1<=len(doc["entries"])<=MAX_ENTRIES):
        raise SupervisorError("invalid private watch campaign")
    rows=[]
    repos=set()
    tasks=set()
    requests=set()
    native_tasks=set()
    for entry in doc["entries"]:
        if not isinstance(entry,dict) or set(entry)!={"contract","claim","selector"}:
            raise SupervisorError("invalid campaign entry")
        contract=source_contract.decode(entry["contract"])
        claim=entry["claim"]
        if not isinstance(claim,dict) or set(claim)!={"task_id","repository","owner","branch","claim_commit","granada_contract"}:
            raise SupervisorError("invalid campaign claim")
        binding._validate(contract,claim)
        selector=native.validate_selector(entry["selector"])
        repo=contract.repository.casefold()
        request=selector["request_id"].casefold()
        task=(selector["runtime_id"],selector["run_id"],selector["task_id"])
        if repo in repos or contract.task_id in tasks or request in requests or task in native_tasks:
            raise SupervisorError("duplicate repository, task or native request")
        repos.add(repo)
        tasks.add(contract.task_id)
        requests.add(request)
        native_tasks.add(task)
        rows.append((contract,claim,selector))
    return rows


def read_manifest(path):
    return decode(_read(path,MAX_MANIFEST))


def _fingerprint(rows):
    # Hash pins all approved fields and ordered slots. No raw identity stored.
    return hashlib.sha256(_canonical([{"contract":c.digest,"claim":a,"selector":s}
                                      for c,a,s in rows])).hexdigest()


def _require_custody(path, limit, retained):
    try:
        verify_retained_state(path,limit,retained)
    except (OSError,ValueError,TypeError) as exc:
        raise SupervisorError("campaign preimage changed; preserve journal") from exc


def _load(path, fingerprint, count, *, with_raw=False, with_custody=False):
    retained = retain_state(path,MAX_STATE)
    raw = retained[0]
    if raw is None:
        doc = {"schema":1,"fingerprint":fingerprint,"cursor":0,"steps":0,"inflight":None,
               "slots":[{"state":"unobserved","ticks":0} for _ in range(count)]}
    else:
        doc = validate(strict_json.loads(raw.decode("utf-8")), fingerprint=fingerprint, count=count)
        doc.setdefault("inflight", None)
    _require_custody(path,MAX_STATE,retained)
    return (doc, retained) if with_custody else (doc, raw) if with_raw else doc


def validate(doc, *, fingerprint=None, count=None):
    """Shared structural validation; optional manifest identity bookend."""
    if not isinstance(doc,dict) or not isinstance(doc.get("slots"),list):
        raise SupervisorError("invalid campaign slots")
    if count is None:
        count=len(doc["slots"])
    if not 1<=count<=MAX_ENTRIES:
        raise SupervisorError("invalid campaign size")
    if (not isinstance(doc,dict) or set(doc) not in ({"schema","fingerprint","cursor","steps","slots"},
                                  {"schema","fingerprint","cursor","steps","slots","inflight"})
            or type(doc["schema"]) is not int or doc["schema"]!=1
            or not journal_module._hash(doc["fingerprint"])
            or (fingerprint is not None and doc["fingerprint"]!=fingerprint)
            or type(doc["cursor"]) is not int or not 0<=doc["cursor"]<count
            or type(doc["steps"]) is not int or not 0<=doc["steps"]<=10**9
            or not isinstance(doc["slots"],list) or len(doc["slots"])!=count):
        raise SupervisorError("campaign identity or state changed; preserve journal")
    for slot in doc["slots"]:
        if (not isinstance(slot,dict) or set(slot) not in ({"state","ticks"},{"state","ticks","journal_digest"})
                or not isinstance(slot["state"],str) or slot["state"] not in STATES or type(slot["ticks"]) is not int
                or not 0<=slot["ticks"]<=10**9
                or ("journal_digest" in slot and (not journal_module._hash(slot["journal_digest"]) or not slot["ticks"]))
                or (slot["state"]=="unobserved" and slot["ticks"]!=0)
                or (slot["state"] not in ("unobserved","journal_review") and slot["ticks"]==0)):
            raise SupervisorError("invalid campaign slot; preserve journal")
    # Each committed step is either one observation or one held-slot decision.
    # Never accept a fabricated summary ahead of the individual observations.
    total = sum(s["ticks"] for s in doc["slots"])
    if total > doc["steps"] or doc["steps"]-total > sum(s["state"]=="journal_review" for s in doc["slots"]):
        raise SupervisorError("campaign step accounting mismatch")
    if not doc["steps"] and doc["cursor"] != 0:
        raise SupervisorError("empty campaign cursor mismatch")
    intent=doc.get("inflight")
    if intent is not None:
        eligible=[(doc["cursor"]+i)%count for i in range(count)
                  if doc["slots"][(doc["cursor"]+i)%count]["state"] not in TERMINAL]
        if (not isinstance(intent,dict) or set(intent) not in ({"slot","ticks","token","baseline","prefix"},
                                    {"slot","ticks","token","baseline","prefix","prior"})
                or type(intent["slot"]) is not int or not eligible or intent["slot"]!=eligible[0]
                or type(intent["ticks"]) is not int or intent["ticks"]!=doc["slots"][intent["slot"]]["ticks"]
                or any(not journal_module._hash(intent[k]) for k in ("token","baseline","prefix"))
                or ("prior" in intent and not _valid_prior(intent["prior"],intent["ticks"],intent["baseline"]))
                or ("journal_digest" in doc["slots"][intent["slot"]]
                    and intent["baseline"]!=doc["slots"][intent["slot"]]["journal_digest"])):
            raise SupervisorError("invalid durable campaign sample intent")
    return doc


def _slot_identity(contract,claim,selector):
    context=hashlib.sha256(_canonical(claim)).hexdigest()
    return {"selector":selector,"binding":context}


def _verify_slot(path,slot,contract,claim,selector, *, with_raw=False, with_custody=False):
    """Read the exact bound journal before and after a campaign sample.

    A crash may leave a slot journal ahead of its campaign summary by one
    read-only observation. More than one or any regression requires review.
    """
    doc, retained = journal_module._read(path, _slot_identity(contract,claim,selector), with_custody=True)
    raw=retained[0]
    if raw is None:
        if slot["ticks"] or slot["state"] not in ("unobserved","journal_review"):
            raise SupervisorError("missing recorded slot journal")
        return (None, retained) if with_custody else (None, None) if with_raw else None
    if not slot["ticks"]<=doc["ticks"]<=slot["ticks"]+1 or (slot["state"] in TERMINAL and doc["ticks"]!=slot["ticks"]):
        raise SupervisorError("slot and campaign counters conflict")
    if slot["state"]=="quarantined" and not doc["quarantined"]:
        raise SupervisorError("slot quarantine marker lost")
    if slot["state"]=="exit_review" and not doc["exit_seen"]:
        raise SupervisorError("slot exit marker lost")
    if doc["ticks"] == slot["ticks"] and slot["state"] != "journal_review":
        if "journal_digest" in slot and journal_module.snapshot_digest(doc)!=slot["journal_digest"]:
            raise SupervisorError("campaign slot identity digest changed")
        expected = ("quarantined" if doc["quarantined"] else "exit_review" if doc["exit_seen"]
                    else "unobserved" if not doc["ticks"] else
                    "observed" if doc["history"][-1]["status"]=="correlated" else "review_required")
        if slot["state"] != expected:
            raise SupervisorError("campaign slot state contradicts durable journal")
    _require_custody(path,journal_module.MAX_JOURNAL,retained)
    return (doc, retained) if with_custody else (doc, raw) if with_raw else doc


def _prior(doc):
    if doc is None:
        return None
    prior={"identity":journal_module.snapshot_digest([doc["salt"],doc["selector_digest"]]),
           "dispatch_digest":doc["dispatch_digest"],"custody_digest":doc.get("custody_digest"),
           "completed_seen":doc["completed_seen"]}
    if "pending_exit_tick" in doc:
        prior["pending_exit_tick"]=doc["pending_exit_tick"]
    return prior


def _valid_prior(prior,ticks,baseline):
    if prior is None:
        return ticks==0 and baseline==journal_module.snapshot_digest(None)
    return (isinstance(prior,dict)
            and set(prior) in ({"identity","dispatch_digest","custody_digest","completed_seen"},
                               {"identity","dispatch_digest","custody_digest","completed_seen","pending_exit_tick"})
            and ("pending_exit_tick" not in prior or
                 (type(prior["pending_exit_tick"]) is int and 1<=prior["pending_exit_tick"]<=ticks
                  and prior["dispatch_digest"] is not None))
            and journal_module._hash(prior["identity"])
            and all(prior[k] is None or journal_module._hash(prior[k])
                    for k in ("dispatch_digest","custody_digest"))
            and type(prior["completed_seen"]) is bool
            and (prior["dispatch_digest"] is not None or
                 (prior["custody_digest"] is None and not prior["completed_seen"]))
            and baseline!=journal_module.snapshot_digest(None))


def _retains_prior(intent,observed):
    if "prior" not in intent:
        return intent["ticks"]==0 and intent["baseline"]==journal_module.snapshot_digest(None)
    prior=intent["prior"]
    if not _valid_prior(prior,intent["ticks"],intent["baseline"]):
        return False
    if prior is None:
        return True
    current=_prior(observed)
    return (current["identity"]==prior["identity"]
            and all(prior[k] is None or prior[k]==current[k]
                    for k in ("dispatch_digest","custody_digest"))
            and (not prior["completed_seen"] or current["completed_seen"])
            and (prior.get("pending_exit_tick")==current.get("pending_exit_tick")
                 or ("pending_exit_tick" not in prior
                     and current.get("pending_exit_tick")==intent["ticks"]+1))
            and not any(row["tick"] > intent["ticks"] and row["status"] != "identity_conflict"
                        and journal_module.request_regression(
                            row["state"], row["binding"],
                            dispatch_seen=prior["dispatch_digest"] is not None,
                            completed_seen=prior["completed_seen"],
                            pending_exit_seen="pending_exit_tick" in prior,liveness=row.get("liveness"))
                        for row in observed["history"]))


def _baseline_matches(intent,existing):
    return (journal_module.snapshot_digest(existing)==intent["baseline"]
            and journal_module.snapshot_digest((existing or {}).get("history",[])[-(journal_module.MAX_HISTORY-1):])==intent["prefix"]
            and ("prior" not in intent or intent["prior"]==_prior(existing)))


def _intent(idx,slot,existing):
    prefix=(existing or {}).get("history",[])[-(journal_module.MAX_HISTORY-1):]
    return {"slot":idx,"ticks":slot["ticks"],"token":secrets.token_hex(32),
            "baseline":journal_module.snapshot_digest(existing),
            "prefix":journal_module.snapshot_digest(prefix),"prior":_prior(existing)}


def _matches_checkpoint(intent,observed):
    if intent is None or observed is None or observed["ticks"]!=intent["ticks"]+1:
        return False
    row=observed["history"][-1]
    return (row.get("sample_token")==intent["token"]
            and row.get("sample_baseline")==intent["baseline"]
            and row.get("sample_commit")==journal_module.sample_commit(observed)
            and _retains_prior(intent,observed)
            and journal_module.snapshot_digest(observed["history"][:-1])==intent["prefix"])


def _result(report, old_ticks):
    if (not isinstance(report,dict) or report.get("dispatch_allowed") is not False
            or report.get("exit_confirmed") is not False or report.get("retry_allowed") is not False
            or type(report.get("total_ticks")) is not int or not old_ticks<=report["total_ticks"]<=old_ticks+1
            or type(report.get("ticks_this_run")) is not int or report["ticks_this_run"] not in (0,1)
            or type(report.get("identity_quarantined")) is not bool
            or type(report.get("exit_review_required")) is not bool):
        raise SupervisorError("invalid bound watch result")
    if report["total_ticks"] != old_ticks+report["ticks_this_run"]:
        raise SupervisorError("watch report counter mismatch")
    if report["identity_quarantined"] and report["exit_review_required"]:
        raise SupervisorError("contradictory terminal watch result")
    if report["ticks_this_run"] == 0:
        raise SupervisorError("no new durable observation for eligible slot")
    last=report.get("last")
    if report["identity_quarantined"]:
        state="quarantined"
    elif report["exit_review_required"]:
        state="exit_review"
    elif (report["ticks_this_run"]==1 and isinstance(last,dict)
          and last.get("status")=="correlated"):
        state="observed"
    else:
        state="review_required"
    return {"state":state,"ticks":report["total_ticks"]}


def _checkpoint_update(intent, slot, observed):
    """Reconstruct only an exact sealed sample, never repeat its native read."""
    if not _matches_checkpoint(intent,observed):
        raise SupervisorError("unowned or unsealed advanced slot; preserve for review")
    updated=_result({"dispatch_allowed":False,"exit_confirmed":False,"retry_allowed":False,
                     "total_ticks":observed["ticks"],"ticks_this_run":1,
                     "identity_quarantined":observed["quarantined"],
                     "exit_review_required":observed["exit_seen"],
                     "last":observed["history"][-1]},slot["ticks"])
    updated["journal_digest"]=journal_module.snapshot_digest(observed)
    return updated


def _slot_guard(journal):
    return try_file_lock(journal.with_name(journal.name+".owner.guard"))


def _require_slot_unowned(journal):
    marker=journal.with_name(journal.name+".owner")
    if marker.exists() or marker.is_symlink():
        raise SupervisorError("slot ownership marker remains; preserve sample intent")


def review(rows, directory):
    """Inspect existing private journals without Orca, Git, or file changes.

    Structural consistency is not independent worker exit or runtime evidence.
    A concurrent writer may move the observation; changed bytes are a hold.
    """
    root=Path(directory)
    if (not root.is_absolute() or not root.is_dir() or ".." in root.parts
            or any(part.is_symlink() or getattr(part, "is_junction", lambda: False)()
                   for part in (root, *root.parents))):
        raise SupervisorError("existing absolute private state directory required")
    root=root.resolve()
    path=root/"request-campaign.json"
    if path.is_symlink() or not path.is_file():
        raise SupervisorError("existing campaign journal required")
    fingerprint=_fingerprint(rows)
    doc, before = _load(path, fingerprint, len(rows), with_custody=True)
    if before[0] is None:
        raise SupervisorError("existing campaign journal required")
    from .runtime_journals import slot_inventory
    try:
        inventory=slot_inventory(root,len(rows))
    except (OSError,ValueError,RuntimeError):
        inventory=None
    slots=[]
    bookends=[]
    eligible=[(doc["cursor"]+i)%len(rows) for i in range(len(rows))
              if doc["slots"][(doc["cursor"]+i)%len(rows)]["state"] not in TERMINAL]
    intent=doc.get("inflight")
    recovery_slot=intent["slot"] if intent else None
    for i,(c,a,s) in enumerate(rows):
        slot=doc["slots"][i]
        journal=root/f"request-slot-{i+1}.json"
        try:
            observed, retained = _verify_slot(journal,slot,c,a,s,with_custody=True)
            if observed is None:
                status="no_sample" if slot["state"]=="unobserved" else "journal_review"
                if i==recovery_slot and not _baseline_matches(intent,None):
                    status="journal_review"
                count=0
                bookends.append((journal,retained))
            else:
                bookends.append((journal,retained))
                count=observed["ticks"]
                if slot["state"]=="journal_review":
                    status="journal_review"
                elif count>slot["ticks"]:
                    status="checkpoint_recovery_required" if i==recovery_slot and _matches_checkpoint(intent,observed) else "journal_review"
                elif i==recovery_slot and not _baseline_matches(intent,observed):
                    status="journal_review"
                elif observed["quarantined"]:
                    status="quarantined"
                elif observed["exit_seen"]:
                    status="exit_review"
                else:
                    status="historical_consistent"
        except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
            status="journal_review"
            count=slot["ticks"]
        proof=("unavailable" if status=="journal_review" else
               "sealed_pending" if status=="checkpoint_recovery_required" else
               "committed_anchor" if "journal_digest" in slot else
               "legacy_unanchored" if count else "no_sample")
        slots.append({"slot":i+1,"status":status,"recorded_ticks":slot["ticks"],
                      "observed_ticks":count,"checkpoint_proof":proof})
    try:
        inventory_valid = inventory is not None and slot_inventory(root,len(rows)) == inventory
        _require_custody(path,MAX_STATE,before)
        stable = inventory_valid
    except (OSError, ValueError, RuntimeError):
        inventory_valid = False
        stable = False
    for journal, expected in bookends:
        try:
            _require_custody(journal,journal_module.MAX_JOURNAL,expected)
        except (OSError, ValueError):
            stable = False
    try:
        _require_custody(path,MAX_STATE,before)
    except (OSError,ValueError):
        stable=False
    if not stable:
        for slot in slots:
            slot["status"]="concurrent_change_review"
            slot["checkpoint_proof"]="unavailable"
    return {"schema":1,"mode":"development_request_campaign_review",
            "status":"structural_review" if stable and intent is None and not any(s["status"] in ("journal_review","checkpoint_recovery_required") for s in slots) else "review_required",
            "sample_checkpoint_pending":intent is not None,
            "bookends_match":stable,"slot_inventory_valid":inventory_valid,
            "slots":slots,"dispatch_allowed":False,
            "retry_allowed":False,"exit_confirmed":False,"claim_mutation_allowed":False,
            "production_hold":True,"authenticity_verified":False}


def run(authority, rows, directory, *, samples=12, interval=30,
        hostname=None, watcher=None, sleep=None):
    host=(hostname or socket.gethostname()).casefold()
    if host!=LAB:
        raise SupervisorError("campaign watch must run on lab")
    if type(samples) is not int or not 1<=samples<=MAX_SAMPLES or type(interval) is not int or not 15<=interval<=300:
        raise SupervisorError("invalid campaign observation budget")
    # Revalidate even direct callers before creating state.
    from dataclasses import asdict
    rows=decode({"schema":1,"entries":[{"contract":{"schema":2,**asdict(c),
              "changes":[asdict(x) for x in c.changes]},"claim":a,"selector":s} for c,a,s in rows]})
    root=Path(directory)
    if (not root.is_absolute() or not root.is_dir() or ".." in root.parts
            or any(part.is_symlink() or getattr(part, "is_junction", lambda: False)()
                   for part in (root, *root.parents))):
        raise SupervisorError("existing absolute private state directory required")
    root=root.resolve()
    if root.is_relative_to(Path(authority.root).resolve()):
        raise SupervisorError("campaign state must be outside master checkout")
    path=root/"request-campaign.json"
    if path.is_symlink():
        raise SupervisorError("unsafe campaign state path")
    from .runtime_journals import require_writable, slot_inventory
    require_writable(path)
    watcher=watcher or bound.watch
    sleep=sleep or time.sleep
    fingerprint=_fingerprint(rows)
    with EngineLock(root/"request-campaign.owner"):
        doc, baseline = _load(path,fingerprint,len(rows),with_custody=True)

        def require_current():
            slot_inventory(root,len(rows))
            _require_custody(path,MAX_STATE,baseline)

        def persist():
            nonlocal baseline
            require_current()
            baseline = save_json(path,doc,expected_retained=baseline,max_bytes=MAX_STATE)
            _require_custody(path,MAX_STATE,baseline)

        # Record manifest binding before any native read; interruption cannot
        # silently substitute another campaign in the same directory.
        inventory=slot_inventory(root,len(rows))
        if baseline[0] is None:
            if inventory:
                raise SupervisorError("orphaned slot journals; preserve for review")
            persist()
        # Terminal records also need consistency: never silently advertise a
        # previously held request whose local evidence has gone missing.
        for idx,slot in enumerate(doc["slots"]):
            if slot["state"] in TERMINAL and slot["state"]!="journal_review":
                c,a,s=rows[idx]
                try:
                    _verify_slot(root/f"request-slot-{idx+1}.json",slot,c,a,s)
                except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
                    slot["state"]="journal_review"
                    persist()
        # Only the next eligible slot could have been written by an interrupted
        # campaign. An independently advanced later slot is not a checkpoint.
        eligible=[(doc["cursor"]+i)%len(rows) for i in range(len(rows))
                  if doc["slots"][(doc["cursor"]+i)%len(rows)]["state"] not in TERMINAL]
        for idx in eligible[1:]:
            slot=doc["slots"][idx]
            c,a,s=rows[idx]
            try:
                found=_verify_slot(root/f"request-slot-{idx+1}.json",slot,c,a,s)
                if found is not None and found["ticks"] != slot["ticks"]:
                    raise SupervisorError("out-of-order checkpoint")
            except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
                slot["state"]="journal_review"
                persist()
        attempted=0
        while attempted<samples:
            require_current()
            if doc["steps"] >= 10**9:
                raise SupervisorError("campaign counter exhausted")
            eligible=[(doc["cursor"]+i)%len(rows) for i in range(len(rows))
                      if doc["slots"][(doc["cursor"]+i)%len(rows)]["state"] not in TERMINAL]
            if not eligible:
                break
            idx=eligible[0]
            slot=doc["slots"][idx]
            c,a,s=rows[idx]
            journal=root/f"request-slot-{idx+1}.json"
            intent=doc.get("inflight")
            reported=None
            watch_error=False
            checkpoint=False
            recovered=False
            try:
                existing,slot_custody=_verify_slot(journal,slot,c,a,s,with_custody=True)
                if existing is not None and existing["ticks"]>slot["ticks"]:
                    # A prior crash may already have published this exact sample.
                    checkpoint=True
                    recovered=True
                else:
                    if intent is None:
                        intent=_intent(idx,slot,existing)
                        doc["inflight"]=intent
                        persist()
                    elif not _baseline_matches(intent,existing):
                        raise SupervisorError("interrupted sample baseline changed")
                    elif "prior" not in intent and existing is not None:
                        raise SupervisorError("legacy interrupted sample requires independent review")
                    require_current()
                    _require_custody(journal,journal_module.MAX_JOURNAL,slot_custody)
                    try:
                        reported=watcher(authority,c,a,s,journal,ticks=1,interval=interval,hostname=host,
                                         sample_token=intent["token"],expected_snapshot=intent["baseline"])
                    except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
                        # An exception is not proof that publication failed.
                        # Inspect the exact durable sample under the slot guard.
                        watch_error=True
                    checkpoint=True
            except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
                checkpoint=False

            def commit(updated):
                require_current()
                doc["slots"][idx]=updated
                doc["inflight"]=None
                doc["cursor"]=(idx+1)%len(rows)
                doc["steps"]+=1
                validate(doc,fingerprint=fingerprint,count=len(rows))
                persist()

            # The native writer has returned or raised. Acquire its existing
            # nonblocking OS guard BEFORE reading and committing the summary.
            # A busy guard or retained owner marker preserves the intent; it
            # is not a reason to consume an unverified sample or retry it.
            with _slot_guard(journal):
                _require_slot_unowned(journal)
                if checkpoint:
                    try:
                        saved, saved_custody=_verify_slot(journal,slot,c,a,s,with_custody=True)
                        if recovered:
                            _require_custody(journal,journal_module.MAX_JOURNAL,slot_custody)
                        updated=_checkpoint_update(intent,slot,saved)
                        if not watch_error and not recovered:
                            report_update=_result(reported,slot["ticks"])
                            if (report_update!={k:v for k,v in updated.items() if k!="journal_digest"}
                                    or saved["history"][-1]!=reported.get("last")):
                                raise SupervisorError("watch result does not match durable slot")
                        _require_custody(journal,journal_module.MAX_JOURNAL,saved_custody)
                    except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
                        updated={**slot,"state":"journal_review"}
                else:
                    updated={**slot,"state":"journal_review"}
                commit(updated)
            attempted+=1
            if attempted<samples and any(s["state"] not in TERMINAL for s in doc["slots"]):
                sleep(interval)
        # The last native observation may have overlapped an independent
        # writer to a different slot. Do not return its stale committed
        # summary as current evidence. Inspect all remaining slot anchors,
        # then bookend those reads before returning. Preserve foreign bytes.
        require_current()
        with ExitStack() as guards:
            for idx,slot in enumerate(doc["slots"]):
                if slot["state"] != "journal_review":
                    journal=root/f"request-slot-{idx+1}.json"
                    guards.enter_context(_slot_guard(journal))
                    _require_slot_unowned(journal)
            verified = []
            changed = False
            for idx, slot in enumerate(doc["slots"]):
                if slot["state"] == "journal_review":
                    continue
                c,a,s=rows[idx]
                journal=root/f"request-slot-{idx+1}.json"
                try:
                    found, retained=_verify_slot(journal,slot,c,a,s,with_custody=True)
                    if found is not None and found["ticks"] != slot["ticks"]:
                        raise SupervisorError("unowned slot advancement before campaign return")
                    verified.append((idx,journal,retained))
                except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
                    slot["state"]="journal_review"
                    changed=True
            for idx,journal,retained in verified:
                try:
                    _require_custody(journal,journal_module.MAX_JOURNAL,retained)
                    stable=True
                except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
                    stable=False
                if not stable:
                    doc["slots"][idx]["state"]="journal_review"
                    changed=True
            require_current()
            if changed:
                validate(doc,fingerprint=fingerprint,count=len(rows))
                persist()
            require_current()
        return {"schema":1,"mode":"development_request_campaign_watch",
                "attempts_this_run":attempted,"total_attempts":doc["steps"],
                "slots":[{"slot":i+1,"state":s["state"],"ticks":s["ticks"]} for i,s in enumerate(doc["slots"])],
                "all_slots_held":all(s["state"] in TERMINAL for s in doc["slots"]),
                "dispatch_allowed":False,"retry_allowed":False,"exit_confirmed":False,
                "claim_mutation_allowed":False,"production_hold":True}
