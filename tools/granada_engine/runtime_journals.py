"""Bounded recovery coverage for fixed coordination evidence.

These are historical private journals, not proof of live authority. Only the
known names are included; arbitrary manifests, selectors, credentials and
runtime logs remain excluded. A structurally valid interrupted sample can be
preserved, but never authorizes retry, activation or claim release.
"""
from contextlib import contextmanager, ExitStack
import copy
import json
from pathlib import Path

from .store import try_file_lock

CLUSTER = "cluster-journal.json"
SUPERVISOR = "supervisor-cycle.json"
WATCH = "request-watch.json"
CAMPAIGN = "request-campaign.json"
SLOTS = tuple(f"request-slot-{i}.json" for i in range(1, 4))
COHORT = "process-cohort.json"
COHORT_ORIGIN = "process-cohort-origin.json"
COHORT_WITNESS = "process-cohort-witness.json"
COHORT_GUARD = COHORT + ".lock"
RESULT = "package-result.json"
NAMES = (CLUSTER, SUPERVISOR, WATCH, CAMPAIGN, *SLOTS, COHORT, COHORT_ORIGIN, COHORT_WITNESS, RESULT)
GUARD_NAMES = frozenset({".granada-recovery.lock", "supervisor-cycle.lock",
                         "request-campaign.owner.guard", COHORT_GUARD,
                         *(name + ".owner.guard" for name in (WATCH, *SLOTS))})
MARKERS = tuple(name + ".owner" for name in (WATCH, *SLOTS)) + ("request-campaign.owner",)


def _fail(reason):
    # Import lazily to avoid recovery/store dependency cycles.
    from .state_recovery import RecoveryError
    raise RecoveryError(reason)


def slot_names(names, count=None):
    """Reserved campaign namespace: never silently ignore an extra slot."""
    allowed = set(SLOTS if count is None else SLOTS[:count])
    observed = set()
    for name in names:
        folded = name.casefold()
        if folded.startswith("request-slot-") and folded.endswith(".json"):
            if name not in allowed:
                _fail("unexpected campaign slot inventory; preserve originals")
            observed.add(name)
    return frozenset(observed)


def slot_inventory(directory, count=None):
    # A case alias must be detected even on case-insensitive Windows.
    # Unrelated files are never opened or adopted.
    names = []
    if directory.exists():
        for index, path in enumerate(directory.iterdir()):
            if index >= 4096:
                _fail("campaign inventory exceeds scan bound")
            names.append(path.name)
    return slot_names(names, count)


def require_writable(path):
    """Direct writer entrypoints must not consume restored or managed evidence."""
    from pathlib import Path
    path = Path(path)
    if path.is_symlink():
        _fail("unsafe journal path")
    resolved = path.resolve()
    for parent in (resolved.parent, *resolved.parent.parents):
        for name in (".granada-recovery-review.json", ".granada-profile-initializing.json",
                     ".granada-profile.json"):
            marker = parent / name
            if marker.exists() or marker.is_symlink():
                _fail("quarantined or managed profile cannot run coordination writers")


def byte_limit(name):
    if name == RESULT:
        from .package_result_evidence import MAX_BYTES
        return MAX_BYTES
    if name == COHORT_ORIGIN:
        return 4096
    if name in (COHORT, COHORT_WITNESS):
        from .process_cohort import MAX_BYTES
        return MAX_BYTES
    if name == CAMPAIGN:
        from .orca_campaign_watch import MAX_STATE
        return MAX_STATE
    if name == WATCH or name in SLOTS:
        from .orca_request_watch import MAX_JOURNAL
        return MAX_JOURNAL
    if name == CLUSTER:
        from .cluster_cycle import MAX_JOURNAL_BYTES
        return MAX_JOURNAL_BYTES
    from .supervisor_intent import MAX_JOURNAL_BYTES
    return MAX_JOURNAL_BYTES


