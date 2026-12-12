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
        before = store._state_stat(path)
        raw = store.read_existing_bytes(path, limit)
        if not store._same_snapshot(before, store._state_stat(path)):
            raise ValueError("capture identity changed")
        report = project(decode(raw))
        if (store.read_existing_bytes(path, limit) != raw
                or not store._same_snapshot(before, store._state_stat(path))):
            raise ValueError("capture changed during review")
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        report = project(None)
        if failure is not None:
            report["findings"].append(failure)
        return report
    if fingerprint:
        return {**report, "sha256": hashlib.sha256(raw).hexdigest()}
    return report
