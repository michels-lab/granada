"""Regression for a failed reservation heartbeat. No child processes."""
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock, patch

from granada_engine.engine import Engine
from granada_engine import engine as module


class HeartbeatIncidentTests(TestCase):
    def test_failure_is_rate_limited(self):
        engine = Engine.__new__(Engine)
        base = datetime(2026, 11, 29, tzinfo=timezone.utc)
        engine.clock = Mock(return_value=base)
        engine.root = None
        engine.config = {}
        engine.engine_config = {"heartbeat_seconds": 60}
        engine.owner = "test"
        engine.last_heartbeat = {}
        engine.reservation = Mock()
        engine.reservation.heartbeat.return_value.ok = False
        engine._running_sessions = Mock(return_value=[{
            "tracked_task_id": "task",
            "started_at": (base - timedelta(seconds=61)).isoformat(),
        }])
        with patch.object(module.queue_module, "load", return_value={"items": []}):
            engine.heartbeat()
            for seconds in (2, 4, 30, 59):
                engine.clock.return_value = base + timedelta(seconds=seconds)
                engine.heartbeat()
            self.assertEqual(engine.reservation.heartbeat.call_count, 1)
            engine.clock.return_value = base + timedelta(seconds=60)
            engine.heartbeat()
            self.assertEqual(engine.reservation.heartbeat.call_count, 2)