def validate(name, doc):
    from . import cluster_cycle, supervisor_cycle, orca_request_watch, orca_campaign_watch, process_cohort
    try:
        if name == CLUSTER:
            cluster_cycle.validate_journal(doc)
        elif name == SUPERVISOR:
            supervisor_cycle.validate(doc)
        elif name == CAMPAIGN:
            orca_campaign_watch.validate(doc)
        elif name in (COHORT, COHORT_WITNESS):
            process_cohort.validate(doc)
        elif name == COHORT_ORIGIN:
            process_cohort.validate_origin(doc)
        elif name == RESULT:
            from .package_result_evidence import validate_document
            validate_document(doc)
        elif name == WATCH or name in SLOTS:
            orca_request_watch.validate(doc)
        else:
            _fail("unsupported coordination journal")
    except (ValueError, TypeError, KeyError, RecursionError, RuntimeError) as exc:
        _fail("invalid coordination journal; preserve original")


def secret_projection(name, doc):
    """The validated campaign sample nonce is not an auth/lease credential.

    Preserve exact private bytes, including random identity salt and sample
    nonce; exclude only that specific validated nonce from generic key scan.
    Never exempt arbitrary token fields or export selectors/credentials.
    """
    if name == CAMPAIGN and doc.get("inflight") is not None:
        projected = copy.deepcopy(doc)
        projected["inflight"].pop("token")
        return projected
    return doc


@contextmanager
def guards(state):
    """Acquire real existing writer domains in campaign-before-slot order.

    Nonblocking; stale marker is unresolved evidence, not permission to
    remove it. Locks are never removed, and no process is started.
    """
    with ExitStack() as stack:
        stack.enter_context(try_file_lock(state / ".granada-recovery.lock"))
        stack.enter_context(try_file_lock(state / "supervisor-cycle.lock"))
        stack.enter_context(try_file_lock(state / "request-campaign.owner.guard"))
        for name in (WATCH, *SLOTS):
            stack.enter_context(try_file_lock(state / (name + ".owner.guard")))
        stack.enter_context(try_file_lock(state / COHORT_GUARD))
        if any((state / name).exists() or (state / name).is_symlink() for name in MARKERS):
            _fail("coordination ownership marker remains; preserve and review")
        yield


def _slot_state(w):
    if w["quarantined"]:
        return "quarantined"
    if w["exit_seen"]:
        return "exit_review"
    if not w["ticks"]:
        return "unobserved"
    return "observed" if w["history"][-1]["status"] == "correlated" else "review_required"


def validate_result_binding(records):
    if RESULT not in records:
        return
    from . import package_result_evidence as evidence
    try:
        evidence.validate_bytes(records[RESULT],records[WATCH])
    except (ValueError,TypeError,KeyError,RecursionError) as exc:
        _fail("package result/watch pair invalid; preserve original")


def validate_set(docs):
    from . import orca_campaign_watch as campaign, orca_request_watch as watch, process_cohort
    if RESULT in docs:
        if WATCH not in docs:
            _fail("package result missing retained request watch")
        from . import package_result_evidence as evidence
        evidence.validate_document(docs[RESULT])
        w=watch.validate(docs[WATCH])
        if not w["exit_seen"] or w["quarantined"] or not w["completed_seen"] or not watch._hash(w.get("custody_digest")):
            _fail("package result missing terminal custody anchor")
    # Archive even interrupted/missing-copy evidence, but never allow it to
    # become live evidence. Existing generation membership remains mandatory.
    process_cohort.inventory_projection(docs.get(COHORT),docs.get(COHORT_ORIGIN),
                                        docs.get(COHORT_WITNESS))
    c = docs.get(CAMPAIGN)
    if c is None:
        if any(name in docs for name in SLOTS):
            _fail("orphan campaign slot; preserve original")
        return
    slot_names(docs, len(c["slots"]))
    intent = c.get("inflight")
    for idx, name in enumerate(SLOTS):
        w = docs.get(name)
        if idx >= len(c["slots"]):
            if w is not None:
                _fail("unexpected campaign slot")
            continue
        slot = c["slots"][idx]
        if w is None:
            if slot["ticks"] or slot["state"] != "unobserved":
                _fail("recorded campaign slot missing")
            if intent is not None and intent["slot"] == idx and (
                    not campaign._baseline_matches(intent,None)):
                _fail("missing inflight slot baseline")
            continue
        if slot["state"] == "journal_review":
            _fail("campaign slot requires independent review")
        if w["ticks"] == slot["ticks"]:
            if "journal_digest" in slot and watch.snapshot_digest(w)!=slot["journal_digest"]:
                _fail("campaign slot identity digest changed")
            if slot["state"] != _slot_state(w):
                _fail("campaign slot summary contradicts journal")
            if intent is not None and intent["slot"] == idx and (
                    not campaign._baseline_matches(intent,w)):
                _fail("campaign inflight baseline changed")
        elif (intent is None or intent["slot"] != idx
              or not campaign._matches_checkpoint(intent, w)):
            _fail("unowned or regressed campaign sample")
    return


