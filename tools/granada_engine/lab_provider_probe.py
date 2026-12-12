"""Lab-only provider inventory: native Orca CLI and loopback Ollama GETs.

Installation, available memory and an unloaded local model are observations,
not proof of entitlement, quota, tool calling, independent idle host or
coordinator readiness. No provider is launched, downloaded or billed.
"""
from __future__ import annotations

import http.client
import json
import math
import re
import socket
import subprocess
import time
import threading
from datetime import datetime, timezone

from . import orca_observe as orca, resources, observation_transport, strict_json
from .config import resolve_command
from .supervisor import LAB, ORDER, SupervisorError
from . import observation_scope

PORT = 11434
MODEL = "qwen3.5:4b"
MIN_AVAILABLE_MB = 6144
MAX_BYTES = 1_000_000
MAX_ROWS = 100
MAX_SECONDS = 120
HTTP_DEADLINE_SECONDS = 10
VERSION = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,4}")
DIGEST = re.compile(r"(?:sha256:)?[a-f0-9]{64}")
NATIVE_IDS = {a:a for a in ORDER if a not in ("ollama","vibe")}
NATIVE_IDS["mistral-vibe"] = "vibe"
AGENT_ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
ENDPOINTS = frozenset(("/api/version","/api/tags","/api/ps"))
_UNSET = object()


def _json(raw):
    if isinstance(raw,str):
        raw=raw.encode("utf-8")
    if not isinstance(raw,bytes) or len(raw)>MAX_BYTES:
        raise ValueError("invalid observation size")
    doc=strict_json.loads(raw.decode("utf-8"))
    if not isinstance(doc,dict):
        raise ValueError("invalid observation envelope")
    return doc


def loopback_get(path, *, observation_deadline=None):
    """Read only the fixed local endpoint within both transport and capture budgets."""
    if path not in ENDPOINTS:
        raise ValueError("unapproved local observation endpoint")
    started=time.monotonic()
    deadline=started+HTTP_DEADLINE_SECONDS
    if observation_deadline is not None:
        if (type(observation_deadline) not in (int,float)
                or not math.isfinite(observation_deadline)):
            raise ValueError("invalid observation deadline")
        deadline=min(deadline,observation_deadline)
    remaining=deadline-started
    if remaining<=0:
        raise TimeoutError("provider observation budget exhausted")
    conn=http.client.HTTPConnection("127.0.0.1",PORT,timeout=min(5,remaining))
    timer=None
    try:
        conn.connect()
        transport=conn.sock
        remaining=deadline-time.monotonic()
        if remaining<=0:
            raise TimeoutError("local connection exceeded deadline")
        # A socket inactivity timeout alone permits a peer to drip headers or
        # body forever. Interrupt the exact connected socket at the deadline,
        # even if HTTPConnection relinquishes ownership to HTTPResponse.
        def interrupt():
            try:
                transport.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        timer=threading.Timer(remaining,interrupt)
        timer.daemon=True
        timer.start()
        conn.request("GET",path,headers={"Accept":"application/json","Connection":"close"})
        response=conn.getresponse()
        if response.status!=200:
            raise ValueError("local endpoint did not return success")
        types=response.headers.get_all("Content-Type",[])
        if len(types)!=1 or types[0].split(";",1)[0].strip().lower()!="application/json":
            raise ValueError("local endpoint did not return JSON")
        lengths=response.headers.get_all("Content-Length",[])
        encodings=response.headers.get_all("Transfer-Encoding",[])
        if len(lengths)>1 or len(encodings)>1 or (lengths and encodings):
            raise ValueError("ambiguous local HTTP framing")
        if encodings and encodings[0].strip().lower()!="chunked":
            raise ValueError("unsupported local transfer encoding")
        expected=None
        if lengths:
            if not re.fullmatch(r"[0-9]{1,10}",lengths[0].strip()):
                raise ValueError("invalid local content length")
            expected=int(lengths[0])
            if expected>MAX_BYTES:
                raise ValueError("local observation exceeds bound")
        chunks=[]
        count=0
        while True:
            if time.monotonic()>deadline:
                raise TimeoutError("local observation window exceeded")
            chunk=response.read1(min(65536,MAX_BYTES+1-count))
            if not chunk:
                break
            count+=len(chunk)
            if count>MAX_BYTES:
                raise ValueError("local observation exceeds bound")
            chunks.append(chunk)
        if time.monotonic()>deadline:
            raise TimeoutError("local observation window exceeded")
        if expected is not None and count!=expected:
            raise ValueError("truncated local observation")
        return _json(b"".join(chunks))
    finally:
        if timer is not None:
            timer.cancel()
            timer.join()
        conn.close()


