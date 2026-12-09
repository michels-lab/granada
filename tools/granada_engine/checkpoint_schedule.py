"""Single-shot managed offline checkpoint scheduling, never an OS scheduler.

An explicit plan, durable intent and final receipt are stored in the private
vault. A pending intent is never retried automatically. No worker, provider,
Git publication, scheduler registration or background process is started.
"""
import copy
import json
import re
import time
import uuid
from pathlib import Path

from . import config as cfg, recovery_profile as profile, state_recovery as r
from .store import save_json, try_file_lock

RECORD = ".checkpoint-schedule.json"
LOCK = ".checkpoint-schedule.lock"
HEX = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"[0-9a-f]{32}")
MIN_INTERVAL = 15
MAX_INTERVAL = 1440
MAX_CLOCK = 4_102_444_800  # 2100-01-01 UTC, explicit bounded schema


def _fail(reason):
    raise r.RecoveryError(reason)


def _clock(now=None):
    value = int(time.time()) if now is None else now
    if type(value) is not int or not 0 <= value <= MAX_CLOCK:
        _fail("invalid schedule clock")
    return value


def _next_due(created, observed, interval_minutes):
    """Keep the original UTC cadence; skip missed intervals, never catch up."""
    period = interval_minutes * 60
    return _clock(created + ((observed - created) // period + 1) * period)


def _digest(config):
    return r._hash(json.dumps(config, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=True, allow_nan=False).encode("ascii"))


def _bound(root, config):
    if config.get("managed_recovery") is not True or cfg.validate(config):
        _fail("managed offline profile required")
    raw = config.get("_config_path")
    if not isinstance(raw, str) or not Path(raw).is_absolute():
        _fail("explicit absolute profile configuration required")
    if cfg.load(root, Path(raw)) != config:
        _fail("schedule configuration changed; independent review required")
    return r.vault(root, config)


def _generation(value):
    return isinstance(value, str) and r.NAME.fullmatch(value) is not None


def _hex(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def _identity(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def validate(doc):
    if (not isinstance(doc, dict) or set(doc) != {
            "schema", "product", "profile", "schedule_id", "config_sha256",
            "interval_minutes", "created_at", "last_observed", "next_due", "pending", "receipt"}
            or type(doc["schema"]) is not int or doc["schema"] != 1 or doc["product"] != r.PRODUCT
            or not _identity(doc["profile"]) or not _identity(doc["schedule_id"])
            or not _hex(doc["config_sha256"]) or type(doc["interval_minutes"]) is not int
            or not MIN_INTERVAL <= doc["interval_minutes"] <= MAX_INTERVAL):
        _fail("invalid checkpoint schedule record")
    created, observed, due = (_clock(doc[k]) for k in ("created_at", "last_observed", "next_due"))
    if not created <= observed < due or due != _next_due(created, observed, doc["interval_minutes"]):
        _fail("invalid schedule chronology")
    intent = doc["pending"]
    if intent is not None:
        if (not isinstance(intent, dict) or set(intent) != {"started_at", "generation", "archive_sha256"}
                or not _generation(intent["generation"]) or not _hex(intent["archive_sha256"])
                or _clock(intent["started_at"]) < due):
            _fail("invalid checkpoint intent")
    receipt = doc["receipt"]
    if receipt is not None:
        if (not isinstance(receipt, dict) or set(receipt) != {"kind", "at", "generation", "archive_sha256"}
                or receipt["kind"] not in ("checkpoint_returned", "reconciled_existing")
                or _clock(receipt["at"]) != observed or receipt["at"] < created
                or not _generation(receipt["generation"]) or not _hex(receipt["archive_sha256"])):
            _fail("invalid checkpoint receipt")
    elif observed != created:
        _fail("schedule receipt missing")
    return doc


def _binding(doc):
    return {k: doc[k] for k in ("schema", "product", "profile", "schedule_id", "config_sha256",
                                "interval_minutes", "created_at")}


def validate_binding(doc):
    if (not isinstance(doc, dict) or set(doc) != {"schema", "product", "profile", "schedule_id", "config_sha256",
                                                  "interval_minutes", "created_at"}
            or type(doc["schema"]) is not int or doc["schema"] != 1 or doc["product"] != r.PRODUCT
            or not _identity(doc["profile"]) or not _identity(doc["schedule_id"]) or not _hex(doc["config_sha256"])
            or type(doc["interval_minutes"]) is not int or not MIN_INTERVAL <= doc["interval_minutes"] <= MAX_INTERVAL):
        _fail("invalid checkpoint schedule binding")
    _clock(doc["created_at"])
    return doc


def _binding_path(config):
    return cfg.state_dir(Path(config.get("_root", ".")), config) / r.SCHEDULE_BINDING


def _exists(path):
    return path.exists() or path.is_symlink()


def _read(directory, config):
    doc = validate(r._json(r._raw(directory / RECORD, 8192)))
    if doc["profile"] != r._profile(config) or doc["config_sha256"] != _digest(config):
        _fail("checkpoint schedule profile or configuration changed")
    if validate_binding(r._json(r._raw(_binding_path(config), 2048))) != _binding(doc):
        _fail("checkpoint schedule binding missing or changed")
    return doc


def retention_baseline(root, config, directory, previous):
    """Called with vault guard already held; preserve unresolved baseline bytes."""
    if not config.get("managed_recovery"):
        return None
    if not _exists(directory / RECORD) and not _exists(_binding_path(config)):
        if r.SCHEDULE_BINDING in previous:
            _fail("previously recorded schedule missing")
        return None
    doc = _read(directory, config)
    if doc["pending"] is None:
        return None
    intent = doc["pending"]
    path = directory / intent["generation"]
    r._decode(path, r._profile(config))
    if r._hash(r._raw(path, r.MAX_ARCHIVE)) != intent["archive_sha256"]:
        _fail("pending schedule baseline missing or changed")
    return path.name


def _archive(directory, config, *, current_anchor=True, schedule_doc=None):
    anchor = profile.verify(Path(config["_root"]), config, directory)
    paths = r._generations(directory)
    if not paths or len(paths) > r.MAX_GENERATIONS:
        _fail("generation retention requires review")
    snapshots = [r._decode(path, r._profile(config)) for path in paths]
    latest = paths[-1]
    if schedule_doc is not None:
        member = snapshots[-1].get(r.SCHEDULE_BINDING)
        if member is None or validate_binding(r._json(member)) != _binding(schedule_doc):
            _fail("schedule identity is not in the current verified generation")
        receipt = schedule_doc["receipt"]
        if receipt is not None:
            retained = directory / receipt["generation"]
            if retained in paths:
                if r._hash(r._raw(retained, r.MAX_ARCHIVE)) != receipt["archive_sha256"]:
                    _fail("schedule receipt archive changed")
            elif receipt["generation"] >= paths[0].name:
                _fail("schedule receipt archive unexpectedly missing or generation regressed")
    if current_anchor and latest.name != anchor["generation"]:
        _fail("checkpoint anchor requires review")
    return {"generation": latest.name, "archive_sha256": r._hash(r._raw(latest, r.MAX_ARCHIVE))}


def _report(status, doc=None):
    result = {"status": status, "dispatch_allowed": False, "activation_allowed": False,
              "claim_mutation_allowed": False, "scheduler_installed": False,
              "os_registration_verified": False,
              "historical_only": True, "automatic_retry_allowed": False}
    if doc is not None:
        result.update(interval_minutes=doc["interval_minutes"], next_due=doc["next_due"],
                      last_observed=doc["last_observed"],
                      receipt_kind=doc["receipt"]["kind"] if doc["receipt"] else None)
    return result


def status(root, config, *, now=None):
    """Read-only schedule projection; no archive identity or private path exposed."""
    if not config.get("managed_recovery"):
        return _report("schedule_not_configured")
    try:
        directory = r.vault(root, config)
        path = directory / RECORD
        if not _exists(path) and not _exists(_binding_path(config)):
            previous = r._latest(directory, r._profile(config))
            return _report("schedule_invalid" if r.SCHEDULE_BINDING in previous else "schedule_not_configured")
        _bound(root, config)
        doc = _read(directory, config)
        if doc != _read(directory, config):
            return _report("schedule_invalid")
        if doc["pending"] is not None:
            return _report("schedule_pending_review", doc)
        if _clock(now) < doc["last_observed"]:
            return _report("schedule_clock_review", doc)
        _archive(directory, config, schedule_doc=doc)
        if doc != _read(directory, config):
            return _report("schedule_invalid")
        return _report("schedule_due" if _clock(now) >= doc["next_due"] else "schedule_ready", doc)
    except (OSError, ValueError, RuntimeError, TypeError, RecursionError):
        return _report("schedule_invalid")


def create(root, config, interval_minutes, *, now=None):
    directory = _bound(root, config)
    now = _clock(now)
    if type(interval_minutes) is not int or not MIN_INTERVAL <= interval_minutes <= MAX_INTERVAL:
        _fail("checkpoint interval must be 15..1440 minutes")
    with try_file_lock(directory / LOCK), profile.operation(root, config), r.checkpoint_guards(root, config) as (locked, state):
        path = directory / RECORD
        if _exists(path) or _exists(_binding_path(config)) or r.SCHEDULE_BINDING in r._latest(directory, r._profile(config)):
            _fail("schedule already exists or was lost; never reset pending evidence")
        if _bound(root, config) != directory:
            _fail("profile changed before schedule publication")
        _archive(directory, config)
        doc = validate({"schema": 1, "product": r.PRODUCT, "profile": r._profile(config),
                        "schedule_id": uuid.uuid4().hex, "config_sha256": _digest(config),
                        "interval_minutes": interval_minutes, "created_at": now,
                        "last_observed": now, "next_due": now + interval_minutes * 60,
                        "pending": None, "receipt": None})
        save_json(_binding_path(config), _binding(doc))
        save_json(path, doc)
        if _read(directory, config) != doc:
            _fail("schedule publication could not be verified")
        # The binding itself is a durable member of the first new generation.
        # A partial creation is held by either surviving file; no silent reset.
        r._checkpoint_locked(root, config, locked, state)
        return {**_report("schedule_created", doc), "schedule_id": doc["schedule_id"]}


def _select(directory, config, schedule_id):
    doc = _read(directory, config)
    if doc["schedule_id"] != schedule_id:
        _fail("schedule identity mismatch")
    return doc


def _finish(directory, config, doc, evidence, kind, now):
    if now < doc["pending"]["started_at"]:
        _fail("clock moved backwards during checkpoint")
    updated = copy.deepcopy(doc)
    updated.update(pending=None, receipt={"kind": kind, "at": now, **evidence},
                   last_observed=now, next_due=_next_due(doc["created_at"], now, doc["interval_minutes"]))
    validate(updated)
    save_json(directory / RECORD, updated)
    if _read(directory, config) != updated:
        _fail("checkpoint receipt could not be verified")
    return updated


def tick(root, config, schedule_id, *, now=None):
    directory = _bound(root, config)
    started = _clock(now)
    with try_file_lock(directory / LOCK), profile.operation(root, config), r.checkpoint_guards(root, config) as (locked, state):
        doc = _select(directory, config, schedule_id)
        if doc["pending"] is not None:
            return _report("schedule_pending_review", doc)
        if started < doc["last_observed"]:
            return _report("schedule_clock_review", doc)
        if started < doc["next_due"]:
            return _report("schedule_not_due", doc)
        if _bound(root, config) != locked:
            _fail("profile changed before checkpoint intent")
        baseline = _archive(locked, config, schedule_doc=doc)
        doc["pending"] = {"started_at": started, **baseline}
        validate(doc)
        save_json(directory / RECORD, doc)
        if _read(directory, config) != doc:
            _fail("schedule intent could not be verified")
        try:
            report = r._checkpoint_locked(root, config, locked, state)
            evidence = _archive(locked, config, schedule_doc=doc)
            if evidence["generation"] != report["generation"] or _bound(root, config) != locked:
                _fail("checkpoint/configuration changed before receipt")
            finished = _finish(directory, config, doc, evidence, "checkpoint_returned", _clock(now))
        except (OSError, ValueError, RuntimeError, TypeError, RecursionError):
            return _report("schedule_pending_review", doc)
        return _report("schedule_checkpoint_verified", finished)


def _review_locked(root, config, directory, state, doc):
    """Compare the preserved baseline, anchored archive and current primary."""
    intent = doc["pending"]
    if intent is None:
        _fail("no pending checkpoint intent")
    evidence = _archive(directory, config, schedule_doc=doc)
    if evidence["generation"] < intent["generation"]:
        _fail("generation regressed after pending intent")
    baseline = directory / intent["generation"]
    baseline_records = r._decode(baseline, r._profile(config))
    if r._hash(r._raw(baseline, r.MAX_ARCHIVE)) != intent["archive_sha256"]:
        _fail("pending baseline generation changed")
    records = r._decode(directory / evidence["generation"], r._profile(config))
    if not set(baseline_records).issubset(records):
        _fail("existing generation lost pending baseline members")
    r._guard_continuity(baseline_records, records)
    observed = r._collect_profile(root, config, state, records)
    if (observed != records or profile._inventory(state, records, managed=True)
            or r._collect_profile(root, config, state, records) != records
            or _archive(directory, config) != evidence or _bound(root, config) != directory):
        _fail("existing generation is not an exact current checkpoint")
    return evidence


def review(root, config, schedule_id):
    """Explicit local evidence selector; no state or receipt mutation.

    Existing OS guard files may be created; no archive/record is written.
    A pending baseline must still be present and hash-identical.
    """
    directory = _bound(root, config)
    with try_file_lock(directory / LOCK), profile.operation(root, config), r.checkpoint_guards(root, config) as (locked, state):
        doc = _select(directory, config, schedule_id)
        evidence = _review_locked(root, config, locked, state, doc)
        return {**_report("schedule_existing_review_ready", doc), **evidence,
                "same_as_pending_baseline": evidence["generation"] == doc["pending"]["generation"],
                "scheduled_run_proven": False}


def reconcile(root, config, schedule_id, generation, archive_sha256, *, now=None):
    """Acknowledge an independently verified existing snapshot, not a rerun."""
    directory = _bound(root, config)
    if not _generation(generation) or not _hex(archive_sha256):
        _fail("explicit generation and archive digest required")
    with try_file_lock(directory / LOCK), profile.operation(root, config), r.checkpoint_guards(root, config) as (locked, state):
        doc = _select(directory, config, schedule_id)
        evidence = _review_locked(root, config, locked, state, doc)
        if evidence != {"generation": generation, "archive_sha256": archive_sha256}:
            _fail("reviewed generation changed")
        finished = _finish(directory, config, doc, evidence, "reconciled_existing", _clock(now))
        return {**_report("schedule_reconciled_existing", finished), "scheduled_run_proven": False}
