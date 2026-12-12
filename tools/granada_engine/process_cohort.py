"""Durable diagnostic cohort of operator-selected Windows process identities.

No containment claim: snapshots can miss short-lived/detached processes.
Missing/reused PID, an unreadable handle or an incomplete parent relation
cannot prove exit. Persist only salted identity hashes and fixed summaries;
never dispatch, terminate, clear claims, or grant permission to replay.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import socket
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
import re
import os

from . import strict_json, windows_processes as win, orca_worker_receipt as worker
from .supervisor import LAB, SupervisorError
from .store import try_file_lock, save_json, _read_state_bytes, publish_new_bytes

NAME = "process-cohort.json"
ORIGIN = "process-cohort-origin.json"
WITNESS = "process-cohort-witness.json"
GUARD = NAME + ".lock"
MAX_MEMBERS = 128
MAX_SAMPLES = 60
MAX_BYTES = 1_000_000
HEX = re.compile(r"[0-9a-f]{64}")
KINDS = ("observed", "missing", "reused", "unreadable")


def _fail():
    raise SupervisorError("process cohort evidence invalid or unavailable; preserve journal")


def _hex(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def _stamp(value):
    if not isinstance(value, str):
        _fail()
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None:
            _fail()
        return result
    except (ValueError, OverflowError):
        _fail()


def _hash(salt, value):
    return hmac.new(bytes.fromhex(salt), value.encode("ascii"), hashlib.sha256).hexdigest()


def _member(salt, pid, created):
    return {"pid_digest": _hash(salt, "pid:" + str(pid)),
            "identity_digest": _hash(salt, f"process:{pid}:{created}")}


def validate_selector(doc):
    if (not isinstance(doc, dict) or set(doc) != {"runtime_id", "dispatch_id", "root_pid", "root_created"}
            or not win.valid_pid(doc["root_pid"]) or not win.valid_creation(doc["root_created"])):
        _fail()
    worker.validate_selector({k:doc[k] for k in ("runtime_id", "dispatch_id")})
    return dict(doc)


def _selector_digest(salt, selector):
    return _hash(salt, "selector:" + json.dumps(selector, sort_keys=True, separators=(",", ":"),
                                                ensure_ascii=True))


def _raw(path, limit):
    try:
        data = _read_state_bytes(path, limit)
    except (OSError, ValueError):
        _fail()
    if data is None:
        _fail()
    return data


def _private_path(value, *, journal=False):
    from .recovery_profile import _private_directory
    path = Path(value)
    if not path.is_absolute() or (journal and path.name != NAME):
        _fail()
    if ".." in path.parts:
        _fail()
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            _fail()
    if any((parent / ".git").exists() or (parent / ".git").is_symlink() for parent in path.parents):
        _fail()
    _private_directory(path.parent)
    return path


def read_selector(path):
    return validate_selector(strict_json.loads(_raw(_private_path(path), 4096).decode("utf-8")))


def _host(hostname):
    if (hostname or socket.gethostname()).casefold() != LAB:
        raise SupervisorError("process cohort observation must run on lab")


def prepare_selector(worker_selector, pid, destination, *, hostname=None, reader=None):
    """Create private identity selector only; operator association is unverified."""
    _host(hostname)
    native = worker.validate_selector(worker_selector)
    if not win.valid_pid(pid):
        _fail()
    path = _private_path(destination)
    from .runtime_journals import require_writable
    require_writable(path)
    if path.name in (NAME, ORIGIN, WITNESS, GUARD):
        _fail()
    reader = reader or win.WindowsProcesses()
    first = reader.identity(pid)
    if (not win.valid_creation(first) or pid not in reader.parents()
            or reader.identity(pid) != first):
        _fail()
    selector = validate_selector({**native, "root_pid":pid, "root_created":first})
    raw = (json.dumps(selector, sort_keys=True) + "\n").encode("ascii")
    def recheck():
        if reader.identity(pid) != first or pid not in reader.parents():
            _fail()
    publish_new_bytes(path, raw, prefix=".process-selector-", before_link=recheck)
    return {"status":"private_process_selector_prepared","operator_association_verified":False,
            "exit_confirmed":False,"dispatch_allowed":False,"production_hold":True}


def validate(doc, selector=None):
    if (not isinstance(doc, dict) or set(doc) != {"schema","salt","selector_digest","members","history"}
            or type(doc["schema"]) is not int or doc["schema"] != 1
            or not _hex(doc["salt"]) or not _hex(doc["selector_digest"])
            or not isinstance(doc["members"], list) or not 1 <= len(doc["members"]) <= MAX_MEMBERS
            or not isinstance(doc["history"], list) or not 1 <= len(doc["history"]) <= MAX_SAMPLES):
        _fail()
    identities = []
    for member in doc["members"]:
        if (not isinstance(member,dict) or set(member) != {"pid_digest","identity_digest"}
                or not all(_hex(v) for v in member.values())):
            _fail()
        identities.append(member["identity_digest"])
    if len(set(identities)) != len(identities):
        _fail()
    previous_count = 1
    previous_at = None
    for row in doc["history"]:
        if (not isinstance(row,dict) or set(row) != {"at","known_count","stable","ambiguous",*KINDS}
                or type(row["known_count"]) is not int
                or not previous_count <= row["known_count"] <= len(identities)
                or type(row["stable"]) is not bool
                or type(row["ambiguous"]) is not int or not 0 <= row["ambiguous"] <= win.MAX_PROCESSES):
            _fail()
        at = _stamp(row["at"])
        if previous_at is not None and at < previous_at:
            _fail()
        previous_at, previous_count = at, row["known_count"]
        seen = []
        for key in KINDS:
            values = row[key]
            if not isinstance(values,list) or not all(_hex(v) for v in values):
                _fail()
            seen.extend(values)
        if len(seen) != previous_count or set(seen) != set(identities[:previous_count]):
            _fail()
    if previous_count != len(identities):
        _fail()
    if selector is not None:
        selector=validate_selector(selector)
        if (doc["selector_digest"] != _selector_digest(doc["salt"],selector)
                or doc["members"][0] != _member(doc["salt"],selector["root_pid"],selector["root_created"])):
            _fail()
    return doc


def _initial_origin(doc):
    validate(doc)
    first=doc["history"][0]
    initial={**doc,"members":doc["members"][:first["known_count"]],"history":[first]}
    digest=hashlib.sha256(json.dumps(initial,sort_keys=True,separators=(",",":"),
                                     ensure_ascii=True,allow_nan=False).encode("ascii")).hexdigest()
    return {"schema":1,"selector_digest":doc["selector_digest"],"initial_sha256":digest}


def validate_origin(origin):
    if (not isinstance(origin,dict) or set(origin)!={"schema","selector_digest","initial_sha256"}
            or type(origin["schema"]) is not int or origin["schema"]!=1
            or not _hex(origin["selector_digest"]) or not _hex(origin["initial_sha256"])):
        _fail()
    return origin


def validate_pair(doc, origin):
    validate_origin(origin)
    if _initial_origin(doc)!=origin:
        _fail()


def _read_origin(path):
    return validate_origin(strict_json.loads(_raw(path.with_name(ORIGIN),4096).decode("utf-8")))


def _read_copy(path, selector=None):
    return validate(strict_json.loads(_raw(path,MAX_BYTES).decode("utf-8")),selector)


def read(path, selector=None):
    """Require both latest copies; a first-sample origin alone is insufficient."""
    path=_private_path(path,journal=True)
    origin=_read_origin(path)
    doc=_read_copy(path,selector)
    witness=_read_copy(path.with_name(WITNESS),selector)
    validate_pair(doc,origin)
    validate_pair(witness,origin)
    if doc!=witness:
        _fail()
    return doc


def inventory_projection(primary, origin, witness):
    """Classify structurally valid copies without authorizing a repair."""
    if primary is not None:
        validate(primary)
    if witness is not None:
        validate(witness)
    if origin is not None:
        validate_origin(origin)
    if primary is None and origin is None and witness is None:
        return None
    if origin is None:
        return _missing_report("origin_missing_review")
    for copy in (primary,witness):
        if copy is not None:
            validate_pair(copy,origin)
    if witness is None:
        return _missing_report("witness_missing_review" if primary is not None
                               else "primary_missing_or_initialization_unresolved")
    if primary is None:
        return _missing_report("primary_missing_review")
    if primary!=witness:
        try:
            guard_continuity(primary,witness)
        except ValueError:
            return _missing_report("copies_divergent_review")
        return _missing_report("witness_ahead_review")
    return projection(primary)


def _missing_report(status):
    return {"status":status,"exit_confirmed":False,"dispatch_allowed":False,
            "retry_allowed":False,"claim_mutation_allowed":False,"activation_allowed":False,
            "complete_process_tree_verified":False,"production_hold":True}


def _inventory(path, selector=None):
    def optional(p, reader):
        return reader(p) if p.exists() or p.is_symlink() else None
    return (optional(path,lambda p:_read_copy(p,selector)),
            optional(path.with_name(ORIGIN),lambda p:_read_origin(path)),
            optional(path.with_name(WITNESS),lambda p:_read_copy(p,selector)))


def status(journal):
    """Read-only classification, not a recovery authorization."""
    path=_private_path(journal,journal=True)
    first=_inventory(path)
    result=inventory_projection(*first)
    if _inventory(path)!=first:
        _fail()
    return result or _missing_report("not_observed")


def _publish_bytes_new(path, raw):
    """Flush a complete independent file; never replace evidence."""
    publish_new_bytes(path, raw, prefix=".cohort-")


def _initial_bytes(doc, limit):
    raw = (json.dumps(doc,indent=2,ensure_ascii=True,allow_nan=False)+"\n").encode("ascii")
    if len(raw) > limit:
        _fail()
    return raw


def _publish_new(path, doc):
    _publish_bytes_new(path,_initial_bytes(doc,4096 if path.name==ORIGIN else MAX_BYTES))


def _new(selector):
    salt=secrets.token_hex(32)
    return {"schema":1,"salt":salt,"selector_digest":_selector_digest(salt,selector),
            "members":[_member(salt,selector["root_pid"],selector["root_created"])],"history":[]}


def _scan(reader, doc):
    """Correlate only known identities and descendants of currently matching parents."""
    rows = reader.parents()
    if (not isinstance(rows,dict) or len(rows)>win.MAX_PROCESSES or any(
            not win.valid_pid(pid) or type(parent) is not int or not 0 <= parent <= win.MAX_PID
            for pid,parent in rows.items())):
        _fail()
    salt=doc["salt"]
    index={_hash(salt,"pid:"+str(pid)):pid for pid in rows}
    known={m["identity_digest"]:m for m in doc["members"]}
    tracked_pids={m["pid_digest"] for m in known.values()}
    results, active, queried = {}, {}, {}
    ambiguous=set()
    def get(pid):
        if pid not in queried:
            if len(queried)>=MAX_MEMBERS:
                return None
            value=reader.identity(pid)
            queried[pid]=value if win.valid_creation(value) else None
        return queried[pid]
    for ident,member in known.items():
        pid=index.get(member["pid_digest"])
        if pid is None:
            results[ident]="missing"
        else:
            created=get(pid)
            if created is None:
                results[ident]="unreadable"
            elif _member(salt,pid,created)["identity_digest"] != ident:
                results[ident]="reused"
            else:
                results[ident]="observed"
                active[pid]=created
    children={}
    for pid,parent in rows.items():
        children.setdefault(parent,[]).append(pid)
    pending=list(sorted(active))
    visited=set()
    added=[]
    while pending:
        parent=pending.pop(0)
        if parent in visited:
            continue
        visited.add(parent)
        for pid in sorted(children.get(parent,[])):
            if pid == parent:
                ambiguous.add(pid)
                continue
            created=get(pid)
            if created is None or created < active[parent]:
                ambiguous.add(pid)
                continue
            member=_member(salt,pid,created)
            ident=member["identity_digest"]
            if ident not in known:
                if len(known)>=MAX_MEMBERS:
                    ambiguous.add(pid)
                    continue
                known[ident]=member
                added.append(member)
                tracked_pids.add(member["pid_digest"])
            results[ident]="observed"
            if pid not in active:
                active[pid]=created
                pending.append(pid)
    # Detect impossible cycles within observed parent edges. Do not treat a
    # known child visited before its parent as a cycle merely by PID order.
    checked=set()
    for pid in active:
        chain=set()
        current=pid
        while current in active and current not in checked:
            if current in chain:
                ambiguous.update(chain)
                break
            chain.add(current)
            current=rows[current]
        checked.update(chain)
    # A child of a disappeared/reused/unreadable historical PID is only a
    # hint; do not adopt that process or claim it belongs to the dispatch.
    for pid,parent in rows.items():
        if (pid not in active and parent not in active
                and _hash(salt,"pid:"+str(parent)) in tracked_pids):
            ambiguous.add(pid)
    return results, added, frozenset(ambiguous)


def _sample(reader, doc, now):
    def scan():
        try:
            return _scan(reader,doc)
        except (OSError, ValueError, TypeError, RuntimeError):
            return ({m["identity_digest"]:"unreadable" for m in doc["members"]},
                    [], frozenset(),)
    first, added1, ambiguity1 = scan()
    second, added2, ambiguity2 = scan()
    stable=(first==second and added1==added2 and ambiguity1==ambiguity2)
    members=list(doc["members"])
    known={m["identity_digest"] for m in members}
    overflow=0
    for member in (*added1,*added2):
        if member["identity_digest"] not in known:
            if len(members)>=MAX_MEMBERS:
                overflow+=1
                continue
            members.append(member)
            known.add(member["identity_digest"])
    row={"at":now.isoformat(),"known_count":len(members),"stable":stable and not overflow,
         "ambiguous":min(win.MAX_PROCESSES,len(ambiguity1 | ambiguity2)+overflow),
         **{key:[] for key in KINDS}}
    for member in members:
        ident=member["identity_digest"]
        state=second.get(ident,"unreadable")
        if first.get(ident)!=state:
            state="unreadable"
        row[state].append(ident)
    return validate({**doc,"members":members,"history":[*doc["history"],row]})


def projection(doc):
    validate(doc)
    row=doc["history"][-1]
    root=doc["members"][0]["identity_digest"]
    root_seen=any(r["stable"] and root in r["observed"] for r in doc["history"])
    baseline=doc["history"][0]["stable"] and root in doc["history"][0]["observed"]
    held=(not baseline or any(not r["stable"] or r["ambiguous"] or r["unreadable"] or r["reused"]
                                for r in doc["history"]))
    status=("process_review_required" if held else "known_members_observed" if row["observed"]
            else "known_members_not_observed")
    return {"status":status,"samples":len(doc["history"]),"known_members":len(doc["members"]),
            **{key+"_count":len(row[key]) for key in KINDS},"ambiguous_count":row["ambiguous"],
            "root_identity_observed":root_seen,"baseline_observed":baseline,"historical_uncertainty":held,
            "operator_association_verified":False,"complete_process_tree_verified":False,
            "exit_confirmed":False,"retry_allowed":False,"dispatch_allowed":False,
            "claim_mutation_allowed":False,"activation_allowed":False,"production_hold":True}


def _write_sample(selector,journal,*,initializing,hostname=None,reader=None,now=None):
    _host(hostname)
    selector=validate_selector(selector)
    path=_private_path(journal,journal=True)
    origin=path.with_name(ORIGIN)
    witness=path.with_name(WITNESS)
    from .runtime_journals import require_writable
    require_writable(path)
    require_writable(origin)
    require_writable(witness)
    reader=reader or win.WindowsProcesses()
    with try_file_lock(path.with_name(GUARD)):
        if initializing:
            if any(p.exists() or p.is_symlink() for p in (path,origin,witness)):
                _fail()
            doc=_new(selector)
        else:
            # Retain exact bytes for every member of the existing generation.
            # Structural equality alone would adopt a substituted preimage.
            from .cohort_recovery import snapshot
            before=snapshot(path,selector)
            records,(docs,_)=before
            if set(records)!={NAME,ORIGIN,WITNESS} or docs[NAME]!=docs[WITNESS]:
                _fail()
            doc=docs[NAME]
            original_origin=docs[ORIGIN]
        now=now or datetime.now(timezone.utc)
        if (not isinstance(now,datetime) or now.tzinfo is None or len(doc["history"])>=MAX_SAMPLES
                or doc["history"] and now<_stamp(doc["history"][-1]["at"])):
            _fail()
        proposed=_sample(reader,doc,now)
        if initializing:
            # Publish immutable initialization evidence first. Interruption
            # after this boundary is unresolved, not permission to recreate.
            initial=_initial_origin(proposed)
            # Check all sizes before the first immutable publication.
            _initial_bytes(initial,4096)
            _initial_bytes(proposed,MAX_BYTES)
            _publish_new(origin,initial)
            if _read_origin(path)!=initial:
                _fail()
            _publish_new(witness,proposed)
            _publish_new(path,proposed)
        else:
            if snapshot(path,selector)!=before:
                _fail()
            validate_pair(proposed,original_origin)
            from .store import _json_bytes
            raw=_json_bytes(proposed,max_bytes=MAX_BYTES)
            # A crash after witness publication leaves a reviewable successor.
            # Never overwrite a changed primary, witness or origin on retry.
            save_json(witness,proposed,expected_raw=records[WITNESS],max_bytes=MAX_BYTES)
            expected={**records,WITNESS:raw}
            if snapshot(path,selector)[0]!=expected:
                _fail()
            save_json(path,proposed,expected_raw=records[NAME],max_bytes=MAX_BYTES)
            if snapshot(path,selector)[0]!={**expected,NAME:raw}:
                _fail()
        if read(path,selector)!=proposed:
            _fail()
        return projection(proposed)


def initialize(selector,journal,*,hostname=None,reader=None,now=None):
    """Explicit new cohort only; neither primary nor origin may exist."""
    return _write_sample(selector,journal,initializing=True,hostname=hostname,reader=reader,now=now)


def sample(selector,journal,*,hostname=None,reader=None,now=None):
    """Append only to an existing anchored cohort; never initialize on loss."""
    return _write_sample(selector,journal,initializing=False,hostname=hostname,reader=reader,now=now)


def guard_continuity(old,new):
    validate(old)
    validate(new)
    if (old["salt"]!=new["salt"] or old["selector_digest"]!=new["selector_digest"]
            or new["members"][:len(old["members"])]!=old["members"]
            or new["history"][:len(old["history"])]!=old["history"]):
        _fail()

@contextmanager
def review_guard(journal):
    """Use the same writer domain; historical restore cannot act as live evidence."""
    from .runtime_journals import require_writable
    path=_private_path(journal,journal=True)
    require_writable(path)
    if not path.is_file():
        _fail()
    with try_file_lock(path.with_name(GUARD)):
        yield


def inspect_current(selector, doc, runtime_id, dispatch_id, *, reader=None, now=None):
    """Additional conservative post-exit gate, never a process exit proof.

    The caller holds review_guard through native, candidate and master
    bookends. Require a durably observed initial root, no historic ambiguity,
    a retained all-missing observation and a fresh matching targeted census.
    No claims, journal contents or worker processes are changed.
    """
    selector=validate_selector(selector)
    validate(doc,selector)
    if selector["runtime_id"]!=runtime_id or selector["dispatch_id"]!=dispatch_id:
        _fail()
    now=now or datetime.now(timezone.utc)
    if now.tzinfo is None or now<_stamp(doc["history"][-1]["at"]):
        _fail()
    if projection(doc)["status"]!="known_members_not_observed":
        _fail()
    reader=reader or win.WindowsProcesses()
    first,added1,ambiguous1=_scan(reader,doc)
    second,added2,ambiguous2=_scan(reader,doc)
    expected={m["identity_digest"]:"missing" for m in doc["members"]}
    if first!=expected or second!=expected or added1 or added2 or ambiguous1 or ambiguous2:
        _fail()
    return {"known_members":len(expected),"fresh_targeted_census_matches":True,
            "process_selector_correlated":True,"operator_association_verified":False,
            "complete_process_tree_verified":False,"exit_confirmed":False,
            "dispatch_allowed":False,"retry_allowed":False,"claim_mutation_allowed":False}