def _catalog(payload):
    rows=payload.get("models") if isinstance(payload,dict) else None
    if not isinstance(rows,list) or len(rows)>MAX_ROWS:
        raise ValueError("invalid local model inventory")
    models={}
    for row in rows:
        if not isinstance(row,dict):
            raise ValueError("invalid model row")
        name=row.get("name")
        digest=row.get("digest")
        size=row.get("size")
        if (not isinstance(name,str) or not 1<=len(name)<=256 or name in models
                or ("model" in row and row["model"]!=name)
                or not isinstance(digest,str) or not DIGEST.fullmatch(digest)
                or type(size) is not int or not 0<size<=10**13):
            raise ValueError("invalid model identity")
        models[name]=(digest.removeprefix("sha256:"),size)
    return models


def _version(payload):
    v=payload.get("version") if isinstance(payload,dict) else None
    if not isinstance(v,str) or not VERSION.fullmatch(v):
        raise ValueError("unsupported local version format")
    return v


def _memory(probe):
    try:
        info=probe()
        total,available=info.total_mb,info.available_mb
        if (type(total) is not int or type(available) is not int
                or not 0<=available<=total<=10**7 or total==0):
            return None,None
        return total,available
    except (OSError,ValueError,TypeError,AttributeError):
        return None,None


def _installed(payload, identity):
    if orca.receipt_runtime(payload)!=identity[0]:
        raise ValueError("agent inventory runtime mismatch")
    result=payload.get("result")
    rows=result.get("agents") if isinstance(result,dict) else None
    if not isinstance(rows,list) or len(rows)>MAX_ROWS:
        raise ValueError("invalid native agent inventory")
    ids={}
    defaults=0
    for row in rows:
        if (not isinstance(row,dict) or not isinstance(row.get("id"),str)
                or not AGENT_ID.fullmatch(row["id"]) or row["id"] in ids
                or not isinstance(row.get("name"),str) or type(row.get("default")) is not bool):
            raise ValueError("invalid native agent row")
        if not 1<=len(row["name"])<=256:
            raise ValueError("invalid native agent name")
        # Keep the complete reviewed identity in memory only. A changed
        # default or display identity is not a stable native inventory.
        ids[row["id"]]=(row["name"],row["default"])
        defaults+=int(row["default"])
    if defaults>1:
        raise ValueError("conflicting native default agent")
    return ids


def _provider_rows(known, native_stable):
    return [{"agent":a,
             "inventory":("detected_enabled" if a in known else "not_listed")
                if native_stable and a!="ollama" else "unknown",
             "quota_verified":False,"no_extra_cost_verified":False,
             "coordinator_verified":False} for a in ORDER if a!="ollama"]


def _local_state(local):
    if not local["inventory_stable"]:
        return "inventory_unverified"
    if not local["model_present"]:
        return "reviewed_model_missing"
    if local["running_models"]!=0:
        return "loaded_models_preserve"
    if local["available_mb"] is None:
        return "memory_unverified"
    if local["available_mb"]<MIN_AVAILABLE_MB:
        return "memory_below_threshold"
    return "local_prerequisites_observed"


def valid_observation_window(start,end):
    """Shared producer/reviewer wall-clock contract; elapsed time is also fenced locally."""
    if (not isinstance(start,datetime) or not isinstance(end,datetime)
            or start.utcoffset() is None or end.utcoffset() is None):
        return False
    try:
        return 0<=(end-start).total_seconds()<=MAX_SECONDS
    except (TypeError,ValueError,OverflowError):
        return False


