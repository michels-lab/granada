"""Verified local recovery generations, deliberately unable to activate state.

Explicit private vault outside checkout/state/worktrees. Snapshots are bounded,
validated, and published only when quiescent. Restore creates a quarantined
review directory; no overwrite, replay, claim release, provider or worker.
"""
from __future__ import annotations

from contextlib import contextmanager
import base64
import binascii
import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import config as cfg, control, ledger, queue, sessions, strict_json, runtime_journals, external_journals
from .store import (MAX_STATE_BYTES, save_json, try_file_lock, _state_stat,
                    _same_snapshot, _same_file, _read_state_bytes, publish_new_bytes)
from .util import iso, redact

PRODUCT = "michels-lab/granada"
VERSION = 1
MAX_GENERATIONS = 3
MAX_INTERRUPTED_STAGING = 3
MAX_FILES = 512
MAX_PAYLOAD = 24_000_000
MAX_ARCHIVE = 34_000_000
REVIEW_MARKER = ".granada-recovery-review.json"
NAME = re.compile(r"generation-[0-9]{8}T[0-9]{12}Z-[0-9a-f]{32}\.json")
SESSION = re.compile(r"sessions/[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\.json")
SCHEDULE_BINDING = ".checkpoint-schedule-binding.json"
CORE = ("ledger.json", "queue.json", "state.json", "control.json", "progress.jsonl", SCHEDULE_BINDING)
SECRET_KEYS = {"token", "password", "api_key", "apikey", "authorization",
               "cookie", "secret", "credentials", "access_token", "refresh_token"}


class RecoveryError(cfg.ConfigError):
    """Preserve originals; a recovery operation could not be proved safe."""


def _overlaps(a, b):
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


def _external(root, config, value, *, protect_sources=True):
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or any(
            part.is_symlink() or getattr(part, "is_junction", lambda: False)()
            for part in (path, *path.parents)):
        raise RecoveryError("absolute private recovery path without indirection required")
    resolved = path.resolve()
    protected = (Path(root).resolve(), cfg.state_dir(root, config),
                 cfg.worktree_root(root, config).resolve())
    if protect_sources:
        protected += tuple(Path(row["path"]).resolve() for row in external_journals.specs(config))
    if any(_overlaps(resolved, p) for p in protected):
        raise RecoveryError("recovery location overlaps checkout, state or worktrees")
    return resolved


def _profile(config):
    value = config.get("recovery_profile_id")
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise RecoveryError("stable recovery_profile_id required")
    return value


def vault(root, config):
    _profile(config)
    value = config.get("recovery_vault")
    if not isinstance(value, str) or not value:
        raise RecoveryError("configure an independent absolute recovery_vault first")
    path = _external(root, config, value)
    if not path.is_dir():
        raise RecoveryError("private recovery vault must already exist")
    if os.name != "nt" and path.stat().st_mode & 0o077:
        raise RecoveryError("recovery vault must be owner-private (0700)")
    return path


def _raw(path, limit):
    # Every recovery consumer, including profile anchors, review markers and
    # runtime journals, must bind bytes to the actual open single-link file.
    try:
        data = _read_state_bytes(path, limit)
        if data is None:
            raise ValueError("missing record")
        return data
    except (OSError, ValueError) as exc:
        raise RecoveryError("missing or unsafe recovery record; preserve originals") from exc


