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
from . import progress
from . import providers as providers_module
from . import queue as queue_module
from . import resources
from . import sessions as sessions_module
from .dispatch import DispatchError, Reservation
from .store import LockHeldError, load_json, wait_for_exit
from .util import iso, pid_alive

LAUNCHABLE_MODES = ("running", "paused")


class CliError(RuntimeError):
    """Operator-facing failure with a clear reason."""


def _load(args) -> tuple[Path, dict]:
    root = Path(args.root).resolve() if args.root else config_module.ROOT
    config = config_module.load(root, Path(args.config) if args.config else None)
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


# -- parser ------------------------------------------------------------------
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

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # Only the narrowly validated, foreground recovery path is available.
    # Operator approved isolated recovery after quiet Git/worktree/Node and
    # remote-worker diagnostics. Normal unrestricted launches remain held.
    if args.command == "start" and args.recovery_once:
        from .recovery import run_once
        try:
            return run_once(args)
        except (ValueError, OSError, RuntimeError, config_module.ConfigError) as error:
            print(f"Granada recovery refused: {error}", file=sys.stderr)
            return 1
    if args.command in ("start", "resume", "probe", "enqueue", "stop", "pause"):
        print("GRANADA INCIDENT HOLD: use the controlled recovery launcher only.", file=sys.stderr)
        return 1
    try:
        return int(args.func(args))
    except (CliError, config_module.ConfigError, queue_module.QueueError, DispatchError) as error:
        print(f"granada: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