def projection(docs):
    """Historical structural counts only; no identity, paths, or dispatch."""
    validate_set(docs)
    cluster = docs.get(CLUSTER, {})
    supervisor = docs.get(SUPERVISOR, {})
    watches = [docs[name] for name in (WATCH, *SLOTS) if name in docs]
    campaign = docs.get(CAMPAIGN, {})
    from . import process_cohort
    cohort = process_cohort.inventory_projection(docs.get(COHORT),docs.get(COHORT_ORIGIN),
                                                 docs.get(COHORT_WITNESS))
    unresolved = (cluster.get("active") is not None or supervisor.get("pending") is not None
                  or supervisor.get("capacity_review_required") is True
                  or bool(watches) or campaign.get("inflight") is not None
                  or bool(campaign.get("steps")) or cohort is not None)
    return {"status": "runtime_review_required" if unresolved else
                    "historical_records" if any(name in docs for name in NAMES) else "not_observed",
            "journal_count": sum(name in docs for name in NAMES),
            "cluster_attempts": len(cluster.get("attempted", [])),
            "cluster_outstanding": cluster.get("active") is not None,
            "supervisor_outstanding": supervisor.get("pending") is not None,
            "supervisor_capacity_review_required": supervisor.get("capacity_review_required") is True,
            "quota_hold_count": len(supervisor.get("quota_holds", [])),
            "account_edge_count": len(supervisor.get("account_edges", [])),
            "watch_count": len(watches), "watch_ticks": sum(w["ticks"] for w in watches),
            "watch_held_count": sum(w["quarantined"] or w["exit_seen"] for w in watches),
            "watch_exit_awaiting_completion_count":sum("pending_exit_tick" in w
                         and not w["quarantined"] and not w["exit_seen"] for w in watches),
            "watch_custody_anchor_count": sum(w.get("custody_digest") is not None for w in watches),
            "campaign_inflight": campaign.get("inflight") is not None,
            "campaign_anchored_slots": sum("journal_digest" in slot for slot in campaign.get("slots",[])),
            "campaign_legacy_slots": sum(slot["ticks"]>0 and "journal_digest" not in slot for slot in campaign.get("slots",[])),
            "process_cohort": cohort,
            "historical_package_result_count": int(RESULT in docs),
            "historical_only": True, "dispatch_allowed": False, "retry_allowed": False,
            "claim_mutation_allowed": False, "activation_allowed": False}


