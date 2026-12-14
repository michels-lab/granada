"""Observe an existing native request under its exact published package claim.

No native mutation or retry. A missing or changed authority proof durably holds
the journal rather than degrading to an unbound observer.
"""
from __future__ import annotations

import hashlib
import json
import socket
import subprocess
from datetime import datetime, timezone

from . import orca_task_binding as binding, orca_request_watch as journal
from . import orca_request_receipt as native, master_bridge as bridge
from .supervisor import LAB, SupervisorError


def _hold():
    return ({"request_state":"unverifiable","direct_liveness":"unverifiable",
             "request_binding_observed":False,"dispatch_allowed":False,
             "exit_confirmed":False,"retry_allowed":False,"authority_hold":True},None)


def watch(authority, contract, claim, selector, path, *, ticks=6, interval=30,
          hostname=None, observer=None, sleep=None, sample_token=None, expected_snapshot=None):
    binding._validate(contract,claim)
    selector=native.validate_selector(selector)
    host=(hostname or socket.gethostname()).casefold()
    if host!=LAB:
        raise SupervisorError("bound watch must run on lab")
    expected=binding.task_spec(contract,claim)
    context=hashlib.sha256(json.dumps(claim,sort_keys=True,separators=(",",":"),
                                      ensure_ascii=False).encode("utf-8")).hexdigest()
    observer=observer or native.observe

    def observe(selected):
        try:
            before=binding._authority_check(authority,contract,claim)
            opening=datetime.now(timezone.utc).replace(microsecond=0)
            report,dispatch=observer(selected,hostname=host,_private=True,
                                     expected_spec=expected)
            closing=datetime.now(timezone.utc)
            after=binding._authority_check(authority,contract,claim)
        except (OSError,ValueError,TypeError,RuntimeError,RecursionError,subprocess.SubprocessError):
            return _hold()
        if before!=after or not isinstance(report,dict):
            return _hold()
        if native.transient_transport_only(report,opening,closing):
            return native.uncertain_sample() if dispatch is None else _hold()
        if report.get("request_binding_observed") is True or report.get("request_state") in ("completed","pending_accepted"):
            if not native.fresh_bound_projection(report,opening,closing):
                return _hold()
        return report,dispatch

    result=journal.watch(selector,path,ticks=ticks,interval=interval,observer=observe,
                         sleep=sleep,hostname=host,binding_context=context,
                         sample_token=sample_token,expected_snapshot=expected_snapshot)
    return {**result,"mode":"development_bound_request_watch",
            "contract_sha256":contract.digest,"authenticity_verified":False,
            "contract_authority_required_each_tick":True}