def _independent_raw(path, limit):
    """Reject aliased or changing records before treating them as independent."""
    try:
        before = _state_stat(path)
        if before is None:
            raise ValueError("missing record")
        raw = _raw(path, limit)
        if not _same_snapshot(before, _state_stat(path)):
            raise ValueError("record identity or metadata changed")
        return raw
    except (OSError, ValueError) as exc:
        raise RecoveryError("missing, aliased or changing recovery record; preserve originals") from exc


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _json(data):
    try:
        return strict_json.loads(data.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise RecoveryError("malformed recovery JSON") from exc


def _safe_name(name):
    if not isinstance(name, str):
        return False
    if name in CORE or name in runtime_journals.NAMES or external_journals.member(name):
        return True
    if not SESSION.fullmatch(name) or ".." in name:
        return False
    stem = Path(name).stem
    return not re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", stem.split(".")[0])


def _no_secrets(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key.casefold().replace("-", "_") in SECRET_KEYS and item not in (None, ""):
                raise RecoveryError("credential or active lease token; checkpoint held")
            _no_secrets(item)
    elif isinstance(value, list):
        for item in value:
            _no_secrets(item)
    elif isinstance(value, str):
        if redact(value, len(value) + 1) != value:
            raise RecoveryError("credential-shaped state; checkpoint held")


def validate_progress(data):
    if data and not data.endswith(b"\n"):
        raise RecoveryError("partial progress journal; preserve original")
    rows = []
    for line in data.splitlines():
        row = _json(line)
        if not isinstance(row, dict) or not isinstance(row.get("event"), str):
            raise RecoveryError("invalid progress journal row")
        _no_secrets(row)
        rows.append(row)
    return rows


def _validate_files(records, *, legacy_queue=False):
    if not records or len(records) > MAX_FILES or not any(k in records for k in ("ledger.json", "queue.json")):
        raise RecoveryError("no initialized ledger/queue inventory to preserve")
    if sum(map(len, records.values())) > MAX_PAYLOAD:
        raise RecoveryError("recovery inventory exceeds total size bound")
    seen = set()
    docs = {}
    for name, data in records.items():
        if not _safe_name(name) or name.casefold() in seen or len(data) > MAX_STATE_BYTES:
            raise RecoveryError("invalid recovery inventory path or size")
        seen.add(name.casefold())
        if name == "progress.jsonl":
            validate_progress(data)
        else:
            docs[name] = _json(data)
            if name == SCHEDULE_BINDING:
                from . import checkpoint_schedule
                checkpoint_schedule.validate_binding(docs[name])
            elif external_journals.member(name):
                external_journals.validate_member(name, data, docs[name])
            elif name in runtime_journals.NAMES:
                if len(data) > runtime_journals.byte_limit(name):
                    raise RecoveryError("coordination record exceeds schema bound")
                runtime_journals.validate(name, docs[name])
                _no_secrets(runtime_journals.secret_projection(name, docs[name]))
            else:
                _no_secrets(docs[name])
    ld = ledger.validate(docs.get("ledger.json", ledger._empty()))
    raw_queue = docs.get("queue.json", {"version": queue.VERSION, "items": []})
    q = queue.normalize_document(raw_queue) if legacy_queue else queue.validate(raw_queue)
    ledger.validate_bridge(ld, q)
    if any(row["state"] == "running" for row in q["items"]):
        raise RecoveryError("running queue; no offline checkpoint")
    if "control.json" in docs:
        control.validate(docs["control.json"])
    state = docs.get("state.json")
    if "state.json" in docs and (not isinstance(state, dict)
            or type(state.get("version")) is not int or state["version"] != 1
            or state.get("mode") not in ("stopped", "paused", "running")
            or state.get("pid") is not None):
        raise RecoveryError("engine state is not independently quiescent")
    session_rows = [sessions.validate(row, expected=Path(name).stem)
                    for name, row in docs.items() if name.startswith("sessions/")]
    sessions.validate_inventory(session_rows)
    if any(sessions.capacity_reserved(row) for row in session_rows):
        raise RecoveryError("unresolved session; preserve live journals")
    runtime_journals.validate_set(docs)
    runtime_journals.validate_result_binding(records)
    external_journals.validate_groups(records, _json)
    return records


def _session_inventory(directory):
    from itertools import islice
    if runtime_journals._directory_generation(directory) is None:
        return ()
    names=tuple(sorted(path.name for path in islice(directory.glob("*.json"),MAX_FILES+1)))
    if len(names)>MAX_FILES:
        raise RecoveryError("too many recovery records")
    return names


def _verify_primary_generation(state,generation):
    from . import store
    root_generation,session_generation,inventory,session_names,retained=generation
    def verify_inventory():
        if (runtime_journals._directory_generation(state)!=root_generation
                or runtime_journals._directory_generation(state/"sessions")!=session_generation
                or runtime_journals.slot_inventory(state)!=inventory
                or _session_inventory(state/"sessions")!=session_names):
            raise RecoveryError("primary inventory changed")
        for name in ("promotion-intent.json","promotion-witness.json","engine.lock"):
            if (state/name).exists() or (state/name).is_symlink():
                raise RecoveryError("unresolved promotion or engine marker; checkpoint held")
    try:
        verify_inventory()
        for name,(limit,snapshot) in retained.items():
            store.verify_retained_state(state/name,limit,snapshot)
        verify_inventory()
    except (OSError,ValueError) as exc:
        raise RecoveryError("primary generation changed; preserve originals") from exc


def _collect(state, *, legacy_queue=False, with_generation=False):
    from . import store
    root_generation=runtime_journals._directory_generation(state)
    if root_generation is None:
        raise RecoveryError("initialized primary state directory required")
    for name in ("promotion-intent.json", "promotion-witness.json", "engine.lock"):
        if (state / name).exists() or (state / name).is_symlink():
            raise RecoveryError("unresolved promotion or engine marker; checkpoint held")
    records,retained = {},{}
    total = 0

    def add(name,required=False):
        nonlocal total
        limit=min(MAX_STATE_BYTES,MAX_PAYLOAD-total)
        if name in runtime_journals.NAMES:
            limit=min(limit,runtime_journals.byte_limit(name))
        try:
            snapshot=store.retain_state(state/name,limit)
        except (OSError,ValueError) as exc:
            raise RecoveryError("missing or unsafe recovery record; preserve originals") from exc
        retained[name]=(limit,snapshot)
        data=snapshot[0]
        if data is None:
            if required:
                raise RecoveryError("required session disappeared")
            return
        if len(records)>=MAX_FILES:
            raise RecoveryError("too many recovery records")
        total+=len(data)
        records[name]=data

    inventory=runtime_journals.slot_inventory(state)
    directory=state/"sessions"
    session_generation=runtime_journals._directory_generation(directory)
    session_names=_session_inventory(directory)
    for name in (*CORE,*runtime_journals.NAMES):
        add(name)
    for name in session_names:
        add("sessions/"+name,required=True)
    if runtime_journals.slot_names(records)!=inventory:
        raise RecoveryError("campaign inventory changed during collection")
    records=_validate_files(records,legacy_queue=legacy_queue)
    generation=(root_generation,session_generation,inventory,session_names,retained)
    _verify_primary_generation(state,generation)
    return (records,generation) if with_generation else records


def _verify_profile_generation(root,config,state,generation):
    primary,external=generation
    external_journals.verify_generation(root,config,external)
    _verify_primary_generation(state,primary)


def _collect_profile(root, config, state, previous=None, *, with_generation=False):
    records,primary=_collect(state,with_generation=True)
    external,external_generation=external_journals.collect(root,config,previous or {},with_generation=True)
    records.update(external)
    records=_validate_files(records)
    generation=(primary,external_generation)
    _verify_profile_generation(root,config,state,generation)
    return (records,generation) if with_generation else records


def _manifest_digest(doc):
    # Bind the entire membership, metadata and bytes; not an authenticity
    # signature. A missing member cannot pass merely because others hash.
    canonical = json.dumps({k: v for k, v in doc.items() if k != "manifest_sha256"},
                           ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                           allow_nan=False)
    return _hash(canonical.encode("utf-8"))


def _encode(records, name, profile):
    doc = {"schema": VERSION, "product": PRODUCT, "profile": profile, "generation": name,
           "created_at": iso(), "files": [
               {"path": path, "bytes": len(data), "sha256": _hash(data),
                "data": base64.b64encode(data).decode("ascii")}
               for path, data in sorted(records.items())]}
    doc["manifest_sha256"] = _manifest_digest(doc)
    return doc


def _archive_snapshot(path, profile, expected_sha256=None):
    """Read the exact archive once; a retained digest is external evidence."""
    if not NAME.fullmatch(path.name):
        raise RecoveryError("invalid recovery generation name")
    if expected_sha256 is not None and (not isinstance(expected_sha256, str)
            or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256)):
        raise RecoveryError("invalid expected archive digest")
    payload = _independent_raw(path, MAX_ARCHIVE)
    digest = _hash(payload)
    if expected_sha256 is not None and digest != expected_sha256:
        raise RecoveryError("independent archive digest mismatch; preserve source")
    return payload, _decode_bytes(payload, path.name, profile), digest


def _retain_archive(path,profile,expected_sha256=None):
    """Bind a validated archive to its named generation for the whole operation."""
    from . import store
    try:
        retained=store.retain_state(path,MAX_ARCHIVE)
        payload,info=retained
        if payload is None or not NAME.fullmatch(path.name):
            raise ValueError("missing or invalid generation")
        digest=_hash(payload)
        if expected_sha256 is not None and (not isinstance(expected_sha256,str)
                or not re.fullmatch(r"[0-9a-f]{64}",expected_sha256) or digest!=expected_sha256):
            raise ValueError("independent archive digest mismatch")
        snapshot=(payload,_decode_bytes(payload,path.name,profile),digest)
        store.verify_retained_state(path,MAX_ARCHIVE,retained)
        return snapshot,info
    except (OSError,ValueError,RecursionError) as exc:
        raise RecoveryError("missing, invalid or changing archive; preserve original") from exc


def _verify_retained_archive(path,snapshot,info):
    from . import store
    try:
        store.verify_retained_state(path,MAX_ARCHIVE,(snapshot[0],info))
    except (OSError,ValueError) as exc:
        raise RecoveryError("archive changed; preserve original and any published copies") from exc
    return True


def _decode(path, profile):
    return _archive_snapshot(path, profile)[1]


def _decode_bytes(payload, name, profile):
    doc = _json(payload)
    if (not NAME.fullmatch(name) or not isinstance(doc, dict) or
            set(doc) != {"schema", "product", "profile", "generation", "created_at", "files", "manifest_sha256"}
            or type(doc["schema"]) is not int or doc["schema"] != VERSION or doc["product"] != PRODUCT
            or doc["profile"] != profile
            or doc["generation"] != name or not isinstance(doc["files"], list)
            or not 1 <= len(doc["files"]) <= MAX_FILES):
        raise RecoveryError("wrong recovery identity, schema or inventory")
    try:
        created = datetime.fromisoformat(doc["created_at"])
        if created.tzinfo is None:
            raise ValueError("timezone")
    except (ValueError, TypeError, OverflowError) as exc:
        raise RecoveryError("invalid generation timestamp") from exc
    records = {}
    seen = set()
    total = 0
    for row in doc["files"]:
        if (not isinstance(row, dict) or set(row) != {"path", "bytes", "sha256", "data"}
                or not _safe_name(row["path"]) or row["path"].casefold() in seen
                or type(row["bytes"]) is not int or not 0 <= row["bytes"] <= MAX_STATE_BYTES
                or not isinstance(row["data"], str) or len(row["data"]) > 4 * ((MAX_STATE_BYTES + 2) // 3)):
            raise RecoveryError("invalid recovery member")
        try:
            data = base64.b64decode(row["data"], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise RecoveryError("invalid recovery member encoding") from exc
        if len(data) != row["bytes"] or _hash(data) != row["sha256"]:
            raise RecoveryError("recovery member digest or length mismatch")
        total += len(data)
        if total > MAX_PAYLOAD:
            raise RecoveryError("recovery payload exceeds bound")
        seen.add(row["path"].casefold())
        records[row["path"]] = data
    if doc["manifest_sha256"] != _manifest_digest(doc):
        raise RecoveryError("recovery manifest digest mismatch")
    return _validate_files(records)


def _generations(directory):
    from itertools import islice
    paths = sorted(islice(directory.glob("generation-*.json"), MAX_GENERATIONS + 2))
    if len(paths) > MAX_GENERATIONS + 1:
        raise RecoveryError("generation inventory exceeds bound; manual review")
    if any(not NAME.fullmatch(path.name) for path in paths):
        raise RecoveryError("unknown generation; preserve vault")
    return paths


def _latest(directory, profile):
    paths = _generations(directory)
    return _decode(paths[-1], profile) if paths else {}


def _vault_identity(directory):
    generation=runtime_journals._directory_generation(directory)
    if generation is None:
        raise RecoveryError("vault directory missing")
    # Archive and anchor publication legitimately changes directory times.
    return generation[:2]


def _verify_archive_chain(directory, paths, snapshots, generation):
    from . import store
    identity, stats=generation
    try:
        if _vault_identity(directory)!=identity or _generations(directory)!=paths:
            raise ValueError("vault inventory changed")
        if len(paths)!=len(snapshots) or len(paths)!=len(stats):
            raise ValueError("retained generation count changed")
        for path,snapshot,info in zip(paths,snapshots,stats):
            store.verify_retained_state(path,MAX_ARCHIVE,(snapshot[0],info))
        if _vault_identity(directory)!=identity or _generations(directory)!=paths:
            raise ValueError("vault inventory changed")
    except (OSError,ValueError) as exc:
        raise RecoveryError("generation chain changed before retention; preserve all files") from exc


def _generation_chain(directory, profile, *, with_generation=False):
    identity=_vault_identity(directory) if with_generation else None
    paths = _generations(directory)
    snapshots,stats=[],[]
    for path in paths:
        info=_state_stat(path) if with_generation else None
        snapshots.append(_archive_snapshot(path,profile))
        if with_generation:
            if not _same_snapshot(info,_state_stat(path)):
                raise RecoveryError("generation chain changed during read")
            stats.append(info)
    for older, newer in zip(snapshots, snapshots[1:]):
        if not set(older[1]).issubset(newer[1]):
            raise RecoveryError("retained generation chain lost records")
        _guard_continuity(older[1], newer[1])
    if with_generation:
        generation=(identity,stats)
        _verify_archive_chain(directory,paths,snapshots,generation)
        return paths,snapshots,generation
    return paths, snapshots


def _reference(root, config, directory, archive, expected):
    if (archive is None) != (expected is None):
        raise RecoveryError("paired reference archive and retained SHA256 required")
    if archive is None:
        return None
    source = _external(root, config, archive)
    if _overlaps(source.parent, directory):
        raise RecoveryError("reference must be independent of the vault")
    exact,info=_retain_archive(source,_profile(config),expected)
    return source,exact,info


def _reference_guard(reference, paths, snapshots, profile):
    if reference is None:
        return
    source,exact,info=reference
    try:
        _verify_retained_archive(source,exact,info)
    except RecoveryError as exc:
        raise RecoveryError("independent reference changed") from exc
    if not paths or paths[-1].name < source.name:
        raise RecoveryError("vault is older than independent reference")
    for path, sample in zip(paths, snapshots):
        if path.name == source.name and sample != exact:
            raise RecoveryError("same generation differs from independent reference")
    if not set(exact[1]).issubset(snapshots[-1][1]):
        raise RecoveryError("independent reference records lost")
    _guard_continuity(exact[1], snapshots[-1][1])
    _verify_retained_archive(source,exact,info)


def compare_reference(root, config, archive, archive_sha256):
    """Read-only comparison against an independently retained exact generation."""
    directory = vault(root, config)
    profile = _profile(config)
    reference = _reference(root, config, directory, archive, archive_sha256)
    if reference is None:
        raise RecoveryError("independent reference required")
    result = {"status":"reference_history_held","reference_sha256":reference[1][2],
              "history_retained":False,"historical_only":True,
              "dispatch_allowed":False,"activation_allowed":False,"overwrite_allowed":False,
              "claim_mutation_allowed":False,"source_authenticity_verified":False}
    try:
        paths,snapshots,generation=_generation_chain(directory,profile,with_generation=True)
        _reference_guard(reference,paths,snapshots,profile)
        _verify_archive_chain(directory,paths,snapshots,generation)
        _reference_guard(reference,paths,snapshots,profile)
        _verify_archive_chain(directory,paths,snapshots,generation)
        result.update(status="reference_history_retained",history_retained=True)
    except (OSError, ValueError, RuntimeError, RecursionError):
        pass
    return result


def _guard_continuity(previous, current):
    if not set(previous).issubset(current):
        raise RecoveryError("previously recorded primary state missing; preserve evidence")
    if "ledger.json" in previous:
        old = ledger.validate(_json(previous["ledger.json"]))
        new = ledger.validate(_json(current["ledger.json"]))
        try:
            ledger.guard_continuity(old, new)
        except ledger.LedgerError as exc:
            raise RecoveryError("primary ledger continuity failed; preserve evidence") from exc
    if "queue.json" in previous:
        old = queue.validate(_json(previous["queue.json"]))
        new = queue.validate(_json(current["queue.json"]))
        try:
            queue.guard_continuity(old,new)
        except queue.QueueError as exc:
            raise RecoveryError("primary queue continuity failed; preserve evidence") from exc
    if "control.json" in previous:
        try:
            control.guard_continuity(_json(previous["control.json"]), _json(current["control.json"]))
        except (KeyError, ValueError) as exc:
            raise RecoveryError("control request history regressed; preserve evidence") from exc
    if "progress.jsonl" in previous:
        older, newer = previous["progress.jsonl"], current.get("progress.jsonl")
        if newer is None or not newer.startswith(older):
            raise RecoveryError("progress journal prefix lost or replaced; preserve evidence")
        validate_progress(newer)
    for name,data in previous.items():
        if name.startswith("sessions/"):
            if name not in current:
                raise RecoveryError("durable session journal missing; preserve evidence")
            try:
                old=sessions.validate(_json(data),expected=Path(name).stem)
                new=sessions.validate(_json(current[name]),expected=Path(name).stem)
                sessions.guard_transition(old,new)
                if sessions.capacity_reserved(new):
                    raise ValueError("session capacity unresolved")
            except ValueError as exc:
                raise RecoveryError("durable session evidence changed; preserve primary") from exc
    if SCHEDULE_BINDING in previous and previous[SCHEDULE_BINDING] != current.get(SCHEDULE_BINDING):
        raise RecoveryError("schedule identity removed or changed; preserve original")
    runtime_journals.guard_continuity(previous, current, _json)
    external_journals.guard_continuity(previous, current, _json)


def require_primary(root, config):
    """Never interpret missing previously recorded files as a fresh empty profile."""
    if not config.get("recovery_vault"):
        return
    try:
        directory = vault(root, config)
        state = cfg.state_dir(root, config)
        profile_custody=None
        if config.get("managed_recovery"):
            from . import recovery_profile
            _,profile_custody=recovery_profile.verify(root,config,directory,with_custody=True)
        from . import store
        profile=_profile(config)
        paths,snapshots,archive_generation=_generation_chain(directory,profile,with_generation=True)
        previous=snapshots[-1][1] if snapshots else {}
        # This is a live continuity gate, not an offline checkpoint. Do not
        # require quiescence or acquire writer locks recursively. Retain the
        # exact named generations across validation, including volatile state
        # previously recorded in the vault.
        retained={}
        current={}
        for name in previous:
            if external_journals.member(name) or name in runtime_journals.NAMES:
                continue
            path=state/name
            if (not path.is_file() or path.is_symlink()
                    or ("/" in name and path.parent.is_symlink())):
                raise RecoveryError("previously recorded primary state missing; use recovery preview")
            value=store.retain_state(path,MAX_STATE_BYTES)
            if value[0] is None:
                raise RecoveryError("previously recorded primary state missing; use recovery preview")
            retained[name]=value
            current[name]=value[0]
        runtime,runtime_generation=runtime_journals.collect(state,with_generation=True)
        external,external_generation=external_journals.collect(root,config,previous,with_generation=True)
        current.update(runtime)
        current.update(external)
        _guard_continuity(previous,current)
        def recheck():
            if profile_custody is not None:
                recovery_profile.require_profile(profile_custody)
            for name,value in retained.items():
                store.verify_retained_state(state/name,MAX_STATE_BYTES,value)
            runtime_journals.verify_generation(state,runtime_generation)
            external_journals.verify_generation(root,config,external_generation)
        recheck()
        _verify_archive_chain(directory,paths,snapshots,archive_generation)
        recheck()
    except (OSError, RecursionError, TypeError, KeyError) as exc:
        raise RecoveryError("recovery inventory unavailable; preserve primary") from exc


def _write_generation(directory, name, records, profile):
    payload = json.dumps(_encode(records, name, profile), ensure_ascii=True, allow_nan=False,
                         separators=(",", ":")).encode("utf-8") + b"\n"
    if len(payload) > MAX_ARCHIVE:
        raise RecoveryError("recovery archive exceeds bound")
    return _publish(directory, name, payload, records, profile)


def _publish(directory, name, payload, records, profile):
    # A crash can leave staging, but never a partial published generation.
    # Preserve unknown remnants and bound space rather than delete blindly.
    from itertools import islice
    if len(list(islice(directory.glob(".generation-*.tmp"), MAX_INTERRUPTED_STAGING))) >= MAX_INTERRUPTED_STAGING:
        raise RecoveryError("interrupted staging inventory requires review")
    target = directory / name
    staged = publish_new_bytes(target, payload, prefix=".generation-")
    actual = _archive_snapshot(target, profile)
    if (actual[0] != payload or actual[1] != records
            or not _same_file(staged, _state_stat(target))):
        raise RecoveryError("published generation verification failed; preserve it")
    return target


@contextmanager
def checkpoint_guards(root, config):
    """Shared writer lock order for publication and independent receipt review."""
    directory = vault(root, config)
    state = cfg.state_dir(root, config)
    if not state.is_dir():
        raise RecoveryError("initialized primary state required")
    with try_file_lock(state / "engine.lock.guard"), ledger.writer(root, config), queue._writer(root, config), try_file_lock(state / "control.lock"), try_file_lock(state / "progress.lock"), sessions.writer(root, config), runtime_journals.guards(state), external_journals.guards(root, config), try_file_lock(directory / ".vault.lock"):
        yield directory, state


def checkpoint(root, config, *, reference_archive=None, reference_sha256=None):
    with checkpoint_guards(root, config) as (directory, state):
        reference = _reference(root, config, directory, reference_archive, reference_sha256)
        return _checkpoint_locked(root, config, directory, state, reference=reference)


def _final_checkpoint_bookend(root, config, directory, state, profile, paths,
                              snapshots, baseline, records, reference, profile_preimage=None, *, generation=None, archive_generation=None):
    """After publication/anchor writes, recheck all sources before pruning.

    Cooperative writers are locked; a late external change is not permission
    to discard the previous generation. The new generation/anchor may already
    exist on error and must be reconciled explicitly, never replayed.
    """
    def verify_sources():
        try:
            if generation is None:
                if _collect_profile(root,config,state,baseline)!=records:
                    raise RecoveryError("primary bytes changed")
            else:
                _verify_profile_generation(root,config,state,generation)
        except (OSError,ValueError,RuntimeError) as exc:
            raise RecoveryError("primary changed after checkpoint publication; preserve all files") from exc
    verify_sources()
    def verify_archives():
        if archive_generation is None:
            if _generation_chain(directory, profile) != (paths, snapshots):
                raise RecoveryError("generation chain changed before retention; preserve all files")
        else:
            _verify_archive_chain(directory,paths,snapshots,archive_generation)
    verify_archives()
    if config.get("managed_recovery"):
        from . import recovery_profile
        report, observed = recovery_profile.verify(root, config, directory, with_raw=True)
        if report["generation"] != paths[-1].name or observed != profile_preimage:
            raise RecoveryError("checkpoint anchor or binding changed before retention; preserve all files")
    _reference_guard(reference, paths, snapshots, profile)
    verify_sources()
    verify_archives()


def _retire_oldest(directory,paths,snapshots,generation):
    """Rotate one known archive, not whichever file now has its name.

    Caller owns the vault guard. External non-cooperative mutation cannot
    be made atomic with unlink portably; check at the last boundary and
    never treat a changed chain as successful retention.
    """
    if len(paths)!=MAX_GENERATIONS+1:
        raise RecoveryError("unexpected retention inventory; preserve all files")
    _verify_archive_chain(directory,paths,snapshots,generation)
    oldest=paths[0]
    _verify_retained_archive(oldest,snapshots[0],generation[1][0])
    if not _same_snapshot(generation[1][0],_state_stat(oldest)):
        raise RecoveryError("retention target changed; preserve all files")
    oldest.unlink()
    if os.path.lexists(oldest):
        raise RecoveryError("retention name reappeared; preserve remaining files")
    _verify_archive_chain(directory,paths[1:],snapshots[1:],
                          (generation[0],generation[1][1:]))


def _checkpoint_locked(root, config, directory, state, *, reference=None):
    """Caller owns every checkpoint guard; no nested locks."""
    # Verify the complete retained chain before rotation; structurally
    # valid but regressed historical generations cannot be pruned silently.
    profile = _profile(config)
    previous,snapshots,archive_generation = _generation_chain(directory,profile,with_generation=True)
    _reference_guard(reference, previous, snapshots, profile)
    profile_preimage = None
    if config.get("managed_recovery"):
        from . import recovery_profile
        _, profile_preimage = recovery_profile.verify(root, config, directory, with_raw=True)

    def advance_anchor(target, digest):
        nonlocal profile_preimage
        if profile_preimage is None:
            return
        _, observed = recovery_profile.verify(root, config, directory, with_raw=True)
        if observed != profile_preimage:
            raise RecoveryError("checkpoint profile preimage changed before anchor publication")
        raw = recovery_profile.write_anchor(directory, target, profile,
                    expected_raw=profile_preimage[2], expected_archive_sha256=digest)
        profile_preimage = (*profile_preimage[:2], raw)

    old = [snapshot[1] for snapshot in snapshots]
    from . import checkpoint_schedule
    pending_baseline = checkpoint_schedule.retention_baseline(root, config, directory, old[-1] if old else {})
    records,generation = _collect_profile(root, config, state, old[-1] if old else {},with_generation=True)
    if config.get("managed_recovery") and recovery_profile._inventory(state, records, managed=True):
        raise RecoveryError("unclassified managed records require independent review")
    if old:
        if not set(old[-1]).issubset(records):
            raise RecoveryError("primary inventory lost records; preserve previous generations")
        _guard_continuity(old[-1], records)
    _verify_profile_generation(root,config,state,generation)
    _verify_archive_chain(directory,previous,snapshots,archive_generation)
    _reference_guard(reference, previous, snapshots, profile)
    _verify_profile_generation(root,config,state,generation)
    if old and records == old[-1]:
        if len(previous) > MAX_GENERATIONS and previous[0].name == pending_baseline:
            raise RecoveryError("pending schedule baseline cannot be pruned")
        advance_anchor(previous[-1], snapshots[-1][2])
        _final_checkpoint_bookend(root, config, directory, state, profile, previous,
                                  snapshots, old[-1], records, reference, profile_preimage,generation=generation,
                                  archive_generation=archive_generation)
        status = "unchanged"
        if len(previous) > MAX_GENERATIONS:
            # Process died after verifying publication but before pruning.
            # Exact current/last generation equality plus valid history is
            # required; never prune when the newest primary is ambiguous.
            _retire_oldest(directory,previous,snapshots,archive_generation)
            status = "retention_reconciled"
        return {"status": status, "generation": previous[-1].name,
                "files": len(records), "dispatch_allowed": False,
                "independent_reference_checked": reference is not None}
    if len(previous) > MAX_GENERATIONS:
        raise RecoveryError("interrupted retention requires manual review")
    rotation = previous[:max(0, len(previous) + 1 - MAX_GENERATIONS)]
    if any(path.name == pending_baseline for path in rotation):
        raise RecoveryError("pending schedule baseline cannot be pruned")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    name = f"generation-{stamp}-{uuid.uuid4().hex}.json"
    if previous and name <= previous[-1].name:
        raise RecoveryError("generation clock rollback")
    target = _write_generation(directory, name, records, profile)
    # Before moving the anchor or pruning anything, verify the exact
    # retained reference and the old chain plus the new publication.
    paths,current,current_generation = _generation_chain(directory,profile,with_generation=True)
    if (paths != previous + [target] or current[:-1] != snapshots or current[-1][1] != records
            or current_generation[0]!=archive_generation[0]
            or any(not _same_snapshot(a,b) for a,b in zip(archive_generation[1],current_generation[1]))):
        raise RecoveryError("generation chain changed after publication; preserve all files")
    _reference_guard(reference, paths, current, profile)
    # The new immutable archive may remain for review, but a changed source
    # must not advance the managed anchor or authorize retention.
    try:
        _verify_profile_generation(root,config,state,generation)
    except (OSError,ValueError,RuntimeError) as exc:
        raise RecoveryError("primary changed after checkpoint publication; preserve all files") from exc
    advance_anchor(target, current[-1][2])
    _final_checkpoint_bookend(root, config, directory, state, profile, paths,
                              current, old[-1] if old else {}, records, reference, profile_preimage,generation=generation,
                              archive_generation=current_generation)
    # Only after a complete verified generation may old known-good files rotate.
    if rotation:
        _retire_oldest(directory,paths,current,current_generation)
    return {"status": "checkpoint_verified", "generation": target.name,
            "files": len(records), "dispatch_allowed": False,
            "independent_reference_checked": reference is not None}


def checkpoint_series(root, config, *, samples=3, interval=30, sleep=None, config_guard=None):
    """Explicit bounded foreground backup loop; never observes/starts workers.

    One series per vault, one profile-operation guard per sample. The first
    ambiguity ends the series; no hidden retry or infinite busy polling.
    """
    import time
    from . import recovery_profile
    if config.get("managed_recovery") is not True:
        raise RecoveryError("checkpoint series requires a managed offline profile")
    if type(samples) is not int or not 1 <= samples <= 12:
        raise RecoveryError("checkpoint samples must be 1..12")
    if type(interval) is not int or not 15 <= interval <= 300:
        raise RecoveryError("checkpoint interval must be 15..300 seconds")
    pause = sleep or time.sleep
    directory = vault(root, config)
    result = {"status": "series_complete", "requested": samples, "completed": 0,
              "new_generations": 0, "unchanged": 0, "dispatch_allowed": False,
              "activation_allowed": False, "retry_allowed": False}
    with try_file_lock(directory / ".checkpoint-series.lock"):
        for index in range(samples):
            try:
                with recovery_profile.operation(root, config):
                    if config_guard is not None and config_guard() is not True:
                        raise RecoveryError("checkpoint series configuration changed; no automatic adoption")
                    report = checkpoint(root, config)
            except (OSError, ValueError, RuntimeError, RecursionError):
                result["status"] = "series_held"
                return result
            result["completed"] += 1
            if report["status"] == "checkpoint_verified":
                result["new_generations"] += 1
            else:
                result["unchanged"] += 1
            if index + 1 < samples:
                pause(interval)
    return result


def _selected(root, config, generation):
    directory = vault(root, config)
    if not isinstance(generation, str) or not NAME.fullmatch(generation):
        raise RecoveryError("invalid generation selector")
    return directory, _decode(directory / generation, _profile(config))


def list_generations(root, config):
    directory = vault(root, config)
    rows = []
    for path in _generations(directory):
        try:
            records = _decode(path, _profile(config))
            rows.append({"generation": path.name, "status": "verified", "files": len(records)})
        except (OSError, ValueError, RecursionError):
            rows.append({"generation": path.name, "status": "invalid_preserved"})
    return {"status": "review_required" if any(r["status"] != "verified" for r in rows) else "listed",
            "generations": rows, "staging_count": len(list(directory.glob(".generation-*.tmp"))),
            "dispatch_allowed": False, "overwrite_allowed": False}


def export_generation(root, config, generation, destination):
    """Verify then copy a complete immutable bundle to a separate private volume/path."""
    directory = vault(root, config)
    if not isinstance(generation, str) or not NAME.fullmatch(generation):
        raise RecoveryError("invalid generation selector")
    profile = _profile(config)
    source = directory / generation
    dest = _external(root, config, destination)
    if _overlaps(dest, directory) or not dest.is_dir():
        raise RecoveryError("independent existing export directory required")
    if os.name != "nt" and dest.stat().st_mode & 0o077:
        raise RecoveryError("export directory must be owner-private (0700)")
    with try_file_lock(directory / ".vault.lock"), try_file_lock(dest / ".vault.lock"):
        before,source_info=_retain_archive(source,profile)
        payload, records, digest = before
        source_dir,target_dir=_vault_identity(directory),_vault_identity(dest)
        target = _publish(dest, generation, payload, records, profile)
        copied,target_info=_retain_archive(target,profile,digest)
        if copied!=before:
            raise RecoveryError("export changed during publication; preserve both records")
        _verify_retained_archive(source,before,source_info)
        _verify_retained_archive(target,copied,target_info)
        if (_vault_identity(directory)!=source_dir or _vault_identity(dest)!=target_dir):
            raise RecoveryError("export directory changed; preserve both records")
    return {"status": "export_verified", "generation": generation, "files": len(records),
            "archive_sha256": digest, "dispatch_allowed": False, "overwrite_allowed": False}


def import_review(root, config, archive, destination, *, archive_sha256=None):
    """Import an explicitly selected generation; never trust archive member paths."""
    source = _external(root, config, archive)
    if not source.is_file():
        raise RecoveryError("existing private recovery archive required")
    # An independent export remains usable when the original vault was lost.
    # The configured vault location is excluded, even when it does not exist.
    location = config.get("recovery_vault")
    excluded = (source.parent,)
    if isinstance(location, str) and location:
        excluded += (_external(root, config, location),)
    profile = _profile(config)
    snapshot,info=_retain_archive(source,profile,archive_sha256)
    return _restore_records(root, config, source.name, snapshot[1], destination, excluded,
                            archive_sha256=snapshot[2], independent_digest_checked=archive_sha256 is not None,
                            source_guard=lambda: _verify_retained_archive(source,snapshot,info))


def review_source(root, config, generation, archive):
    """Resolve a vault generation or independent private export, never both."""
    if (generation is None)==(archive is None):
        raise RecoveryError("select exactly one recovery archive")
    if archive is None:
        if not isinstance(generation,str) or not NAME.fullmatch(generation):
            raise RecoveryError("invalid recovery generation")
        return vault(root,config)/generation,"vault_generation"
    from . import recovery_profile
    path=Path(archive)
    source=_external(root,config,path)
    location=config.get("recovery_vault")
    if not isinstance(location,str) or _overlaps(source,_external(root,config,location)):
        raise RecoveryError("independent export must not overlap vault")
    recovery_profile._private_directory(source.parent)
    if not NAME.fullmatch(source.name):
        raise RecoveryError("invalid recovery archive")
    return source,"independent_export"


def review_package_result(root,config,generation=None,*,archive=None,archive_sha256,result_sha256,
                          master_checkout=None,master_sha=None,result_source=None,
                          job_review=None,job_reference=None):
    """Recover one exact retained result even without its original Git checkout.

    Both expected digests must be independently retained by the operator.
    Archive validation already verifies exact bytes, schema, member bounds
    and result/watch pairs. Never write, restore, observe Orca or infer QA.
    """
    from . import package_result_evidence as evidence
    if (master_checkout is None)!=(master_sha is None):
        raise RecoveryError("complete historical master checkout and SHA required")
    if (job_review is None)!=(job_reference is None):
        raise RecoveryError("complete independent owned Job review and cohort bundle required")
    if any(not isinstance(value,str) or not re.fullmatch(r"[0-9a-f]{64}",value)
           for value in (archive_sha256,result_sha256)):
        raise RecoveryError("independently retained archive and result digests required")
    if result_source is not None and (not isinstance(result_source,str) or
            (result_source!="primary" and not external_journals.ID.fullmatch(result_source))):
        raise RecoveryError("explicit primary or registered source identity required")
    source,kind=review_source(root,config,generation,archive)
    snap=_archive_snapshot(source,_profile(config),archive_sha256)
    records=snap[1]
    groups={"primary":records,**external_journals.groups(records)}
    matches={ident:group for ident,group in groups.items() if runtime_journals.RESULT in group
             and _hash(group[runtime_journals.RESULT])==result_sha256}
    if result_source is None:
        if len(matches)!=1:
            raise RecoveryError("expected historical result missing or duplicated in archive")
        chosen=next(iter(matches))
    else:
        if result_source not in matches:
            raise RecoveryError("expected result not retained in selected archive source")
        chosen=result_source
    group=matches[chosen]
    watch_raw=group[runtime_journals.WATCH]
    result=evidence.validate_bytes(group[runtime_journals.RESULT],watch_raw)
    proof=result["commitment"]
    historical={"historical_handoff_retained":False,"historical_master_ancestry_verified":False}
    job_snapshot=None
    if job_review is not None:
        from . import owned_job_review as job
        def job_paths():
            paths=tuple(_external(root,config,value) for value in
                        (job_review,job_reference,job._seal_path(job._path(job_review))))
            vault_location=config.get("recovery_vault")
            if len(set(paths))!=3 or source in paths or (vault_location and any(
                    _overlaps(path,_external(root,config,vault_location)) for path in paths)):
                raise RecoveryError("independent historical Job artifacts required outside vault")
            return paths
        locations=job_paths()
        job_snapshot=evidence.review_owned_job_attachment(proof,locations[0],locations[1])
    if master_checkout is not None:
        from . import archived_authority
        historical=archived_authority.review_package_handoff(proof,master_checkout,master_sha)
    if (review_source(root,config,generation,archive)!=(source,kind)
            or _archive_snapshot(source,_profile(config),archive_sha256)!=snap):
        raise RecoveryError("archive changed during historical result review")
    if job_snapshot is not None and (job_paths()!=locations or
            evidence.review_owned_job_attachment(proof,locations[0],locations[1])!=job_snapshot):
        raise RecoveryError("owned Job artifacts changed during historical result review")
    return {**historical,"status":"historical_result_bytes_verified","source_kind":kind,
            "result_source_kind":"primary" if chosen=="primary" else "registered_external",
            "result_source_selection_explicit":result_source is not None,
            "matching_archive_result_copies":len(matches),
            "duplicate_result_copies_observed":len(matches)>1,
            "archive_sha256":archive_sha256,"result_file_sha256":result_sha256,
            "result_evidence_sha256":result["result_evidence_sha256"],
            "historical_candidate_sha":proof["candidate"],"historical_master_sha":proof["master"],
            "historical_envelope_sha256":proof["envelope"],"historical_watch_sha256":proof["watch"],
            "historical_scope_sha256":proof["scope"],"historical_qa_evidence_present":proof["qa"] is not None,
            "historical_handoff_evidence_present":proof["handoff"] is not None,
            "historical_process_reference_present":proof["process_reference"] is not None,
            "historical_owned_job_attachment_present":proof.get("owned_job_review") is not None,
            "historical_owned_job_review_sha256":proof.get("owned_job_review"),
            "historical_owned_job_marker_sha256":proof.get("owned_job_marker"),
            "historical_owned_job_attachment_bytes_verified":job_snapshot is not None,
            "current_owned_job_attachment_revalidated":False,
            "provider_root_verified":False,"complete_process_tree_verified":False,
            "archive_digest_explicitly_matched":True,"result_digest_explicitly_matched":True,
            "historical_only":True,"live_authority_verified":False,
            "result_authenticity_verified":False,"functional_qa_verified":False,
            "worker_exit_verified":False,"dispatch_allowed":False,"activation_allowed":False,
            "release_allowed":False,"overwrite_allowed":False,"claim_mutation_allowed":False}


def preview(root, config, generation):
    """Inspect without changing primary, vault or a claim. No private data returned."""
    _, records = _selected(root, config, generation)
    state = cfg.state_dir(root, config)
    counts = {"matching": 0, "changed": 0, "missing": 0, "unreadable": 0}
    external_counts = external_journals.compare(root, config, records)
    for name, expected in records.items():
        if external_journals.member(name):
            continue
        path = state / name
        if not path.exists() and not path.is_symlink():
            counts["missing"] += 1
        else:
            try:
                if "/" in name and path.parent.is_symlink():
                    raise RecoveryError("unsafe session directory")
                actual = _independent_raw(path, MAX_STATE_BYTES)
                if name != "progress.jsonl":
                    _json(actual)
                counts["matching" if actual == expected else "changed"] += 1
            except (OSError, ValueError, RecursionError):
                counts["unreadable"] += 1
    return {"status": "review_required", "generation": generation, "files": len(records),
            "primary": counts, **({"external": external_counts} if external_counts is not None else {}),
            "overwrite_allowed": False, "dispatch_allowed": False}


def restore_review(root, config, generation, destination):
    """Restore byte-exact records to a NEW directory that can never auto-activate."""
    directory = vault(root, config)
    if not isinstance(generation, str) or not NAME.fullmatch(generation):
        raise RecoveryError("invalid generation selector")
    source = directory / generation
    profile = _profile(config)
    snapshot,info=_retain_archive(source,profile)
    return _restore_records(root, config, generation, snapshot[1], destination, (directory,),
                            archive_sha256=snapshot[2],
                            source_guard=lambda: _verify_retained_archive(source,snapshot,info))


def _retain_review_file(path, limit):
    """Keep the actual single-link generation, not merely a byte hash."""
    info = _state_stat(path)
    raw = _raw(path, limit)
    if info is None or not _same_snapshot(info, _state_stat(path)):
        raise RecoveryError("review record identity changed; preserve originals")
    return raw, info


def _read_review_marker(path):
    return _json(_retain_review_file(path, 8192)[0])


def _verify_review_generation(generation):
    from . import store
    directories, retained = generation
    def check_dirs():
        if any(runtime_journals._directory_generation(path) != info
               for path, info in directories.items()):
            raise RecoveryError("review directory changed; preserve originals")
    check_dirs()
    for path, (limit, snapshot) in retained.items():
        store.verify_retained_state(path, limit, snapshot)
    check_dirs()


def _restore_records(root, config, generation, records, destination, excluded, *, finalize=True,
                     archive_sha256=None, independent_digest_checked=False, source_guard=None,
                     with_custody=False):
    if with_custody and finalize:
        raise RecoveryError("custody handoff requires incomplete quarantine")
    if any(not _safe_name(name) for name in records):
        raise RecoveryError("unsafe recovery member path")
    dest = _external(root, config, destination)
    if any(_overlaps(dest, path) for path in excluded):
        raise RecoveryError("restore destination overlaps recovery source")
    if not dest.parent.is_dir():
        raise RecoveryError("restore parent must already exist")
    dest.mkdir(mode=0o700)  # existing destinations always rejected
    marker = dest / REVIEW_MARKER
    report = {"schema": VERSION, "product": PRODUCT, "generation": generation,
              "status": "incomplete", "files": len(records), "dispatch_allowed": False,
              "overwrite_allowed": False, "claim_mutation_allowed": False,
              "activation_allowed": False}
    if archive_sha256 is not None:
        report["archive_sha256"] = archive_sha256
        report["independent_digest_checked"] = independent_digest_checked
    save_json(marker, report, expected_raw=None)  # quarantine before recovered operational bytes
    marker_snapshot = _retain_review_file(marker, 8192)
    root_identity = _vault_identity(dest)
    written = {marker: (8192, marker_snapshot)}
    for name, data in records.items():
        target = dest / "data" / name
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            opened = os.fstat(stream.fileno())
        retained = _retain_review_file(target, MAX_STATE_BYTES)
        if retained[0] != data or not _same_file(opened, retained[1]):
            raise RecoveryError("restore member verification failed; preserve quarantine")
        written[target] = (MAX_STATE_BYTES, retained)
        if _vault_identity(dest) != root_identity:
            raise RecoveryError("restore directory changed; preserve quarantine")
    if finalize:
        # Per-member writes are not a commit point: an earlier member may
        # change while a later member is being written. Recheck the entire
        # bounded inventory and exact source before settling the marker.
        if _json(marker_snapshot[0]) != report:
            raise RecoveryError("quarantine marker changed; preserve incomplete review")
        actual, generation = _review_inventory(dest, records, with_generation=True)
        if actual != ({name: _hash(data) for name, data in records.items()}, 0):
            raise RecoveryError("restore inventory changed; preserve incomplete review")
        def verify_destination():
            if _vault_identity(dest) != root_identity:
                raise RecoveryError("review directory changed; preserve incomplete review")
            _verify_review_generation(generation)
            _verify_review_generation(({}, written))
        verify_destination()
        if source_guard is not None and source_guard() is not True:
            raise RecoveryError("archive changed; preserve incomplete review")
        if _review_inventory(dest, records) != actual:
            raise RecoveryError("review changed before commit; preserve incomplete review")
        if source_guard is not None and source_guard() is not True:
            raise RecoveryError("archive changed; preserve incomplete review")
        verify_destination()
        report["status"] = "review_ready"
        save_json(marker, report, expected_retained=marker_snapshot)
    return (report, root_identity, written) if with_custody else report


def _review_inventory(dest, records, *, allowed_root=(), with_generation=False):
    def safe_dir(path):
        return (path.is_dir() and not path.is_symlink()
                and not getattr(path, "is_junction", lambda: False)())
    data_root = dest / "data"
    if not safe_dir(dest) or not safe_dir(data_root):
        raise RecoveryError("unsafe review data directory")
    allowed_dirs = {str(Path(name).parent).replace(os.sep, "/")
                    for name in records if "/" in name}
    allowed_dirs |= {str(Path(name).parent).replace(os.sep, "/")
                     for name in tuple(allowed_dirs) if "/" in name}
    actual, unexpected = {}, 0
    directories = {dest: runtime_journals._directory_generation(dest)}
    retained = {}
    for index, path in enumerate(dest.iterdir()):
        if index > 4:
            raise RecoveryError("review root inventory exceeds bound")
        if path.name not in (REVIEW_MARKER, "data", *allowed_root):
            unexpected += 1
    stack = [data_root]
    scanned = 0
    while stack:
        parent = stack.pop()
        directories[parent] = runtime_journals._directory_generation(parent)
        for path in parent.iterdir():
            scanned += 1
            if scanned > MAX_FILES * 2 + 16:
                raise RecoveryError("review inventory exceeds bound")
            name = path.relative_to(data_root).as_posix()
            if name in allowed_dirs and safe_dir(path):
                stack.append(path)
            elif name in records:
                try:
                    # A quarantined file must not alias a mutable outside
                    # inode. Generation staging uses hardlinks separately.
                    if path.stat().st_nlink != 1 or getattr(path, "is_junction", lambda: False)():
                        raise RecoveryError("aliased review member")
                    limit = min(MAX_STATE_BYTES, len(records[name]))
                    snapshot = _retain_review_file(path, limit)
                    actual[name] = _hash(snapshot[0])
                    retained[path] = (limit, snapshot)
                except (OSError, ValueError):
                    actual[name] = None
            else:
                unexpected += 1
    generation = (directories, retained)
    _verify_review_generation(generation)
    return ((actual, unexpected), generation) if with_generation else (actual, unexpected)


def verify_review(root, config, destination, *, generation=None, archive=None, archive_sha256=None):
    """Independently verify an existing quarantine against an exact archive.

    Works with an owner-exported archive when the original vault/source was
    lost. Does not trust the ready marker alone, alter files or activate data.
    """
    if (generation is None) == (archive is None):
        raise RecoveryError("select exactly one generation or independent archive")
    profile = _profile(config)
    if archive is not None:
        source = _external(root, config, archive)
        generation = source.name
        excluded = source.parent
    else:
        excluded = vault(root, config)
        if not isinstance(generation, str) or not NAME.fullmatch(generation):
            raise RecoveryError("invalid generation selector")
        source = excluded / generation
    snapshot,source_info=_retain_archive(source,profile,archive_sha256)
    records = snapshot[1]
    dest = _external(root, config, destination)
    if _overlaps(dest, excluded):
        raise RecoveryError("review path overlaps archive source")
    result = {"status": "review_held", "files": len(records), "matching": 0,
              "changed": 0, "missing": 0, "unexpected": 0, "unreadable": 0,
              "dispatch_allowed": False, "activation_allowed": False,
              "overwrite_allowed": False, "claim_mutation_allowed": False,
              "archive_sha256": snapshot[2], "independent_digest_checked": archive_sha256 is not None}
    def inventory():
        if dest.is_symlink() or not dest.is_dir():
            raise RecoveryError("existing quarantine directory required")
        marker_path = dest / REVIEW_MARKER
        marker_snapshot = _retain_review_file(marker_path, 8192)
        marker = _json(marker_snapshot[0])
        if (not isinstance(marker, dict) or type(marker.get("schema")) is not int
                or marker.get("schema") != VERSION
                or marker.get("product") != PRODUCT or marker.get("generation") != generation
                or marker.get("status") != "review_ready"
                or type(marker.get("files")) is not int or marker["files"] != len(records)
                or any(marker.get(k) is not False for k in
                       ("dispatch_allowed", "overwrite_allowed", "claim_mutation_allowed"))):
            raise RecoveryError("review marker not complete or mismatched")
        if marker.get("archive_sha256") != snapshot[2]:
            # Older review markers can be independently compared only
            # when the operator supplies an external exact digest.
            if "archive_sha256" in marker or archive_sha256 is None:
                raise RecoveryError("review marker archive binding unavailable or changed")
        if (marker.get("activation_allowed", False) is not False
                or ("archive_sha256" in marker and type(marker.get("independent_digest_checked")) is not bool)):
            raise RecoveryError("unsafe review marker")
        (actual, unexpected), custody = _review_inventory(dest, records, with_generation=True)
        custody[1][marker_path] = (8192, marker_snapshot)
        _verify_review_generation(custody)
        return (marker, actual, unexpected), custody
    try:
        first, retained_generation = inventory()
        second, _ = inventory()
        if second != first:
            return result
        _verify_retained_archive(source,snapshot,source_info)
        _, actual, unexpected = first
        result["unexpected"] = unexpected
        for name, data in records.items():
            if name not in actual:
                result["missing"] += 1
            elif actual[name] is None:
                result["unreadable"] += 1
            elif actual[name] == _hash(data):
                result["matching"] += 1
            else:
                result["changed"] += 1
        _verify_retained_archive(source,snapshot,source_info)
        _verify_review_generation(retained_generation)
        if result["matching"] == len(records) and not unexpected:
            result["status"] = "review_bytes_verified"
    except (OSError, ValueError, RuntimeError, RecursionError):
        result["status"] = "review_held"
    return result