def cross_inventory_conflicts(records, decode):
    """Compare task and retained result identities across stored source groups.

    Preserve duplicate or ambiguous evidence in backups; it is NOT independent
    proof of multiple workers or permission to pick a winning journal. Return
    only counts, never task/repo IDs, source paths or a release instruction.
    """
    from . import external_journals as ext
    inventories = [records, *ext.groups(records).values()]
    task_sources, active_repos = {}, {}
    active_tasks, terminal_tasks = set(), set()
    result_copies, result_envelopes, watch_envelopes = {}, {}, {}
    for index, inventory in enumerate(inventories):
        if RESULT in inventory:
            doc=decode(inventory[RESULT])
            validate(RESULT,doc)
            validate_result_binding(inventory)
            proof=doc["commitment"]
            identity=doc["result_evidence_sha256"]
            result_copies.setdefault(identity,set()).add(index)
            result_envelopes.setdefault(proof["envelope"],set()).add(identity)
            watch_envelopes.setdefault(proof["watch"],set()).add(proof["envelope"])
        if CLUSTER not in inventory:
            continue
        doc = decode(inventory[CLUSTER])
        validate(CLUSTER, doc)
        for row in doc["history"]:
            task_sources.setdefault(row["task_id"], set()).add(index)
            terminal_tasks.add(row["task_id"])
        row = doc["active"]
        if row is not None:
            task_sources.setdefault(row["task_id"], set()).add(index)
            active_tasks.add(row["task_id"])
            active_repos.setdefault(row["repository"].casefold(), set()).add(index)
    conflicts = {"duplicate_task_identities": sum(len(groups) > 1 for groups in task_sources.values()),
                 "overlapping_active_repositories": sum(len(groups) > 1 for groups in active_repos.values()),
                 "active_terminal_overlaps": len(active_tasks & terminal_tasks),
                 "duplicated_result_identities":sum(len(v)>1 for v in result_copies.values()),
                 "multiple_results_per_envelope":sum(len(v)>1 for v in result_envelopes.values()),
                 "watch_envelope_overlaps":sum(len(v)>1 for v in watch_envelopes.values())}
    return {**conflicts,"distinct_result_commitments":len(result_copies),
            "review_required": any(conflicts.values()),
            "duplicate_workers_proven": False, "dispatch_allowed": False}


def read_projection(root, config):
    """Read only fixed bounded files twice; unknown or changing state is held."""
    from . import config as cfg, state_recovery as r, external_journals as ext
    state = cfg.state_dir(root, config)
    try:
        records, generation = collect(state,with_generation=True)
        previous = {}
        profile_custody=None
        if config.get("recovery_vault"):
            directory = r.vault(root, config)
            if config.get("managed_recovery"):
                from . import recovery_profile
                _,profile_custody=recovery_profile.verify(root,config,directory,with_custody=True)
            paths,snapshots,archive_generation=r._generation_chain(directory,r._profile(config),with_generation=True)
            previous=snapshots[-1][1] if snapshots else {}
            guard_continuity(previous, records, r._json)
        first = {name: r._json(data) for name, data in records.items()}
        result = projection(first)
        external, external_generation = ext.collect(root, config, previous,with_generation=True)
        summary = ext.projection(external, r._json)
        conflicts = cross_inventory_conflicts({**records, **external}, r._json)
        result["cross_inventory"] = conflicts
        result["external_source_count"] = summary["source_count"]
        result["external_journal_count"] = summary["journal_count"]
        result["external_unclassified_count"] = summary["excluded_count"]
        result["historical_package_result_count"] += summary["historical_package_result_count"]
        result["external_process_cohort_count"] = summary["process_cohort_count"]
        result["external_process_cohort_states"] = summary["process_cohort_states"]
        result["external_process_cohort_members"] = summary["process_cohort_members"]
        result["journal_count"] += summary["journal_count"]
        if summary["review_required"] or summary["excluded_count"] or conflicts["review_required"]:
            result["status"] = "runtime_review_required"
        elif summary["journal_count"] and result["status"] == "not_observed":
            result["status"] = "historical_records"
        if any((state / name).exists() or (state / name).is_symlink() for name in MARKERS):
            result["status"] = "runtime_review_required"
        ext.verify_generation(root,config,external_generation)
        verify_generation(state,generation)
        if config.get("recovery_vault"):
            r._verify_archive_chain(directory,paths,snapshots,archive_generation)
            ext.verify_generation(root,config,external_generation)
            verify_generation(state,generation)
            if profile_custody is not None:
                recovery_profile.require_profile(profile_custody)
        return result
    except (OSError, ValueError, TypeError, RuntimeError, RecursionError):
        return {"status": "runtime_review_required", "journal_count": None,
                "historical_only": True, "dispatch_allowed": False, "retry_allowed": False,
                "claim_mutation_allowed": False, "activation_allowed": False}


