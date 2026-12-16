"""Explicit private external coordination sources in the existing vault.

Registration is opt-in via the managed profile configuration. Source paths
stay in private configuration; archived bindings contain only their digest.
No runtime observation, command, provider, claim, or source mutation occurs
apart from the existing nonblocking writer guard files.
"""
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re

MAX_SOURCES = 3
ID = re.compile(r"[0-9a-f]{32}")
HEX = re.compile(r"[0-9a-f]{64}")
BINDING = "source.json"
INVENTORY = "inventory.json"


def _fail(message):
    from .state_recovery import RecoveryError
    raise RecoveryError(message)


def config_errors(config):
    rows = config.get("external_recovery_sources", [])
    if not isinstance(rows, list) or len(rows) > MAX_SOURCES:
        return ["external_recovery_sources must be a list of at most three sources"]
    if rows and (config.get("managed_recovery") is not True or not config.get("recovery_vault")):
        return ["external recovery sources require a managed offline profile"]
    seen = set()
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"id", "path", "initial_digest"}
                or not isinstance(row["id"], str) or not ID.fullmatch(row["id"])
                or not isinstance(row["path"], str) or not Path(row["path"]).is_absolute()
                or not isinstance(row["initial_digest"], str) or not HEX.fullmatch(row["initial_digest"])
                or row["id"] in seen):
            return ["invalid or duplicate explicit external source descriptor"]
        seen.add(row["id"])
    return []


def specs(config):
    if config_errors(config):
        _fail("invalid explicit external source configuration")
    return sorted(config.get("external_recovery_sources", []), key=lambda row: row["id"])


def member(name):
    if not isinstance(name, str):
        return None
    parts = name.split("/")
    from . import runtime_journals as j
    if len(parts) == 3 and parts[0] == "external" and ID.fullmatch(parts[1]) and parts[2] in (BINDING, INVENTORY, *j.NAMES):
        return parts[1], parts[2]
    return None


def _key(ident, name):
    return "external/" + ident + "/" + name


def groups(records):
    result = {}
    for name, value in records.items():
        key = member(name)
        if key:
            ident, local = key
            result.setdefault(ident, {})[local] = value
    return result


def _binding(row, source):
    location = hashlib.sha256(os.fsencode(os.path.normcase(str(source)))).hexdigest()
    return {"schema": 1, "id": row["id"], "location_sha256": location,
            "initial_digest": row["initial_digest"]}


