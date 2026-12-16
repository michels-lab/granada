#!/usr/bin/env python3
"""Loopback-only Granada dashboard.

Journal reads stay read-only. The only mutation is a validated, non-destructive
pause/resume request written to the engine control inbox; the dashboard never
starts, stops, repairs or publishes anything itself.
"""
from __future__ import annotations

import argparse
import json
import secrets
import socket
import subprocess
from granada_engine import quiet_process
import os
import urllib.request
import time
from contextlib import contextmanager
from itertools import islice
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from granada_engine import control as control_module
from granada_engine import ledger as ledger_module
from granada_engine import resources, coordination_status, strict_json, sessions as sessions_module
from granada_engine import config as config_module, recovery_profile
from granada_engine.util import pid_alive, redact

MAX_JSON = 4 * 1024 * 1024
MAX_SESSIONS = 500
MIN_REFRESH_SECONDS = 2.0
RECOVERY_REFRESH_SECONDS = 15.0
STATES = ("pending", "running", "done", "blocked", "failed", "cancelled")
HTML = Path(__file__).with_name("granada_dashboard.html")


def safe_inside(path, root):
    path = Path(path).resolve()
    if not path.is_relative_to(Path(root).resolve()):
        raise ValueError("path outside Orca root")
    return path


def read_json(path, default=None, *, strict=False):
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_JSON + 1)
    except FileNotFoundError:
        return default
    if len(data) > MAX_JSON:
        raise ValueError("dashboard input too large")
    return strict_json.loads(data) if strict else json.loads(data)


def clean(value, limit=400):
    if value is None:
        return None
    if isinstance(value, (int, float, bool)):
        return value
    return redact(str(value), limit)


def select_fields(doc, fields):
    return {key: clean(doc.get(key)) for key in fields}


def discover(orca):
    """Only known config locations. No recursive scans or arbitrary request paths."""
    root = Path(orca).resolve()
    candidates = [
        ("Motor principal", root / "Michel-Software-Standards" / ".michelslab" / "granada-engine" / "config.json", None),
    ]
    main = root / "Michel-Software-Standards" / ".michelslab" / "granada-engine"
    if (main / "state.json").is_file():
        candidates[0] = ("Motor principal", main / "config.json", main)
    standalone = root / "granada" / ".michelslab" / "granada-engine"
    if (standalone / "state.json").is_file() or (standalone / "config.json").is_file():
        candidates.append(("Granada independiente", standalone / "config.json", standalone))
    candidates += [(p.stem.removesuffix("-config"), p, None)
                   for p in root.glob("pilot-*/*-config.json")]
    candidates += [(p.parent.name, p, None)
                   for folder in ("real-candidates", "granada-self")
                   for p in (root / folder).glob("*/config.json")]
    result = {}
    for label, config, fallback in candidates:
        try:
            config = safe_inside(config, root)
            raw = read_json(config)
            if raw is None and fallback is None:
                continue
            if raw is not None and not isinstance(raw, dict):
                continue
            raw = raw or {}
            state = raw.get("state_dir")
            if state:
                state = Path(state)
                if not state.is_absolute():
                    if label not in ("Motor principal", "Granada independiente"):
                        continue
                    state = root / ("granada" if label == "Granada independiente" else "Michel-Software-Standards") / state
            elif fallback:
                state = fallback
            elif label == "Motor principal":
                state = main
            else:
                continue
            state = safe_inside(state, root)
            if raw.get("managed_recovery") or not state.is_dir():
                continue
            # Never admit a quarantined restore or managed profile to the
            # legacy campaign selector/control endpoint.
            config_module.state_dir(root, {"state_dir": str(state)})
            key = str(state.relative_to(root)).replace("\\", "/")
            result[key] = (label, state, raw)
        except (OSError, ValueError, TypeError):
            continue
    return result


def recent_events(state, root, limit=60):
    path = safe_inside(state / "progress.jsonl", root)
    try:
        with path.open("rb") as handle:
            handle.seek(0, 2)
            length = handle.tell()
            start = max(0, length - 256 * 1024)
            handle.seek(start)
            data = handle.read(256 * 1024)
    except FileNotFoundError:
        return []
    lines = data.splitlines()
    if start and lines:
        lines = lines[1:]
    result = []
    for line in lines[-limit:]:
        try:
            event = json.loads(line)
            if isinstance(event, dict):
                result.append(select_fields(event, ("at", "event", "task", "provider", "model",
                                                    "outcome", "seconds", "detail", "attempt")))
        except (ValueError, UnicodeError):
            continue
    return result


