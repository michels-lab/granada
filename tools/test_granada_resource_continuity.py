"""Windows-first resource continuity; no real AI provider."""
import unittest
from unittest.mock import patch
from granada_engine import resources, providers
from granada_engine.util import iso
from test_granada_engine import Fixture, StubAdapter, spec, STUB_SUCCESS, make_item
from granada_engine import engine as engine_module, queue as queue_module, sessions


class CapacityTests(unittest.TestCase):
    def check(self, rows=(), **kwargs):
        policy=dict(max_developers=2,max_local_models=1,ram_mb=256,local=False,
                    reserved_mb=512,max_committed_mb=8192,
                    info=resources.MemoryInfo(16384,8192,"fixture",iso()))
        policy.update(kwargs)
        return resources.admission(list(rows),**policy)

    def test_running_reservations_survive_missing_pid_and_pending_launch(self):
        rows=[dict(state="running",pid=None,local=True,ram_mb=4096),
              dict(state="running",pid=999999,local=False,ram_mb=256)]
        with patch.object(resources,"pid_alive",side_effect=AssertionError("PID cannot authorize admission")):
            result=self.check(rows)
        self.assertFalse(result.allowed)
        self.assertEqual(result.slots_used,2)

    def test_recovery_pending_reserves_local_capacity(self):
        row=dict(state="interrupted",recovery_pending=True,local=True,ram_mb=4096)
        self.assertFalse(self.check([row],local=True,ram_mb=4096).allowed)
        self.assertTrue(self.check([row]).allowed)

    def test_legacy_interrupted_scope_reserves_all_capacity_dimensions(self):
        # Each row is an older journal without an explicit capacity_hold.
        # Neither a terminal-looking state nor a missing PID proves release.
        for identity in (dict(launch_phase="launch_intent"),
                         dict(launch_phase="spawned"),
                         dict(tracked_task_id="historical-task"),
                         dict(claim_owner="historical-owner")):
            row=dict(state="interrupted",recovery_pending=False,
                     local=True,ram_mb=4096,**identity)
            with self.subTest(identity=identity):
                self.assertTrue(sessions.capacity_reserved(row))
                full=self.check([row],max_developers=1)
                self.assertFalse(full.allowed)
                self.assertEqual(full.slots_used,1)
                self.assertEqual(full.local_used,1)
                self.assertEqual(full.committed_mb,4096)
                self.assertFalse(self.check([row],local=True,ram_mb=0).allowed)
                self.assertFalse(self.check([row],ram_mb=5000).allowed)
                self.assertTrue(self.check([row]).allowed)
                self.assertFalse(self.check([{k:v for k,v in row.items()
                                               if k!="ram_mb"}]).allowed)
        released=dict(state="interrupted",recovery_pending=False,
                      local=True,ram_mb=4096)
        self.assertFalse(sessions.capacity_reserved(released))
        self.assertTrue(self.check([released],max_developers=1).allowed)

    def test_inconsistent_capacity_flags_fail_closed(self):
        for row in (dict(state="finished",capacity_hold=True),
                    dict(state="interrupted",launch_phase="unknown")):
            self.assertFalse(self.check([row]).allowed)

    def test_unknown_and_invalid_reservations_fail_closed(self):
        for row in (dict(state="unknown"),dict(state="running",local=True),
                    dict(state="running",local=False,ram_mb=-1),
                    dict(state="running",local="false",ram_mb=0),
                    dict(state="finished",recovery_pending="false")):
            self.assertFalse(self.check([row]).allowed,row)

    def test_invalid_policy_and_memory_fail_closed(self):
        for overrides in (dict(max_developers=3),dict(max_local_models=True),dict(ram_mb=-1),
                          dict(reserved_mb=True),dict(local=1),
                          dict(info=resources.MemoryInfo(100,101,"bad",iso())),
                          dict(info=resources.MemoryInfo(100,True,"bad",iso()))):
            self.assertFalse(self.check(**overrides).allowed,overrides)

    def test_unknown_memory_holds_even_zero_declared_local_footprint(self):
        unknown=resources.MemoryInfo(16384,None,"unknown",iso())
        self.assertFalse(self.check(local=True,ram_mb=0,info=unknown).allowed)
        self.assertFalse(self.check(ram_mb=1,info=unknown).allowed)
        self.assertTrue(self.check(ram_mb=0,info=unknown).allowed)

    def test_windows_memory_failure_never_uses_proc(self):
        with patch.object(resources.os,"name","nt"), patch.object(resources,"_windows_memory",return_value=None), patch.object(resources,"_proc_memory") as fallback:
            result=resources.memory()
        fallback.assert_not_called()
        self.assertIsNone(result.available_mb)

    def test_only_free_candidates_and_model_cooldown(self):
        from types import SimpleNamespace
        from granada_engine.util import utc_now
        from datetime import timedelta
        def fake(name,cost,models):
            return SimpleNamespace(name=name,enabled=True,spec={"cost_model":cost},models=models,is_local=lambda _:False)
        paid=fake("paid","paid",[{"id":"paid"}])
        free=fake("free","free",[{"id":"premium","cost_model":"paid"},{"id":"cool"},{"id":"ok"}])
        now=utc_now()
        cooldowns={"models":{"free":{"cool":{"until":(now+timedelta(hours=1)).isoformat()}}}}
        self.assertEqual([(a.name,m["id"]) for a,m in providers.candidates([paid,free],cooldowns,now)],[("free","ok")])


    def test_missing_cost_contract_holds_without_exception(self):
        from types import SimpleNamespace
        from granada_engine.util import utc_now
        adapter=SimpleNamespace(name="unknown",enabled=True,models=[{"id":"x"}])
        self.assertIsNone(providers.choose([adapter],{},utc_now()))

    def test_durable_capacity_hold_counts_after_recovery_settlement(self):
        row=dict(state="interrupted",capacity_hold=True,recovery_pending=False,local=True,ram_mb=4096)
        result=self.check([row],local=True,ram_mb=4096)
        self.assertFalse(result.allowed)
        self.assertEqual(result.local_used,1)


class RotationTests(unittest.TestCase):
    def test_fixture_rotates_past_unaffordable_local_model(self):
        fixture=Fixture()
        self.addCleanup(fixture.cleanup)
        config=fixture.configure([spec("ollama",local=True,ram=4096),spec("codex",ram=0)])
        adapters=[StubAdapter(p,fixture.root,config,STUB_SUCCESS) for p in config["providers"]]
        engine=engine_module.Engine(fixture.root,config,adapters=adapters)
        self.addCleanup(engine._suspend_running,"fixture cleanup")
        doc=queue_module.load(fixture.root,config)
        queue_module.add(doc,make_item("rotate-ram"))
        queue_module.save(fixture.root,config,doc)
        with patch.object(resources,"memory",return_value=resources.MemoryInfo(16384,900,"fixture",iso())):
            engine.tick()
        doc=queue_module.load(fixture.root,config)
        item=queue_module.get(doc,"rotate-ram")
        self.assertEqual(item["provider"],"codex")
        self.assertEqual(len(sessions.load_all(fixture.root,config)),1)


if __name__=="__main__":
    unittest.main()
