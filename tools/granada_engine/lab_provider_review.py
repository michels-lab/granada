"""Independent structural review of sanitized provider observations.

A report, including a fresh one, cannot be converted to a supervisor ready
row. No entitlement, account quota, model execution or runtime authority is
verified by a JSON file.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

from . import lab_provider_probe as probe
from . import store
from .supervisor import ORDER

TOP={"schema","mode","started_at","completed_at","orca_source_version",
     "native_inventory_stable","native_agent_count","capture_runtime_correlation","providers","ollama",
     "entitlement_verified","host_idle_verified","coordinator_verified",
     "dispatch_allowed","claim_mutation_allowed","production_hold"}
LOCAL={"version","model","model_present","catalog_count","running_models",
       "inventory_stable","total_mb","available_mb","threshold_mb","state"}
ROW={"agent","inventory","quota_verified","no_extra_cost_verified","coordinator_verified"}


def _stamp(value):
    if not isinstance(value,str):
        return None
    try:
        dt=datetime.fromisoformat(value.replace("Z","+00:00"))
        return dt if dt.tzinfo is not None else None
    except (TypeError,ValueError,OverflowError):
        return None


def _count(value):
    return type(value) is int and 0<=value<=probe.MAX_ROWS


def review(doc, *, now=None, local_observer=False):
    now=now or datetime.now(timezone.utc)
    findings=[]
    def add(reason):
        if reason not in findings:
            findings.append(reason)
    if not isinstance(doc,dict):
        doc={}
    if (set(doc) not in (TOP,TOP|{"runtime_alias"}) or type(doc.get("schema")) is not int or doc.get("schema")!=1
            or doc.get("mode")!=("development_local_provider_observation" if local_observer
                                  else "development_provider_observation")
            or doc.get("orca_source_version")!=probe.orca.SOURCE_VERSION
            or doc.get("production_hold") is not True
            or any(doc.get(k) is not False for k in ("entitlement_verified",
                "host_idle_verified","coordinator_verified","dispatch_allowed","claim_mutation_allowed"))):
        add("provider_observation_contract_invalid")
    start,end=_stamp(doc.get("started_at")),_stamp(doc.get("completed_at"))
    freshness="unknown"
    if not probe.valid_observation_window(start,end):
        add("observation_time_invalid")
    elif now.tzinfo is None or end>now:
        add("observation_time_in_future")
        freshness="future"
    else:
        freshness="fresh" if (now-end).total_seconds()<=300 else "historical"

    correlation=doc.get("capture_runtime_correlation")
    if (not isinstance(correlation,str) or correlation not in ("matched","not_requested","unverified")
            or (correlation=="matched" and doc.get("native_inventory_stable") is not True)):
        add("provider_runtime_correlation_invalid")
    elif correlation=="unverified":
        add("provider_runtime_correlation_unverified")
    if "runtime_alias" in doc:
        from .orca_capture_review import _alias
        alias=doc["runtime_alias"]
        if (correlation=="matched" and not _alias(alias)) or (correlation!="matched" and alias is not None):
            add("provider_runtime_alias_invalid")
    stable=doc.get("native_inventory_stable")
    count=doc.get("native_agent_count")
    rows=doc.get("providers")
    valid_rows=(isinstance(rows,list) and len(rows)==len(ORDER)-1 and
                 all(isinstance(r,dict) and set(r)==ROW and
                     isinstance(r["inventory"],str) and
                     r["inventory"] in ("detected_enabled","not_listed","unknown") and
                     all(r[k] is False for k in ("quota_verified","no_extra_cost_verified",
                                                  "coordinator_verified")) for r in rows))
    if valid_rows:
        valid_rows=([r["agent"] for r in rows]==[a for a in ORDER if a!="ollama"])
    if (type(stable) is not bool or not valid_rows
            or (stable is True and (not _count(count) or
                 any(r["inventory"]=="unknown" for r in rows) or
                 sum(r["inventory"]=="detected_enabled" for r in rows)>count))
            or (stable is False and (count is not None or
                any(r["inventory"]!="unknown" for r in rows)))):
        add("native_agent_inventory_invalid")
        valid_rows=False
    elif not stable:
        add("native_agent_inventory_unverified")

    local=doc.get("ollama")
    local_valid=(isinstance(local,dict) and set(local)==LOCAL
                 and local["model"]==probe.MODEL and type(local["model_present"]) is bool
                 and type(local["inventory_stable"]) is bool
                 and type(local["threshold_mb"]) is int and local["threshold_mb"]==probe.MIN_AVAILABLE_MB)
    if local_valid:
        total,available=local["total_mb"],local["available_mb"]
        local_valid=((total is None and available is None) or
                     (type(total) is int and type(available) is int and 0<=available<=total<=10**7 and total>0))
    if local_valid and local["inventory_stable"]:
        local_valid=(isinstance(local["version"],str) and probe.VERSION.fullmatch(local["version"]) is not None
                     and _count(local["catalog_count"]) and _count(local["running_models"])
                     and local["running_models"]<=local["catalog_count"]
                     and (not local["model_present"] or local["catalog_count"]>0))
    elif local_valid:
        local_valid=(local["version"] is None and local["catalog_count"] is None
                     and local["running_models"] is None and local["model_present"] is False)
    if local_valid:
        local_valid=local["state"]==probe._local_state(local)
    if not local_valid:
        add("ollama_observation_invalid")
    elif local["state"]!="local_prerequisites_observed":
        add(local["state"])

    return {"schema":1,"mode":("offline_local_provider_observation_review" if local_observer
                               else "offline_provider_observation_review"),
            "status":"structural_checks_passed" if not findings else "review_required",
            "freshness":freshness,"findings":findings,
            "capture_runtime_correlation":correlation if isinstance(correlation,str) and correlation in ("matched","not_requested","unverified") else "unverified",
            "providers":[{"agent":r["agent"],"inventory":r["inventory"]} for r in rows] if valid_rows else [],
            "local_state":local["state"] if local_valid else "inventory_unverified",
            "entitlement_verified":False,"host_idle_verified":False,
            "coordinator_verified":False,"authenticity_verified":False,
            "dispatch_allowed":False,"claim_mutation_allowed":False,"production_hold":True}


def review_file(path, *, now=None):
    from .capture_io import review_snapshot
    return review_snapshot(path,probe.MAX_BYTES,lambda doc: review(doc,now=now),
                           decode=probe._json,failure="provider_report_unreadable_or_oversized")
