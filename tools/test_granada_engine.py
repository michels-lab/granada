#!/usr/bin/env python3
"""Deterministic tests for the Granada Engine.

No network, no paid services, no real AI provider and no mutation of the real
coordination ledger: every test runs against a disposable root that carries its
own copy of the reused infrastructure (`tools/orca_worktree.py` from PR #115 and
`tools/manage_task_claims.py` from the master claims contract).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from granada_engine import config as config_module  # noqa: E402
from granada_engine import engine as engine_module  # noqa: E402
from granada_engine import providers as providers_module  # noqa: E402
from granada_engine import queue as queue_module  # noqa: E402
from granada_engine import resources  # noqa: E402
from granada_engine import sessions as sessions_module  # noqa: E402
from granada_engine import cli as cli_module  # noqa: E402
from granada_engine.dispatch import create_worktree, worktree_state  # noqa: E402
from granada_engine.providers import (  # noqa: E402
    ProviderAdapter,
    RunResult,
    choose,
    classify,
    put_cool,
)
from granada_engine.store import EngineLock, LockHeldError  # noqa: E402
from granada_engine.util import iso, pid_alive, redact, utc_now  # noqa: E402

STUB_SUCCESS = """
import sys, pathlib
pathlib.Path("WORKED.txt").write_text("done by " + sys.argv[1], encoding="utf-8")
print("stub completed work in " + str(pathlib.Path.cwd()))
"""

STUB_QUOTA = """
import sys
print("Error: 429 Too Many Requests - you have reached your usage limit", file=sys.stderr)
sys.exit(1)
"""

STUB_UNAVAILABLE = """
import sys
print("Error: model 'missing-model' not found", file=sys.stderr)
sys.exit(1)
"""

STUB_SLOW = """
import pathlib, sys, time
pathlib.Path("STARTED.txt").write_text("started", encoding="utf-8")
time.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else 30)
pathlib.Path("WORKED.txt").write_text("done", encoding="utf-8")
print("slow work finished")
"""

VERIFY_EXISTS = [
    sys.executable,
    "-c",
    "import os,sys; sys.exit(0 if os.path.exists('WORKED.txt') else 1)",
]


def git(directory: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(directory), *args], text=True
    ).strip()


class StubAdapter(ProviderAdapter):
    """Local provider stand-in: runs a tiny script instead of a model."""

    def __init__(self, spec, root, config, body: str):
        super().__init__(spec, root, config)
        self.name = spec["name"]
        self.body = body

    def build_command(self, model_id: str, prompt: str) -> list[str]:
        script = self.root / f"stub_{self.name}_{abs(hash(model_id))}.py"
        script.write_text(self.body, encoding="utf-8")
        return [sys.executable, str(script), model_id]


def spec(name, *, enabled=True, models=None, local=False, cooldown=1, timeout=60, ram=None):
    entries = models or [{"id": "default", "local": local, "ram_mb": 0 if ram is None else ram}]
    return {
        "name": name,
        "enabled": enabled,
        "command": [sys.executable],
        "cost_model": "free",
        "local": local,
        "cooldown_seconds": cooldown,
        "timeout_seconds": timeout,
        "reuse_granada_worker": False,
        "models": entries,
    }


class Fixture:
    """Disposable repository root with the reused infrastructure copied in."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "tools").mkdir(parents=True)
        for name in (
            "orca_worktree.py",
            "manage_task_claims.py",
            "manage_task_handoffs.py",
            "agent_orchestrator.py",
            "parallel_agent_planner.py",
        ):
            shutil.copy(ROOT / "tools" / name, self.root / "tools" / name)
        (self.root / ".michelslab").mkdir()
        (self.root / "reports").mkdir()
        (self.root / ".michelslab" / "task-claims.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "stale_after_hours": 12,
                    "claims": {},
                    "history": [],
                }
            ),
            encoding="utf-8",
        )
        (self.root / ".michelslab" / "task-handoffs.json").write_text(
            json.dumps({"version": 1, "latest": {}, "history": []}), encoding="utf-8"
        )
        (self.root / ".michelslab" / "agent-registry.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "authority_repository": "Michel-Software-Standards",
                    "agents": {},
                }
            ),
            encoding="utf-8",
        )
        self.state = self.root / "state"
        self.jobs = self.root / "jobs"
        self.source = self.root / "source"
        self.source.mkdir()
        git(self.source, "init", "-b", "main")
        git(self.source, "config", "user.email", "engine-test@example.org")
        git(self.source, "config", "user.name", "Granada Engine Test")
        git(self.source, "config", "commit.gpgsign", "false")
        (self.source / "base.txt").write_text("base\n", encoding="utf-8")
        git(self.source, "add", "base.txt")
        git(self.source, "commit", "-m", "base")
        self.base = git(self.source, "rev-parse", "HEAD")
        (self.root / "reports" / "action-queue.json").write_text(
            json.dumps(
                {
                    "version": 7,
                    "items": [
                        {
                            "id": "tracked-task",
                            "title": "Tracked fixture task",
                            "repository": "acme/Demo",
                            "priority": "P1",
                            "execution": "ready",
                            "claim_status": "unclaimed",
                            "capability": "governance",
                            "recommended_agent": "app-maintainer",
                            "evidence": "fixture",
                            "next_action": "fixture next action",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.write_config({"version": 1})

    # -- configuration ----------------------------------------------------
    def write_config(self, document: dict) -> Path:
        directory = self.root / ".michelslab" / "granada-engine"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "config.json"
        path.write_text(json.dumps(document, indent=2), encoding="utf-8")
        return path

    def configure(self, providers: list[dict], **extra) -> dict:
        document = {
            "version": 1,
            "state_dir": str(self.state),
            "worktree_root": str(self.jobs),
            "engine": {
                "owner": "granada-engine",
                "max_developers": 2,
                "max_local_models": 1,
                "tick_seconds": 0.1,
                "heartbeat_seconds": 60,
                "attempt_limit": 3,
                "session_timeout_seconds": 30,
                "ram": {"reserved_mb": 64, "max_committed_mb": 8192},
            },
            "providers": providers,
            "repositories": {"acme/Demo": str(self.source)},
            "github": {"publish": "off", "issue": None},
        }
        document.update(extra)
        self.write_config(document)
        return config_module.load(self.root)

    def cleanup(self):
        self.tmp.cleanup()


def make_item(item_id="block-1", **kwargs):
    defaults = dict(
        item_id=item_id,
        title=item_id,
        repository="acme/Demo",
        brief="Write WORKED.txt to prove you ran.",
        branch=f"granada/{item_id}",
        priority="P1",
    )
    defaults.update(kwargs)
    return queue_module.make_item(**defaults)


# --------------------------------------------------------------------------- #
class ConfigGuards(unittest.TestCase):
    def test_dispatch_examination_budget_is_bounded_and_strict(self):
        for invalid in (0,129,True,1.5,"16"):
            cfg=config_module.default_config()
            cfg["engine"]["max_dispatch_checks_per_tick"]=invalid
            self.assertTrue(any("max_dispatch_checks_per_tick" in e
                                for e in config_module.validate(cfg)))
        for valid in (1,16,128):
            cfg=config_module.default_config()
            cfg["engine"]["max_dispatch_checks_per_tick"]=valid
            self.assertEqual(config_module.validate(cfg),[])

    def test_default_configuration_is_valid(self):
        self.assertEqual(config_module.validate(config_module.default_config()), [])

    def test_paid_provider_is_rejected(self):
        document = config_module.default_config()
        document["providers"][0]["cost_model"] = "paid"
        errors = config_module.validate(document)
        self.assertTrue(any("paid services are forbidden" in error for error in errors), errors)

    def test_more_than_two_developers_is_rejected(self):
        document = config_module.default_config()
        document["engine"]["max_developers"] = 3
        errors = config_module.validate(document)
        self.assertTrue(any("two simultaneous developers" in error for error in errors), errors)

    def test_more_than_one_local_model_is_rejected(self):
        document = config_module.default_config()
        document["engine"]["max_local_models"] = 2
        errors = config_module.validate(document)
        self.assertTrue(any("max_local_models" in error for error in errors), errors)

    def test_unknown_adapter_is_rejected(self):
        document = config_module.default_config()
        document["providers"][1]["name"] = "some-new-vendor"
        errors = config_module.validate(document)
        self.assertTrue(any("no adapter" in error for error in errors), errors)

    def test_missing_explicit_config_fails_closed(self):
        with self.assertRaises(config_module.ConfigError):
            config_module.load(ROOT, Path(__file__).parent / "does-not-exist.json")


# --------------------------------------------------------------------------- #
class QueuePersistence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = {
            "state_dir": ".michelslab/granada-engine",
            "providers": [],
            "engine": {},
            "github": {},
            "repositories": {},
            "version": 1,
            "worktree_root": "jobs",
        }

    def test_roundtrip_survives_process_restart(self):
        doc = queue_module.load(self.root, self.config)
        queue_module.add(doc, make_item("persisted", priority="P0"))
        queue_module.save(self.root, self.config, doc)
        reloaded = queue_module.load(self.root, self.config)
        self.assertEqual(reloaded["items"][0]["id"], "persisted")
        self.assertEqual(reloaded["items"][0]["state"], "pending")
        self.assertEqual(queue_module.counts(reloaded)["pending"], 1)

    def test_stale_snapshot_cannot_restore_old_running_identity(self):
        doc=queue_module.load(self.root,self.config)
        queue_module.add(doc,make_item("one"))
        queue_module.save(self.root,self.config,doc)
        stale=queue_module.load(self.root,self.config)
        doc["items"][0].update(state="running",session_id="new-owner")
        queue_module.save(self.root,self.config,doc)
        stale["items"][0]["state"]="done"
        with self.assertRaisesRegex(queue_module.QueueError,"stale queue"):
            queue_module.save(self.root,self.config,stale)
        self.assertEqual(queue_module.load(self.root,self.config)["items"][0]["session_id"],"new-owner")

    def test_persisted_duplicate_cycle_and_fingerprint_hold(self):
        doc=queue_module.load(self.root,self.config)
        queue_module.add(doc,make_item("one"))
        queue_module.add(doc,make_item("two"))
        queue_module.save(self.root,self.config,doc)
        path=queue_module.path(self.root,self.config)
        good=json.loads(path.read_bytes())
        import copy
        for case in ("duplicate","cycle","fingerprint"):
            invalid=copy.deepcopy(good)
            if case=="duplicate":
                invalid["items"].append(invalid["items"][0])
            elif case=="cycle":
                invalid["items"][0]["depends_on"]=["two"]
                invalid["items"][1]["depends_on"]=["one"]
            else:
                invalid["items"][0]["fingerprint"]="forged"
            raw=json.dumps(invalid).encode()
            path.write_bytes(raw)
            with self.assertRaises(queue_module.QueueError):
                queue_module.load(self.root,self.config)
            self.assertEqual(path.read_bytes(),raw)

    def test_repeated_save_keeps_concurrent_append_and_baseline(self):
        doc=queue_module.load(self.root,self.config)
        one=make_item("one")
        queue_module.add(doc,one)
        queue_module.save(self.root,self.config,doc)
        queue_module.append_items(self.root,self.config,[make_item("two")])
        one["last_reason"]="first"
        queue_module.save(self.root,self.config,doc)
        one["last_reason"]="second"
        queue_module.save(self.root,self.config,doc)
        reloaded=queue_module.load(self.root,self.config)
        self.assertEqual(len(reloaded["items"]),2)
        self.assertEqual(reloaded["items"][0]["last_reason"],"second")

    def test_duplicate_ids_are_rejected(self):
        doc = queue_module.load(self.root, self.config)
        queue_module.add(doc, make_item("dup"))
        with self.assertRaises(queue_module.QueueError):
            queue_module.add(doc, make_item("dup"))

    def test_priority_ordering_and_requeue(self):
        doc = queue_module.load(self.root, self.config)
        queue_module.add(doc, make_item("p3", priority="P3"))
        queue_module.add(doc, make_item("p0", priority="P0"))
        queue_module.add(doc, make_item("p2", priority="P2"))
        ordered = [item["id"] for item in queue_module.pending(doc)]
        self.assertEqual(ordered, ["p0", "p2", "p3"])
        target = queue_module.get(doc, "p0")
        target.update(provider="codex", model="default", session_id="s1", attempts=1)
        queue_module.requeue(target, "quota exhausted")
        self.assertEqual(target["state"], "pending")
        self.assertIsNone(target["provider"])
        self.assertIsNone(target["session_id"])
        self.assertEqual(target["last_reason"], "quota exhausted")

    def test_terminal_states_are_not_pending(self):
        doc = queue_module.load(self.root, self.config)
        for state in ("done", "failed", "cancelled", "blocked", "running"):
            item = make_item(f"item-{state}")
            queue_module.add(doc, item)
            queue_module.touch(item, state=state)
        self.assertEqual(queue_module.pending(doc), [])
        counts = queue_module.counts(doc)
        for state in ("done", "failed", "cancelled", "blocked", "running"):
            self.assertEqual(counts[state], 1, state)


# --------------------------------------------------------------------------- #
class QuotaClassification(unittest.TestCase):
    def check(self, text, returncode, expected):
        result = RunResult(provider="codex", model="default", returncode=returncode, stdout=text)
        self.assertEqual(classify(result), expected, f"{text!r} rc={returncode}")

    def test_quota_patterns(self):
        samples = [
            "Error: 429 Too Many Requests",
            "you have reached your usage limit",
            "quota exceeded for this billing period",
            "insufficient_quota: add credits",
            "rate_limit_exceeded, retry later",
            "RESOURCE_EXHAUSTED: too many requests",
            "Too Many Requests - daily request limit",
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                self.check(sample, 1, "quota_exhausted")

    def test_ram_and_unavailable_patterns(self):
        self.check("RuntimeError: out of memory while allocating", 1, "resource_exhausted")
        self.check("Error: model 'x' not found", 1, "unavailable")
        self.check("connection refused 127.0.0.1:11434", 1, "unavailable")

    def test_plain_error_timeout_and_empty(self):
        self.check("Traceback: something broke", 1, "error")
        self.check("useful output", 0, "ok")
        spawn = RunResult(provider="p", model="m", returncode=None, spawn_error="ENOENT")
        self.assertEqual(classify(spawn), "spawn_error")
        self.check("", 0, "empty")
        result = RunResult(provider="codex", model="m", returncode=None, timed_out=True)
        self.assertEqual(classify(result), "timeout")

    def test_missing_or_boolean_exit_never_certifies_success(self):
        for code in (None,False,True,0.0,"0"):
            self.check("useful output",code,"error")

    def test_quota_wins_over_other_patterns(self):
        self.check("429 rate limit and also connection refused", 1, "quota_exhausted")


# --------------------------------------------------------------------------- #
class Rotation(unittest.TestCase):
    def adapters(self):
        config = config_module.default_config()
        config["providers"] = [
            spec("codex", cooldown=1),
            spec(
                "opencode",
                cooldown=1,
                models=[
                    {"id": "free-a", "local": False, "ram_mb": 0},
                    {"id": "free-b", "local": False, "ram_mb": 0},
                ],
            ),
            spec("ollama", local=True, cooldown=1, ram=4096),
        ]
        return providers_module.build_adapters(config, ROOT)

    def test_cooling_down_is_respected(self):
        adapters = self.adapters()
        now = utc_now()
        cooldowns: dict = {}
        put_cool(cooldowns, "providers", "codex", iso(now + timedelta(seconds=60)), "quota")
        chosen = choose(adapters, cooldowns, now)
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen[0].name, "opencode")

    def test_model_rotation_inside_one_provider(self):
        adapters = self.adapters()
        now = utc_now()
        cooldowns: dict = {"models": {}}
        put_cool(cooldowns, "providers", "codex", iso(now + timedelta(seconds=60)), "quota")
        cooldowns["models"]["opencode"] = {
            "free-a": {"until": iso(now + timedelta(seconds=60)), "reason": "quota"},
        }
        chosen = choose(adapters, cooldowns, now)
        self.assertEqual(chosen[0].name, "opencode")
        self.assertEqual(chosen[1]["id"], "free-b")

    def test_all_models_cooled_moves_to_next_provider(self):
        adapters = self.adapters()
        now = utc_now()
        cooldowns: dict = {
            "models": {
                "codex": {"default": {"until": iso(now + timedelta(seconds=60)), "reason": "quota"}},
                "opencode": {
                    "free-a": {"until": iso(now + timedelta(seconds=60)), "reason": "quota"},
                    "free-b": {"until": iso(now + timedelta(seconds=60)), "reason": "quota"},
                },
            },
            "providers": {},
        }
        chosen = choose(adapters, cooldowns, now)
        self.assertEqual(chosen[0].name, "ollama")

    def test_expired_cooldown_is_ignored(self):
        adapters = self.adapters()
        now = utc_now()
        cooldowns: dict = {}
        put_cool(cooldowns, "providers", "codex", iso(now - timedelta(seconds=5)), "old")
        chosen = choose(adapters, cooldowns, now)
        self.assertEqual(chosen[0].name, "codex")

    def test_ram_cooldown_skips_local_models(self):
        adapters = self.adapters()
        now = utc_now()
        cooldowns: dict = {
            "providers": {
                "codex": {"until": iso(now + timedelta(seconds=60)), "reason": "quota"},
                "opencode": {"until": iso(now + timedelta(seconds=60)), "reason": "quota"},
            },
            "models": {},
        }
        self.assertIsNone(choose(adapters, cooldowns, now, skip_local=True))
        self.assertEqual(choose(adapters, cooldowns, now)[0].name, "ollama")


# --------------------------------------------------------------------------- #
class AdmissionLimits(unittest.TestCase):
    def probe(self, available=4096):
        return resources.MemoryInfo(15804, available, "fixture", iso())

    def test_max_two_developers(self):
        sessions = [
            {"state": "running", "pid": os.getpid(), "local": False, "ram_mb": 100}
            for _ in range(2)
        ]
        admission = resources.admission(
            sessions, max_developers=2, max_local_models=1, ram_mb=0, local=False,
            reserved_mb=0, max_committed_mb=8192, info=self.probe(),
        )
        self.assertFalse(admission.allowed)
        self.assertIn("developer slots 2/2", admission.reason)

    def test_single_local_model_slot(self):
        sessions = [
            {"state": "running", "pid": os.getpid(), "local": True, "ram_mb": 4096}
        ]
        blocked = resources.admission(
            sessions, max_developers=2, max_local_models=1, ram_mb=4096, local=True,
            reserved_mb=64, max_committed_mb=8192, info=self.probe(),
        )
        self.assertFalse(blocked.allowed)
        self.assertIn("local model slots 1/1", blocked.reason)
        allowed = resources.admission(
            sessions, max_developers=2, max_local_models=1, ram_mb=100, local=False,
            reserved_mb=64, max_committed_mb=8192, info=self.probe(),
        )
        self.assertTrue(allowed.allowed, allowed.reason)

    def test_free_ram_gate(self):
        blocked = resources.admission(
            [], max_developers=2, max_local_models=1, ram_mb=4096, local=True,
            reserved_mb=512, max_committed_mb=8192, info=self.probe(available=1024),
        )
        self.assertFalse(blocked.allowed)
        self.assertIn("below the 4096 MB", blocked.reason)
        allowed = resources.admission(
            [], max_developers=2, max_local_models=1, ram_mb=4096, local=True,
            reserved_mb=512, max_committed_mb=8192, info=self.probe(available=6144),
        )
        self.assertTrue(allowed.allowed, allowed.reason)

    def test_unknown_ram_fails_closed_for_local_models_only(self):
        unknown = self.probe(available=None)
        local = resources.admission(
            [], max_developers=2, max_local_models=1, ram_mb=4096, local=True,
            reserved_mb=512, max_committed_mb=8192, info=unknown,
        )
        self.assertFalse(local.allowed)
        self.assertIn("fail closed", local.reason)
        remote = resources.admission(
            [], max_developers=2, max_local_models=1, ram_mb=0, local=False,
            reserved_mb=512, max_committed_mb=8192, info=unknown,
        )
        self.assertTrue(remote.allowed, remote.reason)

    def test_committed_ceiling(self):
        sessions = [{"state": "running", "pid": os.getpid(), "local": False, "ram_mb": 7000}]
        admission = resources.admission(
            sessions, max_developers=2, max_local_models=1, ram_mb=2000, local=False,
            reserved_mb=0, max_committed_mb=8192, info=self.probe(),
        )
        self.assertFalse(admission.allowed)
        self.assertIn("ceiling", admission.reason)

    def test_real_memory_probe_returns_values(self):
        info = resources.memory()
        self.assertGreaterEqual(info.total_mb, 0)
        self.assertTrue(info.source)


# --------------------------------------------------------------------------- #
class StoreAndRedaction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_lock_rejects_live_owner_and_reclaims_dead_owner(self):
        lock = EngineLock(self.root / "engine.lock")
        lock.acquire()
        with self.assertRaises(LockHeldError):
            EngineLock(self.root / "engine.lock").acquire()
        lock.release()
        self.assertFalse((self.root / "engine.lock").exists())

        # Dead owner: a pid that cannot exist.
        (self.root / "engine.lock").write_text(
            json.dumps({"pid": 4_000_000_000, "started_at": iso()}), encoding="utf-8"
        )
        second = EngineLock(self.root / "engine.lock")
        second.acquire()
        second.release()

    def test_redaction_removes_credentials(self):
        text = "token gho_012345678901234567890123456789012345 and Bearer abc123"
        cleaned = redact(text)
        self.assertNotIn("gho_012345678901234567890123456789012345", cleaned)
        self.assertIn("[REDACTED]", cleaned)

    def test_engine_state_defaults(self):
        state = engine_module.load_state(self.root, config_module.default_config())
        self.assertEqual(state["mode"], "stopped")
        self.assertFalse(engine_module.engine_running(self.root, config_module.default_config()))


# --------------------------------------------------------------------------- #
class SessionRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = {
            "state_dir": str(self.root / "state"),
            "providers": [],
            "engine": {},
            "github": {},
            "repositories": {},
            "version": 1,
            "worktree_root": str(self.root / "jobs"),
        }

    def test_dead_worker_is_journalled_as_interrupted(self):
        worktree = self.root / "jobs" / "block"
        worktree.mkdir(parents=True)
        (worktree / "keep.txt").write_text("preserved", encoding="utf-8")
        session = {
            "id": "block-x",
            "task_id": "block-1",
            "state": "running",
            "engine_pid": 4_000_000_001,
            "pid": 4_000_000_002,
            "worktree": str(worktree),
            "started_at": iso(),
        }
        sessions_module.save(self.root, self.config, session)
        recovered = sessions_module.recover(self.root, self.config, current_pid=os.getpid())
        self.assertEqual([s["id"] for s in recovered], ["block-x"])
        self.assertEqual(recovered[0]["state"], "interrupted")
        self.assertEqual(recovered[0]["outcome"], "interrupted")
        self.assertEqual((worktree / "keep.txt").read_text(encoding="utf-8"), "preserved")
        self.assertEqual(sessions_module.recover(self.root, self.config, current_pid=os.getpid()), [])

    def test_own_live_worker_is_left_alone(self):
        session = {
            "id": "live",
            "task_id": "block-1",
            "state": "running",
            "engine_pid": os.getpid(),
            "pid": os.getpid(),
            "started_at": iso(),
        }
        sessions_module.save(self.root, self.config, session)
        self.assertEqual(sessions_module.recover(self.root, self.config, current_pid=os.getpid()), [])


# --------------------------------------------------------------------------- #
class ClaimsIntegration(unittest.TestCase):
    """Exercise the real tools/manage_task_claims.py inside a disposable root."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.reservation = engine_module.Engine(
            self.fixture.root, config_module.load(self.fixture.root)
        ).reservation

    def test_claim_heartbeat_complete(self):
        result = self.reservation.claim(
            "tracked-task",
            owner="granada-engine-codex",
            role="codex",
            branch="granada/tracked-task",
            source="automation",
        )
        self.assertTrue(result.ok, result.output)
        self.assertIn("ACTIVE", self.reservation.status("tracked-task").output)

        beat = self.reservation.heartbeat("tracked-task", owner="granada-engine-codex")
        self.assertTrue(beat.ok, beat.output)

        done = self.reservation.complete(
            "tracked-task",
            owner="granada-engine-codex",
            outcome="fixture completed",
            evidence="verified",
            validations=["python -m unittest (fixture)"],
        )
        self.assertTrue(done.ok, done.output)
        ledger = json.loads(
            (self.fixture.root / ".michelslab" / "task-claims.json").read_text(encoding="utf-8")
        )
        self.assertEqual(ledger["claims"], {})
        self.assertEqual(ledger["history"][-1]["status"], "completed")
        handoffs = json.loads(
            (self.fixture.root / ".michelslab" / "task-handoffs.json").read_text(encoding="utf-8")
        )
        self.assertTrue(handoffs["history"])
        self.assertIn("tracked-task", handoffs["latest"])

    def test_foreign_owner_cannot_close_the_claim(self):
        self.reservation.claim(
            "tracked-task", owner="other-agent", role="codex", branch="b", source="automation"
        )
        refused = self.reservation.complete(
            "tracked-task",
            owner="granada-engine-codex",
            outcome="not mine",
            evidence="inferred",
        )
        self.assertFalse(refused.ok)
        self.assertIn("refusing", refused.output)

    def test_real_repository_ledger_is_untouched(self):
        real = ROOT / ".michelslab" / "task-claims.json"
        before = real.read_bytes()
        self.reservation.claim(
            "tracked-task", owner="granada-engine-codex", role="codex",
            branch="b", source="automation",
        )
        self.assertEqual(before, real.read_bytes())


# --------------------------------------------------------------------------- #
class EngineDispatch(unittest.TestCase):
    """End-to-end dispatch with a stub provider and a real isolated worktree."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)

    def build(self, providers, body=STUB_SUCCESS, verify=True):
        config = self.fixture.configure(providers)
        adapters = [StubAdapter(p, self.fixture.root, config, body) for p in providers]
        engine = engine_module.Engine(self.fixture.root, config, adapters=adapters)
        doc = queue_module.load(self.fixture.root, config)
        item = make_item("block-1", verify_command=VERIFY_EXISTS if verify else None)
        queue_module.add(doc, item)
        queue_module.save(self.fixture.root, config, doc)
        return engine, config, doc

    def run_to_idle(self, engine, config, ticks=12):
        for _ in range(ticks):
            engine.tick()
            doc = queue_module.load(self.fixture.root, config)
            states = [i["state"] for i in doc["items"]]
            if not queue_module.pending(doc) and "running" not in states:
                break
            time.sleep(0.05)

    def test_concurrent_enqueue_survives_coordinator_save(self):
        engine, config, stale = self.build([spec("codex")])
        queue_module.append_items(engine.root, config, [make_item("new-task")])
        queue_module.save(engine.root, config, stale)
        self.assertIsNotNone(queue_module.get(queue_module.load(engine.root, config), "new-task"))

    def test_single_remote_worker_slot(self):
        from types import SimpleNamespace
        engine, config, doc = self.build([spec("codex")])
        engine.adapters = [
            SimpleNamespace(name="opencode-lab"),
            SimpleNamespace(name="opencode"),
        ]
        self.assertEqual(len(engine._eligible_adapters([])), 2)
        eligible = engine._eligible_adapters([
            {"provider": "opencode-lab", "state": "running"}
        ])
        self.assertEqual([a.name for a in eligible], ["opencode"])

    def test_native_routing_is_explicit_and_exclusive(self):
        from types import SimpleNamespace
        engine, config, doc = self.build([spec("codex")])
        engine.adapters = [
            SimpleNamespace(name="ollama-native"),
            SimpleNamespace(name="opencode-lab"),
            SimpleNamespace(name="opencode"),
        ]
        names = lambda adapters: [a.name for a in adapters]
        self.assertEqual(names(engine._eligible_adapters([], {"native_target": "a.py"})), ["ollama-native"])
        self.assertEqual(names(engine._eligible_adapters([])), ["opencode-lab", "opencode"])
        self.assertEqual(engine._eligible_adapters([{"provider": "opencode-lab"}], {"native_target": "a.py"}), [])
        self.assertEqual(names(engine._eligible_adapters([{"provider": "ollama-native"}])), ["opencode"])

    def test_native_diagnostic_preserves_root_cause(self):
        noisy = "Traceback\n" + ("long path " * 300) + "\nNameError: name 'rules' is not defined\n" + ("summary " * 300)
        result = engine_module.native_diagnostic(noisy)
        self.assertIn("NameError: name 'rules' is not defined", result)
        self.assertLessEqual(len(result), 1000)

    def test_native_generation_error_cools_only_failed_model(self):
        from unittest.mock import patch
        engine, config, doc = self.build([spec("codex")])
        item = queue_module.get(doc, "block-1")
        item.update(native_target="stats.py", attempts=1, max_attempts=3, state="running")
        session = {"provider": "ollama-native", "model": "deepseek"}
        result = RunResult("ollama-native", "deepseek", 1, stderr="invalid source")
        with patch.object(engine, "_cool_model") as cool_model, patch.object(engine, "_cool_provider") as cool_provider:
            engine._apply_outcome(session, item, "error", result, doc)
        cool_model.assert_called_once()
        cool_provider.assert_not_called()
        self.assertEqual(item["native_previous_model"], "deepseek")
        self.assertEqual(item["state"], "pending")

    def test_native_model_retry_prefers_another_model(self):
        from types import SimpleNamespace
        adapter = SimpleNamespace(name="ollama-native", enabled=True, spec={"cost_model":"free"},
            models=[{"id": "qwen"}, {"id": "deepseek"}])
        chosen = choose([adapter], {}, utc_now(), avoid_model="qwen")
        self.assertEqual(chosen[1]["id"], "deepseek")
        adapter.models = [{"id": "qwen"}]
        self.assertEqual(choose([adapter], {}, utc_now(), avoid_model="qwen")[1]["id"], "qwen")

    def test_native_batch_retry_preserves_all_target_digests(self):
        from unittest.mock import patch
        from granada_native_worker import target_digests
        engine, config, doc = self.build([spec("codex")])
        item = queue_module.get(doc, "block-1")
        item.update(native_target="a.py", native_extra_targets=["b.py"],
                    native_edit=True, attempts=1, max_attempts=3, state="running")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("a.py", "b.py"):
                (root / name).write_text("def f(): return 1\n", encoding="utf-8")
            session = {"provider": "ollama-native", "model": "qwen", "worktree": tmp}
            result = RunResult("ollama-native", "qwen", 0)
            with patch.object(engine, "_verify", return_value=("verify_failed", "expected 2")):
                engine._apply_outcome(session, item, "ok", result, doc)
            self.assertEqual(item["state"], "pending")
            self.assertEqual(item["native_expected"], target_digests(root, ["a.py", "b.py"]))
            item.update(attempts=2, state="running")
            def mutate(*args):
                (root / "b.py").write_text("def f(): return 7\n", encoding="utf-8")
                return "verified", "passed"
            with patch.object(engine, "_verify", side_effect=mutate):
                engine._apply_outcome(session, item, "ok", result, doc)
            self.assertEqual(item["state"], "blocked")

    def test_native_repair_is_bounded_and_preserves_preimage(self):
        from unittest.mock import patch
        from granada_native_worker import digest
        engine, config, doc = self.build([spec("codex")])
        item = queue_module.get(doc, "block-1")
        item.update(native_target="stats.py", attempts=1, max_attempts=2, state="running")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "stats.py"
            target.write_text("def f():\n    return 0\n", encoding="utf-8")
            session = {"provider": "ollama-native", "worktree": tmp}
            result = RunResult("ollama-native", "qwen", 0, stdout="wrote stats.py")
            with patch.object(engine, "_verify", return_value=("verify_failed", "expected 2")):
                engine._apply_outcome(session, item, "ok", result, doc)
                self.assertEqual(item["state"], "pending")
                self.assertEqual(item["native_expected"], digest(target.read_bytes()))
                self.assertIn("expected 2", item["native_feedback"])
                item.update(attempts=2, state="running")
                engine._apply_outcome(session, item, "ok", result, doc)
                self.assertEqual(item["state"], "blocked")

    def test_native_verification_detects_target_mutation(self):
        from unittest.mock import patch
        engine, config, doc = self.build([spec("codex")])
        item = queue_module.get(doc, "block-1")
        item.update(native_target="stats.py", attempts=1, max_attempts=2, state="running")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "stats.py"
            target.write_text("def f():\n    return 0\n", encoding="utf-8")
            session = {"provider": "ollama-native", "worktree": tmp}
            result = RunResult("ollama-native", "qwen", 0, stdout="wrote stats.py")
            def mutate(*args):
                target.write_text("def f():\n    return 1\n", encoding="utf-8")
                return "verified", "passed"
            with patch.object(engine, "_verify", side_effect=mutate):
                engine._apply_outcome(session, item, "ok", result, doc)
            self.assertEqual(item["state"], "blocked")
            self.assertIn("changed during verification", item["last_reason"])

    def test_native_reference_change_blocks_verification(self):
        from unittest.mock import patch
        engine, config, doc = self.build([spec("codex")])
        item = queue_module.get(doc, "block-1")
        item.update(native_target="stats.py", context=["rules.py"],
                    attempts=1, max_attempts=2, state="running")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git(root, "init")
            (root / "stats.py").write_text("def f():\n    return 0\n", encoding="utf-8")
            ref = root / "rules.py"
            ref.write_text("RULE = 2\n", encoding="utf-8")
            git(root, "add", "rules.py")
            git(root, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "reference")
            session = {"provider": "ollama-native", "worktree": tmp}
            result = RunResult("ollama-native", "qwen", 0, stdout="wrote stats.py")
            def mutate(*args):
                ref.write_text("RULE = 3\n", encoding="utf-8")
                return "verified", "passed"
            with patch.object(engine, "_verify", side_effect=mutate):
                engine._apply_outcome(session, item, "ok", result, doc)
            self.assertEqual(item["state"], "blocked")
            self.assertIn("changed during verification", item["last_reason"])

    def test_lab_model_routing(self):
        from unittest.mock import patch
        with patch.dict(os.environ, {"GRANADA_OLLAMA_URL": "http://lab.test:11434",
                                     "GRANADA_OLLAMA_MODEL": "test-model"}):
            config = config_module.load(self.fixture.root)
        adapter = providers_module.build_adapters(config, self.fixture.root)[0]
        self.assertEqual(adapter.name, "opencode-lab")
        model = adapter.models[0]["id"]
        self.assertFalse(adapter.is_local(model))
        env = adapter.environment(self.fixture.root, model)
        opts = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(opts["small_model"], "ollama/test-model")
        self.assertEqual(opts["provider"]["ollama"]["options"]["baseURL"], "http://lab.test:11434/v1")

    def test_success_finishes_work_in_a_real_worktree(self):
        engine, config, doc = self.build([spec("codex")])
        self.run_to_idle(engine, config)
        doc = queue_module.load(self.fixture.root, config)
        item = queue_module.get(doc, "block-1")
        self.assertEqual(item["state"], "done", item.get("last_reason"))
        self.assertEqual(item["attempts"], 1)

        worktree = self.fixture.jobs / "Demo" / "block-1"
        self.assertTrue((worktree / "WORKED.txt").exists(), "provider output missing")
        self.assertTrue((worktree / "base.txt").exists())
        state = worktree_state(worktree)
        self.assertEqual(state["branch"], "granada/block-1")
        self.assertTrue(state["dirty"])

        session = sessions_module.load_all(self.fixture.root, config)[0]
        self.assertEqual(session["state"], "finished")
        self.assertEqual(session["outcome"], "ok")
        self.assertEqual(session["exit_code"], 0)

    def test_quota_exhaustion_rotates_to_the_next_provider(self):
        config = self.fixture.configure([spec("codex", cooldown=600), spec("opencode", cooldown=600)])
        adapters = [
            StubAdapter(config["providers"][0], self.fixture.root, config, STUB_QUOTA),
            StubAdapter(config["providers"][1], self.fixture.root, config, STUB_SUCCESS),
        ]
        engine = engine_module.Engine(self.fixture.root, config, adapters=adapters)
        doc = queue_module.load(self.fixture.root, config)
        queue_module.add(doc, make_item("block-1", verify_command=VERIFY_EXISTS))
        queue_module.save(self.fixture.root, config, doc)

        self.run_to_idle(engine, config, ticks=20)

        state = engine_module.load_state(self.fixture.root, config)
        self.assertGreaterEqual(state["counters"]["quota_events"], 1)
        self.assertIn("codex", state["cooldowns"]["providers"])
        until = state["cooldowns"]["providers"]["codex"]["until"]
        self.assertGreater(parse_time(until), utc_now())

        doc = queue_module.load(self.fixture.root, config)
        item = queue_module.get(doc, "block-1")
        self.assertEqual(item["state"], "done", item.get("last_reason"))
        self.assertEqual(item["provider"], "opencode", "engine must fail over to the next provider")
        self.assertTrue(
            (self.fixture.jobs / "Demo" / "block-1" / "WORKED.txt").exists()
        )

    def test_quota_rotation_survives_loss_of_ephemeral_state(self):
        cfg=self.fixture.configure([spec("codex",cooldown=600),spec("opencode",cooldown=600)])
        adapters=[StubAdapter(cfg["providers"][0],self.fixture.root,cfg,STUB_QUOTA),
                  StubAdapter(cfg["providers"][1],self.fixture.root,cfg,STUB_SUCCESS)]
        engine=engine_module.Engine(self.fixture.root,cfg,adapters=adapters)
        doc=queue_module.load(engine.root,cfg)
        queue_module.add(doc,make_item("block-1",verify_command=VERIFY_EXISTS))
        queue_module.save(engine.root,cfg,doc)
        engine.tick()
        session=sessions_module.active(engine.root,cfg)[0]
        engine._procs[session["id"]].wait(timeout=15)
        self.assertEqual(engine.poll(),1)
        self.assertEqual(sessions_module.quota_held_providers(sessions_module.load_all(engine.root,cfg)),{"codex"})
        engine_module._state_path(engine.root,cfg).unlink()
        restarted=engine_module.Engine(engine.root,cfg,adapters=adapters)
        restarted.tick()
        active=sessions_module.active(engine.root,cfg)
        self.assertEqual([row["provider"] for row in active],["opencode"])
        restarted._procs[active[0]["id"]].wait(timeout=15)
        self.assertEqual(restarted.poll(),1)
        final=queue_module.get(queue_module.load(engine.root,cfg),"block-1")
        self.assertEqual(final["state"],"done")
        self.assertEqual(final["attempts"],2)

    def test_quota_hold_applies_to_all_models_in_provider(self):
        config = self.fixture.configure([
            spec("codex", cooldown=600, models=[
                {"id": "first", "local": False, "ram_mb": 0},
                {"id": "second", "local": False, "ram_mb": 0}]),
            spec("opencode", cooldown=600)])
        adapters = [
            StubAdapter(config["providers"][0], self.fixture.root, config, STUB_QUOTA),
            StubAdapter(config["providers"][1], self.fixture.root, config, STUB_SUCCESS)]
        engine = engine_module.Engine(self.fixture.root, config, adapters=adapters)
        doc = queue_module.load(self.fixture.root, config)
        queue_module.add(doc, make_item("block-1", verify_command=VERIFY_EXISTS))
        queue_module.save(self.fixture.root, config, doc)
        self.run_to_idle(engine, config, ticks=20)
        state = engine_module.load_state(self.fixture.root, config)
        self.assertIn("codex", state["cooldowns"]["providers"])
        self.assertEqual(state["counters"]["quota_events"], 1)
        self.assertEqual(queue_module.get(queue_module.load(self.fixture.root, config),
                                          "block-1")["provider"], "opencode")

    def test_unavailable_model_is_cooled_per_model(self):
        config = self.fixture.configure(
            [
                spec(
                    "opencode",
                    cooldown=600,
                    models=[
                        {"id": "free-a", "local": False, "ram_mb": 0},
                        {"id": "free-b", "local": False, "ram_mb": 0},
                    ],
                )
            ]
        )
        adapter = StubAdapter(config["providers"][0], self.fixture.root, config, "")
        engine = engine_module.Engine(self.fixture.root, config, adapters=[adapter])
        state = engine.state
        engine._cool_model(
            state,
            {"provider": "opencode", "model": "free-a"},
            utc_now(),
            "model not found",
        )
        engine_module.save_state(engine.root, engine.config, state)
        state = engine.state
        cooled = state["cooldowns"]["models"]["opencode"]
        self.assertIn("free-a", cooled)
        self.assertNotIn("free-b", cooled)
        chosen = choose(engine.adapters, state["cooldowns"], utc_now())
        self.assertEqual(chosen[1]["id"], "free-b")

    def test_ram_gate_blocks_local_model_without_dispatching(self):
        config = self.fixture.configure(
            [spec("ollama", local=True, ram=4096, cooldown=600)]
        )
        adapters = [StubAdapter(config["providers"][0], self.fixture.root, config, STUB_SUCCESS)]
        engine = engine_module.Engine(self.fixture.root, config, adapters=adapters)
        doc = queue_module.load(self.fixture.root, config)
        queue_module.add(doc, make_item("block-1"))
        queue_module.save(self.fixture.root, config, doc)

        original = resources.memory
        resources.memory = lambda: resources.MemoryInfo(15804, 900, "fixture", iso())
        try:
            engine.tick()
        finally:
            resources.memory = original

        doc = queue_module.load(self.fixture.root, config)
        item = queue_module.get(doc, "block-1")
        self.assertEqual(item["state"], "pending")
        self.assertIn("below the 4096 MB", item["last_reason"])
        self.assertFalse((self.fixture.jobs / "Demo" / "block-1").exists())
        self.assertEqual(sessions_module.load_all(self.fixture.root, config), [])

    def test_two_developer_slots_are_never_exceeded(self):
        # Exercise real isolated disposable repositories. Same-repository
        # work, even with a different branch or spelling, cannot take slot 2.
        second=self.fixture.root/"second-source"
        third=self.fixture.root/"third-source"
        for target in (second,third):
            git(self.fixture.root,"clone","--local",str(self.fixture.source),str(target))
        config=self.fixture.configure([spec("codex",timeout=60)],
            repositories={"acme/Demo":str(self.fixture.source),"acme/Second":str(second),
                          "acme/Third":str(third)})
        adapters=[StubAdapter(config["providers"][0],self.fixture.root,config,STUB_SLOW)]
        engine=engine_module.Engine(self.fixture.root,config,adapters=adapters)
        self.addCleanup(engine._suspend_running,"test cleanup")
        doc=queue_module.load(self.fixture.root,config)
        for i,repo in enumerate(("acme/Demo","ACME/demo","acme/Second","acme/Third")):
            queue_module.add(doc,make_item(f"block-{i}",repository=repo))
        queue_module.save(self.fixture.root,config,doc)
        engine.tick()
        doc=queue_module.load(self.fixture.root,config)
        states=[queue_module.get(doc,f"block-{i}")["state"] for i in range(4)]
        self.assertEqual(states,["running","pending","running","pending"])
        self.assertEqual(len(sessions_module.active(self.fixture.root,config)),2)
        self.assertIn("repository already reserved",queue_module.get(doc,"block-1")["last_reason"])
        self.assertIn("developer slots 2/2",queue_module.get(doc,"block-3")["last_reason"])

    def test_tick_frontier_does_not_chase_concurrent_enqueues(self):
        from unittest.mock import patch
        engine,config,_=self.build([spec("codex")])
        calls=[]
        def held(item,doc):
            calls.append(item["id"])
            if len(calls)==1:
                queue_module.append_items(engine.root,config,[make_item("concurrent")])
            return "blocked","fixture hold"
        with patch.object(engine,"dispatch",side_effect=held):
            first=engine.tick()
            self.assertEqual(calls,["block-1"])
            self.assertEqual(len(first["blocked"]),1)
            engine.tick()
        self.assertEqual(calls,["block-1","block-1","concurrent"])
        self.assertEqual(len(queue_module.load(engine.root,config)["items"]),2)

    def test_exhausted_attempt_budget_blocks_descendants_without_provider_effect(self):
        from unittest.mock import patch
        engine,config,doc=self.build([spec("codex")])
        root=queue_module.get(doc,"block-1")
        root["attempts"]=root["max_attempts"]
        queue_module.add(doc,make_item("child",depends_on=["block-1"]))
        queue_module.add(doc,make_item("grandchild",depends_on=["child"]))
        queue_module.save(engine.root,config,doc)
        with patch.object(engine,"_prepare_worktree") as prepare, \
             patch.object(providers_module,"candidates") as candidates, \
             patch.object(engine,"_claim") as claim:
            report=engine.tick()
            prepare.assert_not_called()
            candidates.assert_not_called()
            claim.assert_not_called()
        self.assertEqual(report["dispatched"],0)
        saved=queue_module.load(engine.root,config)
        self.assertEqual(queue_module.get(saved,"block-1")["state"],"failed")
        self.assertEqual(queue_module.get(saved,"block-1")["last_outcome"],"attempt_limit")
        self.assertEqual(queue_module.get(saved,"block-1")["attempts"],root["max_attempts"])
        for ident in ("child","grandchild"):
            self.assertEqual(queue_module.get(saved,ident)["state"],"blocked")
        self.assertEqual(sessions_module.load_all(engine.root,config),[])
        self.assertEqual(engine.tick()["dispatched"],0)

    def test_dispatch_rejects_detached_and_dependency_waiting_rows(self):
        import copy
        from unittest.mock import patch
        engine,config,doc=self.build([spec("codex")])
        queue_module.add(doc,make_item("child",depends_on=["block-1"]))
        queue_module.save(engine.root,config,doc)
        with patch.object(engine,"_prepare_worktree") as prepare:
            for item in (copy.deepcopy(queue_module.get(doc,"block-1")),
                         queue_module.get(doc,"child")):
                with self.assertRaisesRegex(engine_module.EngineError,"current ready queue row"):
                    engine.dispatch(item,doc)
            prepare.assert_not_called()
        self.assertEqual(sessions_module.load_all(engine.root,config),[])
        # Even a ready row from an older snapshot cannot reach preparation.
        queue_module.append_items(engine.root,config,[make_item("late")])
        with patch.object(engine,"_prepare_worktree") as prepare:
            with self.assertRaisesRegex(queue_module.QueueError,"stale queue generation"):
                engine.dispatch(queue_module.get(doc,"block-1"),doc)
            prepare.assert_not_called()

    def test_unchanged_provider_hold_does_not_rewrite_queue(self):
        from unittest.mock import patch
        engine,config,_=self.build([spec("codex")])
        engine.adapters=[]
        first=engine.tick()
        self.assertEqual(first["dispatched"],0)
        target=queue_module.path(engine.root,config)
        before=target.read_bytes()
        with patch.object(queue_module,"save",side_effect=AssertionError("unchanged hold write")):
            second=engine.tick()
        self.assertEqual(first["blocked"],second["blocked"])
        self.assertEqual(target.read_bytes(),before)
        self.assertEqual(engine._work_status()["state"],"work_remaining")

    def test_dispatch_rejects_unpersisted_or_foreign_decision_before_effects(self):
        from unittest.mock import patch
        engine,config,doc=self.build([spec("codex")])
        item=queue_module.get(doc,"block-1")
        with tempfile.TemporaryDirectory() as tmp:
            foreign_config={**config,"state_dir":str(Path(tmp)/"state")}
            foreign=queue_module.load(Path(tmp),foreign_config)
            queue_module.add(foreign,make_item("foreign"))
            queue_module.save(Path(tmp),foreign_config,foreign)
            with patch.object(engine,"_prepare_worktree") as prepare, \
                 patch.object(providers_module,"candidates") as candidates:
                for row,decision in ((item,dict(doc)),
                                     (queue_module.get(foreign,"foreign"),foreign)):
                    with self.assertRaisesRegex(queue_module.QueueError,"retained queue snapshot"):
                        engine.dispatch(row,decision)
                item["brief"]="not the persisted contract"
                with self.assertRaisesRegex(queue_module.QueueError,"unmodified persisted"):
                    engine.dispatch(item,doc)
                prepare.assert_not_called()
                candidates.assert_not_called()
        self.assertEqual(sessions_module.load_all(engine.root,config),[])
        self.assertNotEqual(queue_module.get(queue_module.load(engine.root,config),
                                             "block-1")["brief"],item["brief"])

    def test_repository_scope_admission_holds_unknown_or_interrupted_owner(self):
        for session in (
            {"state":"running","repository":"ACME/demo"},
            {"state":"interrupted","capacity_hold":True,"repository":"acme/Demo"},
            {"state":"finished","recovery_pending":True,"repository":"acme/Demo"},
        ):
            with self.subTest(session=session):
                self.assertIsNotNone(sessions_module.repository_hold([session],"acme/Demo"))
                self.assertIsNone(sessions_module.repository_hold([session],"acme/Other"))
        self.assertIsNotNone(sessions_module.repository_hold([{"state":"running"}],"acme/Other"))
        self.assertIsNone(sessions_module.repository_hold(
            [{"state":"finished","repository":"acme/Demo"}],"acme/Demo"))

    def test_finished_fixture_queue_effect_recovers_without_reexecuting_verifier(self):
        from unittest.mock import patch
        engine,config,_=self.build([spec("codex")])
        # Use a real stub process and owned child exit receipt. Simulate the
        # precise crash window after session completion but before queue save.
        engine.tick()
        session=sessions_module.active(engine.root,config)[0]
        proc=engine._procs[session["id"]]
        rc=proc.wait(timeout=15)
        session=sessions_module.record_child_exit(engine.root,config,session,proc,rc)
        doc=queue_module.load(engine.root,config)
        with patch.object(queue_module,"save",side_effect=OSError("fixture interrupted queue")):
            with self.assertRaisesRegex(OSError,"interrupted queue"):
                engine._finish(session,doc,returncode=rc,timed_out=False)
        retained=sessions_module.find(engine.root,config,session["id"])
        self.assertTrue(retained["recovery_pending"])
        self.assertEqual(retained["state"],"finished")
        self.assertEqual(queue_module.get(queue_module.load(engine.root,config),"block-1")["state"],"running")
        with self.assertRaisesRegex(ValueError,"checked acknowledgment"):
            sessions_module.update(engine.root,config,session["id"],recovery_pending=False)
        with self.assertRaisesRegex(ValueError,"not committed"):
            sessions_module.acknowledge_completion(engine.root,config,retained)
        self.assertTrue(sessions_module.find(engine.root,config,session["id"])["recovery_pending"])
        queue_module.append_items(engine.root,config,[make_item("new-independent",repository="lab/other")])
        restarted=engine_module.Engine(engine.root,config,adapters=[])
        with patch.object(restarted,"_verify",side_effect=AssertionError("never replay verifier")), \
             patch.object(restarted,"_close_claim",side_effect=AssertionError("never replay authority")):
            self.assertEqual(len(restarted.recover_interrupted()),1)
            self.assertEqual(restarted.recover_interrupted(),[])
        live=queue_module.load(engine.root,config)
        self.assertEqual(queue_module.get(live,"block-1")["state"],"done")
        self.assertEqual(queue_module.get(live,"block-1")["attempts"],1)
        self.assertEqual(queue_module.get(live,"new-independent")["state"],"pending")
        self.assertFalse(sessions_module.find(engine.root,config,session["id"])["recovery_pending"])

    def test_failure_completion_accepts_late_dependency_without_replaying_effect(self):
        from unittest.mock import patch
        engine,config,doc=self.build([spec("codex")],body=STUB_UNAVAILABLE)
        root=queue_module.get(doc,"block-1")
        root["attempts"]=root["max_attempts"]-1
        queue_module.add(doc,make_item("original-child",depends_on=["block-1"]))
        queue_module.save(engine.root,config,doc)
        engine.tick()
        session=sessions_module.active(engine.root,config)[0]
        proc=engine._procs[session["id"]]
        rc=proc.wait(timeout=15)
        actual=engine._apply_outcome
        def append_after_decision(*args):
            note=actual(*args)
            queue_module.append_items(engine.root,config,[
                make_item("late-child",depends_on=["block-1"])])
            return note
        with patch.object(engine,"_apply_outcome",side_effect=append_after_decision) as apply:
            self.assertEqual(engine.poll(),1)
            apply.assert_called_once()
        terminal=sessions_module.find(engine.root,config,session["id"])
        self.assertFalse(terminal["recovery_pending"])
        self.assertEqual({row["id"] for row in terminal["queue_settlement"]["rows"]},
                         {"block-1","original-child"})
        saved=queue_module.load(engine.root,config)
        self.assertEqual(queue_module.get(saved,"block-1")["state"],"failed")
        self.assertEqual(queue_module.get(saved,"original-child")["state"],"blocked")
        self.assertEqual(queue_module.get(saved,"late-child")["state"],"pending")
        self.assertEqual(engine.reconcile_queue_dependencies(),["late-child"])
        self.assertEqual(engine.recover_interrupted(),[])
        self.assertEqual(queue_module.get(queue_module.load(engine.root,config),
                                         "late-child")["state"],"blocked")

    def test_fixture_completion_after_queue_commit_does_not_rewrite_queue(self):
        from unittest.mock import patch
        engine,config,_=self.build([spec("codex")])
        engine.tick()
        session=sessions_module.active(engine.root,config)[0]
        proc=engine._procs[session["id"]]
        rc=proc.wait(timeout=15)
        session=sessions_module.record_child_exit(engine.root,config,session,proc,rc)
        doc=queue_module.load(engine.root,config)
        with patch.object(sessions_module,"acknowledge_completion",
                          side_effect=OSError("fixture interrupted acknowledgment")):
            with self.assertRaisesRegex(OSError,"interrupted acknowledgment"):
                engine._finish(session,doc,returncode=rc,timed_out=False)
        before=queue_module.path(engine.root,config).read_bytes()
        restarted=engine_module.Engine(engine.root,config,adapters=[])
        with patch.object(queue_module,"save",side_effect=AssertionError("already applied")):
            self.assertEqual(len(restarted.recover_interrupted()),1)
        self.assertEqual(queue_module.path(engine.root,config).read_bytes(),before)

    def test_interrupted_session_is_recovered_and_requeued(self):
        engine, config, doc = self.build([spec("codex")], verify=False)
        worktree = self.fixture.jobs / "Demo" / "block-1"
        worktree.mkdir(parents=True)
        (worktree / "partial.txt").write_text("work in progress", encoding="utf-8")
        item = queue_module.get(doc, "block-1")
        queue_module.touch(item, state="running")
        queue_module.save(self.fixture.root, config, doc)
        sessions_module.save(
            self.fixture.root,
            config,
            {
                "id": "block-1-orphan",
                "task_id": "block-1",
                "state": "running",
                "engine_pid": 4_000_000_010,
                "pid": 4_000_000_011,
                "worktree": str(worktree),
                "base_sha": self.fixture.base,
                "started_at": iso(),
            },
        )

        recovered = engine.recover_interrupted()
        self.assertEqual(len(recovered), 1)
        doc = queue_module.load(self.fixture.root, config)
        item = queue_module.get(doc, "block-1")
        self.assertEqual(item["state"], "pending")
        self.assertIn("recovered from interrupted session", item["last_reason"])
        self.assertEqual((worktree / "partial.txt").read_text(encoding="utf-8"), "work in progress")

    def test_existing_worktree_with_wrong_branch_is_never_overwritten(self):
        engine, config, doc = self.build([spec("codex")])
        worktree = self.fixture.jobs / "Demo" / "block-1"
        worktree.mkdir(parents=True)
        git(worktree, "init", "-b", "other-branch")
        git(worktree, "config", "user.email", "engine-test@example.org")
        git(worktree, "config", "user.name", "Granada Engine Test")
        git(worktree, "config", "commit.gpgsign", "false")
        (worktree / "keep.txt").write_text("do not destroy", encoding="utf-8")
        git(worktree, "add", "keep.txt")
        git(worktree, "commit", "-m", "foreign work")
        engine.tick()
        doc = queue_module.load(self.fixture.root, config)
        item = queue_module.get(doc, "block-1")
        self.assertEqual(item["state"], "blocked")
        self.assertIn("refusing to overwrite", item["last_reason"])
        self.assertEqual((worktree / "keep.txt").read_text(encoding="utf-8"), "do not destroy")

    def test_tracked_task_creates_and_closes_a_real_claim(self):
        config = self.fixture.configure([spec("codex")])
        adapters = [StubAdapter(config["providers"][0], self.fixture.root, config, STUB_SUCCESS)]
        engine = engine_module.Engine(self.fixture.root, config, adapters=adapters)
        doc = queue_module.load(self.fixture.root, config)
        queue_module.add(
            doc,
            make_item(
                "tracked-task",
                repository="acme/Demo",
                tracked_task_id="tracked-task",
                verify_command=VERIFY_EXISTS,
            ),
        )
        queue_module.save(self.fixture.root, config, doc)

        self.run_to_idle(engine, config, ticks=15)

        ledger = json.loads(
            (self.fixture.root / ".michelslab" / "task-claims.json").read_text(encoding="utf-8")
        )
        self.assertEqual(ledger["claims"], {}, "claim must be closed on completion")
        self.assertEqual(ledger["history"][-1]["owner"], "granada-engine-codex")
        self.assertEqual(ledger["history"][-1]["status"], "completed")
        doc = queue_module.load(self.fixture.root, config)
        self.assertEqual(queue_module.get(doc, "tracked-task")["state"], "done")


def parse_time(value: str):
    from granada_engine.util import parse_iso

    return parse_iso(value)


# --------------------------------------------------------------------------- #
class CliStateMachine(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.fixture.configure([spec("codex")])

    def run_cli(self, *argv):
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            # Exercise internal handlers only against the disposable test fixture.
            args = cli_module.build_parser().parse_args(["--root", str(self.fixture.root), *argv])
            code = int(args.func(args))
        return code, buffer.getvalue()

    def test_status_pause_stop_state_machine(self):
        code, output = self.run_cli("status", "--json")
        self.assertEqual(code, 0, output)
        payload = json.loads(output)
        self.assertEqual(payload["engine"]["mode"], "stopped")
        self.assertFalse(payload["engine"]["alive"])
        self.assertFalse(payload["engine"]["interrupted"])

        code, output = self.run_cli("pause", "--json")
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)["mode"], "paused")

        code, output = self.run_cli("stop", "--json")
        self.assertEqual(code, 0, output)
        payload = json.loads(output)
        self.assertFalse(payload["engine_alive"])
        self.assertIn("queue", payload)

    def test_enqueue_and_queue_persist_across_invocations(self):
        code, output = self.run_cli(
            "enqueue",
            "--id", "cli-block",
            "--repository", "acme/Demo",
            "--brief", "do the thing",
            "--priority", "P0",
            "--json",
        )
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)["enqueued"], ["cli-block"])

        code, output = self.run_cli("queue", "--json")
        self.assertEqual(code, 0, output)
        payload = json.loads(output)
        self.assertEqual(payload["counts"]["pending"], 1)
        self.assertEqual(payload["items"][0]["priority"], "P0")

        doc = queue_module.load(self.fixture.root, config_module.load(self.fixture.root))
        self.assertEqual(doc["items"][0]["id"], "cli-block")

    def test_dry_run_does_not_persist_tasks(self):
        code, output = self.run_cli(
            "enqueue", "--from-action-queue", "1", "--dry-run", "--json"
        )
        self.assertEqual(code, 0, output)
        payload = json.loads(output)
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["candidates"], ["tracked-task"])
        self.assertEqual(payload["enqueued"], [])
        code, output = self.run_cli("queue", "--json")
        self.assertEqual(code, 0, output)
        self.assertNotIn("tracked-task", output)

    def test_manual_dry_run_does_not_persist_tasks(self):
        code, output = self.run_cli(
            "enqueue", "--id", "preview-only", "--repository", "acme/Demo",
            "--brief", "preview", "--dry-run", "--json"
        )
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)["candidates"], ["preview-only"])
        code, output = self.run_cli("queue", "--json")
        self.assertEqual(code, 0, output)
        self.assertNotIn("preview-only", output)

    def test_enqueue_from_action_queue_reuses_the_orchestrator(self):
        code, output = self.run_cli("enqueue", "--from-action-queue", "1", "--json")
        self.assertEqual(code, 0, output)
        payload = json.loads(output)
        self.assertEqual(payload["enqueued"], ["tracked-task"])

    def test_bounded_start_recovers_and_finalizes(self):
        code, output = self.run_cli("start", "--foreground", "--max-ticks", "2",
                                    "--exit-when-idle", "--json")
        self.assertEqual(code, 0, output)
        state = engine_module.load_state(self.fixture.root, config_module.load(self.fixture.root))
        self.assertEqual(state["mode"], "stopped")
        self.assertFalse(pid_alive(state.get("pid")))
        self.assertGreaterEqual(state["ticks"], 1)
        ledger = progress_events(self.fixture.root, config_module.load(self.fixture.root))
        self.assertIn("engine.started", ledger)
        self.assertIn("engine.stopped", ledger)

    def test_lock_prevents_two_engines(self):
        config = config_module.load(self.fixture.root)
        lock = EngineLock(config_module.state_dir(self.fixture.root, config) / "engine.lock")
        lock.acquire()
        try:
            code, output = self.run_cli("start", "--foreground", "--max-ticks", "1")
            self.assertEqual(code, 1)
            self.assertIn("already running", output)
        finally:
            lock.release()


def progress_events(root: Path, config: dict) -> list[str]:
    from granada_engine import progress

    return [entry["event"] for entry in progress.history(root, config, 50)]


if __name__ == "__main__":
    unittest.main()