def observe(*,hostname=None,runner=None,get=None,memory=None,expected_runtime=_UNSET,
            scope=observation_scope.LAB_ONLY, observation_deadline=None, identity_salt=None):
    from . import observation_budget
    observation_scope.admit(hostname,scope)
    if identity_salt is not None and (not isinstance(identity_salt,bytes) or len(identity_salt)!=32
                                     or expected_runtime is _UNSET):
        raise ValueError("invalid composed provider correlation context")
    source=observation_transport.CommandSource(resolve_command, physical=runner is None)
    runner=runner or observation_transport.runner(MAX_BYTES)
    memory=memory or resources.memory
    started=datetime.now(timezone.utc)
    deadline=observation_budget.deadline(MAX_SECONDS,observation_deadline)

    def remaining():
        budget=deadline-time.monotonic()
        if budget<=0:
            raise TimeoutError("provider observation budget exhausted")
        return budget

    def call(*args):
        remaining()
        command=source.command(observation_scope.local_args(["orca",*args,"--json"],scope))
        budget=remaining()
        proc=runner(command,capture_output=True, text=True,encoding="utf-8",errors="strict",
                    stdin=subprocess.DEVNULL,timeout=min(20,budget))
        source.check()
        remaining()
        if proc.returncode!=0:
            raise ValueError("native observation failed")
        result=_json(proc.stdout)
        remaining()
        return result

    def local_get(path):
        remaining()
        # Preserve the one-argument fixture interface, but the real transport
        # must inherit the absolute deadline, not restart a full HTTP budget.
        result=(loopback_get(path,observation_deadline=deadline) if get is None
                else get(path))
        remaining()
        return result

    def memory_sample():
        try:
            remaining()
            result=_memory(memory)
            remaining()
            return result
        except TimeoutError:
            return None,None

    native_stable=False
    known=set()
    native_count=None
    try:
        opening=orca.runtime_identity(call("status"))
        if opening is not None and opening[1]==orca.SOURCE_VERSION:
            first=_installed(call("agent","installed"),opening)
        else:
            opening=None
            first=None
    except (OSError,ValueError,TypeError,RecursionError,subprocess.SubprocessError):
        opening=None
        first=None
    total1,available1=memory_sample()
    local={"version":None,"model":MODEL,"model_present":False,
           "catalog_count":None,"running_models":None,"inventory_stable":False,
           "total_mb":None,"available_mb":None,"threshold_mb":MIN_AVAILABLE_MB}
    try:
        v1=_version(local_get("/api/version"))
        tags1=_catalog(local_get("/api/tags"))
        ps1=_catalog(local_get("/api/ps"))
        ps2=_catalog(local_get("/api/ps"))
        tags2=_catalog(local_get("/api/tags"))
        v2=_version(local_get("/api/version"))
        # Running rows must be a subset of matching catalog identities; a
        # loaded/removed model is a hold, not proof of idle resources.
        same=(v1==v2 and tags1==tags2 and ps1==ps2
              and all(n in tags2 and tags2[n][0]==d[0] for n,d in ps2.items()))
        if same:
            local.update(version=v2,model_present=MODEL in tags2,
                         catalog_count=len(tags2),running_models=len(ps2),inventory_stable=True)
    except (OSError,ValueError,TypeError,RecursionError,http.client.HTTPException):
        pass
    total2,available2=memory_sample()
    if total1 is not None and total1==total2:
        local.update(total_mb=total2,available_mb=min(available1,available2))
    if opening is not None:
        try:
            second=_installed(call("agent","installed"),opening)
            closing=orca.runtime_identity(call("status"))
            native_stable=closing==opening and first==second
            if native_stable:
                known={NATIVE_IDS[x] for x in second if x in NATIVE_IDS}
                native_count=len(second)
        except (OSError,ValueError,TypeError,RecursionError,subprocess.SubprocessError):
            pass
    completed=datetime.now(timezone.utc)
    if time.monotonic()>=deadline or not valid_observation_window(started,completed):
        native_stable=False
        known=set()
        native_count=None
        local.update(version=None,model_present=False,catalog_count=None,
                     running_models=None,inventory_stable=False,total_mb=None,available_mb=None)
    local["state"]=_local_state(local)
    correlation=("not_requested" if expected_runtime is _UNSET else
                 "matched" if native_stable and expected_runtime is not None and opening==expected_runtime
                 else "unverified")
    return {"schema":1,"mode":("development_local_provider_observation"
                               if scope==observation_scope.LOCAL_OBSERVER else "development_provider_observation"),
            "started_at":started.isoformat(),"completed_at":completed.isoformat(),
            "orca_source_version":orca.SOURCE_VERSION,
            "native_inventory_stable":native_stable,"native_agent_count":native_count,
            "capture_runtime_correlation":correlation,
            **({"runtime_alias":orca.identity_alias(opening[0],identity_salt) if correlation=="matched" else None}
               if identity_salt is not None else {}),
            "providers":_provider_rows(known,native_stable),"ollama":local,
            "entitlement_verified":False,"host_idle_verified":False,
            "coordinator_verified":False,"dispatch_allowed":False,
            "claim_mutation_allowed":False,"production_hold":True}
