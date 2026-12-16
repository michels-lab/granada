"""Single-shot managed offline checkpoint scheduling, never an OS scheduler.

An explicit plan, durable intent and final receipt are stored in the private
vault. A pending intent is never retried automatically. No worker, provider,
Git publication, scheduler registration or background process is started.
"""
import copy
import json
import os
import re
import time
import uuid
from itertools import islice
from pathlib import Path

from . import config as cfg, recovery_profile as profile, state_recovery as r
from .store import save_json, try_file_lock, publish_new_bytes, _read_state_bytes, _json_bytes

RECORD = ".checkpoint-schedule.json"
WITNESS = ".checkpoint-schedule-witness.json"
SEAL = ".checkpoint-schedule-seal.json"
EXPORT_RECORD = "schedule-metadata.json"
MAX_EXPORT_RECORD = 32768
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


def _metadata_paths(directory, config):
    return {"binding": (_binding_path(config), 2048),
            "witness": (_witness_path(config), 8192),
            "primary": (directory / RECORD, 8192),
            "seal": (directory / SEAL, 2048)}


def _metadata_snapshot(directory, config):
    try:
        return {key: _read_state_bytes(path, limit)
                for key, (path, limit) in _metadata_paths(directory, config).items()}
    except (OSError, ValueError) as exc:
        raise r.RecoveryError("unsafe schedule metadata; preserve originals") from exc


def _require_metadata(directory, config, expected):
    if _metadata_snapshot(directory, config) != expected:
        _fail("schedule metadata preimage changed; preserve current copies")


def _read(directory, config, *, with_raw=False):
    snapshot = _metadata_snapshot(directory, config)
    if any(raw is None for raw in snapshot.values()):
        _fail("checkpoint metadata copy missing; independent review required")
    raw = snapshot["witness"]
    doc = validate(r._json(raw))
    if doc["profile"] != r._profile(config) or doc["config_sha256"] != _digest(config):
        _fail("checkpoint schedule profile or configuration changed")
    if validate_binding(r._json(snapshot["binding"])) != _binding(doc):
        _fail("checkpoint schedule binding missing or changed")
    seal = r._json(snapshot["seal"])
    if not isinstance(seal, dict) or type(seal.get("schema")) is not int or seal != _seal(raw, doc):
        _fail("checkpoint metadata seal missing or changed; independent review required")
    if snapshot["primary"] != raw:
        _fail("checkpoint metadata copies diverged; independent review required")
    _require_metadata(directory, config, snapshot)
    return (doc, snapshot) if with_raw else doc


def _write(directory, config, doc, *, expected):
    """Publish against the original four-copy preimage, never a late reread.

    Under existing cooperative guards, fence every replacement and verify
    all copies before returning. Partial publication remains held. This is
    not a multi-file atomic transaction or a guarantee against noncooperative
    writers racing the final OS replacement.
    """
    validate(doc)
    current = dict(expected)
    paths = _metadata_paths(directory, config)
    if set(current) != set(paths):
        _fail("invalid schedule publication preimage")
    _require_metadata(directory, config, current)
    raw = _json_bytes(doc)
    creating = all(value is None for value in current.values())
    if not creating and (any(value is None for value in current.values())
                         or validate_binding(r._json(current["binding"])) != _binding(doc)):
        _fail("schedule publication cannot rebind or repair missing metadata")

    def publish(key, payload):
        _require_metadata(directory, config, current)
        path, limit = paths[key]
        encoded = _json_bytes(payload)
        if len(encoded) > limit:
            _fail("schedule metadata exceeds bound")
        save_json(path, payload, expected_raw=current[key])
        current[key] = encoded
        _require_metadata(directory, config, current)

    if creating:
        publish("binding", _binding(doc))
    publish("witness", doc)
    publish("primary", doc)
    publish("seal", _seal(raw, doc))
    if _read(directory, config, with_raw=True) != (doc, current):
        _fail("checkpoint metadata publication could not be verified")
    return current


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
    try:
        retained,info=r._retain_archive(path,r._profile(config),intent["archive_sha256"])
        r._verify_retained_archive(path,retained,info)
    except (OSError,ValueError) as exc:
        raise r.RecoveryError("pending schedule baseline missing or changed") from exc
    return path.name


