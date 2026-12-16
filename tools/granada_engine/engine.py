"""The Granada Engine run loop: dispatch, rotation, limits and recovery.

The loop is pure Python. It never needs a live AI to start, pause, resume,
stop, report or recover; providers are optional children that are started only
when admission checks (free RAM, developer slots, local-model slot, provider
rotation) pass.
"""

from __future__ import annotations

from collections import deque
import os
import re
import subprocess
from . import quiet_process
import sys
import time
from pathlib import Path

from . import config as config_module
from . import control as control_module
from . import dispatch as dispatch_module
from . import progress
from . import providers as providers_module
from . import queue as queue_module
from . import queue_settlement
from . import resources
from . import sessions as sessions_module
from .store import EngineLock, LockHeldError, load_json, save_json
from .util import clip, iso, pid_alive, redact, utc_now

STATE_VERSION = 1
RUNTIME_FILES = ("state.json", "queue.json", "progress.jsonl", "engine.lock")


class EngineError(RuntimeError):
    """The engine cannot continue with the current state."""


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-").lower()
    return cleaned[:60] or "block"


def _state_path(root: Path, config: dict) -> Path:
    return config_module.state_dir(root, config) / "state.json"


def load_state(root: Path, config: dict) -> dict:
    target = _state_path(root, config)
    if not target.exists() and config.get("recovery_vault"):
        from . import state_recovery
        state_recovery.require_primary(root, config)
    state = load_json(target, {})
    if not isinstance(state, dict):
        raise EngineError(f"corrupt engine state at {_state_path(root, config)}")
    return _default_state() | state


def save_state(root: Path, config: dict, state: dict) -> None:
    state["updated_at"] = iso()
    target = _state_path(root, config)
    if not target.exists() and config.get("recovery_vault"):
        from . import state_recovery
        state_recovery.require_primary(root, config)
    save_json(target, state)


def _default_state() -> dict:
    return {
        "version": STATE_VERSION,
        "mode": "stopped",
        "pid": None,
        "started_at": None,
        "updated_at": None,
        "ticks": 0,
        "owner": "granada-engine",
        "cooldowns": {"providers": {}, "models": {}, "ram": {}},
        "counters": {
            "dispatched": 0,
            "completed": 0,
            "quota_events": 0,
            "rotations": 0,
            "recovered": 0,
            "interrupted": 0,
        },
        "last_error": None,
        "last_reason": "engine never started",
    }


def engine_running(root: Path, config: dict) -> bool:
    state = load_state(root, config)
    return bool(state.get("mode") in ("running", "paused") and pid_alive(state.get("pid")))


