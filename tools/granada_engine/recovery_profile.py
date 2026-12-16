"""Explicit private profile bootstrap and legacy migration review.

No automatic migration, old-state deletion, worker activation or claim replay.
A managed profile is recognized by matching, location-bound state/vault records
and a durable generation anchor; empty/missing/reverted vaults fail closed.
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import config as cfg, ledger, queue, state_recovery as r, runtime_journals, external_journals
from .store import save_json, try_file_lock, _json_bytes

BINDING = ".granada-profile.json"
ANCHOR = ".granada-generation-anchor.json"
INITIALIZING = ".granada-profile-initializing.json"
GUARDS = frozenset({"engine.lock.guard", "ledger.lock", "queue.lock", "control.lock", "progress.lock", "sessions.lock", "profile-operation.lock"}) | runtime_journals.GUARD_NAMES


def _private_directory(path):
    if path.is_symlink() or not path.is_dir():
        raise r.RecoveryError("missing or unsafe managed directory")
    if os.name != "nt" and path.stat().st_mode & 0o077:
        raise r.RecoveryError("managed directory must be owner-private (0700)")


def _location(path):
    return hashlib.sha256(os.fsencode(os.path.normcase(str(path.resolve())))).hexdigest()


def _binding(profile, state, vault):
    return {"schema": 1, "product": r.PRODUCT, "profile": profile,
            "state_location_sha256": _location(state), "vault_location_sha256": _location(vault)}


def _read(path):
    return r._json(r._raw(path, 8192))


def _generation_anchor(path, profile):
    # Digest and semantic archive validation must come from the same read.
    snapshot = r._archive_snapshot(path, profile)
    return {"schema": 1, "product": r.PRODUCT, "profile": profile,
            "generation": path.name, "archive_sha256": snapshot[2]}


def write_anchor(directory, target, profile, *, expected_raw, expected_archive_sha256):
    # Bind the exact archive from the previously verified chain, not a later
    # replacement at the same filename. A missing anchor is not regenerated.
    anchor = _generation_anchor(target, profile)
    if anchor["archive_sha256"] != expected_archive_sha256:
        raise r.RecoveryError("checkpoint target changed before anchor publication")
    path = directory / ANCHOR
    save_json(path, anchor, expected_raw=expected_raw)
    raw = _json_bytes(anchor)
    if r._raw(path, 8192) != raw or _generation_anchor(target, profile) != anchor:
        raise r.RecoveryError("checkpoint anchor or target changed after publication")
    return raw


def verify(root, config, directory, *, with_raw=False, with_custody=False):
    """Verify durable identity; optionally retain named profile generations."""
    return _verify_bound(cfg.state_dir(root,config),config,directory,
                         with_raw=with_raw,with_custody=with_custody)


def retain_profile(state,directory):
    from . import store
    retained={}
    for path in (state/BINDING,directory/BINDING,directory/ANCHOR):
        snapshot=store.retain_state(path,8192)
        if snapshot[0] is None:
            raise r.RecoveryError("managed profile record missing; preserve originals")
        retained[path]=snapshot
    return retained


def require_profile(retained):
    from . import store
    try:
        for path,snapshot in retained.items():
            store.verify_retained_state(path,8192,snapshot)
    except (OSError,ValueError) as exc:
        raise r.RecoveryError("managed profile identity changed; preserve originals") from exc


def _profile_preimage(state, directory):
    return (r._raw(state / BINDING, 8192), r._raw(directory / BINDING, 8192),
            r._raw(directory / ANCHOR, 8192))


def _verify_bound(state, config, directory, *, with_raw=False, with_custody=False):
    """Private bootstrap check; never removes or bypasses quarantine for callers."""
    _private_directory(state)
    _private_directory(directory)
    profile = r._profile(config)
    expected = _binding(profile, state, directory)
    retained=retain_profile(state,directory)
    preimage=tuple(value[0] for value in retained.values())
    if r._json(preimage[0]) != expected or r._json(preimage[1]) != expected:
        raise r.RecoveryError("managed state/vault binding mismatch; preserve originals")
    anchor = r._json(preimage[2])
    if (not isinstance(anchor, dict) or set(anchor) != {"schema", "product", "profile", "generation", "archive_sha256"}
            or type(anchor["schema"]) is not int or anchor["schema"] != 1
            or anchor["product"] != r.PRODUCT or anchor["profile"] != profile
            or not isinstance(anchor["generation"], str) or not r.NAME.fullmatch(anchor["generation"])):
        raise r.RecoveryError("invalid managed generation anchor")
    paths = r._generations(directory)
    anchored = directory / anchor["generation"]
    if anchored not in paths:
        raise r.RecoveryError("anchored generation missing or changed; do not initialize empty")
    snapshot,info=r._retain_archive(anchored,profile,anchor["archive_sha256"])
    require_profile(retained)
    r._verify_retained_archive(anchored,snapshot,info)
    if r._generations(directory)!=paths:
        raise r.RecoveryError("managed binding or generation inventory changed during verification")
    require_profile(retained)
    # A newer, already published generation may exist after an interrupted
    # checkpoint; the previous anchor must still exist until reconciliation.
    report = {"status": "anchored", "generation": anchor["generation"],
              "generations": len(paths), "dispatch_allowed": False}
    if with_custody:
        return report,retained
    return (report,preimage) if with_raw else report


def _new_external(root, config, target):
    if not target.is_absolute() or target.exists() or target.is_symlink():
        raise r.RecoveryError("new absolute destination required; no overwrite")
    dest = r._external(root, config, target)
    if not dest.parent.is_dir():
        raise r.RecoveryError("destination parent must exist")
    return dest


def _inventory(state, records, *, managed=False):
    """Classify names without reading or copying credentials/unknown content."""
    excluded = []
    scanned = 0
    def observe():
        nonlocal scanned
        scanned += 1
        if scanned > r.MAX_FILES * 2 + len(GUARDS) + 8:
            raise r.RecoveryError("state inventory exceeds review scan bound")
    for path in state.iterdir():
        observe()
        if path.name in records:
            continue
        if path.name == "sessions" and path.is_dir() and not path.is_symlink():
            for child in path.iterdir():
                observe()
                member = "sessions/" + child.name
                if member not in records:
                    excluded.append(member)
                    if len(excluded) > r.MAX_FILES:
                        raise r.RecoveryError("unclassified inventory exceeds review bound")
            continue
        if path.name == BINDING and managed and path.is_file() and not path.is_symlink():
            continue
        if managed:
            from . import checkpoint_schedule
            if path.name == checkpoint_schedule.WITNESS and path.is_file() and not path.is_symlink():
                # Independently stored schedule receipt, validated by the schedule
                # guard rather than recursively copied into a referenced archive.
                continue
        if path.name in GUARDS and path.is_file() and not path.is_symlink():
            continue
        if path.name == "config.json" and path.is_file() and not path.is_symlink():
            continue  # config/credentials always stay at their original location
        excluded.append(path.name)
        if len(excluded) > r.MAX_FILES:
            raise r.RecoveryError("unclassified inventory exceeds review bound")
    if len(excluded) > r.MAX_FILES:
        raise r.RecoveryError("unclassified inventory exceeds review bound")
    return sorted(excluded)


def _migration_snapshot(state, *, with_custody=False):
    records, custody = r._collect(state, legacy_queue=True, with_generation=True)
    excluded = _inventory(state, records)
    digest = r._hash(json.dumps({"files": {name: r._hash(data) for name, data in sorted(records.items())},
                                  "excluded": excluded}, sort_keys=True,
                                 ensure_ascii=True, separators=(",", ":")).encode("utf-8"))
    _verify_migration_source(state, records, excluded, custody)
    snapshot = (records, excluded, digest)
    return (snapshot, custody) if with_custody else snapshot


def _verify_migration_source(state, records, excluded, custody):
    r._verify_primary_generation(state, custody)
    if _inventory(state, records) != excluded:
        raise r.RecoveryError("legacy inventory changed; preserve originals")
    r._verify_primary_generation(state, custody)


def checkpoint_plan(paths, anchor, records, latest, *, schedule=None):
    """Describe the existing safe offline recovery action, never execute it."""
    anchored=next(i for i,path in enumerate(paths) if path.name==anchor["generation"])
    unanchored=len(paths)-anchored-1
    changed=sum(records.get(name)!=raw for name,raw in latest.items())
    added=len(set(records)-set(latest))
    exact=changed==0 and added==0
    excess=max(0,len(paths)-r.MAX_GENERATIONS)
    if excess and not exact:
        action="independent_review"
    elif excess:
        action="reconcile_retention"
    elif not exact:
        action="checkpoint_current_state"
    elif unanchored:
        action="reconcile_published_checkpoint"
    else:
        action="none"
    if schedule in ("schedule_pending_review","schedule_invalid","schedule_clock_review"):
        action="review_schedule"
    return {"action":action,"unanchored_generations":unanchored,
            "excess_generations":excess,"changed_records":changed,"new_records":added,
            "latest_matches_primary":exact,"automatic_retry_allowed":False,
            "dispatch_allowed":False}


def status(root, config):
    """Bounded, read-only projection: no paths, IDs, payloads or authority."""
    result = {"status": "not_managed", "verified_generations": 0,
              "redundancy_ready": False, "checkpoint_current": False,
              "dispatch_allowed": False, "activation_allowed": False}
    if not config.get("managed_recovery"):
        return result
    result["status"] = "recovery_required"
    try:
        state = cfg.state_dir(root, config)
        directory = r.vault(root, config)
        anchor,profile_custody=verify(root,config,directory,with_custody=True)
        profile = r._profile(config)
        paths,chain,archive_generation=r._generation_chain(directory,profile,with_generation=True)
        snapshots = [snapshot[1] for snapshot in chain]
        result["verified_generations"] = len(snapshots)
        result["redundancy_ready"] = len(snapshots) >= 2
        from . import checkpoint_schedule
        result["schedule"] = checkpoint_schedule.status(root, config)
        for name, held in (("promotion-intent.json", "promotion_pending"),
                           ("promotion-witness.json", "promotion_pending"),
                           ("engine.lock", "runtime_review_required")):
            marker = state / name
            if marker.exists() or marker.is_symlink():
                result["status"] = held
                return result
        records,generation=r._collect_profile(root,config,state,snapshots[-1],with_generation=True)
        if not set(snapshots[-1]).issubset(records):
            return result
        r._guard_continuity(snapshots[-1], records)
        excluded = _inventory(state, records, managed=True)
        def verify_observation():
            require_profile(profile_custody)
            if (_inventory(state,records,managed=True)!=excluded
                    or verify(root,config,directory)!=anchor):
                raise r.RecoveryError("profile changed during projection")
            r._verify_profile_generation(root,config,state,generation)
            r._verify_archive_chain(directory,paths,chain,archive_generation)
            require_profile(profile_custody)
        verify_observation()
        if excluded:
            result["status"] = "inventory_review_required"
            result["unclassified_count"] = len(excluded)
            return result
        ext = external_journals.projection(records, r._json)
        result["external_source_count"] = ext["source_count"]
        result["external_journal_count"] = ext["journal_count"]
        result["external_process_cohort_count"] = ext["process_cohort_count"]
        result["external_process_cohort_states"] = ext["process_cohort_states"]
        result["external_process_cohort_members"] = ext["process_cohort_members"]
        result["external_unclassified_count"] = ext["excluded_count"]
        conflicts = runtime_journals.cross_inventory_conflicts(records, r._json)
        result["cross_inventory"] = conflicts
        result["checkpoint_plan"]=checkpoint_plan(paths,anchor,records,snapshots[-1],
                                                   schedule=result["schedule"]["status"])
        if len(paths) > r.MAX_GENERATIONS:
            result["status"] = "retention_review_required"
        elif anchor["generation"] != paths[-1].name or records != snapshots[-1]:
            result["status"] = "checkpoint_pending"
        else:
            result["checkpoint_current"] = True
            runtime = runtime_journals.projection({name: r._json(records[name]) for name in runtime_journals.NAMES if name in records})
            result["runtime_journal_count"] = runtime["journal_count"] + ext["journal_count"]
            result["process_cohort"] = runtime["process_cohort"]
            result["historical_package_result_count"] = runtime["historical_package_result_count"] + ext["historical_package_result_count"]
            result["status"] = ("runtime_review_required" if runtime["status"] == "runtime_review_required" or ext["review_required"] or conflicts["review_required"] else
                                "external_inventory_review_required" if ext["excluded_count"] else
                                "protected" if result["redundancy_ready"] else "baseline_only")
            if result["schedule"]["status"] in ("schedule_pending_review", "schedule_invalid", "schedule_clock_review"):
                result["status"] = result["schedule"]["status"]
        verify_observation()
    except (OSError, ValueError, RuntimeError, TypeError, RecursionError, StopIteration):
        # A failed closing observation must not advertise a plan or verified copies.
        result={"status":"recovery_required","verified_generations":0,
                "redundancy_ready":False,"checkpoint_current":False,
                "dispatch_allowed":False,"activation_allowed":False}
    return result


def _migration_snapshot_managed(state):
    records = r._collect(state)
    return records, _inventory(state, records, managed=True)


def require_checkpoint(root, config):
    report = status(root, config)
    if report.get("schedule", {}).get("status") in ("schedule_pending_review", "schedule_invalid", "schedule_clock_review"):
        raise r.RecoveryError("managed mutation held by checkpoint schedule; independent review required")
    if report["status"] not in ("protected", "baseline_only"):
        raise r.RecoveryError("managed mutation held: " + report["status"] +
                              "; inspect profile-status and reconcile checkpoint, do not replay")


def operation(root, config):
    # Covers the gap between a ledger commit and its automatic checkpoint.
    return try_file_lock(cfg.state_dir(root, config) / "profile-operation.lock")


def create(root, source_config, destination, vault_path):
    """Create a new EMPTY offline profile; do not adopt or move legacy state."""
    source = cfg.state_dir(root, source_config)
    if source.exists():
        if not source.is_dir() or source.is_symlink():
            raise r.RecoveryError("legacy state location requires review")
        # Even an unknown file could be a durable source record. Do not
        # create a competing fresh profile over an existing state inventory.
        if any(path.name not in GUARDS and path.name != "config.json" for path in source.iterdir()):
            raise r.RecoveryError("existing state requires migration-preview; no fresh reset")
    dest = _new_external(root, source_config, destination)
    vault = _new_external(root, source_config, vault_path)
    if r._overlaps(dest, vault):
        raise r.RecoveryError("profile and vault must not overlap")
    dest.mkdir(mode=0o700)
    marker = dest / INITIALIZING
    initializing = {"schema": 1, "product": r.PRODUCT, "status": "incomplete",
                    "dispatch_allowed": False}
    save_json(marker, initializing)
    state = dest / "state"
    state.mkdir(mode=0o700)
    vault.mkdir(mode=0o700)
    _private_directory(state)
    _private_directory(vault)
    profile = uuid.uuid4().hex
    config = cfg.default_config()
    config.update(state_dir=str(state), recovery_vault=str(vault),
                  recovery_profile_id=profile, managed_recovery=True,
                  worktree_root=str(cfg.worktree_root(root, source_config).resolve()))
    for provider in config["providers"]:
        provider["enabled"] = False
    if cfg.validate(config):
        raise r.RecoveryError("new offline profile configuration is invalid")
    save_json(state / "ledger.json", ledger._empty())
    save_json(state / "queue.json", {"version": queue.VERSION, "items": []})
    records = r._collect(state)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    generation = f"generation-{stamp}-{uuid.uuid4().hex}.json"
    target, target_snapshot, target_info = r._write_generation(vault, generation, records, profile)
    binding = _binding(profile, state, vault)
    save_json(state / BINDING, binding, expected_raw=None)
    save_json(vault / BINDING, binding, expected_raw=None)
    r._verify_retained_archive(target, target_snapshot, target_info)
    if target_snapshot[1] != records:
        raise r.RecoveryError("initial generation changed before profile binding")
    write_anchor(vault, target, profile, expected_raw=None,
                 expected_archive_sha256=target_snapshot[2])
    # Publish the explicit config only after all required data is verified.
    config_path = dest / "config.json"
    save_json(config_path, config)

    def verify_bootstrap():
        anchored = _verify_bound(state, config, vault)
        if (anchored["generation"] != generation or anchored["generations"] != 1
                or r._collect(state) != records
                or _inventory(state, records, managed=True)
                or not r._verify_retained_archive(target, target_snapshot, target_info)
                or r._json(r._raw(config_path, r.MAX_STATE_BYTES)) != config
                or _read(marker) != initializing):
            raise r.RecoveryError("bootstrap inventory changed; preserve initialization quarantine")

    # State_dir intentionally refuses the initializing profile. Check its
    # exact private records directly before removing the quarantine marker.
    verify_bootstrap()
    verify_bootstrap()
    marker.unlink()
    verify(root, config, vault)
    return {"status": "profile_ready", "config": str(config_path),
            "generation": generation, "dispatch_allowed": False,
            "legacy_modified": False}


def _queue_version(records):
    if "queue.json" not in records:
        return None
    return r._json(records["queue.json"]).get("version", 1)


def migration_preview(root, config):
    """A read-only bounded snapshot of the legacy core; no profile mutation."""
    if config.get("managed_recovery"):
        raise r.RecoveryError("managed profile already exists; use recovery preview")
    state = cfg.state_dir(root, config)
    (records, excluded, digest), custody = _migration_snapshot(state, with_custody=True)
    _verify_migration_source(state, records, excluded, custody)
    return {"status": "partial_inventory_review" if excluded else "migration_review_available",
            "files": len(records), "excluded_count": len(excluded), "source_digest": digest,
            "source_queue_version": _queue_version(records), "candidate_queue_version": queue.VERSION if "queue.json" in records else None,
            "dispatch_allowed": False, "activation_allowed": False}


def stage_migration(root, config, expected_digest, destination):
    """Lock and recheck the exact preview before byte-exact quarantine staging."""
    if config.get("managed_recovery"):
        raise r.RecoveryError("managed profile already exists; use recovery preview")
    state = cfg.state_dir(root, config)
    dest = _new_external(root, config, destination)
    if not state.is_dir():
        raise r.RecoveryError("legacy state missing")
    # Lock all existing writer domains in the same order as checkpoint.
    with try_file_lock(state / "engine.lock.guard"), ledger.writer(root, config), queue._writer(root, config), try_file_lock(state / "control.lock"), try_file_lock(state / "progress.lock"), try_file_lock(state / "sessions.lock"), runtime_journals.guards(state):
        (records, excluded, digest), source_custody = _migration_snapshot(state, with_custody=True)
        if digest != expected_digest:
            raise r.RecoveryError("legacy preview is stale; no migration written")
        if excluded:
            raise r.RecoveryError("unclassified legacy records require independent review before staging")
        _verify_migration_source(state, records, excluded, source_custody)
        result, root_identity, written = r._restore_records(
            root, config, "legacy-preview-" + digest, records, dest, (),
            finalize=False, with_custody=True)
        incomplete = dict(result)
        marker = dest / r.REVIEW_MARKER
        version = _queue_version(records)
        normalized_bytes = None
        normalized_custody = None
        result["source_queue_version"] = version
        result["candidate_queue_version"] = queue.VERSION if version is not None else None
        if version == 1:
            source_queue = r._json(records["queue.json"])
            normalized = queue.normalize_document(source_queue)
            candidate = dest / "normalized" / "queue.json"
            candidate.parent.mkdir(mode=0o700)
            save_json(candidate, normalized, expected_raw=None)
            candidate_snapshot = r._retain_review_file(candidate, r.MAX_STATE_BYTES)
            normalized_custody = ({candidate.parent: runtime_journals._directory_generation(candidate.parent)},
                                  {candidate: (r.MAX_STATE_BYTES, candidate_snapshot)})
            restored = r._json(candidate_snapshot[0])
            if restored != normalized:
                raise r.RecoveryError("normalized queue verification failed; preserve quarantine")
            # Revalidate the complete projected inventory against the ledger,
            # without replacing the byte-exact old queue in data/.
            normalized_bytes = candidate_snapshot[0]
            projected = {**records, "queue.json": normalized_bytes}
            r._validate_files(projected)
            result["normalized_queue_sha256"] = r._hash(normalized_bytes)

        def verify_destination():
            if r._vault_identity(dest) != root_identity:
                raise r.RecoveryError("migration quarantine directory changed")
            r._verify_review_generation(({}, written))
            if r._json(written[marker][1][0]) != incomplete:
                raise r.RecoveryError("migration quarantine marker changed; preserve originals")
            allowed = ("normalized",) if normalized_bytes is not None else ()
            (actual, unexpected), inventory_custody = r._review_inventory(
                dest, records, allowed_root=allowed, with_generation=True)
            if actual != {name: r._hash(data) for name, data in records.items()} or unexpected:
                raise r.RecoveryError("migration inventory changed; preserve incomplete quarantine")
            if normalized_bytes is not None:
                from itertools import islice
                folder = dest / "normalized"
                if (not folder.is_dir() or folder.is_symlink()
                        or getattr(folder, "is_junction", lambda: False)()
                        or list(islice(folder.iterdir(), 2)) != [folder / "queue.json"]
                        or r._raw(folder / "queue.json", r.MAX_STATE_BYTES) != normalized_bytes):
                    raise r.RecoveryError("normalized migration inventory changed; preserve incomplete quarantine")
                r._verify_review_generation(normalized_custody)
            r._verify_review_generation(inventory_custody)
            r._verify_review_generation(({}, written))

        verify_destination()
        _verify_migration_source(state, records, excluded, source_custody)
        verify_destination()
        _verify_migration_source(state, records, excluded, source_custody)
        result["status"] = "migration_review_ready"
        result["source_digest"] = digest
        result["activation_allowed"] = False
        result["legacy_modified"] = False
        save_json(marker, result, expected_retained=written[marker][1])
        return result