def ledger_summary(state, root):
    try:
        source = state / "ledger.json"
        intent = state / "promotion-intent.json"
        if intent.exists() or intent.is_symlink():
            return None
        if source.is_symlink():
            return None
        doc = read_json(safe_inside(source, root), strict=True)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(doc, dict):
        return None
    try:
        summary = ledger_module.summary(ledger_module.validate(doc))
    except (KeyError, TypeError, ValueError):
        return None
    counts = summary.get("counts") or {}
    return {
        "counts": {key: int(counts.get(key, 0)) for key in ledger_module.STATES},
        "total": summary.get("total", 0),
        "ready": summary.get("ready", 0),
        "waiting": summary.get("waiting", 0),
        "repositories": summary.get("repositories", []),
        "workers": summary.get("workers", 0),
        "active_workers": summary.get("active_workers", 0),
        "active_leases": summary.get("active_leases", 0),
        "quarantined_leases": summary.get("quarantined_leases", 0),
    }


def coordination(state, root):
    marker=state / "promotion-intent.json"
    # Presence only: dashboard never opens or exposes the private intent.
    promotion_pending=marker.exists() or marker.is_symlink()
    from granada_engine import store, runtime_journals, lab_provider_probe, lab_evidence_review
    def read(name, project, limit):
        path=state/name
        try:
            resolved=safe_inside(path,root)
            # Do not resolve away an alias before the retained-descriptor
            # reader validates the original directory entry.
            retained=store.retain_state(path,limit)
            raw=retained[0]
            result=project(None if raw is None else strict_json.loads(raw))
            if safe_inside(path,root)!=resolved:
                return project({})
            store.verify_retained_state(path,limit,retained)
            return result
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return project({})
    return {"promotion":{"state":"recovery_required" if promotion_pending else "no_intent_observed",
                         "dispatch_allowed":False,"historical_only":True},
            "cluster": read(runtime_journals.CLUSTER, coordination_status.cluster,
                            runtime_journals.byte_limit(runtime_journals.CLUSTER)),
            "supervisor": read(runtime_journals.SUPERVISOR, coordination_status.supervisor,
                               runtime_journals.byte_limit(runtime_journals.SUPERVISOR)),
            "request_watch": read(runtime_journals.WATCH, coordination_status.request_watch,
                                  runtime_journals.byte_limit(runtime_journals.WATCH)),
            "request_campaign": coordination_status.request_campaign_snapshot(safe_inside(state,root)),
            "provider_observation": read("provider-observation.json", coordination_status.provider_observation,
                                         lab_provider_probe.MAX_BYTES),
            "lab_bundle": read("lab-preflight.json", coordination_status.lab_bundle,
                               lab_evidence_review.MAX_BYTES),
            "production_hold": True, "dispatch_allowed": False}


def control_status(state, root):
    try:
        return control_module.status(state, {"state_dir": str(state)})
    except (OSError, ValueError, TypeError):
        return {"pending": 0, "recent": [], "actions": list(control_module.ACTIONS)}


def recovery_hints(state, root, status, tasks, sessions):
    """Read-only operator guidance; never repairs or restarts automatically."""
    hints = []
    recorded = status.get("recorded_mode")
    if recorded in ("running", "paused") and not status.get("alive"):
        hints.append({
            "kind": "engine_interrupted",
            "id": recorded,
            "detail": "El estado dice running/paused pero el proceso no está vivo.",
            "action": "Revisa la sesión y usa el CLI para recuperar; el dashboard no relanza.",
        })
    for session in sessions:
        if session.get("capacity_reserved") is True and session.get("state") != "running":
            hints.append({
                "kind":"capacity_held",
                "id":session.get("id"),
                "detail":"Reserva conservada; no equivale a un proceso activo.",
                "action":"Revisión independiente de identidad, salida y autoridad; no liberar ni repetir automáticamente.",
            })
        if session.get("state") == "running" and not session.get("alive"):
            hints.append({
                "kind": "orphan_session",
                "id": session.get("id"),
                "detail": f"Sesión {session.get('task_id')} sin proceso verificable.",
                "action": "Confirma identidad y worktree antes de reanudar.",
            })
    for row in tasks:
        if row.get("recorded_state") == "running" and row.get("state") in ("interrupted", "unconfirmed"):
            hints.append({
                "kind": "unconfirmed_task",
                "id": row.get("id"),
                "detail": row.get("last_reason") or "Trabajo en ejecución sin evidencia de proceso vivo.",
                "action": "Verifica el worktree y el journal antes de reintentar.",
            })
    lock = state / "engine.lock"
    if lock.is_file():
        try:
            owner = read_json(safe_inside(lock, root), {}) or {}
        except (OSError, ValueError, TypeError):
            owner = {}
        pid = owner.get("pid") if isinstance(owner, dict) else None
        if not (isinstance(pid, int) and pid_alive(pid)):
            hints.append({
                "kind": "stale_engine_lock",
                "id": str(pid),
                "detail": "Lock del motor sin proceso propietario vivo.",
                "action": "El siguiente arranque verificado puede reclamarlo; no borres a mano.",
            })
    return hints[:20]