class Engine:
    def __init__(
        self,
        root: Path,
        config: dict,
        *,
        adapters: list | None = None,
        reservation: dispatch_module.Reservation | None = None,
        publisher: progress.Publisher | None = None,
        clock=None,
        sleeper=None,
        monotonic=None,
    ):
        self.root = Path(root)
        self.config = config
        self.state_dir = config_module.state_dir(self.root, config)
        self.engine_config = config["engine"]
        self.owner = self.engine_config["owner"]
        self.adapters = adapters if adapters is not None else providers_module.build_adapters(
            config, self.root
        )
        self.reservation = reservation or dispatch_module.Reservation(self.root)
        self.publisher = publisher or progress.Publisher(self.root, config)
        self.clock = clock or utc_now
        self.sleep = sleeper or time.sleep
        self.monotonic=monotonic or time.monotonic
        self._procs: dict[str, subprocess.Popen] = {}
        self._launch_ticks={}
        self.lock = EngineLock(self.state_dir / "engine.lock")
        self.last_heartbeat: dict[str, str] = {}
        self._frontier=deque()
        self._in_run=False

    # -- persistence helpers ------------------------------------------------
    @property
    def state(self) -> dict:
        return load_state(self.root, self.config)

    def _mutate(self, **fields) -> dict:
        state = self.state
        state.update(fields)
        save_state(self.root, self.config, state)
        return state

    def _cooldowns(self, state: dict | None = None) -> dict:
        return (state or self.state).setdefault(
            "cooldowns", {"providers": {}, "models": {}, "ram": {}}
        )

    def _bump(self, key: str, amount: int = 1, state: dict | None = None) -> None:
        # self.state re-reads the file on every access, so a caller that already
        # mutated an unsaved state dict must pass it in or the save below would
        # drop those mutations.
        target = self.state if state is None else state
        counters = target.setdefault("counters", {})
        counters[key] = int(counters.get(key, 0)) + amount
        save_state(self.root, self.config, target)

    def _record(self, event: str, **fields) -> dict:
        payload = progress.record(self.root, self.config, event, **fields)
        published, detail = progress.publish_event(self.publisher, self.root, self.config, payload)
        if published:
            payload["published"] = True
        elif payload.get("event") in progress.PUBLISH_EVENTS:
            payload["publish_note"] = detail
        return payload

    def _require_development_fixture(self):
        marker=self.root/".michelslab"/"standalone-granada.json"
        if self.config.get("managed_recovery") or marker.exists() or marker.is_symlink():
            raise EngineError("GRANADA DEVELOPMENT HOLD: legacy engine execution and mutation disabled")

    # -- lifecycle commands --------------------------------------------------
    def request(self, mode: str) -> dict:
        """Record a mode change; the run loop honours it on its next tick."""
        self._require_development_fixture()
        if mode not in ("running", "paused", "stopped"):
            raise EngineError(f"unknown mode {mode!r}")
        state = self.state
        previous = state.get("mode", "stopped")
        state["mode"] = mode
        state["last_reason"] = f"mode {previous} -> {mode} requested by pid {os.getpid()}"
        save_state(self.root, self.config, state)
        event = {
            "running": "engine.resumed",
            "paused": "engine.paused",
            "stopped": "engine.stopped",
        }[mode]
        self._record(event, previous_mode=previous, requested_by=os.getpid())
        return state

    # -- recovery ------------------------------------------------------------
    def recover_interrupted(self) -> list[dict]:
        self._require_development_fixture()
        sessions_module.recover(self.root, self.config, current_pid=os.getpid())
        recovered = [s for s in sessions_module.load_all(self.root, self.config)
                     if s.get("recovery_pending") is True]
        if not recovered:
            return []
        queue_doc = queue_module.load(self.root, self.config)
        standalone = (self.root / ".michelslab" / "standalone-granada.json").is_file()
        # Replay only exact, already-recorded fixture queue effects. Never
        # rerun verification/provider/claim commands on restart. Validate all
        # pending settlements before publishing any queue mutation.
        for session in recovered:
            if "queue_settlement" in session:
                staged,_=queue_settlement.reconcile(queue_doc,session)
                queue_doc["items"]=staged["items"]
        # Preflight all legacy correlations before publishing the queue.
        for session in recovered:
            if "queue_settlement" in session:
                continue
            item=queue_module.get(queue_doc,session["task_id"])
            if not self._queue_session_scope(session,item):
                raise EngineError("recovery session conflicts with current queue ownership or dispatch scope")
        for session in recovered:
            if "queue_settlement" in session:
                continue
            item=queue_module.get(queue_doc,session["task_id"])
            if item.get("state") not in ("running", "pending"):
                continue
            # A restart cannot prove worker/descendant exit, claim release,
            # or that an interrupted verification completed successfully.
            # Only old untracked fixtures retain legacy requeue semantics.
            legacy = (not standalone and not item.get("tracked_task_id")
                      and not sessions_module.interruption_requires_hold(session)
                      and session.get("state") == "interrupted"
                      and type(session.get("pid")) is int and session["pid"] > 0)
            if legacy:
                queue_module.requeue(item, f"recovered from interrupted session {session['id']}")
            else:
                queue_module.touch(item, state="blocked", outcome="recovery_review",
                                   reason="interrupted dispatch; identity and authority review required")
            # Never decrement attempts or automatically release a reservation.
        if dict(queue_doc)!=queue_doc.baseline:
            queue_module.save(self.root,self.config,queue_doc)
        else:
            queue_doc.require_custody()
        for session in recovered:
            # Queue settlement is not process settlement. Retain a separate
            # capacity hold for ambiguous modern or tracked interrupted work.
            if "queue_settlement" in session:
                sessions_module.acknowledge_completion(self.root,self.config,session)
                continue
            if session["state"]=="interrupted":
                sessions_module.acknowledge_interruption(self.root,self.config,session,
                    queue_module.get(queue_doc,session["task_id"]))
                continue
            # Historical tracked terminal journals have no local replay
            # contract. Preserve their existing review behavior.
            sessions_module.update(self.root,self.config,session["id"],recovery_pending=False)
        self._bump("recovered", len(recovered))
        self._record("engine.recovered", sessions=[s["id"] for s in recovered],
                     worktrees=[s.get("worktree") for s in recovered])
        return recovered

    # -- run loop ------------------------------------------------------------
    def run(self, *, max_ticks: int | None = None, exit_when_idle: bool = False) -> dict:
        self._require_development_fixture()
        try:
            self.lock.acquire()
        except LockHeldError as error:
            raise EngineError(str(error)) from error
        self._in_run=True
        try:
            recovered = self.recover_interrupted()
            self.reconcile_queue_dependencies()
            state = self.state
            # A pause requested before the start is honoured, never overridden.
            if state.get("mode") not in ("running", "paused"):
                state["mode"] = "running"
            state.update(
                pid=os.getpid(),
                started_at=state.get("started_at") or iso(),
                last_error=None,
                last_reason="run loop active",
                owner=self.owner,
            )
            save_state(self.root, self.config, state)
            self._record(
                "engine.started",
                pid=os.getpid(),
                recovered_sessions=[s["id"] for s in recovered],
                providers=[adapter.name for adapter in self.adapters if adapter.enabled],
            )
            ticks = 0
            suspended = False
            while True:
                self.apply_control()
                state = self.state
                mode = state.get("mode", "stopped")
                if mode == "stopped":
                    state["last_reason"] = "stop requested"
                    save_state(self.root, self.config, state)
                    break
                if mode == "paused":
                    if not suspended:
                        self._suspend_running("paused by operator")
                        suspended = True
                    ticks += 1
                    state["ticks"] = int(state.get("ticks", 0)) + 1
                    save_state(self.root, self.config, state)
                    if max_ticks is not None and ticks >= max_ticks:
                        break
                    self.sleep(self._tick_seconds())
                    continue
                suspended = False
                self.tick()
                ticks += 1
                state = self.state
                state["ticks"] = int(state.get("ticks", 0)) + 1
                save_state(self.root, self.config, state)
                if state.get("mode")=="stopped":
                    break
                if max_ticks is not None and ticks >= max_ticks:
                    break
                if exit_when_idle:
                    work=self._work_status()
                    if work["state"]!="work_remaining":
                        event=("queue.drained" if work["state"]=="drained"
                               else "queue.review_required")
                        self._record(event,ticks=ticks,work_status=work)
                        break
                self.sleep(self._tick_seconds())
            return self.finalize()
        except BaseException as original:
            # One shutdown path for normal stop, timeout and incident abort.
            # Never clear an unmatched handle or mask the initiating failure.
            try:
                self._suspend_running("aborted by incident guard or operator")
            except Exception as cleanup:
                original.add_note("shutdown requires review: "+type(cleanup).__name__)
            try:
                self._mutate(mode="stopped",pid=None,last_reason="aborted; manual review required")
            except Exception as cleanup:
                original.add_note("engine state publication requires review: "+type(cleanup).__name__)
            raise
        finally:
            self._in_run=False
            self.lock.release()

    def _tick_seconds(self) -> float:
        try:
            return max(0.05, float(self.engine_config.get("tick_seconds", 2.0)))
        except (TypeError, ValueError):
            return 2.0

    def _work_status(self) -> dict:
        """Distinguish completed work from blocked or unresolved work.

        Journal state is not a claim of real process liveness. With no
        recorded running child, an exhausted durable slot budget cannot
        progress through another dispatch; exit-on-idle must surface review,
        not announce completion or spin forever on those reservations.
        """
        doc=queue_module.load(self.root,self.config)
        inventory=sessions_module.load_all(self.root,self.config)
        ready=len(queue_module.pending(doc))
        running=sum(row["state"]=="running" for row in inventory)
        reserved=sum(sessions_module.capacity_reserved(row) for row in inventory)
        counts=queue_module.counts(doc)
        slots=int(self.engine_config["max_developers"])
        if running or (ready and reserved<slots):
            state="work_remaining"
        elif reserved or any(counts.get(key,0) for key in
                             ("pending","running","blocked","failed","cancelled")):
            state="review_required"
        else:
            state="drained"
        return {"state":state,"ready":ready,"running_sessions":running,
                "reserved_slots":reserved,"slot_limit":slots,"queue":counts}

    def _idle(self) -> bool:
        return self._work_status()["state"]!="work_remaining"

    def _running_sessions(self) -> list[dict]:
        return [
            session
            for session in sessions_module.load_all(self.root, self.config)
            if session.get("state") == "running"
        ]

    def _owned_elapsed(self,session,proc):
        import math
        observed=self._launch_ticks.get(session["id"])
        now=self.monotonic()
        if (observed is None or observed[0] is not proc
                or not math.isfinite(now) or not math.isfinite(observed[1])
                or now<observed[1]):
            raise EngineError("owned process elapsed clock unavailable; preserve handle")
        return now-observed[1]

    def _forget_owned_child(self,ident):
        self._procs.pop(ident,None)
        self._launch_ticks.pop(ident,None)

    def _queue_session_scope(self,session,item):
        if (item is None or item.get("session_id") not in (None,session["id"])
                or (session.get("repository") is not None
                    and item.get("repository")!=session["repository"])):
            return False
        # Modern journals have complete dispatch scope. Legacy fixtures may
        # lack fields; absence is not authority to overwrite contradictory
        # nonempty evidence. A not-yet-bound row must remain unbound.
        for key in ("branch","provider","model","tracked_task_id"):
            expected=session.get(key)
            actual=item.get(key)
            if expected is not None and actual is not None and expected!=actual:
                return False
            if item.get("session_id")==session["id"] and session.get("output_identity") and actual!=expected:
                return False
        return True

    def _owned_queue_identity(self,session,item,proc):
        return (proc is not None and item is not None
                and session.get("launch_phase")=="spawned"
                and session.get("pid")==proc.pid and session.get("engine_pid")==os.getpid()
                and item.get("state")=="running" and item.get("session_id")==session["id"]
                and all(item.get(k)==session.get(k) for k in ("repository","branch","provider","model")))

    def _stop_owned_child(self,session,proc,queue_doc):
        item=queue_module.get(queue_doc,session["task_id"])
        if not self._owned_queue_identity(session,item,proc):
            return False
        # Order matches completion and recovery: queue -> sessions.
        # Reload the decision if a prior shutdown settled another row.
        def signal(action):
            with queue_module._writer(self.root,self.config):
                queue_doc.require_custody()
                sessions_module.signal_owned_child(self.root,self.config,session,proc,action,
                                                   recheck=queue_doc.require_custody)
        try:
            signal("terminate")
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                signal("kill")
                proc.wait(timeout=5)
            return proc.poll() is not None
        except (OSError,subprocess.TimeoutExpired):
            return False

    def _suspend_running(self, reason: str, *, only_session: str | None = None) -> list[str]:
        self._require_development_fixture()
        queue_doc = queue_module.load(self.root, self.config)
        interrupted, settled = [], []
        standalone = (self.root / ".michelslab" / "standalone-granada.json").is_file()
        for session in self._running_sessions():
            if only_session is not None and session["id"] != only_session:
                continue
            proc = self._procs.get(session["id"])
            confirmed=self._stop_owned_child(session,proc,queue_doc)
            item = queue_module.get(queue_doc, session.get("task_id", ""))
            matches=self._queue_session_scope(session,item)
            if not confirmed:
                # Preserve the live/ambiguous session and any claim. A PID
                # without an owned handle is never safe to terminate.
                sessions_module.record_uncertain_exit(self.root,self.config,session,
                    "worker exit unconfirmed; manual review required")
                if matches and item.get("state") in ("running", "pending"):
                    queue_module.touch(item, state="blocked", outcome="recovery_review",
                                       reason="worker exit unconfirmed; reservation preserved")
                continue
            if session.get("launch_phase") == "spawned":
                session = sessions_module.record_child_exit(self.root, self.config, session, proc, proc.poll())
            held = sessions_module.interruption_requires_hold(session)
            interrupted_row=sessions_module.record_interruption(
                self.root,self.config,session,reason)
            # Do not drop the owned handle until interruption evidence is durable.
            self._forget_owned_child(session["id"])
            if matches:
                if item.get("state") in ("running", "pending"):
                    if standalone or held or item.get("tracked_task_id"):
                        queue_module.touch(item, state="blocked", reason="interrupted; review required",
                                           outcome="recovery_review")
                    else:
                        queue_module.requeue(item, reason)
                settled.append(interrupted_row)
            interrupted.append(session["id"])
            self._bump("interrupted")
        if dict(queue_doc)!=queue_doc.baseline:
            queue_module.save(self.root,self.config,queue_doc)
        else:
            queue_doc.require_custody()
        for session in settled:
            sessions_module.acknowledge_interruption(self.root,self.config,session,
                queue_module.get(queue_doc,session["task_id"]))
        return interrupted

    def reconcile_queue_dependencies(self) -> list[str]:
        queue_doc = queue_module.load(self.root, self.config)
        changed = queue_module.reconcile_dependencies(queue_doc)
        if changed:
            queue_module.save(self.root, self.config, queue_doc)
            self._record("queue.dependencies_blocked", tasks=changed)
        return changed

    # -- operator control -----------------------------------------------------
    def apply_control(self) -> list[dict]:
        """Persist mode before acknowledging each FIFO operator request."""
        self._require_development_fixture()
        def apply(entry):
            state=self.state
            mode="paused" if entry["action"]=="pause" else "running"
            if state.get("last_control_id")==entry["id"]:
                if state.get("last_control_mode")!=mode or state.get("mode")!=mode:
                    raise EngineError("control replay conflicts with durable mode")
                return
            previous=state.get("mode","stopped")
            state.update(mode=mode,last_control_id=entry["id"],last_control_mode=mode,
                         last_reason=f"control request {entry['action']} by {entry['actor']} ({entry['id']})")
            save_state(self.root,self.config,state)
            self._record("engine.paused" if mode=="paused" else "engine.resumed",
                         source="operator-control",actor=entry["actor"],
                         control_id=entry["id"],previous_mode=previous)
        try:
            return control_module.consume(self.root,self.config,apply,
                                          consumer=f"engine:{os.getpid()}")
        except (OSError,ValueError) as error:
            # Never continue dispatch with an unreadable or unacknowledged
            # inbox. Existing workers are not killed by this path.
            raise EngineError("control inbox requires recovery; no new dispatch") from error

    def _dispatch_suspended(self):
        mode=self.state.get("mode")
        # Standalone disposable tick() tests do not need to start a daemon.
        # A running loop must also honor a stop observed inside a tick.
        return mode=="paused" or (self._in_run and mode=="stopped")

    # -- tick ----------------------------------------------------------------
    def tick(self) -> dict:
        """One deterministic iteration: control, poll, heartbeat, then dispatch."""
        self._require_development_fixture()
        self.apply_control()
        self.reconcile_queue_dependencies()
        report={"polled":0,"dispatched":0,"blocked":[],"examined":0,
                "frontier_remaining":len(self._frontier)}
        if self._dispatch_suspended():
            return report
        report["polled"] = self.poll()
        report.update(self.heartbeat())
        # Keep a finite ordered sweep across ticks, not a prefix that restarts
        # after every budget exhaustion. Every old eligible task gets a turn
        # even when producers append higher-priority work or slots are held.
        # Poll, heartbeat and control run again between bounded slices.
        budget=self.engine_config.get("max_dispatch_checks_per_tick",16)
        if type(budget) is not int or not 1<=budget<=128:
            raise EngineError("invalid dispatch examination budget")
        if not self._frontier:
            self._frontier.extend(row["id"] for row in queue_module.pending(
                queue_module.load(self.root,self.config)))
        while self._frontier and report["examined"]<budget:
            self.apply_control()
            if self._dispatch_suspended():
                break
            ident=self._frontier.popleft()
            report["examined"]+=1
            queue_doc=queue_module.load(self.root,self.config)
            item=queue_module.get(queue_doc,ident)
            if (item is None or item["state"]!="pending"
                    or queue_module.dependency_status(queue_doc,item)[0]!="ready"):
                continue
            outcome, detail = self.dispatch(item, queue_doc)
            # A repeated hold is observation, not a fresh transition. Do
            # not churn the queue inode or journal timestamps every tick.
            if dict(queue_doc)!=queue_doc.baseline:
                queue_module.save(self.root, self.config, queue_doc)
            if outcome == "dispatched":
                report["dispatched"] += 1
                continue
            report["blocked"].append({"task": item.get("id"), "reason": detail})
            # Try each eligible task once per sweep, even after a transient hold.
        report["frontier_remaining"]=len(self._frontier)
        return report

    # -- dispatch -------------------------------------------------------------
    def _eligible_adapters(self, running, item=None):
        """Native file jobs are opt-in and never routed to a cloud model."""
        lab_names = {"opencode-lab", "ollama-native"}
        lab_busy = any(session.get("provider") in lab_names for session in running)
        native = bool((item or {}).get("native_target"))
        return [
            adapter for adapter in self.adapters
            if (adapter.name == "ollama-native") == native
            and not (lab_busy and adapter.name in lab_names)
        ]

    def dispatch(self, item: dict, queue_doc: dict) -> tuple[str, str]:
        self._require_development_fixture()
        # Enforce the same persisted decision boundary for direct and tick
        # callers, before even a product-policy mutation or resource probe.
        queue_module.require_decision(self.root,self.config,queue_doc)
        if (queue_module.get(queue_doc,item.get("id")) is not item
                or item.get("state")!="pending"
                or queue_module.dependency_status(queue_doc,item)[0]!="ready"):
            raise EngineError("dispatch requires the current ready queue row")
        from .product_policy import blocked_reason
        reason = blocked_reason(item.get("repository"))
        if reason:
            queue_module.touch(item, state="blocked", reason=reason)
            return "blocked", reason
        now = self.clock()
        state = self.state
        cooldowns = self._cooldowns(state)
        inventory=sessions_module.load_all(self.root,self.config)
        running=[s for s in inventory if sessions_module.capacity_reserved(s)]
        quota_exclusions=sessions_module.quota_held_providers(inventory)
        if any(s["task_id"]==item["id"] for s in running):
            reason="unresolved session already owns task; identity review required"
            queue_module.touch(item,state="blocked",outcome="recovery_review",reason=reason)
            return "blocked",reason
        # Recovery may leave a pending row at (or beyond) its retry limit.
        # Check only after excluding an unresolved owner: exhausted budget
        # does not establish that a previous process exited.
        if item["attempts"] >= item["max_attempts"]:
            reason="task attempt budget exhausted before dispatch"
            queue_module.touch(item,state="failed",reason=reason,outcome="attempt_limit")
            dependents=queue_module.block_dependents(queue_doc,item["id"],reason)
            if dependents:
                self._record("queue.dependents_blocked",task=item["id"],tasks=dependents)
            return "blocked",reason
        reason=sessions_module.repository_hold(running,item.get("repository"))
        if reason:
            # A scoped hold is transient and must not permanently block
            # another task or prevent an independent repository from running.
            queue_module.note_hold(item,reason)
            return "blocked",reason
        ram_cooled = providers_module.is_cooled(cooldowns.get("ram"), now)

        # Search eligible free models before declaring a resource hold.
        # One memory reading per decision; no provider invocation while selecting.
        options = providers_module.candidates(
            self._eligible_adapters(running, item), cooldowns, now,
            skip_local=ram_cooled,
            avoid_model=item.get("native_previous_model") if item.get("native_target") else None,
            excluded_providers=quota_exclusions,
        )
        first_hold = None
        probe = None
        chosen = None
        for candidate, model in options:
            if probe is None:
                probe = resources.memory()
            decision = resources.admission(
                running,
                max_developers=int(self.engine_config["max_developers"]),
                max_local_models=int(self.engine_config["max_local_models"]),
                ram_mb=candidate.ram_mb(model["id"]), local=candidate.is_local(model["id"]),
                reserved_mb=int(self.engine_config["ram"]["reserved_mb"]),
                max_committed_mb=int(self.engine_config["ram"]["max_committed_mb"]),
                info=probe,
            )
            if decision.allowed:
                chosen = (candidate, model, decision)
                break
            if first_hold is None:
                first_hold = decision.reason
        if chosen is None:
            reason = first_hold or "no provider/model available (all cooling down or disabled)"
            if first_hold is None and ram_cooled:
                reason += "; local models held back by a RAM/resource cooldown"
            if first_hold is None and quota_exclusions:
                reason += "; durable quota rejection retained for independent review"
            queue_module.note_hold(item,reason)
            return "blocked", reason

        adapter, model, admission = chosen
        model_id = model["id"]
        local = adapter.is_local(model_id)
        ram_mb = adapter.ram_mb(model_id)

        try:
            prepared = self._prepare_worktree(item, adapter, model_id)
        except dispatch_module.DispatchError as error:
            queue_module.touch(item, state="blocked", reason=str(error))
            return "blocked", str(error)
        except EngineError as error:
            queue_module.touch(item, state="blocked", reason=str(error))
            return "blocked", str(error)

        if adapter.name == "ollama-native":
            from granada_native_worker import assert_worktree_scope
            try:
                base = item.get("native_base_sha") or prepared["base_sha"]
                assert_worktree_scope(prepared["worktree"], [item["native_target"], *item.get("native_extra_targets", [])], base,
                                      allow_target=bool(item.get("native_expected")))
                item["native_base_sha"] = base
            except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
                reason = f"native worktree rejected: {error}"
                queue_module.touch(item, state="blocked", reason=reason)
                return "blocked", reason

        claim_owner, claim_result = self._claim(item, adapter)
        if claim_result is not None and not claim_result.ok:
            reason = f"reservation refused: {claim_result.output.strip()[:400]}"
            queue_module.touch(item, state="blocked", reason=reason)
            return "blocked", reason

        worktree = prepared["worktree"]
        prompt = self._prompt(item, worktree, adapter.name)
        command, mode = self._command(item, adapter, model_id, prompt, prepared)
        if command is None:
            reason = f"cannot build a dispatch command: {prepared.get('reason', 'unknown')}"
            queue_module.touch(item, state="blocked", reason=reason)
            return "blocked", reason

        session_id = f"{_slug(item['id'])}-{time.time_ns()}"
        session = {
            "version": 1,
            "id": session_id,
            "task_id": item["id"],
            "repository": item.get("repository"),
            "branch": prepared["branch"],
            "base_sha": prepared["base_sha"],
            "worktree": str(worktree),
            "provider": adapter.name,
            "model": model_id,
            "local": local,
            "ram_mb": ram_mb,
            "dispatch_mode": mode,
            "command": [redact(part, 400) for part in command],
            "tracked_task_id": item.get("tracked_task_id"),
            "claim_owner": claim_owner,
            "engine_pid": os.getpid(),
            "pid": None,
            "launch_phase": "launch_intent",
            "state": "running",
            "started_at": iso(),
            "updated_at": iso(),
            "ended_at": None,
            "exit_code": None,
            "outcome": None,
            "detail": None,
        }
        # Serialize the admission decision and session reservation with the
        # queue writer. Journal first, then queue: a crash can leave an intent
        # requiring reconciliation, never an unjournaled provider launch.
        with queue_module._writer(self.root,self.config):
            current,_,_=queue_module.plan_save_locked(self.root,self.config,queue_doc)
            try:
                sessions_module.reserve_launch(self.root,self.config,session,
                                               recheck=current.require_custody)
            except sessions_module.AdmissionRejected as error:
                reason=str(error)
                queue_module.note_hold(item,reason)
                return "blocked",reason
            item["attempts"]=int(item.get("attempts",0))+1
            item.update(provider=adapter.name,model=model_id,session_id=session_id)
            queue_module.touch(item,state="running",reason="provider launch intent persisted")
            queue_module.save_locked(self.root,self.config,queue_doc)

        output_paths=sessions_module.output_paths(self.root,self.config,session_id)
        problem = adapter.pre_run(worktree, model_id)
        if problem:
            result = providers_module.RunResult(adapter.name, model_id, 1, stderr="unavailable: " + problem)
            self._finish(session, queue_doc, returncode=1, timed_out=False, result=result)
            return "blocked", problem
        spawn_error=None
        try:
            # A launch must never truncate existing evidence or follow an
            # output alias. Bind both created files to the durable intent.
            with output_paths["stdout"].open("xb") as out_handle, \
                 output_paths["stderr"].open("xb") as err_handle:
                session=sessions_module.record_output_identity(self.root,self.config,session,
                    {"stdout":out_handle,"stderr":err_handle})
                def launch():
                    nonlocal spawn_error
                    import math
                    started=self.monotonic()
                    if not math.isfinite(started):
                        raise ValueError("invalid monotonic launch clock")
                    try:
                        process=quiet_process.Popen(
                            command,cwd=str(worktree),stdin=subprocess.DEVNULL,
                            stdout=out_handle,stderr=err_handle,
                            env=self._environment(adapter,model_id,worktree),
                            creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP if os.name=="nt" else 0))
                    except OSError as error:
                        spawn_error=error
                        return None
                    self._procs[session_id]=process
                    self._launch_ticks[session_id]=(process,started)
                    return process
                # Compatible independent appends may be observed, but no old
                # row or session may change between admission and launch.
                with queue_module._writer(self.root,self.config):
                    current,_,_=queue_module.plan_save_locked(self.root,self.config,queue_doc)
                    session,process=sessions_module.launch_owned_child(self.root,self.config,session,
                        {"stdout":out_handle,"stderr":err_handle},launch,
                        recheck=current.require_custody)
        except (OSError,ValueError) as error:
            raise EngineError("provider output custody unavailable; preserve launch intent") from error
        if spawn_error is not None:
            result = providers_module.RunResult(adapter.name, model_id, None, spawn_error=str(spawn_error))
            self._finish(session, queue_doc, returncode=None, timed_out=False, result=result)
            return "blocked", f"spawn error: {spawn_error}"

        session=sessions_module.record_spawn(self.root,self.config,session,process)
        queue_module.touch(item, state="running", reason=f"dispatched to {adapter.name}/{model_id}")
        self._bump("dispatched")
        self._record(
            "session.started",
            task=item["id"],
            session=session_id,
            provider=adapter.name,
            model=model_id,
            local=local,
            ram_mb=ram_mb,
            dispatch_mode=mode,
            branch=prepared["branch"],
            worktree=str(worktree),
            admission=admission.as_dict(),
        )
        return "dispatched", f"{adapter.name}/{model_id}"

    def _environment(self, adapter, model_id: str, worktree: Path) -> dict:
        return adapter.environment(worktree, model_id)

    def _prompt(self, item: dict, worktree: Path, provider: str) -> str:
        brief = (item.get("brief") or "").rstrip()
        return (
            f"{brief}\n\n"
            f"Work only inside this checkout: {worktree}\n"
            f"Branch: {item.get('branch')}\n"
            "Rules: no push, no release, no paid APIs, no credentials, "
            "do not modify files outside this worktree.\n"
            "Finish with a short summary of the files you changed and the "
            "commands you ran."
        )

    def _prepare_worktree(self, item: dict, adapter, model_id: str) -> dict:
        root = self.root
        checkout = dispatch_module.checkout_path(root, self.config, item)
        branch = item.get("branch") or f"granada/{_slug(item['id'])}"
        item["branch"] = branch
        repo_name = item.get("repository", "unknown").split("/")[-1]
        dest = config_module.worktree_root(root, self.config) / repo_name / _slug(item["id"])

        if dest.exists():
            state = dispatch_module.worktree_state(dest)
            if not state.get("tracked"):
                raise dispatch_module.DispatchError(
                    f"existing worktree at {dest} is not a usable checkout"
                )
            if state.get("branch") != branch:
                raise dispatch_module.DispatchError(
                    f"worktree {dest} is on branch {state.get('branch')}, expected {branch}; "
                    "refusing to overwrite pending changes"
                )
            return {
                "worktree": dest,
                "branch": branch,
                "base_sha": state.get("head"),
                "reused": True,
            }

        base_sha = dispatch_module.resolve_base_sha(checkout, branch)
        dispatch_module.create_worktree(root, checkout, dest, branch, base_sha)
        return {"worktree": dest, "branch": branch, "base_sha": base_sha, "reused": False}

    def _claim(self, item: dict, adapter) -> tuple[str, object | None]:
        tracked = item.get("tracked_task_id")
        owner = f"{self.owner}-{adapter.name}"
        if not tracked:
            return owner, None
        if (self.root / ".michelslab" / "standalone-granada.json").exists():
            from .dispatch import CommandResult
            return owner, CommandResult(1, "Standalone tracked claims disabled until master authority integration")
        if adapter.name == "antigravity" and getattr(adapter, "uses_worker", lambda: False)():
            owner = "orca-antigravity"
        result = self.reservation.claim(
            tracked,
            owner=owner,
            role=adapter.name,
            branch=item.get("branch") or f"granada/{_slug(item['id'])}",
            source="automation",
            note=f"Granada Engine dispatch to {adapter.name}/{item.get('model')}",
        )
        if result.ok:
            self.last_heartbeat[tracked] = iso()
        return owner, result

    def _command(self, item: dict, adapter, model_id: str, prompt: str, prepared: dict):
        if adapter.name == "ollama-native":
            return adapter.build_native_command(
                model_id, item["brief"], item["native_target"],
                edit=bool(item.get("native_edit")),
                expected=item.get("native_expected"),
                feedback=item.get("native_feedback", ""),
                context=item.get("context") or [],
                extra_targets=item.get("native_extra_targets", []),
            ), "native-batch" if item.get("native_extra_targets") else "native-file"
        if adapter.name == "antigravity" and adapter.uses_worker():
            tracked = item.get("tracked_task_id")
            owner = "orca-antigravity"
            ok, detail = dispatch_module.contract_for_antigravity(
                self.reservation,
                task_id=tracked or "",
                repository=item.get("repository", ""),
                owner=owner,
            )
            if ok:
                brief_path = self.state_dir / f"brief-{_slug(item['id'])}.md"
                brief_path.write_text(item.get("brief", ""), encoding="utf-8")
                command = adapter.worker_command(
                    task_id=tracked,
                    worktree=prepared["worktree"],
                    base_sha=prepared["base_sha"] or "",
                    brief=brief_path,
                    context=item.get("context") or [],
                )
                return command, "granada_worker"
            prepared["reason"] = detail
        return adapter.build_command(model_id, prompt), "direct"

    # -- polling --------------------------------------------------------------
    def poll(self) -> int:
        self._require_development_fixture()
        finished = 0
        queue_doc = queue_module.load(self.root, self.config)
        ceiling = int(self.engine_config.get("session_timeout_seconds", 1800))
        for session in list(self._running_sessions()):
            adapter = self._adapter(session["provider"])
            timeout = min(ceiling, adapter.timeout) if adapter else ceiling
            proc = self._procs.get(session["id"])
            session_timeout = False
            if proc is None:
                self._finish_without_exit_code(session, queue_doc)
                self._mutate(mode="paused", last_reason="unowned worker; review required")
                raise EngineError("unowned worker; no new dispatch until review")
            item=queue_module.get(queue_doc,session["task_id"])
            if not self._owned_queue_identity(session,item,proc):
                self._mutate(mode="paused",last_reason="owned process identity conflict")
                raise EngineError("owned process identity conflict; preserve handle and reservation")
            rc = proc.poll()
            if rc is None and not session_timeout:
                # Wall time belongs to the audit journal, not an in-process
                # timeout. A clock correction must not reset worker age.
                if self._owned_elapsed(session,proc)>=timeout:
                    session_timeout=True
                    if not self._stop_owned_child(session,proc,queue_doc):
                        self._mutate(mode="paused",last_reason="worker exit unconfirmed")
                        raise EngineError("worker exit unconfirmed; review required")
                    rc=proc.poll()
            if rc is None:
                continue
            if session_timeout:
                # Forced root termination never proves descendants have exited.
                # The targeted interruption commits queue/journal separately;
                # reload before processing any subsequent completion.
                self._suspend_running("worker timeout", only_session=session["id"])
                queue_doc = queue_module.load(self.root, self.config)
                finished += 1
                continue
            # Record the owned child exit before verification/claim effects.
            # This does not attest that descendants have stopped.
            session=sessions_module.record_child_exit(self.root,self.config,session,proc,rc)
            self._finish(session, queue_doc, returncode=rc, timed_out=session_timeout)
            # Until the terminal journal and queue effect are published, the
            # owned exit handle is still useful recovery evidence.
            self._forget_owned_child(session["id"])
            finished += 1
        return finished

    def _read_output(self, session: dict) -> tuple[dict,str,str]:
        try:
            return sessions_module.record_provider_output(self.root,self.config,session)
        except (OSError,ValueError) as error:
            raise EngineError("provider output custody unavailable; preserve exit and reservation") from error

    def _finish_without_exit_code(self, session: dict, queue_doc: dict) -> None:
        # Provider logs and a vanished numeric PID are not exit receipts.
        # Preserve the journal/claim and block automatic retry.
        item = queue_module.get(queue_doc, session.get("task_id", ""))
        sessions_module.record_uncertain_exit(self.root,self.config,session,
            "missing owned process exit receipt; manual review required")
        if self._queue_session_scope(session,item) and item.get("state") in ("pending","running"):
            queue_module.touch(item,state="blocked",outcome="recovery_review",
                               reason="missing owned process exit receipt")
            queue_module.save(self.root,self.config,queue_doc)

    def _finish(self, session, queue_doc, *, returncode: int | None, timed_out: bool,
                result: providers_module.RunResult | None = None) -> None:
        self._require_development_fixture()
        item=queue_module.get(queue_doc,session["task_id"])
        if item is None or item.get("session_id")!=session["id"] or item.get("state")!="running":
            raise EngineError("completion queue identity conflict; preserve reservation")
        if session.get("launch_phase")=="spawned":
            durable=sessions_module.find(self.root,self.config,session["id"])
            if durable!=session or not isinstance(session.get("child_exit"),dict) or session["child_exit"]["returncode"]!=returncode:
                raise EngineError("completion lacks durable owned child exit receipt")
            if result is not None:
                raise EngineError("spawned completion cannot substitute provider output")
            if "outcome_intent" in session:
                raise EngineError("outcome application already attempted; independent recovery review required")
        elif session.get("launch_phase")=="launch_intent":
            if (result is None or result.returncode!=returncode
                    or providers_module.classify(result)=="ok"):
                raise EngineError("unspawned launch intent cannot certify success")
            if ("spawn_attempt" in session and (session.get("spawn_rejected") is not True
                    or providers_module.classify(result)!="spawn_error")):
                raise EngineError("uncertain spawn attempt cannot settle without owned evidence")
        queue_doc.require_custody()
        if result is None:
            session,out,err=self._read_output(session)
            result = providers_module.RunResult(
                provider=session.get("provider", ""),
                model=session.get("model", ""),
                returncode=returncode,
                stdout=out,
                stderr=err,
                timed_out=timed_out,
            )
        if timed_out and not result.timed_out:
            result = providers_module.RunResult(
                provider=result.provider,
                model=result.model,
                returncode=returncode,
                stdout=result.stdout,
                stderr=result.stderr,
                timed_out=True,
            )
        if session["id"] in self._launch_ticks:
            result.seconds=self._owned_elapsed(session,self._procs[session["id"]])
        elif session.get("started_at"):
            try:
                result.seconds=max(0.0,(self.clock()-_parse(session["started_at"])).total_seconds())
            except (ValueError,TypeError):
                pass
        outcome = providers_module.classify(result)
        item = queue_module.get(queue_doc, session.get("task_id", ""))
        queue_doc.require_custody()
        before=queue_module.snapshot(dict(queue_doc))
        if session.get("launch_phase")=="spawned":
            with queue_module._writer(self.root,self.config):
                queue_doc.require_custody()
                session=sessions_module.record_outcome_intent(self.root,self.config,session,outcome,
                    recheck=queue_doc.require_custody)
        detail = self._apply_outcome(session, item, outcome, result, queue_doc)
        verified_success = outcome == "ok" and item is not None and item.get("state") == "done"
        journal_outcome = "review_required" if outcome == "ok" and not verified_success else outcome
        fields=dict(state="finished" if verified_success else "failed",
                    outcome=journal_outcome,recovery_pending=True,
                    exit_code=returncode,ended_at=iso(),detail=clip(detail,2000))
        if not session.get("tracked_task_id") and not item.get("tracked_task_id"):
            completed=sessions_module.record_completion(self.root,self.config,session,before,queue_doc,**fields)
        else:
            # Historical tracked authority effects are not locally replayable.
            completed=sessions_module.update(self.root,self.config,session["id"],**fields)
        if completed is None:
            raise EngineError("completion journal disappeared; preserve queue")
        queue_module.save(self.root,self.config,queue_doc)
        if "queue_settlement" in completed:
            sessions_module.acknowledge_completion(self.root,self.config,completed)
        else:
            sessions_module.update(self.root,self.config,session["id"],recovery_pending=False)
        self._record(
            "session.finished" if verified_success else "session.failed",
            task=session.get("task_id"),
            session=session["id"],
            provider=result.provider,
            model=result.model,
            outcome=journal_outcome,
            returncode=returncode,
            seconds=round(result.seconds, 3),
            detail=clip(redact(detail, 800), 800),
        )

    def _apply_outcome(self, session, item, outcome, result, queue_doc) -> str:
        if item is None:
            return f"outcome {outcome} for an unknown queue item"
        now = self.clock()
        state = self.state
        cooldowns = self._cooldowns(state)

        if outcome == "ok":
            native = session.get("provider") == "ollama-native"
            before = None
            if native:
                from granada_native_worker import read_source, digest, context_digests, assert_worktree_scope, target_digests
                targets = [item["native_target"], *item.get("native_extra_targets", [])]
                try:
                    if session.get("base_sha"):
                        assert_worktree_scope(session["worktree"], targets,
                                              item.get("native_base_sha") or session["base_sha"])
                    before = target_digests(session["worktree"], targets) if len(targets) > 1 else digest(read_source(session["worktree"], targets[0]))
                    refs_before = context_digests(session["worktree"], item.get("context") or [], targets)
                except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
                    note = f"native output rejected: {error}"
                    queue_module.touch(item, state="blocked", reason=note)
                    return note
            evidence, note = self._verify(item, session)
            if native:
                try:
                    after = target_digests(session["worktree"], targets) if len(targets) > 1 else digest(read_source(session["worktree"], targets[0]))
                    refs_after = context_digests(session["worktree"], item.get("context") or [], targets)
                    if session.get("base_sha"):
                        assert_worktree_scope(session["worktree"], targets,
                                              item.get("native_base_sha") or session["base_sha"])
                except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                    after = None
                    refs_after = None
                if before != after or refs_before != refs_after:
                    note = "native target changed during verification; manual review required"
                    queue_module.touch(item, state="blocked", reason=note)
                    return note
                if evidence == "unverified":
                    note = "native task requires successful verification"
                    queue_module.touch(item, state="blocked", reason=note)
                    return note
                if (evidence == "verify_failed"
                        and not (self.root / ".michelslab" / "standalone-granada.json").is_file()
                        and int(item.get("attempts", 0)) < int(item.get("max_attempts", 1))):
                    item["native_expected"] = before
                    item["native_feedback"] = native_diagnostic(re.sub(r"^verification failed \(rc=-?\d+\): ", "", note))
                    item["native_previous_model"] = session.get("model")
                    queue_module.requeue(item, note)
                    queue_module.touch(item, outcome="verify_failed")
                    self._record("native.repair_queued", task=item["id"], attempt=item["attempts"])
                    return note + "; repair queued"
            if evidence == "verified":
                if native and item.get("native_target") == "desktop/src/FoamLensDesktop/frontend/v34-hd-photo-annotations.js":
                    markers = {"PHOTO_PROVENANCE=model-assisted": "model-assisted",
                               "PHOTO_PROVENANCE=reviewed-reference": "reviewed-reference fallback (not model success)"}
                    for marker, label in markers.items():
                        if marker in (result.stdout or "").splitlines():
                            note += "; provenance: " + label
                            item["candidate_provenance"] = label
                            break
                queue_module.touch(item, state="done", reason=note, outcome="ok")
                if self._close_claim(item, session, action="complete", outcome=note,
                                     evidence="verified", validations=[note]):
                    self._bump("completed", state=state)
                return note
            if evidence == "verify_failed":
                queue_module.touch(item, state="blocked", reason=note, outcome="ok")
                self._close_claim(item, session, action="release", outcome=note,
                                  evidence="inferred", blockers=[note])
                return note
            queue_module.touch(item, state="blocked", reason=note, outcome="unverified")
            # No verified output: keep the reservation for review.
            return note

        reason = _outcome_reason(outcome, result)
        if session.get("provider") == "ollama-native":
            item["native_previous_model"] = session.get("model")
        if outcome == "quota_exhausted":
            # A generic quota error cannot establish model-only scope.
            # Do not burn the same account's remaining models on retries.
            self._cool_provider(state, result.provider, now, reason)
            self._bump("quota_events", state=state)
            self._record(
                "provider.cooldown",
                provider=result.provider,
                model=result.model,
                scope="provider_quota",
                reason=reason,
            )
        elif outcome == "unavailable":
            self._cool_model(state, session, now, reason)
            self._record(
                "provider.cooldown",
                provider=result.provider,
                model=result.model,
                scope="model",
                reason=reason,
            )
        elif outcome == "resource_exhausted":
            until = _plus(now, min(int(session.get("ram_mb") or 0) and 300 or 120, 600))
            cooldowns.setdefault("ram", {})["until"] = until
            cooldowns["ram"]["reason"] = reason
            self._record(
                "provider.cooldown",
                provider=result.provider,
                model=result.model,
                scope="ram",
                reason=reason,
                until=until,
            )
        elif session.get("provider") == "ollama-native":
            self._cool_model(state, session, now, reason)
        else:
            self._cool_provider(state, result.provider, now, reason)

        save_state(self.root, self.config, state)

        attempts = int(item.get("attempts", 0))
        limit = int(item.get("max_attempts", self.engine_config.get("attempt_limit", 3)))
        # The standalone incident recovery policy requires a human review
        # after any provider failure. Expiring a cooldown is not permission
        # to automatically relaunch a failed task.
        if (self.root / ".michelslab" / "standalone-granada.json").is_file():
            note = reason + "; automatic retry disabled pending incident review"
            queue_module.touch(item, state="blocked", reason=note, outcome=outcome)
            self._close_claim(item, session, action="release", outcome=note,
                              evidence="blocked", blockers=[note])
            return note
        if attempts >= limit:
            queue_module.touch(item, state="failed", reason=reason, outcome=outcome)
            dependents = queue_module.block_dependents(queue_doc, item["id"], reason)
            if dependents:
                self._record("queue.dependents_blocked", task=item["id"], tasks=dependents)
            self._close_claim(item, session, action="release", outcome=reason,
                              evidence="blocked", blockers=[reason])
        else:
            queue_module.requeue(item, reason)
            queue_module.touch(item, outcome=outcome)
            self._close_claim(item, session, action="release", outcome=reason,
                              evidence="blocked", blockers=[reason])
        return reason

    def _cool_model(self, state: dict, session, now, reason: str) -> None:
        cooldowns = self._cooldowns(state)
        provider = session.get("provider", "")
        model_id = session.get("model", "")
        until = _plus(now, self._provider_cooldown(provider))
        models = cooldowns.setdefault("models", {}).setdefault(provider, {})
        models[model_id] = {"until": until, "reason": reason}
        adapter = self._adapter(provider)
        if adapter is not None:
            remaining = [
                model["id"]
                for model in adapter.models
                if not providers_module.is_cooled(models.get(model["id"]), now)
            ]
            if not remaining:
                self._cool_provider(state, provider, now, reason, until=until)

    def _cool_provider(self, state: dict, provider: str, now, reason: str,
                       until: str | None = None) -> None:
        stamp = until or _plus(now, self._provider_cooldown(provider))
        self._cooldowns(state).setdefault("providers", {})[provider] = {"until": stamp, "reason": reason}
        self._bump("rotations", state=state)

    def _provider_cooldown(self, provider: str) -> int:
        adapter = self._adapter(provider)
        return adapter.cooldown if adapter else 600

    def _adapter(self, name: str):
        return next((a for a in self.adapters if a.name == name), None)

    def _verify(self, item: dict, session) -> tuple[str, str]:
        command = item.get("verify_command")
        if not command:
            head = dispatch_module.worktree_state(Path(session["worktree"]))
            return "unverified", f"provider reported success at {head.get('head')} (no verification command)"
        worktree = Path(session["worktree"])
        try:
            completed = quiet_process.run(
                command,
                cwd=str(worktree),
                capture_output=True,
                text=True, encoding="utf-8", errors="replace",
                timeout=900,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return "verify_failed", f"verification could not run: {error}"
        raw_output = (completed.stdout or "") + (completed.stderr or "")
        if session.get("provider") == "ollama-native":
            output = native_diagnostic(raw_output)
        else:
            output = redact(clip(raw_output, 2000))
        if completed.returncode == 0:
            if session.get("provider") == "ollama-native":
                from granada_photo_validation import TARGET, check
                if item.get("native_target") == TARGET:
                    from granada_native_worker import read_source
                    try:
                        failed = check(read_source(worktree, TARGET).decode("utf-8"))
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                        return "verify_failed", "trusted photo verifier unavailable or rejected source"
                    if failed:
                        return "verify_failed", "photo contract failed: " + ",".join(failed)
                    return "verified", "verification passed: node --check + photo contract 12/12"
            return "verified", f"verification passed: {' '.join(command)}"
        return "verify_failed", f"verification failed (rc={completed.returncode}): {output}"

    def _close_claim(self, item, session, *, action: str, outcome: str, evidence: str,
                     validations=None, blockers=None) -> bool:
        tracked = item.get("tracked_task_id") or session.get("tracked_task_id")
        owner = session.get("claim_owner") or item.get("claim_owner")
        if not tracked:
            return True
        if not owner:
            queue_module.touch(item, state="blocked", reason="missing claim owner; review required")
            return False
        if action == "complete":
            result = self.reservation.complete(
                tracked, owner=owner, outcome=outcome, evidence=evidence,
                validations=validations, commits=_commits(session),
            )
        else:
            result = self.reservation.release(
                tracked, owner=owner, outcome=outcome, evidence=evidence,
                blockers=blockers,
            )
        sessions_module.update(
            self.root, self.config, session["id"], claim_close=f"rc={result.returncode}"
        )
        if not result.ok:
            queue_module.touch(item, state="blocked", outcome="claim_review",
                               reason="reservation closure failed; preserve claim and worktree")
            return False
        return True

    # -- heartbeat -----------------------------------------------------------
    def heartbeat(self) -> dict:
        interval = int(self.engine_config.get("heartbeat_seconds", 60))
        now = self.clock()
        refreshed = 0
        queue_doc = queue_module.load(self.root, self.config)
        for session in self._running_sessions():
            tracked = session.get("tracked_task_id")
            if not tracked:
                continue
            previous = _parse(self.last_heartbeat.get(tracked, session.get("started_at", iso())))
            if (now - previous).total_seconds() < interval:
                continue
            # Rate-limit attempts, not only successes. A failed reservation
            # renewal must never create a new CLI process on each engine tick.
            self.last_heartbeat[tracked] = now.isoformat()
            result = self.reservation.heartbeat(tracked, owner=session.get("claim_owner", self.owner))
            if result.ok:
                refreshed += 1
        queue_doc_counts = queue_module.counts(queue_doc)
        return {"heartbeats": refreshed, "queue": queue_doc_counts}

    # -- shutdown -------------------------------------------------------------
    def finalize(self) -> dict:
        interrupted = self._suspend_running("engine stopped")
        # Finalize reports the published queue, not the pre-interruption
        # snapshot (which may still show the worker as running).
        queue_doc = queue_module.load(self.root, self.config)
        state = self.state
        state.update(
            mode="stopped",
            pid=None,
            last_reason="run loop finished",
        )
        save_state(self.root, self.config, state)
        counts = queue_module.counts(queue_doc)
        work=self._work_status()
        self._record("engine.stopped", queue=counts,work_status=work)
        return {"queue": counts, "interrupted": interrupted,"work_status":work}


def finalize_offline(root: Path, config: dict, *, reservation=None) -> dict:
    """Close everything when no engine process is alive (crash or kill)."""
    engine = Engine(root, config, reservation=reservation)
    recovered = engine.recover_interrupted()
    engine._suspend_running("engine finalized offline")
    state = load_state(root, config)
    state.update(mode="stopped", pid=None, last_reason="finalized by CLI without a live engine")
    save_state(root, config, state)
    counts = queue_module.counts(queue_module.load(root, config))
    engine._record("engine.stopped", queue=counts, offline=True,
                   recovered=[s["id"] for s in recovered])
    return {"queue": counts, "recovered": [s["id"] for s in recovered]}


def _plus(moment, seconds: int):
    from datetime import timedelta

    return (moment + timedelta(seconds=int(seconds))).astimezone().replace(microsecond=0).isoformat()


def _parse(value: str):
    from .util import parse_iso

    try:
        return parse_iso(value)
    except (ValueError, TypeError):
        return utc_now()


def _outcome_reason(outcome: str, result: providers_module.RunResult) -> str:
    text = redact(result.spawn_error or result.combined, 600)
    return f"{outcome} from {result.provider}/{result.model}: {clip(text, 300)}"


def _commits(session) -> list[str]:
    """Report a real commit only when the worktree HEAD advanced."""
    worktree = session.get("worktree")
    base = session.get("base_sha")
    if not worktree:
        return []
    state = dispatch_module.worktree_state(Path(worktree))
    head = state.get("head")
    return [head] if head and base and head != base else []


def native_diagnostic(output: str) -> str:
    """Preserve exception messages before clipping repetitive traceback paths."""
    clean = redact(output)
    lines = clean.splitlines()
    errors = list(dict.fromkeys(line.strip() for line in lines
        if re.match(r"^\s*[A-Za-z_][\w.]*(?:Error|Exception|Interrupt):", line)))
    if not errors:
        return clean[-1000:]
    summary = "\n".join(errors)[:650]
    return (summary + "\n" + clean[-(1000 - len(summary) - 1):])[:1000]