def _directory_generation(state):
    import stat
    state = Path(state)
    if any(p.is_symlink() or getattr(p,"is_junction",lambda:False)()
           for p in (state,*state.parents)):
        _fail("unsafe coordination source")
    try:
        info=state.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISDIR(info.st_mode) or getattr(info,"st_file_attributes",0)
            & getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0x400)):
        _fail("unsafe coordination source")
    return (info.st_dev,info.st_ino,info.st_mtime_ns,info.st_ctime_ns)


def verify_generation(state, generation):
    """Check all fixed entries, including absence, after the consumer's work."""
    from . import store
    directory, inventory, retained = generation
    try:
        if _directory_generation(state)!=directory or slot_inventory(state)!=inventory:
            _fail("coordination directory or inventory changed")
        for name, snapshot in retained.items():
            store.verify_retained_state(state/name,byte_limit(name),snapshot)
        if _directory_generation(state)!=directory or slot_inventory(state)!=inventory:
            _fail("coordination directory or inventory changed")
    except (OSError,ValueError) as exc:
        _fail("coordination generation changed; preserve originals")


def collect(state, *, with_generation=False):
    from . import state_recovery as r, store
    records, docs, retained = {}, {}, {}
    directory = _directory_generation(state)
    inventory = slot_inventory(state)
    try:
        for name in NAMES:
            try:
                retained[name]=store.retain_state(state/name,byte_limit(name))
            except (OSError,ValueError):
                _fail("missing or unsafe coordination record; preserve originals")
            data=retained[name][0]
            if data is not None:
                doc = r._json(data)
                validate(name, doc)
                r._no_secrets(secret_projection(name, doc))
                records[name], docs[name] = data, doc
    except OSError as exc:
        _fail("missing or unsafe coordination record; preserve originals")
    if slot_inventory(state) != inventory or slot_names(records) != inventory:
        _fail("campaign inventory changed during collection")
    validate_set(docs)
    validate_result_binding(records)
    generation=(directory,inventory,retained)
    verify_generation(state,generation)
    return (records,generation) if with_generation else records


def _external_excluded(source, records):
    """Only fixed records; count unknown names, never read unknown bytes."""
    excluded = []
    for index, path in enumerate(source.iterdir()):
        if index >= 512:
            _fail("external coordination inventory exceeds scan bound")
        if path.name in records:
            continue
        if path.name in GUARD_NAMES and path.is_file() and not path.is_symlink():
            continue
        if path.name in MARKERS:
            _fail("coordination ownership marker remains")
        excluded.append(path.name)
    return sorted(excluded)


def verify_external_generation(source, retained):
    generation, excluded = retained
    names=generation[2]
    records={name:snapshot[0] for name,snapshot in names.items() if snapshot[0] is not None}
    if _external_excluded(source,records)!=excluded:
        _fail("external coordination inventory changed")
    verify_generation(source,generation)


def _external_snapshot(source, *, with_generation=False):
    from . import state_recovery as r
    records,generation = collect(source,with_generation=True)
    if not records:
        _fail("no known coordination evidence to stage")
    excluded = _external_excluded(source,records)
    digest = r._hash(json.dumps({"files": {name: r._hash(data) for name, data in sorted(records.items())},
                                  "excluded": sorted(excluded)}, sort_keys=True,
                                 separators=(",", ":"), ensure_ascii=True).encode("utf-8"))
    retained=(generation,excluded)
    verify_external_generation(source,retained)
    return (records,excluded,digest,retained) if with_generation else (records,excluded,digest)