def _bytes(doc):
    return (json.dumps(doc, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")


def validate_member(name, data, doc):
    from . import state_recovery as r, runtime_journals as j
    ident, local = member(name)
    if local == BINDING:
        if (len(data) > 1024 or not isinstance(doc, dict)
                or set(doc) != {"schema", "id", "location_sha256", "initial_digest"}
                or type(doc["schema"]) is not int or doc["schema"] != 1 or doc["id"] != ident
                or any(not isinstance(doc[k], str) or not HEX.fullmatch(doc[k])
                       for k in ("location_sha256", "initial_digest"))):
            _fail("invalid external recovery binding")
        return
    if local == INVENTORY:
        if (len(data) > 1024 or not isinstance(doc, dict)
                or set(doc) != {"schema", "excluded_count", "excluded_names_sha256"}
                or type(doc["schema"]) is not int or doc["schema"] != 1
                or type(doc["excluded_count"]) is not int or not 0 <= doc["excluded_count"] <= 512
                or not isinstance(doc["excluded_names_sha256"], str) or not HEX.fullmatch(doc["excluded_names_sha256"])):
            _fail("invalid external inventory classification")
        return
    if len(data) > j.byte_limit(local):
        _fail("external journal exceeds schema bound")
    j.validate(local, doc)
    r._no_secrets(j.secret_projection(local, doc))


def validate_groups(records, decode):
    from . import runtime_journals as j
    inventory = groups(records)
    if len(inventory) > MAX_SOURCES:
        _fail("external recovery inventory exceeds source limit")
    locations = set()
    for values in inventory.values():
        if BINDING not in values or INVENTORY not in values or len(values) < 3:
            _fail("external recovery group missing binding or journal")
        location = decode(values[BINDING])["location_sha256"]
        if location in locations:
            _fail("external recovery source location duplicated")
        locations.add(location)
        docs={name: decode(data) for name, data in values.items() if name in j.NAMES}
        j.validate_set(docs)
        j.validate_result_binding(values)


def resolve(root, config):
    from . import state_recovery as r, recovery_profile, runtime_journals as j
    output = []
    for row in specs(config):
        raw = Path(row["path"])
        # Do not silently follow a directory alias or a Windows junction.
        for candidate in (raw, *raw.parents):
            if candidate.is_symlink() or getattr(candidate, "is_junction", lambda: False)():
                _fail("unsafe external source path")
        source = r._external(root, config, raw, protect_sources=False)
        recovery_profile._private_directory(source)
        j.require_writable(source / "source-review.json")
        if r._overlaps(source, Path(config["recovery_vault"]).resolve()) or any(
                r._overlaps(source, other) for _, other in output):
            _fail("external recovery source overlaps vault or another source")
        output.append((row, source))
    return output


@contextmanager
def guards(root, config):
    from . import runtime_journals as j
    with ExitStack() as stack:
        for _, source in resolve(root, config):
            stack.enter_context(j.guards(source))
        yield


def plan(root, config, source):
    """Generate a private config descriptor identity from reviewed evidence.

    This is a read-only plan, not registration, configuration mutation or
    activation. The first checkpoint must recheck the reviewed digest.
    """
    from . import state_recovery as r, runtime_journals as j
    import uuid
    if config.get("managed_recovery") is not True:
        _fail("external source planning requires a managed offline profile")
    existing = resolve(root, config)
    if len(existing) >= MAX_SOURCES:
        _fail("external recovery source limit reached")
    source = j._external_source(root, config, source)
    if any(r._overlaps(source, path) for _, path in existing):
        _fail("source is already registered or overlaps registered source")
    preview = j.external_preview(root, config, source)
    ident = uuid.uuid4().hex
    return {**preview, "status": "registration_plan", "source_id": ident,
            "initial_digest": preview["source_digest"], "registered": False,
            "config_modified": False}


def verify_generation(root,config,generation):
    from . import runtime_journals as j
    current=resolve(root,config)
    if [(row,source) for row,source in current]!=[(row,source) for row,source,_ in generation]:
        _fail("registered external source inventory changed")
    for _,source,retained in generation:
        j.verify_external_generation(source,retained)


def collect(root, config, previous, *, with_generation=False):
    from . import runtime_journals as j, state_recovery as r
    import copy
    old = groups(previous)
    result = {}
    generation=[]
    for row, source in resolve(root, config):
        ident = row["id"]
        binding = _binding(row, source)
        existing = old.get(ident)
        if existing is not None and r._json(existing[BINDING]) != binding:
            _fail("registered external source identity changed")
        records, excluded, digest, retained = j._external_snapshot(source,with_generation=True)
        generation.append((copy.deepcopy(row),source,retained))
        if existing is None and digest != row["initial_digest"]:
            _fail("new external source does not match reviewed digest")
        result[_key(ident, BINDING)] = _bytes(binding)
        result[_key(ident, INVENTORY)] = _bytes({"schema": 1, "excluded_count": len(excluded),
            "excluded_names_sha256": r._hash(_bytes(excluded))})
        for name, data in records.items():
            result[_key(ident, name)] = data
    guard_continuity(previous, result, r._json)
    verify_generation(root,config,generation)
    return (result,generation) if with_generation else result


def guard_continuity(previous, current, decode):
    from . import runtime_journals as j
    old, new = groups(previous), groups(current)
    for ident, before in old.items():
        after = new.get(ident)
        if after is None or before[BINDING] != after.get(BINDING):
            _fail("registered external source removed or rebound; preserve prior generations")
        if not set(before).issubset(after):
            _fail("registered external source lost journal members")
        j.guard_continuity(before, after, decode)


def projection(records, decode):
    from . import runtime_journals as j
    inventory = groups(records)
    results = [j.projection({name: decode(data) for name, data in values.items() if name in j.NAMES})
               for values in inventory.values()]
    from collections import Counter
    cohorts=[row["process_cohort"] for row in results if row["process_cohort"] is not None]
    return {"source_count": len(results),
            "process_cohort_states":dict(sorted(Counter(row["status"] for row in cohorts).items())),
            "process_cohort_members":sum(row.get("known_members",0) for row in cohorts),
            "journal_count": sum(row["journal_count"] for row in results),
            "process_cohort_count": sum(row["process_cohort"] is not None for row in results),
            "historical_package_result_count":sum(row["historical_package_result_count"] for row in results),
            "excluded_count": sum(decode(values[INVENTORY])["excluded_count"] for values in inventory.values()),
            "review_required": any(row["status"] == "runtime_review_required" for row in results),
            "dispatch_allowed": False, "historical_only": True}


def compare(root, config, records):
    """Report group comparison without returning a path or source identity."""
    from . import state_recovery as r
    archived = groups(records)
    if not archived:
        return None
    counts = {"matching": 0, "changed": 0, "missing": 0, "unreadable": 0}
    try:
        current = collect(root, config, records)
    except (OSError, ValueError, RuntimeError, RecursionError):
        counts["unreadable"] = sum(len(row) for row in archived.values())
        return counts
    for name, expected in records.items():
        if member(name):
            counts["matching" if current.get(name) == expected else
                   "missing" if name not in current else "changed"] += 1
    return counts
