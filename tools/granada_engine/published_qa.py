"""Read-only exact published candidate / GitHub Actions evidence.

Do not run tests or rerun workflows. A trusted operator supplies workflow
blob and required job/step names independently; metadata cannot establish
the semantic adequacy of tests, actual process exit or release authority.
"""
from __future__ import annotations

import re
import subprocess
import hashlib
import json
from pathlib import Path

from . import reviewed_package as package, candidate_review as git, strict_json, quiet_process
from .config import resolve_command
from .supervisor import SupervisorError

MAX_BYTES=2_000_000
WORKFLOW=re.compile(r"\.github/workflows/[A-Za-z0-9][A-Za-z0-9_.-]{0,100}\.ya?ml")
SHA=re.compile(r"[0-9a-f]{40}")


def _names(values,limit):
    if (not isinstance(values,(list,tuple)) or not 1<=len(values)<=limit
            or any(not isinstance(v,str) or not 1<=len(v)<=200 or v!=v.strip()
                   or any(ord(ch)<32 for ch in v) for v in values)
            or len(set(values))!=len(values)):
        raise SupervisorError("explicit unique reviewed QA names required")
    return frozenset(values)


def matrix_policy(jobs=None,steps=None,job_steps=None):
    """Normalize explicit job-specific QA obligations; never infer a pass."""
    if job_steps is not None:
        if jobs is not None or steps is not None or not isinstance(job_steps,dict):
            raise SupervisorError("choose global or per-job QA requirements, not both")
        names=_names(list(job_steps),64)
        return {name:_names(job_steps[name],32) for name in sorted(names)}
    names=_names(jobs,64)
    common=_names(steps,32)
    return {name:common for name in sorted(names)}


def cli_matrix(jobs,steps,pairs):
    if pairs is None:
        matrix_policy(jobs,steps)
        return {"jobs":jobs,"steps":steps}
    if jobs is not None or steps is not None:
        raise SupervisorError("choose global or per-job QA requirements, not both")
    mapping={}
    for name,step in pairs:
        mapping.setdefault(name,[]).append(step)
    matrix_policy(job_steps=mapping)
    return {"job_steps":mapping}


def _get(endpoint,runner):
    try:
        result=runner(resolve_command(["gh","api","--hostname","github.com","--method","GET",endpoint]),
                      capture_output=True,text=True,encoding="utf-8",errors="strict",
                      stdin=subprocess.DEVNULL,timeout=30)
        if (result.returncode!=0 or not isinstance(result.stdout,str)
                or len(result.stdout.encode("utf-8"))>MAX_BYTES):
            raise SupervisorError("GitHub QA observation unavailable")
        doc=strict_json.loads(result.stdout)
        if not isinstance(doc,dict):
            raise SupervisorError("invalid GitHub QA response")
        return doc
    except (OSError,ValueError,TypeError,RecursionError,subprocess.SubprocessError) as exc:
        raise SupervisorError("GitHub QA observation unavailable") from exc


def _run(doc,repository,branch,candidate,run_id,workflow):
    if (type(doc.get("id")) is not int or doc["id"]!=run_id
            or type(doc.get("run_attempt")) is not int or doc["run_attempt"]<1
            or type(doc.get("workflow_id")) is not int or doc["workflow_id"]<1
            or not isinstance(doc.get("updated_at"),str)
            or doc.get("head_sha")!=candidate or doc.get("head_branch")!=branch
            or doc.get("path")!=workflow or doc.get("event")!="push"
            or doc.get("status")!="completed" or doc.get("conclusion")!="success"
            or any(not isinstance(doc.get(key),dict) or doc[key].get("full_name")!=repository
                   for key in ("repository","head_repository"))):
        raise SupervisorError("exact successful same-repository push workflow required")
    created, started, updated = _timeline(doc, "created_at", "run_started_at", "updated_at")
    return (doc["id"],doc["run_attempt"],doc["workflow_id"],created,started,updated)


def _timeline(doc, *fields):
    """Retain exact timestamp evidence and validate chronological order."""
    from .supervisor_intent import stamp
    raw = tuple(doc.get(field) for field in fields)
    parsed = tuple(stamp(value) for value in raw)
    if any(a > b for a,b in zip(parsed,parsed[1:])):
        raise SupervisorError("QA observation chronology invalid")
    return raw