def _archive(directory,config,*,current_anchor=True,schedule_doc=None,with_records=False):
    # One shared retained-chain contract with live admission and checkpoint.
    # The returned digest and records must come from the same observation.
    anchor,custody=profile.verify(Path(config["_root"]),config,directory,with_custody=True)
    paths,snapshots,generation=r._generation_chain(directory,r._profile(config),with_generation=True)
    if not paths or (current_anchor and len(paths)>r.MAX_GENERATIONS):
        _fail("generation retention requires review")
    latest=paths[-1]
    by_name={path.name:snapshot for path,snapshot in zip(paths,snapshots)}
    anchored=by_name.get(anchor["generation"])
    anchor_record=r._json(custody[directory/profile.ANCHOR][0])
    if anchored is None or anchored[2]!=anchor_record["archive_sha256"]:
        _fail("checkpoint anchor generation changed")
    if schedule_doc is not None:
        member=snapshots[-1][1].get(r.SCHEDULE_BINDING)
        if member is None or validate_binding(r._json(member)) != _binding(schedule_doc):
            _fail("schedule identity is not in the current verified generation")
        receipt = schedule_doc["receipt"]
        if receipt is not None:
            retained = directory / receipt["generation"]
            if retained in paths:
                if by_name[retained.name][2]!=receipt["archive_sha256"]:
                    _fail("schedule receipt archive changed")
            elif receipt["generation"] >= paths[0].name:
                _fail("schedule receipt archive unexpectedly missing or generation regressed")
    if current_anchor and latest.name != anchor["generation"]:
        _fail("checkpoint anchor requires review")
    profile.require_profile(custody)
    r._verify_archive_chain(directory,paths,snapshots,generation)
    profile.require_profile(custody)
    evidence={"generation":latest.name,"archive_sha256":snapshots[-1][2]}
    return (evidence,snapshots[-1][1]) if with_records else evidence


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


def _metadata_projection(directory, config):
    """A bounded, non-authoritative diagnosis of local metadata copies."""
    paths = {"primary": directory / RECORD, "binding": _binding_path(config),
             "witness": _witness_path(config), "seal": directory / SEAL}
    missing = {key for key, path in paths.items() if not _exists(path)}
    if len(missing) > 1:
        return "metadata_incomplete"
    if missing == {"primary"}:
        raw, doc = _read_record(paths["witness"], config)
        _verify_seal(directory, raw, doc)
        if _exists(paths["primary"]):
            return "metadata_changed"
        return "metadata_primary_missing_review"
    if missing:
        return "metadata_" + next(iter(missing)) + "_missing"
    _read(directory, config)
    return "metadata_consistent"


