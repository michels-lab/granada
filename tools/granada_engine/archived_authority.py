"""Read-only historical authority review of a verified recovery generation.

Local immutable Git objects are read at an explicit SHA. No fetch, checkout,
push, claim change, live worker query, or active-state restoration. A local
object/ancestry match is not proof that it is currently published or genuine.
"""
from collections import Counter, OrderedDict
import os
from pathlib import Path
import re
import subprocess

from . import cluster_review, master_bridge as bridge, quiet_process, strict_json
from . import runtime_journals as j, external_journals as ext, state_recovery as r

SHA = re.compile(r"[0-9a-f]{40}")
MAX_AUTHORITY = 8_000_000
MAX_HISTORY_PAGE = 16
MAX_SNAPSHOTS = 4
MAX_HISTORY_ROWS = 80_000


def _fail():
    raise r.RecoveryError("historical authority evidence unavailable or invalid; preserve generation")


class HistoricalGit:
    """Restricted local Git reader, never the mutable MasterCheckout bridge."""
    def __init__(self, checkout):
        path = Path(checkout)
        if not path.is_absolute() or path.is_symlink() or not path.is_dir():
            _fail()
        self.root = path.resolve(strict=True)
        if not (self.root / ".git").is_dir() or (self.root / ".git").is_symlink():
            _fail()
        self.cache = OrderedDict()

    def _git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
                   GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0",
                   GCM_INTERACTIVE="Never")
        try:
            result = quiet_process.run(["git", "-c", "protocol.allow=never",
                     "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
                     "-c", "maintenance.auto=false", "-C", str(self.root), *args],
                     env=env, stdin=subprocess.DEVNULL, capture_output=True,
                     timeout=30, encoding="utf-8", errors="strict")
        except (OSError, UnicodeError, subprocess.TimeoutExpired):
            _fail()
        if result.returncode:
            _fail()
        return result.stdout.strip()

    def _commit(self, sha):
        if not isinstance(sha, str) or not SHA.fullmatch(sha) or self._git("cat-file", "-t", sha) != "commit":
            _fail()

    def _document(self, sha, path):
        if path not in (bridge.CLAIMS, bridge.HANDOFFS):
            _fail()
        target = sha + ":" + path
        if self._git("cat-file", "-t", target) != "blob":
            _fail()
        size = self._git("cat-file", "-s", target)
        if not size.isdigit() or int(size) > MAX_AUTHORITY:
            _fail()
        try:
            doc = strict_json.loads(self._git("cat-file", "blob", target))
        except (ValueError, RecursionError):
            _fail()
        if not isinstance(doc, dict):
            _fail()
        return doc

    def snapshot(self, sha):
        self._commit(sha)
        if sha not in self.cache:
            claims = self._document(sha, bridge.CLAIMS)
            handoffs = self._document(sha, bridge.HANDOFFS)
            bridge.validate_claims(claims)
            if type(claims.get("version")) is not int:
                _fail()
            if (type(handoffs.get("version")) is not int or handoffs["version"] != 1
                    or not isinstance(handoffs.get("latest"), dict)
                    or not isinstance(handoffs.get("history"), list)):
                _fail()
            self.cache[sha] = {"sha": sha, "claims": claims, "handoffs": handoffs,
                               "fresh_fetch": False}
        self.cache.move_to_end(sha)
        while len(self.cache) > MAX_SNAPSHOTS:
            self.cache.popitem(last=False)
        return self.cache[sha]

    def ancestor(self, before, after):
        self._commit(before)
        self._commit(after)
        try:
            self._git("merge-base", "--is-ancestor", before, after)
        except r.RecoveryError:
            return False
        return True