def _jobs(doc,policy,opening,candidate,branch):
    from .supervisor_intent import stamp
    run_id, attempt, _, run_created, run_started, run_updated = opening
    run_created, run_started, run_updated = map(stamp,(run_created,run_started,run_updated))
    required_jobs=frozenset(policy)
    rows=doc.get("jobs")
    if (not isinstance(rows,list) or type(doc.get("total_count")) is not int
            or doc["total_count"]!=len(rows) or len(rows)!=len(required_jobs)
            or any(not isinstance(r,dict) for r in rows)):
        raise SupervisorError("incomplete or unexpected exact QA job matrix")
    names=[r.get("name") for r in rows]
    ids=[r.get("id") for r in rows]
    if (any(not isinstance(n,str) for n in names) or frozenset(names)!=required_jobs
            or len(set(names))!=len(names) or any(type(i) is not int or i<1 for i in ids)
            or len(set(ids))!=len(ids)):
        raise SupervisorError("QA job identity mismatch")
    evidence=[]
    for row in rows:
        steps=row.get("steps")
        if (type(row.get("run_id")) is not int or row["run_id"]!=run_id
                or type(row.get("run_attempt")) is not int or row["run_attempt"]!=attempt
                or row.get("head_branch")!=branch or row.get("head_sha")!=candidate
                or row.get("status")!="completed" or row.get("conclusion")!="success"
                or not isinstance(steps,list) or not 1<=len(steps)<=200
                or any(not isinstance(step,dict) for step in steps)):
            raise SupervisorError("QA job incomplete or not exact candidate")
        numbers=[step.get("number") for step in steps]
        if (any(type(number) is not int or number<1 for number in numbers)
                or len(set(numbers))!=len(numbers)):
            raise SupervisorError("QA job incomplete or not exact candidate")
        job_times = _timeline(row,"created_at","started_at","completed_at")
        created,started,completed = map(stamp,job_times)
        if created < run_created or started < run_started or completed > run_updated:
            raise SupervisorError("QA job outside exact run chronology")
        selected=[]
        for name in sorted(policy[row["name"]]):
            matches=[step for step in steps if step.get("name")==name]
            if (len(matches)!=1 or matches[0].get("status")!="completed"
                    or matches[0].get("conclusion")!="success"
                    or type(matches[0].get("number")) is not int):
                raise SupervisorError("required QA step not independently successful")
            step = matches[0]
            times = _timeline(step,"started_at","completed_at")
            start,end = map(stamp,times)
            if start < started or end > completed:
                raise SupervisorError("required QA step outside exact job chronology")
            selected.append([name,step["number"],*times])
        # A single Actions job executes its required steps sequentially.
        # Compare by step number, not returned array order or name.
        ordered = sorted(selected,key=lambda item:item[1])
        if any(stamp(a[3]) > stamp(b[2]) for a,b in zip(ordered,ordered[1:])):
            raise SupervisorError("required QA step chronology overlaps or regresses")
        evidence.append([row["name"],row["id"],attempt,branch,*job_times,selected])
    return sorted(evidence)


def review_policy(run_id,workflow,workflow_blob,*,jobs=None,steps=None,job_steps=None):
    if (type(run_id) is not int or not 1<=run_id<10**18
            or not isinstance(workflow,str) or not WORKFLOW.fullmatch(workflow)
            or not isinstance(workflow_blob,str) or not SHA.fullmatch(workflow_blob)):
        raise SupervisorError("explicit reviewed workflow identity required")
    return matrix_policy(jobs,steps,job_steps)


def review(authority,source,destination,envelope,*,expected_digest,candidate_sha,run_id,
           workflow,workflow_blob,jobs=None,steps=None,job_steps=None,runner=None,completed_handoff=False):
    policy=review_policy(run_id,workflow,workflow_blob,jobs=jobs,steps=steps,job_steps=job_steps)
    runner=runner or quiet_process.run

    def candidate():
        out=package.review_candidate(authority,source,destination,envelope,
            expected_digest=expected_digest,candidate_sha=candidate_sha,published=True,
            completed_handoff=completed_handoff)
        root=Path(destination).resolve(strict=True)
        for revision in (out["base_sha"],candidate_sha):
            if git._entry(root,revision,workflow)!=workflow_blob:
                raise SupervisorError("reviewed workflow blob changed")
        return out

    first=candidate()
    prefix="repos/"+first["repository"]+"/actions/runs/"+str(run_id)
    opening=_run(_get(prefix,runner),first["repository"],first["branch"],candidate_sha,run_id,workflow)
    endpoint=prefix+"/attempts/"+str(opening[1])+"/jobs?per_page=100"
    jobs_before=_jobs(_get(endpoint,runner),policy,opening,candidate_sha,first["branch"])
    if candidate()!=first:
        raise SupervisorError("published candidate or authority changed during QA review")
    jobs_after=_jobs(_get(endpoint,runner),policy,opening,candidate_sha,first["branch"])
    closing=_run(_get(prefix,runner),first["repository"],first["branch"],candidate_sha,run_id,workflow)
    if opening!=closing or jobs_before!=jobs_after:
        raise SupervisorError("GitHub run attempt or QA matrix changed")
    if candidate()!=first:
        raise SupervisorError("published candidate or authority changed after QA matrix")
    proof=hashlib.sha256(json.dumps(["exact_attempt_timeline_v2",first["repository"],first["branch"],candidate_sha,
                          expected_digest,first["scope_sha256"],first["reviewed_master_sha"],first["handoff_sha256"],
                          opening,jobs_before,workflow_blob],sort_keys=True,
                          separators=(",",":"),ensure_ascii=False).encode("utf-8")).hexdigest()
    return {**first,"mode":"published_candidate_qa_observation",
            "status":"exact_workflow_jobs_and_steps_observed","workflow_blob_sha":workflow_blob,
            "workflow_run_id":run_id,"workflow_run_attempt":opening[1],
            "required_job_count":len(policy),
            "required_step_count":len(set().union(*policy.values())),
            "required_job_step_count":sum(map(len,policy.values())),
            "qa_evidence_sha256":proof,"workflow_metadata_verified":True,
            "functional_qa_verified":False,"workflow_semantics_verified":False,
            "worker_exit_verified":False,"dispatch_allowed":False,"release_allowed":False,
            "production_hold":True}
