"""Regression tests for the durable pause/resume control inbox."""

from __future__ import annotations

import tempfile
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


if __name__ == "__main__":
    unittest.main()