def review_package_handoff(proof,checkout,master_sha):
    """Recheck exact retained handoff against two local immutable master SHAs.

    Reservation-free closure review deliberately reads handoffs, not the
    legacy claim archive. A local object match proves neither publication
    nor functional QA or process ownership. No network or Git writes.
    """
    from . import development_plan
    from .supervisor_intent import stamp
    reader=HistoricalGit(checkout)
    original_sha=proof.get("master")
    digest=proof.get("handoff")
    if (not isinstance(digest,str) or not re.fullmatch(r"[0-9a-f]{64}",digest)
            or not reader.ancestor(original_sha,master_sha)):
        _fail()
    def archive(sha):
        reader._commit(sha)
        doc=reader._document(sha,bridge.HANDOFFS)
        latest=development_plan.index_handoffs(doc)
        if len(doc["history"])>MAX_HISTORY_ROWS:
            _fail()
        return doc,latest
    try:
        original,latest=archive(original_sha)
        selected,selected_latest=archive(master_sha)
        matches=[row for row in original["history"]
                 if development_plan.completed_handoff_digest(row)==digest]
        if (len(matches)!=1 or not development_plan.completed_handoff_matches(matches[0],proof["candidate"])
                or latest.get(matches[0]["task_id"])!=matches[0]
                or selected["history"][:len(original["history"])]!=original["history"]):
            _fail()
        stamp(matches[0]["created_at"])
        superseded=selected_latest.get(matches[0]["task_id"])!=matches[0]
        if archive(original_sha)!=(original,latest) or archive(master_sha)!=(selected,selected_latest):
            _fail()
    except (bridge.BridgeError,ValueError,KeyError,TypeError,RecursionError,AttributeError) as exc:
        raise r.RecoveryError("exact historical package handoff unavailable or changed") from exc
    return {"historical_handoff_retained":True,"historical_handoff_sha256":digest,
            "historical_handoff_superseded":superseded,"historical_selected_master_sha":master_sha,
            "historical_master_ancestry_verified":True,"fresh_fetch":False,
            "authority_authenticity_verified":False}


def _matching_identity(claim, row):
    return isinstance(claim, dict) and all(claim.get(k) == row.get(k)
                   for k in ("task_id", "repository", "owner", "branch"))