def _external_source(root, config, source):
    from . import state_recovery as r, recovery_profile
    source = r._external(root, config, source, protect_sources=False)
    if config.get("recovery_vault") and r._overlaps(source, Path(config["recovery_vault"]).resolve()):
        _fail("runtime source overlaps recovery vault")
    recovery_profile._private_directory(source)
    # An evidence review directory is not itself a source of new authority.
    require_writable(source / "source-review.json")
    return source


def external_preview(root, config, source):
    """Explicit read-only preview of a standalone private coordination folder."""
    from . import state_recovery as r
    source = _external_source(root, config, source)
    records, excluded, digest, retained = _external_snapshot(source,with_generation=True)
    result = projection({name: r._json(data) for name, data in records.items()})
    verify_external_generation(source,retained)
    return {**result, "status": "partial_review_available" if excluded else "review_available",
            "source_digest": digest, "excluded_count": len(excluded)}


def external_stage(root, config, source, expected_digest, destination):
    """Recheck exact source under its real writer locks, stage quarantined bytes."""
    from . import state_recovery as r, recovery_profile
    source = _external_source(root, config, source)
    dest = recovery_profile._new_external(root, config, destination)
    if r._overlaps(source, dest):
        _fail("review destination overlaps source")
    with guards(source):
        records, excluded, digest, retained = _external_snapshot(source,with_generation=True)
        if digest != expected_digest:
            _fail("external review digest changed")
        verify_external_generation(source,retained)
        report = r._restore_records(root, config, "runtime-review-" + digest,
                                    records, dest, (source,), finalize=False)
        verify_external_generation(source,retained)
        report.update(status="partial_review_ready" if excluded else "runtime_review_ready",
                      source_digest=digest, excluded_count=len(excluded),
                      activation_allowed=False, retry_allowed=False,
                      historical_only=True, source_modified=False)
        from .store import save_json
        verify_external_generation(source,retained)
        save_json(dest / r.REVIEW_MARKER, report)
        return report


def _prefix(old, new, label):
    if new[:len(old)] != old:
        _fail(label + " history regressed or changed")


def _identity(old, new, keys):
    if any(old.get(k) != new.get(k) for k in keys):
        _fail("coordination identity changed")


def _watch_progress(old, new):
    _identity(old, new, ("salt", "selector_digest"))
    if old["dispatch_digest"] is not None and old["dispatch_digest"] != new["dispatch_digest"]:
        _fail("watch dispatch identity changed")
    if old.get("custody_digest") is not None and old["custody_digest"] != new.get("custody_digest"):
        _fail("watch custody identity changed")
    if new["ticks"] < old["ticks"]:
        _fail("watch counter regressed")
    for flag in ("completed_seen", "exit_seen", "quarantined"):
        if old[flag] and not new[flag]:
            _fail("irreversible watch marker lost")
    old_exit,new_exit=old.get("pending_exit_tick"),new.get("pending_exit_tick")
    if ((old_exit is not None and old_exit!=new_exit)
            or (old_exit is None and new_exit is not None and new_exit<=old["ticks"])):
        _fail("pending exit observation marker changed")
    if new["ticks"] == old["ticks"] and old != new:
        _fail("watch changed at same tick")
    if (old["exit_seen"] or old["quarantined"]) and old != new:
        _fail("terminal watch changed")
    if old["history"] and new["history"]:
        from .orca_request_watch import _timestamp, request_regression
        # A bounded suffix may have no overlapping row. It is still usable
        # when the two retained generations join at adjacent ticks; an
        # unobserved gap cannot establish continuity of irreversible state.
        last, first = old["history"][-1], new["history"][0]
        if first["tick"] > last["tick"] + 1:
            _fail("watch history gap across generations; independent review required")
        if (_timestamp(new["history"][-1]["at"]) < _timestamp(last["at"])
                or (first["tick"] > last["tick"] and _timestamp(first["at"]) < _timestamp(last["at"]))):
            _fail("watch clock regressed across generations")
        if any(row["tick"] > old["ticks"] and row["status"] != "identity_conflict"
                and request_regression(row["state"], row["binding"],
                                       dispatch_seen=old["dispatch_digest"] is not None,
                                       completed_seen=old["completed_seen"],
                                       pending_exit_seen=old_exit is not None,liveness=row["liveness"])
                for row in new["history"]):
            _fail("watch request completion regressed across generations" if old["completed_seen"]
                  else "watch bound request regressed across generations")
    retained = {row["tick"]: row for row in new["history"]}
    if any(retained[row["tick"]] != row for row in old["history"] if row["tick"] in retained):
        _fail("watch overlapping history changed")


