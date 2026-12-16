"""One bounded publication and stable offline review contract for captures.

The file fingerprint commits to independently retained bytes, not authority.
Review never mutates an input, and a changed input cannot return a verdict
or a fingerprint for a different generation.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from . import store, strict_json


def output_limit(report):
    mode = report.get("mode")
    if mode in ("development_diagnostics", "development_local_diagnostics"):
        from .orca_capture_review import MAX_CAPTURE_BYTES
        return MAX_CAPTURE_BYTES
    if mode == "development_lab_preflight":
        from .lab_evidence_review import MAX_BYTES
        return MAX_BYTES
    if mode in ("development_provider_observation", "development_local_provider_observation"):
        from .lab_provider_probe import MAX_BYTES
        return MAX_BYTES
    if mode == "development_local_observer":
        from .local_diagnostics import MAX_BYTES
        return MAX_BYTES
    return store.MAX_STATE_BYTES


def publish(path, report):
    raw = (json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    if len(raw) > output_limit(report):
        raise ValueError("capture exceeds reader byte limit")
    strict_json.loads(raw.decode("utf-8"))
    store.publish_new_bytes(Path(path), raw, prefix=".granada-capture-")


def review_snapshot(path, limit, project, *, decode=None, failure, fingerprint=True):
    path = Path(path)
    decode = decode or (lambda raw: strict_json.loads(raw.decode("utf-8")))
    try:
        retained=store.retain_state(path,limit)
        raw=retained[0]
        if raw is None:
            raise ValueError("required capture missing")
        report=project(decode(raw))
        store.verify_retained_state(path,limit,retained)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        report = project(None)
        if failure is not None:
            report["findings"].append(failure)
        return report
    if fingerprint:
        return {**report, "sha256": hashlib.sha256(raw).hexdigest()}
    return report
