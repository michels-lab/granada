"""Single-shot managed offline checkpoint scheduling, never an OS scheduler.

An explicit plan, durable intent and final receipt are stored in the private
vault. A pending intent is never retried automatically. No worker, provider,
Git publication, scheduler registration or background process is started.
"""
import copy
import json
import os
import tempfile
import re
import time
import uuid
from pathlib import Path

from . import config as cfg, recovery_profile as profile, state_recovery as r
from .store import save_json, try_file_lock

RECORD = ".checkpoint-schedule.json"
WITNESS = ".checkpoint-schedule-witness.json"
SEAL = ".checkpoint-schedule-seal.json"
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


def _witness_path(config):
    # State-side copy is deliberately outside the vault generation payload:
    # a final receipt references an already published archive.
    return _binding_path(config).with_name(WITNESS)


def _read_record(path, config):
    raw = r._raw(path, 8192)
    doc = validate(r._json(raw))
    if doc["profile"] != r._profile(config) or doc["config_sha256"] != _digest(config):
        _fail("checkpoint schedule profile or configuration changed")
    if validate_binding(r._json(r._raw(_binding_path(config), 2048))) != _binding(doc):
        _fail("checkpoint schedule binding missing or changed")
    return raw, doc


def _seal(raw, doc):
    return {"schema": 1, "product": r.PRODUCT, "profile": doc["profile"],
            "schedule_id": doc["schedule_id"], "record_sha256": r._hash(raw)}


def _verify_seal(directory, raw, doc):
    evidence = r._json(r._raw(directory / SEAL, 2048))
    if (not isinstance(evidence, dict) or type(evidence.get("schema")) is not int
            or evidence != _seal(raw, doc)):
        _fail("checkpoint metadata seal missing or changed; independent review required")


def _read(directory, config):
    witness = _witness_path(config)
    raw, doc = _read_record(witness, config)
    primary, _ = _read_record(directory / RECORD, config)
    _verify_seal(directory, raw, doc)
    if (primary != raw or r._raw(witness, 8192) != raw
            or r._raw(directory / RECORD, 8192) != raw):
        _fail("checkpoint metadata copies diverged; independent review required")
    _verify_seal(directory, raw, doc)
    return doc


def _write(directory, config, doc):
    """Publish witness, primary, then seal; no effect until all three agree.

    Any interrupted publication or one-copy rollback holds the schedule.
    The separate seal is not an authenticity claim or proof against a rollback
    of every copy. Missing witnesses or seals are never silently rebuilt.
    """
    validate(doc)
    save_json(_witness_path(config), doc)
    save_json(directory / RECORD, doc)
    raw, observed = _read_record(_witness_path(config), config)
    if observed != doc or r._raw(directory / RECORD, 8192) != raw:
        _fail("checkpoint metadata copies could not be verified")
    save_json(directory / SEAL, _seal(raw, doc))
    if _read(directory, config) != doc:
        _fail("checkpoint metadata publication could not be verified")


def retention_baseline(root, config, directory, previous):
    """Called with vault guard already held; preserve unresolved baseline bytes."""
    if not config.get("managed_recovery"):
        return None
    if not any(_exists(path) for path in (directory / RECORD, _binding_path(config), _witness_path(config), directory / SEAL)):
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
        if not any(_exists(item) for item in (path, _binding_path(config), _witness_path(config), directory / SEAL)):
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
        if (any(_exists(item) for item in (path, _binding_path(config), _witness_path(config), directory / SEAL))
                or r.SCHEDULE_BINDING in r._latest(directory, r._profile(config))):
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
        _write(directory, config, doc)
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
    _write(directory, config, updated)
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
        _write(directory, config, doc)
        try:
            report = r._checkpoint_locked(root, config, locked, state)
            evidence = _archive(locked, config, schedule_doc=doc)
            if evidence["generation"] != report["generation"] or _bound(root, config) != locked:
                _fail("checkpoint/configuration changed before receipt")
            finished = _finish(directory, config, doc, evidence, "checkpoint_returned", _clock(now))
        except (OSError, ValueError, RuntimeError, TypeError, RecursionError):
            try:
                if _read(directory, config) == doc:
                    return _report("schedule_pending_review", doc)
            except (OSError, ValueError, RuntimeError, TypeError, RecursionError):
                pass
            return _report("schedule_invalid")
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


def _missing_primary_evidence(root, config, directory, schedule_id):
    """Only the first-written state-side witness can recover a missing copy."""
    target = directory / RECORD
    if _exists(target):
        _fail("primary exists; preserve divergent or corrupt copies for independent review")
    raw, doc = _read_record(_witness_path(config), config)
    _verify_seal(directory, raw, doc)
    if doc["schedule_id"] != schedule_id:
        _fail("schedule identity mismatch")
    evidence = _archive(directory, config, schedule_doc=doc)
    intent = doc["pending"]
    if intent is not None:
        baseline = directory / intent["generation"]
        r._decode(baseline, r._profile(config))
        if (evidence["generation"] < intent["generation"]
                or r._hash(r._raw(baseline, r.MAX_ARCHIVE)) != intent["archive_sha256"]):
            _fail("pending metadata baseline missing, changed or regressed")
    if (_bound(root, config) != directory or _exists(target)
            or _read_record(_witness_path(config), config) != (raw, doc)
            or _archive(directory, config, schedule_doc=doc) != evidence):
        _fail("metadata recovery evidence changed during review")
    _verify_seal(directory, raw, doc)
    return raw, doc, {**evidence, "record_sha256": r._hash(raw)}


def metadata_review(root, config, schedule_id):
    """Read-only selector; never replay a pending schedule or choose between copies."""
    directory = _bound(root, config)
    with try_file_lock(directory / LOCK), profile.operation(root, config), r.checkpoint_guards(root, config) as (locked, _state):
        _, doc, evidence = _missing_primary_evidence(root, config, locked, schedule_id)
        return {**_report("schedule_metadata_review_ready", doc), **evidence,
                "pending_intent_preserved": doc["pending"] is not None,
                "scheduled_run_proven": False}


def metadata_recover(root, config, schedule_id, generation, archive_sha256, record_sha256):
    """Restore ONLY an absent primary from the first-written witness.

    Requires explicit current review selectors. Never overwrites a primary,
    restores a generation, acknowledges an intent or starts a scheduler.
    """
    if not _generation(generation) or not _hex(archive_sha256) or not _hex(record_sha256):
        _fail("explicit generation, archive and metadata digests required")
    directory = _bound(root, config)
    with try_file_lock(directory / LOCK), profile.operation(root, config), r.checkpoint_guards(root, config) as (locked, _state):
        raw, doc, evidence = _missing_primary_evidence(root, config, locked, schedule_id)
        if evidence != {"generation": generation, "archive_sha256": archive_sha256,
                        "record_sha256": record_sha256}:
            _fail("reviewed schedule metadata changed")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", dir=locked, prefix=".schedule-recover-",
                                             suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            # No-overwrite even if a foreign writer creates the file after review.
            os.link(temporary, locked / RECORD)
            if _read(locked, config) != doc or _archive(locked, config, schedule_doc=doc) != {
                    "generation": generation, "archive_sha256": archive_sha256}:
                _fail("recovered metadata requires independent review")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return {**_report("schedule_metadata_recovered", doc),
                "pending_intent_preserved": doc["pending"] is not None,
                "scheduled_run_proven": False}
