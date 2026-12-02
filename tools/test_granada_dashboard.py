"""Dashboard regression tests: no provider, network or real ledger mutation."""
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import granada_dashboard as dashboard
from granada_engine import control


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.run = self.root / "real-candidates" / "real-test"
        self.state = self.run / "state"
        (self.state / "sessions").mkdir(parents=True)
        self.write(self.run / "config.json", {"state_dir": str(self.state), "engine": {"max_developers": 1},
                                            "providers": [{"api_key": "private-key-not-for-ui"}]})
        self.write(self.state / "state.json", {"mode": "running", "pid": 1234, "counters": {"rotations": 2}})
        self.write(self.state / "queue.json", {"items": [{"id": "job", "repository": "lab/app", "state": "running", "session_id": "worker",
            "native_target": "src/a.js", "native_extra_targets": ["src/b.js"], "attempts": 1,
            "max_attempts": 3, "brief": "private-brief-not-for-ui", "verify_command": ["private-command-not-for-ui"]}]})
        self.write(self.state / "sessions" / "worker.json", {"id": "worker", "task_id": "job", "state": "running",
            "pid": 1235, "provider": "ollama-native", "model": "qwen", "local": False, "ram_mb": 256,
            "command": ["private-command-not-for-ui"]})
        (self.state / "progress.jsonl").write_text('{"event":"session.started","task":"job"}\n{partial', encoding="utf-8")

    def write(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def test_snapshot_is_read_only_and_omits_private_fields(self):
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        with patch.object(dashboard, "pid_alive", return_value=True):
            doc = dashboard.snapshot(self.root)
        self.assertEqual(doc["counts"]["running"], 1)
        self.assertEqual(doc["tasks"][0]["targets"], ["src/a.js", "src/b.js"])
        self.assertEqual(doc["active"][0]["model"], "qwen")
        self.assertTrue(doc["active"][0]["alive"])
        self.assertEqual(doc["events"][0]["event"], "session.started")
        self.assertNotIn("private-", json.dumps(doc))
        after = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_unknown_campaign_cannot_select_arbitrary_path(self):
        with self.assertRaises(ValueError):
            dashboard.snapshot(self.root, "../../outside")

    def test_discovery_refuses_state_outside_root(self):
        with tempfile.TemporaryDirectory() as outside:
            self.write(self.run / "config.json", {"state_dir": outside})
            self.assertEqual(dashboard.discover(self.root), {})

    def test_dead_worker_is_not_reported_alive(self):
        with patch.object(dashboard, "pid_alive", return_value=False):
            doc = dashboard.snapshot(self.root)
        self.assertFalse(doc["engine"]["alive"])
        self.assertFalse(doc["active"][0]["alive"])
        self.assertEqual(doc["engine"]["mode"], "interrupted")
        self.assertEqual(doc["engine"]["recorded_mode"], "running")
        self.assertEqual(doc["counts"]["running"], 0)
        self.assertEqual(doc["counts"]["interrupted"], 1)
        self.assertEqual(doc["recorded_counts"]["running"], 1)
        self.assertEqual(doc["tasks"][0]["state"], "interrupted")
        self.assertEqual(doc["tasks"][0]["recorded_state"], "running")

    def test_live_engine_without_live_worker_is_not_running(self):
        with patch.object(dashboard, "pid_alive", side_effect=lambda pid: pid == 1234):
            doc = dashboard.snapshot(self.root)
        self.assertEqual(doc["engine"]["mode"], "running")
        self.assertEqual(doc["counts"]["running"], 0)
        self.assertEqual(doc["counts"]["interrupted"], 1)

    def test_missing_session_is_unconfirmed(self):
        (self.state / "sessions" / "worker.json").unlink()
        with patch.object(dashboard, "pid_alive", return_value=True):
            doc = dashboard.snapshot(self.root)
        self.assertEqual(doc["counts"]["running"], 0)
        self.assertEqual(doc["counts"]["unconfirmed"], 1)

    def test_empty_root(self):
        with tempfile.TemporaryDirectory() as empty:
            doc = dashboard.snapshot(Path(empty))
        self.assertEqual(doc["campaigns"], [])
        self.assertIsNone(doc["selected"])

    def test_history_is_bounded_and_handles_partial_line(self):
        path = self.state / "progress.jsonl"
        path.write_text("".join(json.dumps({"event": "test", "task": str(i)}) + "\n"
                                for i in range(120)) + "{partial", encoding="utf-8")
        events = dashboard.recent_events(self.state, self.root)
        self.assertLessEqual(len(events), 60)
        self.assertEqual(events[-1]["task"], "119")

    def test_snapshot_exposes_recovery_and_safe_control_capabilities(self):
        with patch.object(dashboard, "pid_alive", return_value=False):
            doc = dashboard.snapshot(self.root)
        kinds = {hint["kind"] for hint in doc["recovery"]}
        self.assertIn("engine_interrupted", kinds)
        self.assertIn("orphan_session", kinds)
        self.assertEqual(doc["control"]["actions"], ["pause", "resume"])
        self.assertEqual(doc["control"]["pending"], 0)


class ControlEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.run = self.root / "real-candidates" / "real-test"
        self.state = self.run / "state"
        self.state.mkdir(parents=True)
        (self.run / "config.json").write_text(json.dumps({"state_dir": str(self.state)}),
                                              encoding="utf-8")
        (self.state / "state.json").write_text(json.dumps({"mode": "running", "pid": 1}),
                                               encoding="utf-8")
        self.key = next(iter(dashboard.discover(self.root)))
        import socket
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        self.token = "test-token"
        self.server = dashboard.BoundedHTTPServer(
            ("127.0.0.1", self.port), dashboard.handler_factory(self.root, self.token, self.port))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, payload, content_type="application/json"):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(
            "POST", f"/{self.token}/api/control",
            body=json.dumps(payload), headers={"Content-Type": content_type})
        response = connection.getresponse()
        return response.status, response.read()

    def test_valid_control_writes_only_the_inbox(self):
        status, body = self.post({"action": "pause", "campaign": self.key})
        self.assertEqual(status, 202, body)
        pending = control.peek(self.state, {"state_dir": str(self.state)})
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["action"], "pause")

    def test_invalid_action_and_content_type_are_rejected(self):
        status, _ = self.post({"action": "stop", "campaign": self.key})
        self.assertEqual(status, 400)
        status, _ = self.post({"action": "pause", "campaign": self.key},
                              content_type="text/plain")
        self.assertEqual(status, 415)
        time.sleep(1.6)
        status, _ = self.post({"action": "pause", "campaign": "../../outside"})
        self.assertEqual(status, 400)
        self.assertEqual(control.peek(self.state, {"state_dir": str(self.state)}), [])

    def test_snapshot_endpoint_stays_readable(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", f"/{self.token}/api/snapshot")
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        doc = json.loads(response.read())
        self.assertEqual(doc["control"]["actions"], ["pause", "resume"])


if __name__ == "__main__":
    unittest.main()