def _active_cluster(row, snapshot, reader):
    active = bridge.validate_claims(snapshot["claims"])
    live = [claim for claim in active.values() if claim["task_id"] == row["task_id"]
            or claim["repository"].casefold() == row["repository"].casefold()]
    if live and (len(live) != 1 or not _matching_identity(live[0], row)):
        return "conflicting_claim"
    base = row.get("claim_commit")
    if not isinstance(base, str) or not SHA.fullmatch(base):
        return "claim_intent_unproven"
    if not reader.ancestor(base, snapshot["sha"]):
        return "claim_revision_unproven"
    original = bridge.validate_claims(reader.snapshot(base)["claims"]).get(row["task_id"])
    if not _matching_identity(original, row):
        return "claim_revision_unproven"
    if row.get("contract_schema") == 2:
        meta = original.get("granada_contract")
        if (not isinstance(meta, dict) or meta.get("sha256") != row.get("contract_sha256")
                or meta.get("base_sha") != row.get("base_sha")):
            return "contract_review_required"
    elif "granada_contract" in original or row.get("contract_schema") is not None:
        return "contract_review_required"
    if live:
        from .supervisor_intent import stamp
        if ({k:v for k,v in live[0].items() if k != "heartbeat_at"} !=
                {k:v for k,v in original.items() if k != "heartbeat_at"}):
            return "conflicting_claim"
        try:
            if not stamp(original["claimed_at"]) <= stamp(original["heartbeat_at"]) <= stamp(live[0]["heartbeat_at"]):
                return "claim_chronology_review_required"
        except (ValueError, RuntimeError, KeyError, TypeError):
            return "claim_chronology_review_required"
        return "matching_claim_historical"
    try:
        cluster_review.paired_handoff(row, reader.snapshot(base), snapshot)
    except (bridge.BridgeError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return "closure_review_required"
    return "closure_structure_matches"


def _terminal_cluster(row, snapshot, reader):
    """Verify a released row at its own recorded revision, not today's latest.

    Reacquisition is a separate observed condition, never authority to reuse
    the historical task. A valid older closure must remain retained at the
    selected descendant even when a newer handoff supersedes it.
    """
    base, released = row.get("claim_commit"), row.get("handoff_sha")
    if not all(isinstance(v, str) and SHA.fullmatch(v) for v in (base, released)):
        return "terminal_revision_unproven"
    if not reader.ancestor(base, released) or not reader.ancestor(released, snapshot["sha"]):
        return "terminal_revision_unproven"
    prior, closure = reader.snapshot(base), reader.snapshot(released)
    try:
        proof, archived, handoff = cluster_review.paired_handoff(row, prior, closure)
    except (bridge.BridgeError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return "terminal_closure_review_required"
    recorded = row.get("external_handoff")
    if recorded is not None and recorded != proof:
        return "terminal_recorded_proof_mismatch"
    for key, exact in (("claims", archived), ("handoffs", handoff)):
        old = closure[key]["history"]
        new = snapshot[key]["history"]
        if new[:len(old)] != old:
            return "terminal_history_changed"
        matches = [item for item in new if isinstance(item, dict)
                   and item.get("handoff_id") == proof["handoff_id"]]
        if matches != [exact]:
            return "terminal_history_changed"
    live = bridge.validate_claims(snapshot["claims"])
    if any(c["task_id"] == row["task_id"] or c["repository"].casefold() == row["repository"].casefold()
           for c in live.values()):
        return "terminal_retained_repository_reserved"
    return "terminal_closure_retained"


def _review_records(records, reader, master_sha, *, history_offset=0, history_limit=MAX_HISTORY_PAGE):
    if (type(history_offset) is not int or not 0 <= history_offset <= MAX_HISTORY_ROWS
            or type(history_limit) is not int or not 1 <= history_limit <= MAX_HISTORY_PAGE):
        _fail()
    snapshot = reader.snapshot(master_sha)
    groups = ext.groups(records)
    inventories = [{name: data for name, data in records.items() if name in j.NAMES},
                   *(groups[key] for key in sorted(groups))]
    counts, terminal_counts = Counter(), Counter()
    watch_count = supervisor_count = total = cohort_count = 0
    for inventory in inventories:
        if j.CLUSTER in inventory:
            doc = r._json(inventory[j.CLUSTER])
            row = doc["active"]
            if row is None:
                counts["no_outstanding_cluster_record"] += 1
            else:
                try:
                    category = _active_cluster(row, snapshot, reader)
                except (ValueError, RuntimeError, KeyError, TypeError, AttributeError, RecursionError):
                    category = "historical_evidence_unavailable"
                counts[category] += 1
            history = doc["history"]
            for index in range(max(0, history_offset-total),
                               min(len(history), max(0, history_offset+history_limit-total))):
                try:
                    category = _terminal_cluster(history[index], snapshot, reader)
                except (ValueError, RuntimeError, KeyError, TypeError, AttributeError, RecursionError):
                    category = "terminal_evidence_unavailable"
                terminal_counts[category] += 1
            total += len(history)
        if j.SUPERVISOR in inventory:
            supervisor_count += r._json(inventory[j.SUPERVISOR])["pending"] is not None
        watch_count += sum(name in inventory for name in (j.WATCH, *j.SLOTS))
        cohort_count += any(name in inventory for name in (j.COHORT,j.COHORT_ORIGIN,j.COHORT_WITNESS))
    if total > MAX_HISTORY_ROWS or history_offset > total:
        _fail()
    reviewed = sum(terminal_counts.values())
    next_offset = history_offset + reviewed
    return {"status": "historical_authority_review", "master_sha": master_sha,
            "cluster_categories": dict(sorted(counts.items())),
            "cross_inventory": j.cross_inventory_conflicts(records, r._json),
            "terminal_categories": dict(sorted(terminal_counts.items())),
            "terminal_total": total, "terminal_reviewed": reviewed,
            "history_offset": history_offset, "history_limit": history_limit,
            "next_history_offset": next_offset if next_offset < total else None,
            "complete_history_review": history_offset == 0 and reviewed == total,
            "supervisor_intents_require_review": supervisor_count,
            "watch_records_require_review": watch_count,
            "process_cohorts_require_review": cohort_count,
            "historical_only": True, "fresh_fetch": False,
            "authority_authenticity_verified": False, "live_worker_verified": False,
            "exit_confirmed": False, "dispatch_allowed": False,
            "retry_allowed": False, "claim_mutation_allowed": False,
            "activation_allowed": False, "production_hold": True}


def _review_source(root, config, generation, archive):
    return r.review_source(root,config,generation,archive)

def review_generation(root, config, generation, checkout, master_sha, *,
                      archive=None, archive_sha256=None,
                      history_offset=0, history_limit=MAX_HISTORY_PAGE):
    """Select exact archive bytes and review one bounded page.

    Independent exports and later pages require an explicitly retained SHA256.
    Reject changes even when the new archive has a valid internal manifest.
    Never restore active state or mutate master authority.
    """
    if ((archive is not None or history_offset != 0) and archive_sha256 is None
            or archive_sha256 is not None and (not isinstance(archive_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", archive_sha256))):
        _fail()
    source, kind = _review_source(root, config, generation, archive)
    payload = r._raw(source, r.MAX_ARCHIVE)
    digest = r._hash(payload)
    if archive_sha256 is not None and digest != archive_sha256:
        _fail()
    records = r._decode_bytes(payload, source.name, r._profile(config))
    del payload
    result = _review_records(records, HistoricalGit(checkout), master_sha,
                             history_offset=history_offset, history_limit=history_limit)
    if (_review_source(root, config, generation, archive) != (source, kind)
            or r._hash(r._raw(source, r.MAX_ARCHIVE)) != digest):
        _fail()
    return {**result, "source_kind": kind, "archive_sha256": digest,
            "archive_digest_explicitly_matched": archive_sha256 is not None,
            "archive_bytes_unchanged": True}