def status(root, config, *, now=None):
    """Read-only schedule projection; no archive identity or private path exposed."""
    metadata = "metadata_unverified"
    def report(state, doc=None):
        return {**_report(state, doc), "metadata_status": metadata}
    if not config.get("managed_recovery"):
        metadata = "metadata_not_configured"
        return report("schedule_not_configured")
    try:
        directory = r.vault(root, config)
        path = directory / RECORD
        if not any(_exists(item) for item in (path, _binding_path(config), _witness_path(config), directory / SEAL)):
            # An absent schedule has no scheduling authority to certify.
            # Allow an otherwise valid interrupted checkpoint/rotation to
            # retain its own independent recovery diagnosis.
            _,previous=_archive(directory,config,current_anchor=False,with_records=True)
            if r.SCHEDULE_BINDING in previous:
                metadata = "metadata_incomplete"
                return report("schedule_invalid")
            metadata = "metadata_not_configured"
            return report("schedule_not_configured")
        _bound(root, config)
        metadata = "metadata_divergent_or_invalid"
        metadata = _metadata_projection(directory, config)
        if metadata != "metadata_consistent":
            return report("schedule_invalid")
        doc, snapshot = _read(directory, config, with_raw=True)
        _require_metadata(directory, config, snapshot)
        if doc["pending"] is not None:
            return report("schedule_pending_review", doc)
        if _clock(now) < doc["last_observed"]:
            return report("schedule_clock_review", doc)
        _archive(directory, config, schedule_doc=doc)
        _require_metadata(directory, config, snapshot)
        return report("schedule_due" if _clock(now) >= doc["next_due"] else "schedule_ready", doc)
    except (OSError, ValueError, RuntimeError, TypeError, RecursionError):
        if metadata == "metadata_consistent":
            metadata = "metadata_or_archive_unverified"
        return report("schedule_invalid")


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
        snapshot = _write(directory, config, doc,
                          expected={key: None for key in _metadata_paths(directory, config)})
        # The binding itself is a durable member of the first new generation.
        # A partial creation is held by either surviving file; no silent reset.
        r._checkpoint_locked(root, config, locked, state)
        _require_metadata(directory, config, snapshot)
        return {**_report("schedule_created", doc), "schedule_id": doc["schedule_id"]}


def _select(directory, config, schedule_id, *, with_raw=False):
    doc, snapshot = _read(directory, config, with_raw=True)
    if doc["schedule_id"] != schedule_id:
        _fail("schedule identity mismatch")
    return (doc, snapshot) if with_raw else doc


def _finish(directory, config, doc, evidence, kind, now, *, expected):
    if now < doc["pending"]["started_at"]:
        _fail("clock moved backwards during checkpoint")
    updated = copy.deepcopy(doc)
    updated.update(pending=None, receipt={"kind": kind, "at": now, **evidence},
                   last_observed=now, next_due=_next_due(doc["created_at"], now, doc["interval_minutes"]))
    validate(updated)
    _write(directory, config, updated, expected=expected)
    return updated


def tick(root, config, schedule_id, *, now=None):
    directory = _bound(root, config)
    started = _clock(now)
    with try_file_lock(directory / LOCK), profile.operation(root, config), r.checkpoint_guards(root, config) as (locked, state):
        doc, snapshot = _select(directory, config, schedule_id, with_raw=True)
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
        snapshot = _write(directory, config, doc, expected=snapshot)
        try:
            _require_metadata(directory, config, snapshot)
            report = r._checkpoint_locked(root, config, locked, state)
            evidence = _archive(locked, config, schedule_doc=doc)
            if evidence["generation"] != report["generation"] or _bound(root, config) != locked:
                _fail("checkpoint/configuration changed before receipt")
            finished = _finish(directory, config, doc, evidence, "checkpoint_returned", _clock(now),
                               expected=snapshot)
        except (OSError, ValueError, RuntimeError, TypeError, RecursionError):
            try:
                if _read(directory, config, with_raw=True) == (doc, snapshot):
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
    baseline_snapshot,baseline_info=r._retain_archive(baseline,r._profile(config),intent["archive_sha256"])
    baseline_records=baseline_snapshot[1]
    latest=directory/evidence["generation"]
    latest_snapshot,latest_info=r._retain_archive(latest,r._profile(config),evidence["archive_sha256"])
    records=latest_snapshot[1]
    if not set(baseline_records).issubset(records):
        _fail("existing generation lost pending baseline members")
    r._guard_continuity(baseline_records, records)
    observed,generation=r._collect_profile(root,config,state,records,with_generation=True)
    if (observed!=records or profile._inventory(state,records,managed=True)
            or _archive(directory,config)!=evidence or _bound(root,config)!=directory):
        _fail("existing generation is not an exact current checkpoint")
    r._verify_profile_generation(root,config,state,generation)
    r._verify_retained_archive(baseline,baseline_snapshot,baseline_info)
    r._verify_retained_archive(latest,latest_snapshot,latest_info)
    return evidence


