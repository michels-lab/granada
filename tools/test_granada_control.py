"""Regression tests for the durable pause/resume control inbox."""

from __future__ import annotations

import tempfile
import json
from unittest.mock import patch, Mock
import unittest
from pathlib import Path

from granada_engine import config as config_module
from granada_engine import control
from granada_engine import engine as engine_module


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = config_module.default_config()
        self.config["state_dir"] = str(self.root / "state")

    def test_request_is_idempotent_and_drained_once(self):
        first = control.request_action(
            self.root, self.config, action="pause", actor="dashboard", campaign="run/one")
        second = control.request_action(
            self.root, self.config, action="pause", actor="dashboard", campaign="run/one")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(control.status(self.root, self.config)["pending"], 1)
        drained = control.drain(self.root, self.config)
        self.assertEqual(len(drained), 1)
        self.assertEqual(control.drain(self.root, self.config), [])
        self.assertEqual(control.status(self.root, self.config)["pending"], 0)
        self.assertEqual(control.status(self.root, self.config)["recent"][0]["action"], "pause")

    def test_invalid_action_actor_and_capacity(self):
        with self.assertRaises(control.ControlError):
            control.request_action(self.root, self.config, action="stop")
        with self.assertRaises(control.ControlError):
            control.request_action(self.root, self.config, action="pause", actor="bad\nactor")
        for index in range(control.MAX_PENDING):
            control.request_action(
                self.root, self.config, action="pause", campaign=f"c{index}")
        with self.assertRaises(control.ControlError):
            control.request_action(self.root, self.config, action="resume", campaign="full")

    def test_engine_applies_pause_and_resume(self):
        engine = engine_module.Engine(self.root, self.config, adapters=[])
        control.request_action(self.root, self.config, action="pause", actor="dashboard")
        applied = engine.apply_control()
        self.assertEqual(len(applied), 1)
        self.assertEqual(engine.state["mode"], "paused")
        control.request_action(self.root, self.config, action="resume", actor="dashboard")
        engine.apply_control()
        self.assertEqual(engine.state["mode"], "running")
        events = [
            line for line in (self.root / "state" / "progress.jsonl")
            .read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        self.assertTrue(any("engine.paused" in line for line in events))
        self.assertTrue(any("engine.resumed" in line for line in events))

    def test_alternating_requests_keep_last_operator_intent(self):
        for action in ("pause","resume","pause"):
            control.request_action(self.root,self.config,action=action)
        self.assertEqual([x["action"] for x in control.peek(self.root,self.config)],
                         ["pause","resume","pause"])
        engine=engine_module.Engine(self.root,self.config,adapters=[])
        engine.apply_control()
        self.assertEqual(engine.state["mode"],"paused")

    def test_interleaved_campaign_labels_preserve_global_order(self):
        for action, label in (("pause","a"),("resume","b"),("pause","a")):
            control.request_action(self.root,self.config,action=action,campaign=label)
        self.assertEqual([r["action"] for r in control.peek(self.root,self.config)],
                         ["pause","resume","pause"])
        engine=engine_module.Engine(self.root,self.config,adapters=[])
        engine.apply_control()
        self.assertEqual(engine.state["mode"],"paused")

    def test_invalid_consumer_never_applies_pending_action(self):
        control.request_action(self.root,self.config,action="pause")
        before=control.path(self.root,self.config).read_bytes()
        callback=Mock()
        with self.assertRaises(control.ControlError):
            control.consume(self.root,self.config,callback,consumer="bad\nconsumer")
        callback.assert_not_called()
        self.assertEqual(control.path(self.root,self.config).read_bytes(),before)

    def test_ack_clock_cannot_regress_past_previous_ack(self):
        with patch.object(control,"iso",return_value="2026-12-09T01:00:00+00:00"):
            control.request_action(self.root,self.config,action="pause")
            control.request_action(self.root,self.config,action="resume")
        callback=Mock()
        with patch.object(control,"iso",side_effect=["2026-12-09T02:00:00+00:00", "2026-12-09T02:00:00+00:00","2026-12-09T01:30:00+00:00"]):
            with self.assertRaises(control.ControlError):
                control.consume(self.root,self.config,callback)
        self.assertEqual(callback.call_count,1)
        self.assertEqual(control.peek(self.root,self.config)[0]["action"],"resume")

    def test_equal_byte_control_replacement_after_apply_preserves_pending_head(self):
        entry=control.request_action(self.root,self.config,action="pause")
        control.request_action(self.root,self.config,action="resume")
        path=control.path(self.root,self.config)
        before=path.read_bytes()
        called=[]
        def apply(row):
            called.append(row["id"])
            other=path.with_suffix(".replacement")
            other.write_bytes(before)
            other.replace(path)
        with self.assertRaisesRegex(ValueError,"control preimage changed"):
            control.consume(self.root,self.config,apply)
        self.assertEqual(called,[entry["id"]])
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual(len(control.peek(self.root,self.config)),2)

    def test_state_write_failure_leaves_request_pending(self):
        entry=control.request_action(self.root,self.config,action="pause")
        engine=engine_module.Engine(self.root,self.config,adapters=[])
        with patch.object(engine_module,"save_state",side_effect=OSError("interruption")):
            with self.assertRaises(engine_module.EngineError):
                engine.apply_control()
        self.assertEqual(control.peek(self.root,self.config)[0]["id"],entry["id"])
        self.assertEqual(engine.apply_control()[0]["id"],entry["id"])
        self.assertEqual(engine.state["mode"],"paused")

    def test_ack_failure_after_state_write_replays_without_duplicate_application(self):
        entry=control.request_action(self.root,self.config,action="pause")
        engine=engine_module.Engine(self.root,self.config,adapters=[])
        with patch.object(control,"_save",side_effect=OSError("interruption")):
            with self.assertRaises(engine_module.EngineError):
                engine.apply_control()
        self.assertEqual(engine.state["mode"],"paused")
        self.assertEqual(control.peek(self.root,self.config)[0]["id"],entry["id"])
        restarted=engine_module.Engine(self.root,self.config,adapters=[])
        with patch.object(engine_module,"save_state") as save:
            self.assertEqual(restarted.apply_control()[0]["id"],entry["id"])
            save.assert_not_called()
        self.assertEqual(control.peek(self.root,self.config),[])

    def test_corrupt_inbox_blocks_tick_before_poll_or_dispatch(self):
        path=control.path(self.root,self.config)
        path.parent.mkdir(parents=True)
        raw=b'{"version":1,"pending":[],"pending":[],"history":[]}'
        path.write_bytes(raw)
        engine=engine_module.Engine(self.root,self.config,adapters=[])
        with patch.object(engine,"poll") as poll,patch.object(engine,"dispatch") as dispatch:
            with self.assertRaises(engine_module.EngineError):
                engine.tick()
            poll.assert_not_called()
            dispatch.assert_not_called()
        self.assertEqual(path.read_bytes(),raw)


if __name__ == "__main__":
    unittest.main()