def snapshot(orca, key=None):
    root = Path(orca).resolve()
    found = discover(root)
    campaigns = [{"id": key, "name": label, "updated": datetime.fromtimestamp(
        state.stat().st_mtime, timezone.utc).isoformat()}
        for key, (label, state, raw) in found.items()]
    campaigns.sort(key=lambda row: row["updated"], reverse=True)
    if key is None and campaigns:
        key = campaigns[0]["id"]
    mem = resources.memory()
    result = {"campaigns": campaigns, "selected": key, "host": socket.gethostname(),
              "ram": {"total_mb": mem.total_mb, "available_mb": mem.available_mb},
              "at": datetime.now(timezone.utc).isoformat()}
    if key is None:
        return result
    if key not in found:
        raise ValueError("unknown campaign")
    label, state, raw = found[key]
    engine = read_json(safe_inside(state / "state.json", root), {}) or {}
    queue = read_json(safe_inside(state / "queue.json", root), {"items": []})
    if not isinstance(engine, dict) or not isinstance(queue, dict) or not isinstance(queue.get("items"), list):
        raise ValueError("invalid engine journal")
    queue_rows = []
    counts = dict.fromkeys(STATES, 0)
    for item in queue["items"]:
        if not isinstance(item, dict):
            continue
        status = item.get("state")
        if status in counts:
            counts[status] += 1
        row = select_fields(item, ("id", "title", "repository", "priority", "state", "attempts",
                                   "max_attempts", "provider", "model", "last_reason", "updated_at", "session_id"))
        targets = ([item["native_target"]] if item.get("native_target") else []) + (item.get("native_extra_targets") or [])
        row["targets"] = [clean(target, 220) for target in targets[:3]]
        queue_rows.append(row)
    session_rows = []
    session_path = state / "sessions"
    # Keep the original pathname for alias checks; resolving is only a
    # containment test. Use the engine's bounded, byte-stable inventory.
    try:
        safe_inside(session_path, root)
        docs = sessions_module.inspect_directory(session_path, limit=MAX_SESSIONS)
        complete = True
    except (OSError, ValueError, TypeError, RecursionError):
        docs, complete = [], False
    for doc in docs:
        row = select_fields(doc, ("id", "task_id", "repository", "provider", "model", "local",
                                  "ram_mb", "dispatch_mode", "state", "started_at", "ended_at",
                                  "outcome", "detail", "exit_code", "pid", "recovery_pending"))
        pid = doc.get("pid")
        row["alive"] = type(pid) is int and pid_alive(pid) if doc["state"]=="running" else False
        row["capacity_hold"] = sessions_module.has_capacity_hold(doc)
        row["capacity_reserved"] = sessions_module.capacity_reserved(doc)
        row["owned_child_exit_recorded"] = doc.get("child_exit") is not None
        row["descendants_confirmed"] = False
        session_rows.append(row)
    session_rows.sort(key=lambda row: row.get("started_at") or "", reverse=True)
    active = [s for s in session_rows if s["state"] == "running"]
    held = [s for s in session_rows if s["capacity_reserved"] and s["state"]!="running"]
    history = [s for s in session_rows if s["state"] != "running"][:30]
    reserved = [s for s in session_rows if s["capacity_reserved"]]
    fields_complete = complete and all(type(s["local"]) is bool and type(s["ram_mb"]) is int
                                       and s["ram_mb"]>=0 for s in reserved)
    capacity = {"inventory_complete":complete, "resource_fields_complete":fields_complete,
                "observed_rows":len(session_rows),
                "journal_reservations":len(reserved) if complete else None,
                "held_reservations":len(held) if complete else None,
                "local_reservations":sum(s["local"] for s in reserved) if fields_complete else None,
                "declared_mb":sum(s["ram_mb"] for s in reserved) if fields_complete else None,
                "host_idle_verified":False,"dispatch_allowed":False}
    status = select_fields(engine, ("mode", "pid", "started_at", "updated_at", "last_reason"))
    status["mode"] = status["mode"] or "not_started"
    pid = engine.get("pid")
    status["alive"] = isinstance(pid, int) and pid_alive(pid)
    status["recorded_mode"] = status["mode"]
    if status["mode"] in ("running", "paused") and not status["alive"]:
        status["mode"] = "interrupted"
    # A journal is not proof of current execution. Never change the underlying
    # queue or automatically recover/kill a worker from the dashboard.
    recorded_counts = counts.copy()
    counts = dict.fromkeys((*STATES, "interrupted", "unconfirmed"), 0)
    by_session = {session["id"]: session for session in session_rows}
    for row in queue_rows:
        row["recorded_state"] = row["state"]
        if row["state"] == "running":
            session = by_session.get(row.get("session_id"))
            if session and session["task_id"] != row["id"]:
                session = None
            if session and session["state"] == "running" and session["alive"] and status["alive"] and status["recorded_mode"] == "running":
                pass
            elif not status["alive"] or (session and session["state"] == "running" and not session["alive"]):
                row["state"] = "interrupted"
            else:
                row["state"] = "unconfirmed"
        if row["state"] in counts:
            counts[row["state"]] += 1
    for session in active:
        session["observed_state"] = ("interrupted" if not session["alive"] else
                                     "unconfirmed" if not status["alive"] or status["recorded_mode"] != "running" else "running")
    status["counters"] = select_fields(engine.get("counters") or {}, ("dispatched", "completed", "rotations", "recovered"))
    control = control_status(state, root)
    result.update(engine=status, counts=counts, recorded_counts=recorded_counts, tasks=queue_rows, active=active,
                  history=history, capacity=capacity, capacity_holds=held, events=recent_events(state, root),
                  max_developers=(raw.get("engine") or {}).get("max_developers"),
                  publication=(raw.get("github") or {}).get("publish", "off"),
                  control={"pending": control.get("pending", 0),
                           "actions": control.get("actions", list(control_module.ACTIONS)),
                           "recent": control.get("recent", [])},
                  recovery=([{"kind": "session_inventory_review", "id": "sessions",
                              "detail": "Inventario incompleto, cambiado o inválido.",
                              "action": "Conservar registros y verificar; capacidad desconocida."}]
                            if not complete else []) + recovery_hints(state, root, status, queue_rows, session_rows),
                  ledger=ledger_summary(state, root), coordination=coordination(state, root))
    return result