def review(root, config, schedule_id):
    """Explicit local evidence selector; no state or receipt mutation.

    Existing OS guard files may be created; no archive/record is written.
    A pending baseline must still be present and hash-identical.
    """
    directory = _bound(root, config)
    with try_file_lock(directory / LOCK), profile.operation(root, config), r.checkpoint_guards(root, config) as (locked, state):
        doc, snapshot = _select(directory, config, schedule_id, with_raw=True)
        evidence = _review_locked(root, config, locked, state, doc)
        _require_metadata(directory, config, snapshot)
        return {**_report("schedule_existing_review_ready", doc), **evidence,
                "same_as_pending_baseline": evidence["generation"] == doc["pending"]["generation"],
                "scheduled_run_proven": False}


def reconcile(root, config, schedule_id, generation, archive_sha256, *, now=None):
    """Acknowledge an independently verified existing snapshot, not a rerun."""
    directory = _bound(root, config)
    if not _generation(generation) or not _hex(archive_sha256):
        _fail("explicit generation and archive digest required")
    with try_file_lock(directory / LOCK), profile.operation(root, config), r.checkpoint_guards(root, config) as (locked, state):
        doc, snapshot = _select(directory, config, schedule_id, with_raw=True)
        evidence = _review_locked(root, config, locked, state, doc)
        if evidence != {"generation": generation, "archive_sha256": archive_sha256}:
            _fail("reviewed generation changed")
        finished = _finish(directory, config, doc, evidence, "reconciled_existing", _clock(now),
                           expected=snapshot)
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
        def recheck():
            if _missing_primary_evidence(root, config, locked, schedule_id) != (raw, doc, evidence):
                _fail("metadata recovery evidence changed before publication")
        publish_new_bytes(locked / RECORD, raw, prefix=".schedule-recover-", before_link=recheck)
        if (_read(locked, config) != doc or _archive(locked, config, schedule_doc=doc) != {
                "generation": generation, "archive_sha256": archive_sha256}):
            _fail("recovered metadata requires independent review")
        return {**_report("schedule_metadata_recovered", doc),
                "pending_intent_preserved": doc["pending"] is not None,
                "scheduled_run_proven": False}


def _independent_destination(root, config, destination):
    # Reject indirection before resolve, including Windows reparse junctions.
    path = Path(destination)
    for component in (path, *path.parents):
        if component.is_symlink() or getattr(component, "is_junction", lambda: False)():
            _fail("schedule export path contains indirection")
    dest = r._external(root, config, path)
    location = config.get("recovery_vault")
    if not isinstance(location, str) or r._overlaps(dest, r._external(root, config, location)):
        _fail("independent private schedule export location required")
    return dest


def _archive_evidence(path, doc):
    raw = r._raw(path, r.MAX_ARCHIVE)
    records = r._decode_bytes(raw, path.name, doc["profile"])
    member = records.get(r.SCHEDULE_BINDING)
    if member is None or validate_binding(r._json(member)) != _binding(doc):
        _fail("schedule export archive binding mismatch")
    return raw, records, {"generation": path.name, "archive_sha256": r._hash(raw)}


