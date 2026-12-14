"""Persistent, bounded observer for one existing Orca mutation.

Never dispatch, replay, stop, release, or mutate master. Operator-private
state contains only a random salt, keyed identity hashes and safe summaries.
Run explicitly on the lab, not in the legacy production engine.
"""
from __future__ import annotations

import hashlib
import copy
import hmac
import json
import secrets
import socket
import time
from datetime import datetime, timezone
from pathlib import Path

from . import orca_request_receipt as receipt, strict_json
from .store import EngineLock, save_json, retain_state, verify_retained_state, _json_bytes
from .supervisor import LAB, SupervisorError
from .util import iso

MAX_TICKS = 60
MAX_JOURNAL = 128_000
MAX_HISTORY = 24
STATES = {"unverifiable", "absent", "pending", "pending_accepted", "completed"}
LIVENESS = {"unverifiable", "live", "exit_reported_not_authorized"}


def digest(salt, data):
    return hmac.new(bytes.fromhex(salt), data.encode("utf-8"), hashlib.sha256).hexdigest()


def _selector_digest(salt, selector):
    return digest(salt, json.dumps(selector,sort_keys=True,separators=(",",":")))


def snapshot_digest(doc):
    return hashlib.sha256(json.dumps(doc,sort_keys=True,separators=(",",":"),
                                    ensure_ascii=False,allow_nan=False).encode("utf-8")).hexdigest()


def sample_commit(doc):
    """Structural commitment to the exact saved sample, not authentication."""
    payload = copy.deepcopy(doc)
    payload["history"][-1].pop("sample_commit", None)
    return snapshot_digest(payload)


def seal_sample(doc, token, baseline):
    if not _hash(token) or not _hash(baseline) or not doc.get("history"):
        raise SupervisorError("invalid campaign sample seal")
    row = doc["history"][-1]
    if any(k in row for k in ("sample_token","sample_baseline","sample_commit")):
        raise SupervisorError("campaign sample already sealed")
    row["sample_token"] = token
    row["sample_baseline"] = baseline
    row["sample_commit"] = sample_commit(doc)