def task_changes(orca, key, task_id):
    """Inspect only the recorded, completed native task's own worktree."""
    root = Path(orca).resolve()
    found = discover(root)
    if key not in found:
        raise ValueError("unknown campaign")
    _, state, raw = found[key]
    queue = read_json(safe_inside(state / "queue.json", root), {"items": []})
    item = next((i for i in queue["items"] if i.get("id") == task_id), None)
    if not item or item.get("state") not in ("done", "blocked", "failed"):
        raise ValueError("task must be terminal or blocked for inspection")
    if not item.get("native_target"):
        raise ValueError("inspection requires an explicitly bounded native task")
    from granada_native_worker import validate_targets, safe_path
    targets = validate_targets([item["native_target"], *(item.get("native_extra_targets") or [])])
    journals = []
    for path in safe_inside(state / "sessions", root).glob("*.json"):
        try:
            session = read_json(safe_inside(path, root))
            if isinstance(session, dict) and session.get("task_id") == task_id and session.get("repository") == item.get("repository"):
                journals.append(session)
        except (OSError, ValueError):
            continue
    if not journals:
        raise ValueError("task has no session journal")
    session = max(journals, key=lambda s: s.get("started_at") or "")
    if session.get("state") == "running":
        raise ValueError("worker journal still active")
    worktree = safe_inside(session["worktree"], root)
    jobs = Path(raw.get("worktree_root") or "")
    if not jobs.is_absolute():
        if key.startswith("Michel-Software-Standards/"):
            jobs = root / "Michel-Software-Standards" / jobs
        elif key.startswith("granada/"):
            jobs = root / "granada" / jobs
        else:
            raise ValueError("worktree root unavailable")
    jobs = safe_inside(jobs, root)
    if worktree == jobs or not worktree.is_relative_to(jobs):
        raise ValueError("worktree outside configured jobs directory")
    base = session.get("base_sha")
    import re
    if not isinstance(base, str) or not re.fullmatch(r"[0-9a-f]{40,64}", base):
        raise ValueError("session base missing")
    def run(*args):
        env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_EXTERNAL_DIFF", "GIT_CONFIG_COUNT"):
            env.pop(name, None)
        result = quiet_process.run(["git", "-C", str(worktree), "-c", "core.fsmonitor=false", *args],
                                capture_output=True, timeout=8, env=env)
        if result.returncode:
            raise ValueError("Git inspection failed")
        if len(result.stdout) > 512 * 1024:
            raise ValueError("Git output exceeds inspection limit")
        return result.stdout.decode("utf-8", errors="replace")
    if Path(run("rev-parse", "--show-toplevel").strip()).resolve() != worktree:
        raise ValueError("not the recorded repository root")
    if run("rev-parse", "HEAD").strip() != base:
        raise ValueError("worktree HEAD differs from recorded base")
    status = run("status", "--porcelain=v1", "--untracked-files=all", "--no-renames")
    for name in targets:
        safe_path(worktree, name)
    patch = run("diff", "--no-ext-diff", "--no-textconv", "--no-color", base, "--", *targets)
    created = []
    for name in targets:
        if "?? " + name in status.splitlines():
            path = safe_path(worktree, name)
            if path.is_file() and path.stat().st_size <= 6000 and path.stat().st_nlink == 1:
                created.append({"path": name, "source": clean(path.read_text(encoding="utf-8"), 6500)})
    return {"task": task_id, "base": base, "status": clean(status, 12000),
            "patch": clean(patch, 40000), "created": created,
            "at": datetime.now(timezone.utc).isoformat()}


