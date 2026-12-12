"""Granada Engine command line: start, status, pause, resume, stop.

Every command is local deterministic Python. None of them needs a live AI
session, a subscription or a network call, so an agent whose quota is
exhausted can still start, inspect, pause, resume and stop the coordinator.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
from . import quiet_process
import sys
import time
from pathlib import Path

from . import __version__
from . import config as config_module
from . import engine as engine_module
from . import ledger as ledger_module
from . import progress
from . import providers as providers_module
from . import queue as queue_module
from . import resources
from . import supervisor
from . import supervisor_cycle
from . import candidate_review, campaign_preflight
from . import cluster_review, coordination_status
from .cluster import ClusterError
from . import orca_observe, orca_worker_receipt
from . import lab_preflight, lab_evidence_review
from . import master_bridge
from . import sessions as sessions_module
from .dispatch import DispatchError, Reservation
from .store import LockHeldError, load_json, wait_for_exit
from .util import iso, pid_alive

LAUNCHABLE_MODES = ("running", "paused")


class CliError(RuntimeError):
    """Operator-facing failure with a clear reason."""


def _load(args, *, recovery_review=False) -> tuple[Path, dict]:
    root = Path(args.root).resolve() if args.root else config_module.ROOT
    config = config_module.load(root, Path(args.config) if args.config else None)
    if not recovery_review and config.get("recovery_vault"):
        from . import state_recovery
        state_recovery.require_primary(root, config)
    return root, config


def _emit(payload: dict, text: str, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(text)


# -- status -----------------------------------------------------------------
def cmd_status(args) -> int:
    root, config = _load(args)
    state = engine_module.load_state(root, config)
    alive = pid_alive(state.get("pid"))
    queue_doc = queue_module.load(root, config)
    counts = queue_module.counts(queue_doc)
    running_sessions = sessions_module.active(root, config)
    memory = resources.memory()
    engine_config = config["engine"]
    admission = resources.admission(
        running_sessions,
        max_developers=int(engine_config["max_developers"]),
        max_local_models=int(engine_config["max_local_models"]),
        ram_mb=0,
        local=False,
        reserved_mb=int(engine_config["ram"]["reserved_mb"]),
        max_committed_mb=int(engine_config["ram"]["max_committed_mb"]),
        info=memory,
    )
    publisher = progress.Publisher(root, config)
    interrupted = bool(state.get("mode") in LAUNCHABLE_MODES and not alive)

    payload = {
        "engine": {
            "version": __version__,
            "mode": state.get("mode"),
            "pid": state.get("pid"),
            "alive": alive,
            "interrupted": interrupted,
            "started_at": state.get("started_at"),
            "updated_at": state.get("updated_at"),
            "ticks": state.get("ticks"),
            "owner": state.get("owner"),
            "last_reason": state.get("last_reason"),
            "counters": state.get("counters", {}),
        },
        "queue": {
            "counts": counts,
            "pending": [
                {
                    "id": item.get("id"),
                    "priority": item.get("priority"),
                    "attempts": item.get("attempts"),
                    "provider": item.get("provider"),
                    "model": item.get("model"),
                    "last_reason": item.get("last_reason"),
                }
                for item in queue_module.pending(queue_doc)
            ],
        },
        "slots": admission.as_dict(),
        "ram": {
            "total_mb": memory.total_mb,
            "available_mb": memory.available_mb,
            "source": memory.source,
            "reserved_mb": int(engine_config["ram"]["reserved_mb"]),
            "max_committed_mb": int(engine_config["ram"]["max_committed_mb"]),
        },
        "sessions": {
            "running": [
                {
                    "id": session.get("id"),
                    "task": session.get("task_id"),
                    "provider": session.get("provider"),
                    "model": session.get("model"),
                    "pid": session.get("pid"),
                    "pid_alive": pid_alive(session.get("pid")),
                    "worktree": session.get("worktree"),
                    "started_at": session.get("started_at"),
                }
                for session in running_sessions
            ],
            "recent": [
                {
                    "id": session.get("id"),
                    "task": session.get("task_id"),
                    "state": session.get("state"),
                    "outcome": session.get("outcome"),
                    "exit_code": session.get("exit_code"),
                }
                for session in sessions_module.load_all(root, config)[-5:]
            ],
        },
        "cooldowns": state.get("cooldowns", {}),
        "github": {
            "publish": config.get("github", {}).get("publish"),
            "issue": config.get("github", {}).get("issue"),
            "enabled": publisher.enabled,
            "note": publisher.why_disabled(),
        },
        "ledger_tail": progress.history(root, config, 5),
    }

    lines = [
        f"Granada Engine {__version__} - mode={payload['engine']['mode']}"
        f" pid={payload['engine']['pid']} alive={alive}",
        f"  reason: {payload['engine']['last_reason']}",
    ]
    if interrupted:
        lines.append(
            "  INTERRUPTED: the state says {mode} but the engine process is gone; "
            "run `start` to recover".format(mode=state.get("mode"))
        )
    lines.append(
        f"  queue: {counts['pending']} pending, {counts['running']} running, "
        f"{counts['done']} done, {counts['blocked']} blocked, {counts['failed']} failed, "
        f"{counts['cancelled']} cancelled (total {counts['total']})"
    )
    lines.append(
        f"  slots: {admission.slots_used}/{engine_config['max_developers']} developers, "
        f"{admission.local_used}/{engine_config['max_local_models']} local model(s), "
        f"committed {admission.committed_mb} MB"
    )
    lines.append(
        f"  ram: {memory.available_mb} MB free of {memory.total_mb} MB "
        f"({memory.source}) — admitted for a 0 MB probe: {admission.allowed}"
    )
    for item in payload["queue"]["pending"]:
        lines.append(
            f"  pending {item['priority']} {item['id']} "
            f"(attempts {item['attempts']}/{_limit(queue_doc, item['id'])})"
        )
    for session in payload["sessions"]["running"]:
        lines.append(
            f"  running {session['id']} {session['provider']}/{session['model']} "
            f"pid={session['pid']} alive={session['pid_alive']}"
        )
    lines.append(f"  github: {payload['github']['publish']} — {payload['github']['note']}")
    _emit(payload, "\n".join(lines), args.json)
    return 0


def _limit(queue_doc: dict, item_id: str) -> int:
    item = queue_module.get(queue_doc, item_id)
    return int(item.get("max_attempts", 3)) if item else 0


# -- start ------------------------------------------------------------------
def cmd_start(args) -> int:
    root, config = _load(args)
    if args.detach:
        return _start_detached(root, config, args)
    engine = engine_module.Engine(root, config)
    try:
        result = engine.run(max_ticks=args.max_ticks, exit_when_idle=args.exit_when_idle)
    except (engine_module.EngineError, LockHeldError) as error:
        print(f"granada engine: {error}", file=sys.stderr)
        return 1
    payload = {"started": True, "foreground": True, "final": result}
    _emit(payload, f"Granada Engine finished: {result}", args.json)
    return 0


def _start_detached(root: Path, config: dict, args) -> int:
    state = engine_module.load_state(root, config)
    if pid_alive(state.get("pid")):
        payload = {"started": False, "reason": "engine already running", "pid": state.get("pid")}
        _emit(payload, f"Engine already running as pid {state.get('pid')}", args.json)
        return 0
    state_dir = config_module.state_dir(root, config)
    state_dir.mkdir(parents=True, exist_ok=True)
    log_path = state_dir / "engine.log"
    command = [sys.executable, str(root / "tools" / "granada.py"), "start", "--foreground"]
    if args.max_ticks is not None:
        command += ["--max-ticks", str(args.max_ticks)]
    if args.exit_when_idle:
        command += ["--exit-when-idle"]
    if args.root:
        command += ["--root", str(root)]
    if args.config:
        command += ["--config", str(args.config)]
    creation = 0
    kwargs: dict = {}
    if os.name == "nt":
        creation = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    handle = log_path.open("a", encoding="utf-8")
    try:
        handle.write(f"\n--- granada start {iso()} argv={command} ---\n")
        handle.flush()
        process = quiet_process.Popen(
            command,
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            stdout=handle,
            stderr=subprocess.STDOUT,
            creationflags=creation,
            **kwargs,
        )
    finally:
        handle.close()
    time.sleep(1.0)
    alive = pid_alive(process.pid)
    payload = {"started": alive, "pid": process.pid, "log": str(log_path)}
    _emit(
        payload,
        f"Granada Engine {'started' if alive else 'failed to start'} "
        f"as pid {process.pid}; log {log_path}",
        args.json,
    )
    return 0 if alive else 1


# -- pause / resume / stop ---------------------------------------------------
def cmd_pause(args) -> int:
    return _mode(args, "paused")


def cmd_resume(args) -> int:
    root, config = _load(args)
    state = engine_module.load_state(root, config)
    alive = pid_alive(state.get("pid"))
    if not alive and not args.no_launch:
        engine_module.finalize_offline(root, config)
        payload = {"mode": "running", "engine_alive": False, "relaunched": True}
        _emit(
            payload,
            "No live engine was found; recovering sessions and starting a fresh engine.",
            args.json,
        )
        return cmd_start(_namespace(args, detach=True, max_ticks=None, exit_when_idle=False))
    return _mode(args, "running")


def cmd_stop(args) -> int:
    root, config = _load(args)
    state = engine_module.load_state(root, config)
    alive = pid_alive(state.get("pid"))
    engine_module.Engine(root, config).request("stopped")
    if alive:
        gone = wait_for_exit(int(state["pid"]), timeout=args.wait)
        result = {"engine_alive": not gone, "waited_seconds": args.wait}
        if not gone:
            result["note"] = "engine did not exit before --wait; it will stop on its next tick"
        result["queue"] = queue_module.counts(queue_module.load(root, config))
        _emit(
            result,
            "Stop requested. Engine alive={alive}.".format(alive=not gone),
            args.json,
        )
        return 0 if gone else 1
    result = engine_module.finalize_offline(root, config)
    result["engine_alive"] = False
    _emit(result, "No live engine; sessions finalized offline.", args.json)
    return 0


def _mode(args, mode: str) -> int:
    root, config = _load(args)
    state = engine_module.load_state(root, config)
    alive = pid_alive(state.get("pid"))
    engine_module.Engine(root, config).request(mode)
    payload = {"mode": mode, "engine_alive": alive, "pid": state.get("pid")}
    if not alive:
        payload["note"] = "no live engine process; start will recover interrupted sessions"
    text = f"Mode set to {mode}; engine alive={alive}."
    if "note" in payload:
        text += f" {payload['note']}"
    _emit(payload, text, args.json)
    return 0


def _namespace(args, **overrides) -> argparse.Namespace:
    data = dict(vars(args))
    data.update(overrides)
    return argparse.Namespace(**data)


# -- probe -------------------------------------------------------------------
def cmd_probe(args) -> int:
    root, config = _load(args)
    adapters = providers_module.build_adapters(config, root)
    results = []
    for adapter in adapters:
        targets = [args.model] if args.model and args.provider == adapter.name else [
            model["id"] for model in adapter.models
        ]
        if args.provider and args.provider != adapter.name:
            continue
        for model_id in targets:
            results.append(adapter.probe(model_id).as_dict())
    payload = {"probed_at": iso(), "results": results}
    lines = ["Provider probe (CLI and endpoint checks):"]
    for entry in results:
        lines.append(
            f"  {entry['state'].upper():11} {entry['provider']}/{entry['model']} - {entry['detail']}"
        )
    _emit(payload, "\n".join(lines), args.json)
    return 0 if all(entry["state"] in ("ready", "disabled") for entry in results) else 1


# -- queue -------------------------------------------------------------------
def cmd_enqueue(args) -> int:
    root, config = _load(args)
    queue_doc = queue_module.load(root, config)
    created = []
    if args.native_extra_target and (not args.native_target or not args.native_edit):
        raise CliError("--native-extra-target requires --native-target and --native-edit")
    if args.native_edit and not args.native_target:
        raise CliError("--native-edit requires --native-target")
    if args.native_target and (args.from_action_queue or not args.verify or args.tracked_task):
        raise CliError("--native-target requires a manual untracked job with --verify")
    if args.native_target:
        from granada_native_worker import validate_targets, validate_context
        try:
            targets = validate_targets([args.native_target, *args.native_extra_target])
            validate_context(args.context or [], targets)
        except ValueError as error:
            raise CliError(str(error)) from error
    if args.from_action_queue:
        created.extend(_from_action_queue(root, config, queue_doc, args))
    else:
        if not args.id or not args.repository or (not args.brief and not args.brief_file):
            raise CliError(
                "enqueue needs --id, --repository and --brief or --brief-file "
                "(or use --from-action-queue)"
            )
        brief = args.brief
        if args.brief_file:
            brief = Path(args.brief_file).read_text(encoding="utf-8")
        item = queue_module.make_item(
            item_id=args.id,
            title=args.title or args.id,
            repository=args.repository,
            brief=brief,
            source=args.source,
            branch=args.branch,
            context=args.context or [],
            priority=args.priority,
            tracked_task_id=args.tracked_task,
            verify_command=shlex.split(args.verify) if args.verify else None,
            max_attempts=args.max_attempts,
            depends_on=args.depends_on,
        )
        if args.native_target:
            item["native_target"] = args.native_target
            item["native_edit"] = bool(args.native_edit)
            if args.native_extra_target:
                item["native_extra_targets"] = args.native_extra_target
        queue_module.add(queue_doc, item)
        created.append(item)
    if args.dry_run:
        payload = {
            "dry_run": True,
            "candidates": [item["id"] for item in created],
            "enqueued": [],
            "counts": queue_module.counts(queue_module.load(root, config)),
        }
        lines = [
            f"candidate {item['id']} ({item['priority']}, {item['repository']})"
            for item in created
        ]
        _emit(payload, "\n".join(lines) or "no candidates", args.json)
        return 0

    queue_doc = queue_module.append_items(root, config, created)
    payload = {
        "enqueued": [item["id"] for item in created],
        "counts": queue_module.counts(queue_doc),
    }
    lines = [f"enqueued {item['id']} ({item['priority']}, {item['repository']})" for item in created]
    _emit(payload, "\n".join(lines) or "nothing enqueued", args.json)
    return 0


def _from_action_queue(root: Path, config: dict, queue_doc: dict, args) -> list[dict]:
    command = [
        sys.executable,
        str(root / "tools" / "agent_orchestrator.py"),
        "--batch-size",
        str(args.from_action_queue),
        "--json",
    ]
    if args.repository_filter:
        command += ["--repository", args.repository_filter]
    completed = quiet_process.run(command, capture_output=True, text=True, cwd=str(root))
    if completed.returncode != 0:
        raise CliError(f"agent_orchestrator failed: {completed.stderr.strip()[:500]}")
    try:
        packet = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise CliError(f"agent_orchestrator returned no usable JSON: {error}") from error
    dispatch = packet.get("dispatch") or []
    if not dispatch and packet.get("task_id"):
        # --batch-size 1 makes agent_orchestrator return one flat packet.
        dispatch = [packet]
    if not dispatch:
        return []
    created = []
    for entry in dispatch:
        item_id = entry.get("task_id")
        if queue_module.get(queue_doc, item_id):
            continue
        brief = (
            f"{entry.get('title') or item_id}\n\n"
            f"Repository: {entry.get('repository')}\n"
            f"Priority: {entry.get('priority')}\n"
            f"Next action: {entry.get('next_action')}\n"
            f"Evidence: {entry.get('evidence')}\n"
            f"Last handoff: {json.dumps(entry.get('last_handoff'), ensure_ascii=False)}"
        )
        item = queue_module.make_item(
            item_id=item_id,
            title=entry.get("title") or item_id,
            repository=entry.get("repository"),
            brief=brief,
            branch=args.branch_prefix + "/" + _safe(item_id),
            priority=entry.get("priority") or "P2",
            tracked_task_id=item_id,
            max_attempts=args.max_attempts,
        )
        if args.dry_run:
            item["state"] = "pending"
            item["last_reason"] = "dry run: not dispatched, no claim created"
        queue_module.add(queue_doc, item)
        created.append(item)
    return created


def _safe(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in value).strip("-")[:60]


def cmd_queue(args) -> int:
    root, config = _load(args)
    queue_doc = queue_module.load(root, config)
    items = queue_doc.get("items", [])
    if args.state:
        items = [item for item in items if item.get("state") == args.state]
    payload = {"counts": queue_module.counts(queue_doc), "items": items}
    lines = [f"{payload['counts']}"]
    for item in items:
        lines.append(
            f"  [{item.get('state'):8}] {item.get('priority')} {item.get('id')} "
            f"attempts={item.get('attempts')}/{item.get('max_attempts')} "
            f"provider={item.get('provider')} model={item.get('model')}"
            + (f"\n            reason: {item.get('last_reason')}" if item.get("last_reason") else "")
        )
    _emit(payload, "\n".join(lines), args.json)
    return 0


# -- report ------------------------------------------------------------------
def cmd_report(args) -> int:
    root, config = _load(args)
    text = progress.summary(root, config, limit=args.limit)
    payload = {"events": progress.history(root, config, args.limit)}
    if not args.post:
        _emit(payload, text, args.json)
        return 0
    publisher = progress.Publisher(root, config)
    state = engine_module.load_state(root, config)
    counts = queue_module.counts(queue_module.load(root, config))
    body = (
        f"### Granada Engine progress {iso()}\n\n"
        f"- mode: `{state.get('mode')}` (pid `{state.get('pid')}`)\n"
        f"- queue: `{counts}`\n"
        f"- counters: `{state.get('counters')}`\n\n"
        f"```\n{redact_report(text)}\n```\n\n"
        "_Local autonomous coordinator. Publication is evidence of the ledger, "
        "not of QA, device or release validation._"
    )
    ok, detail = publisher.publish(body)
    payload["published"] = ok
    payload["detail"] = detail
    _emit(payload, f"publish={ok} {detail}\n{text}", args.json)
    return 0 if ok else 1


def redact_report(text: str) -> str:
    from .util import redact

    return redact(text, 6000)


# -- multi-repository ledger ------------------------------------------------
def _ledger_rows(rows: list[dict]) -> list[str]:
    lines = []
    for row in rows:
        lease = row.get("lease") or {}
        line = (
            f"  [{row.get('state', '?'):9}] {row.get('priority', '?')} "
            f"{row.get('id')} {row.get('repository')}"
        )
        if row.get("depends_on"):
            line += " depends=" + ",".join(row["depends_on"])
        if lease.get("worker_id"):
            line += f" worker={lease.get('worker_id')} expires={lease.get('expires_at')}"
        if row.get("last_reason"):
            line += f" | {row.get('last_reason')}"
        lines.append(line)
    return lines


def cmd_ledger(args) -> int:
    root, config = _load(args)
    if args.ledger_action in ("list", "ready", "show", "summary"):
        return _cmd_ledger(args, root, config)
    if config.get("managed_recovery") and args.ledger_action != "promotion-status":
        from . import recovery_profile
        if args.ledger_action in ("lease", "renew", "release"):
            raise CliError("managed offline profiles cannot create or consume execution lease tokens")
        with recovery_profile.operation(root, config):
            return _ledger_mutation(args, root, config)
    return _ledger_mutation(args, root, config)


def _ledger_mutation(args, root, config) -> int:
    with ledger_module.writer(root, config):
        if config.get("recovery_vault"):
            from . import state_recovery
            state_recovery.require_primary(root, config)
        if config.get("managed_recovery") and args.ledger_action not in ("recover-promotion", "promotion-status"):
            from . import recovery_profile
            recovery_profile.require_checkpoint(root, config)
        result = _cmd_ledger(args, root, config)
    if result == 0 and config.get("recovery_vault") and args.ledger_action != "promotion-status":
        from . import state_recovery
        try:
            state_recovery.checkpoint(root, config)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"granada: ledger action committed; recovery checkpoint held; do not replay: {exc}", file=sys.stderr)
            return 2
    return result


def _cmd_ledger(args, root, config) -> int:
    action = args.ledger_action
    from . import promotion_tx
    if action in ("recover-promotion","promotion-status"):
        with queue_module._writer(root, config):
            report=(promotion_tx.recover_locked(root,config) if action=="recover-promotion"
                    else promotion_tx.inspect_locked(root,config))
        _emit(report,json.dumps(report,indent=2),args.json)
        return 2 if report["status"]=="independent_review_required" else 0
    doc = ledger_module.load(root, config)
    queue_doc = None

    if action == "add":
        duplicate = ledger_module.find_duplicate(
            doc, repository=args.repository, title=args.title, source=args.source)
        if duplicate is not None and not args.allow_duplicate:
            ledger_module.record_duplicate_rejection(
                doc, task_id=args.id, duplicate_of=duplicate["id"])
            ledger_module.save_locked(root, config, doc)
            raise CliError(
                f"task {args.id} duplicates active task {duplicate['id']} "
                "(same repository/title)")
        row = ledger_module.add_task(
            doc, task_id=args.id, title=args.title, repository=args.repository,
            priority=args.priority, brief=args.brief, source=args.source,
            branch=args.branch, depends_on=args.depends_on,
            max_attempts=args.max_attempts, allow_duplicate=args.allow_duplicate)
        ledger_module.save_locked(root, config, doc)
        _emit({"task": row}, "\n".join(_ledger_rows([row])), args.json)
        return 0

    if action == "list":
        rows = ledger_module.list_tasks(
            doc, state=args.state, repository=args.repository)
        _emit({"tasks": rows, "summary": ledger_module.summary(doc)},
              "\n".join([str(ledger_module.summary(doc))] + _ledger_rows(rows)),
              args.json)
        return 0

    if action == "ready":
        rows = ledger_module.ready_tasks(
            doc, repository=args.repository, limit=args.limit)
        _emit({"tasks": rows}, "\n".join(_ledger_rows(rows)) or "no ready tasks",
              args.json)
        return 0

    if action == "show":
        row = ledger_module.task(doc, args.id)
        if row is None:
            raise CliError(f"unknown task {args.id!r}")
        _emit({"task": row}, "\n".join(_ledger_rows([row])), args.json)
        return 0

    if action == "summary":
        summary = ledger_module.summary(doc)
        _emit(summary, json.dumps(summary, indent=2), True)
        return 0

    if action == "worker-register":
        worker = ledger_module.register_worker(
            doc, worker_id=args.worker, host=args.host, node_id=args.node,
            roles=args.role, capacity=args.capacity)
        ledger_module.save_locked(root, config, doc)
        _emit({"worker": worker}, json.dumps(worker, indent=2), True)
        return 0

    if action == "worker-heartbeat":
        worker = ledger_module.heartbeat_worker(doc, worker_id=args.worker)
        ledger_module.save_locked(root, config, doc)
        _emit({"worker": worker}, json.dumps(worker, indent=2), True)
        return 0

    if action == "lease":
        # A queue commit may have survived a crash before the ledger marker.
        # Reject competing manual ownership, even for an unrelated reused ID.
        with queue_module._writer(root, config):
            queue_doc = queue_module.load(root, config)
            if queue_module.get(queue_doc, args.id) is not None:
                raise CliError("task already exists in engine queue; reconcile before leasing")
            target=ledger_module.task(doc,args.id)
            if target is not None and ledger_module.queue_repository_reserved(queue_doc,target):
                raise CliError("repository reserved by engine queue; reconcile before leasing")
            row = ledger_module.lease_task(
                doc, task_id=args.id, worker_id=args.worker,
                ttl_seconds=args.ttl)
            ledger_module.save_locked(root, config, doc)
        _emit({"task": row}, "\n".join(_ledger_rows([row])) +
              "\nlease token: " + row["lease"]["token"], args.json)
        return 0

    if action == "renew":
        row = ledger_module.renew_lease(
            doc, task_id=args.id, worker_id=args.worker,
            lease_token=args.lease_token, ttl_seconds=args.ttl)
        ledger_module.save_locked(root, config, doc)
        _emit({"task": row}, "\n".join(_ledger_rows([row])), args.json)
        return 0

    if action == "release":
        row = ledger_module.release_lease(
            doc, task_id=args.id, worker_id=args.worker,
            lease_token=args.lease_token, reason=args.reason)
        ledger_module.save_locked(root, config, doc)
        _emit({"task": row}, "\n".join(_ledger_rows([row])), args.json)
        return 0

    if action in ("finish", "complete", "fail", "cancel", "block"):
        state = {"finish": getattr(args, "state", None), "complete": "done", "fail": "failed",
                 "cancel": "cancelled", "block": "blocked"}[action]
        with queue_module._writer(root, config):
            queue_doc = queue_module.load(root, config)
            if queue_module.get(queue_doc, args.id) is not None:
                raise CliError("task already exists in engine queue; reconcile before finishing")
            row = ledger_module.finish_task(
                doc, task_id=args.id, state=state, worker_id=args.worker,
                lease_token=args.lease_token, outcome=args.outcome, note=args.note)
            ledger_module.save_locked(root, config, doc)
        _emit({"task": row}, "\n".join(_ledger_rows([row])), args.json)
        return 0

    if action == "reap":
        quarantined = ledger_module.sweep_expired(doc)
        ledger_module.save_locked(root, config, doc)
        _emit({"quarantined": quarantined, "reclaimed": [], "summary": ledger_module.summary(doc)},
              f"quarantined {len(quarantined)} expired lease(s); exit review required: {quarantined}", args.json)
        return 0

    if action == "promote":
        # Lock order is ledger -> queue. Never write a stale queue snapshot.
        with queue_module._writer(root, config):
            queue_doc = queue_module.load(root, config)
            created = promotion_tx.promote_locked(root,config,doc,queue_doc,limit=args.limit)
        _emit({"promoted": created, "counts": queue_module.counts(queue_doc)},
              f"promoted {len(created)} ready task(s): {created}", args.json)
        return 0

    if action == "sync":
        with queue_module._writer(root, config):
            queue_doc = queue_module.load(root, config)
            changed = ledger_module.sync_from_queue(doc, queue_doc)
            ledger_module.save_locked(root, config, doc)
        _emit({"changed": changed, "summary": ledger_module.summary(doc)},
              f"synchronized {len(changed)} task(s): {changed}", args.json)
        return 0

    raise CliError(f"unknown ledger action {action!r}")


def cmd_state_recovery(args) -> int:
    from . import recovery, recovery_profile, runtime_journals, external_journals, state_recovery, archived_authority, checkpoint_schedule
    root, config = _load(args, recovery_review=True)
    try:
        if args.recovery_action.startswith("schedule-") and not args.config:
            raise ValueError("explicit private --config required for schedule operations")
        if args.recovery_action == "runtime-status":
            result = runtime_journals.read_projection(root, config)
        elif args.recovery_action == "schedule-create":
            result = checkpoint_schedule.create(root, config, args.interval_minutes)
        elif args.recovery_action == "schedule-status":
            result = checkpoint_schedule.status(root, config)
        elif args.recovery_action == "schedule-tick":
            result = checkpoint_schedule.tick(root, config, args.schedule_id)
        elif args.recovery_action in ("schedule-windows-plan", "schedule-windows-verify"):
            from . import windows_checkpoint_task
            result = windows_checkpoint_task.plan(root, config, args.schedule_id, Path(args.pythonw),
                                                   args.user_sid, Path(args.destination),
                                                   verify=args.recovery_action == "schedule-windows-verify")
        elif args.recovery_action == "schedule-review":
            result = checkpoint_schedule.review(root, config, args.schedule_id)
        elif args.recovery_action == "schedule-reconcile":
            result = checkpoint_schedule.reconcile(root, config, args.schedule_id, args.generation, args.archive_sha256)
        elif args.recovery_action == "schedule-metadata-review":
            result = checkpoint_schedule.metadata_review(root, config, args.schedule_id)
        elif args.recovery_action == "schedule-metadata-recover":
            result = checkpoint_schedule.metadata_recover(root, config, args.schedule_id, args.generation,
                                                          args.archive_sha256, args.record_sha256)
        elif args.recovery_action == "schedule-metadata-export":
            result = checkpoint_schedule.metadata_export(root, config, args.schedule_id, Path(args.destination))
        elif args.recovery_action == "schedule-metadata-verify":
            result = checkpoint_schedule.metadata_verify(root, config, Path(args.destination), args.export_sha256)
        elif args.recovery_action == "review-verify":
            result = state_recovery.verify_review(root, config, Path(args.destination),
                                                  generation=args.generation,
                                                  archive=Path(args.archive) if args.archive else None,
                                                  archive_sha256=args.archive_sha256)
        elif args.recovery_action == "result-review":
            result=state_recovery.review_package_result(root,config,args.generation,
                archive=Path(args.archive) if args.archive else None,
                archive_sha256=args.archive_sha256,result_sha256=args.result_sha256,
                master_checkout=Path(args.master_checkout) if args.master_checkout else None,
                master_sha=args.master_sha,result_source=args.result_source,
                job_review=args.owned_job_review,job_reference=args.owned_job_bundle)
        elif args.recovery_action == "runtime-authority-review":
            result = archived_authority.review_generation(root, config, args.generation,
                                                         Path(args.master_checkout), args.master_sha,
                                                         archive=Path(args.archive) if args.archive else None,
                                                         archive_sha256=args.archive_sha256,
                                                         history_offset=args.history_offset, history_limit=args.history_limit)
        elif args.recovery_action == "runtime-source-plan":
            result = external_journals.plan(root, config, Path(args.source))
        elif args.recovery_action == "checkpoint-series":
            result = state_recovery.checkpoint_series(root, config, samples=args.samples, interval=args.interval,
                config_guard=lambda: config_module.load(root, Path(config["_config_path"])) == config)
        elif args.recovery_action == "runtime-preview":
            result = runtime_journals.external_preview(root, config, Path(args.source))
        elif args.recovery_action == "runtime-stage":
            result = runtime_journals.external_stage(root, config, Path(args.source), args.expected_digest, Path(args.destination))
        elif args.recovery_action == "profile-status":
            result = recovery_profile.status(root, config)
        elif args.recovery_action == "profile-create":
            result = recovery_profile.create(root, config, Path(args.destination), Path(args.vault))
        elif args.recovery_action == "migration-preview":
            result = recovery_profile.migration_preview(root, config)
        elif args.recovery_action == "migration-stage":
            result = recovery_profile.stage_migration(root, config, args.expected_digest, Path(args.destination))
        elif args.recovery_action == "compare-reference":
            result = state_recovery.compare_reference(root, config, Path(args.reference_archive), args.reference_sha256)
        elif args.recovery_action == "checkpoint":
            result = recovery.checkpoint_state(root, config,
                reference_archive=Path(args.reference_archive) if args.reference_archive else None,
                reference_sha256=args.reference_sha256)
        elif args.recovery_action == "list":
            result = recovery.list_state_generations(root, config)
        elif args.recovery_action == "preview":
            result = recovery.preview_state(root, config, args.generation)
        elif args.recovery_action == "export":
            result = recovery.export_state_generation(root, config, args.generation, Path(args.destination))
        elif args.recovery_action == "import-review":
            result = recovery.import_state_review(root, config, Path(args.archive), Path(args.destination),
                                                  archive_sha256=args.archive_sha256)
        else:
            result = recovery.restore_state_review(root, config, args.generation, Path(args.destination))
    except (OSError, ValueError, RuntimeError) as exc:
        raise CliError("state recovery held: " + str(exc)) from exc
    _emit(result, json.dumps(result, indent=2), args.json)
    if args.recovery_action == "profile-status" and result["status"] not in ("protected", "baseline_only"):
        return 2
    if args.recovery_action == "runtime-status" and result["status"] != "historical_records":
        return 2
    if args.recovery_action == "checkpoint-series" and result["status"] != "series_complete":
        return 2
    if args.recovery_action.startswith("schedule-") and result["status"] in (
            "schedule_pending_review", "schedule_invalid", "schedule_clock_review", "schedule_held"):
        return 2
    if args.recovery_action == "review-verify" and result["status"] != "review_bytes_verified":
        return 2
    if args.recovery_action == "compare-reference" and not result["history_retained"]:
        return 2
    return 0


# -- parser ------------------------------------------------------------------
def cmd_coordination_status(args) -> int:
    from . import store,strict_json,runtime_journals
    path=Path(args.journal)
    project = coordination_status.cluster if args.kind == "cluster" else coordination_status.supervisor
    name=runtime_journals.CLUSTER if args.kind=="cluster" else runtime_journals.SUPERVISOR
    limit=runtime_journals.byte_limit(name)
    try:
        retained=store.retain_state(path,limit)
        raw=retained[0]
        result=project(None if raw is None else strict_json.loads(raw.decode("utf-8")))
        store.verify_retained_state(path,limit,retained)
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        result=project({})
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 2 if result["state"] in ("invalid", "not_observed") else 0


def cmd_authority_reconcile(args) -> int:
    try:
        report = master_bridge.MasterCheckout(args.master_checkout).recover_publication()
    except (OSError, ValueError, TypeError, RecursionError, master_bridge.BridgeError):
        raise CliError("authority transaction not proven published; preserve journal") from None
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def cmd_cluster_review(args) -> int:
    try:
        contract = candidate_review.read_contract(args.contract)
        result = cluster_review.record_candidate(args.journal, args.checkout, contract,
                                                 syntax=args.syntax)
    except (OSError, ValueError, TypeError, RecursionError, ClusterError):
        raise CliError("cluster review rejected; reservation preserved") from None
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_cluster_reconcile(args) -> int:
    try:
        authority = master_bridge.MasterCheckout(args.master_checkout)
        result = cluster_review.reconcile(args.journal, authority)
    except (OSError, ValueError, TypeError, RecursionError, ClusterError, master_bridge.BridgeError):
        raise CliError("cluster reconciliation blocked; reservation preserved") from None
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_candidate_review(args) -> int:
    try:
        contract = candidate_review.read_contract(args.contract)
        report = candidate_review.review(args.checkout, contract, branch=args.branch,
                                         candidate_sha=args.candidate_sha, syntax=args.syntax)
        if args.output:
            lab_preflight.save_capture(args.output, report)
    except (OSError, ValueError, TypeError, RecursionError):
        raise CliError("candidate review rejected; no source or state modified") from None
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def cmd_campaign_preflight(args) -> int:
    try:
        entries = campaign_preflight.read_manifest(args.manifest)
        authority = master_bridge.MasterCheckout(args.master_checkout)
        report = campaign_preflight.plan(authority, entries)
        if args.output:
            lab_preflight.save_capture(args.output, report)
    except (OSError, ValueError, TypeError, RecursionError, master_bridge.BridgeError):
        raise CliError("campaign preflight rejected; no dispatch or claim mutation") from None
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 2


def cmd_reviewed_package(args) -> int:
    from . import reviewed_package
    try:
        authority = master_bridge.MasterCheckout(args.master_checkout)
        if args.package_action == "prepare":
            contract = candidate_review.read_contract(args.contract)
            report = reviewed_package.prepare(authority,contract,args.branch,args.source,
                                               args.worktree,args.envelope)
        elif args.package_action == "verify":
            report = reviewed_package.verify(authority,args.source,args.worktree,args.envelope,
                                              expected_digest=args.expected_envelope_sha256)
        elif args.package_action == "candidate":
            report = reviewed_package.review_candidate(authority,args.source,args.worktree,args.envelope,
                    expected_digest=args.expected_envelope_sha256,candidate_sha=args.candidate_sha)
        elif args.package_action == "published-qa":
            from . import published_qa
            report = published_qa.review(authority,args.source,args.worktree,args.envelope,
                    expected_digest=args.expected_envelope_sha256,candidate_sha=args.candidate_sha,
                    run_id=args.qa_run,workflow=args.qa_workflow,workflow_blob=args.qa_workflow_blob,
                    completed_handoff=args.completed_handoff,
                    **published_qa.cli_matrix(args.qa_job,args.qa_step,args.qa_job_step))
        elif args.package_action == "spec":
            report = reviewed_package.prepare_native_spec(authority,args.source,args.worktree,args.envelope,
                    args.spec_output,expected_digest=args.expected_envelope_sha256)
        else:
            from . import reviewed_package_watch, orca_request_receipt
            selector = orca_request_receipt.read_selector(args.selector)
            opts = dict(expected_digest=args.expected_envelope_sha256,selector=selector,watch_path=args.journal)
            if args.package_action == "watch":
                report = reviewed_package_watch.watch(authority,args.source,args.worktree,args.envelope,
                        ticks=args.ticks,interval=args.interval,**opts)
            elif args.package_action == "status":
                report = reviewed_package_watch.inspect(authority,args.source,args.worktree,args.envelope,
                        result_file=args.result_file,expected_result_digest=args.expected_result_sha256,**opts)
            else:
                from . import process_cohort
                process_selector = process_cohort.read_selector(args.process_selector) if args.process_selector else None
                qa_values=(args.qa_run,args.qa_workflow,args.qa_workflow_blob,args.qa_job,args.qa_step,args.qa_job_step)
                qa_options=None
                if any(value is not None for value in qa_values):
                    from . import published_qa
                    if any(value is None for value in qa_values[:3]):
                        raise CliError("complete published QA run and workflow identity required")
                    qa_options=dict(run_id=args.qa_run,workflow=args.qa_workflow,workflow_blob=args.qa_workflow_blob,
                                    **published_qa.cli_matrix(args.qa_job,args.qa_step,args.qa_job_step))
                report = reviewed_package_watch.review_result(authority,args.source,args.worktree,args.envelope,
                        candidate_sha=args.candidate_sha,process_selector=process_selector,
                        process_journal=args.process_journal,process_reference=args.process_reference,
                        process_reference_sha256=args.process_reference_sha256,qa_options=qa_options,completed_handoff=args.completed_handoff,
                        result_output=args.result_output,job_review=args.owned_job_review,
                        job_review_sha256=args.owned_job_review_sha256,**opts)
    except (OSError,ValueError,TypeError,RecursionError,RuntimeError):
        raise CliError("package review held; preserve worktree and envelope") from None
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 2


def cmd_supervisor_rehearsal(args) -> int:
    if args.campaign_tasks is not None:
        if args.schema != 2:
            raise CliError("campaign rehearsal requires --schema 2")
        result = supervisor_cycle.rehearsal_campaign(tasks=args.campaign_tasks)
    else:
        result = supervisor_cycle.rehearsal(version=args.schema)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_supervisor_cycle_review(args) -> int:
    report = supervisor_cycle.inspect_file(Path(args.journal))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    # Inspection is not a successful runtime readiness check.
    return 2


def cmd_supervisor_preview(args) -> int:
    # Explicit local input only; no network or active engine state.
    try:
        snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CliError("invalid supervisor snapshot") from error
    print(json.dumps(supervisor.evaluate(snapshot), indent=2, ensure_ascii=False))
    return 0


def cmd_supervisor_inspect_orca(args) -> int:
    print(json.dumps(orca_observe.inspect(dispatch_ids=args.dispatch),
                     indent=2, ensure_ascii=False))
    return 0


def cmd_supervisor_prepare_worktree(args) -> int:
    from . import workspace_preparation, orca_task_binding
    try:
        contract = candidate_review.read_contract(args.contract)
        claim = orca_task_binding.read_claim(args.claim)
        authority = master_bridge.MasterCheckout(args.master_checkout)
        report = workspace_preparation.prepare(authority,contract,claim,args.source,args.destination)
    except (OSError,ValueError,TypeError,RecursionError,RuntimeError):
        raise CliError("worktree preparation held; preserve any local path or branch for review") from None
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 2


def cmd_supervisor_verify_handoff(args) -> int:
    from . import prepared_handoff, orca_task_binding
    try:
        contract = candidate_review.read_contract(args.contract)
        claim = orca_task_binding.read_claim(args.claim)
        authority = master_bridge.MasterCheckout(args.master_checkout)
        report = prepared_handoff.verify(authority, contract, claim, args.source,
                                         args.destination, args.spec)
        if args.output:
            lab_preflight.save_capture(args.output, report)
    except (OSError, ValueError, TypeError, RecursionError, RuntimeError):
        raise CliError("prepared handoff held; preserve worktree and private spec") from None
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 2


def cmd_supervisor_process_cohort(args) -> int:
    from . import process_cohort, orca_worker_receipt
    try:
        if args.cohort_action == "prepare":
            result = process_cohort.prepare_selector(orca_worker_receipt.read_selector(args.worker_selector),
                                                     args.pid, args.destination)
        elif args.cohort_action in ("initialize", "sample"):
            operation = process_cohort.initialize if args.cohort_action == "initialize" else process_cohort.sample
            result = operation(process_cohort.read_selector(args.selector), args.journal)
        elif args.cohort_action in ("export-review","verify-review","compare-review"):
            from . import cohort_bundle
            if args.cohort_action=="export-review":
                result=cohort_bundle.export(args.journal,args.destination)
            elif args.cohort_action=="verify-review":
                result=cohort_bundle.verify(args.bundle,args.bundle_sha256)
            else:
                result=cohort_bundle.compare(args.journal,args.bundle,args.bundle_sha256)
        elif args.cohort_action=="verify-owned-job-review":
            from . import owned_job_review
            result=owned_job_review.verify(args.review,args.review_sha256,args.bundle,args.bundle_sha256)
        elif args.cohort_action=="recover-missing-copy":
            from . import cohort_recovery
            result=cohort_recovery.recover_missing_copy(args.journal,
                    process_cohort.read_selector(args.selector),args.component,args.expected_digest,
                    reference_bundle=args.reference_bundle,reference_sha256=args.reference_sha256)
        elif args.cohort_action in ("review-recovery","recover-primary"):
            from . import cohort_recovery
            selector=process_cohort.read_selector(args.selector)
            result=(cohort_recovery.review(args.journal,selector) if args.cohort_action=="review-recovery"
                    else cohort_recovery.recover(args.journal,selector,args.expected_digest,
                                                 reference_bundle=args.reference_bundle,
                                                 reference_sha256=args.reference_sha256))
        else:
            result = process_cohort.status(args.journal)
        if getattr(args, "output", None):
            lab_preflight.save_capture(args.output, result)
    except (OSError, ValueError, TypeError, RuntimeError, RecursionError):
        raise CliError("process cohort held; preserve journal and existing workers") from None
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 2


def cmd_supervisor_post_exit_review(args) -> int:
    from . import post_exit_review, orca_task_binding, orca_request_receipt, process_cohort
    try:
        contract=candidate_review.read_contract(args.contract)
        claim=orca_task_binding.read_claim(args.claim)
        selector=orca_request_receipt.read_selector(args.selector)
        authority=master_bridge.MasterCheckout(args.master_checkout)
        if bool(args.process_selector)!=bool(args.process_journal):
            raise ValueError("both process cohort inputs required")
        process_selector=process_cohort.read_selector(args.process_selector) if args.process_selector else None
        report=post_exit_review.review(authority,contract,claim,selector,args.journal,
                         args.source,args.destination,args.candidate_sha,published=args.published,
                         process_selector=process_selector,process_journal=args.process_journal,
                         process_reference=args.process_reference,process_reference_sha256=args.process_reference_sha256)
        if args.output:
            lab_preflight.save_capture(args.output,report)
    except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
        raise CliError("post-exit review held; preserve candidate and journal") from None
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 2


def cmd_supervisor_prepare_spec(args) -> int:
    from . import orca_task_binding
    try:
        contract = candidate_review.read_contract(args.contract)
        claim = orca_task_binding.read_claim(args.claim)
        authority = master_bridge.MasterCheckout(args.master_checkout)
        report = orca_task_binding.prepare_spec(authority,contract,claim,args.output)
    except (OSError,ValueError,TypeError,RecursionError,RuntimeError):
        raise CliError("private task specification not prepared; no dispatch") from None
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 2


def cmd_supervisor_bound_request(args) -> int:
    from . import orca_task_binding, orca_request_receipt
    try:
        contract = candidate_review.read_contract(args.contract)
        claim = orca_task_binding.read_claim(args.claim)
        selector = orca_request_receipt.read_selector(args.selector)
        authority = master_bridge.MasterCheckout(args.master_checkout)
        report = orca_task_binding.review(authority,contract,claim,selector)
        if args.output:
            lab_preflight.save_capture(args.output,report)
    except (OSError,ValueError,TypeError,RecursionError,RuntimeError):
        raise CliError("bound request review held; no release or dispatch") from None
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 2


def cmd_supervisor_request_watch(args) -> int:
    from . import orca_request_receipt, orca_request_watch
    try:
        selector = orca_request_receipt.read_selector(args.selector)
        binding_args = (args.master_checkout, args.contract, args.claim)
        if any(binding_args):
            if not all(binding_args):
                raise ValueError("all bound-watch inputs required")
            from . import orca_bound_watch, orca_task_binding
            contract = candidate_review.read_contract(args.contract)
            claim = orca_task_binding.read_claim(args.claim)
            authority = master_bridge.MasterCheckout(args.master_checkout)
            report = orca_bound_watch.watch(authority,contract,claim,selector,args.journal,
                                             ticks=args.ticks,interval=args.interval)
        else:
            report = orca_request_watch.watch(selector,args.journal,ticks=args.ticks,interval=args.interval)
        if args.output:
            lab_preflight.save_capture(args.output,report)
    except (OSError,ValueError,TypeError,RecursionError,RuntimeError):
        raise CliError("request watch held; preserve journal and existing workers") from None
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 2


def cmd_supervisor_campaign_review(args) -> int:
    from . import orca_campaign_watch
    try:
        rows=orca_campaign_watch.read_manifest(args.manifest)
        report=orca_campaign_watch.review(rows,args.state_dir)
        if args.output:
            lab_preflight.save_capture(args.output,report)
    except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
        raise CliError("campaign review held; preserve private journals") from None
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 2


def cmd_supervisor_campaign_watch(args) -> int:
    from . import orca_campaign_watch
    try:
        authority=master_bridge.MasterCheckout(args.master_checkout)
        rows=orca_campaign_watch.read_manifest(args.manifest)
        report=orca_campaign_watch.run(authority,rows,args.state_dir,
                                      samples=args.samples,interval=args.interval)
        if args.output:
            lab_preflight.save_capture(args.output,report)
    except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
        raise CliError("campaign watch held; preserve existing journals") from None
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 2


def cmd_supervisor_request_receipt(args) -> int:
    from . import orca_request_receipt
    try:
        selector = orca_request_receipt.read_selector(args.selector)
        report = orca_request_receipt.observe(selector)
        if args.output:
            lab_preflight.save_capture(args.output, report)
    except (OSError, ValueError, TypeError, RecursionError):
        raise CliError("request receipt rejected; no authorization") from None
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 2


def cmd_supervisor_worker_receipt(args) -> int:
    try:
        selector = orca_worker_receipt.read_selector(args.selector)
        report = orca_worker_receipt.observe(selector)
        if args.output:
            lab_preflight.save_capture(args.output, report)
    except (OSError, ValueError, TypeError, RecursionError):
        raise CliError("worker receipt input or output rejected; no authorization") from None
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 2  # Even consistent local observations never grant dispatch/release.


def cmd_supervisor_local_diagnostics(args) -> int:
    from . import local_diagnostics
    try:
        report = local_diagnostics.observe()
        if args.output:
            lab_preflight.save_capture(args.output, report)
    except (OSError, ValueError, TypeError, RuntimeError, RecursionError):
        raise CliError("local diagnostic held; no worker launched") from None
    print(json.dumps(local_diagnostics.review(report), indent=2, ensure_ascii=False))
    return 2


def cmd_supervisor_review_local(args) -> int:
    from . import local_diagnostics
    print(json.dumps(local_diagnostics.review_file(args.report), indent=2, ensure_ascii=False))
    return 2


def cmd_supervisor_review_lab(args) -> int:
    result = lab_evidence_review.review_file(args.report)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    # Review is never an authorization, including a structurally clean report.
    return 2


def cmd_supervisor_provider_probe(args) -> int:
    from . import lab_provider_probe
    try:
        report=lab_provider_probe.observe()
        if args.output:
            lab_preflight.save_capture(args.output,report)
    except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
        raise CliError("provider observation held; no provider launched") from None
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 2


def cmd_supervisor_provider_review(args) -> int:
    from . import lab_provider_review
    report=lab_provider_review.review_file(args.report)
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 2


def cmd_supervisor_lab_preflight(args) -> int:
    try:
        expected = lab_preflight.read_expected(args.expected_claim) if args.expected_claim else None
        payload = lab_preflight.run(master_checkout=args.master_checkout, expected=expected,
                                    dispatch_ids=args.dispatch, include_capture=args.include_capture,
                                    include_providers=args.include_providers)
    except (OSError, ValueError, TypeError, RecursionError, lab_preflight.PreflightError):
        raise CliError("lab preflight input or host rejected; no dispatch") from None
    if args.output:
        try:
            lab_preflight.save_capture(args.output, payload)
        except (OSError, ValueError, TypeError):
            raise CliError("capture output could not be created; existing files preserved") from None
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    # A diagnostic hold is intentional; never signal execution approval.
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="granada",
        description="Granada Engine — autonomous local coordinator (no paid services).",
    )
    parser.add_argument("--root", help="repository root (defaults to this checkout)")
    parser.add_argument("--config", help="explicit configuration file")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--version", action="version", version=f"granada-engine {__version__}")
    # The same global flags are accepted before or after the subcommand.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=argparse.SUPPRESS)
    common.add_argument("--config", default=argparse.SUPPRESS)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True)

    state_recovery = sub.add_parser("state-recovery", help="offline durable state generations; no activation")
    recovery_sub = state_recovery.add_subparsers(dest="recovery_action", required=True)
    for name in ("checkpoint", "list", "preview", "export", "restore-review", "import-review",
                 "profile-create", "profile-status", "runtime-status", "runtime-preview", "runtime-stage",
                 "runtime-source-plan", "checkpoint-series", "runtime-authority-review", "review-verify", "result-review", "compare-reference",
                 "schedule-create", "schedule-status", "schedule-tick", "schedule-review", "schedule-reconcile",
                 "schedule-windows-plan", "schedule-windows-verify",
                 "schedule-metadata-review", "schedule-metadata-recover", "schedule-metadata-export", "schedule-metadata-verify",
                 "migration-preview", "migration-stage"):
        command = recovery_sub.add_parser(name, parents=[common])
        command.set_defaults(func=cmd_state_recovery)
        if name in ("preview", "export", "restore-review"):
            command.add_argument("--generation", required=True)
        if name in ("checkpoint", "compare-reference"):
            command.add_argument("--reference-archive", required=name=="compare-reference")
            command.add_argument("--reference-sha256", required=name=="compare-reference")
        if name == "schedule-create":
            command.add_argument("--interval-minutes", type=int, default=30)
        if name in ("schedule-tick", "schedule-review", "schedule-reconcile", "schedule-windows-plan", "schedule-windows-verify",
                    "schedule-metadata-review", "schedule-metadata-recover", "schedule-metadata-export"):
            command.add_argument("--schedule-id", required=True)
        if name in ("schedule-windows-plan", "schedule-windows-verify"):
            command.add_argument("--pythonw", required=True)
            command.add_argument("--user-sid", required=True)
            command.add_argument("--destination", required=True)
        if name in ("schedule-reconcile", "schedule-metadata-recover"):
            command.add_argument("--generation", required=True)
            command.add_argument("--archive-sha256", required=True)
        if name == "schedule-metadata-recover":
            command.add_argument("--record-sha256", required=True)
        if name in ("schedule-metadata-export", "schedule-metadata-verify"):
            command.add_argument("--destination", required=True)
        if name == "schedule-metadata-verify":
            command.add_argument("--export-sha256", required=True)
        if name == "review-verify":
            selection = command.add_mutually_exclusive_group(required=True)
            selection.add_argument("--generation")
            selection.add_argument("--archive")
            command.add_argument("--archive-sha256")
            command.add_argument("--destination", required=True)
        if name == "result-review":
            selection=command.add_mutually_exclusive_group(required=True)
            selection.add_argument("--generation")
            selection.add_argument("--archive")
            command.add_argument("--archive-sha256",required=True)
            command.add_argument("--result-sha256",required=True)
            command.add_argument("--result-source",help="primary or private registered source ID")
            command.add_argument("--owned-job-review")
            command.add_argument("--owned-job-bundle")
            command.add_argument("--master-checkout")
            command.add_argument("--master-sha")
        if name == "runtime-authority-review":
            selection = command.add_mutually_exclusive_group(required=True)
            selection.add_argument("--generation")
            selection.add_argument("--archive")
            command.add_argument("--archive-sha256")
            command.add_argument("--master-checkout", required=True)
            command.add_argument("--master-sha", required=True)
            command.add_argument("--history-offset", type=int, default=0)
            command.add_argument("--history-limit", type=int, default=16)
        if name in ("export", "restore-review", "import-review", "profile-create", "migration-stage", "runtime-stage"):
            command.add_argument("--destination", required=True)
        if name == "profile-create":
            command.add_argument("--vault", required=True)
        if name in ("runtime-preview", "runtime-stage", "runtime-source-plan"):
            command.add_argument("--source", required=True)
        if name == "checkpoint-series":
            command.add_argument("--samples", type=int, default=3)
            command.add_argument("--interval", type=int, default=30)
        if name in ("migration-stage", "runtime-stage"):
            command.add_argument("--expected-digest", required=True)
        if name == "import-review":
            command.add_argument("--archive", required=True)
            command.add_argument("--archive-sha256")

    coordination = sub.add_parser("coordination-status", parents=[common],
                                  help="read safe local coordination journal summary")
    coordination.add_argument("--journal", required=True)
    coordination.add_argument("--kind", choices=["cluster", "supervisor"], default="cluster")
    coordination.set_defaults(func=cmd_coordination_status)

    authority_reconcile = sub.add_parser("authority-reconcile", parents=[common],
                                         help="prove already published master transaction; no push")
    authority_reconcile.add_argument("--master-checkout", required=True)
    authority_reconcile.set_defaults(func=cmd_authority_reconcile)

    review = sub.add_parser("cluster-review", parents=[common],
                            help="record local candidate review in existing journal")
    review.add_argument("--journal", required=True)
    review.add_argument("--checkout", required=True)
    review.add_argument("--contract", required=True)
    review.add_argument("--syntax", choices=["commonjs", "module"], default="commonjs")
    review.set_defaults(func=cmd_cluster_review)

    settle = sub.add_parser("cluster-reconcile", parents=[common],
                            help="reconcile local journal against already published handoff")
    settle.add_argument("--journal", required=True)
    settle.add_argument("--master-checkout", required=True)
    settle.set_defaults(func=cmd_cluster_reconcile)

    candidate = sub.add_parser("candidate-review", parents=[common],
                               help="review exact local candidate commit; syntax only")
    candidate.add_argument("--checkout", required=True)
    candidate.add_argument("--contract", required=True)
    candidate.add_argument("--branch", required=True)
    candidate.add_argument("--candidate-sha", required=True)
    candidate.add_argument("--syntax", choices=["commonjs", "module"], default="commonjs")
    candidate.add_argument("--output", help="create a new evidence JSON file")
    candidate.set_defaults(func=cmd_candidate_review)

    campaign = sub.add_parser("campaign-preflight", parents=[common],
                              help="review bounded packages against current master and source; no dispatch")
    campaign.add_argument("--master-checkout", required=True)
    campaign.add_argument("--manifest", required=True)
    campaign.add_argument("--output", help="create a new private evidence JSON file")
    campaign.set_defaults(func=cmd_campaign_preflight)

    package = sub.add_parser("reviewed-package", parents=[common],
                             help="reservation-free private package review; never dispatch")
    actions = package.add_subparsers(dest="package_action",required=True)
    for name in ("prepare","verify","candidate","spec","watch","result","status","published-qa"):
        action = actions.add_parser(name)
        action.add_argument("--master-checkout",required=True)
        action.add_argument("--source",required=True)
        action.add_argument("--worktree",required=True)
        action.add_argument("--envelope",required=True)
        if name=="prepare":
            action.add_argument("--contract",required=True)
            action.add_argument("--branch",required=True)
        else:
            action.add_argument("--expected-envelope-sha256",required=True)
        if name in ("candidate","result","published-qa"):
            action.add_argument("--candidate-sha",required=True)
        if name in ("published-qa","result"):
            required=name=="published-qa"
            action.add_argument("--completed-handoff",action="store_true",help="observe exact externally completed handoff, not write or settle")
            action.add_argument("--qa-run",type=int,required=required)
            action.add_argument("--qa-workflow",required=required)
            action.add_argument("--qa-workflow-blob",required=required)
            action.add_argument("--qa-job",action="append")
            action.add_argument("--qa-step",action="append")
            action.add_argument("--qa-job-step",action="append",nargs=2,metavar=("JOB","STEP"))
        if name=="status":
            action.add_argument("--result-file")
            action.add_argument("--expected-result-sha256")
        if name=="result":
            action.add_argument("--result-output")
            for option in ("process-selector","process-journal","process-reference","process-reference-sha256",
                           "owned-job-review","owned-job-review-sha256"):
                action.add_argument("--"+option)
        if name=="spec":
            action.add_argument("--spec-output",required=True)
        if name in ("watch","result","status"):
            action.add_argument("--selector",required=True)
            action.add_argument("--journal",required=True)
        if name=="watch":
            action.add_argument("--ticks",type=int,default=6)
            action.add_argument("--interval",type=int,default=30)
        action.set_defaults(func=cmd_reviewed_package)

    rehearsal = sub.add_parser("supervisor-rehearsal", parents=[common],
                               help="temporary synthetic lifecycle rehearsal; no dispatch")
    rehearsal.add_argument("--schema", type=int, choices=(1,2), default=1,
                           help="2: reservation-free package-bound lifecycle")
    rehearsal.add_argument("--campaign-tasks", type=int, choices=range(3,7),
                           help="drain a bounded synthetic multi-task campaign (schema 2 only)")
    rehearsal.set_defaults(func=cmd_supervisor_rehearsal)

    cycle_review = sub.add_parser("supervisor-cycle-review", parents=[common],
                                  help="read-only review of a durable fixture cycle journal")
    cycle_review.add_argument("--journal", required=True)
    cycle_review.set_defaults(func=cmd_supervisor_cycle_review)

    preview = sub.add_parser("supervisor-preview", parents=[common],
                             help="read-only development supervisor decision from a snapshot")
    preview.add_argument("--snapshot", required=True)
    preview.set_defaults(func=cmd_supervisor_preview)

    inspect = sub.add_parser("supervisor-inspect-orca", parents=[common],
                             help="read-only lab Orca diagnostics; no agent start")
    inspect.add_argument("--dispatch", action="append", default=[])
    inspect.set_defaults(func=cmd_supervisor_inspect_orca)

    prepare_workspace = sub.add_parser("supervisor-prepare-worktree",parents=[common],
                             help="create one reserved isolated local worktree; no worker launch")
    prepare_workspace.add_argument("--master-checkout",required=True)
    prepare_workspace.add_argument("--contract",required=True)
    prepare_workspace.add_argument("--claim",required=True)
    prepare_workspace.add_argument("--source",required=True)
    prepare_workspace.add_argument("--destination",required=True)
    prepare_workspace.set_defaults(func=cmd_supervisor_prepare_worktree)

    verify_handoff = sub.add_parser("supervisor-verify-handoff", parents=[common],
                                 help="verify existing prepared worktree and private spec; no launch")
    for option in ("master-checkout", "contract", "claim", "source", "destination", "spec"):
        verify_handoff.add_argument("--" + option, required=True)
    verify_handoff.add_argument("--output")
    verify_handoff.set_defaults(func=cmd_supervisor_verify_handoff)

    cohort = sub.add_parser("supervisor-process-cohort", parents=[common],
                            help="private Windows process evidence; no launch, stop or exit authorization")
    cohort_sub = cohort.add_subparsers(dest="cohort_action", required=True)
    cohort_prepare = cohort_sub.add_parser("prepare", parents=[common])
    cohort_prepare.add_argument("--worker-selector", required=True)
    cohort_prepare.add_argument("--pid", required=True, type=int)
    cohort_prepare.add_argument("--destination", required=True)
    cohort_prepare.set_defaults(func=cmd_supervisor_process_cohort)
    for action in ("initialize", "sample", "status", "review-recovery", "recover-primary"):
        command = cohort_sub.add_parser(action, parents=[common])
        command.add_argument("--journal", required=True)
        if action in ("initialize", "sample", "review-recovery", "recover-primary"):
            command.add_argument("--selector", required=True)
        if action=="recover-primary":
            command.add_argument("--expected-digest",required=True)
            command.add_argument("--reference-bundle")
            command.add_argument("--reference-sha256")
        command.add_argument("--output")
        command.set_defaults(func=cmd_supervisor_process_cohort)

    missing=cohort_sub.add_parser("recover-missing-copy",parents=[common])
    missing.add_argument("--journal",required=True)
    missing.add_argument("--selector",required=True)
    missing.add_argument("--component",choices=("origin","witness"),required=True)
    missing.add_argument("--expected-digest",required=True)
    missing.add_argument("--reference-bundle",required=True)
    missing.add_argument("--reference-sha256",required=True)
    missing.set_defaults(func=cmd_supervisor_process_cohort)
    for action in ("export-review","verify-review","compare-review"):
        command=cohort_sub.add_parser(action,parents=[common])
        if action!="verify-review":
            command.add_argument("--journal",required=True)
        if action=="export-review":
            command.add_argument("--destination",required=True)
        else:
            command.add_argument("--bundle",required=True)
            command.add_argument("--bundle-sha256",required=True)
        command.set_defaults(func=cmd_supervisor_process_cohort)

    owned_review=cohort_sub.add_parser("verify-owned-job-review",parents=[common],
                                      help="read-only historical job/cohort verification; never authorizes exit")
    for option in ("review","review-sha256","bundle","bundle-sha256"):
        owned_review.add_argument("--"+option,required=True)
    owned_review.set_defaults(func=cmd_supervisor_process_cohort)

    post_exit = sub.add_parser("supervisor-post-exit-review",parents=[common],
                               help="correlate existing native exit checkpoint, candidate and handoff")
    for option in ("master-checkout","contract","claim","selector","journal",
                   "source","destination","candidate-sha"):
        post_exit.add_argument("--"+option,required=True)
    post_exit.add_argument("--published",action="store_true",
                           help="verify an already published completed handoff instead of active claim")
    post_exit.add_argument("--process-selector",help="optional exact private operator-selected process identity")
    post_exit.add_argument("--process-journal",help="paired process-cohort.json evidence")
    post_exit.add_argument("--process-reference")
    post_exit.add_argument("--process-reference-sha256")
    post_exit.add_argument("--output")
    post_exit.set_defaults(func=cmd_supervisor_post_exit_review)

    prepare_spec = sub.add_parser("supervisor-prepare-spec",parents=[common],
                             help="create private exact reviewed native task spec; no launch")
    prepare_spec.add_argument("--master-checkout",required=True)
    prepare_spec.add_argument("--contract",required=True)
    prepare_spec.add_argument("--claim",required=True)
    prepare_spec.add_argument("--output",required=True)
    prepare_spec.set_defaults(func=cmd_supervisor_prepare_spec)

    bound_request = sub.add_parser("supervisor-bound-request",parents=[common],
                             help="compare native task to reviewed package and master claim")
    bound_request.add_argument("--master-checkout",required=True)
    bound_request.add_argument("--contract",required=True)
    bound_request.add_argument("--claim",required=True)
    bound_request.add_argument("--selector",required=True)
    bound_request.add_argument("--output")
    bound_request.set_defaults(func=cmd_supervisor_bound_request)

    request_watch = sub.add_parser("supervisor-request-watch", parents=[common],
                             help="bounded read-only lab request watch; no dispatch")
    request_watch.add_argument("--selector",required=True)
    request_watch.add_argument("--journal",required=True,help="dedicated private watch journal")
    request_watch.add_argument("--ticks",type=int,default=6)
    request_watch.add_argument("--interval",type=int,default=30)
    request_watch.add_argument("--output",help="create a new sanitized summary")
    for option in ("master-checkout", "contract", "claim"):
        request_watch.add_argument("--" + option)
    request_watch.set_defaults(func=cmd_supervisor_request_watch)

    campaign_review = sub.add_parser("supervisor-campaign-review", parents=[common],
                                     help="offline review of existing private campaign journals")
    campaign_review.add_argument("--manifest",required=True)
    campaign_review.add_argument("--state-dir",required=True)
    campaign_review.add_argument("--output")
    campaign_review.set_defaults(func=cmd_supervisor_campaign_review)

    campaign_watch = sub.add_parser("supervisor-campaign-watch", parents=[common],
                                    help="round-robin observe existing reviewed native requests")
    for option in ("master-checkout","manifest","state-dir"):
        campaign_watch.add_argument("--"+option,required=True)
    campaign_watch.add_argument("--samples",type=int,default=12)
    campaign_watch.add_argument("--interval",type=int,default=30)
    campaign_watch.add_argument("--output")
    campaign_watch.set_defaults(func=cmd_supervisor_campaign_watch)

    request_receipt = sub.add_parser("supervisor-request-receipt", parents=[common],
                             help="correlate durable Orca request and worker; no retry")
    request_receipt.add_argument("--selector", required=True)
    request_receipt.add_argument("--output", help="create a new sanitized report")
    request_receipt.set_defaults(func=cmd_supervisor_request_receipt)

    receipt = sub.add_parser("supervisor-worker-receipt", parents=[common],
                             help="direct local read-only worker receipt; no release")
    receipt.add_argument("--selector", required=True, help="private reviewed JSON selector")
    receipt.add_argument("--output", help="create a new sanitized report; never overwrite")
    receipt.set_defaults(func=cmd_supervisor_worker_receipt)

    provider_probe = sub.add_parser("supervisor-provider-probe",parents=[common],
                                    help="read-only local provider inventory on lab")
    provider_probe.add_argument("--output")
    provider_probe.set_defaults(func=cmd_supervisor_provider_probe)
    provider_review = sub.add_parser("supervisor-provider-review",parents=[common],
                                     help="independently review a saved provider observation")
    provider_review.add_argument("report")
    provider_review.set_defaults(func=cmd_supervisor_provider_review)

    preflight = sub.add_parser("supervisor-lab-preflight", parents=[common],
                              help="lab-only Orca/master evidence; no dispatch")
    preflight.add_argument("--master-checkout", help="explicit dedicated master clone")
    preflight.add_argument("--expected-claim", help="optional local reviewed claim JSON")
    preflight.add_argument("--dispatch", action="append", default=[])
    preflight.add_argument("--include-capture", action="store_true")
    preflight.add_argument("--output", help="create a new UTF-8 JSON report; never overwrite")
    preflight.add_argument("--include-providers",action="store_true",help="include read-only provider evidence (requires --include-capture)")
    preflight.set_defaults(func=cmd_supervisor_lab_preflight)

    local_diagnostic = sub.add_parser("supervisor-local-diagnostics", parents=[common],
                                      help="read-only local Orca and provider evidence; no lab admission")
    local_diagnostic.add_argument("--output", help="create a new sanitized JSON report")
    local_diagnostic.set_defaults(func=cmd_supervisor_local_diagnostics)

    review_local = sub.add_parser("supervisor-review-local", parents=[common],
                                  help="offline structural review; never lab evidence")
    review_local.add_argument("report")
    review_local.set_defaults(func=cmd_supervisor_review_local)

    review_lab = sub.add_parser("supervisor-review-lab", parents=[common],
                                help="offline review of a saved lab preflight; no dispatch")
    review_lab.add_argument("report", help="saved UTF-8 preflight JSON with included capture")
    review_lab.set_defaults(func=cmd_supervisor_review_lab)

    start = sub.add_parser("start", parents=[common], help="recover sessions and run the coordination loop")
    start.add_argument("--recovery-once", action="store_true", help="single native incident recovery candidate")
    start.add_argument("--detach", action="store_true", help="run in the background")
    start.add_argument("--foreground", action="store_true", help=argparse.SUPPRESS)
    start.add_argument("--max-ticks", type=int, default=None, help="stop after N loop ticks")
    start.add_argument(
        "--exit-when-idle",
        action="store_true",
        help="stop once no pending work and no running session remain",
    )
    start.set_defaults(func=cmd_start)

    status = sub.add_parser("status", parents=[common], help="show mode, queue, slots, RAM and sessions")
    status.set_defaults(func=cmd_status)

    pause = sub.add_parser("pause", parents=[common], help="stop launching work and suspend running sessions")
    pause.set_defaults(func=cmd_pause)

    resume = sub.add_parser("resume", parents=[common], help="continue the queue after a pause or a crash")
    resume.add_argument(
        "--no-launch",
        action="store_true",
        help="only flip the mode; never start a new engine process",
    )
    resume.set_defaults(func=cmd_resume)

    stop = sub.add_parser("stop", parents=[common], help="finish, release reservations and exit")
    stop.add_argument("--wait", type=float, default=20.0, help="seconds to wait for the engine")
    stop.set_defaults(func=cmd_stop)

    probe = sub.add_parser("probe", parents=[common], help="real availability probe of every configured model")
    probe.add_argument("--provider")
    probe.add_argument("--model")
    probe.set_defaults(func=cmd_probe)

    enqueue = sub.add_parser("enqueue", parents=[common], help="add work to the persistent queue")
    enqueue.add_argument("--id")
    enqueue.add_argument("--repository")
    enqueue.add_argument("--title")
    enqueue.add_argument("--brief")
    enqueue.add_argument("--brief-file")
    enqueue.add_argument("--source")
    enqueue.add_argument("--branch")
    enqueue.add_argument("--context", action="append", default=[])
    enqueue.add_argument("--priority", default="P1", choices=["P0", "P1", "P2", "P3"])
    enqueue.add_argument("--tracked-task", help="task id in reports/action-queue.json")
    enqueue.add_argument("--native-target", help="opt-in native work on one supported repository-relative source file")
    enqueue.add_argument("--native-edit", action="store_true", help="allow edit of an existing clean tracked target")
    enqueue.add_argument("--native-extra-target", action="append", default=[], help="additional existing file for coordinated edit (maximum two)")
    enqueue.add_argument("--verify", help="verification command run in the worktree")
    enqueue.add_argument("--max-attempts", type=int, default=3)
    enqueue.add_argument("--depends-on", action="append", default=[],
                         help="queue item id that must finish first (repeatable)")
    enqueue.add_argument("--from-action-queue", type=int, metavar="N")
    enqueue.add_argument("--repository-filter")
    enqueue.add_argument("--branch-prefix", default="granada")
    enqueue.add_argument("--dry-run", action="store_true")
    enqueue.set_defaults(func=cmd_enqueue)

    listing = sub.add_parser("queue", parents=[common], help="list queued work")
    listing.add_argument("--state")
    listing.set_defaults(func=cmd_queue)

    report = sub.add_parser("report", parents=[common], help="print (or publish) the progress ledger")
    report.add_argument("--limit", type=int, default=25)
    report.add_argument("--post", action="store_true", help="publish to the tracking issue")
    report.set_defaults(func=cmd_report)

    ledger = sub.add_parser(
        "ledger", parents=[common],
        help="persistent multi-repository tasks, dependencies and worker leases")
    ledger_sub = ledger.add_subparsers(dest="ledger_action", required=True)

    add = ledger_sub.add_parser("add", parents=[common], help="add a task")
    add.add_argument("--id", required=True)
    add.add_argument("--title", required=True)
    add.add_argument("--repository", required=True)
    add.add_argument("--priority", default="P1", choices=["P0", "P1", "P2", "P3"])
    add.add_argument("--brief")
    add.add_argument("--source")
    add.add_argument("--branch")
    add.add_argument("--depends-on", action="append", default=[])
    add.add_argument("--max-attempts", type=int, default=3)
    add.add_argument("--allow-duplicate", action="store_true")
    add.set_defaults(func=cmd_ledger)

    listing = ledger_sub.add_parser("list", parents=[common], help="list tasks")
    listing.add_argument("--state")
    listing.add_argument("--repository")
    listing.set_defaults(func=cmd_ledger)

    ready = ledger_sub.add_parser("ready", parents=[common], help="list dependency-ready tasks")
    ready.add_argument("--repository")
    ready.add_argument("--limit", type=int, default=50)
    ready.set_defaults(func=cmd_ledger)

    show = ledger_sub.add_parser("show", parents=[common], help="show one task")
    show.add_argument("--id", required=True)
    show.set_defaults(func=cmd_ledger)

    summary = ledger_sub.add_parser("summary", parents=[common], help="coordination summary")
    summary.set_defaults(func=cmd_ledger)

    register = ledger_sub.add_parser("worker-register", parents=[common], help="register an execution worker")
    register.add_argument("--worker", required=True)
    register.add_argument("--host", required=True)
    register.add_argument("--node")
    register.add_argument("--role", action="append", default=[])
    register.add_argument("--capacity", type=int, default=1)
    register.set_defaults(func=cmd_ledger)

    heartbeat = ledger_sub.add_parser("worker-heartbeat", parents=[common], help="refresh a worker heartbeat")
    heartbeat.add_argument("--worker", required=True)
    heartbeat.set_defaults(func=cmd_ledger)

    lease = ledger_sub.add_parser("lease", parents=[common], help="lease a ready task to a worker")
    lease.add_argument("--id", required=True)
    lease.add_argument("--worker", required=True)
    lease.add_argument("--ttl", type=int, default=ledger_module.DEFAULT_LEASE_SECONDS)
    lease.set_defaults(func=cmd_ledger)

    renew = ledger_sub.add_parser("renew", parents=[common], help="renew a worker lease")
    renew.add_argument("--id", required=True)
    renew.add_argument("--worker", required=True)
    renew.add_argument("--lease-token", required=True)
    renew.add_argument("--ttl", type=int, default=ledger_module.DEFAULT_LEASE_SECONDS)
    renew.set_defaults(func=cmd_ledger)

    release = ledger_sub.add_parser("release", parents=[common], help="release a worker lease")
    release.add_argument("--id", required=True)
    release.add_argument("--worker", required=True)
    release.add_argument("--lease-token", required=True)
    release.add_argument("--reason", default="released by operator")
    release.set_defaults(func=cmd_ledger)

    for name, help_text in (("finish", "finish a task with an explicit state"),
                            ("complete", "mark a task done"),
                            ("fail", "mark a task failed"),
                            ("cancel", "cancel a task"),
                            ("block", "block a task")):
        finish = ledger_sub.add_parser(name, parents=[common], help=help_text)
        finish.add_argument("--id", required=True)
        finish.add_argument("--worker")
        finish.add_argument("--lease-token")
        finish.add_argument("--outcome")
        finish.add_argument("--note")
        if name == "finish":
            finish.add_argument("--state", required=True,
                                choices=["done", "failed", "cancelled", "blocked"])
        finish.set_defaults(func=cmd_ledger)

    reap = ledger_sub.add_parser("reap", parents=[common], help="quarantine expired leases; no automatic takeover")
    reap.set_defaults(func=cmd_ledger)

    promote = ledger_sub.add_parser("promote", parents=[common], help="mirror ready tasks to the engine queue")
    promote.add_argument("--limit", type=int, default=10)
    promote.set_defaults(func=cmd_ledger)

    sync = ledger_sub.add_parser("sync", parents=[common], help="sync terminal queue outcomes into the ledger")
    sync.set_defaults(func=cmd_ledger)

    recover = ledger_sub.add_parser("recover-promotion", parents=[common], help="reconcile an interrupted local promotion without dispatch")
    recover.set_defaults(func=cmd_ledger)
    inspect = ledger_sub.add_parser("promotion-status", parents=[common], help="inspect promotion recovery without changing journal")
    inspect.set_defaults(func=cmd_ledger)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # Production cutover requires a separately reviewed final release.
    # No CLI flag, environment override or recovery campaign bypasses this hold.
    if args.command in ("start", "resume", "probe", "enqueue", "pause", "stop") or (
            args.command == "report" and args.post):
        print("GRANADA DEVELOPMENT HOLD: use GitHub/Orca to develop the application. "
              "Production execution is disabled until final acceptance.", file=sys.stderr)
        return 1
    try:
        return int(args.func(args))
    except (CliError, config_module.ConfigError, queue_module.QueueError,
            ledger_module.LedgerError, supervisor.SupervisorError,
            master_bridge.BridgeError, DispatchError, LockHeldError) as error:
        print(f"granada: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