def _hash(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _read(path, selector, *, with_raw=False, with_custody=False):
    try:
        retained = retain_state(path, MAX_JOURNAL)
        raw = retained[0]
    except (OSError, ValueError) as exc:
        raise SupervisorError("unsafe or changed watch journal; preserve for review") from exc
    if raw is None:
        salt = secrets.token_hex(32)
        doc = {"schema":1,"salt":salt,"selector_digest":_selector_digest(salt,selector),
               "dispatch_digest":None,"ticks":0,"history":[],"quarantined":False,
               "completed_seen":False,"exit_seen":False}
        _require_watch_custody(path, retained, "before observation")
        return (doc, retained) if with_custody else (doc, raw) if with_raw else doc
    doc = strict_json.loads(raw.decode("utf-8"))
    # No migration of a legacy journal without the irreversible completion
    # marker; derive it from history only if the history has never truncated.
    if isinstance(doc,dict) and "completed_seen" not in doc and type(doc.get("ticks")) is int and doc["ticks"] <= MAX_HISTORY:
        history = doc.get("history")
        if isinstance(history,list) and all(isinstance(r,dict) for r in history):
            doc["completed_seen"] = any(r.get("state")=="completed" and r.get("binding") is True
                                        and r.get("status")!="identity_conflict" for r in history)
    # An observed exit is an irreversible review hold; truncated legacy
    # history cannot establish that an exit was never observed.
    if isinstance(doc,dict) and "exit_seen" not in doc and type(doc.get("ticks")) is int and doc["ticks"] <= MAX_HISTORY:
        history = doc.get("history")
        if isinstance(history,list) and all(isinstance(r,dict) for r in history):
            doc["exit_seen"] = any(r.get("status")=="exit_review_required" for r in history)
    doc = validate(doc, selector=selector)
    _require_watch_custody(path, retained, "before observation")
    return (doc, retained) if with_custody else (doc, raw) if with_raw else doc


def _require_watch_custody(path, retained, boundary):
    try:
        verify_retained_state(path, MAX_JOURNAL, retained)
    except (OSError, ValueError, TypeError) as exc:
        raise SupervisorError("watch preimage changed " + boundary + "; preserve journal") from exc


def request_regression(state, bound, *, dispatch_seen, completed_seen,
                       pending_exit_seen=False,liveness=None):
    """Shared irreversible transition rule for recording, replay and recovery."""
    return ((bound and state == "pending_accepted" and completed_seen)
            or (not bound and state in ("absent", "pending") and dispatch_seen)
            or (pending_exit_seen and bound and liveness=="live"))


def validate(doc, *, selector=None):
    """Shared structural validation. Without selector, no identity proof."""
    fields = {"schema","salt","selector_digest","dispatch_digest","ticks","history",
              "quarantined","completed_seen","exit_seen"}
    if (not isinstance(doc,dict) or not fields.issubset(doc)
            or set(doc)-fields-{"custody_digest","pending_exit_tick"}
            or ("custody_digest" in doc and (not _hash(doc["custody_digest"])
                                               or doc.get("dispatch_digest") is None))
            or type(doc["schema"]) is not int
            or doc["schema"] != 1 or not _hash(doc["salt"]) or not _hash(doc["selector_digest"])
            or (doc["dispatch_digest"] is not None and not _hash(doc["dispatch_digest"]))
            or type(doc["ticks"]) is not int or not 0 <= doc["ticks"] <= 10**9
            or type(doc["quarantined"]) is not bool or type(doc["completed_seen"]) is not bool
            or type(doc["exit_seen"]) is not bool
            or ("pending_exit_tick" in doc and
                (type(doc["pending_exit_tick"]) is not int
                 or not 1<=doc["pending_exit_tick"]<=doc["ticks"]
                 or doc["dispatch_digest"] is None))
            or ((doc["completed_seen"] or doc["exit_seen"]) and doc["dispatch_digest"] is None)
            or not isinstance(doc["history"],list)
            or len(doc["history"]) != min(doc["ticks"],MAX_HISTORY)):
        raise SupervisorError("invalid watch journal; preserve for review")
    if selector is not None and not hmac.compare_digest(doc["selector_digest"], _selector_digest(doc["salt"],selector)):
        raise SupervisorError("watch selector changed; preserve existing journal")
    previous = None
    terminal = False
    completed_in_history = False
    correlated_in_history = False
    retained_pending = False
    pending_exit=doc.get("pending_exit_tick")
    for i,row in enumerate(doc["history"],doc["ticks"]-len(doc["history"])+1):
        if (terminal or not isinstance(row,dict) or set(row) not in ({"tick","at","state","liveness","binding","status"},
                                  {"tick","at","state","liveness","binding","status","sample_token"},
                                  {"tick","at","state","liveness","binding","status","sample_token","sample_baseline","sample_commit"})
                or any(k in row and not _hash(row[k]) for k in ("sample_token","sample_baseline","sample_commit"))
                or type(row["tick"]) is not int or row["tick"] != i
                or not isinstance(row["state"],str) or row["state"] not in STATES
                or not isinstance(row["liveness"],str) or row["liveness"] not in LIVENESS
                or type(row["binding"]) is not bool or row["status"] not in
                ("correlated","review_required","identity_conflict","exit_review_required",
                 "authority_review_required","exit_pending_completion")):
            raise SupervisorError("invalid watch history")
        moment = _timestamp(row["at"])
        if previous is not None and moment < previous:
            raise SupervisorError("watch history clock regression")
        previous = moment
        status, state, live, bound = row["status"], row["state"], row["liveness"], row["binding"]
        if not bound and live!="unverifiable":
            raise SupervisorError("unbound liveness in durable history")
        if bound and (state not in ("completed","pending_accepted") or live == "unverifiable"
                      or doc["dispatch_digest"] is None):
            raise SupervisorError("contradictory bound watch history")
        if (status == "correlated" and (not bound or live != "live")
                or status == "exit_review_required" and (not bound or live != "exit_reported_not_authorized"
                    or (pending_exit is not None and state!="completed"))
                or status == "exit_pending_completion" and
                    (not bound or state!="pending_accepted" or live!="exit_reported_not_authorized"
                     or pending_exit is None or i<pending_exit)
                or (i==pending_exit and status!="exit_pending_completion")
                or status == "authority_review_required" and (bound or state != "unverifiable" or live != "unverifiable")
                or status == "review_required" and bound):
            raise SupervisorError("contradictory observation history")
        # Reconstruct the same irreversible transitions enforced by _record.
        # A correlated regression cannot be restored as ordinary progress.
        if status != "identity_conflict":
            if request_regression(state,bound,dispatch_seen=correlated_in_history,
                                  completed_seen=completed_in_history,
                                  pending_exit_seen=pending_exit is not None and i>pending_exit,
                                  liveness=live):
                raise SupervisorError("watch request state regressed without quarantine")
            if bound:
                correlated_in_history = True
                completed_in_history |= state == "completed"
                retained_pending |= state == "pending_accepted"
        terminal = status in ("identity_conflict","exit_review_required","authority_review_required")
    if doc["history"]:
        last_row = doc["history"][-1]
        if "sample_commit" in last_row and not hmac.compare_digest(last_row["sample_commit"], sample_commit(doc)):
            raise SupervisorError("latest campaign sample seal mismatch")
        last = last_row["status"]
        if (doc["quarantined"] != (last in ("identity_conflict","authority_review_required"))
                or doc["exit_seen"] != (last == "exit_review_required")):
            raise SupervisorError("terminal watch marker disagrees with history")
    elif doc["quarantined"] or doc["exit_seen"] or doc["completed_seen"] or doc["dispatch_digest"]:
        raise SupervisorError("empty watch has durable observation markers")
    # With the entire history retained, a durable dispatch must have been
    # established by a non-conflicting bound observation. With a truncated
    # history lacking such an observation, the anchor necessarily predates
    # the suffix: an ordinary absent/pending row cannot follow it.
    if doc["dispatch_digest"] is not None and not correlated_in_history:
        if doc["ticks"] <= MAX_HISTORY:
            raise SupervisorError("dispatch anchor lacks establishing observation")
        if any(row["status"] != "identity_conflict"
               and request_regression(row["state"], row["binding"],
                                      dispatch_seen=True, completed_seen=doc["completed_seen"])
               for row in doc["history"]):
            raise SupervisorError("watch lost bound request without quarantine")
    completed=completed_in_history
    if doc["completed_seen"] and not completed and retained_pending:
        # The only possible completion is before this truncated history.
        raise SupervisorError("watch request state regressed after retained completion")
    if doc["completed_seen"] and not completed and any(
            not row["binding"] and row["state"] in ("absent","pending")
            and row["status"]!="identity_conflict" for row in doc["history"]):
        raise SupervisorError("watch lost completed request without quarantine")
    if completed and not doc["completed_seen"] or (doc["ticks"]<=MAX_HISTORY and doc["completed_seen"]!=completed):
        raise SupervisorError("completion marker disagrees with retained history")
    if any(r["status"]=="authority_review_required" for r in doc["history"]) and not doc["quarantined"]:
        raise SupervisorError("authority quarantine marker missing")
    if any(r["status"]=="exit_review_required" for r in doc["history"]) and not doc["exit_seen"]:
        raise SupervisorError("exit review marker missing")
    return doc


def _timestamp(value):
    if not isinstance(value,str):
        raise SupervisorError("invalid watch timestamp")
    try:
        moment = datetime.fromisoformat(value.replace("Z","+00:00"))
    except (ValueError,OverflowError) as exc:
        raise SupervisorError("invalid watch timestamp") from exc
    if moment.tzinfo is None:
        raise SupervisorError("watch timezone required")
    return moment


def _record(doc, report, dispatch):
    if not isinstance(report,dict) or type(report.get("request_binding_observed")) is not bool:
        raise SupervisorError("invalid observation shape")
    stamp = iso()
    if doc["history"] and _timestamp(stamp) < _timestamp(doc["history"][-1]["at"]):
        raise SupervisorError("watch clock rollback; preserve journal")
    if doc["ticks"] >= 10**9:
        raise SupervisorError("watch counter exhausted")
    state, live = report.get("request_state"),report.get("direct_liveness")
    bound = report.get("request_binding_observed") is True
    if (not isinstance(state,str) or state not in STATES or not isinstance(live,str) or live not in LIVENESS or
            report.get("dispatch_allowed") is not False or report.get("exit_confirmed") is not False
            or report.get("retry_allowed") is not False or (bound and (
                state not in ("completed","pending_accepted") or not isinstance(dispatch,str)
                or not receipt.orca.DISPATCH_ID.fullmatch(dispatch)
                or live == "unverifiable")) or (not bound and dispatch is not None)):
        raise SupervisorError("invalid observation; journal preserved")
    # Direct diagnostics from a contradictory native report are not a
    # correlated liveness observation. Keep the request state, not its verdict.
    if not bound:
        live="unverifiable"
    status = "correlated" if bound else "review_required"
    custody = report.get("custody")
    private_identity = report.get("_custody_identity")
    if ((custody is not None and not receipt.orca_custody.valid_report(custody))
            or (private_identity is not None and (not bound or not _hash(private_identity)
                                                  or custody is None or custody["status"] == "contradictory"))):
        raise SupervisorError("invalid custody observation; journal preserved")
    if report.get("authority_hold") is True:
        if bound or dispatch is not None or state!="unverifiable" or live!="unverifiable":
            raise SupervisorError("invalid authority hold observation")
        doc["quarantined"] = True
        status = "authority_review_required"
    elif custody is not None and custody["status"] == "contradictory":
        if bound:
            raise SupervisorError("contradictory custody cannot be bound")
        doc["quarantined"] = True
        status = "identity_conflict"
    elif bound:
        ident = digest(doc["salt"], dispatch)
        custody_ident = digest(doc["salt"], private_identity) if private_identity is not None else None
        if (doc["dispatch_digest"] not in (None,ident)
                or request_regression(state,bound,dispatch_seen=doc["dispatch_digest"] is not None,
                                      completed_seen=doc["completed_seen"],
                                      pending_exit_seen="pending_exit_tick" in doc,liveness=live)
                or (doc.get("custody_digest") is not None and doc["custody_digest"] != custody_ident)):
            doc["quarantined"] = True
            status = "identity_conflict"
        else:
            doc["dispatch_digest"] = ident
            if custody_ident is not None:
                doc["custody_digest"] = custody_ident
            doc["completed_seen"] = doc["completed_seen"] or state=="completed"
            if live=="exit_reported_not_authorized":
                # A durable accepted checkpoint can precede the completed
                # mutation receipt, even if the worker already exited.
                # Preserve that exit observation, continue read-only polls
                # and never reinterpret the same identity as live again.
                if state=="pending_accepted":
                    doc.setdefault("pending_exit_tick",doc["ticks"]+1)
                    status="exit_pending_completion"
                else:
                    status="exit_review_required"
                    doc["exit_seen"]=True
    elif request_regression(state, bound, dispatch_seen=doc["dispatch_digest"] is not None,
                            completed_seen=doc["completed_seen"]):
        # A durable accepted or completed request regressed or was pruned. Never forget
        # the earlier identity or authorize a new request.
        doc["quarantined"] = True
        status = "identity_conflict"
    doc["ticks"] += 1
    row = {"tick":doc["ticks"],"at":stamp,"state":state,"liveness":live,
           "binding":bound,"status":status}
    doc["history"] = (doc["history"]+[row])[-MAX_HISTORY:]
    return row


def _retained_result_preimage(path, watch_raw):
    """An immutable result prevents recreation or advancement of its watch.

    Run under the existing request-watch owner guard. An orphan, unsafe or
    mismatched result is evidence to preserve, never permission to resample.
    Non-package and campaign-slot journals keep their independent domains.
    """
    from .runtime_journals import WATCH, RESULT
    if path.name != WATCH:
        return None
    from . import package_result_evidence as evidence
    try:
        result_path = path.with_name(RESULT)
        retained = retain_state(result_path, evidence.MAX_BYTES)
        if retained[0] is not None:
            evidence.validate_bytes(retained[0], watch_raw)
        verify_retained_state(result_path, evidence.MAX_BYTES, retained)
        return retained
    except (OSError, ValueError, TypeError, RuntimeError, RecursionError) as exc:
        raise SupervisorError("retained package result/watch pair unsafe or missing; preserve for review") from exc


def result_present(retained):
    """Distinguish absent canonical member from an inapplicable sibling."""
    return retained is not None and retained[0] is not None


def _require_result_custody(path, watch_raw, baseline, *, boundary="during watch"):
    if baseline is None:
        return
    from .runtime_journals import RESULT
    from . import package_result_evidence as evidence
    # Revalidate semantic binding as well as the independently retained
    # named result generation, including a genuinely absent result.
    _retained_result_preimage(path, watch_raw)
    try:
        verify_retained_state(path.with_name(RESULT), evidence.MAX_BYTES, baseline)
    except (OSError, ValueError) as exc:
        raise SupervisorError("retained result changed " + boundary + "; preserve journal") from exc


def watch(selector, journal, *, ticks=6, interval=30, observer=None, sleep=None, hostname=None, binding_context=None,
          sample_token=None, expected_snapshot=None):
    selector = receipt.validate_selector(selector)
    host = (hostname or socket.gethostname()).casefold()
    if host != LAB:
        raise SupervisorError("request watch must run on lab")
    if type(ticks) is not int or not 1 <= ticks <= MAX_TICKS or type(interval) is not int or not 15 <= interval <= 300:
        raise SupervisorError("invalid watch budget")
    observer = observer or (lambda s: receipt.observe(s,hostname=host,_private=True))
    sleep = sleep or time.sleep
    if (sample_token is not None and (not _hash(sample_token) or not _hash(expected_snapshot)
                                      or ticks!=1 or binding_context is None)) or (sample_token is None and expected_snapshot is not None):
        raise SupervisorError("invalid campaign sample intent")
    if binding_context is not None and not _hash(binding_context):
        raise SupervisorError("invalid watch binding context")
    identity = selector if binding_context is None else {"selector":selector,"binding":binding_context}
    path = Path(journal)
    from .runtime_journals import require_writable
    require_writable(path)
    if path.is_symlink():
        raise SupervisorError("unsafe watch journal")
    path = path.resolve()
    # Dedicated lock file separate from atomic state file, one observer at a
    # time. Do not delete state on interrupt or after a stopped observation.
    with EngineLock(path.with_name(path.name+".owner")):
        doc, baseline = _read(path,identity,with_custody=True)
        result_baseline = _retained_result_preimage(path, baseline[0])
        if sample_token is not None and snapshot_digest(doc if baseline[0] is not None else None)!=expected_snapshot:
            raise SupervisorError("campaign sample baseline changed before observation")
        count = 0
        if not doc["quarantined"] and not doc["exit_seen"]:
            for i in range(ticks):
                _require_watch_custody(path, baseline, "before observation")
                _require_result_custody(path, baseline[0], result_baseline)
                if doc["history"] and _timestamp(iso()) < _timestamp(doc["history"][-1]["at"]):
                    raise SupervisorError("watch clock rollback; preserve journal")
                if doc["ticks"] >= 10**9:
                    raise SupervisorError("watch counter exhausted")
                opening = _timestamp(iso())
                try:
                    report, dispatch = observer(selector)
                except (OSError,ValueError,TypeError,RuntimeError):
                    report = {"request_state":"unverifiable","direct_liveness":"unverifiable",
                              "request_binding_observed":False,"dispatch_allowed":False,
                              "exit_confirmed":False,"retry_allowed":False}
                    dispatch = None
                if isinstance(report,dict) and "capture_started_at" in report:
                    closing = _timestamp(iso())
                    if not receipt.fresh_native_window(report,opening,closing):
                        raise SupervisorError("native receipt outside watch observation window; preserve journal")
                    if (report.get("request_binding_observed") is True
                            and not receipt.fresh_bound_projection(report,opening,closing,
                                                                  require_spec=binding_context is not None)):
                        raise SupervisorError("native receipt projection invalid; preserve journal")
                    if receipt.transient_transport_only(report,opening,closing):
                        if dispatch is not None:
                            raise SupervisorError("uncertain transport returned dispatch identity")
                        report,dispatch=receipt.uncertain_sample()
                row = _record(doc,report,dispatch)
                if sample_token is not None:
                    seal_sample(doc,sample_token,expected_snapshot)
                validate(doc,selector=identity)
                _require_result_custody(path, baseline[0], result_baseline)
                baseline = save_json(path, doc, expected_retained=baseline, max_bytes=MAX_JOURNAL)
                count += 1
                if row["status"] in ("identity_conflict","exit_review_required","authority_review_required"):
                    break
                if i+1 < ticks:
                    sleep(interval)
        _require_watch_custody(path, baseline, "before return")
        _require_result_custody(path, baseline[0], result_baseline)
        _require_watch_custody(path, baseline, "before return")
        return {"schema":1,"mode":"development_request_watch","ticks_this_run":count,
                "total_ticks":doc["ticks"],"last":doc["history"][-1] if doc["history"] else None,
                "identity_quarantined":doc["quarantined"],"exit_review_required":doc["exit_seen"],
                "exit_observed_awaiting_request_completion":("pending_exit_tick" in doc
                    and not doc["exit_seen"] and not doc["quarantined"]),
                "public_custody_anchor_present":doc.get("custody_digest") is not None,
                "dispatch_allowed":False,"retry_allowed":False,"exit_confirmed":False,
                "claim_mutation_allowed":False,"production_hold":True}