def _export_selection(root, config, directory, doc):
    anchor = _archive(directory, config, schedule_doc=doc)
    names = {anchor["generation"]}
    baseline = retention_baseline(root, config, directory, r._latest(directory, r._profile(config)))
    if baseline is not None:
        names.add(baseline)
    receipt = doc["receipt"]
    if receipt is not None and receipt["generation"] in {path.name for path in r._generations(directory)}:
        names.add(receipt["generation"])
    if any(name > anchor["generation"] for name in names):
        _fail("schedule export references a future generation")
    selected = {}
    snapshots = {}
    for name in sorted(names):
        _, records, evidence = _archive_evidence(directory / name, doc)
        selected[name] = evidence
        if name in (baseline, anchor["generation"]):
            snapshots[name] = records
    if selected[anchor["generation"]] != anchor:
        _fail("schedule export anchor changed")
    if baseline is not None:
        if selected[baseline]["archive_sha256"] != doc["pending"]["archive_sha256"]:
            _fail("schedule export pending baseline changed")
        before, after = snapshots[baseline], snapshots[anchor["generation"]]
        if not set(before).issubset(after):
            _fail("schedule export lost pending baseline members")
        r._guard_continuity(before, after)
    if receipt is not None and receipt["generation"] in selected:
        if selected[receipt["generation"]]["archive_sha256"] != receipt["archive_sha256"]:
            _fail("schedule export receipt archive changed")
    return anchor, selected


def _publish_metadata(path, payload):
    if len(payload) > MAX_EXPORT_RECORD:
        _fail("schedule export metadata exceeds bound")
    publish_new_bytes(path, payload, prefix=".schedule-export-")


def metadata_export(root, config, schedule_id, destination):
    """Export exact metadata and its referenced retained archives; no activation."""
    directory = _bound(root, config)
    dest = _independent_destination(root, config, destination)
    if _exists(dest):
        _fail("new export directory required; no overwrite")
    profile._private_directory(dest.parent)
    with try_file_lock(directory / LOCK), profile.operation(root, config), r.checkpoint_guards(root, config) as (locked, _state):
        doc = _select(locked, config, schedule_id)
        raw = r._raw(locked / RECORD, 8192)
        anchor, selected = _export_selection(root, config, locked, doc)
        if (_read(locked, config) != doc or r._raw(locked / RECORD, 8192) != raw
                or _bound(root, config) != locked
                or _export_selection(root, config, locked, doc) != (anchor, selected)):
            _fail("schedule export evidence changed")
        envelope = {"schema": 1, "product": r.PRODUCT, "record_text": raw.decode("utf-8"),
                    "seal": _seal(raw, doc), "anchor": anchor,
                    "archives": list(selected.values())}
        payload = json.dumps(envelope, sort_keys=True, ensure_ascii=True, allow_nan=False,
                             separators=(",", ":")).encode("ascii") + b"\n"
        if len(payload) > MAX_EXPORT_RECORD:
            _fail("schedule export metadata exceeds bound")
        # Reserve a new directory; incomplete exports lack the final envelope.
        dest.mkdir(mode=0o700)
        for name, expected in selected.items():
            archive, records, evidence = _archive_evidence(locked / name, doc)
            if evidence != expected:
                _fail("schedule export archive changed before copy")
            r._publish(dest, name, archive, records, doc["profile"])
        if (_read(locked, config) != doc or r._raw(locked / RECORD, 8192) != raw
                or _bound(root, config) != locked
                or _export_selection(root, config, locked, doc) != (anchor, selected)):
            _fail("schedule export source changed before publication; preserve partial export")
        _publish_metadata(dest / EXPORT_RECORD, payload)
        result = metadata_verify(root, config, dest, r._hash(payload))
        if (_read(locked, config) != doc or r._raw(locked / RECORD, 8192) != raw
                or _bound(root, config) != locked
                or _export_selection(root, config, locked, doc) != (anchor, selected)):
            _fail("schedule export source changed after publication; preserve both copies")
        return {**result, "status": "schedule_metadata_exported", "export_sha256": r._hash(payload)}


