"""Bounded recovery coverage for fixed coordination evidence.

These are historical private journals, not proof of live authority. Only the
known names are included; arbitrary manifests, selectors, credentials and
runtime logs remain excluded. A structurally valid interrupted sample can be
preserved, but never authorizes retry, activation or claim release.
"""
from contextlib import contextmanager, ExitStack
import copy

from .store import try_file_lock

CLUSTER = "cluster-journal.json"
SUPERVISOR = "supervisor-cycle.json"
WATCH = "request-watch.json"
CAMPAIGN = "request-campaign.json"
SLOTS = tuple(f"request-slot-{i}.json" for i in range(1, 4))
NAMES = (CLUSTER, SUPERVISOR, WATCH, CAMPAIGN, *SLOTS)
GUARD_NAMES = frozenset({".granada-recovery.lock", "supervisor-cycle.lock",
                         "request-campaign.owner.guard",
                         *(name + ".owner.guard" for name in (WATCH, *SLOTS))})
MARKERS = tuple(name + ".owner" for name in (WATCH, *SLOTS)) + ("request-campaign.owner",)


def _fail(reason):
    # Import lazily to avoid recovery/store dependency cycles.
    from .state_recovery import RecoveryError
    raise RecoveryError(reason)


def validate(name, doc):
    from . import cluster_cycle, supervisor_cycle, orca_request_watch, orca_campaign_watch
    try:
        if name == CLUSTER:
            cluster_cycle.validate_journal(doc)
        elif name == SUPERVISOR:
            supervisor_cycle.validate(doc)
        elif name == CAMPAIGN:
            orca_campaign_watch.validate(doc)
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


def validate_set(docs):
    from . import orca_campaign_watch as campaign, orca_request_watch as watch
    c = docs.get(CAMPAIGN)
    if c is None:
        if any(name in docs for name in SLOTS):
            _fail("orphan campaign slot; preserve original")
        return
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
            if intent is not None and intent["slot"] == idx and intent["baseline"] != watch.snapshot_digest(None):
                _fail("missing inflight slot baseline")
            continue
        if slot["state"] == "journal_review":
            _fail("campaign slot requires independent review")
        if w["ticks"] == slot["ticks"]:
            if slot["state"] != _slot_state(w):
                _fail("campaign slot summary contradicts journal")
            if intent is not None and intent["slot"] == idx and intent["baseline"] != watch.snapshot_digest(w):
                _fail("campaign inflight baseline changed")
        elif (intent is None or intent["slot"] != idx
              or not campaign._matches_checkpoint(intent, w)):
            _fail("unowned or regressed campaign sample")
    return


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
    if new["ticks"] < old["ticks"]:
        _fail("watch counter regressed")
    for flag in ("completed_seen", "exit_seen", "quarantined"):
        if old[flag] and not new[flag]:
            _fail("irreversible watch marker lost")
    if new["ticks"] == old["ticks"] and old != new:
        _fail("watch changed at same tick")
    if (old["exit_seen"] or old["quarantined"]) and old != new:
        _fail("terminal watch changed")
    retained = {row["tick"]: row for row in new["history"]}
    if any(retained[row["tick"]] != row for row in old["history"] if row["tick"] in retained):
        _fail("watch overlapping history changed")


def guard_continuity(previous, current, decode):
    for name in NAMES:
        if name not in previous:
            continue
        if name not in current:
            _fail("previous coordination journal missing")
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
                for key in ("claim_commit", "result", "candidate_review", "handoff_sha", "external_handoff"):
                    if key in active and active[key] != successor.get(key):
                        _fail("cluster intent evidence regressed")
        elif name == SUPERVISOR:
            _prefix(old["history"], new["history"], "supervisor settlement")
            for field in ("quota_holds", "excluded"):
                if any(row not in new[field] for row in old[field]):
                    _fail("supervisor hold disappeared")
            pending = old["pending"]
            if pending is not None:
                successor = new["pending"]
                if successor is not None and successor["request_id"] == pending["request_id"]:
                    _identity(pending, successor, ("request_id", "task_id", "repository", "coordinator", "runtime_id", "master_sha", "created_at", "quota_group"))
                    if pending.get("status") == "accepted":
                        _identity(pending, successor, ("status", "dispatch_id", "accepted_at"))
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
            if old["steps"] == new["steps"] and (old["slots"] != new["slots"] or old["cursor"] != new["cursor"]
                    or (old.get("inflight") is not None and old["inflight"] != new.get("inflight"))):
                _fail("campaign changed without a committed step")
        else:
            _watch_progress(old, new)