def _pending_sample_proven(previous, current, old, new, decode):
    """A previously backed-up nonce cannot vanish behind a higher counter."""
    from . import orca_campaign_watch as campaign, orca_request_watch as watch
    intent = old.get("inflight")
    if intent is None or new["steps"] == old["steps"]:
        return
    idx, tick = intent["slot"], intent["ticks"] + 1
    name = SLOTS[idx]
    if new["slots"][idx]["ticks"] < tick or name not in current:
        _fail("previous inflight sample was not accounted for")
    before = decode(previous[name]) if name in previous else None
    after = decode(current[name])
    if before is not None and campaign._matches_checkpoint(intent, before):
        return  # exact proof already preserved in the previous generation
    if (before is None and intent["ticks"] != 0 or
            before is not None and before["ticks"] != intent["ticks"]):
        _fail("previous inflight baseline is ambiguous")
    if not campaign._baseline_matches(intent,before):
        _fail("previous inflight baseline or prefix changed")
    row = next((row for row in after["history"] if row["tick"] == tick), None)
    if not campaign._retains_prior(intent,after):
        _fail("previous inflight identity anchors changed")
    if (row is None or row.get("sample_token") != intent["token"]
            or row.get("sample_baseline") != intent["baseline"] or not watch._hash(row.get("sample_commit"))):
        _fail("previous inflight sample proof missing or replaced; independent review required")
    if after["ticks"]==tick and not campaign._matches_checkpoint(intent,after):
        _fail("previous inflight exact checkpoint seal mismatch")