def metadata_verify(root, config, destination, expected_digest):
    """Independent historical review after loss of original state and/or vault.

    Requires an externally retained envelope digest and the original profile
    configuration identity. Does not treat a valid export as current authority.
    """
    if not _hex(expected_digest) or config.get("managed_recovery") is not True:
        _fail("explicit export digest and managed profile required")
    dest = _independent_destination(root, config, destination)
    profile._private_directory(dest)
    payload = r._raw(dest / EXPORT_RECORD, MAX_EXPORT_RECORD)
    if r._hash(payload) != expected_digest:
        _fail("schedule export digest mismatch")
    envelope = r._json(payload)
    if (not isinstance(envelope, dict) or set(envelope) != {"schema", "product", "record_text", "seal", "anchor", "archives"}
            or type(envelope["schema"]) is not int or envelope["schema"] != 1 or envelope["product"] != r.PRODUCT
            or not isinstance(envelope["record_text"], str) or not isinstance(envelope["archives"], list)
            or not 1 <= len(envelope["archives"]) <= 3):
        _fail("invalid schedule export envelope")
    raw = envelope["record_text"].encode("utf-8")
    if len(raw) > 8192:
        _fail("exported schedule record exceeds bound")
    doc = validate(r._json(raw))
    seal = envelope["seal"]
    if (not isinstance(seal, dict) or type(seal.get("schema")) is not int or seal != _seal(raw, doc)
            or doc["profile"] != r._profile(config) or doc["config_sha256"] != _digest(config)):
        _fail("exported schedule identity or seal mismatch")
    def selector(row):
        if (not isinstance(row, dict) or set(row) != {"generation", "archive_sha256"}
                or not _generation(row["generation"]) or not _hex(row["archive_sha256"])):
            _fail("invalid schedule export archive selector")
        return row["generation"]
    anchor = envelope["anchor"]
    anchor_name = selector(anchor)
    rows = {}
    for row in envelope["archives"]:
        name = selector(row)
        if name in rows:
            _fail("duplicate schedule export archive")
        rows[name] = row
    if rows.get(anchor_name) != anchor or any(name > anchor_name for name in rows):
        _fail("schedule export anchor missing or regressed")
    expected = {anchor_name}
    intent = doc["pending"]
    if intent is not None:
        expected.add(intent["generation"])
        if rows.get(intent["generation"]) != {"generation": intent["generation"], "archive_sha256": intent["archive_sha256"]}:
            _fail("schedule export pending baseline missing or changed")
    receipt = doc["receipt"]
    receipt_verified = receipt is not None and receipt["generation"] in rows
    if receipt is not None and (receipt["generation"] > anchor_name or
            receipt_verified and rows[receipt["generation"]] != {"generation": receipt["generation"], "archive_sha256": receipt["archive_sha256"]}):
        _fail("schedule export receipt archive invalid")
    if receipt_verified:
        expected.add(receipt["generation"])
    if set(rows) != expected:
        _fail("unexpected schedule export archive")
    def inventory():
        actual = set()
        for path in islice(dest.iterdir(), 5):
            if (path.is_symlink() or getattr(path, "is_junction", lambda: False)()
                    or not path.is_file()):
                _fail("unsafe schedule export inventory")
            actual.add(path.name)
        if actual != expected | {EXPORT_RECORD}:
            _fail("incomplete or unexpected schedule export inventory")
        snapshots = {}
        for name in sorted(rows):
            _, records, evidence = _archive_evidence(dest / name, doc)
            if evidence != rows[name]:
                _fail("schedule export archive digest mismatch")
            snapshots[name] = records
        if intent is not None:
            before, after = snapshots[intent["generation"]], snapshots[anchor_name]
            if not set(before).issubset(after):
                _fail("schedule export lost pending baseline members")
            r._guard_continuity(before, after)
        # The exact archive digests were compared above; avoid retaining
        # duplicate full decoded snapshots across both inventory passes.
        return tuple(sorted(snapshots))
    first = inventory()
    if inventory() != first or r._raw(dest / EXPORT_RECORD, MAX_EXPORT_RECORD) != payload:
        _fail("schedule export changed during verification")
    return {**_report("schedule_metadata_export_verified", doc),
            "verified_archives": len(rows), "pending_intent_preserved": intent is not None,
            "receipt_archive_verified": receipt_verified, "scheduled_run_proven": False,
            "current_authority_proven": False, "overwrite_allowed": False}