def lab_status():
    """Fixed, operator-owned tailnet endpoint; read-only Ollama model inventory."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def get(path):
        with opener.open("http://100.69.41.77:11434/api/" + path, timeout=2) as response:
            data = response.read(512 * 1024 + 1)
        if len(data) > 512 * 1024:
            raise ValueError("telemetry too large")
        return json.loads(data)
    try:
        version = get("version").get("version")
        models = get("ps").get("models", [])
        return {"reachable": True, "version": clean(version), "models": [
            select_fields(model, ("name", "model", "size", "size_vram", "expires_at", "context_length"))
            for model in models[:20] if isinstance(model, dict)]}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"reachable": False, "models": []}


@contextmanager
def dashboard_lock(root):
    """OS-held lock, released automatically on process death; never kill a PID."""
    path = root / ".granada-dashboard.lock"
    with path.open("a+b") as handle:
        handle.seek(0, 2)
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("Granada Dashboard already running or lock unavailable") from error
        yield


class BoundedHTTPServer(HTTPServer):
    """One request at a time; no unbounded per-request threads."""
    request_queue_size = 4

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(3)
        return connection, address


def recovery_projection(config_path):
    """Explicit startup-only config; no HTTP-selected paths, raw data or mutation."""
    empty = {"status": "not_configured", "verified_generations": 0,
             "redundancy_ready": False, "checkpoint_current": False,
             "dispatch_allowed": False, "activation_allowed": False}
    if config_path is None:
        result = empty
    else:
        try:
            path = Path(config_path)
            if not path.is_absolute():
                raise ValueError("explicit absolute config required")
            cfg = config_module.load(config_module.ROOT, path)
            result = recovery_profile.status(config_module.ROOT, cfg)
        except (OSError, ValueError, RuntimeError, TypeError, RecursionError):
            result = {**empty, "status": "recovery_required"}
    return {**result, "observed_at": datetime.now(timezone.utc).isoformat(),
            "historical_only": True}


def handler_factory(orca, token, port, *, recovery_config=None):
    last_request = {}
    recovery_cache = {}
    # Bound large archive reads. The UI always labels this a historical
    # observation and never uses it as evidence of dispatch authority.
    def observe_recovery(now):
        if not recovery_cache or now - recovery_cache["monotonic"] >= RECOVERY_REFRESH_SECONDS:
            recovery_cache.update(monotonic=now, report=recovery_projection(recovery_config))
            return {**recovery_cache["report"], "cached": False}
        return {**recovery_cache["report"], "cached": True}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, mime, body):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            from urllib.parse import parse_qs
            if self.headers.get("Host") != f"127.0.0.1:{port}":
                return self.reply(403, "text/plain", b"Forbidden")
            uri = urlsplit(self.path)
            if uri.path == f"/{token}/":
                return self.reply(200, "text/html; charset=utf-8", HTML.read_bytes())
            endpoints = {f"/{token}/api/{name}": name for name in ("snapshot", "changes", "lab")}
            endpoint = endpoints.get(uri.path)
            if endpoint is None:
                return self.reply(404, "text/plain", b"Not found")
            # Incident containment: the browser cannot start any subprocess.
            # Retain the offline inspector for review, but do not expose it.
            if endpoint == "changes":
                return self.reply(403, "application/json", b'{"error":"Git inspection disabled in safe mode."}')
            now = time.monotonic()
            if now - last_request.get(endpoint, float("-inf")) < MIN_REFRESH_SECONDS:
                return self.reply(429, "application/json", b'{"error":"Refresh rate limited."}')
            last_request[endpoint] = now
            try:
                params = parse_qs(uri.query, max_num_fields=4)
                key = params.get("campaign", [None])[0]
                if endpoint == "lab":
                    data = lab_status()
                else:
                    data = snapshot(orca, key)
                    data["managed_recovery"] = observe_recovery(now)
                return self.reply(200, "application/json; charset=utf-8",
                                  json.dumps(data, ensure_ascii=False).encode("utf-8"))
            except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
                return self.reply(503, "application/json", b'{"error":"Journal unavailable or changing; retry shortly."}')

        def do_POST(self):
            if self.headers.get("Host") != f"127.0.0.1:{port}":
                return self.reply(403, "text/plain", b"Forbidden")
            origin = self.headers.get("Origin")
            if origin and origin != f"http://127.0.0.1:{port}":
                return self.reply(403, "text/plain", b"Forbidden origin")
            uri = urlsplit(self.path)
            if uri.path != f"/{token}/api/control":
                return self.reply(404, "text/plain", b"Not found")
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                return self.reply(415, "text/plain", b"application/json required")
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self.reply(400, "text/plain", b"Invalid length")
            if length <= 0 or length > 4096:
                return self.reply(413, "text/plain", b"Request too large")
            now = time.monotonic()
            if now - last_request.get("control", float("-inf")) < 1.5:
                return self.reply(429, "application/json", b'{"error":"Control rate limited."}')
            last_request["control"] = now
            try:
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError("body must be an object")
                action = body.get("action")
                campaign = body.get("campaign")
                found = discover(orca)
                if campaign is None:
                    campaigns = list(found)
                    campaign = campaigns[0] if campaigns else None
                if campaign not in found:
                    raise ValueError("unknown campaign")
                entry = control_module.request_action(
                    orca, {"state_dir": str(found[campaign][1])},
                    action=action, actor="dashboard", campaign=campaign,
                )
                return self.reply(202, "application/json; charset=utf-8",
                                  json.dumps({"requested": entry}).encode("utf-8"))
            except (OSError, ValueError, TypeError, KeyError) as error:
                return self.reply(400, "application/json",
                                  json.dumps({"error": str(error)[:200]}).encode("utf-8"))
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orca-root", type=Path, default=Path.home() / "Documents" / "MichelsLab" / "Orca")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--recovery-config", type=Path, help="explicit managed profile config, read-only recovery summary")
    args = parser.parse_args()
    if args.recovery_config is not None and not args.recovery_config.is_absolute():
        parser.error("--recovery-config must be an absolute path")
    if not 1024 <= args.port <= 65535:
        parser.error("port must be between 1024 and 65535")
    # The scheduled reviewer, not the dashboard, is the leading incident suspect.
    # HTTP stays read-only and Git inspection stays disabled.
    root = args.orca_root.resolve(strict=True)
    token = secrets.token_urlsafe(24)
    try:
        with dashboard_lock(root):
            with BoundedHTTPServer(("127.0.0.1", args.port), handler_factory(root, token, args.port, recovery_config=args.recovery_config)) as server:
                url = f"http://127.0.0.1:{args.port}/{token}/"
                print(f"Granada Dashboard (SAFE MODE + control): {url}", flush=True)
                print("Read-only journals; pause/resume requests only. No worker launch.", flush=True)
                print("Ctrl+C stops dashboard only.", flush=True)
                server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError) as error:
        print(f"Dashboard not started: {error}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