def guard_continuity(previous, current, decode):
    for name in NAMES:
        if name not in previous:
            continue
        if name not in current:
            _fail("previous coordination journal missing")
        if name == RESULT and previous[name]!=current[name]:
            _fail("immutable package result changed")
        old, new = decode(previous[name]), decode(current[name])
        validate(name, old)
        validate(name, new)
        if old == new:
            continue
        if name == CLUSTER:
            _prefix(old["attempted"], new["attempted"], "cluster attempt")
            _prefix(old["history"], new["history"], "cluster settlement")
            active = old["active"]
            if active is not None:
                successor = next((row for row in new["history"] if row["task_id"] == active["task_id"]), new["active"])
                if successor is None:
                    _fail("cluster intent disappeared")
                _identity(active, successor, ("task_id", "repository", "owner", "branch", "node_id", "base_sha", "target"))
                phases = {"claim_intent": 0, "claimed": 1, "executing": 2, "review_required": 3,
                          "release_intent": 4, "released": 5}
                if (active["phase"] in phases and successor["phase"] in phases and
                        phases[successor["phase"]] < phases[active["phase"]]):
                    _fail("cluster phase regressed")
                if active["phase"] == "reconcile" and successor["phase"] not in ("reconcile", "released"):
                    _fail("ambiguous cluster intent cannot return to execution")
                for key in ("claim_commit", "result", "candidate_review", "handoff_sha", "external_handoff", "contract_schema", "contract_sha256", "targets"):
                    if key in active and active[key] != successor.get(key):
                        _fail("cluster intent evidence regressed")
        elif name == SUPERVISOR:
            if old["version"] != new["version"]:
                _fail("supervisor authority version changed")
            _prefix(old["history"], new["history"], "supervisor settlement")
            if old["version"] == 2:
                if old.get("capacity_review_required") is True:
                    if new.get("capacity_review_required") is not True:
                        _fail("supervisor capacity review disappeared")
                    prior=old["pending"]
                    successor=new["pending"]
                    if ((successor is not None and (prior is None or successor["request_id"]!=prior["request_id"]))
                            or len(new["history"])-len(old["history"])>int(prior is not None)):
                        _fail("supervisor advanced during capacity review")
                _prefix(old["quota_holds"], new["quota_holds"], "supervisor quota history")
                if "account_edges" in old and "account_edges" not in new:
                    _fail("supervisor account edge history disappeared")
                _prefix(old.get("account_edges", []), new.get("account_edges", []),
                        "supervisor account edge")
            else:
                if any(row not in new["quota_holds"] for row in old["quota_holds"]):
                    _fail("supervisor hold disappeared")
            if any(row not in new["excluded"] for row in old["excluded"]):
                _fail("supervisor exclusion disappeared")
            pending = old["pending"]
            if pending is not None:
                successor = new["pending"]
                if successor is not None and successor["request_id"] == pending["request_id"]:
                    fields = ("request_id", "task_id", "repository", "coordinator", "runtime_id", "master_sha", "created_at", "quota_group")
                    if old["version"] == 2:
                        from .supervisor_authority import FIELDS
                        fields += FIELDS
                    _identity(pending, successor, fields)
                    if pending.get("status") == "accepted":
                        _identity(pending, successor, ("status", "dispatch_id", "accepted_at"))
                elif old["version"] == 2:
                    from .supervisor_authority import FIELDS
                    rows = [row for row in new["history"][len(old["history"]):]
                            if row["request_id"] == pending["request_id"]]
                    if len(rows) != 1:
                        _fail("supervisor pending package disappeared")
                    terminal = rows[0]
                    _identity(pending, terminal, ("request_id", "task_id", "repository", "coordinator",
                              "runtime_id", "master_sha", "created_at", "quota_group") + FIELDS)
                    if pending.get("status") == "accepted":
                        _identity(pending, terminal, ("dispatch_id", "accepted_at"))
                elif not any(row["request_id"] == pending["request_id"] and row["task_id"] == pending["task_id"]
                             and row["agent"] == pending["coordinator"] for row in new["history"][len(old["history"]):]):
                    _fail("supervisor pending intent disappeared")
        elif name == CAMPAIGN:
            _identity(old, new, ("fingerprint",))
            if new["steps"] < old["steps"] or len(old["slots"]) != len(new["slots"]):
                _fail("campaign counters regressed")
            for before, after in zip(old["slots"], new["slots"]):
                if after["ticks"] < before["ticks"] or (before["state"] in ("quarantined", "exit_review", "journal_review") and before != after):
                    _fail("campaign terminal or counter regressed")
                if "journal_digest" in before and ("journal_digest" not in after
                        or (before["ticks"]==after["ticks"] and before["journal_digest"]!=after["journal_digest"])):
                    _fail("campaign slot identity digest regressed")
            if old["steps"] == new["steps"] and (old["slots"] != new["slots"] or old["cursor"] != new["cursor"]
                    or (old.get("inflight") is not None and old["inflight"] != new.get("inflight"))):
                _fail("campaign changed without a committed step")
            _pending_sample_proven(previous, current, old, new, decode)
        elif name in (COHORT, COHORT_WITNESS):
            from . import process_cohort
            process_cohort.guard_continuity(old, new)
        elif name == COHORT_ORIGIN:
            _fail("immutable process cohort origin changed")
        elif name == RESULT:
            _fail("immutable package result changed")
        else:
            _watch_progress(old, new)
